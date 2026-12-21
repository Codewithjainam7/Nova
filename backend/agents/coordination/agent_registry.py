"""Canonical agent registry and least-privilege authority profiles wrapping AgentRouter."""

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

from backend.agents.coordination.schema import (
    AgentId,
    DelegationTask,
    PermissionLevel,
    ToolScope,
)
from backend.agents.personas import (
    ADA_PERSONA,
    DIMITRESCU_PERSONA,
    LEON_PERSONA,
    WESKER_PERSONA,
    PersonaProfile,
)
from backend.agents.router.core import AgentRouter
from backend.agents.router.health import AgentAvailabilityTracker, AgentHealthMonitor
from backend.agents.router.policy import AgentSelectionPolicy
from backend.agents.router.registry import AgentRegistry
from backend.agents.router.schema import (
    AgentDescriptor,
    AgentHealthStatus,
    RoutingContext,
    RoutingResult,
)


@dataclass(frozen=True)
class AgentAuthorityProfile:
    """Immutable execution privileges assigned to an agent (isolated from persona)."""

    agent_id: AgentId
    allowed_tools: FrozenSet[ToolScope]
    max_permission_level: PermissionLevel
    auto_execute_max_level: PermissionLevel
    can_contact_user_by_default: bool
    can_delegate: bool
    can_modify_own_policy: bool = False


DEFAULT_AUTHORITIES: Dict[AgentId, AgentAuthorityProfile] = {
    AgentId.ADA: AgentAuthorityProfile(
        agent_id=AgentId.ADA,
        allowed_tools=frozenset({
            ToolScope.ORCHESTRATION,
            ToolScope.MEMORY,
            ToolScope.USER_COMMUNICATION,
            ToolScope.PROJECT_TRACKING,
        }),
        max_permission_level=PermissionLevel.LEVEL_2_ROUTINE,
        auto_execute_max_level=PermissionLevel.LEVEL_2_ROUTINE,
        can_contact_user_by_default=True,
        can_delegate=True,
    ),
    AgentId.LEON: AgentAuthorityProfile(
        agent_id=AgentId.LEON,
        allowed_tools=frozenset({
            ToolScope.RESEARCH,
            ToolScope.BROWSER,
            ToolScope.FILES_SCOPED,
            ToolScope.PROJECT_TRACKING,
            ToolScope.DOCS_DRAFTING,
        }),
        max_permission_level=PermissionLevel.LEVEL_2_ROUTINE,
        auto_execute_max_level=PermissionLevel.LEVEL_2_ROUTINE,
        can_contact_user_by_default=False,
        can_delegate=False,
    ),
    AgentId.WESKER: AgentAuthorityProfile(
        agent_id=AgentId.WESKER,
        allowed_tools=frozenset({
            ToolScope.WINDOWS_READONLY,
            ToolScope.WINDOWS_SERVICE_ALLOWLIST,
            ToolScope.WINDOWS_ELEVATED,
            ToolScope.SECURITY_AUDIT,
        }),
        max_permission_level=PermissionLevel.LEVEL_4_CRITICAL,
        auto_execute_max_level=PermissionLevel.LEVEL_2_ROUTINE,
        can_contact_user_by_default=False,
        can_delegate=False,
    ),
    AgentId.DIMITRESCU: AgentAuthorityProfile(
        agent_id=AgentId.DIMITRESCU,
        allowed_tools=frozenset({
            ToolScope.GUI_OBSERVE,
            ToolScope.GUI_CONTROL,
            ToolScope.SOFTWARE_AUTOMATION,
            ToolScope.SOFTWARE_INSTALL,
            ToolScope.FILES_SCOPED,
            ToolScope.BROWSER,
        }),
        max_permission_level=PermissionLevel.LEVEL_3_ELEVATED,
        auto_execute_max_level=PermissionLevel.LEVEL_2_ROUTINE,
        can_contact_user_by_default=False,
        can_delegate=False,
    ),
}


