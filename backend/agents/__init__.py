"""NOVA Autonomous AI Architecture package."""

from typing import TYPE_CHECKING

from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    CommunicationMatrix,
    DelegationTask,
    ExternalEngineId,
    MissionRecord,
    MissionStatus,
    PermissionLevel,
    ToolScope,
    VerificationBlock,
)

if TYPE_CHECKING:
    from backend.agents.orchestrator.ada import ADAOrchestrator


def __getattr__(name: str):
    if name == "ADAOrchestrator":
        from backend.agents.orchestrator.ada import ADAOrchestrator

        return ADAOrchestrator
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "ADAOrchestrator",
    "AgentId",
    "AgentResultSchema",
    "CommunicationMatrix",
    "DelegationTask",
    "ExternalEngineId",
    "MissionRecord",
    "MissionStatus",
    "PermissionLevel",
    "ToolScope",
    "VerificationBlock",
]
