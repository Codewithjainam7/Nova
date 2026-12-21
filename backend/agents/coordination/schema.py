"""Core schemas, mission state lifecycle, authority matrix, and untrusted-output validation."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from enum import Enum, IntEnum
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field, ValidationError


class AgentId(str, Enum):
    """Canonical internal NOVA agent identifiers."""

    ADA = "ada"
    LEON = "leon"
    WESKER = "wesker"
    DIMITRESCU = "dimitrescu"


class ExternalEngineId(str, Enum):
    """External execution engine identifiers (not permanent personas)."""

    ANTIGRAVITY = "antigravity"


class PermissionLevel(IntEnum):
    """Four-tier privilege model specified in Section 3.3."""

    LEVEL_1_READ_ONLY = 1
    LEVEL_2_ROUTINE = 2
    LEVEL_3_ELEVATED = 3
    LEVEL_4_CRITICAL = 4


class ToolScope(str, Enum):
    """Least-privilege capability domains assignable per agent."""

    ORCHESTRATION = "orchestration"
    MEMORY = "memory"
    USER_COMMUNICATION = "user_communication"
    RESEARCH = "research"
    BROWSER = "browser"
    FILES_SCOPED = "files_scoped"
    PROJECT_TRACKING = "project_tracking"
    DOCS_DRAFTING = "docs_drafting"
    WINDOWS_READONLY = "windows_readonly"
    WINDOWS_SERVICE_ALLOWLIST = "windows_service_allowlist"
    WINDOWS_ELEVATED = "windows_elevated"
    SECURITY_AUDIT = "security_audit"
    GUI_OBSERVE = "gui_observe"
    GUI_CONTROL = "gui_control"
    SOFTWARE_AUTOMATION = "software_automation"
    SOFTWARE_INSTALL = "software_install"


class MissionStatus(str, Enum):
    """Persistent shared mission lifecycle statuses (Section 6)."""

    ASSIGNED = "assigned"
    PLANNING = "planning"
    RUNNING = "running"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    PAUSED = "paused"
    AWAITING_APPROVAL = "awaiting_approval"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CompletionTier(str, Enum):
    """Independent verification maturity levels (Section 7)."""

    NONE = "none"
    AGENT_REPORTED = "agent_reported"
    TOOL_EXECUTED = "tool_executed"
    VERIFIED = "verified"


class VerificationBlock(BaseModel):
    """Structured verification section attached to every agent result."""

    passed: bool = False
    evidence: List[str] = Field(default_factory=list)
    checks: List[Dict[str, Any]] = Field(default_factory=list)


class AgentResultSchema(BaseModel):
    """Standardized agent result payload matching Section 6 specification."""

    mission_id: str
    agent: str
    status: str
    summary: str
    findings: List[Any] = Field(default_factory=list)
    actions_performed: List[Any] = Field(default_factory=list)
    verification: VerificationBlock = Field(default_factory=VerificationBlock)
    approval_required: bool = False
    next_action: Optional[str] = None
    task_id: Optional[str] = None
    permission_level: PermissionLevel = PermissionLevel.LEVEL_1_READ_ONLY

    @classmethod
    def normalize_agent_label(cls, raw_agent: str) -> str:
        val = (raw_agent or "").strip().lower()
        aliases = {
            "ada": AgentId.ADA.value,
            "leon": AgentId.LEON.value,
            "wesker": AgentId.WESKER.value,
            "dimitrescu": AgentId.DIMITRESCU.value,
            "antigravity": ExternalEngineId.ANTIGRAVITY.value,
        }
        if val not in aliases:
            raise ValueError(f"Unknown agent identity '{raw_agent}'")
        return aliases[val]


def parse_untrusted_agent_result(
    raw_output: Any,
    expected_agent: Optional[str] = None,
    expected_mission_id: Optional[str] = None,
) -> AgentResultSchema:
    """Validates raw dict or JSON text from a specialist/model as untrusted input."""
    payload = raw_output
    if isinstance(raw_output, str):
        try:
            payload = json.loads(raw_output)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON agent report: {exc}") from exc

    if isinstance(payload, AgentResultSchema):
        result = payload
    elif isinstance(payload, dict):
        try:
            result = AgentResultSchema.model_validate(payload)
        except ValidationError as exc:
            raise ValueError(f"Agent report failed schema validation: {exc}") from exc
    else:
        raise ValueError(f"Unsupported agent report payload type: {type(raw_output).__name__}")

    normalized_agent = AgentResultSchema.normalize_agent_label(result.agent)
    result.agent = normalized_agent.upper()

    if expected_agent:
        expected_norm = AgentResultSchema.normalize_agent_label(expected_agent)
        if normalized_agent != expected_norm:
            raise ValueError(
                f"Agent identity mismatch: expected '{expected_norm}', got '{normalized_agent}'"
            )

    if expected_mission_id and result.mission_id != expected_mission_id:
        raise ValueError(
            f"Mission ID mismatch: expected '{expected_mission_id}', got '{result.mission_id}'"
        )

    valid_statuses = {s.value for s in MissionStatus}
    if result.status.lower().strip() not in valid_statuses:
        raise ValueError(f"Invalid agent report status '{result.status}'")
    result.status = result.status.lower().strip()

    return result


class DelegationTask(BaseModel):
    """Unit of work assigned by ADA to an internal specialist or ADA itself."""

    task_id: str = Field(default_factory=lambda: f"task_{uuid.uuid4().hex[:8]}")
    mission_id: str
    title: str
    description: str
    target_agent: AgentId
    intent: str = "general"
    required_tools: List[ToolScope] = Field(default_factory=list)
    requested_permission_level: PermissionLevel = PermissionLevel.LEVEL_1_READ_ONLY
    dependencies: List[str] = Field(default_factory=list)
    inputs: Dict[str, Any] = Field(default_factory=dict)
    acceptance_criteria: List[str] = Field(default_factory=list)
    max_retries: int = 2
    status: MissionStatus = MissionStatus.ASSIGNED


class ApprovalRequestRecord(BaseModel):
    """Tracked explicit human approval gate inside a mission."""

    approval_id: str = Field(default_factory=lambda: f"appr_{uuid.uuid4().hex[:8]}")
    mission_id: str
    task_id: Optional[str] = None
    requested_by_agent: str
    permission_level: PermissionLevel
    action_description: str
    expected_impact: str = ""
    status: str = "pending"  # pending | approved | rejected
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    resolved_at: Optional[str] = None
    resolved_by: Optional[str] = None


class MissionCheckpoint(BaseModel):
    """Immutable audit checkpoint saved as mission state advances."""

    checkpoint_id: str = Field(default_factory=lambda: f"cp_{uuid.uuid4().hex[:8]}")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: MissionStatus
    actor: str
    note: str
    data: Dict[str, Any] = Field(default_factory=dict)


class MissionRecord(BaseModel):
    """Persistent shared mission record (Section 6)."""

    mission_id: str = Field(default_factory=lambda: f"NOVA-{uuid.uuid4().hex[:6].upper()}")
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    created_by: str = "user"
    objective: str
    scope: str = "local"
    acceptance_criteria: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    workspace: str = ""
    assigned_agents: List[str] = Field(default_factory=lambda: [AgentId.ADA.value])
    dependencies: Dict[str, List[str]] = Field(default_factory=dict)
    priority: str = "normal"  # critical | high | normal | low
    deadline: Optional[str] = None
    permission_requirements: List[str] = Field(default_factory=list)
    status: MissionStatus = MissionStatus.ASSIGNED
    completion_tier: CompletionTier = CompletionTier.NONE
    tasks: List[DelegationTask] = Field(default_factory=list)
    checkpoints: List[MissionCheckpoint] = Field(default_factory=list)
    evidence: List[str] = Field(default_factory=list)
    approval_requests: List[ApprovalRequestRecord] = Field(default_factory=list)
    specialist_reports: List[AgentResultSchema] = Field(default_factory=list)
    final_report: Optional[Dict[str, Any]] = None
    paused_reason: Optional[str] = None
    error: Optional[str] = None


class CommunicationMatrix:
    """Deterministic communication & authority policy (Section 4)."""

    @staticmethod
    def check_channel(
        sender: str,
        recipient: str,
        via_ada_coordination: bool = False,
        is_structured_report: bool = False,
        allow_direct_specialist_user_contact: bool = False,
    ) -> Tuple[bool, str]:
        src = (sender or "").strip().lower()
        dst = (recipient or "").strip().lower()

        if src == "user":
            if dst == AgentId.ADA.value:
                return True, "User may always instruct ADA."
            return False, f"Policy blocks direct User -> {dst.upper()} dispatch by default; route via ADA."

        specialists = (AgentId.LEON.value, AgentId.WESKER.value, AgentId.DIMITRESCU.value)

        if src == AgentId.ADA.value:
            if dst in ("user", *specialists, ExternalEngineId.ANTIGRAVITY.value):
                return True, f"ADA may communicate with {dst}."
            return False, f"Unknown recipient '{recipient}'."

        if src in specialists:
            if dst == AgentId.ADA.value:
                if is_structured_report:
                    return True, f"{src.upper()} -> ADA structured report permitted."
                return False, f"{src.upper()} must report to ADA using a schema-valid structured report."
            if dst in specialists and dst != src:
                if via_ada_coordination:
                    return True, f"{src.upper()} -> {dst.upper()} coordination permitted via ADA."
                return False, f"Direct {src.upper()} -> {dst.upper()} communication blocked without ADA coordination."
            if dst == "user":
                if allow_direct_specialist_user_contact:
                    return True, f"Explicit user setting allows {src.upper()} -> User contact."
                return False, f"{src.upper()} cannot contact User directly; ADA is the sole default user interface."

        return False, f"Unrecognized communication channel {src} -> {dst}."
