"""NOVA Phase 3 Security & Diagnostics package for WESKER."""

from backend.security.approval_manager import SecurityApprovalManager
from backend.security.capability_registry import (
    SecurityCapabilityRegistry,
    SystemCapabilityDescriptor,
    capability_registry,
)
from backend.security.command_policy import CommandPolicyEngine, StructuredCommandPlan, validate_working_directory
from backend.security.permission_manager import (
    ALLOWLISTED_NOVA_SERVICES,
    PolicyEvaluation,
    WeskerPermissionPolicy,
)

__all__ = [
    "ALLOWLISTED_NOVA_SERVICES",
    "CommandPolicyEngine",
    "PolicyEvaluation",
    "SecurityApprovalManager",
    "SecurityCapabilityRegistry",
    "StructuredCommandPlan",
    "SystemCapabilityDescriptor",
    "WeskerPermissionPolicy",
    "capability_registry",
    "validate_working_directory",
]
