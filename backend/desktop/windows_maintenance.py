"""Offline-first Windows maintenance, update checking, screenshot, and app status helpers.

Shared by TelegramBotBridge and KernelPipeline so zero-LLM system actions work reliably
even when cloud LLM providers are rate-limited.
"""

from __future__ import annotations

import ast
import ctypes
import io
import json
import operator
import os
import re
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logger import app_logger


_SETTINGS_PAGE_KEYWORDS: List[Tuple[str, str, str]] = [
    ("windows update", "Windows Update", "ms-settings:windowsupdate"),
    ("wi-fi", "Wi-Fi Settings", "ms-settings:network-wifi"),
    ("wifi", "Wi-Fi Settings", "ms-settings:network-wifi"),
    ("bluetooth", "Bluetooth Settings", "ms-settings:bluetooth"),
    ("display", "Display Settings", "ms-settings:display"),
    ("screen", "Display Settings", "ms-settings:display"),
    ("sound", "Sound Settings", "ms-settings:sound"),
    ("volume", "Sound Settings", "ms-settings:sound"),
    ("notification", "Notifications Settings", "ms-settings:notifications"),
    ("battery", "Power & Battery Settings", "ms-settings:powersleep"),
    ("power", "Power & Battery Settings", "ms-settings:powersleep"),
    ("storage", "Storage Settings", "ms-settings:storagesense"),
    ("network", "Network Settings", "ms-settings:network"),
    ("internet", "Network Settings", "ms-settings:network"),
    ("privacy", "Privacy & Security Settings", "ms-settings:privacy"),
    ("personalization", "Personalization Settings", "ms-settings:personalization"),
    ("theme", "Themes Settings", "ms-settings:themes"),
    ("installed apps", "Installed Apps Settings", "ms-settings:appsfeatures"),
    ("default apps", "Default Apps Settings", "ms-settings:defaultapps"),
    ("apps", "Apps Settings", "ms-settings:appsfeatures"),
    ("account", "Account Settings", "ms-settings:yourinfo"),
    ("time", "Date & Time Settings", "ms-settings:dateandtime"),
    ("date", "Date & Time Settings", "ms-settings:dateandtime"),
    ("language", "Language Settings", "ms-settings:regionlanguage"),
    ("gaming", "Gaming Settings", "ms-settings:gaming-gamebar"),
    ("accessibility", "Accessibility Settings", "ms-settings:easeofaccess-display"),
]


UPDATE_INSTALL_SCRIPT_PATH = Path.home() / ".ada" / "install_windows_updates.ps1"
UPDATE_INSTALL_STATUS_PATH = Path.home() / ".ada" / "update_install_status.json"
UPDATE_INSTALL_LOG_PATH = Path.home() / ".ada" / "update_install.log"


def is_install_updates_command(text: str) -> bool:
    """Returns True when the user asks to actually start downloading/installing Windows or driver updates."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    if not q:
        return False
    if q in {"/updateall", "/installupdates", "/install_updates", "update all", "install updates", "install all", "start updating", "start updating all", "run updates", "update everything"}:
        return True
    if any(bad in q for bad in ("check ", "are there", "any update", "any driver", "status", "progress")):
        return False
    install_verbs = ("start updating", "update all", "install all", "install update", "install updates", "install driver", "install drivers", "update driver", "update drivers", "update everything", "download and install", "download & install", "apply update", "apply all", "run windows update", "begin updating", "start update")
    return any(v in q for v in install_verbs)


def is_update_progress_query(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "/updateprogress",
        "update progress",
        "update status",
        "updates status",
        "how are the updates",
        "are updates done",
        "update result",
    }


def _click_windows_update_button(wait_sec: float = 6.0) -> Dict[str, Any]:
    """Opens Windows Update Settings and clicks the real update action button via UI Automation."""
    opened = open_settings_uri("ms-settings:windowsupdate")
    if os.name != "nt" or not opened:
        return {"settings_opened": opened, "clicked_button": None, "status_note": "Could not open Windows Update Settings."}

    target_labels = (
        "download & install all",
        "download and install all",
        "install all",
        "download & install",
        "download and install",
        "download now",
        "install now",
        "check for updates",
    )

    try:
        import uiautomation as auto

        deadline = time.monotonic() + max(1.0, wait_sec)
        win = None
        with auto.UIAutomationInitializerInThread():
            while time.monotonic() < deadline:
                cand = auto.WindowControl(searchDepth=1, Name="Settings")
                if cand.Exists(0.4, 0.2):
                    win = cand
                    break
                time.sleep(0.35)

            if win is None:
                return {"settings_opened": True, "clicked_button": None, "status_note": "Settings opened, but window handle was not visible to UI Automation (may be locked or minimized)."}

            # Give the Windows Update page a moment to populate action buttons
            time.sleep(1.8)
            found_btns: Dict[str, Tuple[str, Any]] = {}
            stack = [(win, 0)]
            visited = 0
            while stack and visited < 500:
                ctrl, depth = stack.pop()
                visited += 1
                try:
                    ctype = ctrl.ControlTypeName
                    name = (ctrl.Name or "").strip()
                    if ctype in ("ButtonControl", "HyperlinkControl") and name:
                        found_btns.setdefault(name.lower(), (name, ctrl))
                    if depth < 10:
                        for child in ctrl.GetChildren():
                            stack.append((child, depth + 1))
                except Exception:
                    continue

            for want in target_labels:
                match = found_btns.get(want)
                if match is not None:
                    label, ctrl = match
                    try:
                        inv = ctrl.GetInvokePattern()
                        inv.Invoke()
                    except Exception:
                        ctrl.Click(simulateMove=False)
                    return {
                        "settings_opened": True,
                        "clicked_button": label,
                        "status_note": f"Clicked '{label}' inside Windows Update Settings.",
                    }

            visible_sample = [v[0] for v in list(found_btns.values())[:6]]
            return {
                "settings_opened": True,
                "clicked_button": None,
                "status_note": (
                    f"Opened Settings -> Windows Update, no install button was found (visible buttons: {', '.join(visible_sample) or 'none'})."
                ),
            }
    except Exception as e:
        app_logger.debug(f"[WindowsMaintenance] UIA Windows Update click failed: {e}")
        return {
            "settings_opened": True,
            "clicked_button": None,
            "status_note": f"Opened Settings -> Windows Update (UI click skipped: {e}).",
        }


def write_update_install_script(
    include_drivers: bool = True,
    script_path: Optional[Path] = None,
    status_path: Optional[Path] = None,
    log_path: Optional[Path] = None,
) -> Path:
    """Writes an auditable official Windows Update COM installer (cached-first, per-update, never forces reboot)."""
    sp = Path(script_path or UPDATE_INSTALL_SCRIPT_PATH)
    st = Path(status_path or UPDATE_INSTALL_STATUS_PATH)
    lp = Path(log_path or UPDATE_INSTALL_LOG_PATH)
    sp.parent.mkdir(parents=True, exist_ok=True)
    st_escaped = str(st).replace("'", "''")
    lp_escaped = str(lp).replace("'", "''")
    include_drv_ps = "$true" if include_drivers else "$false"

    ps = rf"""$ErrorActionPreference = 'Stop'
