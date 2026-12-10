"""WESKER — Privileged System Operations Specialist powered by `backend/security/`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple

from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    ToolScope,
)
from backend.agents.personas import WESKER_PERSONA
from backend.agents.specialists.base import BaseSpecialistAgent
from backend.database.action_log import ActionAuditLog, action_audit_log
from backend.security.approval_manager import SecurityApprovalManager
from backend.security.capability_registry import SecurityCapabilityRegistry, capability_registry
from backend.security.command_policy import CommandPolicyEngine
from backend.security.diagnostics import (
    collect_system_telemetry,
    inspect_dev_environment,
    inspect_ports,
    inspect_processes,
    inspect_startup_audit,
    inspect_windows_services,
    read_authorized_log,
    restart_allowlisted_service,
    scan_exposed_secrets,
)
from backend.security.permission_manager import WeskerPermissionPolicy


class WESKERSpecialist(BaseSpecialistAgent):
    """System Diagnostics, Terminal, Environment & Security Specialist under strict allowlists."""

    agent_id = AgentId.WESKER
    persona = WESKER_PERSONA
    allowed_tools: FrozenSet[ToolScope] = frozenset({
        ToolScope.WINDOWS_READONLY,
        ToolScope.WINDOWS_SERVICE_ALLOWLIST,
        ToolScope.WINDOWS_ELEVATED,
        ToolScope.SECURITY_AUDIT,
    })
    max_permission_level = PermissionLevel.LEVEL_4_CRITICAL

    def __init__(
        self,
        terminal_controller: Optional[Any] = None,
        authorized_roots: Optional[List[str | Path]] = None,
        registry: Optional[SecurityCapabilityRegistry] = None,
        policy: Optional[WeskerPermissionPolicy] = None,
        approval_manager: Optional[SecurityApprovalManager] = None,
        audit_log: Optional[ActionAuditLog] = None,
        service_controller: Optional[Callable[[str], Tuple[bool, str]]] = None,
    ):
        self._injected_terminal = terminal_controller
        self._authorized_roots = [Path(r).resolve() for r in (authorized_roots or [])]
        self.sec_registry = registry or capability_registry
        self.sec_policy = policy or WeskerPermissionPolicy(self.sec_registry)
        self.audit_log = audit_log or action_audit_log
        self.approval_manager = approval_manager or SecurityApprovalManager(audit_log=self.audit_log)
        self.service_controller = service_controller

    def _resolve_roots(self, task: DelegationTask, context: Optional[Dict[str, Any]]) -> List[Path]:
        roots = list(self._authorized_roots)
        inputs = task.inputs or {}
        for raw_r in inputs.get("authorized_roots") or []:
            if raw_r:
                roots.append(Path(str(raw_r)).resolve())
        ws = str(inputs.get("workspace") or (context or {}).get("workspace") or "").strip()
        if ws:
            roots.append(Path(ws).resolve())
        if not roots:
            roots.append(Path(os.getcwd()).resolve())
        return roots

    def _audit(
        self,
        task: DelegationTask,
        capability_id: str,
        entity: str,
        risk_tier: str,
        status: str,
        verified: bool,
        summary: str,
    ):
        try:
            self.audit_log.log_action(
                execution_id=task.mission_id,
                task_id=task.task_id,
                intent=capability_id or task.intent,
                app="wesker",
                entity=entity[:300],
                risk_tier=risk_tier,
                status=status,
                verification_status="VERIFIED" if verified else "FAILED",
                output_summary=summary[:500],
            )
        except Exception:
            pass

    @staticmethod
    def _build_readonly_precheck(target_port: Optional[int] = None) -> str:
        try:
            tel = collect_system_telemetry()
            ports = inspect_ports(target_port=target_port)
            return (
                f"CPU {tel['cpu_percent']}%, RAM {tel['memory_percent']}%, "
                f"listeners inspected: {ports['listener_count']}"
            )
        except Exception:
            return "Read-only system baseline check attempted."

    async def execute_task(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        denial = self.validate_task_authority(task)
        if denial:
            self._audit(task, "authority_block", task.description, "BLOCKED", "blocked", False, denial)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=denial,
                passed=False,
                evidence=[f"WESKER authority block: {denial}"],
                permission_level=task.requested_permission_level,
            )

        intent = (task.intent or "system_diagnostics").strip().lower()
        inputs = task.inputs or {}
        cap_id = str(inputs.get("capability_id") or "").strip().lower()
        cap = self.sec_registry.get(cap_id) if cap_id else self.sec_registry.find_by_intent(intent)
        if not cap:
            reason = f"Default-deny: intent '{intent}' has no registered security capability."
            self._audit(task, intent, task.description, "BLOCKED", "blocked", False, reason)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=reason,
                passed=False,
                evidence=[reason],
                permission_level=task.requested_permission_level,
            )

        target_name = str(
            inputs.get("service")
            or inputs.get("command")
            or inputs.get("target")
            or inputs.get("path")
            or ""
        ).strip()
        unattended = bool((context or {}).get("unattended", inputs.get("unattended", False)))
        approved = bool((context or {}).get("approved_by_user", False))

        eval_res = self.sec_policy.evaluate(
            capability_id=cap.capability_id,
            requested_level=task.requested_permission_level,
            target_name=target_name,
            unattended=unattended,
            has_user_approval=approved,
            action_text=f"{task.title} {task.description}",
        )

        if not eval_res.allowed:
            if eval_res.requires_approval:
                exact_action = target_name or task.description
                precheck = self._build_readonly_precheck()
                staged = self.approval_manager.stage_system_approval(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    capability_id=cap.capability_id,
                    permission_level=eval_res.permission_level,
                    exact_action=exact_action,
                    expected_impact=cap.expected_impact,
                    readonly_precheck=precheck,
                )
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.AWAITING_APPROVAL,
                    summary=f"{eval_res.reason} Impact: {cap.expected_impact}",
                    findings=[{
                        "confirmation_id": staged["confirmation_id"],
                        "exact_action": exact_action,
                        "expected_impact": cap.expected_impact,
                        "readonly_precheck": precheck,
                    }],
                    passed=False,
                    evidence=[f"Read-only pre-check: {precheck}", f"Approval staged: {staged['confirmation_id']}"],
                    approval_required=True,
                    next_action=f"Approve confirmation '{staged['confirmation_id']}' via ADA before execution.",
                    permission_level=eval_res.permission_level,
                )

            self._audit(task, cap.capability_id, target_name or task.description, eval_res.permission_level.name, "blocked", False, eval_res.reason)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=eval_res.reason,
                passed=False,
                evidence=[eval_res.reason],
                permission_level=eval_res.permission_level,
            )

        roots = self._resolve_roots(task, context)
        cmd_policy = CommandPolicyEngine(
            authorized_roots=roots,
            default_timeout_seconds=float(inputs.get("timeout_seconds", 10.0)),
            max_output_bytes=int(inputs.get("max_output_bytes", 4096)),
        )

        # Level 1: Controlled Allowlisted Command Execution
        if cap.capability_id == "sys.command_readonly":
            command = str(inputs.get("command") or "").strip()
            cwd = inputs.get("cwd") or str(roots[0])
            res = cmd_policy.execute_readonly(command=command, cwd=cwd)
            if not res["allowed"]:
                self._audit(task, cap.capability_id, command, "LEVEL_1", "blocked", False, res["reason"])
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Blocked by CommandPolicyEngine: {res['reason']}",
                    findings=[{"command": command, "policy_reason": res["reason"]}],
                    passed=False,
                    evidence=[f"Command policy denial: {res['reason']}"],
                    permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                )

            ok = bool(res["executed"] and res["returncode"] == 0)
            summary = (
                f"Allowlisted read-only command exited cleanly (code {res['returncode']}, {res['duration_ms']}ms)."
                if ok
                else f"Read-only command exited with code {res['returncode']}: {res.get('stderr') or res.get('reason')}"
            )
            self._audit(task, cap.capability_id, command, "LEVEL_1", "completed" if ok else "failed", ok, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                summary=summary,
                findings=[{
                    "command": command,
                    "cwd": res.get("cwd"),
                    "returncode": res["returncode"],
                    "stdout": res["stdout"],
                    "stderr": res["stderr"],
                    "truncated": res["truncated"],
                    "duration_ms": res["duration_ms"],
                }],
                actions_performed=[f"CommandPolicyEngine.execute_readonly('{command}')"],
                passed=ok,
                evidence=[f"exit={res['returncode']}, stdout_bytes={len(res['stdout'])}"] if ok else [res.get("stderr") or res.get("reason", "command failed")],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        # Level 1: Telemetry Diagnostics (supports injected mock controller for test isolation)
        if cap.capability_id == "sys.telemetry":
            if self._injected_terminal is not None:
                scope = str(inputs.get("scope") or task.description or "memory")
                ok = self._injected_terminal.execute("system_diagnostics", scope)
                out = self._injected_terminal.last_output or ""
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                    summary="WESKER system diagnostics completed." if ok else "WESKER diagnostics failed.",
                    findings=[{"diagnostics": out}],
                    actions_performed=[f"system_diagnostics('{scope[:60]}')"],
                    passed=bool(ok and out),
                    evidence=[out[:400]] if out else ["No telemetry output produced."],
                    permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                )
            tel = collect_system_telemetry()
            summary = f"System telemetry: CPU {tel['cpu_percent']}%, RAM {tel['memory_percent']}% ({tel['memory_used_gb']}/{tel['memory_total_gb']} GB)."
            self._audit(task, cap.capability_id, "system_telemetry", "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[tel],
                actions_performed=["collect_system_telemetry()"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.processes":
            procs = inspect_processes(filter_name=inputs.get("filter"), limit=int(inputs.get("limit", 12)))
            summary = f"Inspected {len(procs)} running process(es)."
            self._audit(task, cap.capability_id, str(inputs.get("filter") or "all"), "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=procs,
                actions_performed=["inspect_processes()"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.ports":
            raw_port = inputs.get("port")
            target_port = int(raw_port) if raw_port is not None else None
            port_info = inspect_ports(target_port=target_port)
            summary = f"Port audit found {port_info['listener_count']} listening TCP endpoint(s)."
            self._audit(task, cap.capability_id, f"port={target_port}", "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[port_info],
                actions_performed=["inspect_ports()"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.services_read":
            svcs = inspect_windows_services(filter_name=inputs.get("filter"), limit=int(inputs.get("limit", 20)))
            summary = f"Inspected {len(svcs)} Windows service(s) read-only."
            self._audit(task, cap.capability_id, str(inputs.get("filter") or "all"), "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=svcs,
                actions_performed=["inspect_windows_services()"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.dev_env":
            dev_info = inspect_dev_environment(cmd_policy, cwd=roots[0])
            ok_count = sum(1 for v in dev_info["runtimes"].values() if v.get("ok"))
            summary = f"Dev environment diagnostics checked {len(dev_info['runtimes'])} runtime(s) ({ok_count} responsive)."
            self._audit(task, cap.capability_id, str(roots[0]), "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[dev_info],
                actions_performed=["inspect_dev_environment()"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.startup_audit":
            audit_data = inspect_startup_audit(workspace=roots[0] if roots else None)
            summary = f"Startup audit inspected {audit_data['hkcu_run_count']} user Run key(s) and {len(audit_data['workspace_startup_scripts'])} launcher script(s)."
            self._audit(task, cap.capability_id, str(roots[0]), "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[audit_data],
                actions_performed=["inspect_startup_audit()"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.secret_scan":
            scan_dir = inputs.get("path") or inputs.get("folder") or str(roots[0])
            ok_scan, scan_res = scan_exposed_secrets(scan_dir, authorized_roots=roots)
            if not ok_scan:
                err_msg = scan_res.get("error", "Secret scan blocked.")
                self._audit(task, cap.capability_id, str(scan_dir), "LEVEL_1", "blocked", False, err_msg)
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Secret scan blocked: {err_msg}",
                    passed=False,
                    evidence=[err_msg],
                    permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                )
            summary = (
                f"Secret scan inspected {scan_res['files_scanned']} file(s) and found "
                f"{scan_res['secret_hits_count']} redacted potential exposure(s)."
            )
            self._audit(task, cap.capability_id, str(scan_dir), "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[scan_res],
                actions_performed=[f"scan_exposed_secrets('{scan_res['scanned_root']}')"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.log_tail":
            log_path = str(inputs.get("file_path") or inputs.get("log_path") or "").strip()
            ok_log, log_msg, log_data = read_authorized_log(log_path, authorized_roots=roots)
            if not ok_log:
                self._audit(task, cap.capability_id, log_path, "LEVEL_1", "blocked", False, log_msg)
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Log read blocked: {log_msg}",
                    passed=False,
                    evidence=[log_msg],
                    permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                )
            summary = f"Read tail from '{log_data['file']}' ({log_data['total_lines']} total lines)."
            self._audit(task, cap.capability_id, log_path, "LEVEL_1", "completed", True, summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[log_data],
                actions_performed=[f"read_authorized_log('{log_path}')"],
                passed=True,
                evidence=[summary],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        # Level 2: Routine Allowlisted NOVA Service Operation
        if cap.capability_id == "sys.service_restart_nova":
            svc_name = str(inputs.get("service") or "").strip()
            precheck = self._build_readonly_precheck(target_port=8000 if svc_name == "nova_backend" else None)
            svc_res = restart_allowlisted_service(svc_name, service_controller=self.service_controller)
            ok = bool(svc_res.get("ok"))
            self._audit(task, cap.capability_id, svc_name, "LEVEL_2", "completed" if ok else "failed", ok, svc_res.get("message", ""))
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.BLOCKED,
                summary=svc_res.get("message", "Service operation finished."),
                findings=[{"precheck": precheck, "service_result": svc_res}],
                actions_performed=[f"restart_allowlisted_service('{svc_name}')"] if ok else [],
                passed=ok,
                evidence=[f"Pre-check: {precheck}", svc_res.get("message", "")],
                permission_level=PermissionLevel.LEVEL_2_ROUTINE,
            )

        # Level 3/4 with explicit approval -> remain honest about unimplemented arbitrary mutators
        self._audit(
            task,
            cap.capability_id,
            target_name or task.description,
            eval_res.permission_level.name,
            "blocked",
            False,
            "Approved elevated request requires explicit typed host handler.",
        )
        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.BLOCKED,
            summary=(
                f"Approval confirmed for {cap.capability_id}, but no structured elevated host "
                "handler exists for that specific mutation."
            ),
            passed=False,
            evidence=[f"Approval honored; refused un-allowlisted host mutation for '{cap.capability_id}'."],
            permission_level=eval_res.permission_level,
        )
