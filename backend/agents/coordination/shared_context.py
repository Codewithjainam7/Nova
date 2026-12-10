"""Persistent shared mission state, checkpoints, approvals, and audit logging."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.agents.coordination.schema import (
    AgentResultSchema,
    ApprovalRequestRecord,
    CompletionTier,
    MissionCheckpoint,
    MissionRecord,
    MissionStatus,
)
from backend.core.logger import app_logger
from backend.database.action_log import ActionAuditLog, action_audit_log

ROOT_DIR = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_MISSIONS_DIR = ROOT_DIR / "workspace" / "agent_missions"


class SharedMissionStore:
    """Thread-safe persistent store shared across ADA, LEON, and WESKER."""

    def __init__(
        self,
        store_dir: Optional[str | Path] = None,
        audit_log: Optional[ActionAuditLog] = None,
    ):
        self.store_dir = Path(store_dir) if store_dir else DEFAULT_MISSIONS_DIR
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.audit_log = audit_log or action_audit_log
        self._lock = threading.Lock()

    def _mission_path(self, mission_id: str) -> Path:
        safe = "".join(c for c in mission_id if c.isalnum() or c in ("-", "_"))
        if not safe:
            raise ValueError("Invalid mission_id")
        return self.store_dir / f"{safe}.json"

    def save(self, mission: MissionRecord) -> Path:
        mission.updated_at = datetime.now(timezone.utc).isoformat()
        path = self._mission_path(mission.mission_id)
        tmp = path.with_suffix(".json.tmp")
        with self._lock:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(mission.model_dump(mode="json"), fh, indent=2, ensure_ascii=False)
            os.replace(tmp, path)
        return path

    def load(self, mission_id: str) -> Optional[MissionRecord]:
        path = self._mission_path(mission_id)
        if not path.exists():
            return None
        with self._lock:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return MissionRecord.model_validate(data)
            except Exception as exc:
                app_logger.error(f"[SharedMissionStore] Failed loading mission '{mission_id}': {exc}")
                return None

    def list_missions(self, limit: int = 30) -> List[MissionRecord]:
        if not self.store_dir.exists():
            return []
        files = sorted(self.store_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        results: List[MissionRecord] = []
        for fp in files[:limit]:
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                results.append(MissionRecord.model_validate(data))
            except Exception:
                continue
        return results

    def add_checkpoint(
        self,
        mission: MissionRecord,
        status: MissionStatus,
        actor: str,
        note: str,
        data: Optional[Dict[str, Any]] = None,
        risk_tier: str = "AUTO",
    ) -> MissionRecord:
        mission.status = status
        cp = MissionCheckpoint(status=status, actor=actor, note=note, data=data or {})
        mission.checkpoints.append(cp)
        self.save(mission)
        try:
            self.audit_log.log_action(
                execution_id=mission.mission_id,
                task_id=cp.checkpoint_id,
                intent=f"mission_{status.value}",
                app=actor,
                entity=note[:300],
                risk_tier=risk_tier,
                status=status.value,
                verification_status="VERIFIED" if status == MissionStatus.COMPLETED else "PENDING",
                output_summary=note,
            )
        except Exception as exc:
            app_logger.debug(f"[SharedMissionStore] Audit write skipped: {exc}")
        return mission

    def record_specialist_report(
        self,
        mission: MissionRecord,
        report: AgentResultSchema,
    ) -> MissionRecord:
        mission.specialist_reports.append(report)
        agent_key = report.agent.lower()
        if agent_key not in mission.assigned_agents:
            mission.assigned_agents.append(agent_key)
        for ev in report.verification.evidence:
            if ev and ev not in mission.evidence:
                mission.evidence.append(ev)
        if report.verification.passed and report.verification.evidence:
            mission.completion_tier = CompletionTier.VERIFIED
        elif report.actions_performed and mission.completion_tier == CompletionTier.NONE:
            mission.completion_tier = CompletionTier.TOOL_EXECUTED
        elif mission.completion_tier == CompletionTier.NONE:
            mission.completion_tier = CompletionTier.AGENT_REPORTED
        self.save(mission)
        return mission

    def stage_approval_request(
        self,
        mission: MissionRecord,
        approval: ApprovalRequestRecord,
    ) -> MissionRecord:
        mission.approval_requests.append(approval)
        mission.status = MissionStatus.AWAITING_APPROVAL
        mission.checkpoints.append(
            MissionCheckpoint(
                status=MissionStatus.AWAITING_APPROVAL,
                actor="ada",
                note=f"Approval requested ({approval.permission_level.name}): {approval.action_description}",
                data={"approval_id": approval.approval_id, "task_id": approval.task_id},
            )
        )
        self.save(mission)
        return mission

    def resolve_approval(
        self,
        mission_id: str,
        approval_id: str,
        approved: bool,
        resolved_by: str = "user",
    ) -> Optional[MissionRecord]:
        mission = self.load(mission_id)
        if not mission:
            return None
        target = next((a for a in mission.approval_requests if a.approval_id == approval_id), None)
        if not target:
            return None
        target.status = "approved" if approved else "rejected"
        target.resolved_at = datetime.now(timezone.utc).isoformat()
        target.resolved_by = resolved_by
        next_status = MissionStatus.RUNNING if approved else MissionStatus.BLOCKED
        return self.add_checkpoint(
            mission,
            status=next_status,
            actor=resolved_by,
            note=f"Approval '{approval_id}' {target.status} by {resolved_by}.",
            risk_tier="CONFIRM",
        )

    def pause_mission(self, mission_id: str, reason: str = "Paused by user") -> Optional[MissionRecord]:
        mission = self.load(mission_id)
        if not mission:
            return None
        mission.paused_reason = reason
        return self.add_checkpoint(mission, status=MissionStatus.PAUSED, actor="user", note=reason)

    def cancel_mission(self, mission_id: str, reason: str = "Cancelled by user") -> Optional[MissionRecord]:
        mission = self.load(mission_id)
        if not mission:
            return None
        mission.paused_reason = reason
        return self.add_checkpoint(mission, status=MissionStatus.CANCELLED, actor="user", note=reason)

    def resume_mission(self, mission_id: str) -> Optional[MissionRecord]:
        mission = self.load(mission_id)
        if not mission:
            return None
        if mission.status == MissionStatus.CANCELLED:
            return mission
        mission.paused_reason = None
        return self.add_checkpoint(mission, status=MissionStatus.RUNNING, actor="user", note="Mission resumed")
