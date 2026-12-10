import asyncio
import hashlib
import os
import re
import subprocess
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from backend.core.logger import app_logger

MESSAGING_PACKAGES: Dict[str, str] = {
    "com.whatsapp": "whatsapp",
    "com.whatsapp.w4b": "whatsapp",
    "org.telegram.messenger": "telegram",
    "com.instagram.android": "instagram",
    "com.google.android.apps.messaging": "sms",
    "com.android.mms": "sms",
    "com.google.android.gm": "gmail",
    "com.discord": "discord",
    "com.Slack": "slack",
    "com.snapchat.android": "snapchat",
    "com.facebook.orca": "messenger",
}

_NOISE_TEXT_PATTERNS = (
    r"^checking for new messages",
    r"^backing up",
    r"^finished backup",
    r"^\d+\s+messages?\s+from\s+\d+\s+chats?",
    r"^whatsapp web is currently active",
    r"^linked devices",
    r"^tap for more",
    r"^ongoing call",
)

_SENSITIVE_OTP_RE = re.compile(
    r"\b(?:otp|one[- ]time\s+(?:password|passcode|pin)|verification\s+code|auth(?:entication)?\s+code)\b",
    re.IGNORECASE,
)


def _unwrap_dumpsys_value(raw: str) -> str:
    """Extracts readable string content from Android dumpsys String(...)/SpannableString(...) formatting."""
    val = (raw or "").strip()
    if not val or val.lower() in ("null", "none"):
        return ""
    m = re.match(r"^(?:[A-Za-z0-9_.$]+)\s*\((.*)\)$", val)
    if m:
        val = m.group(1).strip()
    return val


