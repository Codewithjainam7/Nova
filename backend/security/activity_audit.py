"""Offline-capable local laptop activity, absence, and tamper auditor for ADA & WESKER."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.focus_shield import KNOWN_GAME_PROCESSES, LOCK_SCREEN_PROCESSES
from backend.core.logger import app_logger


DEFAULT_ACTIVITY_LOG = Path.home() / ".ada" / "activity_events.jsonl"
DEFAULT_AUDIT_DB = Path.home() / ".ada" / "action_audit.db"
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_APP_LOG = _PROJECT_ROOT / "logs" / "app.log"

_GAME_TITLE_KEYWORDS = (
    "resident evil",
    "biohazard",
    "valorant",
    "counter-strike",
    "elden ring",
    "grand theft auto",
    "gta",
    "cyberpunk",
    "minecraft",
    "roblox",
    "forza",
    "apex legends",
    "fortnite",
    "steam",
    "epic games",
)

_DIAGNOSTIC_TAMPER_TOOLS = {
    "crashreport.exe",
    "werfault.exe",
    "msinfo32.exe",
    "dxdiag.exe",
    "taskmgr.exe",
    "regedit.exe",
    "mmc.exe",
}

_NON_GAME_USER_PROCS = {
    "brave.exe",
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "opera.exe",
    "explorer.exe",
    "electron.exe",
    "antigravity.exe",
    "code.exe",
    "cursor.exe",
    "windsurf.exe",
    "pycharm64.exe",
    "idea64.exe",
    "studio64.exe",
    "devenv.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "cmd.exe",
    "searchhost.exe",
    "applicationframehost.exe",
    "snippingtool.exe",
    "spotify.exe",
    "whatsapp.exe",
    "telegram.exe",
    "discord.exe",
}


def is_laptop_activity_query(text: str) -> bool:
    """Detects natural user queries asking if anyone used or tampered with the laptop in their absence."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip())
    if not q:
        return False

    direct_phrases = (
        "in my absence",
        "while i was away",
        "while i was gone",
        "while i was not here",
        "while i was not there",
        "when i was not there",
        "when i was not here",
        "when i was away",
        "when i was gone",
        "when i wasn't",
        "while i wasn't",
        "while i was out",
        "while i left",
        "was anyone on my laptop",
        "was anyone on my pc",
        "laptop activity",
        "pc activity",
        "who used my laptop",
        "who used my pc",
        "who touched my laptop",
        "who touched my pc",
        "did anyone use my laptop",
        "did anyone use my pc",
        "did anyone touch my laptop",
        "did anyone touch my pc",
        "did anyone open my laptop",
        "did anyone open my pc",
        "did anyone access my laptop",
        "did anyone play",
        "someone used my laptop",
        "someone touched my laptop",
        "anyone temper",
        "anyone tamper",
        "tamper with my laptop",
        "temper with my laptop",
        "tamper my laptop",
        "temper my laptop",
        "tampered with my laptop",
        "tempered with my laptop",
        "kisi ne laptop",
        "kisi ne mera laptop",
        "kisi ne pc",
        "kisne laptop",
        "kisne mera laptop",
        "mere jane ke baad",
        "jab main nahi tha",
        "jab mai nahi tha",
        "jab main bahar tha",
        "laptop chhuya",
        "laptop chua",
        "koi mere laptop",
        "koi laptop pe",
        "koi laptop par",
        "use kiya kya",
    )
    if any(p in q for p in direct_phrases):
        return True

    has_device = any(d in q for d in ("laptop", "pc", "computer", "system", "machine"))
    has_tamper = any(t in q for t in ("tamper", "temper", "intruder", "absence", "unattended"))
    has_actor = any(a in q for a in ("anyone", "somebody", "someone", "brother", "who "))
    has_action = any(v in q for v in ("used", "use", "touched", "opened", "played", "activity", "logged in"))
    return (has_tamper and has_device) or (has_device and has_actor and has_action and "how to" not in q)


_SELF_INTERNAL_PROCS = {
    "electron.exe",
    "python.exe",
    "pythonw.exe",
}