class ThreeAgentRegistry:
    """Manages canonical `ada`, `leon`, `wesker`, and `dimitrescu` registrations over `AgentRouter`."""

    def __init__(self):
        self.router_registry = AgentRegistry()
        self.health_monitor = AgentHealthMonitor(self.router_registry)
        self.availability = AgentAvailabilityTracker(self.router_registry)
        self.policy = AgentSelectionPolicy(self.router_registry)
        self.router = AgentRouter(
            registry=self.router_registry,
            policy=self.policy,
            health_monitor=self.health_monitor,
            availability_tracker=self.availability,
        )
        self._personas: Dict[str, PersonaProfile] = {}
        self._authorities: Dict[str, AgentAuthorityProfile] = {}
        self._register_defaults()

    def _register_defaults(self):
        definitions = [
            (
                AgentId.ADA,
                ADA_PERSONA,
                DEFAULT_AUTHORITIES[AgentId.ADA],
                ["orchestration", "planning", "delegation", "verification", "briefing"],
                10,
            ),
            (
                AgentId.LEON,
                LEON_PERSONA,
                DEFAULT_AUTHORITIES[AgentId.LEON],
                ["research", "browser", "files_scoped", "project_tracking", "docs_drafting", "error_analysis"],
                8,
            ),
            (
                AgentId.WESKER,
                WESKER_PERSONA,
                DEFAULT_AUTHORITIES[AgentId.WESKER],
                ["windows_readonly", "windows_service_allowlist", "windows_elevated", "security_audit", "diagnostics"],
                9,
            ),
            (
                AgentId.DIMITRESCU,
                DIMITRESCU_PERSONA,
                DEFAULT_AUTHORITIES[AgentId.DIMITRESCU],
                ["skydive_observe", "skydive_gui_action", "install_software", "blender_script", "run_practical"],
                8,
            ),
        ]

        for agent_id, persona, auth, supported_tasks, priority in definitions:
            self._personas[agent_id.value] = persona
            self._authorities[agent_id.value] = auth
            descriptor = AgentDescriptor(
                agent_id=agent_id.value,
                name=persona.display_name,
                description=persona.role_title,
                supported_tasks=supported_tasks,
                capabilities=[scope.value for scope in sorted(auth.allowed_tools, key=lambda s: s.value)],
                priority=priority,
                health_status=AgentHealthStatus.HEALTHY,
                is_available=True,
            )
            self.router_registry.register(descriptor)

    def get_descriptor(self, agent_id: str) -> Optional[AgentDescriptor]:
        return self.router_registry.get_agent((agent_id or "").strip().lower())

    def get_persona(self, agent_id: str) -> Optional[PersonaProfile]:
        return self._personas.get((agent_id or "").strip().lower())

    def get_authority(self, agent_id: str) -> Optional[AgentAuthorityProfile]:
        return self._authorities.get((agent_id or "").strip().lower())

    def list_agents(self) -> List[Dict[str, object]]:
        items: List[Dict[str, object]] = []
        for desc in self.router_registry.get_all_agents():
            persona = self._personas.get(desc.agent_id)
            auth = self._authorities.get(desc.agent_id)
            items.append({
                "agent_id": desc.agent_id,
                "name": desc.name,
                "role_title": persona.role_title if persona else desc.description,
                "health_status": desc.health_status.value,
                "is_available": desc.is_available,
                "allowed_tools": [t.value for t in sorted(auth.allowed_tools, key=lambda s: s.value)] if auth else [],
                "max_permission_level": int(auth.max_permission_level) if auth else 1,
                "can_contact_user_by_default": auth.can_contact_user_by_default if auth else False,
            })
        return items

    def can_use_tools(self, agent_id: str, tools: List[ToolScope]) -> Tuple[bool, Optional[str]]:
        auth = self.get_authority(agent_id)
        if not auth:
            return False, f"No authority profile registered for '{agent_id}'."
        for scope in tools:
            if scope not in auth.allowed_tools:
                return False, f"Least-privilege denial: agent '{agent_id}' cannot use tool scope '{scope.value}'."
        return True, None

    def check_permission_ceiling(self, agent_id: str, requested_level: PermissionLevel) -> Tuple[bool, str]:
        auth = self.get_authority(agent_id)
        if not auth:
            return False, f"Unknown agent '{agent_id}'."
        if requested_level > auth.max_permission_level:
            return (
                False,
                f"Privilege denial: '{agent_id}' max level is {auth.max_permission_level.value}, requested {requested_level.value}.",
            )
        return True, "Within agent maximum privilege level."

    def requires_human_approval(self, agent_id: str, requested_level: PermissionLevel) -> bool:
        auth = self.get_authority(agent_id)
        if not auth:
            return True
        return requested_level > auth.auto_execute_max_level

    def route_for_task(self, task: DelegationTask) -> RoutingResult:
        """Uses existing `AgentRouter` to validate & resolve target agent descriptor."""
        target_key = task.target_agent.value
        desc = self.get_descriptor(target_key)
        preferred = desc.name if desc else target_key
        ctx = RoutingContext(
            task_id=task.task_id,
            task_description=task.description,
            required_agents=[preferred],
            required_tools=[t.value for t in task.required_tools],
            execution_metadata={"mission_id": task.mission_id},
        )
        return self.router.route_task(ctx)
