import asyncio
import hashlib
import os
import re
import subprocess
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from backend.core.logger import app_logger

import time

MESSAGING_PACKAGES: Dict[str, str] = {
    "com.whatsapp": "whatsapp",
    "com.whatsapp.w4b": "whatsapp",
    "org.telegram.messenger": "telegram",
    "org.telegram.plus": "telegram",
    "org.thunderdog.challegram": "telegram",
    "com.instagram.android": "instagram",
    "com.instagram.lite": "instagram",
    "com.google.android.apps.messaging": "sms",
    "com.android.mms": "sms",
    "com.miui.mms": "sms",
    "com.samsung.android.messaging": "sms",
    "com.google.android.gm": "gmail",
    "com.microsoft.office.outlook": "outlook",
    "com.linkedin.android": "linkedin",
    "com.twitter.android": "x",
    "com.microsoft.teams": "teams",
    "com.google.android.apps.meetings": "meet",
    "us.zoom.videomeetings": "zoom",
    "com.google.android.apps.dynamite": "google-chat",
    "com.google.android.youtube": "youtube",
    "com.google.android.calendar": "calendar",
    "com.android.calendar": "calendar",
    "com.xiaomi.calendar": "calendar",
    "com.google.android.dialer": "phone",
    "com.android.dialer": "phone",
    "com.android.incallui": "phone",
    "com.android.contacts": "phone",
    "com.truecaller": "phone",
    "com.discord": "discord",
    "com.Slack": "slack",
    "com.snapchat.android": "snapchat",
    "com.facebook.orca": "messenger",
    "com.facebook.katana": "facebook",
    "org.thoughtcrime.securesms": "signal",
    "com.reddit.frontpage": "reddit",
    "in.amazon.mShop.android.shopping": "amazon",
    "com.amazon.mShop.android.shopping": "amazon",
    "com.flipkart.android": "flipkart",
    "com.application.zomato": "zomato",
    "in.swiggy.android": "swiggy",
    "com.phonepe.app": "phonepe",
    "com.google.android.apps.nbu.paisa.user": "gpay",
    "net.one97.paytm": "paytm",
}

_SYSTEM_IGNORED_PACKAGES = {
    "android",
    "com.android.systemui",
    "com.android.settings",
    "com.android.vending",
    "com.android.providers.downloads",
    "com.android.providers.downloads.ui",
    "com.android.bluetooth",
    "com.android.nfc",
    "com.android.shell",
    "com.android.se",
    "com.android.keychain",
    "com.android.permissioncontroller",
    "com.android.packageinstaller",
    "com.google.android.gms",
    "com.google.android.gsf",
    "com.google.android.packageinstaller",
    "com.google.android.permissioncontroller",
    "com.google.android.providers.downloads",
    "com.google.android.as",
    "com.google.android.projection.gearhead",
    "com.miui.securitycenter",
    "com.miui.daemon",
    "com.miui.powerkeeper",
    "com.miui.analytics",
    "com.miui.home",
    "com.miui.systemAdSolution",
    "com.xiaomi.xmsf",
    "com.xiaomi.finddevice",
    "com.xiaomi.mipicks",
    "com.xiaomi.mi_connect_service",
    "com.xiaomi.aicr",
    "com.xiaomi.mirror",
    "com.miui.notification",
    "com.miui.phrase",
    "com.microsoft.appmanager",
}

_SYSTEM_IGNORED_PREFIXES = (
    "com.android.internal.",
    "com.android.overlay.",
    "com.google.android.overlay.",
    "com.google.android.ext.",
    "com.qualcomm.",
    "com.qti.",
    "com.mediatek.",
)

_GENERIC_PKG_TOKENS = {
    "com", "org", "net", "io", "in", "co", "uk", "us", "de",
    "app", "apps", "android", "mobile", "client", "official",
    "lite", "pro", "beta", "free", "user", "frontpage", "application",
    "google", "microsoft", "office", "xiaomi", "miui", "samsung",
}


