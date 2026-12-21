"""Phase 6 Away Mode operating profile: unattended gating, hardware/approval queuing & health monitoring."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.logger import app_logger


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fmt_duration(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    if secs < 60:
        return f"{secs}s"
    mins, rem_s = divmod(secs, 60)
    hrs, rem_m = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}h {rem_m}m" if rem_m else f"{hrs}h"
    return f"{mins}m {rem_s}s" if (mins < 5 and rem_s) else f"{mins}m"


def _extract_eta_minutes(text: str) -> Optional[float]:
    q = (text or "").lower()
    if re.search(r"\bhalf\s+(?:an\s+)?hour\b", q):
        return 30.0
    if re.search(r"\bquarter\s+(?:of\s+an\s+)?hour\b", q):
        return 15.0
    if re.search(r"\b(?:an?|one)\s+hour\b", q):
        return 60.0
    m = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\s*(?:and\s*)?(?:(\d+)\s*(?:m|min|mins|minute|minutes))?\b", q)
    if m:
        hrs = float(m.group(1))
        extra_m = float(m.group(2) or 0.0)
        return round(min(1440.0, max(1.0, hrs * 60.0 + extra_m)), 1)
    m_min = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes)\b", q)
    if m_min:
        return round(min(1440.0, max(1.0, float(m_min.group(1)))), 1)
    m_gh = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:ghante|ghanta|ghnte)\b", q)
    if m_gh:
        return round(min(1440.0, max(1.0, float(m_gh.group(1)) * 60.0)), 1)
    if "aadhe ghante" in q or "aadha ghanta" in q:
        return 30.0
    return None


def parse_away_arm_command(text: str) -> Optional[Dict[str, Any]]:
    """Detects voice/chat commands that arm Away Guard (with optional ETA and optional lock)."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip())
    if not q or q.startswith(("what ", "why ", "how ", "when ", "did ", "was ", "is ")):
        return None
    if is_away_return_command(q):
        return None

    arm_triggers = (
        "take care of my laptop",
        "take care of laptop",
        "take care of my pc",
        "watch my laptop",
        "watch my pc",
        "guard my laptop",
        "guard my pc",
        "keep an eye on my laptop",
        "keep an eye on my pc",
        "enable away mode",
        "arm away mode",
        "arm away guard",
        "turn on away mode",
        "going away",
        "stepping away",
        "stepping out",
        "i am leaving",
        "i'm leaving",
        "im leaving",
        "ja raha hoon",
        "ja raha hu",
        "ja rahi hoon",
        "ja rahi hu",
        "jaa raha hoon",
        "jaa raha hu",
        "bahar ja raha",
        "bahar ja rahi",
        "dhyan rakhna",
        "dhyaan rakhna",
        "nazar rakhna",
        "dekhbhaal karna",
    )
    has_going_for = (
        bool(re.search(r"\b(?:going|out|away|gone|be\s+back|brb|ja\s+raha|jaa\s+raha|ja\s+rahi|bahar)\b", q))
        and bool(
            re.search(r"\b(?:laptop|pc|computer|work|continue|watch|guard|take\s+care|keep\s+an\s+eye|dhyan|dhyaan|nazar|half\s+an?\s+hour|\d+\s*(?:min|mins|minute|minutes|hr|hrs|hour|hours|ghante|ghanta))\b", q)
        )
    ) or (
        bool(re.search(r"\b(?:lock|watch|guard|keep\s+an?\s+eye)\b", q))
        and bool(re.search(r"\b(?:laptop|pc|computer)\b", q))
        and bool(re.search(r"\b(?:watch|guard|take\s+care|keep\s+an?\s+eye)\b", q))
    )
    if not any(t in q for t in arm_triggers) and not has_going_for:
        return None

    # Avoid hijacking unrelated commands like "going to open notepad"
    if re.search(r"\bgoing\s+to\s+(?:open|create|make|send|play|write|search)\b", q) and not any(t in q for t in arm_triggers):
        return None

    return {
        "eta_minutes": _extract_eta_minutes(q),
        "should_lock": bool(re.search(r"\block\b", q)),
        "continue_work": not bool(re.search(r"\b(?:pause|stop)\s+(?:all\s+)?(?:work|missions?|tasks?)\b", q)),
        "note": (text or "").strip()[:160],
    }


