"""
ADA Cloudflare Secure Remote Tunnel Manager
Allows your POCO phone (or any mobile device) to connect to ADA from anywhere in the world
over encrypted HTTPS without port forwarding or static IP.
"""

import os
import re
import sys
import time
import queue
import atexit
import tempfile
import subprocess
import threading
from typing import Optional, Dict, Any
from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from backend.core.auth import remote_auth
from backend.core.logger import app_logger

router = APIRouter(prefix="/api/cloud", tags=["cloud"])


class PinLoginPayload(BaseModel):
    pin: str


class CloudflareTunnelManager:
    _instance: Optional["CloudflareTunnelManager"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init_manager()
        return cls._instance

    def _init_manager(self):
        self.process: Optional[subprocess.Popen] = None
        self.public_url: Optional[str] = None
        self.is_running: bool = False
        self.started_at: Optional[float] = None
        self.max_ttl_seconds: int = int(os.getenv("ADA_TUNNEL_MAX_SECONDS", "3600"))
        self._cooldown_until: float = 0.0
        self._consecutive_429s: int = 0
        self._lock = threading.Lock()
        remote_auth.set_on_lockout_callback(self.stop_tunnel)

        # Locate cloudflared binary
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self.binary_path = os.path.join(root_dir, "backend", "cloud", "bin", "cloudflared.exe")
        self._active_port: Optional[int] = None
        atexit.register(self.stop_tunnel)

    @staticmethod
    def _detect_runtime_port(default_port: int = 8000) -> int:
        argv = list(sys.argv or [])
        for i, arg in enumerate(argv):
            if arg == "--port" and i + 1 < len(argv):
                try:
                    return int(argv[i + 1])
                except ValueError:
                    pass
            elif arg.startswith("--port="):
                try:
                    return int(arg.split("=", 1)[1])
                except ValueError:
                    pass
        return default_port

    @staticmethod
    def _pidfile_for_port(port: int) -> str:
        return os.path.join(tempfile.gettempdir(), f"ada_cloudflared_{port}.pid")

    @classmethod
    def _reap_stale_pidfile(cls, port: int) -> None:
        pf = cls._pidfile_for_port(port)
        if not os.path.exists(pf):
            return
        try:
            raw_pid = open(pf, "r", encoding="utf-8").read().strip()
            pid = int(raw_pid) if raw_pid.isdigit() else 0
            if pid > 0 and sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    creationflags=0x08000000,
                    timeout=3,
                )
        except Exception:
            pass
        try:
            os.remove(pf)
        except OSError:
            pass

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            # Check if process died or TTL expired
            if self.process and self.process.poll() is not None:
                self.is_running = False
                self.public_url = None
                self.process = None
            elif self.is_running and self.started_at and self.max_ttl_seconds > 0:
                if (time.time() - self.started_at) > self.max_ttl_seconds:
                    app_logger.info("[CloudflareTunnel] Auto-expiring tunnel after max TTL.")
                    self._terminate_proc(self.process)
                    self.process = None
                    self.is_running = False
                    self.public_url = None
                    self.started_at = None

            return {
                "active": self.is_running,
                "public_url": self.public_url,
                "mobile_app_url": f"{self.public_url}/mobile" if self.public_url else None,
                "touchpad_url": f"{self.public_url}/touchpad" if self.public_url else None,
                "started_at": self.started_at,
                "uptime_seconds": round(time.time() - self.started_at, 1) if (self.is_running and self.started_at) else 0,
                "binary_installed": os.path.exists(self.binary_path),
                "cooldown_remaining": max(0, round(self._cooldown_until - time.time())),
            }

    @staticmethod
    def _terminate_proc(proc: Optional[subprocess.Popen]):
        if not proc:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
                    if sys.platform == "win32":
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                            capture_output=True,
                            creationflags=0x08000000,
                            timeout=3,
                        )
        except Exception:
            pass

    def start_tunnel(self, port: Optional[int] = None, timeout: int = 20, force: bool = False) -> Optional[str]:
        if (not force) and os.getenv("ADA_ENABLE_TUNNEL", "1").strip().lower() in ("0", "false", "no", "off"):
            app_logger.info("[CloudflareTunnel] Auto-tunnel disabled via ADA_ENABLE_TUNNEL=0 (running local-only).")
            return None

        target_port = port if port is not None else self._detect_runtime_port(8000)

        with self._lock:
            if self.is_running and self.public_url:
                return self.public_url

            now = time.time()
            if (not force) and now < self._cooldown_until:
                rem = int(self._cooldown_until - now)
                app_logger.info(f"[CloudflareTunnel] Skipping quick-tunnel start during rate-limit cooldown ({rem}s remaining).")
                return None

            if not os.path.exists(self.binary_path):
                app_logger.warning(f"[CloudflareTunnel] Binary not found at {self.binary_path}; running local-only.")
                return None

            # Ensure previous stalled handle & any orphaned tunnel for this port are terminated first
            if self.process is not None:
                self._terminate_proc(self.process)
                self.process = None
            self._reap_stale_pidfile(target_port)

            try:
                cmd = [
                    self.binary_path,
                    "tunnel",
                    "--url", f"http://127.0.0.1:{target_port}",
                    "--no-autoupdate"
                ]
                app_logger.info(f"[CloudflareTunnel] Starting tunnel: {' '.join(cmd)}")

                creationflags = 0x08000000 if sys.platform == "win32" else 0
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    errors="replace",
                    bufsize=1,
                    creationflags=creationflags
                )
                self.process = proc
                self._active_port = target_port
                try:
                    with open(self._pidfile_for_port(target_port), "w", encoding="utf-8") as pf:
                        pf.write(str(proc.pid))
                except Exception:
                    pass

                line_q: "queue.Queue[Optional[str]]" = queue.Queue()

                def _reader(p: subprocess.Popen):
                    try:
                        if p.stderr:
                            for ln in p.stderr:
                                line_q.put(ln)
                    except Exception:
                        pass
                    finally:
                        line_q.put(None)

                t = threading.Thread(target=_reader, args=(proc,), daemon=True)
                t.start()

                url_found = None
                err_tail = []
                deadline = time.time() + timeout

                while time.time() < deadline:
                    if proc.poll() is not None and line_q.empty():
                        break
                    try:
                        ln = line_q.get(timeout=0.25)
                    except queue.Empty:
                        continue
                    if ln is None:
                        break
                    err_tail.append(ln.strip())
                    if len(err_tail) > 12:
                        err_tail.pop(0)
                    match = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", ln)
                    if match:
                        url_found = match.group(0)
                        break

                if url_found:
                    self.public_url = url_found
                    self.is_running = True
                    self.started_at = time.time()
                    self._consecutive_429s = 0
                    self._cooldown_until = 0.0
                    app_logger.info(f"[CloudflareTunnel] Tunnel established! Public URL: {url_found}")
                    remote_auth.get_or_init_pin()

                    def _ttl_watchdog():
                        max_ttl = self.max_ttl_seconds
                        if max_ttl <= 0:
                            return
                        while self.is_running and self.started_at:
                            if (time.time() - self.started_at) >= max_ttl:
                                app_logger.info("[CloudflareTunnel] TTL reached; shutting down remote tunnel.")
                                self.stop_tunnel()
                                break
                            time.sleep(15)

                    def _drain(q_ref):
                        while q_ref.get() is not None:
                            pass

                    threading.Thread(target=_drain, args=(line_q,), daemon=True).start()
                    threading.Thread(target=_ttl_watchdog, daemon=True).start()
                    return self.public_url

                err_joined = " ".join(err_tail)
                if "429" in err_joined:
                    self._consecutive_429s += 1
                    wait_s = min(900, 120 * (2 ** (self._consecutive_429s - 1)))
                    self._cooldown_until = time.time() + wait_s
                    app_logger.warning(f"[CloudflareTunnel] TryCloudflare rate-limited (429); backing off {wait_s}s and running locally.")
                elif proc.poll() is not None:
                    app_logger.warning(f"[CloudflareTunnel] Process exited early: {err_joined[:220]}")
                else:
                    app_logger.warning("[CloudflareTunnel] Timed out waiting for trycloudflare URL; terminating child process.")

                self._terminate_proc(proc)
                self.process = None
                self.is_running = False
                self.public_url = None
                return None

            except Exception as e:
                app_logger.warning(f"[CloudflareTunnel] Unable to launch tunnel: {e}")
                return None

    def stop_tunnel(self) -> bool:
        with self._lock:
            self._terminate_proc(self.process)
            self.process = None
            if self._active_port is not None:
                try:
                    os.remove(self._pidfile_for_port(self._active_port))
                except OSError:
                    pass
                self._active_port = None
            self.is_running = False
            self.public_url = None
            self.started_at = None
            app_logger.info("[CloudflareTunnel] Tunnel stopped.")
            return True

