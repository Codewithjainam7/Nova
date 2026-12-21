"""
ADA Mark VII — Context-Aware Focus Shield (Gaming Mode & Deep-Work Mode).
Detects active fullscreen games or IDE deep-work sessions, emits FOCUS_SHIELD_CHANGED events
so the 3D Three.js orb and webcam pause on the RTX 3050, manages reversible Android DND,
and conservatively classifies notifications via ProfileStore.
"""

import asyncio
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from backend.core.logger import app_logger


KNOWN_GAME_PROCESSES = {
    "valorant.exe", "valorant-win64-shipping.exe", "cs2.exe", "csgo.exe",
    "gta5.exe", "eldenring.exe", "cyberpunk2077.exe", "minecraft.windows.exe",
    "javaw.exe", "robloxplayerbeta.exe", "forzahorizon5.exe", "fc24.exe", "fc25.exe",
    "cod.exe", "r5apex.exe", "fortniteclient-win64-shipping.exe", "bgmi.exe",
    "re2.exe", "re3.exe", "re4.exe", "re5.exe", "re6.exe", "re7.exe",
    "re8.exe", "re9.exe", "biohazard.exe",
}

LOCK_SCREEN_PROCESSES = {"lockapp.exe", "logonui.exe"}

KNOWN_IDE_PROCESSES = {
    "code.exe", "idea64.exe", "pycharm64.exe", "studio64.exe",
    "devenv.exe", "cursor.exe", "windsurf.exe", "antigravity.exe",
}

URGENT_NOTIFICATION_KEYWORDS = (
    "urgent", "emergency", "asap", "call me", "pick up", "important", "meeting now", "deadline",
)

PROMO_NOTIFICATION_KEYWORDS = (
    "sale", "% off", "discount", "offer expires", "promo", "coupon", "subscribe now", "newsletter",
)


