"""Evidence-backed mission report assembly (Section 7 verification rigor)."""

from __future__ import annotations

from typing import Any, Dict, List

from backend.agents.coordination.schema import (
    CompletionTier,
    MissionRecord,
    MissionStatus,
)


class MissionReportBuilder:
    """Compiles factual mission reports distinguishing claimed vs verified completion."""

    @staticmethod
    def verify_acceptance_criteria(mission: MissionRecord) -> Dict[str, Any]:
        """Checks whether required acceptance criteria have backing verification evidence."""
        evidence_pool = list(mission.evidence)
        latest_by_task: Dict[str, Any] = {}
        unkeyed_reports = []
        for rep in mission.specialist_reports:
            if rep.task_id:
                latest_by_task[rep.task_id] = rep
            else:
                unkeyed_reports.append(rep)
        effective_reports = list(latest_by_task.values()) + unkeyed_reports

        verified_reports = [r for r in effective_reports if r.verification.passed]
        failed_reports = [r for r in effective_reports if r.status in ("failed", "blocked")]
        pending_approvals = [a for a in mission.approval_requests if a.status == "pending"]
        rejected_approvals = [a for a in mission.approval_requests if a.status == "rejected"]

        unverified_criteria: List[str] = []
        if mission.acceptance_criteria and not evidence_pool:
            unverified_criteria = list(mission.acceptance_criteria)
        elif mission.acceptance_criteria and not verified_reports:
            unverified_criteria = list(mission.acceptance_criteria)

        passed = (
            bool(mission.specialist_reports)
            and bool(verified_reports)
            and bool(evidence_pool)
            and not failed_reports
            and not pending_approvals
            and not rejected_approvals
            and not unverified_criteria
        )

        return {
            "passed": passed,
            "evidence_count": len(evidence_pool),
            "verified_report_count": len(verified_reports),
            "failed_report_count": len(failed_reports),
            "pending_approvals": len(pending_approvals),
            "rejected_approvals": len(rejected_approvals),
            "unverified_criteria": unverified_criteria,
        }

    @classmethod
    def build_final_report(cls, mission: MissionRecord) -> Dict[str, Any]:
        check = cls.verify_acceptance_criteria(mission)

        agent_reported = [
            {"agent": r.agent, "status": r.status, "summary": r.summary}
            for r in mission.specialist_reports
        ]
        tool_executed = [
            {"agent": r.agent, "actions": list(r.actions_performed)}
            for r in mission.specialist_reports
            if r.actions_performed
        ]
        verified_evidence = list(mission.evidence)

        unverified: List[str] = list(check["unverified_criteria"])
        risks: List[str] = []
        if check["pending_approvals"] > 0:
            risks.append(f"{check['pending_approvals']} elevated approval request(s) still pending.")
        if check["rejected_approvals"] > 0:
            risks.append(f"{check['rejected_approvals']} action(s) rejected by user policy.")
        if check["failed_report_count"] > 0:
            risks.append(f"{check['failed_report_count']} specialist task(s) failed or were blocked.")
        if not verified_evidence and mission.status != MissionStatus.CANCELLED:
            unverified.append("No independent verification evidence recorded.")

        if check["passed"] and mission.status == MissionStatus.COMPLETED:
            completion_tier = CompletionTier.VERIFIED.value
        elif tool_executed:
            completion_tier = CompletionTier.TOOL_EXECUTED.value
        elif agent_reported:
            completion_tier = CompletionTier.AGENT_REPORTED.value
        else:
            completion_tier = CompletionTier.NONE.value

        return {
            "mission_id": mission.mission_id,
            "objective": mission.objective,
            "status": mission.status.value,
            "completion_tier": completion_tier,
            "verification_passed": check["passed"],
            "agent_reported": agent_reported,
            "tool_executed": tool_executed,
            "verified_evidence": verified_evidence,
            "unverified_items": unverified,
            "remaining_risks": risks,
        }
