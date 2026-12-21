"""Capability registry defining explicit WESKER privileges across Permission Levels 1-4."""

from dataclasses import dataclass
from typing import Dict, List, Optional

from backend.agents.coordination.schema import PermissionLevel, ToolScope


@dataclass(frozen=True)
class SystemCapabilityDescriptor:
    """Immutable descriptor for an allowlisted WESKER capability."""

    capability_id: str
    intent: str
    permission_level: PermissionLevel
    tool_scope: ToolScope
    description: str
    expected_impact: str
    requires_approval: bool
    allow_unattended: bool


class SecurityCapabilityRegistry:
    """Default-deny registry mapping explicit system capability IDs to Levels 1-4."""

    def __init__(self):
        self._capabilities: Dict[str, SystemCapabilityDescriptor] = {}
        self._register_defaults()

    def _register_defaults(self):
        defaults = [
            SystemCapabilityDescriptor(
                capability_id="sys.telemetry",
                intent="system_diagnostics",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="Inspect CPU, GPU, RAM, disk, runtime config, and DB health read-only.",
                expected_impact="None (read-only telemetry query).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.processes",
                intent="process_audit",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="List running processes and resource usage read-only.",
                expected_impact="None (read-only process inspection).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.ports",
                intent="port_audit",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="Inspect listening TCP ports and diagnose port conflicts.",
                expected_impact="None (read-only socket inspection).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.dev_env",
                intent="dev_env_audit",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="Inspect local Python, Node.js, Java, Git, and NOVA service health.",
                expected_impact="None (read-only version & health diagnostics).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.services_read",
                intent="service_audit",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="Inspect Windows service statuses read-only.",
                expected_impact="None (read-only service query).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.startup_audit",
                intent="startup_audit",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.SECURITY_AUDIT,
                description="Audit user startup entries and NOVA launch configuration read-only.",
                expected_impact="None (read-only startup/config inspection).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.log_tail",
                intent="read_logs",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="Tail logs inside authorized workspace paths.",
                expected_impact="None (read-only log read).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.secret_scan",
                intent="secret_scan",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.SECURITY_AUDIT,
                description="Scan authorized source trees for accidentally exposed API keys/tokens (redacted output).",
                expected_impact="None (read-only static file scan; outputs redacted).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.command_readonly",
                intent="run_command",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.WINDOWS_READONLY,
                description="Execute strictly allowlisted read-only CLI/PowerShell inspection commands.",
                expected_impact="None (read-only allowlisted diagnostic command).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.security_advisory",
                intent="security_advisory",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.SECURITY_AUDIT,
                description="Assess host security posture, open ports, and system telemetry read-only with analytical recommendations.",
                expected_impact="None (read-only telemetry, ports, and policy advisory).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.activity_audit",
                intent="laptop_activity_audit",
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                tool_scope=ToolScope.SECURITY_AUDIT,
                description="Audit local Recall snapshots, FocusShield transitions, and Windows lock/unlock events for unauthorized laptop activity.",
                expected_impact="None (read-only local log & encrypted Recall audit).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.service_restart_nova",
                intent="restart_nova_service",
                permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                tool_scope=ToolScope.WINDOWS_SERVICE_ALLOWLIST,
                description="Perform approved diagnostic/restart on explicitly allowlisted NOVA service.",
                expected_impact="Briefly restarts the targeted allowlisted NOVA service (~2-5s interruption).",
                requires_approval=False,
                allow_unattended=True,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.elevated_config",
                intent="elevated_system_change",
                permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                tool_scope=ToolScope.WINDOWS_ELEVATED,
                description="Install software, modify system configuration, or alter service settings.",
                expected_impact="Modifies host software or Windows configuration state; requires explicit user approval.",
                requires_approval=True,
                allow_unattended=False,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.terminal_theme",
                intent="configure_terminal_theme",
                permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                tool_scope=ToolScope.WINDOWS_ELEVATED,
                description="Customize Windows Terminal color scheme and appearance settings with reversible backup.",
                expected_impact="Updates Windows Terminal settings.json color scheme and profile styling (reversible backup saved).",
                requires_approval=True,
                allow_unattended=False,
            ),
            SystemCapabilityDescriptor(
                capability_id="sys.critical_destructive",
                intent="critical_operation",
                permission_level=PermissionLevel.LEVEL_4_CRITICAL,
                tool_scope=ToolScope.WINDOWS_ELEVATED,
                description="Delete critical data or perform irreversible system changes.",
                expected_impact="High-impact or irreversible system/data change; strictly forbidden unattended.",
                requires_approval=True,
                allow_unattended=False,
            ),
        ]
        for cap in defaults:
            self._capabilities[cap.capability_id] = cap

    def get(self, capability_id: str) -> Optional[SystemCapabilityDescriptor]:
        return self._capabilities.get((capability_id or "").strip().lower())

    def find_by_intent(self, intent: str) -> Optional[SystemCapabilityDescriptor]:
        target = (intent or "").strip().lower()
        for cap in self._capabilities.values():
            if cap.intent == target:
                return cap
        return None

    def list_capabilities(self) -> List[SystemCapabilityDescriptor]:
        return list(self._capabilities.values())


capability_registry = SecurityCapabilityRegistry()
