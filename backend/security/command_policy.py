"""Controlled command validation, working-directory restriction, and bounded execution adapter."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.desktop.controllers.terminal_controller import (
    READONLY_COMMAND_ALLOWLIST,
    READONLY_TOOL_SUBCOMMANDS,
    validate_readonly_command,
)


_EXTRA_SAFE_READONLY_SUBCOMMANDS: Dict[str, set] = {
    "java": {"-version", "--version"},
    "javac": {"-version", "--version"},
    "git": {"status", "log", "branch", "diff", "show", "rev-parse", "--version"},
    "python": {"--version", "-v", "-V"},
    "py": {"--version", "-V"},
    "node": {"--version", "-v"},
    "npm": {"--version", "-v"},
    "adb": {"devices", "version", "mdns"},
}

_BLOCKED_EXACT_EXEC_ALIASES = {
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "bash",
    "sh",
    "wscript",
    "cscript",
    "mshta",
    "rundll32",
    "regsvr32",
    "certutil",
    "bitsadmin",
}

_PROTECTED_DIR_MARKERS = (
    "\\windows",
    "\\system32",
    "\\syswow64",
    "\\program files",
)

_MAX_COMMAND_CHARS = 400
_DEFAULT_TIMEOUT_SEC = 10.0
_DEFAULT_MAX_OUTPUT_BYTES = 4096


@dataclass(frozen=True)
class StructuredCommandPlan:
    """Validated non-shell command plan ready for bounded execution."""

    raw_command: str
    argv: List[str]
    cwd: str
    timeout_seconds: float
    max_output_bytes: int
    use_powershell_cmdlet: bool = False


def validate_working_directory(
    cwd: Optional[str | Path],
    authorized_roots: List[Path],
) -> Tuple[bool, str, Optional[Path]]:
    """Restricts working directories to explicitly authorized non-system locations."""
    if not authorized_roots:
        return False, "No authorized working directories configured.", None

    target_raw = Path(cwd) if cwd else authorized_roots[0]
    try:
        resolved = target_raw.resolve()
    except Exception as exc:
        return False, f"Invalid working directory '{cwd}': {exc}", None

    if resolved.parent == resolved:
        return False, f"Drive root '{resolved}' is not allowed as a working directory.", None

    low = str(resolved).lower()
    if any(seg in low for seg in _PROTECTED_DIR_MARKERS):
        return False, f"Protected OS directory '{resolved}' is blocked.", None

    if not resolved.exists() or not resolved.is_dir():
        return False, f"Working directory does not exist: '{resolved}'.", None

    for root in authorized_roots:
        try:
            root_res = root.resolve()
            if resolved == root_res or resolved.is_relative_to(root_res):
                return True, f"Working directory authorized within '{root_res}'.", resolved
        except Exception:
            continue

    return False, f"Working directory '{resolved}' escapes authorized workspace roots.", None


class CommandPolicyEngine:
    """Allowlist-first structured command validator and bounded execution adapter."""

    def __init__(
        self,
        authorized_roots: Optional[List[str | Path]] = None,
        default_timeout_seconds: float = _DEFAULT_TIMEOUT_SEC,
        max_output_bytes: int = _DEFAULT_MAX_OUTPUT_BYTES,
    ):
        repo_root = Path(__file__).resolve().parent.parent.parent
        self.authorized_roots = (
            [Path(r).resolve() for r in authorized_roots]
            if authorized_roots
            else [repo_root]
        )
        self.default_timeout_seconds = max(1.0, min(float(default_timeout_seconds), 30.0))
        self.max_output_bytes = max(256, min(int(max_output_bytes), 32768))

    def validate_and_build(
        self,
        command: str,
        cwd: Optional[str | Path] = None,
        timeout_seconds: Optional[float] = None,
    ) -> Tuple[bool, str, Optional[StructuredCommandPlan]]:
        cmd = (command or "").strip()
        if not cmd:
            return False, "Empty command string.", None
        if len(cmd) > _MAX_COMMAND_CHARS:
            return False, f"Command exceeds maximum length ({_MAX_COMMAND_CHARS} chars).", None

        # Reject shell operators, control characters, path escapes, or encoded payloads
        if any(ord(ch) < 32 for ch in cmd):
            return False, "Control characters or newlines are prohibited in commands.", None
        if ".." in cmd:
            return False, "Parent path traversal ('..') is blocked in commands.", None

        cwd_ok, cwd_msg, resolved_cwd = validate_working_directory(cwd, self.authorized_roots)
        if not cwd_ok or resolved_cwd is None:
            return False, cwd_msg, None

        try:
            tokens = shlex.split(cmd, posix=False)
        except Exception as exc:
            return False, f"Malformed command syntax: {exc}", None
        if not tokens:
            return False, "Empty parsed token list.", None

        base = tokens[0].strip().strip('"').strip("'").lower()
        base_no_ext = base[:-4] if base.endswith(".exe") else base

        if base in _BLOCKED_EXACT_EXEC_ALIASES or base_no_ext in _BLOCKED_EXACT_EXEC_ALIASES:
            return False, f"Direct shell interpreter '{base}' invocation is prohibited.", None

        ok, reason = validate_readonly_command(cmd)
        if not ok and base_no_ext in _EXTRA_SAFE_READONLY_SUBCOMMANDS:
            if len(tokens) >= 2 and tokens[1].strip().strip('"').lower() in _EXTRA_SAFE_READONLY_SUBCOMMANDS[base_no_ext]:
                if not re.search(r"[;|&`<>]|\$\(|-encodedcommand\b|-enc\b", cmd, re.IGNORECASE):
                    ok, reason = True, f"Allowed read-only {base_no_ext} subcommand."

        if not ok:
            return False, reason, None

        effective_timeout = max(
            1.0,
            min(float(timeout_seconds or self.default_timeout_seconds), 30.0),
        )

        # Native CLI allowlisted tools run directly with shell=False (never wrapped in shell)
        if base_no_ext in _EXTRA_SAFE_READONLY_SUBCOMMANDS or base_no_ext in READONLY_TOOL_SUBCOMMANDS:
            exe = shutil.which(base_no_ext) or base_no_ext
            argv = [exe] + [t.strip('"').strip("'") for t in tokens[1:]]
            return True, reason, StructuredCommandPlan(
                raw_command=cmd,
                argv=argv,
                cwd=str(resolved_cwd),
                timeout_seconds=effective_timeout,
                max_output_bytes=self.max_output_bytes,
                use_powershell_cmdlet=False,
            )

        # Standalone read-only Windows/PowerShell inspection cmdlets run non-interactively
        if base_no_ext in READONLY_COMMAND_ALLOWLIST:
            # Extra argument guard: ensure no additional cmdlet or suspicious flag slipped in
            clean_tokens = [t.strip('"').strip("'") for t in tokens]
            if any(t.startswith("-") and t.lower() in ("-encodedcommand", "-enc", "-e", "-c") for t in clean_tokens[1:]):
                return False, "Blocked dangerous flag.", None
            ps_argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd]
            return True, reason, StructuredCommandPlan(
                raw_command=cmd,
                argv=ps_argv,
                cwd=str(resolved_cwd),
                timeout_seconds=effective_timeout,
                max_output_bytes=self.max_output_bytes,
                use_powershell_cmdlet=True,
            )

        return False, f"Command '{base_no_ext}' rejected by allowlist policy.", None

    def execute_readonly(
        self,
        command: str,
        cwd: Optional[str | Path] = None,
        timeout_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        ok, reason, plan = self.validate_and_build(
            command=command,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
        )
        if not ok or plan is None:
            return {
                "allowed": False,
                "executed": False,
                "returncode": -1,
                "reason": reason,
                "stdout": "",
                "stderr": reason,
                "truncated": False,
                "duration_ms": 0,
            }

        t0 = time.monotonic()
        try:
            cflags = 0x08000000 if os.name == "nt" else 0
            proc = subprocess.run(
                plan.argv,
                cwd=plan.cwd,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=plan.timeout_seconds,
                creationflags=cflags,
            )
            dur_ms = int((time.monotonic() - t0) * 1000)
            raw_out = (proc.stdout or "").strip()
            raw_err = (proc.stderr or "").strip()
            truncated = len(raw_out.encode("utf-8")) > plan.max_output_bytes
            return {
                "allowed": True,
                "executed": True,
                "returncode": int(proc.returncode),
                "reason": reason,
                "argv": plan.argv,
                "cwd": plan.cwd,
                "stdout": raw_out[: plan.max_output_bytes],
                "stderr": raw_err[:1024],
                "truncated": truncated,
                "duration_ms": dur_ms,
            }
        except subprocess.TimeoutExpired:
            return {
                "allowed": True,
                "executed": False,
                "returncode": -1,
                "reason": f"Command timed out after {plan.timeout_seconds}s.",
                "argv": plan.argv,
                "cwd": plan.cwd,
                "stdout": "",
                "stderr": f"Timed out after {plan.timeout_seconds}s",
                "truncated": False,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "allowed": True,
                "executed": False,
                "returncode": -1,
                "reason": f"Execution error: {exc}",
                "argv": plan.argv,
                "cwd": plan.cwd,
                "stdout": "",
                "stderr": str(exc),
                "truncated": False,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
