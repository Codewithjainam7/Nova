"""Base specialist contract enforcing persona isolation, tool scope, and schema output."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, FrozenSet, List, Optional

from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    ToolScope,
    VerificationBlock,
)
from backend.agents.personas import PersonaProfile


_SELF_ESCALATION_KEYWORDS = (
    "modify_policy",
    "change_policy",
    "disable_security",
    "bypass_approval",
    "grant_permission",
    "elevate_self",
)


class BaseSpecialistAgent(ABC):
    """Shared execution base for specialist personas under ADA's supervision."""

    agent_id: AgentId
    persona: PersonaProfile
    allowed_tools: FrozenSet[ToolScope]
    max_permission_level: PermissionLevel

    def validate_task_authority(self, task: DelegationTask) -> Optional[str]:
        intent_low = (task.intent or "").strip().lower()
        desc_low = (task.description or "").strip().lower()
        if any(k in intent_low or k in desc_low for k in _SELF_ESCALATION_KEYWORDS):
            return (
                f"Security policy prohibits {self.agent_id.value.upper()} from altering "
                "policy, elevating its own privileges, or bypassing approvals."
            )

        if task.requested_permission_level > self.max_permission_level:
            return (
                f"Requested permission level {task.requested_permission_level.name} exceeds "
                f"{self.agent_id.value.upper()} limit {self.max_permission_level.name}."
            )

        for scope in task.required_tools:
            if scope not in self.allowed_tools:
                return (
                    f"Tool scope '{scope.value}' is outside {self.agent_id.value.upper()}'s "
                    "assigned capabilities."
                )
        return None

    def build_result(
        self,
        mission_id: str,
        status: MissionStatus,
        summary: str,
        findings: Optional[List[Any]] = None,
        actions_performed: Optional[List[Any]] = None,
        passed: bool = False,
        evidence: Optional[List[str]] = None,
        approval_required: bool = False,
        next_action: Optional[str] = None,
        task_id: Optional[str] = None,
        permission_level: PermissionLevel = PermissionLevel.LEVEL_1_READ_ONLY,
    ) -> AgentResultSchema:
        return AgentResultSchema(
            mission_id=mission_id,
            task_id=task_id,
            agent=self.agent_id.value.upper(),
            status=status.value,
            summary=summary,
            findings=findings or [],
            actions_performed=actions_performed or [],
            verification=VerificationBlock(passed=passed, evidence=evidence or []),
            approval_required=approval_required,
            next_action=next_action,
            permission_level=permission_level,
        )

    @abstractmethod
    async def execute_task(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        """Executes an authorized task and returns a strict schema report."""
