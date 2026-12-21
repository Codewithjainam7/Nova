"""Modular free-first tamper alert dispatcher (Telegram Bot API + local JSONL audit log).

Designed with a pluggable `AlertChannel` interface so additional providers can be added
later without modifying FocusShield, AwayModeManager, or KernelPipeline.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logger import app_logger


DEFAULT_TAMPER_LOG = Path.home() / ".ada" / "tamper_alerts.jsonl"


def _encode_multipart(fields: Dict[str, str], file_field: str, filename: str, data: bytes, mime: str) -> tuple[bytes, str]:
    boundary = f"----ADABoundary{uuid.uuid4().hex}"
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        body.extend(f"{value}\r\n".encode("utf-8"))
    body.extend(f"--{boundary}\r\n".encode("utf-8"))
    body.extend(f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode("utf-8"))
    body.extend(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
    body.extend(data)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return bytes(body), f"multipart/form-data; boundary={boundary}"


class AlertChannel(ABC):
    """Pluggable outbound alert provider contract."""

    name: str = "base"

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def send(self, title: str, message: str, image_bytes: Optional[bytes] = None) -> Dict[str, Any]:
        raise NotImplementedError


class TelegramAlertChannel(AlertChannel):
    """Free Telegram Bot API channel supporting instant text and optional photo snapshots."""

    name = "telegram"

    def __init__(self, bot_token: Optional[str] = None, chat_id: Optional[str] = None, timeout: float = 6.0):
        self._explicit_token = bot_token
        self._explicit_chat_id = chat_id
        self.timeout = timeout

    def _token(self) -> str:
        return (self._explicit_token if self._explicit_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()

    def _chat_id(self) -> str:
        return (self._explicit_chat_id if self._explicit_chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", "")).strip()

    @property
    def is_configured(self) -> bool:
        return bool(self._token() and self._chat_id())

    def send(self, title: str, message: str, image_bytes: Optional[bytes] = None) -> Dict[str, Any]:
        token = self._token()
        chat_id = self._chat_id()
        if not token or not chat_id:
            return {"channel": self.name, "status": "unconfigured", "delivered": False}

        full_text = f"🚨 {title}\n\n{message}".strip()
        if image_bytes:
            try:
                url = f"https://api.telegram.org/bot{token}/sendPhoto"
                body, content_type = _encode_multipart(
                    fields={"chat_id": chat_id, "caption": full_text[:1000]},
                    file_field="photo",
                    filename="ada_alert.jpg",
                    data=image_bytes,
                    mime="image/jpeg",
                )
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={"Content-Type": content_type},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    if 200 <= resp.status < 300:
                        return {"channel": self.name, "status": "sent_photo", "delivered": True}
            except Exception as e:
                app_logger.warning(f"[TamperNotifier] Telegram photo send failed, falling back to text: {e}")

        try:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            payload = json.dumps({"chat_id": chat_id, "text": full_text[:4000]}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                ok = 200 <= resp.status < 300
                return {"channel": self.name, "status": "sent" if ok else f"http_{resp.status}", "delivered": ok}
        except Exception as e:
            app_logger.warning(f"[TamperNotifier] Telegram text send failed: {e}")
            return {"channel": self.name, "status": "error", "delivered": False, "error": str(e)}


def _get_flash_config() -> Dict[str, Any]:
    mode = os.getenv("ADA_WEBCAM_FLASH_MODE", "auto").strip().lower()
    if mode not in ("auto", "always", "off"):
        mode = "auto"
    try:
        threshold = float(os.getenv("ADA_WEBCAM_FLASH_THRESHOLD", "45") or "45")
    except Exception:
        threshold = 45.0
    threshold = max(0.0, min(255.0, threshold))
    try:
        warmup_ms = int(float(os.getenv("ADA_WEBCAM_FLASH_WARMUP_MS", "650") or "650"))
    except Exception:
        warmup_ms = 650
    warmup_ms = max(150, min(3000, warmup_ms))
    return {"mode": mode, "threshold": threshold, "warmup_ms": warmup_ms}


def _compute_frame_brightness(frame: Any) -> float:
    if frame is None:
        return 0.0
    try:
        if getattr(frame, "ndim", 0) == 3:
            import cv2

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            return round(float(gray.mean()), 1)
        return round(float(frame.mean()), 1)
    except Exception:
        try:
            return round(float(frame.mean()), 1)
        except Exception:
            return 0.0


def _compute_jpeg_brightness(image_bytes: bytes) -> Optional[float]:
    if not image_bytes:
        return None
    try:
        import cv2
        import numpy as np

        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
        if frame is None:
            return None
        return round(float(frame.mean()), 1)
    except Exception:
        return None


def _get_monitor_brightness() -> Optional[int]:
    if os.name != "nt":
        return None
    try:
        ps = (
            "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
            "-ErrorAction Stop | Select-Object -First 1).CurrentBrightness"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=creationflags,
        )
        if res.returncode != 0:
            return None
        val = int((res.stdout or "").strip().splitlines()[0].strip())
        return max(0, min(100, val))
    except Exception as e:
        app_logger.debug(f"[TamperNotifier] Brightness query skipped: {e}")
        return None


def _set_monitor_brightness(level: int) -> bool:
    if os.name != "nt":
        return False
    lvl = max(0, min(100, int(level)))
    try:
        ps = (
            "Invoke-CimMethod -InputObject "
            "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
            "-ErrorAction Stop | Select-Object -First 1) "
            f"-MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={lvl}}} | Out-Null"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=creationflags,
        )
        return res.returncode == 0
    except Exception as e:
        app_logger.debug(f"[TamperNotifier] Brightness set({lvl}) skipped: {e}")
        return False


class ScreenFlashOverlay:
    """Topmost pure-white Win32 overlay covering all monitors to illuminate dark scenes."""

    def __init__(self, boost_brightness: bool = True):
        self.boost_brightness = boost_brightness
        self.active = False
        self.brightness_boosted = False
        self._prev_brightness: Optional[int] = None
        self._hwnd: Optional[int] = None
        self._class_name: Optional[str] = None
        self._hinst: Optional[int] = None
        self._wndproc: Any = None
        self._win32gui: Any = None

    def __enter__(self) -> "ScreenFlashOverlay":
        if os.name != "nt":
            return self

        if self.boost_brightness:
            prev = _get_monitor_brightness()
            if prev is not None and prev < 100:
                if _set_monitor_brightness(100):
                    self._prev_brightness = prev
                    self.brightness_boosted = True

        try:
            import ctypes
            import win32con
            import win32gui

            self._win32gui = win32gui
            user32 = ctypes.windll.user32
            x = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
            y = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
            w = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
            h = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
            if w <= 0 or h <= 0:
                w = int(user32.GetSystemMetrics(0)) or 1920
                h = int(user32.GetSystemMetrics(1)) or 1080
                x, y = 0, 0

            white_brush = win32gui.GetStockObject(win32con.WHITE_BRUSH)

            def _wndproc(hwnd, msg, wparam, lparam):
                if msg == win32con.WM_ERASEBKGND:
                    try:
                        rect = win32gui.GetClientRect(hwnd)
                        win32gui.FillRect(wparam, rect, white_brush)
                        return 1
                    except Exception:
                        pass
                elif msg == win32con.WM_PAINT:
                    try:
                        hdc, ps = win32gui.BeginPaint(hwnd)
                        try:
                            rect = win32gui.GetClientRect(hwnd)
                            win32gui.FillRect(hdc, rect, white_brush)
                        finally:
                            win32gui.EndPaint(hwnd, ps)
                        return 0
                    except Exception:
                        pass
                return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

            self._wndproc = _wndproc
            self._hinst = win32gui.GetModuleHandle(None)
            self._class_name = f"ADAWhiteFlash_{uuid.uuid4().hex}"

            wc = win32gui.WNDCLASS()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = self._hinst
            wc.lpszClassName = self._class_name
            wc.hbrBackground = white_brush
            win32gui.RegisterClass(wc)

            ex_style = (
                win32con.WS_EX_TOPMOST
                | win32con.WS_EX_TOOLWINDOW
                | getattr(win32con, "WS_EX_NOACTIVATE", 0x08000000)
            )
            style = win32con.WS_POPUP | win32con.WS_VISIBLE
            self._hwnd = win32gui.CreateWindowEx(
                ex_style,
                self._class_name,
                "ADA Screen Flash",
                style,
                x,
                y,
                w,
                h,
                0,
                0,
                self._hinst,
                None,
            )
            win32gui.SetWindowPos(
                self._hwnd,
                win32con.HWND_TOPMOST,
                x,
                y,
                w,
                h,
                win32con.SWP_SHOWWINDOW | win32con.SWP_NOACTIVATE,
            )
            win32gui.UpdateWindow(self._hwnd)
            win32gui.RedrawWindow(
                self._hwnd,
                None,
                None,
                win32con.RDW_INVALIDATE | win32con.RDW_UPDATENOW | win32con.RDW_ERASE | win32con.RDW_ALLCHILDREN,
            )
            self.active = True
            self.pump()
        except Exception as e:
            app_logger.debug(f"[TamperNotifier] White screen flash overlay unavailable: {e}")
            self._cleanup()
        return self

    def pump(self) -> None:
        if not self.active or self._win32gui is None:
            return
        try:
            self._win32gui.PumpWaitingMessages()
        except Exception:
            pass

    def _cleanup(self) -> None:
        win32gui = self._win32gui
        if self._hwnd and win32gui is not None:
            try:
                win32gui.DestroyWindow(self._hwnd)
            except Exception:
                pass
            try:
                win32gui.PumpWaitingMessages()
            except Exception:
                pass
        self._hwnd = None

        if self._class_name and win32gui is not None:
            try:
                win32gui.UnregisterClass(self._class_name, self._hinst)
            except Exception:
                pass
        self._class_name = None
        self.active = False

        if self._prev_brightness is not None:
            prev = self._prev_brightness
            self._prev_brightness = None
            _set_monitor_brightness(prev)

    def __exit__(self, exc_type, exc, tb) -> None:
        self._cleanup()


def capture_webcam_snapshot(
    force_flash: Optional[bool] = None,
    ignore_env_gate: bool = False,
) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """Captures one JPEG webcam snapshot with adaptive white-screen flash in dark environments."""
    flash_cfg = _get_flash_config()
    flash_mode = flash_cfg["mode"]
    threshold = flash_cfg["threshold"]
    warmup_ms = flash_cfg["warmup_ms"]
    meta: Dict[str, Any] = {
        "source": "none",
        "flash_mode": flash_mode,
        "flash_threshold": threshold,
        "flash_triggered": False,
        "brightness_boosted": False,
    }

    cached_bytes: Optional[bytes] = None
    cached_luma: Optional[float] = None
    if not ignore_env_gate:
        try:
            from backend.vision.face_identity import face_identity

            if face_identity._latest_frame_bytes and (time.time() - float(face_identity._latest_frame_ts or 0.0)) <= 5.0:
                cached_bytes = bytes(face_identity._latest_frame_bytes)
                cached_luma = _compute_jpeg_brightness(cached_bytes)
                can_reflash = os.getenv("ADA_AWAY_CAPTURE_WEBCAM", "0").strip() == "1"
                needs_flash = (
                    force_flash is True
                    or (
                        force_flash is not False
                        and (flash_mode == "always" or (flash_mode == "auto" and cached_luma is not None and cached_luma < threshold))
                    )
                )
                if not needs_flash or not can_reflash:
                    meta.update({
                        "source": "face_identity_cache",
                        "brightness": cached_luma,
                        "ambient_brightness": cached_luma,
                        "bytes": len(cached_bytes),
                    })
                    return cached_bytes, meta
        except Exception:
            pass

    if not ignore_env_gate and os.getenv("ADA_AWAY_CAPTURE_WEBCAM", "0").strip() != "1":
        return None, meta

    cap = None
    try:
        import cv2

        cap = cv2.VideoCapture(0)
        if not cap or not cap.isOpened():
            if cached_bytes:
                meta.update({"source": "face_identity_cache", "brightness": cached_luma, "bytes": len(cached_bytes)})
                return cached_bytes, meta
            return None, meta

        ambient_frame = None
        for _ in range(3):
            ok, f = cap.read()
            if ok and f is not None:
                ambient_frame = f
        if ambient_frame is None:
            if cached_bytes:
                meta.update({"source": "face_identity_cache", "brightness": cached_luma, "bytes": len(cached_bytes)})
                return cached_bytes, meta
            return None, meta

        ambient_luma = _compute_frame_brightness(ambient_frame)
        if force_flash is True:
            should_flash = True
        elif force_flash is False or flash_mode == "off":
            should_flash = False
        elif flash_mode == "always":
            should_flash = True
        else:
            should_flash = ambient_luma < threshold

        chosen_frame = ambient_frame
        final_luma = ambient_luma
        flash_triggered = False
        brightness_boosted = False

        if should_flash:
            with ScreenFlashOverlay(boost_brightness=True) as flash:
                flash_triggered = flash.active
                brightness_boosted = flash.brightness_boosted
                start = time.monotonic()
                settle_sec = min(0.18, warmup_ms / 1000.0)
                while (time.monotonic() - start) < settle_sec:
                    flash.pump()
                    time.sleep(0.03)

                warmup_sec = warmup_ms / 1000.0
                hard_cap_sec = warmup_sec + 1.2
                post_reads = 0
                best_frame = None
                best_luma = -1.0
                latest_frame = None
                latest_luma = -1.0
                while post_reads < 3 or (time.monotonic() - start) < warmup_sec:
                    if (time.monotonic() - start) >= hard_cap_sec:
                        break
                    flash.pump()
                    ok, f = cap.read()
                    if ok and f is not None:
                        post_reads += 1
                        luma = _compute_frame_brightness(f)
                        latest_frame = f
                        latest_luma = luma
                        if luma <= 220.0 and luma >= best_luma:
                            best_frame = f
                            best_luma = luma
                    time.sleep(0.03)

                if best_frame is not None:
                    chosen_frame = best_frame
                    final_luma = best_luma
                elif latest_frame is not None:
                    chosen_frame = latest_frame
                    final_luma = latest_luma

        enc_ok, buf = cv2.imencode(".jpg", chosen_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not enc_ok:
            return None, meta
        jpeg_bytes = bytes(buf.tobytes())
        h, w = getattr(chosen_frame, "shape", (0, 0))[:2]
        meta.update({
            "source": "webcam",
            "size": f"{w}x{h}" if w and h else "unknown",
            "ambient_brightness": ambient_luma,
            "brightness": final_luma,
            "flash_triggered": flash_triggered,
            "brightness_boosted": brightness_boosted,
            "bytes": len(jpeg_bytes),
        })
        return jpeg_bytes, meta
    except Exception as e:
        app_logger.debug(f"[TamperNotifier] Optional webcam capture skipped: {e}")
        if cached_bytes:
            meta.update({"source": "face_identity_cache", "brightness": cached_luma, "bytes": len(cached_bytes)})
            return cached_bytes, meta
        return None, meta
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass


def _try_capture_optional_webcam_frame() -> Optional[bytes]:
    """Reuses a fresh cached FaceIdentity frame, or snaps 1 frame ONLY when ADA_AWAY_CAPTURE_WEBCAM=1."""
    data, _ = capture_webcam_snapshot()
    return data


class TamperNotifier:
    """Cooldown-gated local logger and outbound alert dispatcher for Away Guard."""

    def __init__(
        self,
        channels: Optional[List[AlertChannel]] = None,
        log_path: Optional[str] = None,
        cooldown_seconds: Optional[float] = None,
    ):
        self.channels: List[AlertChannel] = list(channels) if channels is not None else [TelegramAlertChannel()]
        self.log_path = str(log_path or DEFAULT_TAMPER_LOG)
        default_cd = float(os.getenv("ADA_TAMPER_COOLDOWN_SEC", "180") or "180")
        self.cooldown_seconds = float(cooldown_seconds if cooldown_seconds is not None else default_cd)
        self._last_sent: Dict[str, float] = {}
        self._lock = threading.Lock()

    def register_channel(self, channel: AlertChannel) -> None:
        self.channels.append(channel)

    def configured_channels(self) -> List[str]:
        return [ch.name for ch in self.channels if ch.is_configured]

    def status(self) -> Dict[str, Any]:
        flash_cfg = _get_flash_config()
        return {
            "channels": [{"name": ch.name, "configured": ch.is_configured} for ch in self.channels],
            "cooldown_seconds": self.cooldown_seconds,
            "webcam_capture_enabled": os.getenv("ADA_AWAY_CAPTURE_WEBCAM", "0").strip() == "1",
            "flash_mode": flash_cfg["mode"],
            "flash_threshold": flash_cfg["threshold"],
            "flash_warmup_ms": flash_cfg["warmup_ms"],
        }

    def _persist(self, record: Dict[str, Any]) -> None:
        try:
            Path(self.log_path).parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as e:
            app_logger.debug(f"[TamperNotifier] Failed persisting alert: {e}")

    def notify(
        self,
        event_kind: str,
        title: str,
        message: str,
        *,
        dedup_key: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        allow_webcam_check: bool = True,
        force: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        now = float(now_ts if now_ts is not None else time.time())
        key = (dedup_key or event_kind or "tamper").lower().strip()

        with self._lock:
            last_t = self._last_sent.get(key, 0.0)
            if not force and last_t and (now - last_t) < self.cooldown_seconds:
                return {
                    "event_kind": event_kind,
                    "suppressed": True,
                    "reason": "cooldown",
                    "delivered": False,
                    "channels": [],
                }
            self._last_sent[key] = now

        img = image_bytes
        if img is None and allow_webcam_check:
            img = _try_capture_optional_webcam_frame()

        channel_results: List[Dict[str, Any]] = []
        any_delivered = False
        for ch in self.channels:
            if not ch.is_configured:
                channel_results.append({"channel": ch.name, "status": "unconfigured", "delivered": False})
                continue
            res = ch.send(title=title, message=message, image_bytes=img)
            channel_results.append(res)
            if res.get("delivered"):
                any_delivered = True

        ts_label = datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S")
        record = {
            "alert_id": f"alt_{uuid.uuid4().hex[:10]}",
            "timestamp": now,
            "time_label": ts_label,
            "event_kind": event_kind,
            "title": title,
            "message": message,
            "had_photo": bool(img),
            "delivered": any_delivered,
            "suppressed": False,
            "channels": channel_results,
        }
        self._persist(record)
        app_logger.warning(f"[TamperNotifier] {event_kind}: {title} (delivered={any_delivered}, channels={channel_results})")
        return record


tamper_notifier = TamperNotifier()
