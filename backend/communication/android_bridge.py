"""Android Companion Device Registry, Authenticated Pairing & Free FCM HTTP v1 / WS Push Bridge."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.auth import remote_auth
from backend.core.logger import app_logger


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CompanionDevice(BaseModel):
    device_id: str
    device_name: str = "Android Companion"
    platform: str = "android"
    app_version: str = "1.0.0"
    fcm_token: str = ""
    capabilities: List[str] = Field(default_factory=lambda: ["ws_audio", "webrtc"])
    paired_at: str = Field(default_factory=_utc_now_iso)
    last_seen_at: str = Field(default_factory=_utc_now_iso)


class PushDeliveryResult(BaseModel):
    delivered: bool
    fcm_configured: bool
    fcm_status: str
    fcm_sent_count: int = 0
    ws_delivered_devices: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)


class AndroidCompanionBridge:
    """
    Manages authenticated Android companion devices, FCM HTTP v1 push notifications,
    and active companion WebSocket signaling connections.
    Zero paid telephony providers and zero hardcoded secrets.
    """

    def __init__(self, store_path: Optional[str] = None):
        default_dir = Path(os.path.expanduser("~/.ada"))
        self.store_path = Path(store_path) if store_path else (default_dir / "android_companions.json")
        self._lock = threading.RLock()
        self._devices: Dict[str, CompanionDevice] = {}
        self._ws_connections: Dict[str, List[Any]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.store_path.exists():
                return
            try:
                raw = json.loads(self.store_path.read_text(encoding="utf-8"))
                items = raw.get("devices", {}) if isinstance(raw, dict) else {}
                for k, v in items.items():
                    try:
                        self._devices[k] = CompanionDevice.model_validate(v)
                    except Exception:
                        continue
            except Exception as e:
                app_logger.warning(f"[AndroidBridge] Failed to load companions: {e}")

    def _persist(self) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store_path.with_suffix(".tmp")
            payload = {
                "updated_at": _utc_now_iso(),
                "devices": {k: v.model_dump() for k, v in self._devices.items()},
            }
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.store_path)

    def pair_device(
        self,
        device_id: str,
        device_name: str = "Android Companion",
        fcm_token: str = "",
        app_version: str = "1.0.0",
        capabilities: Optional[List[str]] = None,
        token_ttl_seconds: int = 30 * 86400,
    ) -> Dict[str, Any]:
        clean_id = (device_id or "").strip()
        if not clean_id:
            raise ValueError("device_id is required")

        now_iso = _utc_now_iso()
        with self._lock:
            existing = self._devices.get(clean_id)
            dev = CompanionDevice(
                device_id=clean_id,
                device_name=(device_name or "Android Companion").strip(),
                app_version=(app_version or "1.0.0").strip(),
                fcm_token=(fcm_token or (existing.fcm_token if existing else "")).strip(),
                capabilities=list(capabilities or ["ws_audio", "webrtc"]),
                paired_at=existing.paired_at if existing else now_iso,
                last_seen_at=now_iso,
            )
            self._devices[clean_id] = dev
            self._persist()

        session_token = remote_auth.create_session_token(
            subject=f"android:{clean_id}",
            ttl_seconds=max(300, int(token_ttl_seconds)),
        )
        return {
            "device": dev.model_dump(),
            "token": session_token,
            "expires_in": int(token_ttl_seconds),
        }

    def update_fcm_token(self, device_id: str, fcm_token: str) -> Optional[CompanionDevice]:
        clean_id = (device_id or "").strip()
        with self._lock:
            dev = self._devices.get(clean_id)
            if not dev:
                return None
            dev.fcm_token = (fcm_token or "").strip()
            dev.last_seen_at = _utc_now_iso()
            self._devices[clean_id] = dev
            self._persist()
            return dev.model_copy(deep=True)

    def touch_device(self, device_id: str) -> None:
        clean_id = (device_id or "").strip()
        with self._lock:
            dev = self._devices.get(clean_id)
            if dev:
                dev.last_seen_at = _utc_now_iso()
                self._devices[clean_id] = dev
                self._persist()

    def get_device(self, device_id: str) -> Optional[CompanionDevice]:
        with self._lock:
            dev = self._devices.get((device_id or "").strip())
            return dev.model_copy(deep=True) if dev else None

    def list_devices(self) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for dev in self._devices.values():
                d = dev.model_dump()
                # Redact full FCM registration token from general listings
                tok = d.pop("fcm_token", "")
                d["has_fcm_token"] = bool(tok)
                d["fcm_token_preview"] = f"{tok[:8]}..." if len(tok) > 10 else ("set" if tok else "")
                d["ws_connected"] = bool(self._ws_connections.get(dev.device_id))
                out.append(d)
            return out

    def remove_device(self, device_id: str) -> bool:
        clean_id = (device_id or "").strip()
        with self._lock:
            removed = self._devices.pop(clean_id, None) is not None
            self._ws_connections.pop(clean_id, None)
            if removed:
                self._persist()
            return removed

    def register_ws(self, device_id: str, websocket: Any) -> None:
        clean_id = (device_id or "").strip()
        with self._lock:
            conns = self._ws_connections.setdefault(clean_id, [])
            if websocket not in conns:
                conns.append(websocket)
        self.touch_device(clean_id)

    def unregister_ws(self, device_id: str, websocket: Any) -> None:
        clean_id = (device_id or "").strip()
        with self._lock:
            conns = self._ws_connections.get(clean_id, [])
            if websocket in conns:
                conns.remove(websocket)
            if not conns:
                self._ws_connections.pop(clean_id, None)

    @staticmethod
    def _resolve_firebase_credentials_path() -> Optional[Path]:
        for env_key in ("ADA_FIREBASE_CREDENTIALS", "FIREBASE_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS"):
            val = os.getenv(env_key, "").strip()
            if val:
                p = Path(val)
                if p.exists() and p.is_file():
                    return p
        return None

    def is_fcm_configured(self) -> bool:
        return self._resolve_firebase_credentials_path() is not None

    @staticmethod
    def _send_fcm_http_v1_sync(
        creds_path: Path,
        fcm_token: str,
        data_payload: Dict[str, str],
        title: str,
        body: str,
    ) -> Dict[str, Any]:
        """Dispatches high-priority FCM HTTP v1 message using google-auth service account credentials."""
        import urllib.request
        import urllib.error
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2 import service_account

        sa_info = json.loads(creds_path.read_text(encoding="utf-8"))
        project_id = str(sa_info.get("project_id", "")).strip()
        if not project_id:
            return {"ok": False, "error": "Service account JSON missing project_id"}

        creds = service_account.Credentials.from_service_account_info(
            sa_info,
            scopes=["https://www.googleapis.com/auth/firebase.messaging"],
        )
        creds.refresh(GoogleAuthRequest())

        endpoint = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
        envelope = {
            "message": {
                "token": fcm_token,
                "data": {k: str(v) for k, v in data_payload.items()},
                "android": {
                    "priority": "HIGH",
                    "ttl": "45s",
                    "notification": {
                        "title": title[:120],
                        "body": body[:240],
                        "channel_id": "ada_incoming_calls",
                    },
                },
            }
        }
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(envelope).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {creds.token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return {"ok": True, "status": resp.status, "response": json.loads(resp.read().decode("utf-8"))}
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")
            return {"ok": False, "status": he.code, "error": err_body[:240]}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    async def send_incoming_call_signal(
        self,
        call_payload: Dict[str, Any],
        target_device_id: Optional[str] = None,
        fcm_sender=None,
    ) -> PushDeliveryResult:
        with self._lock:
            if target_device_id:
                d = self._devices.get(target_device_id)
                targets = [d] if d else []
            else:
                targets = list(self._devices.values())
            ws_snapshot = {
                dev_id: list(conns)
                for dev_id, conns in self._ws_connections.items()
                if (not target_device_id or dev_id == target_device_id)
            }

        ws_delivered: List[str] = []
        errors: List[str] = []

        signal_msg = {"type": "ada_incoming_call", **call_payload}
        for dev_id, conns in ws_snapshot.items():
            for ws in conns:
                try:
                    await ws.send_json(signal_msg)
                    if dev_id not in ws_delivered:
                        ws_delivered.append(dev_id)
                except Exception as e:
                    errors.append(f"ws:{dev_id}:{e}")

        creds_path = self._resolve_firebase_credentials_path()
        fcm_configured = creds_path is not None or fcm_sender is not None
        fcm_sent_count = 0
        fcm_status = "unconfigured_no_credentials"

        tokens = [d for d in targets if d.fcm_token]
        if fcm_configured:
            if not tokens:
                fcm_status = "no_registered_fcm_tokens"
            else:
                sender_fn = fcm_sender or self._send_fcm_http_v1_sync
                data_payload = {
                    "type": "ada_incoming_call",
                    "call_id": str(call_payload.get("call_id", "")),
                    "priority": str(call_payload.get("priority", "high")),
                    "reason": str(call_payload.get("reason", ""))[:200],
                    "summary": str(call_payload.get("summary", ""))[:350],
                    "ws_path": str(call_payload.get("ws_path", "")),
                    "timestamp": _utc_now_iso(),
                }
                for dev in tokens:
                    try:
                        res = await asyncio.to_thread(
                            sender_fn,
                            creds_path,
                            dev.fcm_token,
                            data_payload,
                            f"ADA Call ({str(call_payload.get('priority', 'high')).upper()})",
                            str(call_payload.get("reason", "ADA needs your attention")),
                        )
                        if isinstance(res, dict) and res.get("ok"):
                            fcm_sent_count += 1
                        else:
                            errors.append(f"fcm:{dev.device_id}:{res.get('error') if isinstance(res, dict) else res}")
                    except Exception as e:
                        errors.append(f"fcm:{dev.device_id}:{e}")
                fcm_status = "sent" if fcm_sent_count > 0 else "failed"

        return PushDeliveryResult(
            delivered=(fcm_sent_count > 0 or len(ws_delivered) > 0),
            fcm_configured=fcm_configured,
            fcm_status=fcm_status,
            fcm_sent_count=fcm_sent_count,
            ws_delivered_devices=ws_delivered,
            errors=errors,
        )

    async def broadcast_call_update(self, call_payload: Dict[str, Any]) -> int:
        with self._lock:
            ws_items = [(k, list(v)) for k, v in self._ws_connections.items()]
        sent = 0
        for _dev_id, conns in ws_items:
            for ws in conns:
                try:
                    await ws.send_json({"type": "ada_call_update", **call_payload})
                    sent += 1
                except Exception:
                    continue
        return sent


android_bridge = AndroidCompanionBridge()
