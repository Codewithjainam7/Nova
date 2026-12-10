"""Antigravity (`agy.EXE`) coding execution adapter with worktree isolation & bounded retry."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from backend.agents.coordination.schema import (
    AgentResultSchema,
    ExternalEngineId,
    MissionRecord,
    MissionStatus,
    VerificationBlock,
)
from backend.agents.coordination.shared_context import SharedMissionStore
from backend.autonomous.git_manager import GitWorkspaceManager
from backend.autonomous.verification_engine import CodeVerificationEngine
from backend.core.logger import app_logger


RunnerFn = Callable[[List[str], str, float], Dict[str, Any]]


def _default_agy_binary() -> Optional[str]:
    found = shutil.which("agy")
    if found:
        return found
    candidate = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.EXE"
    if candidate.exists():
        return str(candidate)
    return None


def _default_cli_runner(argv: List[str], cwd: str, timeout_sec: float) -> Dict[str, Any]:
    cflags = 0x08000000 if os.name == "nt" else 0
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=cwd,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            creationflags=cflags,
        )
        return {
            "returncode": int(proc.returncode),
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }
    except subprocess.TimeoutExpired:
        return {
            "returncode": -1,
            "stdout": "",
            "stderr": f"Antigravity CLI timed out after {timeout_sec}s",
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }
    except Exception as exc:
        return {
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }


class AntigravityAdapter:
    """Delegates bounded software development missions to the local `agy` CLI."""

    def __init__(
        self,
        agy_binary: Optional[str] = None,
        git_manager: Optional[GitWorkspaceManager] = None,
        verifier: Optional[CodeVerificationEngine] = None,
        mission_store: Optional[SharedMissionStore] = None,
        cli_runner: Optional[RunnerFn] = None,
    ):
        self.agy_binary = agy_binary if agy_binary is not None else _default_agy_binary()
        self.git_manager = git_manager or GitWorkspaceManager()
        self.verifier = verifier or CodeVerificationEngine(self.git_manager)
        self.mission_store = mission_store
        self.cli_runner = cli_runner or _default_cli_runner

    def check_availability(self) -> Dict[str, Any]:
        if not self.agy_binary:
            return {"available": False, "binary": None, "version": None}
        if not os.path.exists(self.agy_binary) and self.cli_runner is _default_cli_runner:
            return {"available": False, "binary": self.agy_binary, "version": None}
        res = self.cli_runner([self.agy_binary, "--version"], os.getcwd(), 8.0)
        return {
            "available": res.get("returncode") == 0,
            "binary": self.agy_binary,
            "version": (res.get("stdout") or "").strip() or None,
        }

    def build_cli_args(
        self,
        prompt: str,
        mode: str = "accept-edits",
        effort: Optional[str] = None,
        conversation_id: Optional[str] = None,
        sandbox: bool = True,
        print_timeout: int = 300,
    ) -> List[str]:
        if not self.agy_binary:
            raise FileNotFoundError("Antigravity CLI (`agy`) was not found locally.")
        safe_mode = mode if mode in ("accept-edits", "auto", "plan") else "accept-edits"
        argv = [
            self.agy_binary,
            "--print",
            "--output-format",
            "json",
            "--mode",
            safe_mode,
        ]
        if print_timeout > 0:
            argv.extend(["--print-timeout", f"{int(print_timeout)}s"])
        if sandbox:
            argv.append("--sandbox")
        if effort and effort in ("none", "low", "medium", "high", "xhigh", "max"):
            argv.extend(["--effort", effort])
        if conversation_id:
            argv.extend(["--conversation", conversation_id])
        argv.append(prompt)
        return argv

    @staticmethod
    def _parse_cli_output(stdout: str) -> Dict[str, Any]:
        text = (stdout or "").strip()
        if not text:
            return {"text": "", "conversation_id": None}
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return {
                    "text": str(data.get("result") or data.get("response") or data.get("text") or text),
                    "conversation_id": data.get("conversation_id") or data.get("session_id"),
                    "raw_json": data,
                }
        except Exception:
            pass
        return {"text": text[:2000], "conversation_id": None}

    async def execute_coding_mission(
        self,
        mission: MissionRecord,
        repo_path: str | Path,
        prompt: str,
        branch_name: Optional[str] = None,
        worktrees_root: Optional[str | Path] = None,
        test_commands: Optional[Sequence[str]] = None,
        build_commands: Optional[Sequence[str]] = None,
        expected_files: Optional[Sequence[str]] = None,
        authorize_commit: bool = True,
        authorize_push: bool = False,
        force_push: bool = False,
        remote: bool = False,
        max_retries: int = 1,
        timeout_seconds: float = 180.0,
        mode: str = "accept-edits",
    ) -> AgentResultSchema:
        # Enforce Phase 4 boundary: cloud/remote Antigravity agents are out of initial scope
        if remote:
            return AgentResultSchema(
                mission_id=mission.mission_id,
                agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                status=MissionStatus.BLOCKED.value,
                summary="Remote/cloud Antigravity execution is deferred out of initial scope (local-only Phase 4).",
                verification=VerificationBlock(passed=False, evidence=["Blocked remote-agent execution."]),
                approval_required=False,
            )

        if not self.agy_binary:
            return AgentResultSchema(
                mission_id=mission.mission_id,
                agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                status=MissionStatus.FAILED.value,
                summary="Antigravity CLI (`agy`) binary is not installed or unavailable.",
                verification=VerificationBlock(passed=False, evidence=["Missing agy binary."]),
            )

        # 1. Inspect repo & create isolated branch/worktree (preserving uncommitted changes in main repo)
        repo_check = self.git_manager.inspect_repo(repo_path)
        if not repo_check.get("ok"):
            return AgentResultSchema(
                mission_id=mission.mission_id,
                agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                status=MissionStatus.FAILED.value,
                summary=f"Repository inspection failed: {repo_check.get('error')}",
                verification=VerificationBlock(passed=False, evidence=[str(repo_check.get("error"))]),
            )

        ok_wt, wt_msg, wt_info = self.git_manager.create_isolated_worktree(
            repo_path=repo_path,
            mission_id=mission.mission_id,
            branch_name=branch_name,
            worktrees_root=worktrees_root,
        )
        if not ok_wt or wt_info is None:
            return AgentResultSchema(
                mission_id=mission.mission_id,
                agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                status=MissionStatus.FAILED.value,
                summary=wt_msg,
                verification=VerificationBlock(passed=False, evidence=[wt_msg]),
            )

        actions_performed: List[str] = [wt_msg]
        if self.mission_store:
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.RUNNING,
                actor="antigravity",
                note=wt_msg,
                data={
                    "worktree_path": wt_info.worktree_path,
                    "branch_name": wt_info.branch_name,
                    "uncommitted_preserved": repo_check.get("uncommitted_count", 0),
                },
            )

        # 2. Bounded execution & verification loop with pause/cancel checks
        conversation_id: Optional[str] = None
        last_cli_res: Dict[str, Any] = {}
        last_ver: Dict[str, Any] = {}
        attempts_allowed = max(1, min(int(max_retries) + 1, 3))
        current_prompt = (
            f"Mission {mission.mission_id} Objective: {mission.objective}\n"
            f"Working strictly inside isolated branch `{wt_info.branch_name}`.\n"
            f"Instructions:\n{prompt}\n"
            "Constraints: Preserve unrelated behavior, write focused changes, and do not push directly."
        )

        for attempt in range(1, attempts_allowed + 1):
            if self.mission_store:
                latest = self.mission_store.load(mission.mission_id)
                if latest and latest.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
                    return AgentResultSchema(
                        mission_id=mission.mission_id,
                        agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                        status=latest.status.value,
                        summary=f"Coding mission {latest.status.value} prior to attempt {attempt}.",
                        findings=[{"branch": wt_info.branch_name, "worktree_path": wt_info.worktree_path}],
                        actions_performed=actions_performed,
                        verification=VerificationBlock(passed=False, evidence=[f"Stopped: {latest.status.value}"]),
                    )

            argv = self.build_cli_args(
                prompt=current_prompt,
                mode=mode,
                conversation_id=conversation_id,
                sandbox=True,
                print_timeout=int(timeout_seconds),
            )
            cli_res = self.cli_runner(argv, wt_info.worktree_path, timeout_seconds)
            last_cli_res = cli_res
            parsed = self._parse_cli_output(cli_res.get("stdout", ""))
            if parsed.get("conversation_id"):
                conversation_id = str(parsed["conversation_id"])
            actions_performed.append(
                f"Executed agy --print attempt {attempt}/{attempts_allowed} (exit={cli_res.get('returncode')})"
            )

            # Pause/cancel check after agy turn returns
            if self.mission_store:
                latest = self.mission_store.load(mission.mission_id)
                if latest and latest.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
                    return AgentResultSchema(
                        mission_id=mission.mission_id,
                        agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                        status=latest.status.value,
                        summary=f"Coding mission {latest.status.value} after attempt {attempt}.",
                        findings=[{"branch": wt_info.branch_name, "worktree_path": wt_info.worktree_path}],
                        actions_performed=actions_performed,
                        verification=VerificationBlock(passed=False, evidence=[f"Stopped: {latest.status.value}"]),
                    )

            # 3. Independent verification (NEVER rely solely on agy's self-report)
            ver = await self.verifier.verify_workspace(
                mission_id=mission.mission_id,
                worktree_path=wt_info.worktree_path,
                test_commands=test_commands,
                build_commands=build_commands,
                expected_files=expected_files,
            )
            last_ver = ver
            if ver["passed"]:
                break

            if attempt < attempts_allowed:
                fail_detail = "; ".join(ver.get("failure_reasons") or [cli_res.get("stderr", "CLI error")])
                current_prompt = (
                    f"Previous attempt failed independent verification:\n{fail_detail}\n"
                    "Fix the exact failures without breaking existing behavior."
                )

        if not last_ver.get("passed"):
            fail_notes = last_ver.get("failure_reasons") or ["Independent verification failed."]
            return AgentResultSchema(
                mission_id=mission.mission_id,
                agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                status=MissionStatus.FAILED.value,
                summary=f"Antigravity coding mission failed verification: {'; '.join(fail_notes)}",
                findings=[{
                    "branch": wt_info.branch_name,
                    "worktree_path": wt_info.worktree_path,
                    "repo_uncommitted_preserved": repo_check.get("uncommitted_count", 0),
                    "cli_returncode": last_cli_res.get("returncode"),
                    "verification": last_ver,
                }],
                actions_performed=actions_performed,
                verification=VerificationBlock(
                    passed=False,
                    evidence=list(last_ver.get("evidence") or []) + fail_notes,
                ),
            )

        # 4. Commit cleanly in isolated branch & optionally push ONLY if authorized
        commit_res: Dict[str, Any] = {"committed": False}
        push_res: Dict[str, Any] = {"pushed": False, "reason": "Push not requested."}
        evidence = list(last_ver.get("evidence") or [])

        if authorize_commit:
            commit_res = self.git_manager.commit_worktree(
                wt_info.worktree_path,
                message=f"feat(mission): {mission.objective[:60]} [{mission.mission_id}]",
            )
            if commit_res.get("committed"):
                actions_performed.append(
                    f"Committed changes on '{wt_info.branch_name}' ({commit_res.get('commit_hash')})"
                )
                evidence.append(f"Commit {commit_res.get('commit_hash')} on branch {wt_info.branch_name}")
            elif "Blocked staging" in str(commit_res.get("reason", "")):
                return AgentResultSchema(
                    mission_id=mission.mission_id,
                    agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                    status=MissionStatus.BLOCKED.value,
                    summary=commit_res["reason"],
                    findings=[{"commit": commit_res}],
                    actions_performed=actions_performed,
                    verification=VerificationBlock(passed=False, evidence=[commit_res["reason"]]),
                )

        if authorize_push or force_push:
            push_res = self.git_manager.push_branch(
                wt_info.worktree_path,
                branch_name=wt_info.branch_name,
                authorize_push=authorize_push,
                force=force_push,
            )
            if push_res.get("pushed"):
                actions_performed.append(f"Pushed branch '{wt_info.branch_name}' to origin")
                evidence.append(f"Push succeeded to {push_res.get('remote')}/{wt_info.branch_name}")
            elif force_push:
                return AgentResultSchema(
                    mission_id=mission.mission_id,
                    agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
                    status=MissionStatus.BLOCKED.value,
                    summary=push_res["reason"],
                    findings=[{"push": push_res}],
                    actions_performed=actions_performed,
                    verification=VerificationBlock(passed=False, evidence=[push_res["reason"]]),
                )

        return AgentResultSchema(
            mission_id=mission.mission_id,
            agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
            status=MissionStatus.COMPLETED.value,
            summary=(
                f"Antigravity coding mission verified cleanly on isolated branch `{wt_info.branch_name}`"
                + (f" (commit {commit_res.get('commit_hash')})." if commit_res.get("commit_hash") else ".")
            ),
            findings=[{
                "branch": wt_info.branch_name,
                "worktree_path": wt_info.worktree_path,
                "repo_uncommitted_preserved": repo_check.get("uncommitted_count", 0),
                "commit": commit_res,
                "push": push_res,
                "verification": last_ver,
            }],
            actions_performed=actions_performed,
            verification=VerificationBlock(passed=True, evidence=evidence),
        )