$statusPath = '{st_escaped}'
$logPath = '{lp_escaped}'
$includeDrivers = {include_drv_ps}
$scriptResults = @()
$rebootReq = $false
$okCount = 0
$failCount = 0

function Log-Line($msg) {{
    $line = ("[" + (Get-Date -Format 'HH:mm:ss') + "] " + $msg)
    Write-Host $line
    try {{ Add-Content -Path $logPath -Value $line -Encoding UTF8 }} catch {{}}
}}

function Write-Status($stage, $message, $extra = @{{}}) {{
    $payload = @{{
        stage = $stage
        message = $message
        pid = $PID
        log_path = $logPath
        timestamp = (Get-Date).ToString('o')
    }}
    foreach ($k in $extra.Keys) {{ $payload[$k] = $extra[$k] }}
    try {{
        $tmp = "$statusPath.tmp"
        $payload | ConvertTo-Json -Depth 6 -Compress | Set-Content -Path $tmp -Encoding UTF8
        Move-Item -Path $tmp -Destination $statusPath -Force
    }} catch {{}}
}}

try {{
    try {{ Set-Content -Path $logPath -Value ("=== ADA Windows Update Installer started " + (Get-Date).ToString('o') + " ===") -Encoding UTF8 }} catch {{}}
    Log-Line 'ADA Windows Update Installer starting (Software + Drivers, no auto-reboot)...'
    Write-Status 'searching' 'Checking Windows Update catalog (cached-first)...'

    $session = New-Object -ComObject Microsoft.Update.Session
    $searcher = $session.CreateUpdateSearcher()
    $toProcess = New-Object -ComObject Microsoft.Update.UpdateColl

    # Fast cached-catalog lookup first so we never hang on an active online scan lock
    $searcher.Online = $false
    $swRes = $searcher.Search("IsInstalled=0 and Type='Software' and IsHidden=0")
    foreach ($u in $swRes.Updates) {{
        [void]$toProcess.Add($u)
    }}
    if ($includeDrivers) {{
        try {{
            $drvRes = $searcher.Search("IsInstalled=0 and Type='Driver' and IsHidden=0")
            foreach ($u in $drvRes.Updates) {{
                [void]$toProcess.Add($u)
            }}
        }} catch {{
            Log-Line ("Driver catalog query warning: " + $_.Exception.Message)
        }}
    }}

    if ($toProcess.Count -eq 0) {{
        Log-Line 'Cached catalog returned 0 updates; running live Microsoft Update scan...'
        Write-Status 'searching' 'Running live Microsoft Update scan...'
        $searcher.Online = $true
        $swRes = $searcher.Search("IsInstalled=0 and Type='Software' and IsHidden=0")
        foreach ($u in $swRes.Updates) {{
            [void]$toProcess.Add($u)
        }}
        if ($includeDrivers) {{
            $drvRes = $searcher.Search("IsInstalled=0 and Type='Driver' and IsHidden=0")
            foreach ($u in $drvRes.Updates) {{
                [void]$toProcess.Add($u)
            }}
        }}
    }}

    $total = [int]$toProcess.Count
    if ($total -eq 0) {{
        Log-Line 'No pending updates found.'
        Write-Status 'completed' 'No pending software or driver updates found.' @{{ total = 0; succeeded = 0; failed = 0; reboot_required = $false; results = @() }}
        exit 0
    }}

    Log-Line ("Found {{0}} pending update(s)." -f $total)
    $titles = @()
    for ($t = 0; $t -lt $total; $t++) {{ $titles += [string]$toProcess.Item($t).Title }}
    Write-Status 'downloading' ("Found {{0}} update(s). Starting one-by-one download & install..." -f $total) @{{
        total = $total
        current_index = 0
        titles = $titles
        results = $scriptResults
    }}

    $codeMap = @{{ 0 = 'NotStarted'; 1 = 'InProgress'; 2 = 'Succeeded'; 3 = 'SucceededWithErrors'; 4 = 'Failed'; 5 = 'Aborted' }}

    for ($i = 0; $i -lt $total; $i++) {{
        $u = $toProcess.Item($i)
        $idx = $i + 1
        $title = [string]$u.Title
        try {{
            if (-not $u.EulaAccepted) {{ $u.AcceptEula() }}

            if (-not $u.IsDownloaded) {{
                Log-Line ("[{{0}}/{{1}}] Downloading: {{2}}" -f $idx, $total, $title)
                Write-Status 'downloading' ("[{{0}}/{{1}}] Downloading: {{2}}" -f $idx, $total, $title) @{{
                    total = $total
                    current_index = $idx
                    current_title = $title
                    succeeded = $okCount
                    failed = $failCount
                    results = $scriptResults
                }}
                $dlColl = New-Object -ComObject Microsoft.Update.UpdateColl
                [void]$dlColl.Add($u)
                $downloader = $session.CreateUpdateDownloader()
                $downloader.Updates = $dlColl
                $dlRes = $downloader.Download()
                if (-not $u.IsDownloaded) {{
                    $dlCode = [int]$dlRes.ResultCode
                    $dlNote = "Download incomplete (code $dlCode; WU may be busy with another OS update)"
                    Log-Line ("[{{0}}/{{1}}] SKIPPED: {{2}} - {{3}}" -f $idx, $total, $title, $dlNote)
                    $failCount++
                    $scriptResults += @{{ title = $title; result = 'DownloadFailed'; code = $dlCode; note = $dlNote }}
                    continue
                }}
            }}

            Log-Line ("[{{0}}/{{1}}] Installing: {{2}}" -f $idx, $total, $title)
            Write-Status 'installing' ("[{{0}}/{{1}}] Installing: {{2}}" -f $idx, $total, $title) @{{
                total = $total
                current_index = $idx
                current_title = $title
                succeeded = $okCount
                failed = $failCount
                results = $scriptResults
            }}

            $instColl = New-Object -ComObject Microsoft.Update.UpdateColl
            [void]$instColl.Add($u)
            $installer = $session.CreateUpdateInstaller()
            $installer.Updates = $instColl
            $installer.ForceQuiet = $true
            $instRes = $installer.Install()
            $rc = [int]$instRes.GetUpdateResult(0).ResultCode
            $lbl = if ($codeMap.ContainsKey($rc)) {{ $codeMap[$rc] }} else {{ "Code_$rc" }}
            if ($instRes.RebootRequired) {{ $rebootReq = $true }}
            if ($rc -eq 2) {{ $okCount++ }} else {{ $failCount++ }}
            $scriptResults += @{{ title = $title; result = $lbl; code = $rc }}
            Log-Line ("[{{0}}/{{1}}] [{{2}}] {{3}}" -f $idx, $total, $lbl, $title)
        }} catch {{
            $itemErr = $_.Exception.Message
            $failCount++
            $scriptResults += @{{ title = $title; result = 'Error'; code = -1; note = $itemErr }}
            Log-Line ("[{{0}}/{{1}}] ERROR: {{2}} - {{3}}" -f $idx, $total, $title, $itemErr)
        }}
    }}

    $summary = "Finished: $okCount succeeded, $failCount failed/skipped. Restart required: " + ($(if ($rebootReq) {{ 'Yes' }} else {{ 'No' }}))
    Log-Line $summary
    Write-Status 'completed' $summary @{{
        total = $total
        current_index = $total
        succeeded = $okCount
        failed = $failCount
        reboot_required = $rebootReq
        results = $scriptResults
    }}
}} catch {{
    $errMsg = $_.Exception.Message
    Log-Line ("FATAL ERROR: $errMsg")
    Write-Status 'error' $errMsg @{{ succeeded = $okCount; failed = $failCount; results = $scriptResults }}
    exit 1
}}
"""
    sp.write_text(ps, encoding="utf-8-sig")
    return sp


def get_windows_update_activity() -> Dict[str, Any]:
    """Reads live Windows Update OS activity (TiWorker/TrustedInstaller + recent Event Log entries)."""
    info: Dict[str, Any] = {"active_os_install": False, "active_procs": [], "recent_events": []}
    try:
        import psutil

        procs = []
        for p in psutil.process_iter(["name"]):
            try:
                nm = (p.info.get("name") or "").lower()
                if nm in ("tiworker.exe", "trustedinstaller.exe", "wusa.exe"):
                    procs.append(nm)
            except Exception:
                continue
        if procs:
            info["active_os_install"] = True
            info["active_procs"] = sorted(set(procs))
    except Exception:
        pass

    if os.name == "nt":
        try:
            ps = (
                "$evs = @(Get-WinEvent -LogName 'System' -MaxEvents 200 -ErrorAction SilentlyContinue | "
                "Where-Object { $_.ProviderName -like '*WindowsUpdate*' -and $_.Id -in 19,20,21,22,43,44 -and $_.TimeCreated -gt (Get-Date).AddMinutes(-60) } | "
                "Select-Object -First 4 | ForEach-Object { @{ time = $_.TimeCreated.ToString('HH:mm:ss'); id = [int]$_.Id; msg = ($_.Message -replace '\\s+', ' ').Trim() } }); "
                "$evs | ConvertTo-Json -Compress"
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            raw = (r.stdout or "").strip()
            if raw:
                parsed = json.loads(raw)
                info["recent_events"] = [parsed] if isinstance(parsed, dict) else list(parsed)
        except Exception:
            pass
    return info


def _is_pid_running(pid: Any) -> bool:
    try:
        if not pid:
            return False
        import psutil

        return psutil.pid_exists(int(pid))
    except Exception:
        return False


def _tail_log_lines(log_path: Path, count: int = 4) -> List[str]:
    try:
        if not log_path.exists():
            return []
        return [ln.strip() for ln in log_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines() if ln.strip()][-count:]
    except Exception:
        return []


def read_update_install_status(status_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    st = Path(status_path or UPDATE_INSTALL_STATUS_PATH)
    if not st.exists():
        return None
    try:
        return json.loads(st.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def format_update_install_status(
    data: Optional[Dict[str, Any]],
    include_os_activity: bool = True,
) -> str:
    lines: List[str] = []
    if not data:
        lines.append("No active or recent ADA update installer job found.")
    else:
        stage = str(data.get("stage") or "unknown")
        msg = str(data.get("message") or "")
        pid = data.get("pid")
        alive = _is_pid_running(pid) if pid else None
        is_stale = stage in {"searching", "downloading", "installing"} and alive is False

        elapsed_txt = ""
        ts_raw = data.get("timestamp")
        if ts_raw:
            try:
                dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                secs = max(0, int((datetime.now(dt.tzinfo) - dt).total_seconds()))
                elapsed_txt = f" | Last update {secs // 60}m {secs % 60}s ago" if secs >= 60 else f" | Last update {secs}s ago"
            except Exception:
                pass

        header_stage = f"{stage.upper()} - PROCESS EXITED" if is_stale else stage.upper()
        lines.append(f"Windows Update Install Status ({header_stage}){elapsed_txt}")
        if msg:
            lines.append(msg)
        if data.get("total"):
            cur_idx = int(data.get("current_index") or 0)
            lines.append(
                f"Progress: {cur_idx}/{int(data['total'])} | Succeeded: {int(data.get('succeeded') or 0)} | Failed/skipped: {int(data.get('failed') or 0)}"
            )
        if is_stale:
            lines.append("Note: The elevated PowerShell installer is no longer running (closed, crashed, or blocked by another Windows Update).")
            lp = Path(data.get("log_path") or UPDATE_INSTALL_LOG_PATH)
            tail = _tail_log_lines(lp, 3)
            if tail:
                lines.append("Last log lines:\n" + "\n".join(tail))

        results = list(data.get("results") or [])
        if results:
            for item in results[:10]:
                note_sfx = f" — {item['note']}" if item.get("note") else ""
                lines.append(f"- [{item.get('result', '?')}] {item.get('title', 'Update')}{note_sfx}")
            if len(results) > 10:
                lines.append(f"- ...and {len(results) - 10} more.")
        if stage == "completed":
            lines.append(f"Restart required: {'Yes (please reboot when convenient)' if data.get('reboot_required') else 'No'}")

    if include_os_activity:
        os_act = get_windows_update_activity()
        if os_act.get("active_os_install") or os_act.get("recent_events"):
            lines.append("")
            lines.append("Live Windows Update Service:")
            if os_act.get("active_os_install"):
                lines.append(f"- Active OS servicing processes: {', '.join(os_act.get('active_procs') or [])}")
            for ev in (os_act.get("recent_events") or [])[:3]:
                lines.append(f"- [{ev.get('time', '')}] {ev.get('msg', '')[:160]}")

    return "\n".join(lines).strip()


def start_windows_updates_install(include_drivers: bool = True, launch_elevated: bool = True) -> Dict[str, Any]:
    """Starts Software + Driver updates cleanly without colliding Settings UI + COM installer locks."""
    os_act = get_windows_update_activity()
    recent_os_busy = bool(os_act.get("active_os_install"))
    recent_ev_lines = [f"[{e.get('time', '')}] {e.get('msg', '')[:140]}" for e in (os_act.get("recent_events") or [])[:2]]

    uac_launched = False
    uac_note = ""
    ui_res: Dict[str, Any] = {"settings_opened": False, "clicked_button": None, "status_note": ""}
    script_path = None

    if os.name == "nt" and launch_elevated:
        # Check if Windows Update is actively installing a major OS update right now (avoids COM hang/collision)
        if recent_os_busy and any("installation started" in (e.get("msg") or "").lower() for e in (os_act.get("recent_events") or [])[:2]):
            summary = [
                "Windows Update is already installing another update right now",
                f"- Active servicing: {', '.join(os_act.get('active_procs') or ['tiworker.exe'])}",
                *[f"- {ln}" for ln in recent_ev_lines],
                "- Windows blocks a second driver/update install until the current one finishes.",
                "- Wait for it to finish (check /updateprogress anytime), then send /updateall again for the remaining driver updates.",
            ]
            return {
                "ok": False,
                "busy": True,
                "settings_opened": False,
                "clicked_button": None,
                "uac_launched": False,
                "script_path": None,
                "summary_text": "\n".join(summary),
            }

        try:
            script_path = write_update_install_script(include_drivers=include_drivers)
            for p in (UPDATE_INSTALL_STATUS_PATH, UPDATE_INSTALL_LOG_PATH):
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
            args = f'-NoProfile -ExecutionPolicy Bypass -File "{script_path}"'
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", args, None, 1)
            if int(rc) > 32:
                uac_launched = True
                uac_note = (
                    "Launched elevated Windows Update installer directly (cached-first, one-by-one Software + Drivers, no auto-reboot). "
                    "Click 'Yes' on the Windows UAC prompt on your laptop screen — I'll send live milestone updates and final results here."
                )
            else:
                uac_note = f"UAC prompt was declined or blocked (code {int(rc)}); falling back to Settings UI."
        except Exception as e:
            uac_note = f"Could not launch elevated installer: {e}; falling back to Settings UI."

    # Only click Settings UI directly when elevated COM installer wasn't launched (avoids double-locking WU service!)
    if not uac_launched:
        ui_res = _click_windows_update_button(wait_sec=6.0)

    lines = ["Starting Windows Updates"]
    if uac_note:
        lines.append(f"- Installer: {uac_note}")
    if ui_res.get("status_note"):
        lines.append(f"- Settings UI: {ui_res['status_note']}")
    if recent_os_busy:
        lines.append(f"- Note: Windows servicing ({', '.join(os_act.get('active_procs') or [])}) is active, so downloads may queue briefly.")
    lines.append("- Use /updateprogress anytime for live installer + Windows Event Log status.")

    return {
        "ok": bool(ui_res.get("clicked_button") or uac_launched),
        "busy": False,
        "settings_opened": bool(ui_res.get("settings_opened")),
        "clicked_button": ui_res.get("clicked_button"),
        "uac_launched": uac_launched,
        "script_path": str(script_path) if script_path else None,
        "summary_text": "\n".join(lines),
    }


def is_windows_update_query(text: str) -> bool:
    """Returns True for requests asking to check/view Windows, system, driver, or optional updates."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    if not q:
        return False
    if q in {
        "/updates",
        "/update",
        "/drivers",
        "/driver",
        "updates",
        "driver updates",
        "driver update",
        "optional updates",
        "windows update",
        "windows updates",
        "system updates",
        "system update",
    }:
        return True

    if any(bad in q for bad in ("status update", "update my code", "update the code", "update file", "update mission", "update resume", "update report")):
        return False

    explicit_phrases = (
        "windows update",
        "windows updates",
        "system update",
        "system updates",
        "os update",
        "driver update",
        "driver updates",
        "optional update",
        "optional updates",
        "additional update",
        "additional updates",
        "check for update",
        "check for updates",
        "check update",
        "check updates",
        "check driver",
        "check drivers",
        "any update",
        "any updates",
        "any driver",
        "pending update",
        "pending updates",
        "updates available",
        "update available",
        "updates to be done",
        "updates remaining",
        "updates left",
        "laptop update",
        "pc update",
    )
    if any(p in q for p in explicit_phrases):
        return True

    if ("update" in q or "driver" in q) and any(ctx in q for ctx in ("settings", "windows", "system", "laptop", "pc", "optional", "additional")) and any(
        act in q for act in ("check", "pending", "available", "installed", "need", "are there", "show", "open", "any")
    ):
        return True
    return False