def _parse_hours_from_query(query: str, default_hours: float = 6.0) -> float:
    q = (query or "").lower()
    m_min = re.search(r"\b(?:last|past)\s+(\d+(?:\.\d+)?)\s*(?:min|mins|minute|minutes)\b", q)
    if m_min:
        return max(0.25, float(m_min.group(1)) / 60.0)
    m_hr = re.search(r"\b(?:last|past)\s+(\d+(?:\.\d+)?)\s*(?:hr|hrs|hour|hours)\b", q)
    if m_hr:
        return max(0.5, min(168.0, float(m_hr.group(1))))
    if "today" in q or "tonight" in q:
        return 16.0
    if "yesterday" in q:
        return 36.0
    return default_hours


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def _friendly_app_label(proc_name: str, window_title: str) -> str:
    p = (proc_name or "").lower().strip()
    t = (window_title or "").strip()
    tl = t.lower()
    if p in ("re9.exe", "re8.exe", "re4.exe", "re2.exe", "re3.exe", "re7.exe", "biohazard.exe") or "resident evil" in tl:
        return f"Resident Evil ({proc_name or 'game'})"
    if p == "crashreport.exe" or "crash report" in tl:
        return f"Game Crash Reporter ({proc_name or 'crashreport.exe'})"
    if p == "msinfo32.exe":
        return "System Information (msinfo32.exe)"
    if p in LOCK_SCREEN_PROCESSES:
        return f"Windows Lock Screen ({p})"
    if p:
        return p
    return t[:40] or "unknown"


def _is_game_or_suspicious(proc_name: str, window_title: str, mode: str = "") -> Optional[str]:
    p = (proc_name or "").lower().strip()
    t = (window_title or "").lower().strip()
    if p in LOCK_SCREEN_PROCESSES:
        return None
    if p in _DIAGNOSTIC_TAMPER_TOOLS or "crash report" in t:
        return "diagnostic_or_crash"
    # Never classify browsers, IDEs, or OS utilities as game launches from tab/window text
    if p in _NON_GAME_USER_PROCS:
        return None
    if p in KNOWN_GAME_PROCESSES or any(k in t for k in _GAME_TITLE_KEYWORDS):
        return "game"
    if re.match(r"^re[0-9]+\.exe$", p):
        return "game"
    if mode == "gaming" and p:
        return "game"
    return None


def _read_activity_jsonl(path: Path, cutoff: float) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    events: List[Dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-2000:]
        for ln in lines:
            if not ln.strip():
                continue
            try:
                obj = json.loads(ln)
            except Exception:
                continue
            ts = float(obj.get("timestamp", 0.0) or 0.0)
            if ts >= cutoff:
                events.append(obj)
    except Exception:
        pass
    return events


