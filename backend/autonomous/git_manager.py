"""Git workspace safety manager: isolated worktrees, protected-branch locks, and diff capture."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


_PROTECTED_BRANCHES = {"main", "master", "prod", "production", "release"}
_FORBIDDEN_STAGE_FILES = {".env", ".env.local", ".env.production", "session_secret.key", "mobile_pin.json"}


def _run_git(args: List[str], cwd: str | Path, timeout: float = 25.0) -> Tuple[int, str, str]:
    cflags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.run(
        ["git"] + args,
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=cflags,
    )
    return int(proc.returncode), (proc.stdout or "").strip(), (proc.stderr or "").strip()


@dataclass
class WorktreeInfo:
    """Metadata describing an isolated mission git worktree."""

    repo_path: str
    worktree_path: str
    branch_name: str
    base_commit: str
    created_new: bool = True


class GitWorkspaceManager:
    """Manages non-destructive Git inspection, isolated worktrees, and policy-gated commits/pushes."""

    @staticmethod
    def sanitize_branch_name(mission_id: str, custom_branch: Optional[str] = None) -> str:
        raw = (custom_branch or f"nova/mission-{mission_id.lower()}").strip()
        clean = re.sub(r"[^a-zA-Z0-9/_-]+", "-", raw).strip("/-")
        if not clean or clean.lower() in _PROTECTED_BRANCHES:
            clean = f"nova/mission-{re.sub(r'[^a-zA-Z0-9_-]+', '-', mission_id.lower())}"
        if clean.lower() in _PROTECTED_BRANCHES:
            raise ValueError(f"Protected branch '{clean}' cannot be used as autonomous target branch.")
        return clean

    def inspect_repo(self, repo_path: str | Path) -> Dict[str, Any]:
        rp = Path(repo_path).resolve()
        if not rp.exists():
            return {"ok": False, "error": f"Repository path does not exist: {rp}"}

        rc_top, top_out, top_err = _run_git(["rev-parse", "--show-toplevel"], rp)
        if rc_top != 0:
            return {"ok": False, "error": top_err or "Not a Git repository."}

        rc_br, branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], rp)
        rc_sha, head_sha, _ = _run_git(["rev-parse", "--short", "HEAD"], rp)
        rc_st, status_out, _ = _run_git(["status", "--porcelain"], rp)

        dirty_lines = [ln for ln in status_out.splitlines() if ln.strip()]
        return {
            "ok": True,
            "repo_root": top_out,
            "current_branch": branch if rc_br == 0 else "",
            "head_sha": head_sha if rc_sha == 0 else "",
            "has_uncommitted_changes": bool(dirty_lines),
            "uncommitted_count": len(dirty_lines),
            "uncommitted_files": dirty_lines[:30],
        }

    def create_isolated_worktree(
        self,
        repo_path: str | Path,
        mission_id: str,
        branch_name: Optional[str] = None,
        worktrees_root: Optional[str | Path] = None,
    ) -> Tuple[bool, str, Optional[WorktreeInfo]]:
        info = self.inspect_repo(repo_path)
        if not info.get("ok"):
            return False, str(info.get("error", "Invalid Git repository")), None

        repo_root = Path(info["repo_root"]).resolve()
        head_sha = info.get("head_sha") or "HEAD"
        target_branch = self.sanitize_branch_name(mission_id, custom_branch=branch_name)

        wt_base = Path(worktrees_root).resolve() if worktrees_root else (repo_root.parent / ".nova_worktrees")
        wt_base.mkdir(parents=True, exist_ok=True)
        safe_dir_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", mission_id.lower()).strip("_") or "mission"
        wt_path = (wt_base / safe_dir_name).resolve()

        if wt_path.exists():
            # Reuse cleanly when resuming the same mission
            chk_rc, chk_branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], wt_path)
            if chk_rc == 0:
                return True, f"Resumed existing isolated worktree '{wt_path}'.", WorktreeInfo(
                    repo_path=str(repo_root),
                    worktree_path=str(wt_path),
                    branch_name=chk_branch or target_branch,
                    base_commit=head_sha,
                    created_new=False,
                )

        # Create worktree from HEAD so user's uncommitted working tree in repo_root stays untouched
        br_rc, br_out, _ = _run_git(["branch", "--list", target_branch], repo_root)
        if br_rc == 0 and br_out.strip():
            rc_add, out_add, err_add = _run_git(["worktree", "add", str(wt_path), target_branch], repo_root)
        else:
            rc_add, out_add, err_add = _run_git(
                ["worktree", "add", "-b", target_branch, str(wt_path), "HEAD"],
                repo_root,
            )

        if rc_add != 0:
            return False, f"Failed creating isolated worktree: {err_add or out_add}", None

        return True, f"Created isolated worktree '{wt_path}' on branch '{target_branch}'.", WorktreeInfo(
            repo_path=str(repo_root),
            worktree_path=str(wt_path),
            branch_name=target_branch,
            base_commit=head_sha,
            created_new=True,
        )

    def get_diff_summary(self, worktree_path: str | Path) -> Dict[str, Any]:
        wt = Path(worktree_path).resolve()
        rc_st, st_out, _ = _run_git(["status", "--porcelain"], wt)
        rc_stat, stat_out, _ = _run_git(["diff", "--stat"], wt)
        rc_names, names_out, _ = _run_git(["diff", "--name-only"], wt)
        rc_head_names, _, _ = _run_git(["diff", "--cached", "--name-only"], wt)

        changed_files: List[str] = []
        for ln in st_out.splitlines():
            if ln.strip():
                changed_files.append(ln[3:].strip())
        for fn in names_out.splitlines():
            fn_clean = fn.strip()
            if fn_clean and fn_clean not in changed_files:
                changed_files.append(fn_clean)

        return {
            "status_ok": rc_st == 0,
            "porcelain": st_out.splitlines(),
            "diff_stat": stat_out,
            "changed_files": changed_files,
            "has_changes": bool(changed_files),
        }

    def commit_worktree(
        self,
        worktree_path: str | Path,
        message: str,
    ) -> Dict[str, Any]:
        wt = Path(worktree_path).resolve()
        rc_br, branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], wt)
        if branch.lower() in _PROTECTED_BRANCHES:
            return {
                "committed": False,
                "reason": f"Autonomous commit blocked on protected branch '{branch}'.",
            }

        diff = self.get_diff_summary(wt)
        if not diff["has_changes"]:
            rc_sha, sha, _ = _run_git(["rev-parse", "--short", "HEAD"], wt)
            return {
                "committed": False,
                "commit_hash": sha if rc_sha == 0 else "",
                "branch": branch,
                "reason": "No working-tree changes to commit.",
            }

        # Refuse staging sensitive credential files
        for item in diff["changed_files"]:
            fname = os.path.basename(item).lower()
            if fname in _FORBIDDEN_STAGE_FILES or fname.startswith(".env"):
                return {
                    "committed": False,
                    "reason": f"Blocked staging potential credential file '{item}'.",
                }

        rc_add, _, err_add = _run_git(["add", "-A"], wt)
        if rc_add != 0:
            return {"committed": False, "reason": f"git add failed: {err_add}"}

        rc_cm, out_cm, err_cm = _run_git(["commit", "-m", message], wt)
        if rc_cm != 0:
            return {"committed": False, "reason": f"git commit failed: {err_cm or out_cm}"}

        rc_sha, sha, _ = _run_git(["rev-parse", "--short", "HEAD"], wt)
        return {
            "committed": True,
            "branch": branch,
            "commit_hash": sha if rc_sha == 0 else "",
            "files": diff["changed_files"],
        }

    def push_branch(
        self,
        worktree_path: str | Path,
        branch_name: str,
        remote: str = "origin",
        authorize_push: bool = False,
        force: bool = False,
    ) -> Dict[str, Any]:
        if force:
            return {"pushed": False, "reason": "Force push is forbidden by autonomous Git safety policy."}
        if not authorize_push:
            return {"pushed": False, "reason": "Push skipped: mission policy did not authorize remote push."}
        if (branch_name or "").strip().lower() in _PROTECTED_BRANCHES:
            return {"pushed": False, "reason": f"Protected branch '{branch_name}' push denied."}

        wt = Path(worktree_path).resolve()
        rc_br, current_branch, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], wt)
        if rc_br != 0 or current_branch != branch_name:
            return {
                "pushed": False,
                "reason": f"Branch mismatch: checked out '{current_branch}' != assigned '{branch_name}'.",
            }

        rc_p, out_p, err_p = _run_git(["push", "-u", remote, branch_name], wt, timeout=30.0)
        return {
            "pushed": rc_p == 0,
            "remote": remote,
            "branch": branch_name,
            "output": (out_p or err_p)[:1000],
            "reason": "Push succeeded." if rc_p == 0 else f"git push failed: {err_p or out_p}",
        }

    def remove_worktree(self, repo_path: str | Path, worktree_path: str | Path, force: bool = False) -> bool:
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(str(Path(worktree_path).resolve()))
        rc, _, _ = _run_git(args, Path(repo_path).resolve())
        return rc == 0
