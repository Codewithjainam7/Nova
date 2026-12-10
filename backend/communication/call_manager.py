"""ADA Priority Call Lifecycle Manager, History Store & Event Integration."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.logger import app_logger
from backend.events.event_bus import EventPriority, NovaEvent, NovaEventBus, nova_event_bus
from backend.events.notification_policy import NotificationPolicyEngine, PolicyDecision, notification_policy
from backend.communication.android_bridge import AndroidCompanionBridge, PushDeliveryResult, android_bridge
from backend.communication.voice_stream import VoiceCallSession


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CallStatus(str, Enum):
    INITIATING = "initiating"
    RINGING = "ringing"
    ACTIVE = "active"
    COMPLETED = "completed"
    DECLINED = "declined"
    MISSED = "missed"
    FAILED = "failed"
    ENDED = "ended"


class CallRecord(BaseModel):
    call_id: str = Field(default_factory=lambda: f"call_{uuid.uuid4().hex[:12]}")
    event_id: Optional[str] = None
    dedup_key: str = ""
    mission_id: Optional[str] = None
    initiator_agent: str = "ada"
    device_id: Optional[str] = None
    priority: str = EventPriority.HIGH.value
    reason: str
    summary: str = ""
    status: CallStatus = CallStatus.INITIATING
    outcome_summary: str = ""
    muted: bool = False
    interrupted_count: int = 0
    retry_number: int = 0
    webrtc_connected: bool = False
    acknowledged: bool = False
    fcm_delivery: Optional[Dict[str, Any]] = None
    transcript: List[Dict[str, str]] = Field(default_factory=list)
    created_at: str = Field(default_factory=_utc_now_iso)
    answered_at: Optional[str] = None
    ended_at: Optional[str] = None


class CallManager:
    """
    Controls ADA-initiated outgoing companion app calls, binds WebRTC/WS voice sessions,
    tracks missed/declined/completed history, and enforces Section 4 & Section 8 rules.
    """

    ALLOWED_CALL_INITIATORS = {"ada", "user_test"}

    def __init__(
        self,
        history_path: Optional[str] = None,
        policy_engine: Optional[NotificationPolicyEngine] = None,
        event_bus: Optional[NovaEventBus] = None,
        bridge: Optional[AndroidCompanionBridge] = None,
    ):
        default_dir = Path(os.path.expanduser("~/.ada"))
        self.history_path = Path(history_path) if history_path else (default_dir / "call_history.json")
        self.policy_engine = policy_engine or notification_policy
        self.event_bus = event_bus or nova_event_bus
        self.bridge = bridge or android_bridge
        self._lock = threading.RLock()
        self._calls: Dict[str, CallRecord] = {}
        self._sessions: Dict[str, VoiceCallSession] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.history_path.exists():
                return
            try:
                raw = json.loads(self.history_path.read_text(encoding="utf-8"))
                items = raw.get("calls", []) if isinstance(raw, dict) else []
                for item in items[-250:]:
                    try:
                        rec = CallRecord.model_validate(item)
                        self._calls[rec.call_id] = rec
                    except Exception:
                        continue
            except Exception as e:
                app_logger.warning(f"[CallManager] Failed to load call history: {e}")

    def _persist(self) -> None:
        with self._lock:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.history_path.with_suffix(".tmp")
            ordered = list(self._calls.values())[-250:]
            payload = {
                "updated_at": _utc_now_iso(),
                "calls": [c.model_dump() for c in ordered],
            }
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.history_path)

    async def process_event(
        self,
        event: NovaEvent,
        *,
        now_ts: Optional[float] = None,
        now_dt: Optional[datetime] = None,
        busy_mode: Optional[bool] = None,
        device_id: Optional[str] = None,
        fcm_sender=None,
    ) -> Dict[str, Any]:
        """Evaluates a classified NovaEvent under deterministic policy and rings only if permitted."""
        decision: PolicyDecision = self.policy_engine.evaluate(
            event,
            now_ts=now_ts,
            now_dt=now_dt,
            busy_mode=busy_mode,
        )
        rec = await self.event_bus.publish_event(event, decision=decision.model_dump())

        call_rec: Optional[CallRecord] = None
        if decision.call_permitted:
            call_rec = await self.initiate_call(
                reason=event.title,
                summary=event.summary,
                priority=event.recommended_priority.value,
                event_id=event.event_id,
                dedup_key=event.dedup_key,
                mission_id=event.mission_id,
                initiator="ada",
                device_id=device_id,
                now_ts=now_ts,
                fcm_sender=fcm_sender,
            )
            self.event_bus.update_record_call(rec.event.event_id, call_rec.call_id)

        return {
            "event": rec.event.model_dump(),
            "decision": decision.model_dump(),
            "call": call_rec.model_dump() if call_rec else None,
        }

    async def initiate_call(
        self,
        reason: str,
        summary: str = "",
        *,
        priority: str = EventPriority.HIGH.value,
        event_id: Optional[str] = None,
        dedup_key: Optional[str] = None,
        mission_id: Optional[str] = None,
        initiator: str = "ada",
        device_id: Optional[str] = None,
        now_ts: Optional[float] = None,
        fcm_sender=None,
    ) -> CallRecord:
        init_low = (initiator or "").strip().lower()
        if init_low not in self.ALLOWED_CALL_INITIATORS:
            raise PermissionError(
                f"Agent '{initiator}' is not permitted to contact the user directly; only ADA may initiate calls."
            )

        clean_dedup = (dedup_key or f"call:{reason.strip().lower()[:64]}").strip()
        attempt_state = self.policy_engine.record_call_attempt(clean_dedup, now_ts=now_ts)

        record = CallRecord(
            event_id=event_id,
            dedup_key=clean_dedup,
            mission_id=mission_id,
            initiator_agent=init_low,
            device_id=device_id,
            priority=priority,
            reason=reason.strip(),
            summary=summary.strip(),
            status=CallStatus.RINGING,
            retry_number=max(0, attempt_state.attempts - 1),
        )

        with self._lock:
            self._calls[record.call_id] = record
            self._persist()

        delivery: PushDeliveryResult = await self.bridge.send_incoming_call_signal(
            call_payload={
                "call_id": record.call_id,
                "priority": record.priority,
                "reason": record.reason,
                "summary": record.summary,
                "mission_id": record.mission_id,
                "ws_path": f"/ws/call/{record.call_id}",
            },
            target_device_id=device_id,
            fcm_sender=fcm_sender,
        )

        with self._lock:
            record.fcm_delivery = delivery.model_dump()
            self._calls[record.call_id] = record
            self._persist()

        return record.model_copy(deep=True)

    def get_call(self, call_id: str) -> Optional[CallRecord]:
        with self._lock:
            c = self._calls.get(call_id)
            return c.model_copy(deep=True) if c else None

    def list_calls(self, limit: int = 50, status: Optional[str] = None) -> List[CallRecord]:
        with self._lock:
            items = list(reversed(list(self._calls.values())))
        if status:
            items = [c for c in items if c.status.value == status]
        return [c.model_copy(deep=True) for c in items[: max(1, limit)]]

    def get_or_create_session(
        self,
        call_id: str,
        *,
        stt_fn=None,
        reply_fn=None,
        tts_fn=None,
    ) -> Optional[VoiceCallSession]:
        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            sess = self._sessions.get(call_id)
            if sess is None:
                sess = VoiceCallSession(
                    call_id=call_id,
                    reason=rec.reason,
                    summary=rec.summary,
                    stt_fn=stt_fn,
                    reply_fn=reply_fn,
                    tts_fn=tts_fn,
                )
                self._sessions[call_id] = sess
            return sess

    async def answer_call(
        self,
        call_id: str,
        *,
        device_id: Optional[str] = None,
        stt_fn=None,
        reply_fn=None,
        tts_fn=None,
        now_ts: Optional[float] = None,
    ) -> Optional[CallRecord]:
        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            if rec.status in (CallStatus.DECLINED, CallStatus.MISSED, CallStatus.COMPLETED, CallStatus.ENDED):
                return rec.model_copy(deep=True)
            rec.status = CallStatus.ACTIVE
            rec.answered_at = _utc_now_iso()
            rec.acknowledged = True
            if device_id:
                rec.device_id = device_id
            self._calls[call_id] = rec
            self._persist()

        self.get_or_create_session(call_id, stt_fn=stt_fn, reply_fn=reply_fn, tts_fn=tts_fn)
        if rec.dedup_key:
            self.policy_engine.record_call_outcome(rec.dedup_key, "answered", acknowledged=True, now_ts=now_ts)
        await self.bridge.broadcast_call_update(rec.model_dump())
        return rec.model_copy(deep=True)

    async def decline_call(
        self,
        call_id: str,
        reason: str = "Declined by user",
        acknowledge: bool = True,
        now_ts: Optional[float] = None,
    ) -> Optional[CallRecord]:
        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            rec.status = CallStatus.DECLINED
            rec.ended_at = _utc_now_iso()
            rec.acknowledged = bool(acknowledge)
            rec.outcome_summary = f"Call declined ({reason}). Reason: {rec.reason}"
            self._calls[call_id] = rec
            self._persist()

        if rec.dedup_key:
            self.policy_engine.record_call_outcome(
                rec.dedup_key,
                "declined",
                acknowledged=acknowledge,
                now_ts=now_ts,
            )
        await self.bridge.broadcast_call_update(rec.model_dump())
        return rec.model_copy(deep=True)

    async def mark_missed(
        self,
        call_id: str,
        reason: str = "No answer before ring timeout",
        now_ts: Optional[float] = None,
    ) -> Optional[CallRecord]:
        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            if rec.status == CallStatus.ACTIVE:
                return rec.model_copy(deep=True)
            rec.status = CallStatus.MISSED
            rec.ended_at = _utc_now_iso()
            rec.outcome_summary = f"Missed call ({reason}). Reason: {rec.reason}"
            self._calls[call_id] = rec
            self._persist()

        if rec.dedup_key:
            self.policy_engine.record_call_outcome(rec.dedup_key, "missed", acknowledged=False, now_ts=now_ts)
        await self.bridge.broadcast_call_update(rec.model_dump())
        return rec.model_copy(deep=True)

    async def end_call(
        self,
        call_id: str,
        ended_by: str = "user",
        now_ts: Optional[float] = None,
    ) -> Optional[CallRecord]:
        sess = self._sessions.pop(call_id, None)
        transcript: List[Dict[str, str]] = []
        interrupted_count = 0
        webrtc_connected = False
        if sess is not None:
            transcript = sess.transcript
            interrupted_count = sess.interrupted_count
            webrtc_connected = sess.webrtc.connected
            await sess.close()

        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            if rec.status in (CallStatus.ACTIVE, CallStatus.RINGING, CallStatus.INITIATING):
                rec.status = CallStatus.COMPLETED if rec.answered_at else CallStatus.ENDED
            rec.ended_at = _utc_now_iso()
            rec.transcript = transcript or rec.transcript
            rec.interrupted_count = max(rec.interrupted_count, interrupted_count)
            rec.webrtc_connected = rec.webrtc_connected or webrtc_connected
            rec.acknowledged = True
            last_user = next((t["text"] for t in reversed(rec.transcript) if t.get("role") == "user"), "")
            turns = len(rec.transcript)
            rec.outcome_summary = (
                f"Call {rec.status.value} (ended by {ended_by}). Reason: {rec.reason}. "
                f"Turns: {turns}." + (f" Last user input: {last_user[:140]}" if last_user else "")
            )
            self._calls[call_id] = rec
            self._persist()

        if rec.dedup_key:
            self.policy_engine.record_call_outcome(rec.dedup_key, "completed", acknowledged=True, now_ts=now_ts)
        await self.bridge.broadcast_call_update(rec.model_dump())
        return rec.model_copy(deep=True)

    def set_muted(self, call_id: str, muted: bool) -> Optional[CallRecord]:
        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            rec.muted = bool(muted)
            self._calls[call_id] = rec
            sess = self._sessions.get(call_id)
            if sess:
                sess.set_muted(muted)
            self._persist()
            return rec.model_copy(deep=True)

    def interrupt_call(self, call_id: str) -> Optional[CallRecord]:
        with self._lock:
            rec = self._calls.get(call_id)
            if not rec:
                return None
            sess = self._sessions.get(call_id)
            if sess:
                sess.interrupt()
                rec.interrupted_count = sess.interrupted_count
            else:
                rec.interrupted_count += 1
            self._calls[call_id] = rec
            self._persist()
            return rec.model_copy(deep=True)


call_manager = CallManager()
