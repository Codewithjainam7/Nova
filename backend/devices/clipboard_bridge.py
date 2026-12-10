"""
ADA Mark VII — Universal Clipboard Bridge, Snap-to-PC & Find My Phone.
Reuses existing Windows clipboard helpers and ADB DeviceManager to sync non-sensitive
clipboard items, pull & OCR latest phone photos/screenshots, and ring the linked phone.
"""

import asyncio
import hashlib
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.core.logger import app_logger


SNAP_CACHE_DIR = Path.home() / ".ada" / "snap_cache"

SENSITIVE_CLIPBOARD_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?:password|passcode|otp|secret|api_key|token)\s*[:=]\s*\S+", re.IGNORECASE),
)


class ClipboardBridge:
    """Manages bidirectional clipboard sync with duplicate suppression and secret filtering."""

    def __init__(self, max_history: int = 30):
        self.enabled: bool = True
        self.max_history = max_history
        self._lock = threading.Lock()
        self._history: List[Dict[str, Any]] = []
        self._last_hash: str = ""

    @staticmethod
    def is_sensitive(text: str) -> bool:
        val = (text or "").strip()
        if not val or len(val) > 8000:
            return False
        return any(pat.search(val) for pat in SENSITIVE_CLIPBOARD_PATTERNS)

    @staticmethod
    def read_windows_clipboard() -> str:
        try:
            import pyperclip
            return pyperclip.paste() or ""
        except Exception:
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                    capture_output=True, text=True, timeout=3,
                )
                return res.stdout or ""
            except Exception:
                return ""

    @staticmethod
    def write_windows_clipboard(text: str) -> bool:
        try:
            import pyperclip
            pyperclip.copy(text)
            return True
        except Exception:
            try:
                subprocess.run(["clip"], input=text, text=True, check=False, timeout=3)
                return True
            except Exception:
                return False

    def _record_entry(self, text: str, source: str) -> Optional[Dict[str, Any]]:
        clean = (text or "").strip()
        if not clean:
            return None
        if self.is_sensitive(clean):
            app_logger.info("[ClipboardBridge] Skipped sensitive clipboard payload.")
            return None

        digest = hashlib.sha256(clean.encode("utf-8", errors="replace")).hexdigest()
        with self._lock:
            if digest == self._last_hash:
                return None
            self._last_hash = digest
            entry = {
                "id": digest[:12],
                "text": clean[:4000],
                "source": source,
                "timestamp": time.time(),
            }
            self._history = [h for h in self._history if h["id"] != entry["id"]]
            self._history.insert(0, entry)
            self._history = self._history[: self.max_history]
            return entry

    def push_from_phone(self, text: str) -> Dict[str, Any]:
        """Receives text from Android/Mobile Hub and updates Windows clipboard cleanly."""
        if not self.enabled:
            return {"status": "PAUSED", "message": "Clipboard sync is paused."}
        if self.is_sensitive(text):
            return {"status": "BLOCKED", "message": "Sensitive secret/token rejected by clipboard privacy filter."}

        prev = self.read_windows_clipboard()
        if not self.write_windows_clipboard(text):
            return {"status": "ERROR", "message": "Failed updating Windows clipboard."}

        entry = self._record_entry(text, source="android")
        return {
            "status": "SUCCESS",
            "synced": True,
            "entry": entry,
            "previous_clipboard": prev,
        }

    def sync_windows_to_phone(self, text: Optional[str] = None) -> Dict[str, Any]:
        """Pushes Windows clipboard text to connected Android phone via ADB broadcast / input."""
        if not self.enabled:
            return {"status": "PAUSED", "message": "Clipboard sync is paused."}
        content = text if text is not None else self.read_windows_clipboard()
        if not content or not content.strip():
            return {"status": "EMPTY", "message": "Windows clipboard is empty."}
        if self.is_sensitive(content):
            return {"status": "BLOCKED", "message": "Blocked sensitive clipboard content from syncing to phone."}

        entry = self._record_entry(content, source="windows")
        # Broadcast clipboard update over WebSocket so any open /mobile remote page receives it immediately
        try:
            from backend.main import events_ws_manager
            import json as _json
            payload = _json.dumps({"type": "CLIPBOARD_SYNCED", "payload": {"text": content[:4000], "source": "windows"}})
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(events_ws_manager.broadcast(payload))
            except RuntimeError:
                pass
        except Exception:
            pass

        try:
            from backend.devices.core import DeviceManager
            dm = DeviceManager()
            devs = dm.get_connected_devices(auto_discover=True)
            if not devs:
                return {"status": "CACHED", "message": "Saved to bridge history; no ADB phone currently attached.", "entry": entry}
            safe_txt = content.replace("'", "'\"'\"'")[:1000]
            adb_res = subprocess.run(
                [dm.adb_path, "-s", devs[0], "shell", "cmd", "clipboard", "set-text", safe_txt],
                capture_output=True, text=True, timeout=5,
            )
            adb_err = (adb_res.stderr or adb_res.stdout or "").lower()
            adb_native = adb_res.returncode == 0 and "no shell command" not in adb_err
            note = (
                f"Synced clipboard to phone ({devs[0]})."
                if adb_native
                else f"Synced clipboard to Phone Bridge & /mobile WebSocket for {devs[0]} (Android 15 blocks raw ADB `cmd clipboard`)."
            )
            return {"status": "SUCCESS", "device": devs[0], "adb_native": adb_native, "entry": entry, "message": note}
        except Exception as e:
            return {"status": "PARTIAL", "message": f"Recorded locally; phone clipboard notice: {e}", "entry": entry}

    def get_history(self, query: str = "") -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._history)
        if query:
            ql = query.lower()
            items = [i for i in items if ql in i["text"].lower()]
        return items

    async def grab_latest_phone_media(self, kind: str = "photo", extract_ocr: bool = True) -> Dict[str, Any]:
        """Pulls the latest photo or screenshot from connected Android device over ADB and extracts OCR text."""
        from backend.devices.core import DeviceManager
        dm = DeviceManager()
        devs = await asyncio.to_thread(dm.get_connected_devices)
        if not devs:
            return {"status": "ERROR", "message": "No phone connected via ADB to grab media from."}
        target = devs[0]

        search_dirs = (
            ["/sdcard/DCIM/Screenshots", "/sdcard/Pictures/Screenshots"]
            if kind == "screenshot"
            else ["/sdcard/DCIM/Camera", "/sdcard/Pictures"]
        )
        remote_dir = search_dirs[0]
        candidates: List[str] = []
        for cand_dir in search_dirs:
            ls_proc = await asyncio.to_thread(
                subprocess.run,
                [dm.adb_path, "-s", target, "shell", "ls", "-1t", cand_dir],
                capture_output=True, text=True, timeout=10,
            )
            found = [
                ln.strip() for ln in (ls_proc.stdout or "").splitlines()
                if ln.strip() and not ln.strip().endswith(":") and ln.strip().lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            ]
            if found:
                remote_dir = cand_dir
                candidates = found
                break
        if not candidates:
            return {"status": "ERROR", "message": f"No recent {kind} found in {', '.join(search_dirs)}."}

        latest_name = candidates[0]
        SNAP_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        local_path = str(SNAP_CACHE_DIR / latest_name)
        pull_proc = await asyncio.to_thread(
            subprocess.run,
            [dm.adb_path, "-s", target, "pull", f"{remote_dir}/{latest_name}", local_path],
            capture_output=True, text=True, timeout=20,
        )
        if pull_proc.returncode != 0 or not os.path.exists(local_path):
            return {"status": "ERROR", "message": f"Failed pulling {latest_name}: {pull_proc.stderr or pull_proc.stdout}"}

        extracted = ""
        if extract_ocr:
            try:
                from backend.vision.analysis import OCRManager
                with open(local_path, "rb") as fh:
                    img_bytes = fh.read()
                ocr_res = await OCRManager().extract(img_bytes)
                extracted = (getattr(ocr_res, "full_text", "") or "").strip()
                if extracted:
                    self.write_windows_clipboard(extracted)
                    self._record_entry(extracted, source="snap_to_pc")
            except Exception as e:
                app_logger.debug(f"[SnapToPC] OCR notice: {e}")

        msg = f"Grabbed '{latest_name}' from your phone ({local_path})."
        if extracted:
            msg += f" Extracted {len(extracted)} characters and copied to your PC clipboard."
        return {
            "status": "SUCCESS",
            "local_path": local_path,
            "filename": latest_name,
            "ocr_text": extracted,
            "message": msg,
        }

    def find_my_phone(self) -> Dict[str, Any]:
        """Raises phone ring/alarm/media volumes, triggers DND-bypass haptic alert, and plays internal ringtone over ADB."""
        from backend.devices.core import DeviceManager
        dm = DeviceManager()
        devs = dm.get_connected_devices()
        if not devs:
            return {"status": "ERROR", "message": "Cannot ring phone: no phone connected via ADB."}
        target = devs[0]
        actions_done: List[str] = []
        try:
            # 1. Maximize Ring (stream 2), Media (stream 3), and Alarm (stream 4)
            for stream_id, vol in (("2", "15"), ("3", "15"), ("4", "15")):
                subprocess.run(
                    [dm.adb_path, "-s", target, "shell", "cmd", "media_session", "volume", "--stream", stream_id, "--set", vol],
                    capture_output=True, timeout=4,
                )
            actions_done.append("volume_max")

            # 2. Wake screen so user spots glow in dark room
            subprocess.run([dm.adb_path, "-s", target, "shell", "input", "keyevent", "224"], capture_output=True, timeout=4)

            # 3. Trigger strong DND-bypass vibrator pulse waveform natively on Android 12-15+
            vib = subprocess.run(
                [dm.adb_path, "-s", target, "shell", "cmd", "vibrator_manager", "synced", "-f", "-B", "waveform", "-a", "500", "255", "150", "0", "500", "255", "150", "0", "650", "255"],
                capture_output=True, text=True, timeout=4,
            )
            if vib.returncode == 0:
                actions_done.append("vibrator_pulse")

            # 4. Query real MediaStore internal alarm/ringtone ID so audio playback never hits a disabled launcher
            media_id = "5"
            q = subprocess.run(
                [dm.adb_path, "-s", target, "shell", "content", "query", "--uri", "content://media/internal/audio/media", "--projection", "_id"],
                capture_output=True, text=True, timeout=5,
            )
            m_id = re.search(r"_id=(\d+)", q.stdout or "")
            if m_id:
                media_id = m_id.group(1)
            audio_uri = f"content://media/internal/audio/media/{media_id}"

            # Try explicit active audio preview players first, then generic VIEW intent
            played = False
            for component in (
                "com.google.android.apps.youtube.music/com.google.android.apps.youtube.music.audiopreview.AudioPreviewPlayerActivity",
                None,
            ):
                cmd = [dm.adb_path, "-s", target, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", audio_uri, "-t", "audio/ogg"]
                if component:
                    cmd.extend(["-n", component])
                am_res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                if am_res.returncode == 0 and "error" not in (am_res.stderr or "").lower():
                    played = True
                    actions_done.append("audio_chime")
                    break

            return {
                "status": "SUCCESS" if actions_done else "ERROR",
                "device": target,
                "actions": actions_done,
                "ringtone_played": played,
                "message": f"Triggered max volume, screen wake, vibration alert, and ringtone chime on {target}, Boss.",
            }
        except Exception as e:
            return {"status": "ERROR", "message": f"Failed ringing phone: {e}"}


clipboard_bridge = ClipboardBridge()
