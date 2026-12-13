"""Real Level 1/2 Windows diagnostics, startup/config audits, and redacted secret scanning."""

from __future__ import annotations

import json
import os
import re
import shutil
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


TERMINAL_THEME_PRESETS: Dict[str, Dict[str, Any]] = {
    "blue": {
        "scheme": {
            "name": "ADA Cobalt Blue",
            "background": "#0A192F",
            "foreground": "#E2E8F0",
            "cursorColor": "#38BDF8",
            "selectionBackground": "#1E3A5F",
            "black": "#0F172A",
            "red": "#F87171",
            "green": "#34D399",
            "yellow": "#FBBF24",
            "blue": "#38BDF8",
            "purple": "#A78BFA",
            "cyan": "#22D3EE",
            "white": "#E2E8F0",
            "brightBlack": "#475569",
            "brightRed": "#FCA5A5",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FDE68A",
            "brightBlue": "#7DD3FC",
            "brightPurple": "#C4B5FD",
            "brightCyan": "#67E8F9",
            "brightWhite": "#F8FAFC",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
    "cyan": {
        "scheme": {
            "name": "ADA Neon Cyan",
            "background": "#061A23",
            "foreground": "#ECFEFF",
            "cursorColor": "#22D3EE",
            "selectionBackground": "#164E63",
            "black": "#082F49",
            "red": "#FB7185",
            "green": "#2DD4BF",
            "yellow": "#FACC15",
            "blue": "#38BDF8",
            "purple": "#C084FC",
            "cyan": "#06B6D4",
            "white": "#CFFAFE",
            "brightBlack": "#475569",
            "brightRed": "#FDA4AF",
            "brightGreen": "#5EEAD4",
            "brightYellow": "#FEF08A",
            "brightBlue": "#7DD3FC",
            "brightPurple": "#D8B4FE",
            "brightCyan": "#67E8F9",
            "brightWhite": "#FFFFFF",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
    "green": {
        "scheme": {
            "name": "ADA Emerald Matrix",
            "background": "#071B14",
            "foreground": "#ECFDF5",
            "cursorColor": "#34D399",
            "selectionBackground": "#064E3B",
            "black": "#06281E",
            "red": "#F87171",
            "green": "#10B981",
            "yellow": "#FBBF24",
            "blue": "#38BDF8",
            "purple": "#A78BFA",
            "cyan": "#2DD4BF",
            "white": "#D1FAE5",
            "brightBlack": "#475569",
            "brightRed": "#FCA5A5",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FDE68A",
            "brightBlue": "#7DD3FC",
            "brightPurple": "#C4B5FD",
            "brightCyan": "#5EEAD4",
            "brightWhite": "#FFFFFF",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
    "purple": {
        "scheme": {
            "name": "ADA Midnight Violet",
            "background": "#160F29",
            "foreground": "#F3E8FF",
            "cursorColor": "#C084FC",
            "selectionBackground": "#3B0764",
            "black": "#1E1B4B",
            "red": "#FB7185",
            "green": "#34D399",
            "yellow": "#FBBF24",
            "blue": "#60A5FA",
            "purple": "#A855F7",
            "cyan": "#22D3EE",
            "white": "#E9D5FF",
            "brightBlack": "#64748B",
            "brightRed": "#FDA4AF",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FDE68A",
            "brightBlue": "#93C5FD",
            "brightPurple": "#D8B4FE",
            "brightCyan": "#67E8F9",
            "brightWhite": "#FFFFFF",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
    "red": {
        "scheme": {
            "name": "ADA Umbrella Crimson",
            "background": "#1D090D",
            "foreground": "#FFE4E6",
            "cursorColor": "#FB7185",
            "selectionBackground": "#4C0519",
            "black": "#270A10",
            "red": "#EF4444",
            "green": "#34D399",
            "yellow": "#FBBF24",
            "blue": "#38BDF8",
            "purple": "#C084FC",
            "cyan": "#22D3EE",
            "white": "#FECDD3",
            "brightBlack": "#64748B",
            "brightRed": "#F87171",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FDE68A",
            "brightBlue": "#7DD3FC",
            "brightPurple": "#D8B4FE",
            "brightCyan": "#67E8F9",
            "brightWhite": "#FFFFFF",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
    "amber": {
        "scheme": {
            "name": "ADA Amber Gold",
            "background": "#1C1408",
            "foreground": "#FEF3C7",
            "cursorColor": "#FBBF24",
            "selectionBackground": "#451A03",
            "black": "#291D0A",
            "red": "#F87171",
            "green": "#34D399",
            "yellow": "#F59E0B",
            "blue": "#38BDF8",
            "purple": "#A78BFA",
            "cyan": "#22D3EE",
            "white": "#FDE68A",
            "brightBlack": "#78716C",
            "brightRed": "#FCA5A5",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FCD34D",
            "brightBlue": "#7DD3FC",
            "brightPurple": "#C4B5FD",
            "brightCyan": "#67E8F9",
            "brightWhite": "#FFFFFF",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
    "dark": {
        "scheme": {
            "name": "ADA Obsidian Dark",
            "background": "#0B0F17",
            "foreground": "#E2E8F0",
            "cursorColor": "#38BDF8",
            "selectionBackground": "#1E293B",
            "black": "#0F172A",
            "red": "#F87171",
            "green": "#34D399",
            "yellow": "#FBBF24",
            "blue": "#60A5FA",
            "purple": "#A78BFA",
            "cyan": "#22D3EE",
            "white": "#E2E8F0",
            "brightBlack": "#475569",
            "brightRed": "#FCA5A5",
            "brightGreen": "#6EE7B7",
            "brightYellow": "#FDE68A",
            "brightBlue": "#93C5FD",
            "brightPurple": "#C4B5FD",
            "brightCyan": "#67E8F9",
            "brightWhite": "#F8FAFC",
        },
        "opacity": 94,
        "useAcrylic": True,
        "theme": "dark",
    },
    "normal": {
        "scheme": {
            "name": "ADA Normal",
            "background": "#0C0C0C",
            "foreground": "#CCCCCC",
            "cursorColor": "#FFFFFF",
            "selectionBackground": "#264F78",
            "black": "#0C0C0C",
            "red": "#C50F1F",
            "green": "#13A10E",
            "yellow": "#C19C00",
            "blue": "#0037DA",
            "purple": "#881798",
            "cyan": "#3A96DD",
            "white": "#CCCCCC",
            "brightBlack": "#767676",
            "brightRed": "#E74856",
            "brightGreen": "#16C60C",
            "brightYellow": "#F9F1A5",
            "brightBlue": "#3B78FF",
            "brightPurple": "#B4009E",
            "brightCyan": "#61D6D6",
            "brightWhite": "#F2F2F2",
        },
        "opacity": 92,
        "useAcrylic": True,
        "theme": "dark",
    },
}

_THEME_ALIASES: Dict[str, str] = {
    "cobalt": "blue",
    "cobalt blue": "blue",
    "navy": "blue",
    "dark blue": "blue",
    "emerald": "green",
    "matrix": "green",
    "violet": "purple",
    "crimson": "red",
    "gold": "amber",
    "orange": "amber",
    "obsidian": "dark",
    "default": "normal",
    "classic": "normal",
    "black": "normal",
}

_FONT_COLOR_HEX: Dict[str, str] = {
    "green": "#4ADE80",
    "emerald": "#34D399",
    "matrix": "#22C55E",
    "cyan": "#22D3EE",
    "blue": "#60A5FA",
    "white": "#F8FAFC",
    "normal": "#CCCCCC",
    "default": "#CCCCCC",
    "amber": "#FBBF24",
    "gold": "#FBBF24",
    "yellow": "#FACC15",
    "red": "#F87171",
    "crimson": "#FB7185",
    "purple": "#C084FC",
    "violet": "#A78BFA",
}

_BG_COLOR_HEX: Dict[str, str] = {
    "normal": "#0C0C0C",
    "default": "#0C0C0C",
    "classic": "#0C0C0C",
    "black": "#000000",
    "dark": "#0B0F17",
    "obsidian": "#0B0F17",
    "blue": "#0A192F",
    "cobalt": "#0A192F",
    "cyan": "#061A23",
    "green": "#071B14",
    "purple": "#160F29",
    "red": "#1D090D",
    "amber": "#1C1408",
}


def find_windows_terminal_settings(settings_path: Optional[str | Path] = None) -> Optional[Path]:
    """Locate Windows Terminal settings.json across Store, Preview, and unpackaged paths."""
    if settings_path:
        cand = Path(str(settings_path)).expanduser()
        return cand if cand.exists() and cand.is_file() else cand
    candidates = [
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Packages\Microsoft.WindowsTerminal_8wekyb3d8bbwe\LocalState\settings.json")),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Packages\Microsoft.WindowsTerminalPreview_8wekyb3d8bbwe\LocalState\settings.json")),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows Terminal\settings.json")),
    ]
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None


def _resolve_terminal_background_image(
    background_image: Optional[str] = None,
    image_subject: Optional[str] = None,
) -> Optional[str]:
    """Resolves a local image path or downloads a wallpaper for the requested subject."""
    if background_image and os.path.exists(str(background_image)):
        return os.path.abspath(str(background_image))
    subj = (image_subject or "").strip()
    if not subj:
        return None
    try:
        from backend.desktop.controllers.media_controller import (
            MediaWallpaperController,
            _find_local_subject_images,
        )
        local_hits = _find_local_subject_images(subj, limit=4)
        for p in local_hits:
            if os.path.exists(p):
                return os.path.abspath(p)
        downloaded = MediaWallpaperController()._download_for_subject(subj, limit=2)
        for p in downloaded:
            if os.path.exists(p):
                return os.path.abspath(p)
    except Exception:
        return None
    return None


def apply_windows_terminal_theme(
    theme_name: str = "blue",
    settings_path: Optional[str | Path] = None,
    background_color: Optional[str] = None,
    font_color: Optional[str] = None,
    background_image: Optional[str] = None,
    image_subject: Optional[str] = None,
    image_opacity: Optional[float] = None,
    window_opacity: Optional[int] = None,
    clear_image: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    """Safely update Windows Terminal settings.json with reversible color scheme, font, opacity, and background image."""
    raw_key = re.sub(r"\s+", " ", (theme_name or "normal").strip().lower())
    canonical = _THEME_ALIASES.get(raw_key, raw_key)
    if canonical not in TERMINAL_THEME_PRESETS:
        for k in TERMINAL_THEME_PRESETS:
            if k in raw_key:
                canonical = k
                break
        else:
            canonical = "normal" if (background_color or font_color or image_subject or background_image) else "blue"

    target = find_windows_terminal_settings(settings_path)
    if target is None or not target.exists():
        return False, {
            "error": "Windows Terminal settings.json was not found on this host.",
            "requested_theme": canonical,
        }

    resolved_img: Optional[str] = None
    if not clear_image and (background_image or image_subject):
        resolved_img = _resolve_terminal_background_image(background_image=background_image, image_subject=image_subject)
        if not resolved_img:
            return False, {
                "error": f"Could not find or download a Windows Terminal background image for '{image_subject or background_image}'.",
                "requested_theme": canonical,
            }

    raw_text = target.read_text(encoding="utf-8-sig")
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        return False, {"error": f"Unexpected settings.json root structure at '{target}'."}

    backup_path = target.with_suffix(".json.ada.bak")
    shutil.copy2(target, backup_path)

    preset = TERMINAL_THEME_PRESETS[canonical]
    scheme_obj = dict(preset["scheme"])

    bg_key = re.sub(r"\s+", " ", (background_color or "").strip().lower())
    font_key = re.sub(r"\s+", " ", (font_color or "").strip().lower())
    custom_bg_hex = _BG_COLOR_HEX.get(bg_key) or (bg_key if re.match(r"^#[0-9a-f]{6}$", bg_key) else None)
    custom_fg_hex = _FONT_COLOR_HEX.get(font_key) or (font_key if re.match(r"^#[0-9a-f]{6}$", font_key) else None)

    if custom_bg_hex:
        scheme_obj["background"] = custom_bg_hex
    if custom_fg_hex:
        scheme_obj["foreground"] = custom_fg_hex
        scheme_obj["cursorColor"] = custom_fg_hex

    if custom_bg_hex or custom_fg_hex:
        scheme_obj["name"] = "ADA Custom Terminal"
    scheme_name = scheme_obj["name"]

    schemes = data.get("schemes")
    if not isinstance(schemes, list):
        schemes = []
    schemes = [s for s in schemes if not (isinstance(s, dict) and s.get("name") == scheme_name)]
    schemes.append(scheme_obj)
    data["schemes"] = schemes

    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        profiles = {}
    defaults = profiles.get("defaults")
    if not isinstance(defaults, dict):
        defaults = {}

    previous_scheme = defaults.get("colorScheme")
    defaults["colorScheme"] = scheme_name
    defaults["useAcrylic"] = True
    eff_win_opacity = int(window_opacity) if window_opacity is not None else (90 if resolved_img else int(preset.get("opacity", 92)))
    defaults["opacity"] = max(35, min(100, eff_win_opacity))

    eff_img_opacity: Optional[float] = None
    if clear_image:
        defaults.pop("backgroundImage", None)
        defaults.pop("backgroundImageOpacity", None)
        defaults.pop("backgroundImageStretchMode", None)
        defaults.pop("backgroundImageAlignment", None)
    elif resolved_img:
        raw_img_op = 0.25 if image_opacity is None else float(image_opacity)
        if raw_img_op > 1.0:
            raw_img_op = raw_img_op / 100.0
        eff_img_opacity = round(max(0.10, min(0.85, raw_img_op)), 2)
        defaults["backgroundImage"] = resolved_img
        defaults["backgroundImageOpacity"] = eff_img_opacity
        defaults["backgroundImageStretchMode"] = "uniformToFill"
        defaults["backgroundImageAlignment"] = "center"

    profiles["defaults"] = defaults
    data["profiles"] = profiles
    if preset.get("theme"):
        data["theme"] = preset["theme"]

    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, target)

    # Read-back verification
    verified_data = json.loads(target.read_text(encoding="utf-8"))
    ver_defaults = (verified_data.get("profiles") or {}).get("defaults") or {}
    applied_scheme = ver_defaults.get("colorScheme")
    verified = (
        applied_scheme == scheme_name
        and (not resolved_img or (ver_defaults.get("backgroundImage") == resolved_img and os.path.exists(resolved_img)))
    )

    return verified, {
        "verified": verified,
        "requested_theme": canonical,
        "scheme_name": scheme_name,
        "previous_scheme": previous_scheme,
        "settings_path": str(target),
        "backup_path": str(backup_path),
        "background": scheme_obj["background"],
        "foreground": scheme_obj["foreground"],
        "cursor_color": scheme_obj["cursorColor"],
        "opacity": ver_defaults.get("opacity"),
        "background_image": ver_defaults.get("backgroundImage"),
        "background_image_opacity": ver_defaults.get("backgroundImageOpacity"),
    }
