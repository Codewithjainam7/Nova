"""Coordination layer for NOVA's Three-Agent Architecture."""

from backend.agents.coordination.agent_registry import (
    DEFAULT_AUTHORITIES,
    AgentAuthorityProfile,
    ThreeAgentRegistry,
)
from backend.agents.coordination.delegation import (
    AuthorityViolationError,
    DelegationCoordinator,
)
from backend.agents.coordination.mission_reports import MissionReportBuilder
from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    ApprovalRequestRecord,
    CommunicationMatrix,
    CompletionTier,
    DelegationTask,
    ExternalEngineId,
    MissionCheckpoint,
    MissionRecord,
    MissionStatus,
    PermissionLevel,
    ToolScope,
    VerificationBlock,
    parse_untrusted_agent_result,
)
from backend.agents.coordination.shared_context import SharedMissionStore

__all__ = [
    "AgentAuthorityProfile",
    "AgentId",
    "AgentResultSchema",
    "ApprovalRequestRecord",
    "AuthorityViolationError",
    "CommunicationMatrix",
    "CompletionTier",
    "DEFAULT_AUTHORITIES",
    "DelegationCoordinator",
    "DelegationTask",
    "ExternalEngineId",
    "MissionCheckpoint",
    "MissionRecord",
    "MissionReportBuilder",
    "MissionStatus",
    "PermissionLevel",
    "SharedMissionStore",
    "ThreeAgentRegistry",
    "ToolScope",
    "VerificationBlock",
    "parse_untrusted_agent_result",
]
