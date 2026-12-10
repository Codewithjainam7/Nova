"""
ADA Mark VII — Centralized Security & ActionGuard Permission Manager.
Classifies every action into AUTO, CONFIRM, or DRY_RUN_THEN_CONFIRM risk tiers,
builds dry-run file manifests before bulk deletes/moves, and manages interactive approvals.
"""

from enum import Enum
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from backend.core.logger import app_logger


class PermissionType(Enum):
    FILE_SYSTEM = "file_system"
    BROWSER = "browser"
    DESKTOP = "desktop"
    NETWORK = "network"


class PermissionStatus(Enum):
    GRANTED = "granted"
    DENIED = "denied"
    PROMPTED = "prompted"


class ActionTier(str, Enum):
    AUTO = "AUTO"
    CONFIRM = "CONFIRM"
    DRY_RUN_THEN_CONFIRM = "DRY_RUN_THEN_CONFIRM"


class PermissionManager:
    """
    Manages permissions, dangerous action checks, and 3-tier ActionGuard confirmations.
    """

    DRY_RUN_INTENTS = {
        "delete_files",
        "delete_file",
        "delete_screenshots",
        "remove_files",
        "clear_files",
        "delete",
        "remove",
        "organize",
        "organize_folder",
        "sort_folder",
        "clean_folder",
    }

    CONFIRM_INTENTS = {
        "send_message",
        "message",
        "send_file",
        "install_software",
        "lock_laptop",
        "lock_pc",
        "lock_screen",
        "sleep",
        "sleep_laptop",
        "sleep_pc",
        "transfer_file",
        "approve_skill",
        "run_command",
    }

    def __init__(self):
        self._permissions: Dict[PermissionType, PermissionStatus] = {
            PermissionType.FILE_SYSTEM: PermissionStatus.PROMPTED,
            PermissionType.BROWSER: PermissionStatus.PROMPTED,
            PermissionType.DESKTOP: PermissionStatus.PROMPTED,
            PermissionType.NETWORK: PermissionStatus.PROMPTED,
        }
        self._lock = threading.Lock()
        self._pending: Dict[str, Dict[str, Any]] = {}
        self.enforce_confirmations: bool = os.getenv("ADA_ACTION_GUARD", "1").strip().lower() in ("1", "true", "yes")

    def request_permission(self, perm_type: PermissionType) -> PermissionStatus:
        """Legacy helper preserved for subsystem checks."""
        current = self._permissions.get(perm_type, PermissionStatus.PROMPTED)
        if current == PermissionStatus.PROMPTED:
            app_logger.info(f"Permission {perm_type.value} requested and granted.")
            self._permissions[perm_type] = PermissionStatus.GRANTED
            return PermissionStatus.GRANTED
        return current

    def has_permission(self, perm_type: PermissionType) -> bool:
        return self._permissions.get(perm_type) == PermissionStatus.GRANTED

    def is_dangerous_action(self, action: str, target: str) -> bool:
        """Heuristics for dangerous actions (e.g. deleting root dir, formatting disk)."""
        dangerous_keywords = [
            "rm -rf /",
            "format",
            "del /s /q c:\\",
            "diskpart",
            "bcdedit",
            "-encodedcommand",
        ]
        combined = f"{action} {target}".lower()
        if any(keyword in combined for keyword in dangerous_keywords):
            app_logger.warning(f"Dangerous action detected: {combined}")
            return True
        return False

    def classify_action(
        self,
        intent: str,
        app: str = "",
        entity: str = "",
        tools: Optional[List[str]] = None,
        description: str = "",
    ) -> ActionTier:
        low_intent = (intent or "").lower().strip()
        low_desc = (description or "").lower()

        if low_intent in self.DRY_RUN_INTENTS:
            return ActionTier.DRY_RUN_THEN_CONFIRM
        if low_intent in self.CONFIRM_INTENTS:
            if low_intent == "run_command":
                try:
                    from backend.desktop.controllers.terminal_controller import validate_readonly_command
                    ok, _ = validate_readonly_command(entity)
                    if ok:
                        return ActionTier.AUTO
                except Exception:
                    pass
            return ActionTier.CONFIRM
        if any(k in low_desc for k in ("delete ", "remove ", "clean out")) and any(
            t in low_desc for t in ("file", "screenshot", "folder")
        ):
            return ActionTier.DRY_RUN_THEN_CONFIRM
        return ActionTier.AUTO

    @staticmethod
    def build_dry_run_preview(intent: str, entity: str) -> Dict[str, Any]:
        """Builds a non-destructive preview manifest before file moves or deletes."""
        try:
            from backend.desktop.controllers.file_explorer_controller import FileExplorerController
            ctrl = FileExplorerController()
            low_intent = (intent or "").lower().strip()
            if low_intent in ("delete_files", "delete_file", "delete_screenshots", "remove_files", "clear_files", "delete", "remove"):
                return ctrl.preview_delete(entity)
            if low_intent in ("organize", "organize_folder", "sort_folder", "clean_folder"):
                return ctrl.preview_organize(entity)
        except Exception as e:
            app_logger.debug(f"[ActionGuard] Dry-run preview note: {e}")
        return {"count": 0, "summary": "Dry-run preview ready."}

    def stage_confirmation(
        self,
        task_dict: Dict[str, Any],
        conversation_id: str,
        tier: ActionTier,
        prompt_text: str,
        preview: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        conf_id = f"conf_{uuid.uuid4().hex[:8]}"
        record = {
            "confirmation_id": conf_id,
            "conversation_id": conversation_id or "default",
            "tier": tier.value,
            "prompt": prompt_text,
            "task": task_dict,
            "preview": preview or {},
            "status": "pending",
            "created_at": time.time(),
        }
        with self._lock:
            self._pending[conf_id] = record
        return record

    def get_pending(self, conversation_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            items = [
                r for r in self._pending.values()
                if r["status"] == "pending"
                and (conversation_id is None or r["conversation_id"] == conversation_id)
            ]
            return sorted(items, key=lambda x: x["created_at"], reverse=True)

    def resolve_confirmation(self, confirmation_id: Optional[str], approved: bool, conversation_id: str = "default") -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = None
            if confirmation_id and confirmation_id in self._pending:
                rec = self._pending[confirmation_id]
            else:
                for cand in sorted(self._pending.values(), key=lambda x: x["created_at"], reverse=True):
                    if cand["status"] == "pending" and cand["conversation_id"] == conversation_id:
                        rec = cand
                        break
            if not rec:
                return None
            rec["status"] = "approved" if approved else "rejected"
            rec["resolved_at"] = time.time()
            return rec


permission_manager = PermissionManager()
