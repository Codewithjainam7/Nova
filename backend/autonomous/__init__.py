"""NOVA Phase 4 Autonomous Development package (Antigravity CLI + Git worktree verification)."""

from backend.autonomous.antigravity_adapter import AntigravityAdapter
from backend.autonomous.git_manager import GitWorkspaceManager, WorktreeInfo
from backend.autonomous.verification_engine import CodeVerificationEngine

__all__ = [
    "AntigravityAdapter",
    "CodeVerificationEngine",
    "GitWorkspaceManager",
    "WorktreeInfo",
]
