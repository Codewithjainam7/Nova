"""Phase 6 Away Mode operating profile: unattended gating, hardware/approval queuing & health monitoring."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.logger import app_logger


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


LOCAL_PC_CONSTRAINT_NOTICE = (
    "Away Mode is a local operating profile on this Windows 11 PC. "
    "The PC must remain powered on and connected for local unattended tasks; "
    "sleeping or powered-off machines cannot run local work (cloud execution is deferred)."
)


class AwayQueuedTask(BaseModel):
    task_id: str
    mission_id: Optional[str] = None
    description: str
    reason: str
    requires_local_hardware: bool = False
    requires_approval: bool = False
    permission_level: int = 1
    status: str = "queued"  # queued | approved | rejected
    queued_at: str = Field(default_factory=_utc_now_iso)
    resolved_at: Optional[str] = None
    resolved_by: Optional[str] = None


class AwayModeState(BaseModel):
    enabled: bool = False
    note: str = ""
    enabled_at: Optional[str] = None
    disabled_at: Optional[str] = None
    suppress_routine_interruptions: bool = True
    keep_health_monitored: bool = True
    local_pc_notice: str = LOCAL_PC_CONSTRAINT_NOTICE
    queued_tasks: List[AwayQueuedTask] = Field(default_factory=list)
    last_health_check: Optional[Dict[str, Any]] = None


class AwayModeManager:
    """
    Controls Away Mode policies:
    - Authorizes only unattended-safe tasks when PC is powered on
    - Queues tasks needing local hardware or human approval
    - Coordinates routine-interruption suppression with NotificationPolicyEngine
    - Records local health telemetry for remote supervision
    """

    def __init__(
        self,
        state_path: Optional[str] = None,
        policy_engine=None,
    ):
        default_dir = Path(os.path.expanduser("~/.ada"))
        self.state_path = Path(state_path) if state_path else (default_dir / "away_mode.json")
        self._policy_engine = policy_engine
        self._lock = threading.RLock()
        self.state = AwayModeState()
        self._load()

    def _get_policy(self):
        if self._policy_engine is not None:
            return self._policy_engine
        try:
            from backend.events.notification_policy import notification_policy

            return notification_policy
        except Exception:
            return None

    def _load(self) -> None:
        with self._lock:
            if not self.state_path.exists():
                return
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.state = AwayModeState.model_validate(raw)
            except Exception as e:
                app_logger.warning(f"[AwayMode] Failed loading state: {e}")

    def _persist(self) -> None:
        with self._lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state.model_dump(), indent=2), encoding="utf-8")
            os.replace(tmp, self.state_path)

    def get_state(self) -> AwayModeState:
        with self._lock:
            return self.state.model_copy(deep=True)

    def enable(
        self,
        note: str = "",
        suppress_routine_interruptions: bool = True,
        keep_health_monitored: bool = True,
    ) -> AwayModeState:
        with self._lock:
            self.state.enabled = True
            self.state.note = note.strip()
            self.state.enabled_at = _utc_now_iso()
            self.state.suppress_routine_interruptions = bool(suppress_routine_interruptions)
            self.state.keep_health_monitored = bool(keep_health_monitored)
            self.state.local_pc_notice = LOCAL_PC_CONSTRAINT_NOTICE
            self._persist()

        pol = self._get_policy()
        if pol is not None:
            updates: Dict[str, Any] = {"away_mode": True}
            if suppress_routine_interruptions:
                updates["normal_call_enabled"] = False
            pol.update_preferences(updates)

        self.run_health_snapshot()
        return self.get_state()

    def disable(self) -> AwayModeState:
        with self._lock:
            self.state.enabled = False
            self.state.disabled_at = _utc_now_iso()
            self._persist()

        pol = self._get_policy()
        if pol is not None:
            pol.update_preferences({"away_mode": False})
        return self.get_state()

    def evaluate_task(
        self,
        task_id: str,
        description: str,
        *,
        mission_id: Optional[str] = None,
        requires_local_hardware: bool = False,
        requires_approval: bool = False,
        permission_level: int = 1,
        unattended_authorized: bool = True,
    ) -> Dict[str, Any]:
        with self._lock:
            if not self.state.enabled:
                return {
                    "allowed": True,
                    "queued": False,
                    "away_mode": False,
                    "reason": "Away Mode is inactive; standard execution rules apply.",
                }

            reasons: List[str] = []
            if requires_local_hardware:
                reasons.append("requires local hardware interaction (camera/microphone/screen-active UI)")
            if requires_approval or permission_level >= 3:
                reasons.append(f"requires explicit human approval (level={permission_level})")
            if not unattended_authorized:
                reasons.append("mission is not authorized for unattended execution")

            if not reasons:
                return {
                    "allowed": True,
                    "queued": False,
                    "away_mode": True,
                    "reason": "Authorized for unattended local execution while PC remains powered on.",
                }

            reason_txt = "Queued in Away Mode because task " + "; ".join(reasons) + "."
            existing = next((t for t in self.state.queued_tasks if t.task_id == task_id and t.status == "queued"), None)
            if existing is None:
                queued_item = AwayQueuedTask(
                    task_id=task_id,
                    mission_id=mission_id,
                    description=description.strip(),
                    reason=reason_txt,
                    requires_local_hardware=requires_local_hardware,
                    requires_approval=requires_approval or permission_level >= 3,
                    permission_level=permission_level,
                )
                self.state.queued_tasks.append(queued_item)
                if len(self.state.queued_tasks) > 100:
                    self.state.queued_tasks = self.state.queued_tasks[-100:]
                self._persist()
            else:
                queued_item = existing

            return {
                "allowed": False,
                "queued": True,
                "away_mode": True,
                "reason": reason_txt,
                "queued_task": queued_item.model_dump(),
            }

    def list_queued_tasks(self, include_resolved: bool = False) -> List[AwayQueuedTask]:
        with self._lock:
            items = list(reversed(self.state.queued_tasks))
        if not include_resolved:
            items = [i for i in items if i.status == "queued"]
        return [i.model_copy(deep=True) for i in items]

    def resolve_queued_task(
        self,
        task_id: str,
        approved: bool,
        resolved_by: str = "user",
    ) -> Optional[AwayQueuedTask]:
        with self._lock:
            for item in self.state.queued_tasks:
                if item.task_id == task_id and item.status == "queued":
                    item.status = "approved" if approved else "rejected"
                    item.resolved_at = _utc_now_iso()
                    item.resolved_by = resolved_by
                    self._persist()
                    return item.model_copy(deep=True)
        return None

    def run_health_snapshot(self) -> Dict[str, Any]:
        cpu_pct = 0.0
        mem_pct = 0.0
        try:
            import psutil

            cpu_pct = float(psutil.cpu_percent(interval=None))
            mem_pct = float(psutil.virtual_memory().percent)
        except Exception:
            pass

        tunnel_active = False
        try:
            from backend.cloud.tunnel import tunnel_manager

            tunnel_active = bool(tunnel_manager.is_running)
        except Exception:
            pass

        snap = {
            "checked_at": _utc_now_iso(),
            "pc_online": True,
            "cpu_percent": round(cpu_pct, 1),
            "memory_percent": round(mem_pct, 1),
            "tunnel_active": tunnel_active,
        }
        with self._lock:
            self.state.last_health_check = snap
            self._persist()
        return snap


away_mode_manager = AwayModeManager()
