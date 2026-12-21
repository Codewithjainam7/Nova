"""Safe, reversible Windows 11 taskbar customizer backed by documented HKCU settings.

Saves a full one-time backup (including originally unset registry values and raw
StuckRects3 bytes) before the first change so the original taskbar can always be
restored cleanly. Structured to hold 3-4 presets; starts with Preset 1 (`stealth_glass`).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logger import app_logger

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows fallback
    winreg = None  # type: ignore


DEFAULT_BACKUP_PATH = Path.home() / ".ada" / "taskbar_backup.json"
DEFAULT_STATE_PATH = Path.home() / ".ada" / "taskbar_state.json"
DEFAULT_DOCK_CONFIG_PATH = Path.home() / ".ada" / "dock_config.json"
DEFAULT_ICON_CACHE_DIR = Path.home() / ".ada" / "dock_icons"

# 5 Authentic Windows 11 / Windhawk taskbar themes matching reference screenshots (restrained real glass, zero neon)
DOCK_THEMES: Dict[str, Dict[str, Any]] = {
    "liquid_dock": {
        "id": "liquid_dock",
        "name": "Liquid Glass Dock",
        "layout": "floating_single",
        "mode": "dark",
        "tagline": "Windhawk-style centered frosted dock with real icons, hover lift & subtle pill indicators.",
        "bar_bg": "rgba(18, 24, 34, 0.56)",
        "bar_border": "rgba(255, 255, 255, 0.17)",
        "pill_bg": "rgba(18, 24, 34, 0.58)",
        "text": "rgba(255, 255, 255, 0.94)",
        "subtext": "rgba(226, 232, 240, 0.72)",
        "accent": "#60cdff",
        "glow": "rgba(0, 0, 0, 0.0)",
        "icon_tile_bg": "transparent",
        "radius": 18,
        "magnify": True,
    },
    "segmented_dark": {
        "id": "segmented_dark",
        "name": "Segmented Glass (Dark)",
        "layout": "segmented",
        "mode": "dark",
        "tagline": "Separated translucent pills: Start | Apps | Search & Live Message | Tray & Clock.",
        "bar_bg": "rgba(30, 22, 44, 0.70)",
        "bar_border": "rgba(255, 255, 255, 0.14)",
        "pill_bg": "rgba(26, 20, 40, 0.74)",
        "text": "rgba(255, 255, 255, 0.94)",
        "subtext": "rgba(226, 232, 240, 0.72)",
        "accent": "#60cdff",
        "glow": "rgba(0, 0, 0, 0.0)",
        "icon_tile_bg": "transparent",
        "radius": 10,
        "magnify": False,
    },
    "segmented_light": {
        "id": "segmented_light",
        "name": "Segmented Frost (Light)",
        "layout": "segmented",
        "mode": "light",
        "tagline": "Frosted pearl glass pills with crisp dark Windows icons & live message chip.",
        "bar_bg": "rgba(246, 243, 252, 0.74)",
        "bar_border": "rgba(255, 255, 255, 0.82)",
        "pill_bg": "rgba(248, 246, 253, 0.78)",
        "text": "#18181b",
        "subtext": "rgba(24, 24, 27, 0.68)",
        "accent": "#0067c0",
        "glow": "rgba(0, 0, 0, 0.0)",
        "icon_tile_bg": "transparent",
        "radius": 10,
        "magnify": False,
    },
    "dual_island_dark": {
        "id": "dual_island_dark",
        "name": "Dual Island (Obsidian)",
        "layout": "dual_island",
        "mode": "dark",
        "tagline": "Full-width obsidian bar with divider, search, live message chip & separate tray island.",
        "bar_bg": "rgba(20, 23, 31, 0.82)",
        "bar_border": "rgba(255, 255, 255, 0.09)",
        "pill_bg": "rgba(20, 23, 31, 0.84)",
        "text": "rgba(255, 255, 255, 0.94)",
        "subtext": "rgba(226, 232, 240, 0.68)",
        "accent": "#60cdff",
        "glow": "rgba(0, 0, 0, 0.0)",
        "icon_tile_bg": "transparent",
        "radius": 10,
        "magnify": False,
    },
    "dual_island_light": {
        "id": "dual_island_light",
        "name": "Dual Island (Lavender)",
        "layout": "dual_island",
        "mode": "light",
        "tagline": "Frosted lavender translucent bar with live message chip & separate right system island.",
        "bar_bg": "rgba(232, 222, 249, 0.76)",
        "bar_border": "rgba(255, 255, 255, 0.72)",
        "pill_bg": "rgba(236, 228, 250, 0.80)",
        "text": "#18181b",
        "subtext": "rgba(30, 27, 75, 0.68)",
        "accent": "#0067c0",
        "glow": "rgba(0, 0, 0, 0.0)",
        "icon_tile_bg": "transparent",
        "radius": 10,
        "magnify": False,
    },
}

_SHELL_SKIP_PROCS = {
    "textinputhost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
    "logonui.exe",
    "systemsettingsadminflows.exe",
    "applicationframehost.exe",
}

_ADV_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
_SEARCH_KEY = r"Software\Microsoft\Windows\CurrentVersion\Search"
_PERS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_STUCK_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StuckRects3"

# Allowlisted toggle specifications: key -> (reg_path, value_name, value_type, allowed_values, needs_restart)
TOGGLE_SPECS: Dict[str, Dict[str, Any]] = {
    "alignment": {
        "path": _ADV_KEY,
        "name": "TaskbarAl",
        "kind": "dword",
        "allowed": [0, 1],  # 0=Left, 1=Center
        "labels": {0: "Left", 1: "Center"},
        "needs_restart": False,
    },
    "search_mode": {
        "path": _SEARCH_KEY,
        "name": "SearchboxTaskbarMode",
        "kind": "dword",
        "allowed": [0, 1, 2, 3],  # 0=Hidden, 1=Icon, 2=Box, 3=Icon+Label
        "labels": {0: "Hidden", 1: "Icon only", 2: "Search box", 3: "Icon & label"},
        "needs_restart": False,
    },
    "task_view": {
        "path": _ADV_KEY,
        "name": "ShowTaskViewButton",
        "kind": "dword",
        "allowed": [0, 1],
        "labels": {0: "Hidden", 1: "Shown"},
        "needs_restart": False,
    },
    "widgets": {
        "path": _ADV_KEY,
        "name": "TaskbarDa",
        "kind": "dword",
        "allowed": [0, 1],
        "labels": {0: "Hidden", 1: "Shown"},
        "needs_restart": True,
    },
    "badges": {
        "path": _ADV_KEY,
        "name": "TaskbarBadges",
        "kind": "dword",
        "allowed": [0, 1],
        "labels": {0: "Hidden", 1: "Shown"},
        "needs_restart": False,
    },
    "combine": {
        "path": _ADV_KEY,
        "name": "TaskbarGlomLevel",
        "kind": "dword",
        "allowed": [0, 1, 2],  # 0=Always, 1=When full, 2=Never
        "labels": {0: "Always", 1: "When full", 2: "Never"},
        "needs_restart": True,
    },
    "transparency": {
        "path": _PERS_KEY,
        "name": "EnableTransparency",
        "kind": "dword",
        "allowed": [0, 1],
        "labels": {0: "Solid", 1: "Glass"},
        "needs_restart": False,
    },
    "system_light": {
        "path": _PERS_KEY,
        "name": "SystemUsesLightTheme",
        "kind": "dword",
        "allowed": [0, 1],
        "labels": {0: "Dark", 1: "Light"},
        "needs_restart": False,
    },
    "accent_tint": {
        "path": _PERS_KEY,
        "name": "ColorPrevalence",
        "kind": "dword",
        "allowed": [0, 1],
        "labels": {0: "Neutral", 1: "Tinted"},
        "needs_restart": False,
    },
    "auto_hide": {
        "path": _STUCK_KEY,
        "name": "Settings",
        "kind": "stuck_autohide",
        "allowed": [0, 1],  # 0=Always visible (0x02), 1=Auto-hide (0x03)
        "labels": {0: "Always visible", 1: "Auto-hide"},
        "needs_restart": True,
    },
}

# Modular preset catalog — starting with Preset 1 per user request ("first make one then").
TASKBAR_PRESETS: Dict[str, Dict[str, Any]] = {
    "stealth_glass": {
        "id": "stealth_glass",
        "slot": 1,
        "name": "Stealth Glass",
        "tagline": "Clean centered dock, frosted dark glass, search icon only, zero clutter.",
        "preview": {
            "bg": "rgba(10, 14, 22, 0.78)",
            "border": "rgba(56, 189, 248, 0.35)",
            "accent": "#22d3ee",
            "alignment": "center",
            "search": "icon",
            "task_view": False,
            "widgets": False,
        },
        "highlights": [
            "Centered icons",
            "Search compact icon only",
            "Task View & Widgets hidden",
            "Dark frosted transparency ON",
            "Neutral obsidian (no accent bar tint)",
            "Badges ON, Always combine",
        ],
        "values": {
            "alignment": 1,
            "search_mode": 1,
            "task_view": 0,
            "widgets": 0,
            "badges": 1,
            "combine": 0,
            "transparency": 1,
            "system_light": 0,
            "accent_tint": 0,
        },
        "restart_explorer": True,
    },
}


class TaskbarCustomizer:
    """Manages reading, backing up, applying presets/toggles, and restoring Windows 11 taskbar settings."""

    def __init__(
        self,
        backup_path: Optional[Path] = None,
        state_path: Optional[Path] = None,
    ):
        self.backup_path = Path(backup_path or DEFAULT_BACKUP_PATH)
        self.state_path = Path(state_path or DEFAULT_STATE_PATH)

    @staticmethod
    def _read_reg_value(path: str, name: str) -> Tuple[bool, Any]:
        """Returns (exists, value)."""
        if winreg is None:
            return False, None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as k:
                val, _ = winreg.QueryValueEx(k, name)
                return True, val
        except FileNotFoundError:
            return False, None
        except OSError:
            return False, None

    @staticmethod
    def _write_reg_dword(path: str, name: str, value: int) -> None:
        if winreg is None:
            raise RuntimeError("Windows registry is unavailable on this platform.")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(value))

    @staticmethod
    def _write_reg_binary(path: str, name: str, raw: bytes) -> None:
        if winreg is None:
            raise RuntimeError("Windows registry is unavailable on this platform.")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, bytes(raw))

    @staticmethod
    def _delete_reg_value(path: str, name: str) -> None:
        if winreg is None:
            return
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def _read_toggle(self, key: str) -> Optional[int]:
        spec = TOGGLE_SPECS[key]
        exists, val = self._read_reg_value(spec["path"], spec["name"])
        if not exists:
            if key == "alignment":
                return 1  # Windows 11 default is center
            if key == "search_mode":
                return 2
            if key == "task_view":
                return 1
            if key == "transparency":
                return 1
            if key == "badges":
                return 1
            return None
        if spec["kind"] == "stuck_autohide":
            if isinstance(val, (bytes, bytearray)) and len(val) > 8:
                return 1 if (val[8] & 0x01) else 0
            return 0
        try:
            return int(val)
        except Exception:
            return None

    def _write_toggle(self, key: str, value: int) -> None:
        spec = TOGGLE_SPECS[key]
        if value not in spec["allowed"]:
            raise ValueError(f"Invalid value {value!r} for '{key}'. Allowed: {spec['allowed']}")
        if spec["kind"] == "stuck_autohide":
            exists, cur = self._read_reg_value(spec["path"], spec["name"])
            if not exists or not isinstance(cur, (bytes, bytearray)) or len(cur) <= 8:
                raise RuntimeError("StuckRects3\\Settings binary value was not found.")
            buf = bytearray(cur)
            if int(value) == 1:
                buf[8] = (buf[8] & ~0x03) | 0x03
            else:
                buf[8] = (buf[8] & ~0x03) | 0x02
            self._write_reg_binary(spec["path"], spec["name"], bytes(buf))
        else:
            self._write_reg_dword(spec["path"], spec["name"], int(value))

    def _load_state(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            return {}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_state(self, data: Dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def ensure_backup(self) -> bool:
        """Creates a one-time snapshot of original HKCU taskbar settings if none exists yet."""
        if self.backup_path.exists():
            return False
        snapshot: Dict[str, Any] = {}
        for key, spec in TOGGLE_SPECS.items():
            exists, val = self._read_reg_value(spec["path"], spec["name"])
            if not exists:
                snapshot[key] = {"unset": True}
            elif spec["kind"] == "stuck_autohide" and isinstance(val, (bytes, bytearray)):
                snapshot[key] = {"unset": False, "hex": bytes(val).hex()}
            else:
                snapshot[key] = {"unset": False, "value": int(val)}
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_path.write_text(
            json.dumps({"created_at": time.time(), "values": snapshot}, indent=2),
            encoding="utf-8",
        )
        return True

    def _refresh_taskbar(self, restart_explorer: bool = False) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            for area in ("ImmersiveColorSet", "TraySettings", "Policy"):
                user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, area, 0x0002, 1500, None)
        except Exception as e:
            app_logger.debug(f"[TaskbarCustomizer] WM_SETTINGCHANGE warning: {e}")

        if restart_explorer:
            try:
                cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    ["taskkill", "/f", "/im", "explorer.exe"],
                    capture_output=True,
                    timeout=6,
                    creationflags=cflags,
                )
                time.sleep(0.5)
                subprocess.Popen(
                    ["explorer.exe"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
                time.sleep(1.0)
            except Exception as e:
                app_logger.warning(f"[TaskbarCustomizer] Explorer restart warning: {e}")

    def get_status(self) -> Dict[str, Any]:
        toggles = {k: self._read_toggle(k) for k in TOGGLE_SPECS}
        state = self._load_state()
        return {
            "supported": os.name == "nt" and winreg is not None,
            "active_preset": state.get("active_preset"),
            "has_backup": self.backup_path.exists(),
            "preset_slots_total": 4,
            "presets": list(TASKBAR_PRESETS.values()),
            "toggles": toggles,
            "toggle_meta": {
                k: {"labels": spec["labels"], "needs_restart": spec["needs_restart"]}
                for k, spec in TOGGLE_SPECS.items()
            },
        }

    def apply_preset(self, preset_id: str, restart_explorer: Optional[bool] = None) -> Dict[str, Any]:
        pid = (preset_id or "").strip().lower()
        preset = TASKBAR_PRESETS.get(pid)
        if preset is None:
            raise ValueError(f"Unknown taskbar preset '{preset_id}'. Available: {list(TASKBAR_PRESETS.keys())}")

        try:
            backup_created = self.ensure_backup()
            denied: List[str] = []
            for key, val in preset["values"].items():
                try:
                    self._write_toggle(key, int(val))
                except (PermissionError, OSError) as e:
                    denied.append(f"{key} ({e})")

            do_restart = bool(preset.get("restart_explorer", True)) if restart_explorer is None else bool(restart_explorer)
            self._refresh_taskbar(restart_explorer=do_restart)
            self._save_state({"active_preset": pid, "updated_at": time.time()})
            app_logger.info(f"[TaskbarCustomizer] Applied preset '{pid}' (backup_created={backup_created}, denied={len(denied)})")
            msg = f"Applied '{preset['name']}' taskbar preset."
            if denied:
                msg += f" (Windows blocked: {', '.join(k.split(' ')[0] for k in denied)})"
            return {
                "ok": True,
                "applied_preset": pid,
                "backup_created": backup_created,
                "denied_keys": denied,
                "message": msg,
                "status": self.get_status(),
            }
        except (PermissionError, OSError) as e:
            raise ValueError(f"Windows denied taskbar registry change: {e}")

    def set_toggle(self, key: str, value: int, restart_explorer: Optional[bool] = None) -> Dict[str, Any]:
        k = (key or "").strip().lower()
        if k not in TOGGLE_SPECS:
            raise ValueError(f"Unknown taskbar toggle '{key}'. Allowed: {list(TOGGLE_SPECS.keys())}")
        spec = TOGGLE_SPECS[k]
        val_int = int(value)
        if val_int not in spec["allowed"]:
            raise ValueError(f"Invalid value {val_int} for '{k}'. Allowed: {spec['allowed']}")

        self.ensure_backup()
        try:
            self._write_toggle(k, val_int)
        except (PermissionError, OSError) as e:
            raise ValueError(f"Windows 11 blocked changing '{k}' ({e}). Try the Floating Modern Dock themes above instead.")
        do_restart = bool(spec.get("needs_restart", False)) if restart_explorer is None else bool(restart_explorer)
        self._refresh_taskbar(restart_explorer=do_restart)
        self._save_state({"active_preset": "custom", "updated_at": time.time()})
        lbl = spec["labels"].get(val_int, str(val_int))
        return {
            "ok": True,
            "key": k,
            "value": val_int,
            "message": f"Set {k.replace('_', ' ')} to {lbl}.",
            "status": self.get_status(),
        }

    def restore_original(self, restart_explorer: bool = True) -> Dict[str, Any]:
        if not self.backup_path.exists():
            return {
                "ok": False,
                "message": "No backup exists yet — nothing has been modified.",
                "status": self.get_status(),
            }
        raw = json.loads(self.backup_path.read_text(encoding="utf-8"))
        values: Dict[str, Any] = raw.get("values") or {}
        for key, entry in values.items():
            if key not in TOGGLE_SPECS:
                continue
            spec = TOGGLE_SPECS[key]
            if entry.get("unset"):
                self._delete_reg_value(spec["path"], spec["name"])
            elif spec["kind"] == "stuck_autohide" and entry.get("hex"):
                self._write_reg_binary(spec["path"], spec["name"], bytes.fromhex(entry["hex"]))
            elif "value" in entry:
                self._write_reg_dword(spec["path"], spec["name"], int(entry["value"]))

        self._refresh_taskbar(restart_explorer=restart_explorer)
        self._save_state({"active_preset": None, "updated_at": time.time()})
        app_logger.info("[TaskbarCustomizer] Restored original taskbar registry settings.")
        return {
            "ok": True,
            "message": "Restored your original Windows taskbar settings.",
            "status": self.get_status(),
        }


taskbar_customizer = TaskbarCustomizer()


class ModernDockManager:
    """Manages NOVA's Electron floating modern taskbar dock (5 themes, zero DLL injection)."""

    def __init__(self, config_path: Optional[Path] = None, icon_cache_dir: Optional[Path] = None):
        self.config_path = Path(config_path or DEFAULT_DOCK_CONFIG_PATH)
        self.icon_cache_dir = Path(icon_cache_dir or DEFAULT_ICON_CACHE_DIR)
        self._icon_mem_cache: Dict[str, str] = {}
        self._pinned_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None
        self._last_apps_map: Dict[str, Dict[str, Any]] = {}

    def _default_config(self) -> Dict[str, Any]:
        return {
            "enabled": False,
            "theme_id": "liquid_dock",
            "hide_native_taskbar": True,
            "show_notifications": True,
            "bottom_offset": 8,
            "scale": 1.0,
        }

    def load_config(self) -> Dict[str, Any]:
        cfg = self._default_config()
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update({k: v for k, v in loaded.items() if k in cfg})
            except Exception:
                pass
        if cfg.get("theme_id") not in DOCK_THEMES:
            cfg["theme_id"] = "liquid_dock"
        return cfg

    def save_config(self, cfg: Dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    @staticmethod
    def set_native_taskbar_visible(visible: bool) -> bool:
        """Instantly hides or shows Windows Shell_TrayWnd (no registry change, instant restore)."""
        if os.name != "nt":
            return False
        try:
            import ctypes

            user32 = ctypes.windll.user32
            sw_cmd = 5 if visible else 0  # SW_SHOW=5, SW_HIDE=0
            ok_any = False
            for cls_name in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                hwnd = user32.FindWindowW(cls_name, None)
                if hwnd:
                    user32.ShowWindow(hwnd, sw_cmd)
                    ok_any = True
            return ok_any
        except Exception as e:
            app_logger.debug(f"[ModernDock] Native taskbar toggle error: {e}")
            return False

    def update_config(
        self,
        *,
        enabled: Optional[bool] = None,
        theme_id: Optional[str] = None,
        hide_native_taskbar: Optional[bool] = None,
        show_notifications: Optional[bool] = None,
        bottom_offset: Optional[int] = None,
        scale: Optional[float] = None,
    ) -> Dict[str, Any]:
        cfg = self.load_config()
        if theme_id is not None:
            tid = str(theme_id).strip().lower()
            if tid not in DOCK_THEMES:
                raise ValueError(f"Unknown dock theme '{theme_id}'. Available: {list(DOCK_THEMES.keys())}")
            cfg["theme_id"] = tid
        if enabled is not None:
            cfg["enabled"] = bool(enabled)
        if hide_native_taskbar is not None:
            cfg["hide_native_taskbar"] = bool(hide_native_taskbar)
        if show_notifications is not None:
            cfg["show_notifications"] = bool(show_notifications)
        if bottom_offset is not None:
            cfg["bottom_offset"] = max(0, min(48, int(bottom_offset)))
        if scale is not None:
            cfg["scale"] = max(0.85, min(1.25, float(scale)))

        self.save_config(cfg)
        if cfg["enabled"] and cfg["hide_native_taskbar"]:
            self.set_native_taskbar_visible(False)
        else:
            self.set_native_taskbar_visible(True)
        return self.get_state()

    def restore_native_taskbar(self) -> Dict[str, Any]:
        cfg = self.load_config()
        cfg["enabled"] = False
        self.save_config(cfg)
        self.set_native_taskbar_visible(True)
        return {"ok": True, "message": "Native Windows taskbar restored.", "state": self.get_state()}

    @staticmethod
    def _icon_cache_key(exe_path: str) -> str:
        import hashlib

        return hashlib.sha1(exe_path.lower().encode("utf-8", errors="ignore")).hexdigest()[:16]

    def _batch_extract_icons(self, paths: List[str]) -> Dict[str, str]:
        """Extracts real full-color RGBA PNG icons from Windows EXEs once and caches them."""
        result: Dict[str, str] = {}
        missing: List[str] = []
        for p in paths:
            if not p:
                continue
            low = p.lower()
            if low in self._icon_mem_cache:
                result[low] = self._icon_mem_cache[low]
                continue
            key = self._icon_cache_key(p)
            cached_file = self.icon_cache_dir / f"{key}.txt"
            if cached_file.exists():
                try:
                    data_uri = cached_file.read_text(encoding="utf-8").strip()
                    if data_uri.startswith("data:image/png;base64,"):
                        self._icon_mem_cache[low] = data_uri
                        result[low] = data_uri
                        continue
                except Exception:
                    pass
            if os.path.exists(p) and p not in missing:
                missing.append(p)

        if not missing or os.name != "nt":
            return result

        ps = r"""
Add-Type -AssemblyName System.Drawing
$raw = [Console]::In.ReadToEnd()
$paths = $raw | ConvertFrom-Json
$out = @{}
foreach ($p in $paths) {
    if (Test-Path -LiteralPath $p) {
        try {
            $ico = [System.Drawing.Icon]::ExtractAssociatedIcon($p)
            if ($null -ne $ico) {
                $bmp = $ico.ToBitmap()
                $ms = New-Object System.IO.MemoryStream
                $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
                $out[$p] = [Convert]::ToBase64String($ms.ToArray())
                $ms.Dispose(); $bmp.Dispose(); $ico.Dispose()
            }
        } catch {}
    }
}
$out | ConvertTo-Json -Compress
"""
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                input=json.dumps(missing),
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                self.icon_cache_dir.mkdir(parents=True, exist_ok=True)
                for p, b64 in parsed.items():
                    if not b64:
                        continue
                    data_uri = f"data:image/png;base64,{b64}"
                    low = p.lower()
                    self._icon_mem_cache[low] = data_uri
                    result[low] = data_uri
                    try:
                        (self.icon_cache_dir / f"{self._icon_cache_key(p)}.txt").write_text(data_uri, encoding="utf-8")
                    except Exception:
                        pass
        except Exception as e:
            app_logger.debug(f"[ModernDock] Icon batch extract notice: {e}")
        return result

    def _discover_pinned_apps(self) -> List[Dict[str, Any]]:
        """Reads real Windows pinned taskbar shortcuts (.lnk) with resolved target EXE paths."""
        now = time.monotonic()
        if self._pinned_cache and (now - self._pinned_cache[0]) < 60.0:
            return self._pinned_cache[1]

        items: List[Dict[str, Any]] = []
        if os.name == "nt":
            pin_dir = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar"
            if pin_dir.exists():
                lnk_files = sorted([f for f in pin_dir.iterdir() if f.suffix.lower() == ".lnk"])
                target_map: Dict[str, str] = {}
                if lnk_files:
                    try:
                        ps = r"""
$ws = New-Object -ComObject WScript.Shell
$raw = [Console]::In.ReadToEnd()
$files = $raw | ConvertFrom-Json
$out = @{}
foreach ($f in $files) {
    try {
        $sc = $ws.CreateShortcut($f)
        $out[$f] = [string]$sc.TargetPath
    } catch {}
}
$out | ConvertTo-Json -Compress
"""
                        r = subprocess.run(
                            ["powershell", "-NoProfile", "-Command", ps],
                            input=json.dumps([str(f) for f in lnk_files]),
                            capture_output=True,
                            text=True,
                            timeout=6,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        if r.returncode == 0 and r.stdout.strip():
                            target_map = json.loads(r.stdout.strip())
                    except Exception:
                        pass
                for f in lnk_files:
                    tgt = (target_map.get(str(f)) or "").strip()
                    name = f.stem
                    if name.lower() == "file explorer" and not tgt:
                        tgt = r"C:\Windows\explorer.exe"
                    items.append({
                        "id": f"pin_{name.lower().replace(' ', '_')}",
                        "label": name,
                        "launch": str(f),
                        "exe": tgt,
                        "proc_name": Path(tgt).name.lower() if tgt else ("explorer.exe" if name.lower() == "file explorer" else ""),
                        "pinned": True,
                    })

        if not items:
            items = [{
                "id": "pin_file_explorer",
                "label": "File Explorer",
                "launch": "explorer.exe",
                "exe": r"C:\Windows\explorer.exe",
                "proc_name": "explorer.exe",
                "pinned": True,
            }]
        self._pinned_cache = (now, items)
        return items

    def _live_running_apps(self) -> List[Dict[str, Any]]:
        """Merges real pinned taskbar apps + all live visible Windows desktop windows with real icons."""
        pinned = self._discover_pinned_apps()
        open_by_proc: Dict[str, Dict[str, Any]] = {}
        fg_hwnd = 0

        if os.name == "nt":
            try:
                import psutil
                import win32gui
                import win32process

                fg_hwnd = int(win32gui.GetForegroundWindow() or 0)

                def _cb(hwnd, _):
                    if not win32gui.IsWindowVisible(hwnd):
                        return True
                    title = (win32gui.GetWindowText(hwnd) or "").strip()
                    if not title or len(title) < 2:
                        return True
                    # Ignore overlay windows that have no taskbar button (tool windows)
                    try:
                        ex_style = win32gui.GetWindowLong(hwnd, -20)  # GWL_EXSTYLE
                        if ex_style & 0x00000080:  # WS_EX_TOOLWINDOW
                            return True
                    except Exception:
                        pass
                    try:
                        _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        p = psutil.Process(pid)
                        nm = (p.name() or "").lower()
                        if not nm or nm in _SHELL_SKIP_PROCS:
                            return True
                        if nm == "explorer.exe" and title.lower() == "program manager":
                            return True
                        if nm == "applicationframehost.exe" and title.lower() in {"settings"}:
                            return True
                        exe = p.exe()
                        cur = open_by_proc.get(nm)
                        if cur is None or hwnd == fg_hwnd:
                            open_by_proc[nm] = {
                                "hwnd": int(hwnd),
                                "proc_name": nm,
                                "exe": exe,
                                "title": title,
                                "active": int(hwnd) == fg_hwnd,
                            }
                    except Exception:
                        pass
                    return True

                win32gui.EnumWindows(_cb, None)
            except Exception as e:
                app_logger.debug(f"[ModernDock] EnumWindows notice: {e}")

        merged: List[Dict[str, Any]] = []
        used_procs = set()
        icon_paths: List[str] = []

        for pin in pinned:
            pname = pin["proc_name"]
            live = open_by_proc.get(pname)
            if pname:
                used_procs.add(pname)
            exe_path = (live["exe"] if live and live.get("exe") else pin.get("exe")) or ""
            if exe_path:
                icon_paths.append(exe_path)
            entry = {
                "id": pin["id"],
                "label": pin["label"],
                "title": live["title"] if live else pin["label"],
                "exe": exe_path,
                "launch": pin["launch"],
                "hwnd": live["hwnd"] if live else None,
                "running": live is not None,
                "active": bool(live and live["active"]),
                "pinned": True,
            }
            merged.append(entry)

        for pname, live in open_by_proc.items():
            if pname in used_procs:
                continue
            exe_path = live.get("exe") or ""
            if exe_path:
                icon_paths.append(exe_path)
            clean_label = Path(exe_path).stem if exe_path else pname.replace(".exe", "")
            if pname == "electron.exe" and "ada" in live["title"].lower():
                clean_label = "ADA"
            elif pname == "systemsettings.exe":
                clean_label = "Settings"
            elif pname == "nahimic3.exe":
                clean_label = "Nahimic"
            entry = {
                "id": f"win_{pname.replace('.', '_')}",
                "label": clean_label,
                "title": live["title"],
                "exe": exe_path,
                "launch": exe_path,
                "hwnd": live["hwnd"],
                "running": True,
                "active": bool(live["active"]),
                "pinned": False,
            }
            merged.append(entry)

        icon_map = self._batch_extract_icons(icon_paths)
        apps_map: Dict[str, Dict[str, Any]] = {}
        out: List[Dict[str, Any]] = []
        for entry in merged:
            apps_map[entry["id"]] = entry
            out.append({
                "id": entry["id"],
                "label": entry["label"],
                "title": entry["title"],
                "icon": icon_map.get((entry["exe"] or "").lower(), ""),
                "running": entry["running"],
                "active": entry["active"],
                "pinned": entry["pinned"],
            })
        self._last_apps_map = apps_map
        return out

    @staticmethod
    def _live_tray() -> Dict[str, Any]:
        tray: Dict[str, Any] = {
            "battery_percent": None,
            "charging": False,
            "volume_percent": None,
            "muted": False,
            "online": True,
        }
        try:
            import psutil

            bat = psutil.sensors_battery()
            if bat is not None:
                tray["battery_percent"] = int(round(bat.percent))
                tray["charging"] = bool(bat.power_plugged)
        except Exception:
            pass

        try:
            import comtypes
            from pycaw.pycaw import AudioUtilities

            comtypes.CoInitialize()
            try:
                dev = AudioUtilities.GetSpeakers()
                if hasattr(dev, "EndpointVolume"):
                    ev = dev.EndpointVolume
                    tray["volume_percent"] = int(round(ev.GetMasterVolumeLevelScalar() * 100))
                    tray["muted"] = bool(ev.GetMute())
            finally:
                comtypes.CoUninitialize()
        except Exception:
            pass
        return tray

    def get_state(self) -> Dict[str, Any]:
        cfg = self.load_config()
        return {
            "config": cfg,
            "active_theme": DOCK_THEMES[cfg["theme_id"]],
            "themes": list(DOCK_THEMES.values()),
            "apps": self._live_running_apps(),
            "tray": self._live_tray(),
        }

    @staticmethod
    def _press_key_combo(keys: List[int]) -> None:
        import ctypes

        u = ctypes.windll.user32
        for vk in keys:
            u.keybd_event(vk, 0, 0, 0)
        for vk in reversed(keys):
            u.keybd_event(vk, 0, 2, 0)

    def perform_action(self, action: str, target: str = "") -> Dict[str, Any]:
        act = (action or "").strip().lower()
        tgt = (target or "").strip().lower()
        if os.name != "nt":
            return {"ok": False, "message": "Dock actions require Windows."}

        if act == "start_menu":
            self._press_key_combo([0x5B])  # VK_LWIN
            return {"ok": True, "message": "Opened Start menu."}
        if act == "search":
            self._press_key_combo([0x5B, 0x53])  # Win+S
            return {"ok": True, "message": "Opened Windows Search."}
        if act == "task_view":
            self._press_key_combo([0x5B, 0x09])  # Win+Tab
            return {"ok": True, "message": "Opened Task View."}
        if act == "mute_toggle":
            from backend.desktop.windows_maintenance import handle_volume_command

            cur = self._live_tray().get("muted")
            msg = handle_volume_command("unmute" if cur else "mute")
            return {"ok": True, "message": msg}
        if act == "open_settings":
            from backend.desktop.windows_maintenance import open_settings_uri

            uri_map = {
                "wifi": "ms-settings:network-wifi",
                "sound": "ms-settings:sound",
                "battery": "ms-settings:powersleep",
                "notifications": "ms-settings:notifications",
                "clock": "ms-settings:dateandtime",
            }
            uri = uri_map.get(tgt, "ms-settings:")
            ok = open_settings_uri(uri)
            return {"ok": ok, "message": f"Opened {uri}."}
        if act == "launch_app":
            app = self._last_apps_map.get(tgt)
            if app is None:
                # Refresh discovery once in case poll hadn't run yet
                self._live_running_apps()
                app = self._last_apps_map.get(tgt)
            if app is None:
                raise ValueError(f"Unknown dock app '{target}'.")
            hwnd = app.get("hwnd")
            if hwnd:
                try:
                    import win32con
                    import win32gui

                    if win32gui.IsWindow(hwnd):
                        fg = int(win32gui.GetForegroundWindow() or 0)
                        if fg == int(hwnd) and not win32gui.IsIconic(hwnd):
                            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                            return {"ok": True, "message": f"Minimized {app['label']}."}
                        if win32gui.IsIconic(hwnd):
                            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                        win32gui.SetForegroundWindow(hwnd)
                        return {"ok": True, "message": f"Focused {app['label']}."}
                except Exception:
                    pass
            launch_target = (app.get("launch") or app.get("exe") or "").strip()
            if not launch_target:
                raise ValueError(f"No launch path for '{app['label']}'.")
            os.startfile(launch_target)
            return {"ok": True, "message": f"Launched {app['label']}."}
        raise ValueError(f"Unknown dock action '{action}'.")


modern_dock = ModernDockManager()
