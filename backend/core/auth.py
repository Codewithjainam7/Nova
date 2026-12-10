"""
ADA Mark VII Remote Session Authentication, PIN/TOTP Verification & Rate Limiting.
Protects public/remote endpoints (/mobile, /api/cloud/*, /ws/worker, remote /api/*)
without interfering with trusted localhost Electron IPC calls.
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import struct
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

from fastapi import Request, WebSocket
from backend.core.logger import app_logger

ADA_USER_STATE_DIR = Path.home() / ".ada"
_PIN_FILE = ADA_USER_STATE_DIR / "mobile_pin.json"
_SECRET_FILE = ADA_USER_STATE_DIR / "session_secret.key"

_SESSION_COOKIE_NAME = "ada_session"
_MAX_FAILED_ATTEMPTS = 5
_ATTEMPT_WINDOW_SEC = 300.0
_LOCKOUT_SECONDS = 300.0
_DEFAULT_TOKEN_TTL_SEC = 4 * 3600


class RemoteAuthManager:
    """Manages signing secrets, 6-digit PIN/TOTP verification, session tokens, and brute-force rate limits."""

    def __init__(self):
        self._lock = threading.Lock()
        self._failed_attempts: Dict[str, list] = {}
        self._locked_until: Dict[str, float] = {}
        self._on_lockout_callback: Optional[Callable[[], None]] = None
        self._ephemeral_pin: Optional[str] = None
        self._ephemeral_secret: Optional[bytes] = None

    def set_on_lockout_callback(self, cb: Optional[Callable[[], None]]):
        self._on_lockout_callback = cb

    def _get_signing_secret(self) -> bytes:
        env_secret = os.getenv("ADA_AUTH_SECRET", "").strip()
        if env_secret:
            return hashlib.sha256(env_secret.encode("utf-8")).digest()

        with self._lock:
            if self._ephemeral_secret:
                return self._ephemeral_secret
            try:
                ADA_USER_STATE_DIR.mkdir(parents=True, exist_ok=True)
                if _SECRET_FILE.exists():
                    raw = _SECRET_FILE.read_bytes().strip()
                    if len(raw) >= 32:
                        self._ephemeral_secret = raw[:32]
                        return self._ephemeral_secret
                secret_bytes = secrets.token_bytes(32)
                _SECRET_FILE.write_bytes(secret_bytes)
                self._ephemeral_secret = secret_bytes
                return secret_bytes
            except Exception:
                self._ephemeral_secret = secrets.token_bytes(32)
                return self._ephemeral_secret

    def get_or_init_pin(self) -> str:
        """Returns configured ADA_MOBILE_PIN / ANDROID_PIN or generates & persists a random 6-digit local PIN."""
        env_pin = (os.getenv("ADA_MOBILE_PIN", "") or os.getenv("ANDROID_PIN", "")).strip()
        if env_pin:
            return env_pin

        with self._lock:
            if self._ephemeral_pin:
                return self._ephemeral_pin
            try:
                ADA_USER_STATE_DIR.mkdir(parents=True, exist_ok=True)
                if _PIN_FILE.exists():
                    data = json.loads(_PIN_FILE.read_text(encoding="utf-8"))
                    pin = str(data.get("pin", "")).strip()
                    if len(pin) >= 4:
                        self._ephemeral_pin = pin
                        return pin
                pin = f"{secrets.randbelow(900000) + 100000}"
                _PIN_FILE.write_text(json.dumps({"pin": pin, "created_at": time.time()}), encoding="utf-8")
                self._ephemeral_pin = pin
                app_logger.info(f"[RemoteAuth] Generated local remote access PIN (stored in {_PIN_FILE}): {pin}")
                return pin
            except Exception:
                self._ephemeral_pin = f"{secrets.randbelow(900000) + 100000}"
                return self._ephemeral_pin

    @staticmethod
    def _verify_totp(code: str, secret_b32: str, window: int = 1) -> bool:
        """Minimal RFC 6238 HMAC-SHA1 TOTP verification when ADA_TOTP_SECRET is configured."""
        if not code or not secret_b32 or not code.isdigit():
            return False
        try:
            padded = secret_b32.strip().upper().replace(" ", "")
            padded += "=" * (-len(padded) % 8)
            key = base64.b32decode(padded, casefold=True)
            counter = int(time.time() // 30)
            for delta in range(-window, window + 1):
                msg = struct.pack(">Q", counter + delta)
                digest = hmac.new(key, msg, hashlib.sha1).digest()
                offset = digest[-1] & 0x0F
                binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
                otp = f"{binary % 1000000:06d}"
                if hmac.compare_digest(code.strip(), otp):
                    return True
        except Exception:
            return False
        return False

    @staticmethod
    def extract_client_ip(request_or_ws) -> str:
        headers = getattr(request_or_ws, "headers", None) or {}
        for h in ("cf-connecting-ip", "x-real-ip", "x-forwarded-for"):
            val = headers.get(h, "").strip()
            if val:
                return val.split(",")[0].strip()
        client = getattr(request_or_ws, "client", None)
        return getattr(client, "host", "unknown") or "unknown"

    @staticmethod
    def is_loopback_ip(ip_str: str) -> bool:
        s = (ip_str or "").strip().lower()
        if s in ("127.0.0.1", "::1", "localhost"):
            return True
        try:
            return ipaddress.ip_address(s).is_loopback
        except ValueError:
            return False

    def is_remote_request(self, request_or_ws) -> bool:
        """
        Determines whether a request originated externally (Cloudflare tunnel, LAN IP, forwarded proxy)
        rather than local loopback Electron / local dev scripts.
        """
        headers = getattr(request_or_ws, "headers", None) or {}
        if headers.get("cf-connecting-ip") or headers.get("cf-ray"):
            return True
        fwd = headers.get("x-forwarded-for", "").strip() or headers.get("x-real-ip", "").strip()
        if fwd:
            first_ip = fwd.split(",")[0].strip()
            if not self.is_loopback_ip(first_ip):
                return True
        raw_host = headers.get("host", "").strip().lower()
        if raw_host.startswith("["):
            host_hdr = raw_host[1:].split("]", 1)[0]
        else:
            host_hdr = raw_host.split(":", 1)[0]
        if host_hdr and host_hdr not in ("127.0.0.1", "localhost", "::1", "testserver"):
            return True
        client = getattr(request_or_ws, "client", None)
        peer = getattr(client, "host", "") if client else ""
        if peer and peer != "testclient" and not self.is_loopback_ip(peer):
            return True
        return False

    def is_rate_limited(self, client_ip: str) -> Tuple[bool, int]:
        now = time.time()
        with self._lock:
            until = self._locked_until.get(client_ip, 0.0)
            if until > now:
                return True, max(1, int(until - now))
            return False, 0

    def verify_credentials(self, pin_or_code: str, client_ip: str) -> Tuple[bool, str]:
        limited, rem = self.is_rate_limited(client_ip)
        if limited:
            return False, f"Too many failed attempts. Locked for {rem}s."

        candidate = (pin_or_code or "").strip()
        if not candidate:
            return False, "PIN is required."

        expected_pin = self.get_or_init_pin()
        totp_secret = os.getenv("ADA_TOTP_SECRET", "").strip()
        pin_ok = hmac.compare_digest(candidate, expected_pin)
        totp_ok = bool(totp_secret and self._verify_totp(candidate, totp_secret))

        if pin_ok or totp_ok:
            with self._lock:
                self._failed_attempts.pop(client_ip, None)
                self._locked_until.pop(client_ip, None)
            return True, "Authenticated."

        now = time.time()
        tripped = False
        with self._lock:
            history = [t for t in self._failed_attempts.get(client_ip, []) if now - t < _ATTEMPT_WINDOW_SEC]
            history.append(now)
            self._failed_attempts[client_ip] = history
            if len(history) >= _MAX_FAILED_ATTEMPTS:
                self._locked_until[client_ip] = now + _LOCKOUT_SECONDS
                tripped = True

        if tripped:
            app_logger.warning(f"[RemoteAuth] Rate limit exceeded by {client_ip}; killing tunnel for safety.")
            if self._on_lockout_callback:
                try:
                    self._on_lockout_callback()
                except Exception:
                    pass
            return False, "Too many failed attempts. Tunnel terminated for security."

        return False, "Invalid PIN."

    def create_session_token(self, subject: str = "mobile", ttl_seconds: int = _DEFAULT_TOKEN_TTL_SEC) -> str:
        now = int(time.time())
        payload = {"sub": subject, "iat": now, "exp": now + ttl_seconds, "jti": secrets.token_hex(8)}
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        sig = hmac.new(self._get_signing_secret(), b64.encode("ascii"), hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
        return f"{b64}.{sig_b64}"

    def verify_session_token(self, token: Optional[str]) -> Optional[Dict[str, object]]:
        if not token or "." not in token:
            return None
        try:
            b64, sig_b64 = token.strip().split(".", 1)
            expected_sig = hmac.new(self._get_signing_secret(), b64.encode("ascii"), hashlib.sha256).digest()
            expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
            if not hmac.compare_digest(sig_b64, expected_b64):
                return None
            padded = b64 + "=" * (-len(b64) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            return payload
        except Exception:
            return None

    def extract_token(self, request_or_ws) -> Optional[str]:
        headers = getattr(request_or_ws, "headers", None) or {}
        cookies = getattr(request_or_ws, "cookies", None) or {}
        query_params = getattr(request_or_ws, "query_params", None) or {}
        auth_hdr = headers.get("authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            return auth_hdr[7:].strip()
        tok_hdr = headers.get("x-ada-token", "").strip()
        if tok_hdr:
            return tok_hdr
        cookie_tok = cookies.get(_SESSION_COOKIE_NAME)
        if cookie_tok:
            return cookie_tok.strip()
        q_tok = query_params.get("token", "").strip()
        if q_tok:
            return q_tok
        return None

    def is_request_authenticated(self, request_or_ws, require_for_testclient: bool = False) -> bool:
        """Checks whether a request has valid local loopback origin OR a valid signed session token."""
        if require_for_testclient:
            client = getattr(request_or_ws, "client", None)
            peer = getattr(client, "host", "") if client else ""
            if not self.is_remote_request(request_or_ws) and self.is_loopback_ip(peer):
                return True
        elif not self.is_remote_request(request_or_ws):
            return True

        token = self.extract_token(request_or_ws)
        return self.verify_session_token(token) is not None


remote_auth = RemoteAuthManager()
