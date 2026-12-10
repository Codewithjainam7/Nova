"""Delegation coordinator enforcing authority, communication policy, and schema validation."""

from __future__ import annotations

from typing import Any, Dict, Optional

from backend.agents.coordination.agent_registry import ThreeAgentRegistry
from backend.agents.coordination.schema import (
    AgentResultSchema,
    ApprovalRequestRecord,
    CommunicationMatrix,
    DelegationTask,
    MissionRecord,
    MissionStatus,
    PermissionLevel,
    VerificationBlock,
    parse_untrusted_agent_result,
)
from backend.agents.coordination.shared_context import SharedMissionStore
from backend.core.logger import app_logger


class AuthorityViolationError(PermissionError):
    """Raised when communication, tool scope, or privilege policy forbids an operation."""


class DelegationCoordinator:
    """Routes validated delegation tasks from ADA to registered specialists."""

    def __init__(
        self,
        registry: ThreeAgentRegistry,
        mission_store: SharedMissionStore,
    ):
        self.registry = registry
        self.mission_store = mission_store
        self._specialists: Dict[str, Any] = {}

    def register_specialist(self, agent_id: str, specialist: Any):
        self._specialists[agent_id.strip().lower()] = specialist

    def get_specialist(self, agent_id: str) -> Optional[Any]:
        return self._specialists.get((agent_id or "").strip().lower())

    @staticmethod
    def _has_user_approval(mission: MissionRecord, task_id: str) -> bool:
        return any(
            appr.task_id == task_id and appr.status == "approved"
            for appr in mission.approval_requests
        )

    @staticmethod
    def _has_user_rejection(mission: MissionRecord, task_id: str) -> bool:
        return any(
            appr.task_id == task_id and appr.status == "rejected"
            for appr in mission.approval_requests
        )

    def validate_delegation(
        self,
        sender: str,
        task: DelegationTask,
        via_ada_coordination: bool = False,
    ) -> None:
        target_id = task.target_agent.value
        allowed_ch, ch_reason = CommunicationMatrix.check_channel(
            sender=sender,
            recipient=target_id,
            via_ada_coordination=via_ada_coordination,
        )
        if not allowed_ch:
            raise AuthorityViolationError(ch_reason)

        tools_ok, tool_reason = self.registry.can_use_tools(target_id, task.required_tools)
        if not tools_ok:
            raise AuthorityViolationError(tool_reason or "Tool scope denied.")

        lvl_ok, lvl_reason = self.registry.check_permission_ceiling(
            target_id, task.requested_permission_level
        )
        if not lvl_ok:
            raise AuthorityViolationError(lvl_reason)

    async def dispatch_task(
        self,
        mission: MissionRecord,
        task: DelegationTask,
        sender: str = "ada",
        via_ada_coordination: bool = False,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        target_id = task.target_agent.value

        # 1. Authority & Least-Privilege checks
        try:
            self.validate_delegation(
                sender=sender,
                task=task,
                via_ada_coordination=via_ada_coordination,
            )
        except AuthorityViolationError as err:
            denied = AgentResultSchema(
                mission_id=mission.mission_id,
                task_id=task.task_id,
                agent=target_id.upper(),
                status=MissionStatus.BLOCKED.value,
                summary=str(err),
                verification=VerificationBlock(passed=False, evidence=[f"Policy blocked: {err}"]),
                approval_required=False,
                permission_level=task.requested_permission_level,
            )
            self.mission_store.record_specialist_report(mission, denied)
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.BLOCKED,
                actor="ada",
                note=str(err),
                risk_tier="CONFIRM",
            )
            return denied

        # 2. Check rejected/pending human approval requirements
        if self._has_user_rejection(mission, task.task_id):
            rejected = AgentResultSchema(
                mission_id=mission.mission_id,
                task_id=task.task_id,
                agent=target_id.upper(),
                status=MissionStatus.BLOCKED.value,
                summary="Execution halted: user rejected elevated approval request.",
                verification=VerificationBlock(passed=False, evidence=["Approval rejected by user."]),
                approval_required=False,
                permission_level=task.requested_permission_level,
            )
            self.mission_store.record_specialist_report(mission, rejected)
            return rejected

        is_unattended = bool((context or {}).get("unattended", (task.inputs or {}).get("unattended", False)))
        if is_unattended and task.requested_permission_level >= PermissionLevel.LEVEL_4_CRITICAL:
            blocked_unattended = AgentResultSchema(
                mission_id=mission.mission_id,
                task_id=task.task_id,
                agent=target_id.upper(),
                status=MissionStatus.BLOCKED.value,
                summary="Blocked: Level 4 critical/destructive operations are forbidden during unattended execution.",
                verification=VerificationBlock(passed=False, evidence=["Unattended Level 4 critical guard triggered."]),
                approval_required=False,
                permission_level=task.requested_permission_level,
            )
            self.mission_store.record_specialist_report(mission, blocked_unattended)
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.BLOCKED,
                actor="ada",
                note=blocked_unattended.summary,
                risk_tier="CONFIRM",
            )
            return blocked_unattended

        if (
            self.registry.requires_human_approval(target_id, task.requested_permission_level)
            and not self._has_user_approval(mission, task.task_id)
        ):
            inputs = task.inputs or {}
            exact_action = str(
                inputs.get("service") or inputs.get("command") or inputs.get("target") or inputs.get("path") or task.description
            ).strip()
            expected_impact = f"Agent {target_id.upper()} requests {task.requested_permission_level.name} access."
            readonly_precheck = None

            if target_id == "wesker":
                try:
                    from backend.security.capability_registry import capability_registry
                    from backend.agents.specialists.wesker import WESKERSpecialist
                    cap_id = str(inputs.get("capability_id") or "").strip().lower()
                    cap = capability_registry.get(cap_id) if cap_id else capability_registry.find_by_intent(task.intent)
                    if cap:
                        expected_impact = cap.expected_impact
                    readonly_precheck = WESKERSpecialist._build_readonly_precheck()
                except Exception:
                    pass

            existing_pending = next(
                (a for a in mission.approval_requests if a.task_id == task.task_id and a.status == "pending"),
                None,
            )
            if not existing_pending:
                appr = ApprovalRequestRecord(
                    mission_id=mission.mission_id,
                    task_id=task.task_id,
                    requested_by_agent=target_id,
                    permission_level=task.requested_permission_level,
                    action_description=exact_action,
                    expected_impact=expected_impact,
                )
                self.mission_store.stage_approval_request(mission, appr)

            evidence_list = ["Awaiting human approval gate."]
            if readonly_precheck:
                evidence_list.insert(0, f"Read-only pre-check: {readonly_precheck}")

            pending_res = AgentResultSchema(
                mission_id=mission.mission_id,
                task_id=task.task_id,
                agent=target_id.upper(),
                status=MissionStatus.AWAITING_APPROVAL.value,
                summary=f"Paused for explicit user approval ({task.requested_permission_level.name}). Action: {exact_action}. Impact: {expected_impact}",
                findings=[{
                    "exact_action": exact_action,
                    "expected_impact": expected_impact,
                    "readonly_precheck": readonly_precheck,
                }],
                verification=VerificationBlock(passed=False, evidence=evidence_list),
                approval_required=True,
                next_action="Approve or reject the pending elevated request via ADA.",
                permission_level=task.requested_permission_level,
            )
            self.mission_store.record_specialist_report(mission, pending_res)
            return pending_res

        # 3. Route through existing AgentRouter & check availability
        try:
            routing = self.registry.route_for_task(task)
            app_logger.debug(
                f"[DelegationCoordinator] Routed {task.task_id} -> {routing.agent_id} ({routing.reason})"
            )
        except Exception as route_err:
            err_res = AgentResultSchema(
                mission_id=mission.mission_id,
                task_id=task.task_id,
                agent=target_id.upper(),
                status=MissionStatus.FAILED.value,
                summary=f"Routing failed: {route_err}",
                verification=VerificationBlock(passed=False, evidence=[str(route_err)]),
                permission_level=task.requested_permission_level,
            )
            self.mission_store.record_specialist_report(mission, err_res)
            return err_res

        specialist = self.get_specialist(target_id)
        if specialist is None:
            missing_res = AgentResultSchema(
                mission_id=mission.mission_id,
                task_id=task.task_id,
                agent=target_id.upper(),
                status=MissionStatus.FAILED.value,
                summary=f"No specialist executor registered for '{target_id}'.",
                verification=VerificationBlock(passed=False, evidence=["Specialist adapter not registered."]),
                permission_level=task.requested_permission_level,
            )
            self.mission_store.record_specialist_report(mission, missing_res)
            return missing_res

        # 4. Execute with bounded retries & treat raw specialist return as untrusted input
        last_error = ""
        attempts_allowed = max(1, min(task.max_retries + 1, 3))
        self.registry.availability.mark_busy(target_id)
        try:
            for attempt in range(1, attempts_allowed + 1):
                try:
                    raw_output = await specialist.execute_task(
                        task,
                        context={
                            "mission": mission.model_dump(mode="json"),
                            "workspace": mission.workspace,
                            "constraints": mission.constraints,
                            "approved_by_user": self._has_user_approval(mission, task.task_id),
                            **(context or {}),
                        },
                    )
                    validated = parse_untrusted_agent_result(
                        raw_output,
                        expected_agent=target_id,
                        expected_mission_id=mission.mission_id,
                    )
                    ok_ret, ret_reason = CommunicationMatrix.check_channel(
                        sender=target_id,
                        recipient="ada",
                        is_structured_report=True,
                    )
                    if not ok_ret:
                        raise AuthorityViolationError(ret_reason)

                    validated.task_id = task.task_id
                    self.mission_store.record_specialist_report(mission, validated)
                    self.mission_store.add_checkpoint(
                        mission,
                        status=MissionStatus(validated.status)
                        if validated.status in {s.value for s in MissionStatus}
                        else MissionStatus.RUNNING,
                        actor=target_id,
                        note=f"Attempt {attempt}: {validated.summary}",
                        data={"task_id": task.task_id, "verification_passed": validated.verification.passed},
                    )
                    return validated
                except Exception as exc:
                    last_error = str(exc)
                    app_logger.warning(
                        f"[DelegationCoordinator] {target_id} attempt {attempt}/{attempts_allowed} error: {exc}"
                    )
        finally:
            self.registry.availability.mark_available(target_id)

        failed = AgentResultSchema(
            mission_id=mission.mission_id,
            task_id=task.task_id,
            agent=target_id.upper(),
            status=MissionStatus.FAILED.value,
            summary=f"Task failed after {attempts_allowed} attempt(s): {last_error}",
            verification=VerificationBlock(passed=False, evidence=[f"Execution failure: {last_error}"]),
            permission_level=task.requested_permission_level,
        )
        self.mission_store.record_specialist_report(mission, failed)
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.FAILED,
            actor="ada",
            note=failed.summary,
        )
        return failed
