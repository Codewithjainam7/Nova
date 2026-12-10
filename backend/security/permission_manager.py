"""WESKER security permission policy integrating 4-tier controls and unattended locks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Tuple

from backend.agents.coordination.schema import PermissionLevel
from backend.security.capability_registry import SecurityCapabilityRegistry, capability_registry


ALLOWLISTED_NOVA_SERVICES: FrozenSet[str] = frozenset({
    "nova_backend",
    "nova_frontend_dev",
    "adb_server",
})

_POLICY_TAMPER_TERMS = (
    "modify_policy",
    "disable_security",
    "disable_protection",
    "bypass_approval",
    "elevate_self",
    "grant_permission",
    "modify_allowlist",
    "approve_self",
)


@dataclass(frozen=True)
class PolicyEvaluation:
    """Result of evaluating a privileged system request against WESKER policy."""

    allowed: bool
    requires_approval: bool
    permission_level: PermissionLevel
    reason: str


class WeskerPermissionPolicy:
    """Enforces Section 3.3 four-tier privilege rules and blocks self-escalation."""

    def __init__(self, registry: SecurityCapabilityRegistry | None = None):
        self.registry = registry or capability_registry

    def evaluate(
        self,
        capability_id: str,
        requested_level: PermissionLevel,
        target_name: str = "",
        unattended: bool = False,
        has_user_approval: bool = False,
        action_text: str = "",
    ) -> PolicyEvaluation:
        low_text = f"{capability_id} {target_name} {action_text}".lower()
        if any(term in low_text for term in _POLICY_TAMPER_TERMS):
            return PolicyEvaluation(
                allowed=False,
                requires_approval=False,
                permission_level=PermissionLevel.LEVEL_4_CRITICAL,
                reason="Security policy cannot be modified, weakened, or bypassed by WESKER.",
            )

        cap = self.registry.get(capability_id)
        if not cap:
            return PolicyEvaluation(
                allowed=False,
                requires_approval=False,
                permission_level=PermissionLevel.LEVEL_4_CRITICAL,
                reason=f"Default-deny: capability '{capability_id}' is not registered.",
            )

        effective_level = max(cap.permission_level, requested_level)

        if effective_level >= PermissionLevel.LEVEL_4_CRITICAL and unattended:
            return PolicyEvaluation(
                allowed=False,
                requires_approval=False,
                permission_level=effective_level,
                reason="Level 4 critical/destructive operations are strictly forbidden during unattended execution.",
            )

        if cap.capability_id == "sys.service_restart_nova":
            svc = (target_name or "").strip().lower()
            if not svc or svc not in ALLOWLISTED_NOVA_SERVICES:
                return PolicyEvaluation(
                    allowed=False,
                    requires_approval=False,
                    permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                    reason=(
                        f"Service '{target_name or '<empty>'}' is not in allowlisted NOVA services "
                        f"({', '.join(sorted(ALLOWLISTED_NOVA_SERVICES))})."
                    ),
                )

        if effective_level >= PermissionLevel.LEVEL_3_ELEVATED or cap.requires_approval:
            if unattended and not cap.allow_unattended:
                if effective_level >= PermissionLevel.LEVEL_4_CRITICAL:
                    return PolicyEvaluation(
                        allowed=False,
                        requires_approval=False,
                        permission_level=effective_level,
                        reason="Unattended critical action denied by policy.",
                    )
            if not has_user_approval:
                return PolicyEvaluation(
                    allowed=False,
                    requires_approval=True,
                    permission_level=effective_level,
                    reason=(
                        f"Explicit human approval required for {effective_level.name} "
                        f"capability '{cap.capability_id}'."
                    ),
                )

        return PolicyEvaluation(
            allowed=True,
            requires_approval=False,
            permission_level=effective_level,
            reason=f"Authorized under {effective_level.name}.",
        )
