"""
ADA Mark VII — Digital Workspace Profile Snapshot & Restorer.
Snapshots and restores IDE workspace paths, terminal CWDs, non-sensitive public URLs,
and scratchpad notes — strictly excluding auth tokens, cookies, and incognito windows.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from backend.core.logger import app_logger


DEFAULT_PROFILES_DIR = Path.home() / ".ada" / "workspaces"

EXCLUDED_URL_PATTERNS = (
    r"token=",
    r"access_token=",
    r"secret=",
    r"password=",
    r"incognito",
    r"inprivate",
    r"accounts\.google\.com/signin",
    r"netbanking",
)


class WorkspaceProfileManager:
    def __init__(self, profiles_dir: Optional[str | Path] = None):
        self.profiles_dir = Path(profiles_dir) if profiles_dir else DEFAULT_PROFILES_DIR
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe_name(name: str) -> str:
        clean = re.sub(r"[^a-zA-Z0-9_-]", "_", (name or "default").strip().lower()).strip("_")
        return clean or "default"

    @staticmethod
    def filter_safe_urls(urls: List[str]) -> List[str]:
        safe: List[str] = []
        for u in urls or []:
            raw = (u or "").strip()
            if not raw.lower().startswith(("http://", "https://")):
                continue
            if any(re.search(pat, raw, re.IGNORECASE) for pat in EXCLUDED_URL_PATTERNS):
                continue
            if raw not in safe:
                safe.append(raw)
        return safe[:20]

    def detect_live_cdp_urls(self, debug_port: int = 9222) -> List[str]:
        """Reads non-incognito HTTP/HTTPS tabs only if local browser CDP is running."""
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json", timeout=0.6) as resp:
                tabs = json.loads(resp.read().decode("utf-8", errors="ignore"))
            urls = []
            for tab in tabs:
                if tab.get("type") == "page" and not tab.get("incognito"):
                    urls.append(tab.get("url", ""))
            return self.filter_safe_urls(urls)
        except Exception:
            return []

    def detect_live_ides_and_dirs(self) -> Dict[str, List[str]]:
        ides: List[str] = []
        try:
            import psutil
            for proc in psutil.process_iter(["name", "cmdline"]):
                pname = (proc.info.get("name") or "").lower()
                if pname in ("code.exe", "idea64.exe", "pycharm64.exe"):
                    cmd = proc.info.get("cmdline") or []
                    for arg in cmd[1:]:
                        if arg and not arg.startswith("-") and os.path.isdir(arg) and arg not in ides:
                            ides.append(arg)
        except Exception:
            pass
        if not ides:
            cwd = os.getcwd()
            if os.path.isdir(cwd):
                ides.append(cwd)
        return {"ide_paths": ides[:6]}

    def save_profile(
        self,
        name: str = "coding",
        ide_paths: Optional[List[str]] = None,
        terminal_cwds: Optional[List[str]] = None,
        urls: Optional[List[str]] = None,
        note: str = "",
        capture_live: bool = False,
    ) -> Dict[str, Any]:
        safe = self._safe_name(name)
        live_info = self.detect_live_ides_and_dirs() if capture_live else {}
        live_urls = self.detect_live_cdp_urls() if capture_live else []

        final_ides = list(dict.fromkeys((ide_paths or []) + live_info.get("ide_paths", [])))
        final_terms = list(dict.fromkeys([p for p in (terminal_cwds or []) if p]))
        final_urls = self.filter_safe_urls((urls or []) + live_urls)

        record = {
            "name": safe,
            "ide_paths": final_ides,
            "terminal_cwds": final_terms,
            "urls": final_urls,
            "note": (note or "")[:1000],
            "updated_at": datetime.now().isoformat(),
        }
        fp = self.profiles_dir / f"{safe}.json"
        with open(fp, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2)
        return {"status": "SAVED", "profile": record}

    def get_profile(self, name: str = "coding") -> Optional[Dict[str, Any]]:
        fp = self.profiles_dir / f"{self._safe_name(name)}.json"
        if not fp.exists():
            return None
        with open(fp, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def list_profiles(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for fp in sorted(self.profiles_dir.glob("*.json")):
            try:
                with open(fp, "r", encoding="utf-8") as fh:
                    items.append(json.load(fh))
            except Exception:
                continue
        return items

    def delete_profile(self, name: str) -> bool:
        fp = self.profiles_dir / f"{self._safe_name(name)}.json"
        if fp.exists():
            fp.unlink()
            return True
        return False

    def restore_profile(
        self,
        name: str = "coding",
        launcher_fn: Optional[Callable[[str, str], Any]] = None,
    ) -> Dict[str, Any]:
        """Restores non-sensitive workspace targets (IDE folders, terminal directories, safe public URLs)."""
        prof = self.get_profile(name)
        if not prof:
            return {"status": "NOT_FOUND", "message": f"Workspace profile '{name}' was not found."}

        launched: List[Dict[str, str]] = []

        def _dispatch(kind: str, target: str):
            launched.append({"kind": kind, "target": target})
            if launcher_fn:
                launcher_fn(kind, target)
                return
            try:
                if kind == "ide" and os.path.isdir(target):
                    subprocess.Popen(["cmd", "/c", "code", target], creationflags=0x08000000)
                elif kind == "terminal" and os.path.isdir(target):
                    subprocess.Popen(["cmd", "/c", "start", "powershell", "-NoExit", "-Command", f"Set-Location '{target}'"])
                elif kind == "url":
                    import webbrowser
                    webbrowser.open_new_tab(target)
            except Exception as e:
                app_logger.warning(f"[WorkspaceProfiles] Failed to launch {kind} ({target}): {e}")

        for p in prof.get("ide_paths") or []:
            _dispatch("ide", p)
        for d in prof.get("terminal_cwds") or []:
            _dispatch("terminal", d)
        for u in self.filter_safe_urls(prof.get("urls") or []):
            _dispatch("url", u)

        return {
            "status": "RESTORED",
            "profile": prof["name"],
            "launched_count": len(launched),
            "launched": launched,
            "note": prof.get("note", ""),
            "message": f"Restored workspace '{prof['name']}' ({len(launched)} target(s)), Boss.",
        }


workspace_profiles = WorkspaceProfileManager()