class FocusShieldManager:
    """Monitors foreground window / GPU state and coordinates RTX 3050 resource & notification protection."""

    def __init__(self, activity_log_path: Optional[str] = None):
        from collections import deque
        from pathlib import Path
        self.mode: str = "normal"  # normal | gaming | deep_work
        self.override: str = "auto"  # auto | normal | gaming | deep_work
        self.active_process: str = ""
        self.active_title: str = ""
        self.is_fullscreen: bool = False
        self.auto_dnd_enabled: bool = os.getenv("ADA_FOCUS_AUTO_DND", "0").strip() == "1"
        self._prev_zen_mode: Optional[str] = None
        self._running: bool = False
        self._task: Optional[asyncio.Task] = None
        self._lock = threading.Lock()
        self.suppressed_queue: List[Dict[str, Any]] = []
        self._explicit_activity_log = activity_log_path is not None
        self.activity_log_path = str(activity_log_path or (Path.home() / ".ada" / "activity_events.jsonl"))
        self.recent_events = deque(maxlen=250)
        self._last_recorded_signature: Tuple[str, str] = ("", "")
        self._last_seen_proc: str = ""

    @staticmethod
    def get_foreground_info() -> Tuple[str, str, bool]:
        """Returns (process_name_lower, window_title, is_fullscreen_covering_monitor)."""
        if sys.platform != "win32":
            return "", "", False
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return "", "", False

            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(max(1, length + 1))
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value or ""

            from ctypes import wintypes
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            if pid.value:
                try:
                    import psutil
                    proc_name = (psutil.Process(pid.value).name() or "").lower()
                except Exception:
                    pass

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            rect = RECT()
            is_fs = False
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                scr_w = user32.GetSystemMetrics(0)
                scr_h = user32.GetSystemMetrics(1)
                # Ignore desktop/explorer shell covering screen
                if w >= scr_w and h >= scr_h and proc_name not in ("explorer.exe", "shellexperiencehost.exe", "electron.exe"):
                    is_fs = True
            return proc_name, title, is_fs
        except Exception:
            return "", "", False

    @staticmethod
    def classify_window(proc_name: str, title: str, is_fullscreen: bool, gpu_util: float = 0.0) -> str:
        p = (proc_name or "").strip().lower()
        t = (title or "").strip().lower()

        if p in KNOWN_GAME_PROCESSES or (is_fullscreen and gpu_util >= 75.0):
            return "gaming"
        if p in KNOWN_IDE_PROCESSES or any(k in t for k in ("visual studio code", "intellij", "pycharm", "android studio")):
            return "deep_work"
        non_game_maximized = {
            "", "chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe",
            "explorer.exe", "electron.exe", "windowsterminal.exe", "powershell.exe",
            "cmd.exe", "spotify.exe", "whatsapp.exe", "telegram.exe", "discord.exe",
            "slack.exe", "notion.exe", "ms-teams.exe", "applicationframehost.exe",
            "shellexperiencehost.exe", "searchhost.exe", "lockapp.exe", "logonui.exe",
            "credentialuibroker.exe", "dwm.exe", "startmenuexperiencehost.exe",
            "taskmgr.exe", "msinfo32.exe", "crashreport.exe", "werfault.exe",
            "snippingtool.exe",
        }
        if is_fullscreen and p not in non_game_maximized:
            return "gaming"
        return "normal"

    def _record_activity_event(self, mode: str, proc: str, title: str, persist: bool = False):
        sig = (mode, proc)
        if sig == self._last_recorded_signature:
            return
        self._last_recorded_signature = sig
        safe_title = title[:120]
        try:
            from backend.context.window_observer import WindowObserver
            if WindowObserver.is_excluded_window(proc, title):
                safe_title = "[redacted]"
        except Exception:
            pass
        ev = {
            "timestamp": time.time(),
            "mode": mode,
            "process": proc,
            "title": safe_title,
        }
        self.recent_events.append(ev)
        if persist or self._explicit_activity_log:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.activity_log_path)), exist_ok=True)
                with open(self.activity_log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            except Exception:
                pass

    def evaluate_once(
        self,
        proc_name: Optional[str] = None,
        title: Optional[str] = None,
        is_fullscreen: Optional[bool] = None,
        gpu_util: float = 0.0,
        persist_event: bool = False,
    ) -> Tuple[bool, str]:
        """Recomputes active mode; returns (changed, current_mode)."""
        if self.override != "auto":
            new_mode = self.override
        else:
            if proc_name is None:
                p, t, fs = self.get_foreground_info()
            else:
                p, t, fs = proc_name, title or "", bool(is_fullscreen)
            self.active_process = p
            self.active_title = t
            self.is_fullscreen = fs
            new_mode = self.classify_window(p, t, fs, gpu_util=gpu_util)

        with self._lock:
            changed = new_mode != self.mode
            old_mode = self.mode
            self.mode = new_mode

        self._record_activity_event(new_mode, self.active_process, self.active_title, persist=persist_event)
        if changed:
            if persist_event or proc_name is None:
                app_logger.info(f"[FocusShield] Mode transition: {old_mode} -> {new_mode} (proc={self.active_process})")
            if self.auto_dnd_enabled:
                self._sync_android_dnd(enable=(new_mode == "gaming"))
        return changed, new_mode

    def set_override(self, mode_or_auto: str) -> str:
        val = (mode_or_auto or "auto").strip().lower()
        if val not in ("auto", "normal", "gaming", "deep_work"):
            val = "auto"
        self.override = val
        if val != "auto":
            with self._lock:
                self.mode = val
        else:
            self.evaluate_once()
        return self.mode

    def _sync_android_dnd(self, enable: bool):
        """Reversibly toggles Android zen_mode via ADB only when explicit auto_dnd_enabled is set."""
        try:
            from backend.devices.core import DeviceManager
            dm = DeviceManager()
            devs = dm.get_connected_devices(auto_discover=False)
            if not devs:
                return
            target = devs[0]
            if enable:
                cur = subprocess.run(
                    [dm.adb_path, "-s", target, "shell", "settings", "get", "global", "zen_mode"],
                    capture_output=True, text=True, timeout=3
                )
                prev_val = (cur.stdout or "").strip()
                if prev_val in ("0", "1", "2", "3"):
                    self._prev_zen_mode = prev_val
                subprocess.run([dm.adb_path, "-s", target, "shell", "settings", "put", "global", "zen_mode", "1"], capture_output=True, timeout=3)
            elif self._prev_zen_mode is not None:
                subprocess.run([dm.adb_path, "-s", target, "shell", "settings", "put", "global", "zen_mode", self._prev_zen_mode], capture_output=True, timeout=3)
                self._prev_zen_mode = None
        except Exception as e:
            app_logger.debug(f"[FocusShield] DND sync skipped: {e}")

    def classify_notification(self, sender: str, platform: str, message: str) -> Dict[str, Any]:
        """
        Conservatively decides whether to show notification during Focus Shield.
        Returns priority='vip'|'urgent'|'normal'|'queued'|'promotional' and allow_island=True|False.
        """
        msg_low = (message or "").lower()
        sender_clean = (sender or "").strip()

        is_urgent = any(k in msg_low for k in URGENT_NOTIFICATION_KEYWORDS)
        is_promo = any(k in msg_low for k in PROMO_NOTIFICATION_KEYWORDS)

        is_vip = False
        try:
            from backend.memory.profile_store import profile_store
            res = profile_store.resolve_entity(sender_clean, platform=platform)
            if res.get("matched"):
                is_vip = True
        except Exception:
            pass

        if self.mode == "normal":
            return {"priority": "vip" if is_vip else "normal", "allow_island": True}

        # During gaming: keep VIP & urgent visible; queue promos & non-VIP chatter cleanly.
        # During deep_work (IDE/coding): queue promo spam, allow normal minimized Island app icons through.
        if is_vip:
            return {"priority": "vip", "allow_island": True}
        if is_urgent and not is_promo:
            return {"priority": "urgent", "allow_island": True}
        if self.mode == "deep_work" and not is_promo:
            return {"priority": "normal", "allow_island": True}

        item = {
            "sender": sender_clean,
            "platform": platform,
            "message": message,
            "priority": "promotional" if is_promo else "queued",
            "timestamp": time.time(),
        }
        self.suppressed_queue.append(item)
        if len(self.suppressed_queue) > 50:
            self.suppressed_queue = self.suppressed_queue[-50:]
        return {"priority": item["priority"], "allow_island": False}

    def drain_queued_notifications(self) -> List[Dict[str, Any]]:
        items = list(self.suppressed_queue)
        self.suppressed_queue.clear()
        return items

    async def _check_away_guard_and_alert(self, prev_proc: str, events_manager=None):
        """When Away Guard is armed, dispatches cooldown-gated Telegram/local tamper alerts and ETA overdue notices."""
        try:
            from backend.core.away_mode import away_mode_manager
            from backend.security.tamper_notifier import tamper_notifier
            st = away_mode_manager.get_state()
            if not st.enabled or not st.armed_guard:
                return

            overdue = away_mode_manager.check_overdue()
            if overdue is not None:
                alert = await asyncio.to_thread(
                    tamper_notifier.notify,
                    "away_eta_overdue",
                    "Away Guard Still Armed (ETA Passed)",
                    f"Your {overdue['eta_minutes']:g}m ETA has passed ({overdue['elapsed_minutes']:g}m elapsed). Away Guard remains armed until you return and say 'I'm back'.",
                    dedup_key="away_eta_overdue",
                    allow_webcam_check=False,
                )
                away_mode_manager.record_tamper_alert(alert)

            cur_proc = (self.active_process or "").lower().strip()
            if not cur_proc or cur_proc == prev_proc:
                return

            event_kind = None
            alert_title = ""
            alert_msg = ""
            suspicious_tools = {"crashreport.exe", "werfault.exe", "msinfo32.exe", "dxdiag.exe", "taskmgr.exe", "regedit.exe"}

            if self.mode == "gaming" or cur_proc in KNOWN_GAME_PROCESSES or (cur_proc.startswith("re") and cur_proc.endswith(".exe") and cur_proc[2:-4].isdigit()):
                event_kind = "game_launch"
                alert_title = f"Game Activity Detected: {cur_proc}"
                alert_msg = f"'{cur_proc}' ({self.active_title[:80] or 'fullscreen'}) became active while Away Guard was armed."
            elif cur_proc in suspicious_tools:
                event_kind = "diagnostic_tool"
                alert_title = f"System/Crash Tool Opened: {cur_proc}"
                alert_msg = f"'{cur_proc}' ({self.active_title[:80] or 'window'}) was opened while Away Guard was armed."
            elif prev_proc in LOCK_SCREEN_PROCESSES and cur_proc not in LOCK_SCREEN_PROCESSES:
                event_kind = "session_unlock"
                alert_title = "Laptop Unlocked While Away"
                alert_msg = f"Screen unlocked directly into '{cur_proc}' ({self.active_title[:80] or 'desktop'}) while Away Guard was armed."

            if event_kind:
                alert = await asyncio.to_thread(
                    tamper_notifier.notify,
                    event_kind,
                    alert_title,
                    alert_msg,
                    dedup_key=f"{event_kind}:{cur_proc}",
                    allow_webcam_check=True,
                )
                if not alert.get("suppressed"):
                    away_mode_manager.record_tamper_alert(alert)
                    if events_manager:
                        await events_manager.broadcast(json.dumps({
                            "type": "AWAY_TAMPER_ALERT",
                            "payload": alert,
                        }))
        except Exception as e:
            app_logger.debug(f"[FocusShield] Away guard check skipped: {e}")

    async def _loop(self, events_manager=None, interval_seconds: float = 3.0):
        while self._running:
            try:
                prev_proc = (self._last_seen_proc or "").lower().strip()
                changed, mode = await asyncio.to_thread(self.evaluate_once, None, None, None, 0.0, True)
                self._last_seen_proc = (self.active_process or "").lower().strip()
                if changed and events_manager:
                    await events_manager.broadcast(json.dumps({
                        "type": "FOCUS_SHIELD_CHANGED",
                        "payload": self.get_status(),
                    }))
                await self._check_away_guard_and_alert(prev_proc=prev_proc, events_manager=events_manager)
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(interval_seconds)

    def start(self, events_manager=None, interval_seconds: float = 3.0):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(events_manager=events_manager, interval_seconds=interval_seconds))

    async def stop(self):
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
        self._task = None

    def get_status(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "override": self.override,
            "active_process": self.active_process,
            "active_title": self.active_title,
            "is_fullscreen": self.is_fullscreen,
            "auto_dnd_enabled": self.auto_dnd_enabled,
            "queued_notifications": len(self.suppressed_queue),
        }


focus_shield = FocusShieldManager()
