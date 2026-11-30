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
import subprocess
import threading
from typing import Optional, Dict, Any
from fastapi import APIRouter, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse
from backend.core.logger import app_logger

router = APIRouter(prefix="/api/cloud", tags=["cloud"])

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
        self._cooldown_until: float = 0.0
        self._consecutive_429s: int = 0
        self._lock = threading.Lock()

        # Locate cloudflared binary
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self.binary_path = os.path.join(root_dir, "backend", "cloud", "bin", "cloudflared.exe")

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            # Check if process died
            if self.process and self.process.poll() is not None:
                self.is_running = False
                self.public_url = None
                self.process = None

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

    def start_tunnel(self, port: int = 8000, timeout: int = 20, force: bool = False) -> Optional[str]:
        if (not force) and os.getenv("ADA_ENABLE_TUNNEL", "1").strip().lower() in ("0", "false", "no", "off"):
            app_logger.info("[CloudflareTunnel] Auto-tunnel disabled via ADA_ENABLE_TUNNEL=0 (running local-only).")
            return None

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

            # Ensure previous stalled handle is terminated before launching a replacement
            if self.process is not None:
                self._terminate_proc(self.process)
                self.process = None

            try:
                cmd = [
                    self.binary_path,
                    "tunnel",
                    "--url", f"http://127.0.0.1:{port}",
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

                    def _drain(q_ref):
                        while q_ref.get() is not None:
                            pass

                    threading.Thread(target=_drain, args=(line_q,), daemon=True).start()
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
            self.is_running = False
            self.public_url = None
            self.started_at = None
            app_logger.info("[CloudflareTunnel] Tunnel stopped.")
            return True

tunnel_manager = CloudflareTunnelManager()

@router.get("/tunnel/status")
async def get_tunnel_status():
    return tunnel_manager.get_status()

@router.post("/tunnel/start")
async def start_tunnel_endpoint():
    url = tunnel_manager.start_tunnel()
    if url:
        return {"status": "SUCCESS", "public_url": url, "mobile_app_url": f"{url}/mobile"}
    return JSONResponse(status_code=500, content={"status": "ERROR", "message": "Failed to start tunnel or timeout."})

@router.post("/tunnel/stop")
async def stop_tunnel_endpoint():
    tunnel_manager.stop_tunnel()
    return {"status": "SUCCESS", "message": "Tunnel stopped."}


STATIC_MOBILE_HTML_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "static", "mobile.html"))

@router.get("/mobile", response_class=HTMLResponse)
async def get_mobile_hub():
    if os.path.exists(STATIC_MOBILE_HTML_PATH):
        with open(STATIC_MOBILE_HTML_PATH, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(status_code=404, content="<h1>Mobile hub template not found</h1>")