def should_open_settings_for_updates(text: str) -> bool:
    q = (text or "").lower()
    return any(k in q for k in ("settings", "open update", "show update", "ms-settings"))


def resolve_single_settings_page(text: str) -> Optional[Tuple[str, str]]:
    """Matches clean single-page Settings launches while rejecting compound multi-step commands."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    if not q or "settings" not in q:
        return None
    if is_windows_update_query(q):
        return None
    if any(tok in q for tok in (" and ", " then ", " if ", " check ", " find ", " tell ", " see ", " whether ")):
        return None
    if not re.match(r"^(?:open|launch|show|go to)\s+", q):
        return None
    if len(q.split()) > 6:
        return None
    for kw, label, uri in _SETTINGS_PAGE_KEYWORDS:
        if kw in q:
            return (label, uri)
    return ("Settings", "ms-settings:")


def open_settings_uri(uri: str) -> bool:
    if os.name != "nt":
        return False
    try:
        os.startfile(uri)
        return True
    except Exception as e:
        app_logger.warning(f"[WindowsMaintenance] Failed opening Settings URI '{uri}': {e}")
        return False


def _run_update_powershell(online: bool, timeout_sec: float) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if os.name != "nt":
        return None, "Windows Update checks are only supported on Windows."

    online_flag = "$true" if online else "$false"
    ps = rf"""
