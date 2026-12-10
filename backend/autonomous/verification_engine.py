"""Independent build, test, syntax, and diff verification engine (Section 7)."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from backend.autonomous.git_manager import GitWorkspaceManager
from backend.verification.schema import VerificationContext, VerificationStatus
from backend.verification.strategies import FilesystemVerification


_ALLOWED_VERIFICATION_BASES = {
    "python",
    "py",
    "npm",
    "node",
    "npx",
    "tsc",
    "git",
}

_FORBIDDEN_VERIFY_META = re.compile(r"[;&|`<>]|\$\(|\r|\n")


class CodeVerificationEngine:
    """Runs real test/build/diff checks rather than accepting agent self-reports."""

    def __init__(self, git_manager: Optional[GitWorkspaceManager] = None):
        self.git_manager = git_manager or GitWorkspaceManager()

    @staticmethod
    def _validate_command(cmd: str) -> Optional[List[str]]:
        clean = (cmd or "").strip()
        if not clean or _FORBIDDEN_VERIFY_META.search(clean):
            return None
        try:
            tokens = shlex.split(clean, posix=False)
        except Exception:
            return None
        if not tokens:
            return None
        base = os.path.basename(tokens[0].strip('"').strip("'")).lower()
        base_no_ext = base[:-4] if base.endswith(".exe") else base
        if base_no_ext not in _ALLOWED_VERIFICATION_BASES:
            return None
        return [t.strip('"').strip("'") for t in tokens]

    def _run_check_command(
        self,
        command: str,
        cwd: Path,
        timeout_seconds: float = 120.0,
    ) -> Dict[str, Any]:
        argv = self._validate_command(command)
        if not argv:
            return {
                "command": command,
                "allowed": False,
                "passed": False,
                "returncode": -1,
                "output": f"Verification command rejected by allowlist: '{command}'",
                "duration_ms": 0,
            }

        t0 = time.monotonic()
        cflags = 0x08000000 if os.name == "nt" else 0
        try:
            proc = subprocess.run(
                argv,
                cwd=str(cwd),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                creationflags=cflags,
            )
            dur_ms = int((time.monotonic() - t0) * 1000)
            combined = "\n".join(filter(None, [proc.stdout.strip(), proc.stderr.strip()]))
            return {
                "command": command,
                "allowed": True,
                "passed": proc.returncode == 0,
                "returncode": int(proc.returncode),
                "output": combined[-2000:],
                "duration_ms": dur_ms,
            }
        except subprocess.TimeoutExpired:
            return {
                "command": command,
                "allowed": True,
                "passed": False,
                "returncode": -1,
                "output": f"Timed out after {timeout_seconds}s",
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "command": command,
                "allowed": True,
                "passed": False,
                "returncode": -1,
                "output": str(exc),
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

    async def verify_workspace(
        self,
        mission_id: str,
        worktree_path: str | Path,
        test_commands: Optional[Sequence[str]] = None,
        build_commands: Optional[Sequence[str]] = None,
        expected_files: Optional[Sequence[str]] = None,
        require_changes: bool = False,
    ) -> Dict[str, Any]:
        wt = Path(worktree_path).resolve()
        diff_summary = self.git_manager.get_diff_summary(wt)

        test_results = [self._run_check_command(c, wt) for c in (test_commands or []) if str(c).strip()]
        build_results = [self._run_check_command(c, wt) for c in (build_commands or []) if str(c).strip()]

        file_checks: List[Dict[str, Any]] = []
        fs_verifier = FilesystemVerification()
        for rel_or_abs in (expected_files or []):
            target_p = Path(rel_or_abs)
            if not target_p.is_absolute():
                target_p = wt / target_p
            v_rep = await fs_verifier.execute(
                VerificationContext(
                    execution_id=mission_id,
                    task_id=f"file:{rel_or_abs}",
                    tool_id="autonomous_code_verify",
                    expected_state={"file_exists": str(target_p)},
                )
            )
            file_checks.append({
                "path": str(target_p),
                "passed": v_rep.status == VerificationStatus.SUCCESS,
                "reason": v_rep.failure_reason,
            })

        failure_reasons: List[str] = []
        evidence: List[str] = []

        if require_changes and not diff_summary.get("has_changes"):
            failure_reasons.append("No workspace changes detected in isolated branch.")

        if diff_summary.get("changed_files"):
            evidence.append(
                f"Git diff files ({len(diff_summary['changed_files'])}): "
                + ", ".join(diff_summary["changed_files"][:8])
            )

        for r in test_results:
            tag = "PASS" if r["passed"] else "FAIL"
            evidence.append(f"Test [{tag} exit={r['returncode']}]: {r['command']}")
            if not r["passed"]:
                failure_reasons.append(f"Test failed ({r['command']}): {r['output'][:220]}")

        for r in build_results:
            tag = "PASS" if r["passed"] else "FAIL"
            evidence.append(f"Build [{tag} exit={r['returncode']}]: {r['command']}")
            if not r["passed"]:
                failure_reasons.append(f"Build failed ({r['command']}): {r['output'][:220]}")

        for fc in file_checks:
            if fc["passed"]:
                evidence.append(f"Verified file exists: {fc['path']}")
            else:
                failure_reasons.append(fc["reason"] or f"Missing expected file: {fc['path']}")

        checks_ran = bool(test_results or build_results or file_checks or diff_summary.get("has_changes"))
        if not checks_ran:
            failure_reasons.append("No verification checks or code diffs ran.")

        passed = checks_ran and not failure_reasons
        return {
            "passed": passed,
            "diff_summary": diff_summary,
            "test_results": test_results,
            "build_results": build_results,
            "file_checks": file_checks,
            "evidence": evidence,
            "failure_reasons": failure_reasons,
        }