def is_away_return_command(text: str) -> bool:
    """Detects early, on-time, or late return commands that disarm Away Guard and trigger debrief."""
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    if not q:
        return False
    exact_or_sub = (
        "i am back",
        "i'm back",
        "im back",
        "returned now",
        "i returned",
        "disarm away",
        "turn off away mode",
        "disable away mode",
        "exit away mode",
        "end away mode",
        "stop away mode",
        "stop away guard",
        "stop watching my laptop",
        "stop watching my pc",
        "stop guarding my laptop",
        "back at my laptop",
        "back on my laptop",
        "wapas aa gaya",
        "wapas aa gya",
        "wapas aagaya",
        "wapas aa gayi",
        "vaapas aa gaya",
        "aa gaya hoon",
        "aa gya hu",
        "aa gayi hoon",
        "main aa gaya",
        "mai aa gaya",
        "main wapas",
        "mai wapas",
    )
    if any(p in q for p in exact_or_sub):
        return True
    return q in {"back", "back now", "disarm"}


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
    eta_minutes: Optional[float] = None
    eta_at: Optional[str] = None
    overdue_notified: bool = False
    armed_guard: bool = True
    continued_missions: List[str] = Field(default_factory=list)
    workspace_snapshot: Optional[str] = None
    tamper_alerts: List[Dict[str, Any]] = Field(default_factory=list)
    last_return_summary: Optional[Dict[str, Any]] = None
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
        eta_minutes: Optional[float] = None,
        armed_guard: bool = True,
        continued_missions: Optional[List[str]] = None,
        workspace_snapshot: Optional[str] = None,
    ) -> AwayModeState:
        now_dt = datetime.now(timezone.utc)
        eta_val = float(eta_minutes) if (eta_minutes is not None and float(eta_minutes) > 0) else None
        eta_iso = (now_dt + timedelta(minutes=eta_val)).isoformat() if eta_val is not None else None
        with self._lock:
            self.state.enabled = True
            self.state.note = note.strip()
            self.state.enabled_at = now_dt.isoformat()
            self.state.disabled_at = None
            self.state.eta_minutes = eta_val
            self.state.eta_at = eta_iso
            self.state.overdue_notified = False
            self.state.armed_guard = bool(armed_guard)
            self.state.continued_missions = list(continued_missions or [])
            self.state.workspace_snapshot = workspace_snapshot
            self.state.tamper_alerts = []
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
            self.state.overdue_notified = False
            self._persist()

        pol = self._get_policy()
        if pol is not None:
            pol.update_preferences({"away_mode": False})
        return self.get_state()

    def record_tamper_alert(self, alert: Dict[str, Any]) -> None:
        with self._lock:
            if not self.state.enabled:
                return
            self.state.tamper_alerts.append(dict(alert))
            if len(self.state.tamper_alerts) > 50:
                self.state.tamper_alerts = self.state.tamper_alerts[-50:]
            self._persist()

    def check_overdue(self, now_ts: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Returns overdue metadata ONCE when ETA passes; NEVER auto-disarms Away Guard."""
        now_val = float(now_ts if now_ts is not None else time.time())
        with self._lock:
            if not self.state.enabled or not self.state.eta_at or self.state.overdue_notified:
                return None
            try:
                eta_dt = datetime.fromisoformat(self.state.eta_at)
                if eta_dt.tzinfo is None:
                    eta_dt = eta_dt.replace(tzinfo=timezone.utc)
                enabled_dt = datetime.fromisoformat(self.state.enabled_at) if self.state.enabled_at else eta_dt
                if enabled_dt.tzinfo is None:
                    enabled_dt = enabled_dt.replace(tzinfo=timezone.utc)
            except Exception:
                return None
            if now_val < eta_dt.timestamp():
                return None
            self.state.overdue_notified = True
            self._persist()
            elapsed_min = round(max(0.0, (now_val - enabled_dt.timestamp()) / 60.0), 1)
            return {
                "eta_minutes": self.state.eta_minutes,
                "elapsed_minutes": elapsed_min,
                "still_armed": True,
            }

    def disarm_with_debrief(
        self,
        *,
        audit_kwargs: Optional[Dict[str, Any]] = None,
        orchestrator: Any = None,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Disarms Away Guard cleanly for early, on-time, or late returns and builds an exact-window debrief."""
        now_val = float(now_ts if now_ts is not None else time.time())
        now_iso = datetime.fromtimestamp(now_val, tz=timezone.utc).isoformat()
        with self._lock:
            was_enabled = self.state.enabled
            enabled_at_iso = self.state.enabled_at
            eta_minutes = self.state.eta_minutes
            continued_ids = list(self.state.continued_missions)
            session_alerts = list(self.state.tamper_alerts)
            queued = [q.model_copy(deep=True) for q in self.state.queued_tasks if q.status == "queued"]

            self.state.enabled = False
            self.state.disabled_at = now_iso
            self.state.overdue_notified = False
            self._persist()

        pol = self._get_policy()
        if pol is not None:
            pol.update_preferences({"away_mode": False})

        start_ts = now_val - 1800.0
        if enabled_at_iso:
            try:
                dt_start = datetime.fromisoformat(enabled_at_iso)
                if dt_start.tzinfo is None:
                    dt_start = dt_start.replace(tzinfo=timezone.utc)
                start_ts = dt_start.timestamp()
            except Exception:
                pass
        elapsed_sec = max(0.0, now_val - start_ts)
        elapsed_min = round(elapsed_sec / 60.0, 1)

        if eta_minutes is None:
            return_timing = "no_eta"
            timing_label = f"Elapsed: {_fmt_duration(elapsed_sec)} (no ETA set)."
        elif elapsed_min < (eta_minutes * 0.85):
            return_timing = "early"
            timing_label = f"Returned early: {_fmt_duration(elapsed_sec)} elapsed vs {eta_minutes:g}m ETA."
        elif elapsed_min > (eta_minutes * 1.15):
            return_timing = "late"
            timing_label = f"Returned late (protection stayed armed the entire time): {_fmt_duration(elapsed_sec)} elapsed vs {eta_minutes:g}m ETA."
        else:
            return_timing = "on_time"
            timing_label = f"Returned on time: {_fmt_duration(elapsed_sec)} elapsed (ETA {eta_minutes:g}m)."

        from backend.security.activity_audit import inspect_laptop_activity
        kw = dict(audit_kwargs or {})
        activity = inspect_laptop_activity(
            query="away return debrief",
            since_ts=start_ts,
            until_ts=now_val,
            **kw,
        )

        mission_updates: List[str] = []
        if orchestrator is not None and continued_ids:
            for mid in continued_ids:
                try:
                    rec = orchestrator.mission_store.load(mid)
                    if rec:
                        mission_updates.append(f"- `{rec.mission_id}` (**{rec.status.value.upper()}**): {rec.objective[:80]}")
                except Exception:
                    continue

        parts = [
            f"Welcome back, Boss. Away Guard is now **DISARMED**. {timing_label}",
        ]
        if session_alerts:
            alert_lines = [f"- `{a.get('time_label', '')}`: {a.get('title', 'Alert')}" for a in session_alerts[-6:]]
            parts.append(f"**Tamper Alerts Fired While Away ({len(session_alerts)}):**\n" + "\n".join(alert_lines))
        parts.append(activity.get("summary_text", ""))
        if mission_updates:
            parts.append("**Continued Background Work:**\n" + "\n".join(mission_updates))
        if queued:
            q_lines = [f"- `{q.task_id}`: {q.description[:90]} ({q.reason})" for q in queued[:6]]
            parts.append(f"**Queued For Your Approval ({len(queued)}):**\n" + "\n".join(q_lines))

        debrief = {
            "was_enabled": was_enabled,
            "enabled_at": enabled_at_iso,
            "disabled_at": now_iso,
            "elapsed_seconds": round(elapsed_sec, 1),
            "elapsed_minutes": elapsed_min,
            "eta_minutes": eta_minutes,
            "return_timing": return_timing,
            "tamper_detected": bool(activity.get("tamper_detected") or session_alerts),
            "tamper_alerts_count": len(session_alerts),
            "continued_missions": continued_ids,
            "queued_tasks_count": len(queued),
            "summary_text": "\n\n".join(p for p in parts if p),
        }
        with self._lock:
            self.state.last_return_summary = debrief
            self._persist()
        return debrief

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
