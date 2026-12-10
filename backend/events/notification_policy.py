"""Deterministic notification and priority-call policy engine (Section 8)."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.logger import app_logger
from backend.events.event_bus import EventActionType, EventPriority, NovaEvent


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class UserNotificationPreferences(BaseModel):
    calls_enabled: bool = True
    critical_call_enabled: bool = True
    high_call_enabled: bool = True
    normal_call_enabled: bool = False
    low_call_enabled: bool = False
    push_enabled: bool = True
    desktop_enabled: bool = True
    quiet_hours_enabled: bool = True
    quiet_start_hour: int = Field(default=23, ge=0, le=23)
    quiet_end_hour: int = Field(default=7, ge=0, le=23)
    allow_critical_breakthrough_quiet_hours: bool = False
    respect_busy_mode: bool = True
    allow_critical_breakthrough_busy_mode: bool = False
    away_mode: bool = False
    dedup_window_seconds: int = Field(default=900, ge=10)
    max_call_retries: int = Field(default=2, ge=0, le=5)
    retry_backoff_seconds: List[int] = Field(default_factory=lambda: [60, 180, 300])


class EventAttemptState(BaseModel):
    dedup_key: str
    attempts: int = 0
    missed_count: int = 0
    declined_count: int = 0
    acknowledged: bool = False
    ack_at: Optional[str] = None
    last_attempt_ts: float = 0.0
    last_call_ts: float = 0.0
    last_outcome: str = ""


class PolicyDecision(BaseModel):
    action: EventActionType
    call_permitted: bool
    recommended_priority: EventPriority
    reasons: List[str] = Field(default_factory=list)
    downgraded_from: Optional[str] = None
    dedup_suppressed: bool = False
    retry_allowed: bool = True
    attempts_used: int = 0
    max_attempts: int = 3
    next_retry_delay_seconds: int = 0
    acknowledged: bool = False


class NotificationPolicyEngine:
    """
    Deterministic policy deciding whether an event calls the user, sends push/desktop alert, or stays logged.
    Classifier recommends priority; this engine has sole authority over whether calling is permitted.
    """

    def __init__(self, state_path: Optional[str] = None):
        default_dir = Path(os.path.expanduser("~/.ada"))
        self.state_path = Path(state_path) if state_path else (default_dir / "notification_policy.json")
        self._lock = threading.RLock()
        self.preferences = UserNotificationPreferences()
        self._attempts: Dict[str, EventAttemptState] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.state_path.exists():
                return
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if isinstance(raw.get("preferences"), dict):
                        self.preferences = UserNotificationPreferences.model_validate(raw["preferences"])
                    if isinstance(raw.get("attempts"), dict):
                        for k, v in raw["attempts"].items():
                            try:
                                self._attempts[k] = EventAttemptState.model_validate(v)
                            except Exception:
                                continue
            except Exception as e:
                app_logger.warning(f"[NotificationPolicy] Failed to load policy state: {e}")

    def _persist(self) -> None:
        with self._lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            payload = {
                "updated_at": _utc_now_iso(),
                "preferences": self.preferences.model_dump(),
                "attempts": {k: v.model_dump() for k, v in self._attempts.items()},
            }
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.state_path)

    def get_preferences(self) -> UserNotificationPreferences:
        with self._lock:
            return self.preferences.model_copy(deep=True)

    def update_preferences(self, updates: Dict[str, Any]) -> UserNotificationPreferences:
        with self._lock:
            merged = self.preferences.model_dump()
            for key, val in updates.items():
                if key in merged:
                    merged[key] = val
            self.preferences = UserNotificationPreferences.model_validate(merged)
            self._persist()
            return self.preferences.model_copy(deep=True)

    def is_quiet_hours(self, now_dt: Optional[datetime] = None) -> bool:
        with self._lock:
            prefs = self.preferences
            if not prefs.quiet_hours_enabled:
                return False
            start = prefs.quiet_start_hour
            end = prefs.quiet_end_hour

        if start == end:
            return False
        local_dt = now_dt or datetime.now()
        hour = local_dt.hour
        if start > end:
            return hour >= start or hour < end
        return start <= hour < end

    @staticmethod
    def _detect_focus_busy() -> bool:
        try:
            from backend.core.focus_shield import focus_shield

            return focus_shield.mode in ("gaming", "deep_work")
        except Exception:
            return False

    def _fallback_non_call_action(self, priority: EventPriority, prefs: UserNotificationPreferences) -> EventActionType:
        if priority in (EventPriority.CRITICAL, EventPriority.HIGH, EventPriority.NORMAL):
            if prefs.push_enabled:
                return EventActionType.PUSH
            if prefs.desktop_enabled:
                return EventActionType.DESKTOP
        return EventActionType.LOG

    def _backoff_for_attempt(self, attempt_count: int, prefs: UserNotificationPreferences) -> int:
        if attempt_count <= 0:
            return 0
        schedule = prefs.retry_backoff_seconds or [60]
        idx = min(attempt_count - 1, len(schedule) - 1)
        return max(0, int(schedule[idx]))

    def evaluate(
        self,
        event: NovaEvent,
        now_ts: Optional[float] = None,
        now_dt: Optional[datetime] = None,
        busy_mode: Optional[bool] = None,
    ) -> PolicyDecision:
        ts_now = float(time.time() if now_ts is None else now_ts)
        dedup_key = (event.dedup_key or event.event_id).strip()
        prio = event.recommended_priority

        with self._lock:
            prefs = self.preferences.model_copy(deep=True)
            state = self._attempts.get(dedup_key, EventAttemptState(dedup_key=dedup_key)).model_copy(deep=True)

        max_attempts = 1 + prefs.max_call_retries
        reasons: List[str] = []

        # 1. Source verification guard (Section 8: Verify event source before escalating; never invent urgency)
        if not event.source_verified:
            reasons.append(f"Unverified event source blocked from escalation: {event.verification_reason or 'missing proof'}")
            return PolicyDecision(
                action=EventActionType.LOG,
                call_permitted=False,
                recommended_priority=prio,
                reasons=reasons,
                downgraded_from=prio.value if prio in (EventPriority.CRITICAL, EventPriority.HIGH) else None,
                retry_allowed=False,
                attempts_used=state.attempts,
                max_attempts=max_attempts,
                acknowledged=state.acknowledged,
            )

        # 2. Routine low-priority events never trigger calls
        if prio == EventPriority.LOW:
            reasons.append("Low-priority routine event logged silently without interrupting user.")
            return PolicyDecision(
                action=EventActionType.LOG,
                call_permitted=False,
                recommended_priority=prio,
                reasons=reasons,
                retry_allowed=False,
                attempts_used=state.attempts,
                max_attempts=max_attempts,
                acknowledged=state.acknowledged,
            )

        # 3. Check user preferences per priority tier
        wants_call = prefs.calls_enabled and (
            (prio == EventPriority.CRITICAL and prefs.critical_call_enabled)
            or (prio == EventPriority.HIGH and prefs.high_call_enabled)
            or (prio == EventPriority.NORMAL and prefs.normal_call_enabled)
        )
        if not wants_call:
            fb = self._fallback_non_call_action(prio, prefs)
            reasons.append(f"Calls disabled by user policy for '{prio.value}' priority; routed to '{fb.value}'.")
            return PolicyDecision(
                action=fb,
                call_permitted=False,
                recommended_priority=prio,
                reasons=reasons,
                downgraded_from="call",
                retry_allowed=False,
                attempts_used=state.attempts,
                max_attempts=max_attempts,
                acknowledged=state.acknowledged,
            )

        # 4. Acknowledgement check
        if state.acknowledged:
            reasons.append("Event already acknowledged by user; duplicate call suppressed.")
            return PolicyDecision(
                action=EventActionType.LOG,
                call_permitted=False,
                recommended_priority=prio,
                reasons=reasons,
                downgraded_from="call",
                dedup_suppressed=True,
                retry_allowed=False,
                attempts_used=state.attempts,
                max_attempts=max_attempts,
                acknowledged=True,
            )

        # 5. Duplicate call window (only when last attempt wasn't an unanswered retryable failure/miss past backoff, OR active call recently placed)
        if state.last_call_ts > 0 and state.last_outcome in ("answered", "declined", "completed"):
            if (ts_now - state.last_call_ts) < prefs.dedup_window_seconds:
                reasons.append(f"Duplicate event within {prefs.dedup_window_seconds}s dedup window after '{state.last_outcome}'.")
                fb = self._fallback_non_call_action(prio, prefs)
                return PolicyDecision(
                    action=fb,
                    call_permitted=False,
                    recommended_priority=prio,
                    reasons=reasons,
                    downgraded_from="call",
                    dedup_suppressed=True,
                    retry_allowed=False,
                    attempts_used=state.attempts,
                    max_attempts=max_attempts,
                    acknowledged=False,
                )

        # 6. Retry limit check
        if state.attempts >= max_attempts:
            fb = self._fallback_non_call_action(prio, prefs)
            reasons.append(f"Call retry limit reached ({state.attempts}/{max_attempts}); falling back to '{fb.value}'.")
            return PolicyDecision(
                action=fb,
                call_permitted=False,
                recommended_priority=prio,
                reasons=reasons,
                downgraded_from="call",
                retry_allowed=False,
                attempts_used=state.attempts,
                max_attempts=max_attempts,
                acknowledged=False,
            )

        # 7. Retry backoff / active dedup cooldown
        if state.attempts > 0 and state.last_attempt_ts > 0:
            req_backoff = self._backoff_for_attempt(state.attempts, prefs)
            elapsed = ts_now - state.last_attempt_ts
            if elapsed < req_backoff:
                rem = max(1, int(req_backoff - elapsed))
                fb = self._fallback_non_call_action(prio, prefs)
                reasons.append(f"Call retry backoff active ({rem}s remaining before next attempt).")
                return PolicyDecision(
                    action=fb,
                    call_permitted=False,
                    recommended_priority=prio,
                    reasons=reasons,
                    downgraded_from="call",
                    dedup_suppressed=True,
                    retry_allowed=True,
                    attempts_used=state.attempts,
                    max_attempts=max_attempts,
                    next_retry_delay_seconds=rem,
                    acknowledged=False,
                )

        # 8. Quiet hours check
        if self.is_quiet_hours(now_dt=now_dt):
            if not (prio == EventPriority.CRITICAL and prefs.allow_critical_breakthrough_quiet_hours):
                fb = self._fallback_non_call_action(prio, prefs)
                reasons.append(f"Quiet hours active ({prefs.quiet_start_hour}:00-{prefs.quiet_end_hour}:00); downgraded to '{fb.value}'.")
                return PolicyDecision(
                    action=fb,
                    call_permitted=False,
                    recommended_priority=prio,
                    reasons=reasons,
                    downgraded_from="call",
                    retry_allowed=True,
                    attempts_used=state.attempts,
                    max_attempts=max_attempts,
                    acknowledged=False,
                )

        # 9. Busy mode check (FocusShield gaming/deep_work or explicit busy flag)
        is_busy = self._detect_focus_busy() if busy_mode is None else bool(busy_mode)
        if is_busy and prefs.respect_busy_mode:
            if not (prio == EventPriority.CRITICAL and prefs.allow_critical_breakthrough_busy_mode):
                fb = self._fallback_non_call_action(prio, prefs)
                reasons.append(f"User in busy/focus mode; downgraded call to '{fb.value}'.")
                return PolicyDecision(
                    action=fb,
                    call_permitted=False,
                    recommended_priority=prio,
                    reasons=reasons,
                    downgraded_from="call",
                    retry_allowed=True,
                    attempts_used=state.attempts,
                    max_attempts=max_attempts,
                    acknowledged=False,
                )

        reasons.append(f"Deterministic policy permitted ADA call for verified '{prio.value}' event.")
        return PolicyDecision(
            action=EventActionType.CALL,
            call_permitted=True,
            recommended_priority=prio,
            reasons=reasons,
            retry_allowed=True,
            attempts_used=state.attempts,
            max_attempts=max_attempts,
            acknowledged=False,
        )

    def record_call_attempt(self, dedup_key: str, now_ts: Optional[float] = None) -> EventAttemptState:
        ts_now = float(time.time() if now_ts is None else now_ts)
        key = dedup_key.strip()
        with self._lock:
            state = self._attempts.get(key, EventAttemptState(dedup_key=key))
            state.attempts += 1
            state.last_attempt_ts = ts_now
            state.last_call_ts = ts_now
            state.last_outcome = "initiating"
            self._attempts[key] = state
            self._persist()
            return state.model_copy(deep=True)

    def record_call_outcome(
        self,
        dedup_key: str,
        outcome: str,
        acknowledged: bool = False,
        now_ts: Optional[float] = None,
    ) -> EventAttemptState:
        ts_now = float(time.time() if now_ts is None else now_ts)
        key = dedup_key.strip()
        out_clean = (outcome or "").strip().lower()
        with self._lock:
            state = self._attempts.get(key, EventAttemptState(dedup_key=key))
            state.last_outcome = out_clean
            state.last_call_ts = ts_now
            if out_clean == "missed":
                state.missed_count += 1
            elif out_clean == "declined":
                state.declined_count += 1
            if acknowledged or out_clean in ("answered", "acknowledged", "completed"):
                state.acknowledged = True
                state.ack_at = _utc_now_iso()
            self._attempts[key] = state
            self._persist()
            return state.model_copy(deep=True)

    def mark_acknowledged(self, dedup_key: str) -> EventAttemptState:
        key = dedup_key.strip()
        with self._lock:
            state = self._attempts.get(key, EventAttemptState(dedup_key=key))
            state.acknowledged = True
            state.ack_at = _utc_now_iso()
            if not state.last_outcome:
                state.last_outcome = "acknowledged"
            self._attempts[key] = state
            self._persist()
            return state.model_copy(deep=True)

    def get_attempt_state(self, dedup_key: str) -> EventAttemptState:
        key = dedup_key.strip()
        with self._lock:
            state = self._attempts.get(key)
            if state:
                return state.model_copy(deep=True)
            return EventAttemptState(dedup_key=key)


notification_policy = NotificationPolicyEngine()