def parse_notifications(dumpsys_output: str) -> List[Dict[str, str]]:
    """Parses active messaging notifications from `adb shell dumpsys notification --noredact` output."""
    if not dumpsys_output:
        return []

    records: List[Dict[str, str]] = []
    cur: Optional[Dict[str, str]] = None

    for line in dumpsys_output.splitlines():
        stripped = line.strip()
        if stripped.startswith("NotificationRecord("):
            if cur is not None:
                records.append(cur)
            pkg_m = re.search(r"\bpkg=([^\s]+)", stripped)
            tag_m = re.search(r"\btag=([^\s]+)", stripped)
            key_m = re.search(r"\bkey=([^\s]+)", stripped)
            cur = {
                "pkg": pkg_m.group(1) if pkg_m else "",
                "tag": tag_m.group(1) if tag_m else "",
                "key": key_m.group(1) if key_m else "",
                "title": "",
                "text": "",
                "conversation": "",
                "is_group": "false",
                "post_time": "",
            }
            continue

        if cur is None:
            continue

        # Stop current NotificationRecord once global ranking/listener sections begin
        if stripped.startswith(("mRankingUpdate", "NotificationListeners", "ZenModeHelper")):
            records.append(cur)
            cur = None
            continue

        if stripped.startswith("android.title="):
            cur["title"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
        elif stripped.startswith("android.text="):
            cur["text"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
        elif stripped.startswith("android.conversationTitle="):
            cur["conversation"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
        elif stripped.startswith("android.isGroupConversation="):
            cur["is_group"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1]).lower()
        elif stripped.startswith("postTime="):
            cur["post_time"] = stripped.split("=", 1)[1].strip()

    if cur is not None:
        records.append(cur)

    parsed: List[Dict[str, str]] = []
    for rec in records:
        pkg = rec["pkg"]
        platform = MESSAGING_PACKAGES.get(pkg)
        if not platform:
            continue
        # Skip notification group headers/ranks
        tag_low = rec["tag"].lower()
        if "summary" in tag_low or tag_low.startswith("ranker_group"):
            continue

        title = rec["title"]
        conv = rec["conversation"]
        text = rec["text"]
        if not text or not (title or conv):
            continue

        text_low = text.lower().strip()
        if any(re.match(pat, text_low) for pat in _NOISE_TEXT_PATTERNS):
            continue
        if text_low.startswith("you:"):
            continue
        if _SENSITIVE_OTP_RE.search(text):
            continue

        sender = conv or title
        sender = re.sub(r"\s*\(\d+\s+messages?\)\s*$", "", sender, flags=re.IGNORECASE).strip()
        if not sender:
            continue

        sig_raw = f"{platform}|{rec.get('key', '')}|{sender}|{text}"
        sig = hashlib.sha1(sig_raw.encode("utf-8", errors="replace")).hexdigest()
        parsed.append({
            "signature": sig,
            "platform": platform,
            "sender": sender,
            "message": text,
            "pkg": pkg,
        })

    return parsed


class PhoneNotificationWatcher:
    """Polls connected Android phone notifications over ADB and dispatches new messages to MessagingHub."""

    def __init__(self, max_seen: int = 300):
        self.enabled: bool = os.getenv("ADA_ENABLE_NOTIFICATION_WATCHER", "1").strip().lower() not in ("0", "false", "no", "off")
        self._seeded: bool = False
        self._seen: "OrderedDict[str, float]" = OrderedDict()
        self._max_seen = max_seen
        self._task: Optional[asyncio.Task] = None
        self._running: bool = False
        self.last_poll_count: int = 0
        self.total_forwarded: int = 0

    def _remember(self, sig: str):
        self._seen[sig] = 1.0
        self._seen.move_to_end(sig)
        while len(self._seen) > self._max_seen:
            self._seen.popitem(last=False)

    def _fetch_dumpsys(self) -> str:
        from backend.devices.core import DeviceManager
        dm = DeviceManager()
        active = dm.get_connected_devices(auto_discover=False)
        if not active:
            return ""
        target = active[0]
        for args in (
            [dm.adb_path, "-s", target, "shell", "dumpsys", "notification", "--noredact"],
            [dm.adb_path, "-s", target, "shell", "dumpsys", "notification"],
        ):
            try:
                res = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8)
                if res.returncode == 0 and res.stdout and "NotificationRecord(" in res.stdout:
                    return res.stdout
            except Exception:
                continue
        return ""

    def poll_once(self, dumpsys_raw: Optional[str] = None, seed_initial: Optional[bool] = None) -> List[Dict[str, str]]:
        """Scans notifications once and returns only genuinely new incoming messages."""
        raw = dumpsys_raw if dumpsys_raw is not None else self._fetch_dumpsys()
        if not raw:
            return []

        items = parse_notifications(raw)
        self.last_poll_count = len(items)

        should_seed = (not self._seeded) if seed_initial is None else seed_initial
        if should_seed:
            for it in items:
                self._remember(it["signature"])
            self._seeded = True
            return []

        self._seeded = True
        fresh: List[Dict[str, str]] = []
        for it in items:
            sig = it["signature"]
            if sig in self._seen:
                continue
            self._remember(sig)
            fresh.append(it)
        return fresh

    def _get_adaptive_interval(self, base_interval: float = 5.0) -> float:
        """Checks phone screen wakefulness via ADB and slows polling when screen is off to save battery."""
        try:
            from backend.devices.core import DeviceManager
            dm = DeviceManager()
            devs = dm.get_connected_devices(auto_discover=False)
            if not devs:
                return max(base_interval, 12.0)
            res = subprocess.run(
                [dm.adb_path, "-s", devs[0], "shell", "dumpsys", "power"],
                capture_output=True, text=True, timeout=3,
            )
            out = res.stdout or ""
            if "mWakefulness=Asleep" in out or "mWakefulness=Dozing" in out or "Display Power: state=OFF" in out:
                return max(20.0, base_interval * 4.0)
        except Exception:
            pass
        return base_interval

    async def _loop(self, events_manager=None, interval_seconds: float = 5.0):
        from backend.devices.messaging import messaging_hub
        from backend.core.focus_shield import focus_shield
        app_logger.info(f"[NotificationWatcher] Started ADB notification watcher (base_interval={interval_seconds}s)")
        while self._running:
            sleep_for = interval_seconds
            try:
                if self.enabled:
                    fresh = await asyncio.to_thread(self.poll_once)
                    for item in fresh:
                        f_res = focus_shield.classify_notification(
                            sender=item["sender"],
                            platform=item["platform"],
                            message=item["message"],
                        )
                        if not f_res.get("allow_island", True):
                            app_logger.debug(f"[NotificationWatcher] Queued under FocusShield ({focus_shield.mode}): {item['sender']}")
                            continue
                        self.total_forwarded += 1
                        await messaging_hub.receive_message(
                            sender=item["sender"],
                            platform=item["platform"],
                            message=item["message"],
                            pkg=item.get("pkg", ""),
                            events_manager=events_manager,
                        )
                    sleep_for = await asyncio.to_thread(self._get_adaptive_interval, interval_seconds)
            except asyncio.CancelledError:
                break
            except Exception as e:
                app_logger.debug(f"[NotificationWatcher] Poll notice: {e}")
            await asyncio.sleep(sleep_for)
        app_logger.info("[NotificationWatcher] Stopped.")

    def start(self, events_manager=None, interval_seconds: float = 5.0):
        if not self.enabled or self._running:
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
            "enabled": self.enabled,
            "running": self._running,
            "seeded": self._seeded,
            "tracked_seen": len(self._seen),
            "last_poll_count": self.last_poll_count,
            "total_forwarded": self.total_forwarded,
        }


notification_watcher = PhoneNotificationWatcher()