def _infer_platform(pkg: str) -> str:
    """Maps a known package or infers a clean app slug for any third-party Android app."""
    if not pkg:
        return ""
    if pkg in MESSAGING_PACKAGES:
        return MESSAGING_PACKAGES[pkg]
    if pkg in _SYSTEM_IGNORED_PACKAGES or pkg.startswith(_SYSTEM_IGNORED_PREFIXES):
        return ""
    parts = [p for p in pkg.split(".") if p and p.lower() not in _GENERIC_PKG_TOKENS]
    if parts:
        return parts[0].lower()
    fallback = pkg.split(".")[-1].lower()
    return fallback if fallback else "android"


def _is_ignored_system_or_ongoing(rec: Dict[str, str], platform: str) -> bool:
    """Filters system daemons, silent ongoing services, media shade controls, and download progress bars."""
    category = rec.get("category", "").lower()
    if category in ("transport", "sys", "service", "progress"):
        return True
    flags_str = rec.get("flags", "").strip()
    if flags_str:
        flags_up = flags_str.upper()
        if "GROUP_SUMMARY" in flags_up:
            return True
        if ("ONGOING_EVENT" in flags_up or "FOREGROUND_SERVICE" in flags_up) and category != "call" and platform != "phone":
            return True
        try:
            flags_val = int(flags_str, 16) if flags_str.startswith("0x") else int(flags_str)
        except ValueError:
            flags_val = 0
        # 0x200 = FLAG_GROUP_SUMMARY
        if flags_val & 0x200:
            return True
        # 0x2 = FLAG_ONGOING_EVENT (keep live phone/call alerts, drop persistent services/players)
        if (flags_val & 0x2) and category != "call" and platform != "phone":
            return True
    if rec.get("has_progress") == "true" and category != "call":
        return True
    return False

