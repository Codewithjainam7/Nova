"""Secure 2-way Telegram Bot Command Bridge (long polling, strictly locked to TELEGRAM_CHAT_ID).

Works globally with zero public tunnel or port forwarding by polling Telegram's `getUpdates` API.
Only messages matching the exact configured `TELEGRAM_CHAT_ID` are processed; all other senders
are silently ignored and logged.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.core.logger import app_logger
from backend.desktop.windows_maintenance import (
    capture_desktop_screenshot_jpeg,
    check_windows_updates,
    close_desktop_app,
    format_network_status_text,
    format_recent_files_text,
    format_running_apps_text,
    format_time_date_text,
    format_update_install_status,
    handle_brightness_command,
    handle_media_command,
    handle_volume_command,
    is_brightness_command,
    is_close_app_command,
    is_install_updates_command,
    is_media_command,
    is_network_status_query,
    is_recent_files_query,
    is_sleep_command,
    is_time_date_query,
    is_update_progress_query,
    is_volume_command,
    is_wake_screen_command,
    is_windows_update_query,
    lock_workstation,
    open_settings_uri,
    read_update_install_status,
    resolve_single_settings_page,
    should_open_settings_for_updates,
    sleep_workstation,
    start_windows_updates_install,
    try_safe_math,
    wake_screen,
)


def _clean_for_telegram(text: str) -> str:
    """Keep Telegram replies crisp and readable without ugly raw markdown glitches."""
    out = (text or "").strip()
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", out)
    out = re.sub(r"`([^`]+)`", r"\1", out)
    return out.strip() or "Done, Boss."


def _chunk_text(text: str, limit: int = 3900) -> List[str]:
    if len(text) <= limit:
        return [text]
    chunks: List[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, limit)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    return [c for c in chunks if c]


def _format_laptop_status_text() -> str:
    import psutil

    lines = ["ADA Live Laptop Status"]
    try:
        bat = psutil.sensors_battery()
        if bat is not None:
            plug = "Charging / Plugged in" if bat.power_plugged else "On battery"
            secs_left = ""
            if not bat.power_plugged and bat.secsleft and bat.secsleft > 0:
                hrs, rem = divmod(int(bat.secsleft), 3600)
                mins = rem // 60
                secs_left = f" (~{hrs}h {mins}m left)" if hrs else f" (~{mins}m left)"
            lines.append(f"Battery: {bat.percent:.0f}% ({plug}){secs_left}")
        else:
            lines.append("Battery: No battery sensor reported (AC/desktop)")
    except Exception:
        lines.append("Battery: Unavailable")

    try:
        cpu = psutil.cpu_percent(interval=0.2)
        vm = psutil.virtual_memory()
        lines.append(f"CPU: {cpu:.1f}%")
        lines.append(f"RAM: {vm.percent:.1f}% ({vm.used / (1024**3):.1f} / {vm.total / (1024**3):.1f} GB)")
    except Exception:
        pass

    try:
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in (part.opts or "").lower() or not part.fstype:
                continue
            try:
                du = psutil.disk_usage(part.mountpoint)
                label = part.device.rstrip("\\")
                lines.append(f"Disk ({label}): {du.free / (1024**3):.1f} GB free / {du.total / (1024**3):.1f} GB ({du.percent:.0f}% used)")
            except Exception:
                continue
    except Exception:
        pass

    try:
        uptime_sec = max(0, int(time.time() - psutil.boot_time()))
        days, rem = divmod(uptime_sec, 86400)
        hrs, rem = divmod(rem, 3600)
        mins = rem // 60
        if days:
            lines.append(f"Uptime: {days}d {hrs}h {mins}m")
        else:
            lines.append(f"Uptime: {hrs}h {mins}m")
    except Exception:
        pass

    try:
        from backend.core.focus_shield import FocusShieldManager

        proc, title, _ = FocusShieldManager().get_foreground_info()
        if proc:
            active_lbl = f"{proc}" + (f" ({title[:48]})" if title else "")
            lines.append(f"Active app: {active_lbl}")
    except Exception:
        pass

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
        finally:
            s.close()
        if local_ip:
            lines.append(f"Local IP: {local_ip}")
    except Exception:
        pass

    try:
        from backend.core.away_mode import away_mode_manager

        st = away_mode_manager.get_state()
        if st.enabled:
            eta = f" (ETA {st.eta_minutes:g}m)" if st.eta_minutes else ""
            lines.append(f"Away Guard: ARMED{eta} | Alerts: {len(st.tamper_alerts)}")
        else:
            lines.append("Away Guard: Disarmed")
    except Exception:
        pass

    return "\n".join(lines)


def _is_laptop_status_query(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    if q in {
        "/status",
        "/battery",
        "status",
        "battery",
        "laptop battery",
        "laptop status",
        "check laptop status",
        "check status",
        "check pc status",
        "check my laptop status",
        "my laptop status",
        "pc status",
        "system status",
        "laptop health",
        "pc health",
        "ping",
        "battery kitni hai",
        "battery kitna hai",
        "battery batao",
        "charge kitna hai",
        "laptop status batao",
        "status batao",
        "pc status batao",
        "laptop kaisa hai",
    }:
        return True
    if any(k in q for k in (
        "battery kitni",
        "battery kitna",
        "charge kitni",
        "charge kitna",
        "laptop ka status",
        "status bata",
        "battery bata",
        "kitni battery",
        "kitna charge",
        "laptop percentage",
        "laptop battery",
        "battery percentage",
        "battery level",
        "pc battery",
        "charge left",
        "charging status",
        "laptop status",
        "pc status",
        "system status",
        "how is my laptop",
        "how's my laptop",
        "how is my pc",
        "how's my pc",
        "disk space",
        "storage left",
        "ram usage",
        "memory usage",
        "laptop uptime",
        "pc uptime",
    )):
        return True
    if "percentage" in q and any(d in q for d in ("laptop", "pc", "battery", "charge")):
        return True
    if "status" in q and any(d in q for d in ("laptop", "pc", "system")) and "update" not in q:
        return True
    return False


_COLOR_WORDS = {
    "red", "green", "blue", "cyan", "yellow", "purple", "violet",
    "magenta", "orange", "pink", "white", "black", "grey", "gray",
    "default", "normal", "matrix", "neon", "gold", "lime", "aqua",
}


def _is_terminal_theme_text(text: str) -> bool:
    q = (text or "").lower()
    return any(t in q for t in ("terminal", "cmd", "command prompt", "powershell")) and any(
        k in q for k in ("font", "colour", "color", "theme", "background", "bg", "scheme", "opacity", "wallpaper")
    )


def _is_approval_word(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {"yes", "yes proceed", "proceed", "approve", "approved", "confirm", "haan", "ha", "haan karo", "kar do", "cancel", "abort", "no", "deny", "mat karo", "nahi", "ruko"}


def is_hinglish_query(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip())
    if re.search(r"[\u0900-\u097F]", text or ""):
        return True
    markers = (
        "kitni", "kitna", "karo", "batao", "bhejo", "roko", "chalao", "agla", "pichla",
        "band", "kholo", "kisi ne", "kisne", "kya hua", "aaj ki", "ja raha", "jaa raha",
        "wapas", "dhyan", "awaaz", "gaana", "chhuya", "haan", "nahi",
    )
    return any(re.search(rf"\b{re.escape(m)}\b", q) for m in markers)


def _is_confusion_followup(text: str) -> bool:
    raw = (text or "").strip()
    if raw and set(raw) <= {"?", "!"}:
        return True
    q = re.sub(r"\s+", " ", raw.lower().rstrip(".!?"))
    return q in {"huh", "what", "why", "what happened", "what did you do", "repeat", "explain", "elaborate"}


def _is_screenshot_command(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "/screenshot",
        "/screen",
        "screenshot",
        "take screenshot",
        "take a screenshot",
        "send screenshot",
        "send a screenshot",
        "show screen",
        "show my screen",
        "capture screen",
        "screen capture",
        "ss",
        "screenshot bhejo",
        "screen bhejo",
        "screen dikhao",
        "screenshot lo",
        "ss bhejo",
    }


def _is_webcam_photo_command(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "/photo",
        "/cam",
        "/camera",
        "photo",
        "take photo",
        "take a photo",
        "send photo",
        "send a photo",
        "webcam photo",
        "camera photo",
        "snap photo",
        "snap a photo",
        "take picture",
        "take a picture",
        "who is at my laptop",
        "who's at my laptop",
        "who is using my laptop",
        "who's using my laptop",
        "check camera",
        "check webcam",
        "photo bhejo",
        "photo lo",
        "camera check karo",
        "kaun baitha hai",
        "laptop pe kaun hai",
    }


def _is_running_apps_command(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "/apps",
        "/processes",
        "apps",
        "running apps",
        "open apps",
        "top apps",
        "top processes",
        "processes",
        "what is open",
        "whats open",
        "what's open",
        "what is running",
        "whats running",
        "what's running",
        "active window",
        "kaunse apps khule hain",
        "kaun se apps khule",
        "kya khula hai",
        "kya chal raha hai",
        "apps dikhao",
    }


def _is_lock_command(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "/lock",
        "lock",
        "lock laptop",
        "lock my laptop",
        "lock pc",
        "lock my pc",
        "lock screen",
        "lock the laptop",
        "lock the pc",
        "laptop lock karo",
        "pc lock karo",
        "screen lock karo",
        "lock karo",
        "lock kar do",
    }


def _help_text() -> str:
    return (
        "ADA Command Link (2-Way Ready)\n\n"
        "Instant laptop controls (work 24/7, zero API quota needed):\n"
        "/status — Battery, CPU, RAM, all drives, IP, active app & Away Guard\n"
        "/updates — Check real Windows Software + Driver updates\n"
        "/drivers — Same live scan focusing on drivers & optional updates\n"
        "/updateall — Start downloading & installing Software + Driver updates (via Settings UI + UAC)\n"
        "/updateprogress — Check live progress/result of an active update install\n"
        "/network — Wi-Fi name, signal, local IP & internet latency\n"
        "/screenshot — Capture & send your current laptop screen\n"
        "/photo — Snap webcam photo (auto white screen flash in dark rooms)\n"
        "/apps — Active window & top running apps\n"
        "/files — Recent Downloads (or say 'files on desktop')\n"
        "/lock — Lock laptop screen immediately\n"
        "/sleep — Put laptop to sleep\n"
        "/menu — Open tap-button quick panel\n"
        "/skydive <cmd> — Control desktop/browser live via Dimitrescu\n"
        "/away [mins] — Arm Away Guard (e.g. /away 30)\n"
        "/back — Disarm Away Guard & get summary\n"
        "/audit — Check if anyone touched your laptop\n"
        "/voices — List NOVA squad agents & voice engines\n"
        "/help — Show this menu\n\n"
        "You can also send a Telegram VOICE NOTE and I'll transcribe & execute it!\n\n"
        "Natural commands also work offline:\n"
        "- Mute / unmute / set volume to 40% / volume up / down\n"
        "- Set brightness to 70% / dim screen / full brightness\n"
        "- Pause music / next song / previous song\n"
        "- Close notepad / close chrome / open Wi-Fi settings\n"
        "- What time is it / calculate 15% of 2400\n"
        "- Did anyone use my laptop in my absence\n"
        "- I am going for 30 minutes take care of my laptop / I'm back\n\n"
        "Open-ended Q&A, coding, drafting & multi-agent tasks automatically rotate across available cloud models.\n"
        "Hindi / Hinglish examples: 'battery kitni hai', 'volume kam karo', 'brightness 50 karo', "
        "'gaana roko', 'agla gaana', 'laptop lock karo', 'kisi ne laptop use kiya kya', "
        "'main 30 min ke liye ja raha hoon', 'main wapas aa gaya'."
    )


_BOT_COMMANDS = [
    {"command": "menu", "description": "Open tap-button quick control panel"},
    {"command": "status", "description": "Battery, CPU, RAM, drives & Away Guard"},
    {"command": "skydive", "description": "Run live desktop/browser command"},
    {"command": "away", "description": "Arm Away Guard (e.g. /away 30)"},
    {"command": "back", "description": "Disarm Away Guard & summary"},
    {"command": "audit", "description": "Check laptop tamper/activity audit"},
    {"command": "voices", "description": "List NOVA agents & voices"},
    {"command": "updates", "description": "Check real Software + Driver updates"},
    {"command": "drivers", "description": "Check driver & optional updates"},
    {"command": "updateall", "description": "Start installing Software + Driver updates"},
    {"command": "updateprogress", "description": "Check update install progress/results"},
    {"command": "network", "description": "Wi-Fi SSID, signal, IP & internet check"},
    {"command": "screenshot", "description": "Send live desktop screenshot"},
    {"command": "photo", "description": "Snap webcam photo (auto flash in dark)"},
    {"command": "apps", "description": "Active window & top running apps"},
    {"command": "files", "description": "List recent Downloads"},
    {"command": "lock", "description": "Lock laptop immediately"},
    {"command": "help", "description": "List all Telegram commands"},
]


class TelegramBotBridge:
    """Secure 2-way Telegram long-polling command listener locked to TELEGRAM_CHAT_ID."""

    def __init__(
        self,
        bot_token: Optional[str] = None,
        allowed_chat_id: Optional[str] = None,
        command_runner: Optional[Callable[[str, str], Any]] = None,
    ):
        self._explicit_token = bot_token
        self._explicit_chat_id = allowed_chat_id
        self._command_runner = command_runner
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._offset: int = 0
        self.handled_count: int = 0
        self.rejected_count: int = 0
        self._last_exchange: Dict[str, Dict[str, Any]] = {}
        self._last_topic: Dict[str, str] = {}
        self._bg_tasks: set[asyncio.Task] = set()

    def _rewrite_contextual_followup(self, chat_id: str, raw: str) -> str:
        """Resolves short color/theme follow-ups like 'Change to blue' after a terminal theme request."""
        q = re.sub(r"\s+", " ", (raw or "").lower().strip().rstrip(".!?"))
        if not q:
            return raw
        if _is_terminal_theme_text(q):
            self._last_topic[chat_id] = "terminal_theme"
            return raw
        if _is_approval_word(q):
            return raw
        if self._last_topic.get(chat_id) == "terminal_theme" and len(q.split()) <= 6:
            m = re.match(
                r"^(?:(?:change|switch|set|make)(?:\s+(?:it|the|font|text|colour|color|background|bg|theme))*\s+(?:to|as)?\s*|to\s+)?([a-z]+)$",
                q,
            )
            if m and m.group(1) in _COLOR_WORDS:
                color = m.group(1)
                prop = "background colour" if any(w in q for w in ("background", "bg")) else "font colour"
                return f"Change the {prop} to {color} in terminal and cmd"
        if not _is_confusion_followup(raw):
            self._last_topic.pop(chat_id, None)
        return raw

    def _token(self) -> str:
        return (self._explicit_token if self._explicit_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()

    def _allowed_chat_id(self) -> str:
        return (self._explicit_chat_id if self._explicit_chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", "")).strip()

    @property
    def is_configured(self) -> bool:
        return bool(self._token() and self._allowed_chat_id())

    def _api_call(self, method: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Dict[str, Any]:
        token = self._token()
        if not token:
            return {"ok": False, "description": "unconfigured"}
        url = f"https://api.telegram.org/bot{token}/{method}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        else:
            req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _send_message_chunks(
        self,
        chat_id: str,
        text: str,
        buttons: Optional[List[List[Dict[str, str]]]] = None,
    ) -> bool:
        clean = _clean_for_telegram(text)
        chunks = _chunk_text(clean)
        ok_all = True
        for idx, chunk in enumerate(chunks):
            payload: Dict[str, Any] = {"chat_id": chat_id, "text": chunk}
            if buttons and idx == len(chunks) - 1:
                payload["reply_markup"] = {"inline_keyboard": buttons}
            try:
                res = self._api_call("sendMessage", payload, timeout=8.0)
                if not res.get("ok"):
                    ok_all = False
            except Exception as e:
                app_logger.warning(f"[TelegramBridge] Reply send failed: {type(e).__name__}: {str(e).replace(self._token(), '<REDACTED>')}")
                ok_all = False
        return ok_all

    def send_reply(
        self,
        chat_id: str,
        text: str,
        buttons: Optional[List[List[Dict[str, str]]]] = None,
    ) -> bool:
        return self._send_message_chunks(chat_id, text, buttons=buttons)

    def send_reply_with_buttons(
        self,
        chat_id: str,
        text: str,
        buttons: List[List[Dict[str, str]]],
    ) -> bool:
        return self._send_message_chunks(chat_id, text, buttons=buttons)

    def answer_callback_query(self, callback_query_id: str, text: str = "") -> bool:
        if not callback_query_id:
            return False
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:180]
        try:
            res = self._api_call("answerCallbackQuery", payload, timeout=6.0)
            return bool(res.get("ok"))
        except Exception:
            return False

    def edit_message_reply_markup_clear(self, chat_id: str, message_id: Optional[int]) -> None:
        if not message_id:
            return
        try:
            self._api_call(
                "editMessageReplyMarkup",
                {"chat_id": chat_id, "message_id": int(message_id), "reply_markup": {"inline_keyboard": []}},
                timeout=6.0,
            )
        except Exception:
            pass

    def send_proactive_alert(
        self,
        text: str,
        buttons: Optional[List[List[Dict[str, str]]]] = None,
    ) -> bool:
        """Push a mission/status alert directly to the authorized TELEGRAM_CHAT_ID."""
        chat_id = self._allowed_chat_id()
        if not self.is_configured or not chat_id:
            return False
        return self.send_reply(chat_id, text, buttons=buttons)

    @staticmethod
    def build_quick_menu_buttons() -> List[List[Dict[str, str]]]:
        return [
            [
                {"text": "Status", "callback_data": "quick:status"},
                {"text": "Screenshot", "callback_data": "quick:screenshot"},
                {"text": "Photo", "callback_data": "quick:photo"},
            ],
            [
                {"text": "Updates", "callback_data": "quick:updates"},
                {"text": "Audit", "callback_data": "quick:audit"},
                {"text": "Voices", "callback_data": "quick:voices"},
            ],
            [
                {"text": "Away 30m", "callback_data": "quick:away30"},
                {"text": "I'm Back", "callback_data": "quick:back"},
                {"text": "Lock", "callback_data": "quick:lock"},
            ],
        ]

    def _download_telegram_file(self, file_id: str) -> Optional[bytes]:
        token = self._token()
        if not token or not file_id:
            return None
        try:
            meta = self._api_call("getFile", {"file_id": file_id}, timeout=8.0)
            file_path = ((meta.get("result") or {}).get("file_path") or "").strip()
            if not file_path:
                return None
            url = f"https://api.telegram.org/file/bot{token}/{file_path}"
            with urllib.request.urlopen(url, timeout=15.0) as resp:
                return resp.read()
        except Exception as e:
            app_logger.warning(f"[TelegramBridge] File download failed: {type(e).__name__}: {str(e).replace(token, '<REDACTED>')}")
            return None

    @staticmethod
    def build_approval_buttons(approval_id: str = "latest") -> List[List[Dict[str, str]]]:
        aid = re.sub(r"[^a-zA-Z0-9_-]", "", approval_id or "latest")[:48] or "latest"
        return [
            [
                {"text": "Approve", "callback_data": f"approve:{aid}"},
                {"text": "Cancel", "callback_data": f"cancel:{aid}"},
            ]
        ]

    @staticmethod
    def _extract_approval_id(text: str) -> Optional[str]:
        low = (text or "").lower()
        if not any(k in low for k in ("awaiting_approval", "yes proceed", "explicit approval", "confirmation required", "confirm gui")):
            return None
        m = re.search(r"\b((?:cfm|apr|conf)_[a-zA-Z0-9_-]+)\b", text or "")
        return m.group(1) if m else "latest"

    def send_photo(self, chat_id: str, image_bytes: bytes, caption: str = "", filename: str = "ada_capture.jpg") -> bool:
        token = self._token()
        if not token or not image_bytes:
            return False
        try:
            from backend.security.tamper_notifier import _encode_multipart

            url = f"https://api.telegram.org/bot{token}/sendPhoto"
            fields = {"chat_id": str(chat_id)}
            if caption:
                fields["caption"] = _clean_for_telegram(caption)[:1000]
            body, content_type = _encode_multipart(
                fields=fields,
                file_field="photo",
                filename=filename,
                data=image_bytes,
                mime="image/jpeg",
            )
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": content_type},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                return 200 <= resp.status < 300
        except Exception as e:
            app_logger.warning(f"[TelegramBridge] Photo send failed: {type(e).__name__}: {str(e).replace(token, '<REDACTED>')}")
            return False

    def send_typing(self, chat_id: str) -> None:
        try:
            self._api_call("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=4.0)
        except Exception:
            pass

    def _register_bot_commands(self) -> None:
        try:
            self._api_call("setMyCommands", {"commands": _BOT_COMMANDS}, timeout=8.0)
        except Exception as e:
            app_logger.debug(f"[TelegramBridge] setMyCommands skipped: {type(e).__name__}")

    def _advance_past_backlog(self) -> None:
        """Skips stale pre-boot messages so restarts never replay old commands like 'lock'."""
        try:
            res = self._api_call("getUpdates", {"offset": -1, "timeout": 0}, timeout=8.0)
            items = res.get("result") or []
            if items:
                self._offset = max(int(item.get("update_id", 0)) for item in items) + 1
        except Exception as e:
            app_logger.debug(f"[TelegramBridge] Backlog skip notice: {type(e).__name__}")

    async def _execute_command(self, chat_id: str, text: str) -> Tuple[str, Optional[Tuple[bytes, str, str]]]:
        raw = (text or "").strip()
        if not raw:
            return "", None
        low = raw.lower().strip()

        if low in {"/start", "/help", "help"}:
            return _help_text(), None

        if low in {"/menu", "menu", "/panel"}:
            return "MENU_PANEL", None

        if low in {"/voices", "voices", "/squad", "agents"}:
            from backend.agents.personas import PERSONAS

            lines = ["NOVA Agent Squad & Voices:"]
            for aid, p in PERSONAS.items():
                lines.append(f"- {p.display_name} ({aid}): {p.role_title} | voice={p.tts_voice}")
            return "\n".join(lines), None

        if low in {"/audit", "audit", "/tamper", "tamper"}:
            from backend.security.activity_audit import activity_auditor

            report = await asyncio.to_thread(activity_auditor.run_audit, None)
            return str(report.get("summary") or report), None

        if low.startswith("/away") or low in {"away"}:
            from backend.core.away_mode import away_mode_manager

            m_min = re.search(r"(\d+(?:\.\d+)?)", raw)
            mins = float(m_min.group(1)) if m_min else 30.0
            away_mode_manager.enable(note="Armed from Telegram", eta_minutes=mins, armed_guard=True)
            return f"Away Guard ARMED for {mins:g} min. I'll alert you here with any tamper event.", None

        if low in {"/back", "back"}:
            from backend.core.away_mode import away_mode_manager

            res = away_mode_manager.disarm_with_debrief()
            alerts = res.get("tamper_alerts") or []
            return f"Welcome back! Away Guard disarmed. Tamper alerts while away: {len(alerts)}.", None

        if low.startswith("/skydive") or low.startswith("skydive:"):
            sd_cmd = re.sub(r"^(?:/skydive|skydive:)\s*", "", raw, flags=re.IGNORECASE).strip()
            if not sd_cmd:
                return "Usage: /skydive <command> (e.g. /skydive observe screen, /skydive switch to brave)", None
            from backend.skydive.live_agent import skydive_live_session

            sd_res = await skydive_live_session.run_instruction(sd_cmd)
            st = sd_res.get("status") or ("completed" if sd_res.get("ok") else "failed")
            summary = str(sd_res.get("summary") or sd_res.get("spoken_summary") or "Done.")
            if st == "awaiting_approval":
                return f"[Skydive • awaiting_approval] {summary}\nReply 'yes proceed' or tap Approve/Cancel.", None
            return f"[Skydive • {st}] {summary}", None

        if _is_confusion_followup(raw):
            prev = self._last_exchange.get(chat_id)
            if prev:
                return (
                    f"My previous reply was for: \"{prev['user']}\"\n\n"
                    f"Result: {prev['reply'][:450]}\n\n"
                    "Try /status, /updates, /drivers, /updateall, /updateprogress, /screenshot, /photo, /apps, /lock, or /help.",
                    None,
                )
            return "Not sure what you meant — try /status, /updates, /drivers, /updateall, /updateprogress, /screenshot, /photo, /apps, /lock, or /help.", None

        if _is_laptop_status_query(raw):
            return await asyncio.to_thread(_format_laptop_status_text), None

        if is_update_progress_query(raw):
            data = await asyncio.to_thread(read_update_install_status)
            return await asyncio.to_thread(format_update_install_status, data, True), None

        if is_install_updates_command(raw):
            await asyncio.to_thread(
                self.send_reply,
                chat_id,
                "Checking Windows Update service and preparing Software + Driver installer...",
            )
            await asyncio.to_thread(self.send_typing, chat_id)
            res = await asyncio.to_thread(start_windows_updates_install, True, True)
            if res.get("uac_launched"):
                t = asyncio.create_task(self._watch_update_install(chat_id))
                self._bg_tasks.add(t)
                t.add_done_callback(self._bg_tasks.discard)
            return str(res.get("summary_text") or "Triggered Windows Update installation."), None

        if is_windows_update_query(raw):
            open_ui = should_open_settings_for_updates(raw) or low in {"/updates", "/update"}
            await asyncio.to_thread(
                self.send_reply,
                chat_id,
                "Opening Windows Update and checking software + driver updates..."
                if open_ui
                else "Checking Windows software + driver updates...",
            )
            await asyncio.to_thread(self.send_typing, chat_id)
            res = await asyncio.to_thread(check_windows_updates, open_ui, True, 35.0)
            return str(res.get("summary_text") or "Windows Update check completed."), None

        if is_network_status_query(raw):
            return await asyncio.to_thread(format_network_status_text), None

        if is_volume_command(raw):
            return await asyncio.to_thread(handle_volume_command, raw), None

        if is_brightness_command(raw):
            return await asyncio.to_thread(handle_brightness_command, raw), None

        if is_media_command(raw):
            return await asyncio.to_thread(handle_media_command, raw), None

        if is_recent_files_query(raw):
            return await asyncio.to_thread(format_recent_files_text, raw), None

        if is_time_date_query(raw):
            return format_time_date_text(), None

        math_ans = try_safe_math(raw)
        if math_ans is not None:
            return math_ans, None

        if is_close_app_command(raw):
            return await asyncio.to_thread(close_desktop_app, raw), None

        if is_sleep_command(raw):
            _, msg = await asyncio.to_thread(sleep_workstation)
            return msg, None

        if is_wake_screen_command(raw):
            _, msg = await asyncio.to_thread(wake_screen)
            return msg, None

        if _is_screenshot_command(raw):
            img, meta = await asyncio.to_thread(capture_desktop_screenshot_jpeg)
            if img:
                return "", (img, f"Laptop screenshot ({meta.get('size', 'unknown')})", "ada_screenshot.jpg")
            return f"Could not capture desktop screenshot (the screen may be locked): {meta.get('error', 'unknown error')}", None

        if _is_webcam_photo_command(raw):
            from backend.security.tamper_notifier import capture_webcam_snapshot

            img, meta = await asyncio.to_thread(capture_webcam_snapshot, None, True)
            if img:
                flash_note = (
                    f"White flash ON ({meta.get('ambient_brightness')} -> {meta.get('brightness')})"
                    if meta.get("flash_triggered")
                    else f"No flash needed (brightness {meta.get('brightness')})"
                )
                cap = f"Webcam snapshot ({meta.get('size', 'unknown')}) — {flash_note}"
                return "", (img, cap, "ada_webcam.jpg")
            return "Could not capture webcam photo (camera unavailable, covered, or in use).", None

        if _is_running_apps_command(raw):
            return await asyncio.to_thread(format_running_apps_text), None

        if _is_lock_command(raw):
            _, msg = await asyncio.to_thread(lock_workstation)
            return msg, None

        settings_target = resolve_single_settings_page(raw)
        if settings_target is not None:
            label, uri = settings_target
            ok = await asyncio.to_thread(open_settings_uri, uri)
            return (f"Opened {label} ({uri})." if ok else f"Could not open {label}."), None

        raw = self._rewrite_contextual_followup(chat_id, raw)

        if self._command_runner is not None:
            out = self._command_runner(chat_id, raw)
            if asyncio.iscoroutine(out):
                out = await out
            return str(out or "Done, Boss."), None

        pipe = None
        try:
            from backend.main import kernel as main_kernel

            if main_kernel is not None and hasattr(main_kernel, "pipeline"):
                pipe = main_kernel.pipeline
        except Exception:
            pass
        if pipe is None:
            from backend.core.di import di_container
            from backend.kernel.core import NovaKernel

            kernel = di_container.resolve(NovaKernel)
            if kernel is not None and hasattr(kernel, "pipeline"):
                pipe = kernel.pipeline
            else:
                from backend.kernel.events import KernelEventBus
                from backend.kernel.pipeline import KernelPipeline

                pipe = KernelPipeline(KernelEventBus())

        from backend.kernel.schema import KernelRequest
        from backend.kernel.session import KernelSession

        session = KernelSession()
        req = KernelRequest(
            conversation_id=f"telegram_{chat_id}",
            user_input=raw,
            metadata={"source": "telegram", "chat_id": chat_id},
        )
        resp = await pipe.execute(session, req)
        return resp.content or "Done, Boss.", None

    async def _handle_callback_query(self, cb: Dict[str, Any]) -> bool:
        cb_id = str(cb.get("id") or "")
        data = str(cb.get("data") or "").strip()
        msg = cb.get("message") or {}
        chat_id = str((msg.get("chat") or {}).get("id") or "").strip()
        msg_id = msg.get("message_id")
        if not chat_id or not data:
            return False

        allowed = self._allowed_chat_id()
        if not allowed or chat_id != allowed:
            self.rejected_count += 1
            app_logger.warning(f"[TelegramBridge] Ignored unauthorized callback_query from chat_id={chat_id}")
            return False

        self.handled_count += 1
        action, _, aid = data.partition(":")
        action = action.lower().strip()
        aid = aid.strip() or "latest"

        if action == "quick":
            quick_map = {
                "status": "/status",
                "screenshot": "/screenshot",
                "photo": "/photo",
                "updates": "/updates",
                "audit": "/audit",
                "voices": "/voices",
                "away30": "/away 30",
                "back": "/back",
                "lock": "/lock",
            }
            mapped = quick_map.get(aid.lower())
            if not mapped:
                await asyncio.to_thread(self.answer_callback_query, cb_id, "Unknown quick action.")
                return False
            await asyncio.to_thread(self.answer_callback_query, cb_id, f"Running {mapped}...")
            await asyncio.to_thread(self.send_typing, chat_id)
            reply, photo_payload = await self._execute_command(chat_id, mapped)
            if photo_payload is not None:
                img_bytes, caption, fname = photo_payload
                await asyncio.to_thread(self.send_photo, chat_id, img_bytes, caption, fname)
            elif reply:
                await asyncio.to_thread(self.send_reply, chat_id, reply)
            return True

        if action not in {"approve", "cancel"}:
            await asyncio.to_thread(self.answer_callback_query, cb_id, "Unsupported button action.")
            return False

        approved = action == "approve"
        await asyncio.to_thread(
            self.answer_callback_query,
            cb_id,
            "Approving..." if approved else "Cancelling...",
        )
        await asyncio.to_thread(self.edit_message_reply_markup_clear, chat_id, msg_id)

        # If a specific confirmation ID is targeted and exists in pending approvals, resolve it directly.
        reply = ""
        if aid != "latest" and self._command_runner is None:
            try:
                from backend.agents.orchestrator.ada import ada_orchestrator

                ok_res = await ada_orchestrator.resolve_pending_approval(aid, approved=approved, resolved_by=f"telegram:{chat_id}")
                if isinstance(ok_res, dict):
                    reply = str(ok_res.get("message") or ok_res.get("summary") or "")
                elif ok_res:
                    reply = f"{'Approved' if approved else 'Cancelled'} action {aid}."
            except Exception:
                reply = ""

        if not reply:
            cmd_text = "Yes proceed" if approved else "Cancel"
            reply, _ = await self._execute_command(chat_id, cmd_text)

        if reply:
            await asyncio.to_thread(self.send_reply, chat_id, reply)
        return True

    async def handle_update(self, update: Dict[str, Any]) -> bool:
        """Processes one Telegram update with strict TELEGRAM_CHAT_ID authorization."""
        upd_id = int(update.get("update_id", 0))
        if upd_id >= self._offset:
            self._offset = upd_id + 1

        cb = update.get("callback_query")
        if isinstance(cb, dict):
            return await self._handle_callback_query(cb)

        msg = update.get("message") or update.get("edited_message") or {}
        text = (msg.get("text") or "").strip()
        chat_id = str((msg.get("chat") or {}).get("id") or "").strip()
        voice_obj = msg.get("voice") or msg.get("audio")
        if not chat_id:
            return False

        allowed = self._allowed_chat_id()
        if not allowed or chat_id != allowed:
            self.rejected_count += 1
            app_logger.warning(f"[TelegramBridge] Ignored unauthorized message from chat_id={chat_id}")
            return False

        # Support Telegram voice notes by transcribing via the shared STTRouter!
        if not text and isinstance(voice_obj, dict) and voice_obj.get("file_id"):
            await asyncio.to_thread(self.send_typing, chat_id)
            audio_bytes = await asyncio.to_thread(self._download_telegram_file, str(voice_obj["file_id"]))
            if audio_bytes:
                from backend.voice.stt_router import stt_router

                stt_res = await asyncio.to_thread(
                    stt_router.transcribe,
                    audio_bytes,
                    hint_mime=str(voice_obj.get("mime_type") or "audio/ogg"),
                    prefer_accuracy=True,
                )
                text = (stt_res.get("transcript") or "").strip()
                if text:
                    await asyncio.to_thread(self.send_reply, chat_id, f"Heard: \"{text}\"")
            if not text:
                await asyncio.to_thread(self.send_reply, chat_id, "Could not transcribe that voice note. Please try again.")
                return True

        if not text:
            return False

        self.handled_count += 1
        app_logger.info(f"[TelegramBridge] Authorized command received: {text[:100]}")
        await asyncio.to_thread(self.send_typing, chat_id)
        photo_payload: Optional[Tuple[bytes, str, str]] = None
        try:
            reply, photo_payload = await self._execute_command(chat_id, text)
        except Exception as e:
            reply = f"ADA hit an execution issue: {e}"
            app_logger.error(f"[TelegramBridge] Command failed: {e}")

        if photo_payload is not None:
            img_bytes, caption, fname = photo_payload
            sent_ok = await asyncio.to_thread(self.send_photo, chat_id, img_bytes, caption, fname)
            if not sent_ok:
                reply = "Captured image, but failed uploading to Telegram."
                await asyncio.to_thread(self.send_reply, chat_id, reply)
            else:
                reply = caption

        elif reply == "MENU_PANEL":
            await asyncio.to_thread(
                self.send_reply_with_buttons,
                chat_id,
                "ADA Quick Command Panel — tap any button:",
                self.build_quick_menu_buttons(),
            )

        elif reply:
            approval_id = self._extract_approval_id(reply)
            if approval_id:
                buttons = self.build_approval_buttons(approval_id)
                await asyncio.to_thread(self.send_reply_with_buttons, chat_id, reply, buttons)
            else:
                await asyncio.to_thread(self.send_reply, chat_id, reply)

        if not _is_confusion_followup(text) and reply:
            self._last_exchange[chat_id] = {"user": text, "reply": reply, "ts": time.time()}
        return True

    async def _loop(self) -> None:
        if not self.is_configured:
            app_logger.info("[TelegramBridge] TELEGRAM_BOT_TOKEN/CHAT_ID not set; 2-way listener idle.")
            return

        await asyncio.to_thread(self._advance_past_backlog)
        await asyncio.to_thread(self._register_bot_commands)
        app_logger.info("[TelegramBridge] Started 2-way Telegram command listener (authorized chat only).")

        while self._running:
            try:
                res = await asyncio.to_thread(
                    self._api_call,
                    "getUpdates",
                    {"offset": self._offset, "timeout": 10, "allowed_updates": ["message", "callback_query"]},
                    15.0,
                )
                if not self._running:
                    break
                if res.get("ok"):
                    for upd in res.get("result") or []:
                        if not self._running:
                            break
                        await self.handle_update(upd)
                else:
                    await asyncio.sleep(3.0)
            except asyncio.CancelledError:
                break
            except Exception as e:
                app_logger.debug(f"[TelegramBridge] Poll notice: {type(e).__name__}: {str(e).replace(self._token(), '<REDACTED>')}")
                await asyncio.sleep(3.0)

        app_logger.info("[TelegramBridge] Stopped 2-way Telegram command listener.")

    def start(self) -> None:
        if self._running or not self.is_configured:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def _watch_update_install(self, chat_id: str, max_wait_sec: float = 1800.0) -> None:
        """Polls installer status JSON + PID liveness and pushes milestone/completion updates to Telegram."""
        from backend.desktop.windows_maintenance import _is_pid_running

        deadline = time.monotonic() + max_wait_sec
        last_stage = ""
        last_progress_push = 0.0
        last_idx = -1
        saw_status = False

        while self._running and time.monotonic() < deadline:
            await asyncio.sleep(5.0)
            data = await asyncio.to_thread(read_update_install_status)
            if not data:
                # If status never appears after 35s, UAC may have been left unanswered or dismissed
                if not saw_status and (deadline - time.monotonic()) <= (max_wait_sec - 35.0):
                    await asyncio.to_thread(
                        self.send_reply,
                        chat_id,
                        "No progress received from the elevated update installer yet — the Windows UAC prompt may still be waiting on your laptop screen or was closed. Check /updateprogress anytime.",
                    )
                    return
                continue

            saw_status = True
            stage = str(data.get("stage") or "").lower()
            cur_idx = int(data.get("current_index") or 0)
            now_m = time.monotonic()

            if stage in {"completed", "error"}:
                txt = await asyncio.to_thread(format_update_install_status, data, True)
                await asyncio.to_thread(self.send_reply, chat_id, txt)
                return

            pid = data.get("pid")
            if pid and not _is_pid_running(pid):
                txt = await asyncio.to_thread(format_update_install_status, data, True)
                await asyncio.to_thread(self.send_reply, chat_id, txt)
                return

            stage_changed = stage and stage != last_stage
            progressed = cur_idx > last_idx and (now_m - last_progress_push) >= 60.0
            if (stage_changed and stage in {"downloading", "installing"}) or progressed:
                last_stage = stage
                last_idx = cur_idx
                last_progress_push = now_m
                txt = await asyncio.to_thread(format_update_install_status, data, False)
                await asyncio.to_thread(self.send_reply, chat_id, txt)

    async def stop(self) -> None:
        self._running = False
        for t in list(self._bg_tasks):
            if not t.done():
                t.cancel()
        self._bg_tasks.clear()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
        self._task = None

    def status(self) -> Dict[str, Any]:
        return {
            "configured": self.is_configured,
            "running": self._running,
            "handled_count": self.handled_count,
            "rejected_count": self.rejected_count,
        }


telegram_bot_bridge = TelegramBotBridge()