$ErrorActionPreference = 'Stop'
$reboot = $false
if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') {{ $reboot = $true }}
if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') {{ $reboot = $true }}
$hf = @(Get-HotFix -ErrorAction SilentlyContinue | Sort-Object InstalledOn -Descending | Select-Object -First 3 | ForEach-Object {{
    @{{
        id = [string]$_.HotFixID
        desc = [string]$_.Description
        date = if ($_.InstalledOn) {{ $_.InstalledOn.ToString('yyyy-MM-dd') }} else {{ '' }}
    }}
}})
$session = New-Object -ComObject Microsoft.Update.Session
$searcher = $session.CreateUpdateSearcher()
$searcher.Online = {online_flag}
$swRes = $searcher.Search("IsInstalled=0 and Type='Software' and IsHidden=0")
$swItems = @()
foreach ($u in $swRes.Updates) {{
    $kbs = @($u.KBArticleIDs | ForEach-Object {{ "KB$_" }})
    $swItems += @{{
        title = [string]$u.Title
        kbs = $kbs
        downloaded = [bool]$u.IsDownloaded
        mandatory = [bool]$u.IsMandatory
    }}
}}
$drvItems = @()
try {{
    $drvRes = $searcher.Search("IsInstalled=0 and Type='Driver' and IsHidden=0")
    foreach ($u in $drvRes.Updates) {{
        $drvItems += @{{
            title = [string]$u.Title
            downloaded = [bool]$u.IsDownloaded
            mandatory = [bool]$u.IsMandatory
            driver_class = [string]$u.DriverClass
        }}
    }}
}} catch {{
    $drvItems = @()
}}
@{{
    reboot_pending = $reboot
    software_count = [int]$swItems.Count
    driver_count = [int]$drvItems.Count
    pending_count = [int]($swItems.Count + $drvItems.Count)
    pending_software = $swItems
    pending_drivers = $drvItems
    pending = @($swItems + $drvItems)
    recent_hotfix = $hf
    online_scan = {online_flag}
}} | ConvertTo-Json -Depth 4 -Compress
"""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            return None, err[:300]
        raw = (proc.stdout or "").strip()
        if not raw:
            return None, "Empty output from Windows Update query."
        json_line = raw.splitlines()[-1].strip()
        return json.loads(json_line), None
    except subprocess.TimeoutExpired:
        return None, f"Timed out after {timeout_sec:.0f}s"
    except Exception as e:
        return None, str(e)[:300]


def format_windows_update_report(data: Dict[str, Any], settings_opened: bool = False, note: str = "") -> str:
    lines = ["Windows Update Check (Software + Drivers)"]
    if settings_opened:
        lines.append("Opened: Settings -> Windows Update")

    scan_mode = "Live Microsoft Update scan" if data.get("online_scan") else "Cached Windows Update catalog"
    lines.append(f"Scan mode: {scan_mode}")
    if note:
        lines.append(f"Note: {note}")

    sw_items = list(data.get("pending_software") if "pending_software" in data else (data.get("pending") or []))
    drv_items = list(data.get("pending_drivers") or [])
    sw_count = int(data.get("software_count", len(sw_items)))
    drv_count = int(data.get("driver_count", len(drv_items)))

    if sw_count == 0:
        lines.append("Software updates: Up to date (0 pending).")
    else:
        lines.append(f"Software updates: {sw_count} pending:")
        for item in sw_items[:6]:
            kbs = ", ".join(item.get("kbs") or [])
            kb_suffix = f" ({kbs})" if kbs else ""
            dl_suffix = " [Downloaded]" if item.get("downloaded") else ""
            lines.append(f"- {item.get('title', 'Update')}{kb_suffix}{dl_suffix}")
        if sw_count > 6:
            lines.append(f"- ...and {sw_count - 6} more software update(s).")

    if drv_count == 0:
        lines.append("Driver / optional updates: 0 pending.")
    else:
        lines.append(f"Driver / optional updates: {drv_count} pending:")
        for item in drv_items[:8]:
            cls = f" [{item['driver_class']}]" if item.get("driver_class") else ""
            dl_suffix = " [Downloaded]" if item.get("downloaded") else ""
            lines.append(f"- {item.get('title', 'Driver')}{cls}{dl_suffix}")
        if drv_count > 8:
            lines.append(f"- ...and {drv_count - 8} more driver update(s).")

    reboot = bool(data.get("reboot_pending"))
    lines.append(f"Restart required: {'Yes' if reboot else 'No'}")

    hotfixes = list(data.get("recent_hotfix") or [])
    if hotfixes:
        latest = hotfixes[0]
        kb_id = latest.get("id") or "KB"
        desc = latest.get("desc") or "Update"
        dt = latest.get("date") or "unknown date"
        lines.append(f"Latest installed: {kb_id} ({desc}, {dt})")

    return "\n".join(lines)


def check_windows_updates(
    open_settings: bool = False,
    include_online: bool = True,
    timeout_sec: float = 28.0,
) -> Dict[str, Any]:
    """Opens Windows Update Settings optionally and checks real pending updates via COM."""
    settings_opened = False
    if open_settings:
        settings_opened = open_settings_uri("ms-settings:windowsupdate")

    data: Optional[Dict[str, Any]] = None
    note = ""
    if include_online:
        data, online_err = _run_update_powershell(online=True, timeout_sec=timeout_sec)
        if data is None:
            app_logger.warning(f"[WindowsMaintenance] Online update scan failed, falling back to cache: {online_err}")
            data, cache_err = _run_update_powershell(online=False, timeout_sec=18.0)
            if data is not None:
                note = f"Live scan unavailable ({online_err}); showed cached results."
            else:
                err_msg = f"Could not query Windows Update ({online_err or cache_err})."
                if settings_opened:
                    err_msg = f"Opened Settings -> Windows Update, but {err_msg[0].lower()}{err_msg[1:]}"
                return {
                    "ok": False,
                    "settings_opened": settings_opened,
                    "error": err_msg,
                    "summary_text": err_msg,
                }
    else:
        data, cache_err = _run_update_powershell(online=False, timeout_sec=18.0)
        if data is None:
            err_msg = f"Could not query Windows Update ({cache_err})."
            if settings_opened:
                err_msg = f"Opened Settings -> Windows Update, but {err_msg[0].lower()}{err_msg[1:]}"
            return {
                "ok": False,
                "settings_opened": settings_opened,
                "error": err_msg,
                "summary_text": err_msg,
            }

    summary_text = format_windows_update_report(data, settings_opened=settings_opened, note=note)
    return {
        "ok": True,
        "settings_opened": settings_opened,
        **data,
        "summary_text": summary_text,
    }


def capture_desktop_screenshot_jpeg(quality: int = 82) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """Captures the active desktop screen as JPEG bytes."""
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(all_screens=False)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        data = buf.getvalue()
        return data, {"size": f"{img.width}x{img.height}", "bytes": len(data)}
    except Exception as e:
        app_logger.debug(f"[WindowsMaintenance] Desktop screenshot failed: {e}")
        return None, {"error": str(e)}


def format_running_apps_text(limit: int = 8) -> str:
    """Returns active foreground window plus top processes by memory usage."""
    import psutil

    lines = ["Running Apps Snapshot"]
    try:
        from backend.core.focus_shield import FocusShieldManager

        proc, title, _ = FocusShieldManager().get_foreground_info()
        if proc or title:
            lbl = f"{proc}" + (f" — {title[:80]}" if title else "")
            lines.append(f"Active window: {lbl}")
    except Exception:
        pass

    by_name: Dict[str, Dict[str, float]] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            name = (p.info.get("name") or "").strip()
            mem = p.info.get("memory_info")
            if not name or not mem:
                continue
            entry = by_name.setdefault(name, {"mb": 0.0, "count": 0.0})
            entry["mb"] += mem.rss / (1024 ** 2)
            entry["count"] += 1.0
        except Exception:
            continue

    top = sorted(by_name.items(), key=lambda kv: kv[1]["mb"], reverse=True)[:limit]
    if top:
        lines.append("Top memory consumers:")
        for name, info in top:
            cnt = int(info["count"])
            suffix = f" ({cnt} procs)" if cnt > 1 else ""
            lines.append(f"- {name}{suffix}: {info['mb']:.0f} MB")
    return "\n".join(lines)


def lock_workstation() -> Tuple[bool, str]:
    """Locks the Windows workstation immediately."""
    if os.name != "nt":
        return False, "Workstation lock is only supported on Windows."
    try:
        ok = bool(ctypes.windll.user32.LockWorkStation())
        if ok:
            return True, "Laptop locked, Boss."
        return False, "Windows rejected the lock request."
    except Exception as e:
        return False, f"Failed to lock laptop: {e}"


def is_wake_screen_command(text: str) -> bool:
    """Matches screen-wake commands including minor trailing words like 'ada', 'please', or '*'."""
    q = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    q = re.sub(r"\s+", " ", q).strip()
    q = re.sub(r"\b(?:ada|please|now|bro|hey)\b", "", q)
    q = re.sub(r"\s+", " ", q).strip()
    if q in {
        "wake",
        "wake up",
        "wake screen",
        "wake the screen",
        "wake up screen",
        "wake up the screen",
        "wake display",
        "wake the display",
        "wake laptop",
        "wake my laptop",
        "wake pc",
        "wake my pc",
        "turn on screen",
        "turn on the screen",
        "turn screen on",
        "turn on display",
        "turn on the display",
        "display on",
        "screen on",
        "screen jagaao",
        "screen jagao",
        "screen chalu karo",
        "screen on karo",
        "laptop jagao",
        "display on karo",
    }:
        return True
    return False


def wake_screen() -> Tuple[bool, str]:
    """Wakes the Windows display from screen-off / blank / Modern Standby without moving cursor net position."""
    if os.name != "nt":
        return False, "Screen wake is only supported on Windows."
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        # ES_CONTINUOUS (0x80000000) | ES_SYSTEM_REQUIRED (0x1) | ES_DISPLAY_REQUIRED (0x2)
        kernel32.SetThreadExecutionState(0x80000003)
        # HWND_BROADCAST (0xFFFF), WM_SYSCOMMAND (0x0112), SC_MONITORPOWER (0xF170), -1 (Power ON)
        user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, -1, 0x0002, 1000, None)
        # Relative 1px jiggle back to origin so display hardware wakes cleanly
        user32.mouse_event(0x0001, 1, 0, 0, 0)
        user32.mouse_event(0x0001, -1, 0, 0, 0)
        # Release continuous hold back to normal power policy
        kernel32.SetThreadExecutionState(0x80000000)
        return True, "Display wake signal sent, Boss. (Note: if Windows is in deep sleep, remote wake only triggers once the laptop resumes.)"
    except Exception as e:
        return False, f"Failed to wake display: {e}"


def _send_vk(vk_code: int) -> None:
    ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)


def is_sleep_command(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "/sleep", "sleep laptop", "sleep my laptop", "put laptop to sleep",
        "sleep pc", "sleep my pc", "put pc to sleep",
        "laptop sleep karo", "pc sleep karo", "laptop sula do", "laptop band karo sleep",
    }


def sleep_workstation() -> Tuple[bool, str]:
    if os.name != "nt":
        return False, "Sleep is only supported on Windows."
    try:
        subprocess.Popen(
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True, "Putting your laptop to sleep, Boss."
    except Exception as e:
        return False, f"Failed to sleep laptop: {e}"


def _normalize_hinglish_cmd(text: str) -> str:
    """Normalizes common Hindi/Hinglish device commands into canonical English tokens."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    repls = (
        (r"\bawaaz\s+kam\s+kar(?:o|do)?\b|\bvolume\s+kam\s+kar(?:o|do)?\b|\bawaaz\s+ghatao\b|\bsound\s+kam\s+kar(?:o|do)?\b", "volume down"),
        (r"\bawaaz\s+badha(?:o|do)?\b|\bvolume\s+badha(?:o|do)?\b|\bawaaz\s+zyada\s+kar(?:o|do)?\b|\bsound\s+badhao\b|\bawaaz\s+tez\s+kar(?:o|do)?\b", "volume up"),
        (r"\b(?:awaaz|sound|volume|laptop)\s+mute\s+kar(?:o|do)?\b|\bchup\s+kar(?:o|do)?\b|\bmute\s+kar(?:o|do)?\b", "mute"),
        (r"\b(?:awaaz|sound|volume|laptop)\s+unmute\s+kar(?:o|do)?\b|\bunmute\s+kar(?:o|do)?\b", "unmute"),
        (r"\b(?:volume|awaaz|sound)\s+(\d{1,3})\s*%?\s*(?:karo|kar\s+do|pe\s+rakho|set\s+karo)\b", r"set volume to \1"),
        (r"\b(?:volume|awaaz)\s+kitn[ai]\s+hai\b", "volume"),
        (r"\bbrightness\s+kam\s+kar(?:o|do)?\b|\broshni\s+kam\s+kar(?:o|do)?\b", "brightness down"),
        (r"\bbrightness\s+badha(?:o|do)?\b|\broshni\s+badha(?:o|do)?\b", "brightness up"),
        (r"\b(?:brightness|roshni)\s+(\d{1,3})\s*%?\s*(?:karo|kar\s+do|pe\s+rakho|set\s+karo)\b", r"set brightness to \1"),
        (r"\bfull\s+brightness\s+kar(?:o|do)?\b", "full brightness"),
        (r"\bscreen\s+dim\s+kar(?:o|do)?\b", "dim screen"),
        (r"\b(?:gaana|gana|music|song)\s+(?:roko|rok\s+do|band\s+karo|pause\s+karo)\b", "pause music"),
        (r"\b(?:gaana|gana|music|song)\s+(?:chalao|chalu\s+karo|resume\s+karo|play\s+karo)\b", "resume music"),
        (r"\b(?:agla|next)\s+(?:gaana|gana|song)\b", "next song"),
        (r"\b(?:pichla|pichhla|prev|previous)\s+(?:gaana|gana|song)\b", "previous song"),
        (r"\bwifi\s+(?:check\s+karo|batao|konsa\s+hai|kaun\s+sa\s+hai|kya\s+hai)\b|\binternet\s+check\s+karo\b", "wifi status"),
        (r"\b(?:time\s+kya\s+hua|kya\s+time\s+hua|kitne\s+baje|samay\s+kya\s+hua|abhi\s+kya\s+time\s+hai)\b", "what time is it"),
        (r"\b(?:aaj\s+ki\s+date|aaj\s+kya\s+date\s+hai|aaj\s+kya\s+din\s+hai)\b", "today's date"),
        (r"\b([a-z0-9 ._-]{2,20})\s+band\s+kar(?:o|do)?\b", r"close \1"),
    )
    for pat, rep in repls:
        if re.search(pat, q):
            return re.sub(pat, rep, q).strip()
    return q