_NOISE_TEXT_PATTERNS = (
    r"^checking for new messages",
    r"^backing up",
    r"^finished backup",
    r"^\d+\s+messages?\s+from\s+\d+\s+chats?",
    r"^\d+\s+new\s+messages?$",
    r"^\d+\s+messages?$",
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
    m = re.match(r"^(?:[A-Za-z0-9_.$]+)\s*\((.*)\)$", val, re.DOTALL)
    if m:
        return m.group(1).strip()
    m_open = re.match(r"^(?:[A-Za-z0-9_.$]*String|CharSequence|Spanned)\s*\((.*)$", val, re.DOTALL | re.IGNORECASE)
    if m_open:
        inner = m_open.group(1).strip()
        if inner.endswith(")"):
            inner = inner[:-1].strip()
        return inner
    return val


def parse_notifications(dumpsys_output: str, include_all_apps: bool = True) -> List[Dict[str, Any]]:
    """Parses active user-facing notifications from `adb shell dumpsys notification --noredact` output."""
    if not dumpsys_output:
        return []

    records: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    in_public = False
    multiline_field: Optional[str] = None
    array_mode: Optional[str] = None
    bundle_buf: Optional[str] = None

    def _clean_msg_text(raw_val: str) -> str:
        unwrapped = _unwrap_dumpsys_value(raw_val)
        if not unwrapped:
            return ""
        return " ".join(part.strip() for part in unwrapped.splitlines() if part.strip()).strip()

    def _is_valid_line(txt: str, self_name: str = "") -> bool:
        if not txt:
            return False
        low = txt.lower().strip()
        if any(re.match(pat, low) for pat in _NOISE_TEXT_PATTERNS):
            return False
        if low.startswith("you:"):
            return False
        if self_name and low == f"{self_name.lower()}:":
            return False
        if _SENSITIVE_OTP_RE.search(txt):
            return False
        return True

    def _flush_bundle(record: Dict[str, Any], raw_bundle: str):
        m_txt = re.search(
            r"(?:^|[\s,{])text=(.*?)(?:,\s*(?:time|timestamp|sender|sender_person|senderPerson|extras|uri|type|dataMimeType|dataUri)=|}\])",
            raw_bundle,
            re.DOTALL,
        )
        if not m_txt:
            return
        msg_txt = _clean_msg_text(m_txt.group(1))
        if not msg_txt:
            return
        m_snd = re.search(
            r"(?:^|[\s,{])sender=(.*?)(?:,\s*(?:text|time|timestamp|sender_person|senderPerson|extras|uri|type|dataMimeType|dataUri)=|}\])",
            raw_bundle,
            re.DOTALL,
        )
        msg_sender = _clean_msg_text(m_snd.group(1)) if m_snd else ""
        self_name = (record.get("self_name") or "You").strip()
        if msg_sender and msg_sender.lower() in (self_name.lower(), "you"):
            return
        if not _is_valid_line(msg_txt, self_name):
            return
        conv = (record.get("conversation") or record.get("title") or "").strip()
        if (
            record.get("is_group") == "true"
            and msg_sender
            and conv
            and msg_sender.lower() != conv.lower()
            and not msg_txt.lower().startswith(f"{msg_sender.lower()}:")
        ):
            formatted = f"{msg_sender}: {msg_txt}"
        else:
            formatted = msg_txt
        record["messages"].append(formatted)
        record["msg_fallback"] = formatted

    for line in dumpsys_output.splitlines():
        stripped = line.strip()
        if stripped.startswith("NotificationRecord("):
            if cur is not None:
                if bundle_buf is not None:
                    _flush_bundle(cur, bundle_buf)
                    bundle_buf = None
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
                "big_text": "",
                "sub_text": "",
                "msg_fallback": "",
                "conversation": "",
                "self_name": "",
                "is_group": "false",
                "post_time": "",
                "flags": "",
                "category": "",
                "has_progress": "false",
                "messages": [],
                "text_lines": [],
            }
            in_public = False
            multiline_field = None
            array_mode = None
            bundle_buf = None
            continue

        if cur is None:
            continue

        # Stop current NotificationRecord once global ranking/listener sections begin
        if stripped.startswith(("mRankingUpdate", "NotificationListeners", "ZenModeHelper")):
            if bundle_buf is not None:
                _flush_bundle(cur, bundle_buf)
                bundle_buf = None
            records.append(cur)
            cur = None
            in_public = False
            multiline_field = None
            array_mode = None
            continue

        # Never let redacted lockscreen publicNotification block overwrite real extras
        if stripped.startswith(("publicNotification=", "publicNotification:")):
            if bundle_buf is not None:
                _flush_bundle(cur, bundle_buf)
                bundle_buf = None
            in_public = True
            multiline_field = None
            array_mode = None
            continue
        if in_public:
            continue

        # Collect ongoing multiline Bundle[{...}] item inside android.messages
        if bundle_buf is not None:
            if re.match(r"^\[\d+\]\s+Bundle\[", stripped) or re.match(r"^(?:[A-Za-z_][A-Za-z0-9_.$-]*=|\}\s*$)", stripped):
                _flush_bundle(cur, bundle_buf)
                bundle_buf = None
            else:
                bundle_buf = f"{bundle_buf}\n{stripped}"
                if "}]" in stripped:
                    _flush_bundle(cur, bundle_buf)
                    bundle_buf = None
                continue

        # Append multiline String (...) continuations cleanly until next dumpsys key
        if multiline_field:
            if re.match(r"^(?:[A-Za-z_][A-Za-z0-9_.$-]*=|\}\s*$|\[\d+\]\s+Bundle\[)", stripped):
                multiline_field = None
            else:
                chunk = stripped
                closed = chunk.endswith(")")
                if closed:
                    chunk = chunk[:-1].strip()
                if chunk:
                    cur[multiline_field] = f"{cur[multiline_field]} {chunk}".strip()
                if closed:
                    multiline_field = None
                continue

        # Handle array elements inside android.messages / android.textLines
        if stripped.startswith("[") and "Bundle[{" in stripped:
            array_mode = "messages"
            if "}]" in stripped:
                _flush_bundle(cur, stripped)
            else:
                bundle_buf = stripped
            continue

        if array_mode == "text_lines":
            m_arr = re.match(r"^\[\d+\]\s*(.+)$", stripped)
            if m_arr:
                line_val = _clean_msg_text(m_arr.group(1))
                if _is_valid_line(line_val, cur.get("self_name", "")):
                    cur["text_lines"].append(line_val)
                continue
            elif stripped and not re.match(r"^(?:[A-Za-z_][A-Za-z0-9_.$-]*=|\}\s*$)", stripped):
                continue
            else:
                array_mode = None

        if array_mode == "messages" and stripped and not re.match(r"^(?:[A-Za-z_][A-Za-z0-9_.$-]*=|\}\s*$|\[\d+\])", stripped):
            continue
        elif array_mode == "messages" and re.match(r"^(?:[A-Za-z_][A-Za-z0-9_.$-]*=|\}\s*$)", stripped):
            array_mode = None

        if stripped.startswith("android.title="):
            raw_v = stripped.split("=", 1)[1]
            cur["title"] = _unwrap_dumpsys_value(raw_v)
            if re.match(r"^\s*(?:[A-Za-z0-9_.$]*String|CharSequence|Spanned)\s*\(", raw_v, re.IGNORECASE) and not raw_v.strip().endswith(")"):
                multiline_field = "title"
        elif stripped.startswith("android.text="):
            raw_v = stripped.split("=", 1)[1]
            cur["text"] = _unwrap_dumpsys_value(raw_v)
            if re.match(r"^\s*(?:[A-Za-z0-9_.$]*String|CharSequence|Spanned)\s*\(", raw_v, re.IGNORECASE) and not raw_v.strip().endswith(")"):
                multiline_field = "text"
        elif stripped.startswith("android.bigText="):
            raw_v = stripped.split("=", 1)[1]
            cur["big_text"] = _unwrap_dumpsys_value(raw_v)
            if re.match(r"^\s*(?:[A-Za-z0-9_.$]*String|CharSequence|Spanned)\s*\(", raw_v, re.IGNORECASE) and not raw_v.strip().endswith(")"):
                multiline_field = "big_text"
        elif stripped.startswith("android.subText="):
            cur["sub_text"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
        elif stripped.startswith("android.conversationTitle="):
            cur["conversation"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
        elif stripped.startswith("android.selfDisplayName="):
            cur["self_name"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
        elif stripped.startswith("android.isGroupConversation="):
            cur["is_group"] = _unwrap_dumpsys_value(stripped.split("=", 1)[1]).lower()
        elif stripped.startswith("android.messages="):
            array_mode = "messages"
        elif stripped.startswith("android.textLines="):
            array_mode = "text_lines"
        elif stripped.startswith("key=") and not cur["key"]:
            cur["key"] = stripped.split("=", 1)[1].strip()
        elif stripped.startswith("postTime="):
            cur["post_time"] = stripped.split("=", 1)[1].strip()
        elif stripped.startswith("flags="):
            cur["flags"] = stripped.split("=", 1)[1].split()[0].strip()
        elif stripped.startswith("category="):
            cur["category"] = stripped.split("=", 1)[1].split()[0].strip()
        elif stripped.startswith("android.progressMax="):
            val = _unwrap_dumpsys_value(stripped.split("=", 1)[1])
            if val.isdigit() and int(val) > 0:
                cur["has_progress"] = "true"
        elif stripped.startswith("android.progressIndeterminate=") and "true" in stripped.lower():
            cur["has_progress"] = "true"

    if cur is not None:
        if bundle_buf is not None:
            _flush_bundle(cur, bundle_buf)
            bundle_buf = None
        records.append(cur)

    parsed: List[Dict[str, Any]] = []
    for rec in records:
        pkg = rec["pkg"]
        platform = _infer_platform(pkg) if include_all_apps else MESSAGING_PACKAGES.get(pkg, "")
        if not platform:
            continue
        # Skip notification group headers/ranks & persistent background/system noise
        tag_low = rec["tag"].lower()
        if "summary" in tag_low or tag_low.startswith("ranker_group"):
            continue
        if _is_ignored_system_or_ongoing(rec, platform):
            continue

        msg_list: List[str] = list(rec.get("messages") or [])
        if not msg_list and rec.get("text_lines"):
            msg_list = list(rec["text_lines"])

        if not rec["text"]:
            rec["text"] = rec.get("big_text") or rec.get("msg_fallback") or rec.get("sub_text") or ""
        if not rec["title"] and (rec["text"] or msg_list):
            rec["title"] = platform.replace("-", " ").title()

        title = rec["title"]
        conv = rec["conversation"]
        text = rec["text"]

        if not msg_list and text:
            if _is_valid_line(text, rec.get("self_name", "")):
                msg_list = [text]

        if not msg_list or not (title or conv):
            continue

        sender = conv or title
        sender = re.sub(r"\s*\(\d+\s+messages?\)\s*$", "", sender, flags=re.IGNORECASE).strip()
        # Strip Instagram / multi-account recipient tags like "soulCutu [itx.jainam_]" or "[itx.jainam_] soulCutu"
        sender = re.sub(r"\s*\[[^\]\s]{1,40}\]\s*$", "", sender).strip()
        sender = re.sub(r"^\s*\[[^\]\s]{1,40}\]\s*", "", sender).strip()
        if not sender:
            continue

        combined_text = "\n".join(msg_list)
        thread_key = f"{platform}|{rec.get('key', '') or sender}|{sender}"
        sig_raw = f"{platform}|{rec.get('key', '')}|{sender}|{combined_text}"
        sig = hashlib.sha1(sig_raw.encode("utf-8", errors="replace")).hexdigest()
        parsed.append({
            "signature": sig,
            "thread_key": thread_key,
            "platform": platform,
            "sender": sender,
            "message": combined_text,
            "messages": msg_list,
            "pkg": pkg,
        })

    return parsed


class PhoneNotificationWatcher:
    """Polls connected Android phone notifications over ADB and dispatches new messages to MessagingHub."""

    def __init__(self, max_seen: int = 300):
        self.enabled: bool = os.getenv("ADA_ENABLE_NOTIFICATION_WATCHER", "1").strip().lower() not in ("0", "false", "no", "off")
        self.include_all_apps: bool = os.getenv("ADA_NOTIFY_ALL_APPS", "1").strip().lower() not in ("0", "false", "no", "off")
        self._seeded: bool = False
        self._seen: "OrderedDict[str, float]" = OrderedDict()
        self._max_seen = max_seen
        self._task: Optional[asyncio.Task] = None
        self._running: bool = False
        self._last_discover_ts: float = 0.0
        self._discover_cooldown_sec: float = 30.0
        self.last_poll_count: int = 0
        self.total_forwarded: int = 0
        self.last_active_sigs: set = set()
        self.last_poll_valid: bool = False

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
            now = time.monotonic()
            if now - self._last_discover_ts >= self._discover_cooldown_sec:
                self._last_discover_ts = now
                active = dm.get_connected_devices(auto_discover=True)
            if not active:
                return ""
        target = active[0]
        for args in (
            [dm.adb_path, "-s", target, "shell", "dumpsys", "notification", "--noredact"],
            [dm.adb_path, "-s", target, "shell", "dumpsys", "notification"],
        ):
            try:
                res = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8)
                if res.returncode == 0 and res.stdout and (
                    "NotificationRecord(" in res.stdout or "Current Notification Manager state" in res.stdout
                ):
                    return res.stdout
            except Exception:
                continue
        return ""

    def poll_once(
        self,
        dumpsys_raw: Optional[str] = None,
        seed_initial: Optional[bool] = None,
        force_existing: bool = False,
    ) -> List[Dict[str, Any]]:
        """Scans notifications once and returns only genuinely new incoming messages (or all active if force_existing)."""
        raw = dumpsys_raw if dumpsys_raw is not None else self._fetch_dumpsys()
        if not raw:
            self.last_poll_valid = False
            return []

        items = parse_notifications(raw, include_all_apps=self.include_all_apps)
        self.last_poll_count = len(items)
        self.last_active_sigs = {it["signature"] for it in items}
        self.last_poll_valid = ("NotificationRecord(" in raw or "Current Notification Manager state" in raw)

        should_seed = False if force_existing else ((not self._seeded) if seed_initial is None else seed_initial)
        if should_seed:
            for it in items:
                self._remember(it["signature"])
            self._seeded = True
            return []

        self._seeded = True
        fresh: List[Dict[str, str]] = []
        for it in items:
            sig = it["signature"]
            if not force_existing and sig in self._seen:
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
                            messages=item.get("messages"),
                            thread_key=item.get("thread_key", ""),
                            pkg=item.get("pkg", ""),
                            source_sig=item.get("signature", ""),
                            events_manager=events_manager,
                        )
                    if self.last_poll_valid and self._seeded:
                        await messaging_hub.sync_active_signatures(
                            self.last_active_sigs,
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
