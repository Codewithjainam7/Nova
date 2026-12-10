"""Shared typed event bus extending backend.core.events for mission & system intelligence."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from backend.core.events import event_bus as legacy_event_bus
from backend.core.logger import app_logger


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EventSource(str, Enum):
    MISSION = "mission"
    ANTIGRAVITY = "antigravity"
    APPROVAL = "approval"
    CALENDAR = "calendar"
    PHONE_NOTIFICATION = "phone_notification"
    SECURITY = "security"
    SYSTEM_HEALTH = "system_health"


class EventPriority(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class EventActionType(str, Enum):
    CALL = "call"
    PUSH = "push"
    DESKTOP = "desktop"
    LOG = "log"
    SUPPRESSED = "suppressed"


class NovaEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:12]}")
    source: EventSource
    event_type: str
    title: str
    summary: str = ""
    mission_id: Optional[str] = None
    emitter: str = "system"
    source_verified: bool = False
    verification_reason: str = ""
    dedup_key: str = ""
    severity: str = ""
    recommended_priority: EventPriority = EventPriority.NORMAL
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=_utc_now_iso)


class EventRoutingRecord(BaseModel):
    event: NovaEvent
    decision: Optional[Dict[str, Any]] = None
    call_id: Optional[str] = None
    recorded_at: str = Field(default_factory=_utc_now_iso)


class NovaEventBus:
    """Typed persistent event bus built on top of backend.core.events.event_bus."""

    def __init__(
        self,
        store_path: Optional[str] = None,
        max_records: int = 500,
    ):
        default_dir = Path(os.path.expanduser("~/.ada"))
        self.store_path = Path(store_path) if store_path else (default_dir / "event_intelligence.json")
        self.max_records = max_records
        self._lock = threading.RLock()
        self._subscribers: Dict[str, List[Callable[[EventRoutingRecord], Any]]] = {}
        self._records: List[EventRoutingRecord] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.store_path.exists():
                return
            try:
                raw = json.loads(self.store_path.read_text(encoding="utf-8"))
                items = raw.get("records", []) if isinstance(raw, dict) else []
                loaded: List[EventRoutingRecord] = []
                for item in items[-self.max_records:]:
                    try:
                        loaded.append(EventRoutingRecord.model_validate(item))
                    except Exception:
                        continue
                self._records = loaded
            except Exception as e:
                app_logger.warning(f"[NovaEventBus] Failed to load event store: {e}")

    def _persist(self) -> None:
        with self._lock:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store_path.with_suffix(".tmp")
            payload = {
                "updated_at": _utc_now_iso(),
                "records": [r.model_dump() for r in self._records[-self.max_records:]],
            }
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.store_path)

    def subscribe(self, topic: str, callback: Callable[[EventRoutingRecord], Any]) -> None:
        with self._lock:
            self._subscribers.setdefault(topic, []).append(callback)

    def unsubscribe(self, topic: str, callback: Callable[[EventRoutingRecord], Any]) -> None:
        with self._lock:
            subs = self._subscribers.get(topic, [])
            if callback in subs:
                subs.remove(callback)

    async def publish_event(
        self,
        event: NovaEvent,
        decision: Optional[Dict[str, Any]] = None,
        call_id: Optional[str] = None,
    ) -> EventRoutingRecord:
        record = EventRoutingRecord(
            event=event,
            decision=decision,
            call_id=call_id,
        )
        with self._lock:
            self._records.append(record)
            if len(self._records) > self.max_records:
                self._records = self._records[-self.max_records:]
            self._persist()
            topic_specific = list(self._subscribers.get(f"{event.source.value}.{event.event_type}", []))
            source_wildcard = list(self._subscribers.get(f"{event.source.value}.*", []))
            global_subs = list(self._subscribers.get("*", []))

        callbacks = topic_specific + source_wildcard + global_subs
        tasks = []
        for cb in callbacks:
            try:
                if asyncio.iscoroutinefunction(cb):
                    tasks.append(asyncio.create_task(cb(record)))
                else:
                    cb(record)
            except Exception as e:
                app_logger.warning(f"[NovaEventBus] Subscriber error: {e}")
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        # Bridge cleanly into legacy EventBus without duplicating pub/sub transport
        try:
            prio_int = {
                EventPriority.CRITICAL: 4,
                EventPriority.HIGH: 3,
                EventPriority.NORMAL: 2,
                EventPriority.LOW: 1,
            }.get(event.recommended_priority, 1)
            await legacy_event_bus.publish(
                f"nova.{event.source.value}.{event.event_type}",
                payload=record.model_dump(),
                priority=prio_int,
            )
            await legacy_event_bus.publish("nova.event", payload=record.model_dump(), priority=prio_int)
        except Exception as e:
            app_logger.debug(f"[NovaEventBus] Legacy bus forward notice: {e}")

        return record

    def update_record_call(self, event_id: str, call_id: str) -> Optional[EventRoutingRecord]:
        with self._lock:
            for rec in reversed(self._records):
                if rec.event.event_id == event_id:
                    rec.call_id = call_id
                    self._persist()
                    return rec
        return None

    def list_events(
        self,
        limit: int = 50,
        source: Optional[str] = None,
        priority: Optional[str] = None,
    ) -> List[EventRoutingRecord]:
        with self._lock:
            items = list(reversed(self._records))
        if source:
            items = [r for r in items if r.event.source.value == source]
        if priority:
            items = [r for r in items if r.event.recommended_priority.value == priority]
        return items[: max(1, limit)]

    def get_event(self, event_id: str) -> Optional[EventRoutingRecord]:
        with self._lock:
            for rec in reversed(self._records):
                if rec.event.event_id == event_id:
                    return rec
        return None


nova_event_bus = NovaEventBus()