def is_volume_command(text: str) -> bool:
    q = _normalize_hinglish_cmd(text)
    if q in {"/volume", "volume", "sound level", "mute", "unmute", "mute laptop", "mute pc", "mute sound", "unmute laptop", "unmute pc", "unmute sound", "volume up", "volume down", "louder", "quieter", "lower volume", "raise volume", "increase volume", "decrease volume"}:
        return True
    if re.match(r"^(?:set\s+|change\s+|turn\s+)?(?:laptop\s+|pc\s+)?volume(?:\s+to)?\s+\d{1,3}\s*%?$", q):
        return True
    if re.match(r"^(?:volume|sound)\s+(?:up|down)(?:\s+by\s+\d{1,3}\s*%?)?$", q):
        return True
    return False


def handle_volume_command(text: str) -> str:
    if os.name != "nt":
        return "Volume control is only supported on Windows."
    q = _normalize_hinglish_cmd(text)
    try:
        import comtypes
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        comtypes.CoInitialize()
        try:
            devices = AudioUtilities.GetSpeakers()
            if hasattr(devices, "EndpointVolume"):
                vol = devices.EndpointVolume
            else:
                interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                vol = cast(interface, POINTER(IAudioEndpointVolume))
            cur_pct = int(round(vol.GetMasterVolumeLevelScalar() * 100))
            muted = bool(vol.GetMute())

            if q in {"/volume", "volume", "sound level"}:
                return f"Volume is at {cur_pct}% ({'Muted' if muted else 'Active'})."
            if q in {"mute", "mute laptop", "mute pc", "mute sound"}:
                vol.SetMute(1, None)
                return f"Laptop muted (was {cur_pct}%)."
            if q in {"unmute", "unmute laptop", "unmute pc", "unmute sound"}:
                vol.SetMute(0, None)
                return f"Laptop unmuted ({cur_pct}%)."
            m_set = re.search(r"(\d{1,3})\s*%?$", q)
            if any(k in q for k in ("set ", "change ", "turn ")) and m_set:
                target = max(0, min(100, int(m_set.group(1))))
                vol.SetMasterVolumeLevelScalar(target / 100.0, None)
                if target > 0 and muted:
                    vol.SetMute(0, None)
                return f"Volume set to {target}%."
            if any(k in q for k in ("up", "louder", "raise", "increase")):
                step = int(m_set.group(1)) if m_set else 10
                target = max(0, min(100, cur_pct + step))
                vol.SetMasterVolumeLevelScalar(target / 100.0, None)
                vol.SetMute(0, None)
                return f"Volume raised from {cur_pct}% to {target}%."
            if any(k in q for k in ("down", "quieter", "lower", "decrease")):
                step = int(m_set.group(1)) if m_set else 10
                target = max(0, min(100, cur_pct - step))
                vol.SetMasterVolumeLevelScalar(target / 100.0, None)
                return f"Volume lowered from {cur_pct}% to {target}%."
            return f"Volume is at {cur_pct}% ({'Muted' if muted else 'Active'})."
        finally:
            comtypes.CoUninitialize()
    except Exception as e:
        app_logger.debug(f"[WindowsMaintenance] pycaw volume fallback to keybd_event: {e}")
        if "unmute" in q or ("mute" in q and "un" not in q):
            _send_vk(0xAD)
            return "Toggled mute."
        if any(k in q for k in ("up", "louder", "raise", "increase")):
            for _ in range(5):
                _send_vk(0xAF)
            return "Turned volume up."
        if any(k in q for k in ("down", "quieter", "lower", "decrease")):
            for _ in range(5):
                _send_vk(0xAE)
            return "Turned volume down."
        return f"Could not adjust volume: {e}"


