"""
ADA Mark VII — Reversible Undo Manager.
Captures pre-action snapshots and executes reverse operations for supported actions:
- file_moves (folder organization rollbacks)
- file_delete (Windows Recycle Bin restore via Shell COM)
- wallpaper (Win32 SystemParametersInfoW revert)
- volume (master volume restore)
- clipboard (previous clipboard text restore)
- app_launch (terminate launched process PID / close window)
"""

import ctypes
import os
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple
from backend.core.logger import app_logger
from backend.database.action_log import ActionAuditLog, action_audit_log


def get_current_wallpaper() -> Optional[str]:
    """Reads the active Windows desktop wallpaper path via SystemParametersInfoW."""
    if sys.platform != "win32":
        return None
    try:
        buf = ctypes.create_unicode_buffer(512)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0073, 512, buf, 0)  # SPI_GETDESKWALLPAPER
        if ok and buf.value:
            return buf.value
    except Exception:
        pass
    return None


def _restore_files_from_recycle_bin(original_paths: List[str]) -> Tuple[int, List[str]]:
    """Attempts to restore recycled files to their original paths using Windows Shell Recycle Bin COM."""
    if not original_paths or sys.platform != "win32":
        return 0, []

    restored: List[str] = []
    targets = {os.path.normcase(os.path.abspath(p)): p for p in original_paths}
    try:
        import subprocess, json as _json

        target_json = _json.dumps(list(targets.keys()))
        ps_script = f"""
$ErrorActionPreference = 'SilentlyContinue'
$targets = ConvertFrom-Json @'
{target_json}
'@
$targetSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
foreach ($t in $targets) {{ [void]$targetSet.Add($t) }}
$shell = New-Object -ComObject Shell.Application
$bin = $shell.NameSpace(10)
$restored = @()
foreach ($item in @($bin.Items())) {{
    $origFolder = $bin.GetDetailsOf($item, 1)
    $origName = $item.Name
    if (-not $origFolder) {{ continue }}
    $full = [System.IO.Path]::GetFullPath((Join-Path $origFolder $origName))
    $matched = $null
    if ($targetSet.Contains($full)) {{
        $matched = $full
    }} else {{
        foreach ($cand in $targets) {{
            if ([System.IO.Path]::GetDirectoryName($cand) -ieq $origFolder -and [System.IO.Path]::GetFileNameWithoutExtension($cand) -ieq [System.IO.Path]::GetFileNameWithoutExtension($origName)) {{
                $matched = $cand
                break
            }}
        }}
    }}
    if ($matched) {{
        $item.InvokeVerb('ESTORE')
        $item.InvokeVerb('Restore')
        $verbs = @($item.Verbs())
        foreach ($v in $verbs) {{
            if ($v.Name -replace '&','' -match '^Restore$') {{
                $v.DoIt()
                break
            }}
        }}
        $restored += $matched
    }}
}}
$restored | ConvertTo-Json -Compress
"""
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            creationflags=0x08000000,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception as e:
        app_logger.warning(f"[UndoManager] Recycle Bin COM restore warning: {e}")

    for _, orig in targets.items():
        if os.path.exists(orig):
            restored.append(orig)
    return len(restored), restored


