"""ADA — Chief AI Orchestrator tying missions, routing, delegation, and verification together."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from backend.agents.coordination.agent_registry import ThreeAgentRegistry
from backend.agents.coordination.delegation import DelegationCoordinator
from backend.agents.coordination.mission_reports import MissionReportBuilder
from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    CommunicationMatrix,
    DelegationTask,
    ExternalEngineId,
    MissionRecord,
    MissionStatus,
    PermissionLevel,
    ToolScope,
    VerificationBlock,
)
from backend.agents.coordination.shared_context import SharedMissionStore
from backend.agents.personas import ADA_PERSONA
from backend.agents.specialists.leon import LEONSpecialist
from backend.agents.specialists.wesker import WESKERSpecialist
from backend.core.logger import app_logger


class ADAOrchestrator:
    """Chief AI Orchestrator and sole default user-facing agent in NOVA."""

    agent_id = AgentId.ADA
    persona = ADA_PERSONA

    def __init__(
        self,
        registry: Optional[ThreeAgentRegistry] = None,
        mission_store: Optional[SharedMissionStore] = None,
        leon: Optional[LEONSpecialist] = None,
        wesker: Optional[WESKERSpecialist] = None,
    ):
        self.registry = registry or ThreeAgentRegistry()
        self.mission_store = mission_store or SharedMissionStore()
        self.coordinator = DelegationCoordinator(
            registry=self.registry,
            mission_store=self.mission_store,
        )
        self.leon = leon or LEONSpecialist()
        self.wesker = wesker or WESKERSpecialist()
        self.coordinator.register_specialist(AgentId.LEON.value, self.leon)
        self.coordinator.register_specialist(AgentId.WESKER.value, self.wesker)

    def create_mission(
        self,
        objective: str,
        scope: str = "local",
        acceptance_criteria: Optional[List[str]] = None,
        constraints: Optional[List[str]] = None,
        workspace: str = "",
        priority: str = "normal",
        deadline: Optional[str] = None,
        created_by: str = "user",
    ) -> MissionRecord:
        allowed, reason = CommunicationMatrix.check_channel(created_by, AgentId.ADA.value)
        if not allowed:
            raise PermissionError(reason)

        mission = MissionRecord(
            created_by=created_by,
            objective=objective.strip(),
            scope=scope,
            acceptance_criteria=list(acceptance_criteria or ["At least one verified specialist or orchestrator check."]),
            constraints=list(constraints or ["Least-privilege execution", "Preserve uncommitted user changes"]),
            workspace=workspace or os.getcwd(),
            priority=priority,
            deadline=deadline,
            status=MissionStatus.ASSIGNED,
        )
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.ASSIGNED,
            actor="ada",
            note=f"Mission created from {created_by}: {mission.objective[:140]}",
        )
        return mission

    def plan_mission(
        self,
        mission_id: str,
        tasks: Optional[List[DelegationTask]] = None,
    ) -> MissionRecord:
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")

        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.PLANNING,
            actor="ada",
            note="Planning specialist delegation and acceptance verification.",
        )

        planned_tasks = list(tasks) if tasks is not None else self._decompose_objective(mission)
        mission.tasks = planned_tasks

        agents = [AgentId.ADA.value]
        deps: Dict[str, List[str]] = {}
        perm_reqs: List[str] = []
        for t in planned_tasks:
            if t.target_agent.value not in agents:
                agents.append(t.target_agent.value)
            deps[t.task_id] = list(t.dependencies)
            if t.requested_permission_level >= PermissionLevel.LEVEL_3_ELEVATED:
                perm_reqs.append(f"{t.task_id}:{t.requested_permission_level.name}")

        mission.assigned_agents = agents
        mission.dependencies = deps
        mission.permission_requirements = perm_reqs
        self.mission_store.save(mission)
        return mission

    def _decompose_objective(self, mission: MissionRecord) -> List[DelegationTask]:
        """Deterministically routes an objective across WESKER / LEON until compound planner binds."""
        low = mission.objective.lower()
        tasks: List[DelegationTask] = []

        needs_sys = any(k in low for k in (
            "diagnostic", "process", "port", "disk", "storage", "cpu", "ram",
            "gpu", "service", "powershell", "cmd", "secret", "health", "git status",
            "startup", "dev env", "python --version", "node --version", "restart nova",
        ))
        needs_ops = any(k in low for k in (
            "research", "compare", "document", "report", "project", "organize",
            "plan", "summarize", "browser", "analyze", "investigate", "traceback", "error", "milestone",
        ))

        if needs_sys:
            if "secret" in low:
                sys_intent = "secret_scan"
                sys_tools = [ToolScope.SECURITY_AUDIT]
            elif "startup" in low:
                sys_intent = "startup_audit"
                sys_tools = [ToolScope.SECURITY_AUDIT]
            elif "port" in low:
                sys_intent = "port_audit"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            elif "process" in low:
                sys_intent = "process_audit"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            elif "dev env" in low or "python --version" in low or "node --version" in low:
                sys_intent = "dev_env_audit"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            elif "restart nova" in low:
                sys_intent = "restart_nova_service"
                sys_tools = [ToolScope.WINDOWS_SERVICE_ALLOWLIST]
            elif "powershell" in low or "cmd" in low or "git status" in low:
                sys_intent = "run_command"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            else:
                sys_intent = "system_diagnostics"
                sys_tools = [ToolScope.WINDOWS_READONLY]

            sys_inputs = {"scope": mission.objective, "workspace": mission.workspace}
            if sys_intent == "run_command" and "git status" in low:
                sys_inputs["command"] = "git status"

            tasks.append(
                DelegationTask(
                    mission_id=mission.mission_id,
                    title=f"WESKER {sys_intent.replace('_', ' ')}",
                    description=mission.objective,
                    target_agent=AgentId.WESKER,
                    intent=sys_intent,
                    required_tools=sys_tools,
                    requested_permission_level=(
                        PermissionLevel.LEVEL_2_ROUTINE
                        if sys_intent == "restart_nova_service"
                        else PermissionLevel.LEVEL_1_READ_ONLY
                    ),
                    inputs=sys_inputs,
                    acceptance_criteria=["Diagnostics output and verification captured."],
                )
            )

        if needs_ops or not tasks:
            dep_ids = [tasks[0].task_id] if tasks else []
            if "compare" in low:
                intent = "compare_options"
                tools = [ToolScope.RESEARCH]
            elif any(k in low for k in ("research", "search online", "look up")):
                intent = "research"
                tools = [ToolScope.RESEARCH]
            elif "organize" in low:
                intent = "organize_files"
                tools = [ToolScope.FILES_SCOPED]
            elif "browser" in low or "http://" in low or "https://" in low:
                intent = "browser_workflow"
                tools = [ToolScope.BROWSER]
            elif any(k in low for k in ("traceback", "investigate error", "debug log")):
                intent = "investigate_error"
                tools = [ToolScope.PROJECT_TRACKING]
            elif any(k in low for k in ("draft report", "write report", "prepare document", "prepare report")):
                intent = "docs_drafting"
                tools = [ToolScope.DOCS_DRAFTING]
            else:
                intent = "project_tracking"
                tools = [ToolScope.PROJECT_TRACKING]

            tasks.append(
                DelegationTask(
                    mission_id=mission.mission_id,
                    title=f"LEON {intent.replace('_', ' ')}",
                    description=mission.objective,
                    target_agent=AgentId.LEON,
                    intent=intent,
                    required_tools=tools,
                    requested_permission_level=(
                        PermissionLevel.LEVEL_2_ROUTINE if intent == "organize_files" else PermissionLevel.LEVEL_1_READ_ONLY
                    ),
                    dependencies=dep_ids,
                    inputs={"workspace": mission.workspace, "query": mission.objective},
                    acceptance_criteria=["Structured operational findings compiled with evidence."],
                )
            )

        return tasks

    async def delegate_to_specialist(
        self,
        mission_id: str,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")
        return await self.coordinator.dispatch_task(
            mission=mission,
            task=task,
            sender="ada",
            context=context,
        )

    async def coordinate_specialist_handoff(
        self,
        mission_id: str,
        requesting_agent: str,
        task: DelegationTask,
    ) -> AgentResultSchema:
        """Mediates LEON <-> WESKER requests strictly through ADA coordination (Section 4)."""
        allowed, reason = CommunicationMatrix.check_channel(
            sender=requesting_agent,
            recipient=task.target_agent.value,
            via_ada_coordination=True,
        )
        if not allowed:
            raise PermissionError(reason)
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.RUNNING,
            actor="ada",
            note=f"ADA coordinated handoff from {requesting_agent.upper()} -> {task.target_agent.value.upper()}: {task.title}",
        )
        return await self.coordinator.dispatch_task(
            mission=mission,
            task=task,
            sender="ada",
            via_ada_coordination=True,
        )

    async def run_mission(self, mission_id: str) -> MissionRecord:
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")

        if mission.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
            return mission

        if not mission.tasks:
            mission = self.plan_mission(mission_id)

        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.RUNNING,
            actor="ada",
            note=f"Executing {len(mission.tasks)} planned task(s).",
        )

        completed_task_ids = {
            t.task_id for t in mission.tasks if t.status == MissionStatus.COMPLETED
        }

        for idx, task in enumerate(mission.tasks):
            latest = self.mission_store.load(mission_id)
            if latest and latest.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
                return latest

            if task.task_id in completed_task_ids:
                continue

            if any(dep not in completed_task_ids for dep in task.dependencies):
                task.status = MissionStatus.BLOCKED
                mission.error = f"Task '{task.task_id}' blocked by incomplete dependencies: {task.dependencies}"
                self.mission_store.add_checkpoint(
                    mission,
                    status=MissionStatus.BLOCKED,
                    actor="ada",
                    note=mission.error,
                )
                break

            result = await self.coordinator.dispatch_task(mission, task, sender="ada")
            mission = self.mission_store.load(mission_id) or mission
            mission.tasks[idx].status = MissionStatus(result.status)

            if result.status == MissionStatus.AWAITING_APPROVAL.value:
                self.mission_store.save(mission)
                mission.final_report = MissionReportBuilder.build_final_report(mission)
                self.mission_store.save(mission)
                return mission

            if result.status in (MissionStatus.FAILED.value, MissionStatus.BLOCKED.value):
                mission.error = result.summary
                self.mission_store.add_checkpoint(
                    mission,
                    status=MissionStatus(result.status),
                    actor="ada",
                    note=f"Stopped at task '{task.task_id}': {result.summary}",
                )
                mission.final_report = MissionReportBuilder.build_final_report(mission)
                self.mission_store.save(mission)
                return mission

            if result.status == MissionStatus.COMPLETED.value and result.verification.passed:
                completed_task_ids.add(task.task_id)

        # Independent verification gate (Section 7): never mark COMPLETED unless evidence checks pass
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.VERIFYING,
            actor="ada",
            note="Running ADA independent verification gate across acceptance criteria.",
        )
        ver_check = MissionReportBuilder.verify_acceptance_criteria(mission)
        if ver_check["passed"]:
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.COMPLETED,
                actor="ada",
                note=f"Mission verified with {ver_check['evidence_count']} evidence record(s).",
            )
        else:
            mission.error = "Independent verification did not satisfy all acceptance criteria."
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.BLOCKED,
                actor="ada",
                note=mission.error,
            )

        mission.final_report = MissionReportBuilder.build_final_report(mission)
        self.mission_store.save(mission)
        return mission

    def record_external_engine_intent(
        self,
        mission_id: str,
        repository: str,
        summary: str,
    ) -> MissionRecord:
        """Marks an Antigravity coding mission plan entry (Phase 4 execution adapter)."""
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")
        report = AgentResultSchema(
            mission_id=mission_id,
            agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
            status=MissionStatus.BLOCKED.value,
            summary=f"Planned Antigravity coding target ({repository}): {summary}",
            verification=VerificationBlock(
                passed=False,
                evidence=["Phase 4 AntigravityAdapter execution required before marking completed."],
            ),
            approval_required=False,
            next_action="Execute via Phase 4 isolated git worktree + agy adapter.",
        )
        self.mission_store.record_specialist_report(mission, report)
        return mission

    def pause_mission(self, mission_id: str, reason: str = "Paused by user") -> Optional[MissionRecord]:
        return self.mission_store.pause_mission(mission_id, reason=reason)

    def cancel_mission(self, mission_id: str, reason: str = "Cancelled by user") -> Optional[MissionRecord]:
        return self.mission_store.cancel_mission(mission_id, reason=reason)

    async def resume_mission(self, mission_id: str) -> Optional[MissionRecord]:
        resumed = self.mission_store.resume_mission(mission_id)
        if not resumed or resumed.status == MissionStatus.CANCELLED:
            return resumed
        return await self.run_mission(mission_id)

    async def resolve_approval(
        self,
        mission_id: str,
        approval_id: str,
        approved: bool,
        resolved_by: str = "user",
    ) -> Optional[MissionRecord]:
        updated = self.mission_store.resolve_approval(
            mission_id=mission_id,
            approval_id=approval_id,
            approved=approved,
            resolved_by=resolved_by,
        )
        if not updated:
            return None
        if approved:
            return await self.run_mission(mission_id)
        updated.final_report = MissionReportBuilder.build_final_report(updated)
        self.mission_store.save(updated)
        return updated

    @staticmethod
    def format_user_summary(mission: MissionRecord) -> str:
        """Synthesizes ADA's user-facing summary from verified mission evidence."""
        report = mission.final_report or MissionReportBuilder.build_final_report(mission)
        lines = [
            f"Mission {mission.mission_id} ({mission.status.value.upper()} — {report.get('completion_tier', 'none')}):",
            f"Objective: {mission.objective}",
        ]
        ev = report.get("verified_evidence") or []
        if ev:
            lines.append("Verified evidence:")
            for item in ev[:5]:
                lines.append(f"- {item}")
        unverified = report.get("unverified_items") or []
        if unverified:
            lines.append("Unverified / pending:")
            for item in unverified[:5]:
                lines.append(f"- {item}")
        risks = report.get("remaining_risks") or []
        if risks:
            lines.append("Risks / blockers:")
            for r in risks[:5]:
                lines.append(f"- {r}")
        return "\n".join(lines)