def is_brightness_command(text: str) -> bool:
    q = _normalize_hinglish_cmd(text)
    if q in {"/brightness", "brightness", "screen brightness", "brightness up", "brightness down", "dim screen", "full brightness", "max brightness"}:
        return True
    if re.match(r"^(?:set\s+|change\s+)?(?:screen\s+)?brightness(?:\s+to)?\s+\d{1,3}\s*%?$", q):
        return True
    if re.match(r"^brightness\s+(?:up|down)(?:\s+by\s+\d{1,3}\s*%?)?$", q):
        return True
    return False


def handle_brightness_command(text: str) -> str:
    from backend.security.tamper_notifier import _get_monitor_brightness, _set_monitor_brightness

    q = _normalize_hinglish_cmd(text)
    cur = _get_monitor_brightness()
    if q in {"/brightness", "brightness", "screen brightness"}:
        return f"Screen brightness is {cur}%." if cur is not None else "Screen brightness could not be read on this display."
    if q in {"full brightness", "max brightness"}:
        return "Screen brightness set to 100%." if _set_monitor_brightness(100) else "Could not change brightness."
    if q == "dim screen":
        return "Screen brightness dimmed to 25%." if _set_monitor_brightness(25) else "Could not change brightness."
    m = re.search(r"(\d{1,3})\s*%?$", q)
    if any(k in q for k in ("set ", "change ")) and m:
        target = max(5, min(100, int(m.group(1))))
        return f"Screen brightness set to {target}%." if _set_monitor_brightness(target) else "Could not change brightness."
    if "up" in q:
        step = int(m.group(1)) if m else 15
        target = max(5, min(100, (cur if cur is not None else 50) + step))
        return f"Screen brightness raised to {target}%." if _set_monitor_brightness(target) else "Could not change brightness."
    if "down" in q:
        step = int(m.group(1)) if m else 15
        target = max(5, min(100, (cur if cur is not None else 50) - step))
        return f"Screen brightness lowered to {target}%." if _set_monitor_brightness(target) else "Could not change brightness."
    return f"Screen brightness is {cur}%." if cur is not None else "Screen brightness could not be read."


