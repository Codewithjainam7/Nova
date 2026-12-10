"""WESKER — Privileged System Operations Specialist (Phase 1 foundation + policy gates)."""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, List, Optional

from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    ToolScope,
)
from backend.agents.personas import WESKER_PERSONA
from backend.agents.specialists.base import BaseSpecialistAgent
from backend.desktop.controllers.terminal_controller import (
    TerminalWorkspaceController,
    validate_readonly_command,
)


class WESKERSpecialist(BaseSpecialistAgent):
    """System Diagnostics & Security Specialist operating strictly within policy allowlists."""

    agent_id = AgentId.WESKER
    persona = WESKER_PERSONA
    allowed_tools: FrozenSet[ToolScope] = frozenset({
        ToolScope.WINDOWS_READONLY,
        ToolScope.WINDOWS_SERVICE_ALLOWLIST,
        ToolScope.WINDOWS_ELEVATED,
        ToolScope.SECURITY_AUDIT,
    })
    max_permission_level = PermissionLevel.LEVEL_4_CRITICAL

    def __init__(self, terminal_controller: Optional[TerminalWorkspaceController] = None):
        self.terminal_controller = terminal_controller or TerminalWorkspaceController()

    async def execute_task(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        denial = self.validate_task_authority(task)
        if denial:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=denial,
                passed=False,
                evidence=[f"WESKER security policy block: {denial}"],
                permission_level=task.requested_permission_level,
            )

        intent = (task.intent or "system_diagnostics").strip().lower()
        inputs = task.inputs or {}

        # Level 1 read-only PowerShell/tool verification through existing allowlist validator
        if intent == "run_command":
            command = str(inputs.get("command") or "").strip()
            allowed, reason = validate_readonly_command(command)
            if not allowed:
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Blocked unsafe or unapproved shell command: {reason}",
                    findings=[{"command": command, "policy_reason": reason}],
                    passed=False,
                    evidence=[f"Rejected by validate_readonly_command: {reason}"],
                    permission_level=task.requested_permission_level,
                )

            ok = self.terminal_controller.execute("run_command", command)
            output = self.terminal_controller.last_output or ""
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                summary=(
                    f"Read-only diagnostic command '{command}' executed cleanly."
                    if ok
                    else f"Read-only command '{command}' failed."
                ),
                findings=[{"command": command, "output": output}],
                actions_performed=[f"Executed allowlisted read-only command: {command}"],
                passed=ok,
                evidence=[f"Command '{command}' returned output ({len(output)} chars)."] if ok else [output],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if intent in ("system_diagnostics", "health_check", "port_audit", "disk_audit"):
            target_scope = str(inputs.get("scope") or task.description or "memory")
            ok = self.terminal_controller.execute("system_diagnostics", target_scope)
            output = self.terminal_controller.last_output or ""
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                summary=(
                    "WESKER system diagnostics completed."
                    if ok
                    else "WESKER system diagnostics encountered an error."
                ),
                findings=[{"diagnostics": output}],
                actions_performed=[f"Ran TerminalWorkspaceController.system_diagnostics('{target_scope[:60]}')"],
                passed=ok and bool(output),
                evidence=[output[:400]] if output else ["No telemetry output produced."],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if task.requested_permission_level >= PermissionLevel.LEVEL_3_ELEVATED:
            if (context or {}).get("approved_by_user"):
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=(
                        f"User approval recorded for '{task.title}', but elevated Level 3/4 "
                        "system execution adapter is scheduled for Phase 3."
                    ),
                    passed=False,
                    evidence=["Approval verified; Phase 3 elevated executor not yet attached."],
                    approval_required=False,
                    next_action="Execute via Phase 3 controlled WESKER command adapter.",
                    permission_level=task.requested_permission_level,
                )
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.AWAITING_APPROVAL,
                summary=f"Elevated operation '{task.title}' requires explicit user confirmation before execution.",
                passed=False,
                evidence=["Awaiting explicit user confirmation prior to elevated operation."],
                approval_required=True,
                next_action="Await explicit user confirmation and Phase 3 security adapter.",
                permission_level=task.requested_permission_level,
            )

        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.BLOCKED,
            summary=f"System operation '{intent}' is outside Phase 1 allowlisted diagnostics (scheduled for Phase 3).",
            passed=False,
            evidence=[f"Blocked un-allowlisted WESKER intent '{intent}'."],
            permission_level=task.requested_permission_level,
        )