tunnel_manager = CloudflareTunnelManager()

@router.get("/auth/status")
async def get_auth_status(request: Request):
    ip = remote_auth.extract_client_ip(request)
    limited, rem = remote_auth.is_rate_limited(ip)
    return {
        "authenticated": remote_auth.is_request_authenticated(request, require_for_testclient=True),
        "remote": remote_auth.is_remote_request(request),
        "rate_limited": limited,
        "retry_after_seconds": rem,
    }


@router.post("/auth/login")
async def login_mobile(payload: PinLoginPayload, request: Request):
    ip = remote_auth.extract_client_ip(request)
    ok, msg = remote_auth.verify_credentials(payload.pin, ip)
    if not ok:
        status_code = 429 if "Locked" in msg or "terminated" in msg else 401
        return JSONResponse(status_code=status_code, content={"status": "ERROR", "message": msg})

    token = remote_auth.create_session_token(subject=f"mobile:{ip}")
    resp = JSONResponse({"status": "SUCCESS", "token": token, "expires_in": 4 * 3600})
    resp.set_cookie(
        key="ada_session",
        value=token,
        max_age=4 * 3600,
        httponly=True,
        samesite="lax",
    )
    return resp


@router.post("/auth/logout")
async def logout_mobile():
    resp = JSONResponse({"status": "SUCCESS", "message": "Logged out."})
    resp.delete_cookie("ada_session")
    return resp