def is_media_command(text: str) -> bool:
    q = _normalize_hinglish_cmd(text)
    return q in {
        "pause music",
        "pause song",
        "pause media",
        "resume music",
        "resume song",
        "play pause",
        "toggle music",
        "next song",
        "next track",
        "skip song",
        "previous song",
        "previous track",
        "prev song",
        "stop music",
    }


def handle_media_command(text: str) -> str:
    if os.name != "nt":
        return "Media controls are only supported on Windows."
    q = _normalize_hinglish_cmd(text)
    if any(k in q for k in ("next", "skip")):
        _send_vk(0xB0)
        return "Skipped to next track."
    if "prev" in q:
        _send_vk(0xB1)
        return "Went to previous track."
    if "stop" in q:
        _send_vk(0xB2)
        return "Stopped media playback."
    _send_vk(0xB3)
    return "Toggled play/pause."


def is_network_status_query(text: str) -> bool:
    q = _normalize_hinglish_cmd(text)
    if q in {"/network", "/wifi", "wifi", "wi-fi", "network", "internet", "ip", "ip address", "my ip", "am i online", "connection status", "network status", "wifi status", "wi-fi status"}:
        return True
    return any(k in q for k in ("what wifi", "which wifi", "connected wifi", "wifi name", "internet status", "check internet", "check wifi", "check network"))