def _read_app_log_security_events(app_log_path: Path, cutoff: float) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extracts FocusShield transitions, FaceIdentity checks, and WakeWord triggers from recent app.log tail."""
    transitions: List[Dict[str, Any]] = []
    face_checks: List[Dict[str, Any]] = []
    wake_events: List[Dict[str, Any]] = []

    if not app_log_path.exists():
        return transitions, face_checks, wake_events

    try:
        size = app_log_path.stat().st_size
        with open(app_log_path, "rb") as f:
            if size > 2_500_000:
                f.seek(size - 2_500_000)
                f.readline()  # discard partial line
            chunk = f.read().decode("utf-8", errors="ignore")
    except Exception:
        return transitions, face_checks, wake_events

    ts_re = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\b")
    fs_re = re.compile(r"\[FocusShield\]\s*Mode transition:\s*(\w+)\s*->\s*(\w+)\s*\(proc=([^)]*)\)")
    fi_re = re.compile(r"\[FaceIdentity\]\s*.*detected=(\d+)\s+recognized=(\[[^\]]*\])")

    for ln in chunk.splitlines():
        m_ts = ts_re.match(ln)
        if not m_ts:
            continue
        try:
            ts = datetime.strptime(m_ts.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except Exception:
            continue
        if ts < cutoff:
            continue

        if "[FocusShield] Mode transition:" in ln:
            m_fs = fs_re.search(ln)
            if m_fs:
                transitions.append({
                    "timestamp": ts,
                    "old_mode": m_fs.group(1),
                    "mode": m_fs.group(2),
                    "process": (m_fs.group(3) or "").strip(),
                    "source": "focus_shield_log",
                })
        elif "[FaceIdentity]" in ln:
            m_fi = fi_re.search(ln)
            if m_fi:
                face_checks.append({
                    "timestamp": ts,
                    "detected": int(m_fi.group(1)),
                    "recognized_raw": m_fi.group(2),
                })
            elif "No faces detected" in ln:
                face_checks.append({"timestamp": ts, "detected": 0, "recognized_raw": "[]"})
        elif "[WakeWord] Wake word detected" in ln or "[WakeWord] Groq Whisper" in ln:
            wake_events.append({"timestamp": ts, "note": ln.split(" - ", 1)[-1][:120]})

    return transitions, face_checks, wake_events


def _read_recall_events(recall_db_path: Optional[str], cutoff: float, limit: int = 200) -> List[Dict[str, Any]]:
    from backend.context.window_observer import WindowObserver, DEFAULT_RECALL_DB

    dbp = Path(recall_db_path) if recall_db_path else Path(os.getenv("ADA_RECALL_DB", "") or DEFAULT_RECALL_DB)
    if not dbp.exists():
        return []

    rows = []
    try:
        conn = sqlite3.connect(str(dbp), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, timestamp, process_name, window_title, encrypted_text "
            "FROM recall_frames WHERE timestamp >= ? ORDER BY timestamp DESC LIMIT ?",
            (cutoff, max(400, limit)),
        ).fetchall()
        conn.close()
        rows = list(reversed(rows))
    except Exception:
        return []

    # Instantiate lightweight crypto without mutating singleton observer
    obs = WindowObserver(db_path=str(dbp))
    out: List[Dict[str, Any]] = []
    for r in rows:
        snippet = ""
        try:
            plain = obs._crypto.decrypt(r["encrypted_text"])
            snippet = " ".join((plain or "").split())[:240]
        except Exception:
            pass
        out.append({
            "id": r["id"],
            "timestamp": float(r["timestamp"]),
            "process": (r["process_name"] or "").strip(),
            "title": (r["window_title"] or "").strip(),
            "snippet": snippet,
            "source": "recall",
        })
    return out


def _read_windows_session_events(cutoff: float) -> List[Dict[str, Any]]:
    if sys.platform != "win32":
        return []
    sec_from_now = max(60, int(time.time() - cutoff))
    ps_script = (
        f"$since = (Get-Date).AddSeconds(-{sec_from_now}); "
        "Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=$since} -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Id -in @(566, 1, 42, 107, 506, 507, 7001, 7002) -and ($_.ProviderName -match 'Kernel-Power|Power-Troubleshooter|Winlogon') } | "
        "Select-Object -First 25 @{N='iso';E={$_.TimeCreated.ToString('o')}}, Id, @{N='msg';E={($_.Message -replace '\\s+', ' ').Trim()}} | "
        "ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=4,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed = [parsed]
        events: List[Dict[str, Any]] = []
        for item in parsed or []:
            msg = str(item.get("msg") or "")
            iso_val = str(item.get("iso") or "")
            try:
                ts = datetime.fromisoformat(iso_val).timestamp()
            except Exception:
                continue
            if ts < cutoff:
                continue
            reason_m = re.search(r"Reason\s+([A-Za-z0-9_]+)", msg)
            reason = reason_m.group(1) if reason_m else ""
            if int(item.get("Id", 0)) == 566 and reason in ("SessionUnlock", "InputPoUserPresent", "InputHid"):
                events.append({"timestamp": ts, "event_id": 566, "reason": reason, "message": msg[:160]})
            elif int(item.get("Id", 0)) in (1, 42, 107, 506, 507, 7001, 7002):
                short_reason = reason or msg.split(".")[0][:80]
                if "returned from a low power state" in msg.lower():
                    short_reason = "System woke from sleep/low-power state"
                elif "entering sleep" in msg.lower():
                    sr = re.search(r"Sleep Reason:\s*([A-Za-z0-9 _-]+)", msg)
                    short_reason = f"System entered sleep ({sr.group(1).strip()})" if sr else "System entered sleep"
                elif "resumed from sleep" in msg.lower():
                    short_reason = "System resumed from sleep"
                events.append({"timestamp": ts, "event_id": int(item["Id"]), "reason": short_reason, "message": msg[:160]})
        return sorted(events, key=lambda x: x["timestamp"])
    except Exception:
        return []


def _read_audit_actions(audit_db_path: Optional[str], cutoff: float) -> List[Dict[str, Any]]:
    dbp = Path(audit_db_path) if audit_db_path else DEFAULT_AUDIT_DB
    if not dbp.exists():
        return []
    try:
        conn = sqlite3.connect(str(dbp))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT timestamp, intent, app, status, output_summary FROM action_audit_log WHERE timestamp >= ? ORDER BY timestamp DESC LIMIT 20",
            (cutoff,),
        ).fetchall()
        conn.close()
        return [
            {
                "timestamp": float(r["timestamp"]),
                "intent": r["intent"],
                "app": r["app"],
                "status": r["status"],
                "summary": (r["output_summary"] or "")[:120],
            }
            for r in rows
        ]
    except Exception:
        return []


def inspect_laptop_activity(
    query: str = "",
    hours: Optional[float] = None,
    *,
    since_ts: Optional[float] = None,
    until_ts: Optional[float] = None,
    recall_db_path: Optional[str] = None,
    app_log_path: Optional[str] = None,
    activity_log_path: Optional[str] = None,
    audit_db_path: Optional[str] = None,
    include_windows_events: bool = True,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Builds an offline forensic summary of recent laptop usage, games launched, lock/unlock events, and camera posture."""
    now = float(until_ts if until_ts is not None else (now_ts if now_ts is not None else time.time()))
    if since_ts is not None:
        cutoff = float(since_ts)
        lookback_hrs = round(max(0.02, (now - cutoff) / 3600.0), 2)
    else:
        lookback_hrs = float(hours if hours is not None else _parse_hours_from_query(query, default_hours=6.0))
        cutoff = now - (lookback_hrs * 3600.0)

    act_events = [e for e in _read_activity_jsonl(Path(activity_log_path) if activity_log_path else DEFAULT_ACTIVITY_LOG, cutoff) if float(e.get("timestamp", 0)) <= now]
    log_fs, face_checks, wake_events = _read_app_log_security_events(
        Path(app_log_path) if app_log_path else DEFAULT_APP_LOG,
        cutoff,
    )
    log_fs = [e for e in log_fs if float(e.get("timestamp", 0)) <= now]
    face_checks = [e for e in face_checks if float(e.get("timestamp", 0)) <= now]
    wake_events = [e for e in wake_events if float(e.get("timestamp", 0)) <= now]
    recall_events = [e for e in _read_recall_events(recall_db_path, cutoff) if float(e.get("timestamp", 0)) <= now]
    win_events = [e for e in (_read_windows_session_events(cutoff) if include_windows_events else []) if float(e.get("timestamp", 0)) <= now]
    audit_actions = [e for e in _read_audit_actions(audit_db_path, cutoff) if float(e.get("timestamp", 0)) <= now]

    # Merge FocusShield / Activity JSONL + log transitions (deduplicated near-identical timestamps)
    merged_transitions: List[Dict[str, Any]] = []
    seen_keys = set()
    for ev in sorted([*act_events, *log_fs], key=lambda x: float(x.get("timestamp", 0))):
        ts = float(ev.get("timestamp", 0))
        proc = str(ev.get("process") or ev.get("active_process") or "").lower().strip()
        mode = str(ev.get("mode") or "")
        key = (int(ts // 3), proc, mode)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        merged_transitions.append({
            "timestamp": ts,
            "process": proc,
            "mode": mode,
            "title": str(ev.get("title") or ""),
        })

    # Detect suspicious/game/diagnostic launches & lock-screen events
    game_alerts: List[Dict[str, Any]] = []
    lock_events: List[Dict[str, Any]] = []
    app_timeline: Dict[str, Dict[str, Any]] = {}

    def _register_app(ts: float, proc: str, title: str, detail: str = ""):
        p = (proc or "").lower().strip()
        t = (title or "").strip()
        if not p:
            return
        if p in LOCK_SCREEN_PROCESSES:
            lock_events.append({"timestamp": ts, "kind": "screen_locked", "label": f"Windows Lock Screen ({p})"})
            return
        bucket_key = p
        entry = app_timeline.setdefault(
            bucket_key,
            {"process": p or "window", "first_ts": ts, "last_ts": ts, "count": 0, "titles": [], "details": []},
        )
        entry["first_ts"] = min(entry["first_ts"], ts)
        entry["last_ts"] = max(entry["last_ts"], ts)
        entry["count"] += 1
        if t and not t.startswith("FocusShield:") and t not in entry["titles"] and len(entry["titles"]) < 4:
            entry["titles"].append(t[:90])
        if detail and detail not in entry["details"] and len(entry["details"]) < 2:
            entry["details"].append(detail[:120])

    for ev in recall_events:
        ts, proc, title, snip = ev["timestamp"], ev["process"], ev["title"], ev["snippet"]
        kind = _is_game_or_suspicious(proc, title)
        if kind:
            game_alerts.append({
                "timestamp": ts,
                "kind": kind,
                "process": proc,
                "title": title,
                "label": _friendly_app_label(proc, title),
                "snippet": snip[:140],
            })
        _register_app(ts, proc, title, snip)

    for ev in merged_transitions:
        ts, proc, mode, title = ev["timestamp"], ev["process"], ev["mode"], ev["title"]
        if proc in LOCK_SCREEN_PROCESSES:
            lock_events.append({"timestamp": ts, "kind": "screen_locked", "label": f"Windows Lock Screen ({proc})"})
            continue
        kind = _is_game_or_suspicious(proc, title, mode=mode)
        if kind:
            game_alerts.append({
                "timestamp": ts,
                "kind": kind,
                "process": proc,
                "title": title,
                "label": _friendly_app_label(proc, title),
                "snippet": f"FocusShield transition -> {mode}",
            })
        _register_app(ts, proc, title or (f"FocusShield:{mode}" if mode else ""))

    for we in win_events:
        lock_events.append({
            "timestamp": we["timestamp"],
            "kind": f"win_{we.get('reason', we.get('event_id'))}",
            "label": f"Windows {we.get('reason') or ('Event ' + str(we.get('event_id')))}",
        })

    lock_events.sort(key=lambda x: x["timestamp"])
    game_alerts.sort(key=lambda x: x["timestamp"])

    # Collapse clustered game/crash/diagnostic alerts into readable bullet lines
    alert_bullets: List[str] = []
    if game_alerts:
        grouped: Dict[str, Dict[str, Any]] = {}
        for ga in game_alerts:
            lbl = ga["label"]
            g = grouped.setdefault(lbl, {"first": ga["timestamp"], "last": ga["timestamp"], "hits": 0, "kind": ga["kind"], "sample": ga["title"] or ga["snippet"]})
            g["first"] = min(g["first"], ga["timestamp"])
            g["last"] = max(g["last"], ga["timestamp"])
            g["hits"] += 1
        for lbl, info in grouped.items():
            tspan = _fmt_time(info["first"]) if abs(info["last"] - info["first"]) < 5 else f"{_fmt_time(info['first'])}–{_fmt_time(info['last'])}"
            sample = f" — `{info['sample'][:90]}`" if info["sample"] else ""
            tag = "Game Launch / Activity" if info["kind"] == "game" else "Crash / System Info Tool"
            alert_bullets.append(f"- **{tag}** (`{tspan}`, {info['hits']} event(s)): **{lbl}**{sample}")

    # Highlight non-self apps used, ordered by most recent activity first
    external_apps = [
        v for k, v in sorted(app_timeline.items(), key=lambda kv: kv[1]["last_ts"], reverse=True)
        if k not in _SELF_INTERNAL_PROCS and not k.startswith("task switching")
    ]
    app_bullets: List[str] = []
    for app_info in external_apps[:10]:
        tspan = (
            _fmt_time(app_info["first_ts"])
            if abs(app_info["last_ts"] - app_info["first_ts"]) < 15
            else f"{_fmt_time(app_info['first_ts'])}–{_fmt_time(app_info['last_ts'])}"
        )
        titles_str = "; ".join(app_info["titles"][:3]) if app_info["titles"] else "active window"
        app_bullets.append(f"- **{app_info['process']}** (`{tspan}`, {app_info['count']} capture(s)): {titles_str}")

    lock_bullets: List[str] = []
    seen_lock_bucket = set()
    for le in lock_events:
        b = (int(le["timestamp"] // 10), le["label"])
        if b in seen_lock_bucket:
            continue
        seen_lock_bucket.add(b)
        lock_bullets.append(f"- `{_fmt_time(le['timestamp'])}`: {le['label']}")

    # Camera / FaceIdentity honest summary
    if face_checks:
        latest_fc = face_checks[-1]
        unknown_hits = [fc for fc in face_checks if fc["detected"] > 0 and fc["recognized_raw"] == "[]"]
        if unknown_hits:
            last_u = unknown_hits[-1]
            face_note = (
                f"Webcam checks ran {len(face_checks)} time(s); {len(unknown_hits)} check(s) saw an unrecognized face "
                f"(latest at `{_fmt_time(last_u['timestamp'])}`), though no background intruder photo was stored during lock/game launches."
            )
        else:
            face_note = f"Webcam ran {len(face_checks)} check(s) (latest at `{_fmt_time(latest_fc['timestamp'])}`: recognized={latest_fc['recognized_raw']})."
    else:
        face_note = "No background webcam face checks ran during this window (camera only activates on explicit check or live HUD toggle)."

    has_tamper = bool(game_alerts) or any("SessionUnlock" in le["label"] or "InputPoUserPresent" in le["label"] for le in lock_events)
    if game_alerts:
        game_names = list(dict.fromkeys(g["label"] for g in game_alerts if g["kind"] == "game"))
        if game_names:
            headline = (
                f"Yes, Boss — local telemetry caught game/tamper activity in the last {lookback_hrs:g}h: "
                f"**{', '.join(game_names)}** was launched on your laptop."
            )
        else:
            headline = f"Yes, Boss — suspicious crash/diagnostic tool activity was logged in the last {lookback_hrs:g}h."
    elif external_apps or lock_events:
        headline = f"Here is the local activity & session audit for the last {lookback_hrs:g}h — no game launches were detected, though foreground/session events were recorded."
    else:
        headline = f"No external tampering, game launches, or user activity were found in local Recall/FocusShield logs over the last {lookback_hrs:g}h, Boss."

    sections = [headline]
    if alert_bullets:
        sections.append("**Game / Crash / Tamper Alerts:**\n" + "\n".join(alert_bullets))
    if lock_bullets:
        sections.append("**Screen Lock & Wake/Unlock Events:**\n" + "\n".join(lock_bullets[-10:]))
    if app_bullets:
        sections.append("**Applications Observed (Recall & FocusShield):**\n" + "\n".join(app_bullets[:8]))
    sections.append(f"**Webcam / Face Identity:** {face_note}")
    if wake_events:
        sections.append(f"**Voice Wake Triggers:** {len(wake_events)} mic wake event(s) recorded (latest `{_fmt_time(wake_events[-1]['timestamp'])}`).")

    summary_text = "\n\n".join(sections)
    app_logger.info(f"[ActivityAudit] Audited last {lookback_hrs:g}h: tamper={has_tamper}, game_alerts={len(game_alerts)}, apps={len(external_apps)}, lock_events={len(lock_events)}")

    return {
        "status": "ok",
        "hours": lookback_hrs,
        "tamper_detected": has_tamper,
        "game_alerts": game_alerts,
        "lock_events": lock_events,
        "apps_observed": external_apps,
        "face_checks": face_checks,
        "wake_events": wake_events,
        "audit_actions_count": len(audit_actions),
        "summary_text": summary_text,
    }
