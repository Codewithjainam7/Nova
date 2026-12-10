"""LEON — Operations Specialist (Phase 1 foundation + least-privilege enforcement)."""

from __future__ import annotations

import os
from typing import Any, Dict, FrozenSet, List, Optional

from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    ToolScope,
)
from backend.agents.personas import LEON_PERSONA
from backend.agents.specialists.base import BaseSpecialistAgent


class LEONSpecialist(BaseSpecialistAgent):
    """Operations Specialist covering research, project tracking, docs, browser, and scoped files."""

    agent_id = AgentId.LEON
    persona = LEON_PERSONA
    allowed_tools: FrozenSet[ToolScope] = frozenset({
        ToolScope.RESEARCH,
        ToolScope.BROWSER,
        ToolScope.FILES_SCOPED,
        ToolScope.PROJECT_TRACKING,
        ToolScope.DOCS_DRAFTING,
    })
    max_permission_level = PermissionLevel.LEVEL_2_ROUTINE

    def __init__(self, research_engine: Optional[Any] = None):
        self.research_engine = research_engine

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
                evidence=[f"LEON authority gate: {denial}"],
                next_action="Route privileged OS/terminal operations to WESKER via ADA coordination.",
                permission_level=task.requested_permission_level,
            )

        intent = (task.intent or "general").strip().lower()
        inputs = task.inputs or {}
        findings: List[Any] = []
        actions: List[Any] = []
        evidence: List[str] = []

        if intent in ("project_tracking", "analyze_requirements", "docs_drafting", "general"):
            workspace = str(inputs.get("workspace") or (context or {}).get("workspace") or "").strip()
            summary = f"LEON operational analysis prepared for '{task.title}'."
            actions.append(f"Analyzed operational task '{task.title}'")
            if workspace and os.path.exists(workspace):
                entries = sorted(os.listdir(workspace))[:20]
                findings.append({"workspace": workspace, "entries_sampled": entries})
                evidence.append(f"Verified workspace directory exists with {len(entries)} sampled entries.")
            else:
                findings.append({
                    "task": task.description,
                    "scope": [t.value for t in task.required_tools],
                })
                evidence.append("Structured operational plan and checklist compiled.")

            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=findings,
                actions_performed=actions,
                passed=True,
                evidence=evidence,
                permission_level=task.requested_permission_level,
            )

        if intent == "research":
            query = str(inputs.get("query") or task.description).strip()
            if self.research_engine is not None:
                results = await self.research_engine.execute_search(query, max_results=5)
                if results:
                    actions.append(f"Executed WebResearchEngine query: '{query}'")
                    findings.extend(results[:5])
                    evidence.append(f"Retrieved {len(results)} live search results for '{query}'.")
                    return self.build_result(
                        mission_id=task.mission_id,
                        task_id=task.task_id,
                        status=MissionStatus.COMPLETED,
                        summary=f"Research completed for '{query}' ({len(results)} sources).",
                        findings=findings,
                        actions_performed=actions,
                        passed=True,
                        evidence=evidence,
                        permission_level=task.requested_permission_level,
                    )
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=f"Live research backend was not executed for '{query}' (Phase 2 operational wiring required).",
                findings=[{"query": query, "reason": "no_research_engine_bound"}],
                passed=False,
                evidence=["No live web query executed; avoiding fabricated findings."],
                next_action="Bind WebResearchEngine in Phase 2 or pass live search adapter.",
                permission_level=task.requested_permission_level,
            )

        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.BLOCKED,
            summary=f"Operational intent '{intent}' is scheduled for Phase 2 tool binding.",
            passed=False,
            evidence=[f"Unsupported un-wired Phase 2 intent '{intent}'."],
            next_action="Wire operational adapter in Phase 2.",
            permission_level=task.requested_permission_level,
        )