class UndoManager:
    """Reverses the most recent reversible action recorded in ActionAuditLog."""

    def __init__(self, audit_log: Optional[ActionAuditLog] = None):
        self.audit_log = audit_log or action_audit_log

    def undo_last(self) -> Dict[str, Any]:
        entry = self.audit_log.get_last_undoable()
        if not entry:
            return {"status": "EMPTY", "message": "There is no recent reversible action to undo, Boss."}

        row_id = entry["id"]
        undo_type = entry.get("undo_type")
        payload = entry.get("undo_payload") or {}

        try:
            if undo_type == "file_moves":
                pairs = payload.get("moves") or []
                reverted = 0
                touched_dirs = set()
                for src, dest in reversed(pairs):
                    if dest and os.path.exists(dest):
                        os.makedirs(os.path.dirname(src), exist_ok=True)
                        shutil.move(dest, src)
                        touched_dirs.add(os.path.dirname(dest))
                        reverted += 1
                for d in touched_dirs:
                    try:
                        if os.path.isdir(d) and not os.listdir(d):
                            os.rmdir(d)
                    except Exception:
                        pass
                self.audit_log.mark_undone(row_id)
                return {"status": "SUCCESS", "undo_type": undo_type, "message": f"Restored {reverted} organized files to their previous locations, Boss."}

            if undo_type == "file_delete":
                orig_paths = payload.get("deleted_paths") or []
                restored_cnt, _ = _restore_files_from_recycle_bin(orig_paths)
                if restored_cnt > 0:
                    self.audit_log.mark_undone(row_id)
                    return {"status": "SUCCESS", "undo_type": undo_type, "message": f"Restored {restored_cnt} deleted file(s) from the Recycle Bin, Boss."}
                return {"status": "FAILED", "undo_type": undo_type, "message": "Could not locate deleted file(s) in the Recycle Bin to restore automatically."}

            if undo_type == "wallpaper":
                prev_path = payload.get("previous_wallpaper")
                if prev_path and os.path.exists(prev_path) and sys.platform == "win32":
                    ok = bool(ctypes.windll.user32.SystemParametersInfoW(20, 0, os.path.abspath(prev_path), 3))
                    if ok:
                        self.audit_log.mark_undone(row_id)
                        return {"status": "SUCCESS", "undo_type": undo_type, "message": "Reverted your desktop wallpaper back to the previous image, Boss."}
                return {"status": "FAILED", "undo_type": undo_type, "message": "Previous wallpaper path is no longer available."}

            if undo_type == "volume":
                prev_vol = payload.get("previous_volume")
                if prev_vol is not None:
                    from backend.island.media_controller import system_media_controller
                    system_media_controller.set_system_volume(float(prev_vol))
                    self.audit_log.mark_undone(row_id)
                    return {"status": "SUCCESS", "undo_type": undo_type, "message": f"Restored system volume to {round(float(prev_vol))}%, Boss."}

            if undo_type == "clipboard":
                prev_text = payload.get("previous_clipboard", "")
                from backend.desktop.controllers.base_controller import AppController  # noqa: F401
                import subprocess
                subprocess.run(["clip"], input=prev_text, text=True, check=False)
                self.audit_log.mark_undone(row_id)
                return {"status": "SUCCESS", "undo_type": undo_type, "message": "Restored your previous clipboard contents, Boss."}

            if undo_type == "app_launch":
                pid = payload.get("pid")
                app_name = payload.get("app", "application")
                if pid:
                    import psutil
                    if psutil.pid_exists(int(pid)):
                        psutil.Process(int(pid)).terminate()
                        self.audit_log.mark_undone(row_id)
                        return {"status": "SUCCESS", "undo_type": undo_type, "message": f"Closed launched {app_name} (PID {pid}), Boss."}
                return {"status": "FAILED", "undo_type": undo_type, "message": f"Could not find running PID for {app_name}."}

            if undo_type == "file_backup":
                backup_path = payload.get("backup_path")
                target_path = payload.get("target_path")
                if backup_path and target_path and os.path.exists(backup_path):
                    shutil.copy2(backup_path, target_path)
                    self.audit_log.mark_undone(row_id)
                    return {
                        "status": "SUCCESS",
                        "undo_type": undo_type,
                        "message": f"Restored '{os.path.basename(target_path)}' from backup, Boss.",
                    }
                return {"status": "FAILED", "undo_type": undo_type, "message": "Configuration backup file is no longer available."}

            return {"status": "UNSUPPORTED", "message": f"Undo type '{undo_type}' is not supported."}
        except Exception as e:
            app_logger.error(f"[UndoManager] Undo failed for row {row_id}: {e}")
            return {"status": "ERROR", "message": f"Failed to undo action: {e}"}

    def undo_steps(self, count: int = 1) -> Dict[str, Any]:
        """Reverses up to `count` recent reversible actions in LIFO order."""
        steps = max(1, min(int(count or 1), 10))
        results: List[Dict[str, Any]] = []
        succeeded = 0
        for _ in range(steps):
            res = self.undo_last()
            if res.get("status") == "EMPTY":
                break
            results.append(res)
            if res.get("status") == "SUCCESS":
                succeeded += 1
        if not results:
            return {"status": "EMPTY", "count": 0, "results": [], "message": "No reversible steps found to undo, Boss."}
        summary = "; ".join(r.get("message", "") for r in results if r.get("message"))
        return {
            "status": "SUCCESS" if succeeded > 0 else "FAILED",
            "count": succeeded,
            "requested": steps,
            "results": results,
            "message": summary or f"Rolled back {succeeded} of {steps} step(s), Boss.",
        }


undo_manager = UndoManager()
