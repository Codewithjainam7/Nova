"""Event source verification & priority recommendation classifier (Section 8)."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Set, Tuple

from pydantic import BaseModel

from backend.events.event_bus import EventPriority, EventSource, NovaEvent


class ClassificationResult(BaseModel):
    event: NovaEvent
    recommended_priority: EventPriority
    source_verified: bool
    verification_reason: str
    classification_reason: str
    dedup_key: str


class EventClassifier:
    """Verifies event provenance and recommends priority without overriding policy."""

    TRUSTED_EMITTERS: Dict[EventSource, Set[str]] = {
        EventSource.MISSION: {"ada_orchestrator", "shared_mission_store", "mission_runner"},
        EventSource.ANTIGRAVITY: {"antigravity_adapter", "verification_engine", "git_manager", "ada_orchestrator"},
        EventSource.APPROVAL: {"approval_manager", "permission_manager", "ada_orchestrator"},
        EventSource.SECURITY: {"wesker_specialist", "secret_scanner", "command_policy", "remote_auth", "approval_manager"},
        EventSource.SYSTEM_HEALTH: {"wesker_specialist", "health_monitor", "kernel", "focus_shield"},
        EventSource.PHONE_NOTIFICATION: {"notification_watcher", "messaging_hub"},
        EventSource.CALENDAR: {"google_calendar", "outlook_calendar", "caldav_provider", "calendar_sync"},
    }

    CRITICAL_TYPES = {
        "secret_exposed",
        "policy_bypass_attempt",
        "auth_lockout",
        "security_incident",
        "intrusion_detected",
        "critical_system_failure",
        "service_crashed_unrecoverable",
    }

    HIGH_TYPES = {
        "mission_blocked",
        "mission_failed",
        "approval_required",
        "antigravity_test_failed",
        "antigravity_build_failed",
        "antigravity_push_blocked",
        "user_decision_required",
        "imminent_meeting",
    }

    NORMAL_TYPES = {
        "mission_completed",
        "antigravity_completed",
        "antigravity_pushed",
        "meeting_reminder",
        "phone_notification",
        "system_warning",
    }

    LOW_TYPES = {
        "mission_started",
        "mission_progress",
        "antigravity_progress",
        "telemetry_update",
        "heartbeat",
        "routine_log",
    }

    @staticmethod
    def _parse_iso(ts_str: str) -> Optional[datetime]:
        if not ts_str or not isinstance(ts_str, str):
            return None
        try:
            clean = ts_str.strip()
            if clean.endswith("Z"):
                clean = clean[:-1] + "+00:00"
            dt = datetime.fromisoformat(clean)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None

    @classmethod
    def verify_source(
        cls,
        source: EventSource,
        emitter: str,
        title: str,
        mission_id: Optional[str],
        metadata: Dict[str, Any],
        explicit_verified: Optional[bool] = None,
    ) -> Tuple[bool, str]:
        if explicit_verified is False:
            return False, "Explicitly marked unverified by caller."

        em = (emitter or "").strip().lower()
        trusted_set = cls.TRUSTED_EMITTERS.get(source, set())
        if em not in trusted_set:
            return False, f"Untrusted or unknown emitter '{em or 'empty'}' for source '{source.value}'."

        if source == EventSource.CALENDAR:
            if not metadata.get("calendar_connected", True):
                return False, "No verified calendar integration connected."
            provider = str(metadata.get("provider", "")).strip().lower()
            cal_id = str(metadata.get("calendar_event_id", "")).strip()
            start_dt = cls._parse_iso(str(metadata.get("start_time", "")))
            if not (provider and cal_id and start_dt and title.strip()):
                return False, "Incomplete or synthetic calendar event metadata; refusing fabricated urgency."
            return True, f"Verified calendar event '{cal_id}' from {provider}."

        if source == EventSource.SECURITY:
            if not any(metadata.get(k) for k in ("findings", "exit_code", "incident_id", "client_ip", "evidence", "rule")):
                return False, "Security event missing concrete evidence fields."
            return True, f"Verified security emitter '{em}'."

        if source == EventSource.SYSTEM_HEALTH:
            if not any(metadata.get(k) is not None for k in ("metric", "service", "exit_code", "status", "evidence")):
                return False, "System health event missing telemetry or check evidence."
            return True, f"Verified system health emitter '{em}'."

        if source == EventSource.PHONE_NOTIFICATION:
            if not (metadata.get("signature") or metadata.get("sender")):
                return False, "Phone notification missing sender/signature provenance."
            return True, f"Verified phone watcher emitter '{em}'."

        if source in (EventSource.MISSION, EventSource.ANTIGRAVITY, EventSource.APPROVAL):
            if not (mission_id or metadata.get("approval_id") or metadata.get("workflow_id")):
                return False, f"{source.value} event missing mission_id/approval_id reference."
            return True, f"Verified internal emitter '{em}'."

        return False, "Unsupported event source."

    @classmethod
    def build_dedup_key(
        cls,
        source: EventSource,
        event_type: str,
        title: str,
        mission_id: Optional[str],
        metadata: Dict[str, Any],
        custom_dedup_key: str = "",
    ) -> str:
        if custom_dedup_key.strip():
            return custom_dedup_key.strip()
        anchor = (
            metadata.get("incident_id")
            or metadata.get("approval_id")
            or metadata.get("calendar_event_id")
            or metadata.get("signature")
            or mission_id
            or hashlib.sha256(f"{source.value}:{event_type}:{title.strip().lower()}".encode("utf-8")).hexdigest()[:12]
        )
        return f"{source.value}:{event_type}:{anchor}"

    @classmethod
    def classify(
        cls,
        source: EventSource | str,
        event_type: str,
        title: str,
        summary: str = "",
        mission_id: Optional[str] = None,
        emitter: str = "system",
        severity: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        dedup_key: str = "",
        explicit_verified: Optional[bool] = None,
        now_dt: Optional[datetime] = None,
    ) -> ClassificationResult:
        src = source if isinstance(source, EventSource) else EventSource(str(source).strip().lower())
        et = (event_type or "").strip().lower()
        sev = (severity or "").strip().lower()
        meta = dict(metadata or {})

        verified, verify_reason = cls.verify_source(
            source=src,
            emitter=emitter,
            title=title,
            mission_id=mission_id,
            metadata=meta,
            explicit_verified=explicit_verified,
        )

        # Recommend priority from concrete signal, while clearly documenting why
        rec_prio = EventPriority.NORMAL
        cls_reason = "Standard operational event."

        if et in cls.LOW_TYPES or sev == "low":
            rec_prio = EventPriority.LOW
            cls_reason = f"Routine progress or low-severity telemetry ({et})."
        elif src == EventSource.SECURITY and (et in cls.CRITICAL_TYPES or sev == "critical"):
            rec_prio = EventPriority.CRITICAL
            cls_reason = f"Security incident classified Critical ({et})."
        elif src == EventSource.SYSTEM_HEALTH and (et in cls.CRITICAL_TYPES or sev == "critical"):
            rec_prio = EventPriority.CRITICAL
            cls_reason = f"Critical system-health failure ({et})."
        elif et in cls.HIGH_TYPES or sev == "high":
            rec_prio = EventPriority.HIGH
            cls_reason = f"Blocked work, failure, or user decision required ({et})."
        elif src == EventSource.CALENDAR:
            start_dt = cls._parse_iso(str(meta.get("start_time", "")))
            ref_now = now_dt or datetime.now(timezone.utc)
            if ref_now.tzinfo is None:
                ref_now = ref_now.replace(tzinfo=timezone.utc)
            if start_dt is not None:
                delta_min = (start_dt - ref_now).total_seconds() / 60.0
                lead = float(meta.get("imminent_minutes", 15.0))
                if -2.0 <= delta_min <= lead:
                    rec_prio = EventPriority.HIGH
                    cls_reason = f"Verified meeting starts in {delta_min:.1f} minute(s)."
                elif delta_min > lead:
                    rec_prio = EventPriority.NORMAL
                    cls_reason = f"Upcoming calendar reminder ({delta_min:.1f} min away)."
                else:
                    rec_prio = EventPriority.LOW
                    cls_reason = "Past calendar event notification."
            else:
                rec_prio = EventPriority.LOW
                cls_reason = "Unverified calendar event downgraded to Low."
        elif src == EventSource.PHONE_NOTIFICATION:
            if bool(meta.get("is_vip")) or bool(meta.get("is_urgent")):
                rec_prio = EventPriority.HIGH
                cls_reason = "Important VIP or urgent phone notification."
            elif bool(meta.get("is_promo")):
                rec_prio = EventPriority.LOW
                cls_reason = "Promotional phone notification kept silent."
            else:
                rec_prio = EventPriority.NORMAL
                cls_reason = "Standard phone notification."
        elif et in cls.NORMAL_TYPES:
            rec_prio = EventPriority.NORMAL
            cls_reason = f"Useful milestone or completion event ({et})."

        computed_dedup = cls.build_dedup_key(src, et, title, mission_id, meta, dedup_key)

        event = NovaEvent(
            source=src,
            event_type=et,
            title=title.strip(),
            summary=summary.strip(),
            mission_id=mission_id,
            emitter=(emitter or "").strip().lower(),
            source_verified=verified,
            verification_reason=verify_reason,
            dedup_key=computed_dedup,
            severity=sev or rec_prio.value,
            recommended_priority=rec_prio,
            metadata=meta,
        )
        return ClassificationResult(
            event=event,
            recommended_priority=rec_prio,
            source_verified=verified,
            verification_reason=verify_reason,
            classification_reason=cls_reason,
            dedup_key=computed_dedup,
        )
