"""Explicit approval staging with pre-check evidence and expected impact details."""

from __future__ import annotations

from typing import Any, Dict, Optional

from backend.agents.coordination.schema import PermissionLevel
from backend.core.permissions import ActionTier, PermissionManager, permission_manager
from backend.database.action_log import ActionAuditLog, action_audit_log


class SecurityApprovalManager:
    """Stages Level 3/4 system requests showing exact command, impact, and prior read-only check."""

    def __init__(
        self,
        perm_mgr: Optional[PermissionManager] = None,
        audit_log: Optional[ActionAuditLog] = None,
    ):
        self.perm_mgr = perm_mgr or permission_manager
        self.audit_log = audit_log or action_audit_log

    def stage_system_approval(
        self,
        mission_id: str,
        task_id: str,
        capability_id: str,
        permission_level: PermissionLevel,
        exact_action: str,
        expected_impact: str,
        readonly_precheck: Optional[str] = None,
        conversation_id: str = "default",
    ) -> Dict[str, Any]:
        tier = (
            ActionTier.DRY_RUN_THEN_CONFIRM
            if permission_level >= PermissionLevel.LEVEL_4_CRITICAL
            else ActionTier.CONFIRM
        )
        preview = {
            "capability_id": capability_id,
            "permission_level": permission_level.name,
            "exact_action": exact_action,
            "expected_impact": expected_impact,
            "readonly_precheck": readonly_precheck or "Read-only inspection required prior to elevation.",
            "unattended_allowed": permission_level < PermissionLevel.LEVEL_4_CRITICAL,
        }
        prompt = (
            f"Approval required ({permission_level.name}): {exact_action}. "
            f"Expected impact: {expected_impact}"
        )
        record = self.perm_mgr.stage_confirmation(
            task_dict={
                "task_id": task_id,
                "mission_id": mission_id,
                "capability_id": capability_id,
                "exact_action": exact_action,
            },
            conversation_id=conversation_id,
            tier=tier,
            prompt_text=prompt,
            preview=preview,
        )
        try:
            self.audit_log.log_action(
                execution_id=mission_id,
                task_id=task_id,
                intent=capability_id,
                app="wesker",
                entity=exact_action[:300],
                risk_tier=tier.value,
                status="awaiting_approval",
                verification_status="PENDING",
                output_summary=prompt[:500],
            )
        except Exception:
            pass
        return record

    def resolve_system_approval(
        self,
        confirmation_id: str,
        approved: bool,
        conversation_id: str = "default",
    ) -> Optional[Dict[str, Any]]:
        return self.perm_mgr.resolve_confirmation(
            confirmation_id=confirmation_id,
            approved=approved,
            conversation_id=conversation_id,
        )
