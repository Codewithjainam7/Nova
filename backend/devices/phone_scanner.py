"""
ADB Phone Context Scanner for ADA.
Reads non-root user-accessible Android phone context via ADB (installed apps,
contacts book, Download/Documents files, and visible WhatsApp chat names)
so ADA can self-train on the user's actual mobile environment.
"""

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from backend.core.logger import app_logger

PHONE_CONTEXT_FILE = Path(__file__).resolve().parent.parent / "memory" / "phone_context.json"


def _run_adb_text(adb_path: str, target: str, args: List[str], timeout: int = 10) -> str:
    """Runs an ADB shell command returning decoded UTF-8 stdout safely."""
    try:
        res = subprocess.run(
            [adb_path, "-s", target] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return res.stdout or ""
    except Exception as e:
        app_logger.warning(f"[PhoneScanner] ADB command failed ({args[:3]}): {e}")
        return ""


def parse_contacts_output(raw: str) -> List[Dict[str, str]]:
    """Parses `content query --uri content://contacts/phones/` output lines."""
    contacts: List[Dict[str, str]] = []
    seen = set()
    for line in (raw or "").splitlines():
        if "display_name=" not in line:
            continue
        m_name = re.search(r"display_name=([^,]+?)(?:,\s*data1=|$)", line)
        m_phone = re.search(r"data1=(.+)$", line)
        name = m_name.group(1).strip() if m_name else ""
        phone = m_phone.group(1).strip() if m_phone else ""
        if name and name != "NULL" and name.lower() not in seen:
            seen.add(name.lower())
            contacts.append({"name": name, "phone": "" if phone == "NULL" else phone})
    return contacts


def scan_phone_context(
    adb_path: str,
    target: str,
    dump_ui_fn: Optional[Callable[[str], Any]] = None,
    include_whatsapp_visible: bool = True,
) -> Dict[str, Any]:
    """
    Scans installed packages, Android contacts, storage files, and currently visible
    WhatsApp chats/groups, then syncs discovered people & chats into ProfileStore.
    """
    pkg_out = _run_adb_text(adb_path, target, ["shell", "pm", "list", "packages", "-3"])
    packages = sorted([
        line.replace("package:", "").strip()
        for line in pkg_out.splitlines()
        if line.strip().startswith("package:")
    ])

    contacts_out = _run_adb_text(
        adb_path,
        target,
        ["shell", "content", "query", "--uri", "content://contacts/phones/", "--projection", "display_name:data1"],
        timeout=15,
    )
    phone_contacts = parse_contacts_output(contacts_out)

    dl_out = _run_adb_text(adb_path, target, ["shell", "ls", "-1t", "/sdcard/Download", "/sdcard/Documents"])
    phone_files = [
        line.strip()
        for line in dl_out.splitlines()
        if line.strip() and not line.strip().endswith(":") and not line.strip().startswith("ls:")
    ][:60]

    whatsapp_chats: List[str] = []
    if include_whatsapp_visible and dump_ui_fn is not None:
        ui_root = dump_ui_fn(target)
        if ui_root is not None:
            for node in ui_root.iter("node"):
                if node.get("resource-id") == "com.whatsapp:id/conversations_row_contact_name":
                    txt = (node.get("text") or "").strip()
                    if txt and txt not in whatsapp_chats:
                        whatsapp_chats.append(txt)

    merge_stats = {"added_contacts": 0, "added_chats": 0}
    try:
        from backend.memory.profile_store import profile_store
        merge_stats = profile_store.merge_scanned_phone_data(phone_contacts, whatsapp_chats)
    except Exception as e:
        app_logger.warning(f"[PhoneScanner] ProfileStore merge skipped: {e}")

    snapshot = {
        "scanned_at": time.time(),
        "device": target,
        "packages_count": len(packages),
        "packages": packages[:80],
        "contacts_count": len(phone_contacts),
        "contacts_sample": phone_contacts[:50],
        "files_count": len(phone_files),
        "files": phone_files,
        "whatsapp_chats_visible": whatsapp_chats,
        "profile_merge": merge_stats,
    }
    try:
        os.makedirs(PHONE_CONTEXT_FILE.parent, exist_ok=True)
        with open(PHONE_CONTEXT_FILE, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=2, ensure_ascii=False)
    except Exception as e:
        app_logger.warning(f"[PhoneScanner] Failed saving snapshot: {e}")

    return snapshot