def format_network_status_text() -> str:
    lines = ["Network & Wi-Fi Status"]
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            ssid = signal = state = ""
            for ln in (proc.stdout or "").splitlines():
                if ":" not in ln:
                    continue
                k, v = [x.strip() for x in ln.split(":", 1)]
                kl = k.lower()
                if kl == "state":
                    state = v
                elif kl == "ssid":
                    ssid = v
                elif kl == "signal":
                    signal = v
            if ssid:
                lines.append(f"Wi-Fi: {ssid}" + (f" ({signal})" if signal else ""))
            elif state:
                lines.append(f"Wi-Fi state: {state}")
        except Exception:
            pass

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            lines.append(f"Local IP: {s.getsockname()[0]}")
        finally:
            s.close()
    except Exception:
        lines.append("Local IP: Unavailable")

    try:
        t0 = time.monotonic()
        with socket.create_connection(("1.1.1.1", 443), timeout=2.5):
            ms = (time.monotonic() - t0) * 1000
        lines.append(f"Internet: Online ({ms:.0f} ms to 1.1.1.1)")
    except Exception:
        lines.append("Internet: Offline or blocked")
    return "\n".join(lines)


_PROTECTED_PROCESSES = {
    "system",
    "explorer.exe",
    "winlogon.exe",
    "csrss.exe",
    "lsass.exe",
    "services.exe",
    "svchost.exe",
    "dwm.exe",
    "smss.exe",
    "wininit.exe",
    "python.exe",
    "pythonw.exe",
    "electron.exe",
}

_CLOSE_APP_ALIASES = {
    "notepad": ["notepad.exe"],
    "chrome": ["chrome.exe"],
    "brave": ["brave.exe"],
    "edge": ["msedge.exe"],
    "settings": ["systemsettings.exe"],
    "calculator": ["calculatorapp.exe", "calc.exe"],
    "calc": ["calculatorapp.exe", "calc.exe"],
    "spotify": ["spotify.exe"],
    "discord": ["discord.exe"],
    "task manager": ["taskmgr.exe"],
    "paint": ["mspaint.exe"],
    "vlc": ["vlc.exe"],
    "telegram": ["telegram.exe"],
    "whatsapp": ["whatsapp.exe"],
    "code": ["code.exe"],
    "vs code": ["code.exe"],
    "vscode": ["code.exe"],
}


def is_close_app_command(text: str) -> bool:
    q = _normalize_hinglish_cmd(text)
    m = re.match(r"^close\s+(?:the\s+)?([a-z0-9 ._-]{2,24})$", q)
    if not m:
        return False
    target = m.group(1).strip()
    return target in _CLOSE_APP_ALIASES or target.endswith(".exe")


def close_desktop_app(text: str) -> str:
    import psutil

    q = _normalize_hinglish_cmd(text)
    target = re.sub(r"^close\s+(?:the\s+)?", "", q).strip()
    if target in {"app", "window", "laptop", "pc"}:
        return "Tell me which app to close (e.g., 'close notepad' or 'close chrome')."
    names = _CLOSE_APP_ALIASES.get(target, [f"{target}.exe"])
    safe_names = [n for n in names if n not in _PROTECTED_PROCESSES]
    if not safe_names:
        return f"Refusing to close protected system process '{target}'."

    closed = 0
    for p in psutil.process_iter(["name"]):
        try:
            pname = (p.info.get("name") or "").lower()
            if pname in safe_names:
                p.terminate()
                closed += 1
        except Exception:
            continue
    if closed:
        return f"Closed {target} ({closed} process(es))."
    return f"'{target}' does not appear to be running."


def is_recent_files_query(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {"/files", "recent files", "recent downloads", "latest downloads", "list downloads", "downloads", "files on desktop", "desktop files", "latest file"} or (
        any(k in q for k in ("recent download", "latest download", "list download", "recent file", "latest file", "files on desktop"))
    )


def format_recent_files_text(text: str, limit: int = 10) -> str:
    q = (text or "").lower()
    folder = Path.home() / ("Desktop" if "desktop" in q else "Downloads")
    label = "Desktop" if "desktop" in q else "Downloads"
    if not folder.exists():
        return f"{label} folder was not found."
    entries = []
    for item in folder.iterdir():
        try:
            st = item.stat()
            entries.append((st.st_mtime, item.name, st.st_size, item.is_dir()))
        except Exception:
            continue
    entries.sort(key=lambda x: x[0], reverse=True)
    if not entries:
        return f"{label} is empty."
    lines = [f"Recent items in {label}:"]
    for mtime, name, size, is_dir in entries[:limit]:
        dt = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
        if is_dir:
            lines.append(f"- [DIR] {name} ({dt})")
        else:
            sz = f"{size / (1024**2):.1f} MB" if size >= 1024**2 else f"{size / 1024:.0f} KB"
            lines.append(f"- {name} ({sz}, {dt})")
    return "\n".join(lines)


def is_time_date_query(text: str) -> bool:
    q = _normalize_hinglish_cmd(text)
    return q in {
        "time",
        "what time is it",
        "what's the time",
        "whats the time",
        "current time",
        "date",
        "what is the date",
        "what's the date",
        "whats the date",
        "todays date",
        "today's date",
        "what day is it",
        "what day is today",
        "day today",
    }


def format_time_date_text() -> str:
    now = datetime.now().astimezone()
    return f"It's {now.strftime('%I:%M %p')} on {now.strftime('%A, %d %B %Y')} ({now.tzname() or 'local time'})."


_SAFE_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_math_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_math_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
        return _SAFE_UNARY_OPS[type(node.op)](_eval_math_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
        left = _eval_math_node(node.left)
        right = _eval_math_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large")
        return _SAFE_BIN_OPS[type(node.op)](left, right)
    raise ValueError("Unsupported expression")


def try_safe_math(text: str) -> Optional[str]:
    """Safely evaluates basic arithmetic & percentage queries without eval()."""
    raw = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    raw = re.sub(r"^(?:calculate|compute|solve|what is|what's|whats)\s+", "", raw).strip()

    pct_match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)", raw)
    if pct_match:
        pct = float(pct_match.group(1))
        base = float(pct_match.group(2))
        val = (pct / 100.0) * base
        return f"{pct:g}% of {base:g} = {val:g}"

    if not re.fullmatch(r"[\d\s+\-*/().%]+", raw) or not re.search(r"[+\-*/%]", raw):
        return None
    try:
        tree = ast.parse(raw, mode="eval")
        val = _eval_math_node(tree)
        return f"{raw} = {val:,.6g}"
    except Exception:
        return None
