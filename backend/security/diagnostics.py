"""Real Level 1/2 Windows diagnostics, startup/config audits, and redacted secret scanning."""

from __future__ import annotations

import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import psutil

from backend.security.command_policy import CommandPolicyEngine, validate_working_directory
from backend.security.permission_manager import ALLOWLISTED_NOVA_SERVICES


_SCAN_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".sh", ".bat", ".ps1", ".md", ".txt",
}

_SCAN_SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__",
    "dist", "build", "chroma_db", "nova_chroma_db", "platform-tools", "target",
}

_SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("OpenAI / Sk-Key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("Groq API Key", re.compile(r"\bgsk_[A-Za-z0-9_-]{20,}\b")),
    ("Google / Gemini Key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("GitHub Token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}\b")),
    ("GitHub Fine-Grained Token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS Access Key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)


def _redact_secret(raw: str) -> str:
    val = (raw or "").strip()
    if len(val) <= 10:
        return "***REDACTED***"
    if val.startswith("-----BEGIN"):
        return "-----BEGIN ... PRIVATE KEY (REDACTED)-----"
    return f"{val[:4]}...{val[-4:]}"


def collect_system_telemetry() -> Dict[str, Any]:
    """Collects live CPU, RAM, disk, and existing HealthMonitor status."""
    vm = psutil.virtual_memory()
    cpu_pct = psutil.cpu_percent(interval=0.1)
    disks = []
    for part in psutil.disk_partitions():
        if "cdrom" in part.opts or not os.path.exists(part.mountpoint):
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
            disks.append({
                "mount": part.mountpoint,
                "free_gb": round(u.free / (1024**3), 2),
                "total_gb": round(u.total / (1024**3), 2),
                "used_percent": u.percent,
            })
        except Exception:
            continue

    health_summary: Dict[str, Any] = {}
    try:
        from backend.core.health import health_monitor
        health_summary = {
            "configuration_ok": health_monitor.check_configuration(),
            "database_ok": health_monitor.check_database(),
        }
    except Exception:
        pass

    return {
        "cpu_percent": cpu_pct,
        "cpu_count_logical": psutil.cpu_count(logical=True),
        "memory_percent": vm.percent,
        "memory_used_gb": round(vm.used / (1024**3), 2),
        "memory_total_gb": round(vm.total / (1024**3), 2),
        "disks": disks,
        "health_monitor": health_summary,
    }


def inspect_processes(filter_name: Optional[str] = None, limit: int = 12) -> List[Dict[str, Any]]:
    needle = (filter_name or "").strip().lower()
    items: List[Dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "status", "memory_info"]):
        try:
            name = proc.info.get("name") or ""
            if needle and needle not in name.lower():
                continue
            mem_mb = round((proc.info["memory_info"].rss if proc.info.get("memory_info") else 0) / (1024 * 1024), 1)
            items.append({
                "pid": proc.info["pid"],
                "name": name,
                "status": proc.info.get("status", ""),
                "memory_mb": mem_mb,
            })
        except Exception:
            continue
    items.sort(key=lambda x: x["memory_mb"], reverse=True)
    return items[: max(1, min(limit, 40))]


def inspect_ports(target_port: Optional[int] = None) -> Dict[str, Any]:
    listeners: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []
    by_port: Dict[int, List[Dict[str, Any]]] = {}

    for conn in psutil.net_connections(kind="inet"):
        if conn.status != "LISTEN" or not conn.laddr:
            continue
        port = int(conn.laddr.port)
        if target_port is not None and port != int(target_port):
            continue
        pname = "?"
        try:
            if conn.pid:
                pname = psutil.Process(conn.pid).name()
        except Exception:
            pass
        entry = {
            "port": port,
            "ip": conn.laddr.ip,
            "pid": conn.pid,
            "process": pname,
        }
        listeners.append(entry)
        by_port.setdefault(port, []).append(entry)

    for port, entries in by_port.items():
        if len(entries) > 1 or port in (8000, 5173):
            conflicts.append({"port": port, "bindings": entries})

    listeners.sort(key=lambda x: (x["port"], x["ip"]))
    return {
        "listener_count": len(listeners),
        "listeners": listeners[:30],
        "highlighted_or_conflicts": conflicts,
    }


def inspect_windows_services(filter_name: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
    if sys.platform != "win32" or not hasattr(psutil, "win_service_iter"):
        return []
    needle = (filter_name or "").strip().lower()
    rows: List[Dict[str, Any]] = []
    for svc in psutil.win_service_iter():
        try:
            info = svc.as_dict()
            name = info.get("name", "")
            disp = info.get("display_name", "")
            if needle and needle not in name.lower() and needle not in disp.lower():
                continue
            rows.append({
                "name": name,
                "display_name": disp,
                "status": info.get("status", ""),
                "start_type": info.get("start_type", ""),
            })
            if len(rows) >= limit:
                break
        except Exception:
            continue
    return rows


def inspect_dev_environment(
    command_policy: CommandPolicyEngine,
    cwd: Optional[str | Path] = None,
) -> Dict[str, Any]:
    versions: Dict[str, Any] = {}
    for label, cmd in (
        ("python", "python --version"),
        ("node", "node --version"),
        ("git", "git --version"),
        ("java", "java -version"),
    ):
        res = command_policy.execute_readonly(cmd, cwd=cwd)
        out = (res.get("stdout") or res.get("stderr") or "").splitlines()
        versions[label] = {
            "ok": res.get("returncode") == 0,
            "output": out[0].strip() if out else res.get("reason", "unavailable"),
        }

    backend_health = {"reachable": False, "status_code": None}
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=1.5) as resp:
            backend_health = {"reachable": resp.status == 200, "status_code": resp.status}
    except Exception:
        pass

    return {"runtimes": versions, "nova_backend_health": backend_health}


def inspect_startup_audit(workspace: Optional[str | Path] = None) -> Dict[str, Any]:
    hkcu_entries: List[Dict[str, str]] = []
    if sys.platform == "win32":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                idx = 0
                while idx < 50:
                    try:
                        name, val, _ = winreg.EnumValue(key, idx)
                        hkcu_entries.append({"name": str(name), "command_preview": str(val)[:120]})
                        idx += 1
                    except OSError:
                        break
        except Exception:
            pass

    startup_scripts: List[str] = []
    if workspace and os.path.isdir(workspace):
        for fn in sorted(os.listdir(workspace)):
            if fn.lower().endswith((".bat", ".vbs", ".ps1")) and any(
                k in fn.lower() for k in ("start", "launch", "run", "ada", "nova")
            ):
                startup_scripts.append(fn)

    return {
        "hkcu_run_count": len(hkcu_entries),
        "hkcu_run_entries": hkcu_entries[:25],
        "workspace_startup_scripts": startup_scripts,
    }


def scan_exposed_secrets(
    target_dir: str | Path,
    authorized_roots: List[Path],
    max_files: int = 250,
) -> Tuple[bool, Dict[str, Any]]:
    ok_dir, msg, resolved_dir = validate_working_directory(target_dir, authorized_roots)
    if not ok_dir or resolved_dir is None:
        return False, {"error": msg, "findings": []}

    findings: List[Dict[str, Any]] = []
    files_scanned = 0
    for cur_root, dirs, files in os.walk(resolved_dir):
        dirs[:] = [d for d in dirs if d not in _SCAN_SKIP_DIRS and not d.startswith(".pytest")]
        for fn in files:
            # Skip local .env credential stores (not source code leaks); audit source/docs/configs
            if fn.lower().startswith(".env"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in _SCAN_EXTENSIONS:
                continue
            fp = Path(cur_root) / fn
            files_scanned += 1
            if files_scanned > max_files:
                break
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for line_no, line in enumerate(content.splitlines(), 1):
                for kind, pat in _SECRET_PATTERNS:
                    m = pat.search(line)
                    if m:
                        findings.append({
                            "kind": kind,
                            "file": str(fp.relative_to(resolved_dir)),
                            "line": line_no,
                            "redacted_match": _redact_secret(m.group(0)),
                        })
        if files_scanned > max_files:
            break

    return True, {
        "scanned_root": str(resolved_dir),
        "files_scanned": files_scanned,
        "secret_hits_count": len(findings),
        "findings": findings[:50],
    }


def read_authorized_log(
    file_path: str | Path,
    authorized_roots: List[Path],
    tail_lines: int = 60,
) -> Tuple[bool, str, Dict[str, Any]]:
    raw_p = Path(file_path)
    try:
        resolved = raw_p.resolve()
    except Exception as exc:
        return False, f"Invalid log path '{file_path}': {exc}", {}

    if resolved.name.lower().startswith(".env"):
        return False, "Access to .env credential files via log reader is blocked.", {}

    ok_dir, dir_msg, _ = validate_working_directory(resolved.parent, authorized_roots)
    if not ok_dir:
        return False, dir_msg, {}
    if not resolved.exists() or not resolved.is_file():
        return False, f"Log file does not exist: '{resolved}'.", {}

    lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    tail = "\n".join(lines[-max(1, min(tail_lines, 200)) :])
    return True, "Log tail read cleanly.", {
        "file": str(resolved),
        "total_lines": len(lines),
        "tail": tail[:4096],
    }


def restart_allowlisted_service(
    service_name: str,
    service_controller: Optional[Callable[[str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    svc = (service_name or "").strip().lower()
    if svc not in ALLOWLISTED_NOVA_SERVICES:
        return {
            "ok": False,
            "service": svc,
            "message": f"Denied: '{service_name}' is outside allowlisted NOVA services.",
        }
    if service_controller is not None:
        ok, detail = service_controller(svc)
        return {"ok": bool(ok), "service": svc, "message": detail}

    return {
        "ok": False,
        "service": svc,
        "message": f"No live service restart hook bound for allowlisted service '{svc}' in current runtime context.",
    }