@router.get("/tunnel/status")
async def get_tunnel_status():
    return tunnel_manager.get_status()

@router.post("/tunnel/start")
async def start_tunnel_endpoint(request: Request):
    if not remote_auth.is_request_authenticated(request):
        return JSONResponse(status_code=401, content={"status": "ERROR", "message": "Authentication required."})
    url = tunnel_manager.start_tunnel()
    if url:
        return {"status": "SUCCESS", "public_url": url, "mobile_app_url": f"{url}/mobile"}
    return JSONResponse(status_code=500, content={"status": "ERROR", "message": "Failed to start tunnel or timeout."})

@router.post("/tunnel/stop")
async def stop_tunnel_endpoint(request: Request):
    if not remote_auth.is_request_authenticated(request):
        return JSONResponse(status_code=401, content={"status": "ERROR", "message": "Authentication required."})
    tunnel_manager.stop_tunnel()
    return {"status": "SUCCESS", "message": "Tunnel stopped."}


STATIC_MOBILE_HTML_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "static", "mobile.html"))

_PIN_LOCK_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>ADA Remote Unlock</title>
  <style>
    body { margin:0; min-height:100dvh; background:#07080c; color:#e2e8f0; font-family:system-ui,sans-serif; display:flex; align-items:center; justify-content:center; padding:24px; }
    .card { width:100%; max-width:360px; background:#111420; border:1px solid rgba(34,211,238,.25); border-radius:20px; padding:24px; text-align:center; box-shadow:0 12px 40px rgba(0,0,0,.6); }
    h1 { font-size:18px; margin:0 0 8px; color:#22d3ee; letter-spacing:1px; }
    p { font-size:13px; color:#94a3b8; margin:0 0 18px; }
    input { width:100%; box-sizing:border-box; padding:12px 14px; border-radius:12px; border:1px solid rgba(255,255,255,.15); background:#07080c; color:#fff; font-size:20px; text-align:center; letter-spacing:6px; margin-bottom:12px; }
    button { width:100%; padding:12px; border-radius:12px; border:none; background:#22d3ee; color:#040812; font-weight:700; font-size:14px; cursor:pointer; }
    .err { color:#f87171; font-size:12px; min-height:18px; margin-top:10px; }
  </style>
</head>
<body>
  <div class="card">
    <h1>ADA MARK VII • SECURITY LOCK</h1>
    <p>Enter your 6-digit ADA Remote PIN or TOTP code to access Mobile Hub.</p>
    <form onsubmit="return unlock(event)">
      <input id="pin" type="password" inputmode="numeric" autocomplete="one-time-code" placeholder="••••••" maxlength="12" required />
      <button type="submit">Unlock Session</button>
    </form>
    <div id="err" class="err"></div>
  </div>
  <script>
    async function unlock(e) {
      e.preventDefault();
      const err = document.getElementById('err');
      err.textContent = '';
      const pin = document.getElementById('pin').value.trim();
      const res = await fetch('/api/cloud/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin })
      });
      if (res.ok) { location.reload(); return false; }
      const d = await res.json().catch(() => ({}));
      err.textContent = d.message || 'Authentication failed';
      return false;
    }
  </script>
</body>
</html>"""

@router.get("/mobile", response_class=HTMLResponse)
async def get_mobile_hub(request: Request = None):
    if request is not None and not remote_auth.is_request_authenticated(request, require_for_testclient=True):
        return HTMLResponse(status_code=401, content=_PIN_LOCK_HTML)
    if os.path.exists(STATIC_MOBILE_HTML_PATH):
        with open(STATIC_MOBILE_HTML_PATH, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(status_code=404, content="<h1>Mobile hub template not found</h1>")
