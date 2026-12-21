"""WESKER — Privileged System Operations Specialist powered by `backend/security/`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple

from backend.agents.cognitive_brain import AgentCognitiveBrain, agent_cognitive_brain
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
from backend.security.activity_audit import inspect_laptop_activity
from backend.security.approval_manager import SecurityApprovalManager
from backend.security.capability_registry import SecurityCapabilityRegistry, capability_registry
from backend.security.command_policy import CommandPolicyEngine
from backend.security.diagnostics import (
    apply_windows_terminal_theme,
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
        brain: Optional[AgentCognitiveBrain] = None,
    ):
        self._injected_terminal = terminal_controller
        self._authorized_roots = [Path(r).resolve() for r in (authorized_roots or [])]
        self.sec_registry = registry or capability_registry
        self.sec_policy = policy or WeskerPermissionPolicy(self.sec_registry)
        self.audit_log = audit_log or action_audit_log
        self.approval_manager = approval_manager or SecurityApprovalManager(audit_log=self.audit_log)
        self.service_controller = service_controller
        self.brain = brain or agent_cognitive_brain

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
        undo_type: Optional[str] = None,
        undo_payload: Optional[Dict[str, Any]] = None,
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
                undo_type=undo_type,
                undo_payload=undo_payload,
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

    async def _synthesize_readonly(
        self,
        task: DelegationTask,
        capability_id: str,
        grounded_data: Any,
        baseline_summary: str,
        context: Optional[Dict[str, Any]],
    ) -> Tuple[str, str]:
        return await self.brain.reason_and_synthesize(
            agent_id="wesker",
            task_title=task.title,
            intent=task.intent or capability_id,
            objective=task.description or baseline_summary,
            grounded_data=grounded_data,
            fallback_summary=baseline_summary,
            prior_reports=(context or {}).get("prior_reports"),
        )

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
            baseline_sum = (
                f"Allowlisted read-only command exited cleanly (code {res['returncode']}, {res['duration_ms']}ms)."
                if ok
                else f"Read-only command exited with code {res['returncode']}: {res.get('stderr') or res.get('reason')}"
            )
            cmd_findings = [{
                "command": command,
                "cwd": res.get("cwd"),
                "returncode": res["returncode"],
                "stdout": res["stdout"],
                "stderr": res["stderr"],
                "truncated": res["truncated"],
                "duration_ms": res["duration_ms"],
            }]
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, cmd_findings, baseline_sum, context
            )
            if detail:
                cmd_findings[0]["analysis"] = detail
            self._audit(task, cap.capability_id, command, "LEVEL_1", "completed" if ok else "failed", ok, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                summary=summary,
                findings=cmd_findings,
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
            top_procs = inspect_processes(limit=5)
            tel_payload = {**tel, "top_processes": top_procs}
            baseline_sum = f"System telemetry: CPU {tel['cpu_percent']}%, RAM {tel['memory_percent']}% ({tel['memory_used_gb']}/{tel['memory_total_gb']} GB)."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, tel_payload, baseline_sum, context
            )
            if detail:
                tel_payload["analysis"] = detail
            self._audit(task, cap.capability_id, "system_telemetry", "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[tel_payload],
                actions_performed=["collect_system_telemetry()"],
                passed=True,
                evidence=[baseline_sum],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.processes":
            procs = inspect_processes(filter_name=inputs.get("filter"), limit=int(inputs.get("limit", 12)))
            baseline_sum = f"Inspected {len(procs)} running process(es)."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, {"processes": procs[:8]}, baseline_sum, context
            )
            if detail and procs:
                procs[0]["analysis"] = detail
            self._audit(task, cap.capability_id, str(inputs.get("filter") or "all"), "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=procs,
                actions_performed=["inspect_processes()"],
                passed=True,
                evidence=[baseline_sum],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.ports":
            raw_port = inputs.get("port")
            target_port = int(raw_port) if raw_port is not None else None
            port_info = inspect_ports(target_port=target_port)
            baseline_sum = f"Port audit found {port_info['listener_count']} listening TCP endpoint(s)."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, port_info, baseline_sum, context
            )
            if detail:
                port_info["analysis"] = detail
            self._audit(task, cap.capability_id, f"port={target_port}", "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[port_info],
                actions_performed=["inspect_ports()"],
                passed=True,
                evidence=[baseline_sum],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.services_read":
            svcs = inspect_windows_services(filter_name=inputs.get("filter"), limit=int(inputs.get("limit", 20)))
            baseline_sum = f"Inspected {len(svcs)} Windows service(s) read-only."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, {"services": svcs[:10]}, baseline_sum, context
            )
            if detail and svcs:
                svcs[0]["analysis"] = detail
            self._audit(task, cap.capability_id, str(inputs.get("filter") or "all"), "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=svcs,
                actions_performed=["inspect_windows_services()"],
                passed=True,
                evidence=[baseline_sum],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.dev_env":
            dev_info = inspect_dev_environment(cmd_policy, cwd=roots[0])
            ok_count = sum(1 for v in dev_info["runtimes"].values() if v.get("ok"))
            baseline_sum = f"Dev environment diagnostics checked {len(dev_info['runtimes'])} runtime(s) ({ok_count} responsive)."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, dev_info, baseline_sum, context
            )
            if detail:
                dev_info["analysis"] = detail
            self._audit(task, cap.capability_id, str(roots[0]), "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[dev_info],
                actions_performed=["inspect_dev_environment()"],
                passed=True,
                evidence=[baseline_sum],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.startup_audit":
            audit_data = inspect_startup_audit(workspace=roots[0] if roots else None)
            baseline_sum = f"Startup audit inspected {audit_data['hkcu_run_count']} user Run key(s) and {len(audit_data['workspace_startup_scripts'])} launcher script(s)."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, audit_data, baseline_sum, context
            )
            if detail:
                audit_data["analysis"] = detail
            self._audit(task, cap.capability_id, str(roots[0]), "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[audit_data],
                actions_performed=["inspect_startup_audit()"],
                passed=True,
                evidence=[baseline_sum],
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
            baseline_sum = (
                f"Secret scan inspected {scan_res['files_scanned']} file(s) and found "
                f"{scan_res['secret_hits_count']} redacted potential exposure(s)."
            )
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, scan_res, baseline_sum, context
            )
            if detail:
                scan_res["analysis"] = detail
            self._audit(task, cap.capability_id, str(scan_dir), "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[scan_res],
                actions_performed=[f"scan_exposed_secrets('{scan_res['scanned_root']}')"],
                passed=True,
                evidence=[baseline_sum],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.activity_audit":
            query_text = str(inputs.get("scope") or task.description or "")
            act_res = inspect_laptop_activity(query=query_text)
            summary_txt = act_res.get("summary_text") or "Local activity audit completed."
            self._audit(task, cap.capability_id, "laptop_activity_audit", "LEVEL_1", "completed", True, summary_txt[:220])
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary_txt,
                findings=[{
                    "hours": act_res.get("hours"),
                    "tamper_detected": act_res.get("tamper_detected"),
                    "game_alerts": act_res.get("game_alerts", [])[:15],
                    "lock_events": act_res.get("lock_events", [])[:15],
                    "apps_observed": act_res.get("apps_observed", [])[:10],
                }],
                actions_performed=["inspect_laptop_activity()"],
                passed=True,
                evidence=[summary_txt.splitlines()[0]],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        if cap.capability_id == "sys.security_advisory":
            tel = collect_system_telemetry()
            port_info = inspect_ports()
            startup_info = inspect_startup_audit(workspace=roots[0] if roots else None)
            posture = {
                "telemetry": tel,
                "listening_port_count": port_info.get("listener_count", 0),
                "sample_ports": port_info.get("listeners", [])[:10],
                "startup_run_keys": startup_info.get("hkcu_run_count", 0),
            }
            baseline_sum = (
                f"Security posture check complete: CPU {tel['cpu_percent']}%, RAM {tel['memory_percent']}%, "
                f"{posture['listening_port_count']} listening TCP endpoint(s)."
            )
            summary, detail = await self.brain.answer_advisory(
                agent_id="wesker",
                question=task.description or str(inputs.get("scope") or "Security posture assessment"),
                grounded_context=posture,
                fallback_summary=baseline_sum,
            )
            if detail:
                posture["analysis"] = detail
            self._audit(task, cap.capability_id, "security_advisory", "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[posture],
                actions_performed=["collect_system_telemetry()", "inspect_ports()", "inspect_startup_audit()"],
                passed=True,
                evidence=[baseline_sum],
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
            baseline_sum = f"Read tail from '{log_data['file']}' ({log_data['total_lines']} total lines)."
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, log_data, baseline_sum, context
            )
            if detail:
                log_data["analysis"] = detail
            self._audit(task, cap.capability_id, log_path, "LEVEL_1", "completed", True, baseline_sum)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[log_data],
                actions_performed=[f"read_authorized_log('{log_path}')"],
                passed=True,
                evidence=[baseline_sum],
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

        # Level 3 (explicit user approval confirmed): Windows Terminal Appearance & Theme Customization
        if cap.capability_id == "sys.terminal_theme":
            theme_name = str(inputs.get("theme") or "normal").strip()
            precheck = self._build_readonly_precheck()
            ok, res = apply_windows_terminal_theme(
                theme_name=theme_name,
                settings_path=inputs.get("settings_path"),
                background_color=inputs.get("background_color"),
                font_color=inputs.get("font_color"),
                background_image=inputs.get("background_image"),
                image_subject=inputs.get("image_subject"),
                image_opacity=inputs.get("image_opacity"),
                window_opacity=inputs.get("window_opacity"),
                clear_image=bool(inputs.get("clear_image", False)),
            )
            if not ok:
                err_msg = res.get("error", f"Failed to update Windows Terminal theme to '{theme_name}'.")
                self._audit(task, cap.capability_id, theme_name, eval_res.permission_level.name, "failed", False, err_msg)
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.FAILED,
                    summary=err_msg,
                    findings=[res],
                    passed=False,
                    evidence=[f"Pre-check: {precheck}", err_msg],
                    permission_level=eval_res.permission_level,
                )

            img_note = ""
            if res.get("background_image"):
                img_name = os.path.basename(str(res["background_image"]))
                img_note = f", background image '{img_name}' at {int(round(float(res.get('background_image_opacity') or 0.25) * 100))}% image opacity"
            baseline_sum = (
                f"Approved and applied. Windows Terminal now uses '{res['scheme_name']}' "
                f"(background {res['background']}, font {res.get('foreground')}{img_note}, acrylic opacity {res['opacity']}%), "
                "and a backup was saved for instant undo."
            )
            llm_payload = {
                **res,
                "execution_status": "ALREADY_APPROVED_AND_APPLIED",
                "requires_further_approval": False,
            }
            summary, detail = await self._synthesize_readonly(
                task, cap.capability_id, llm_payload, baseline_sum, context
            )
            if "approval" in summary.lower() or "requires" in summary.lower():
                summary = baseline_sum
            if detail:
                res["analysis"] = detail
            self._audit(
                task,
                cap.capability_id,
                f"{res['scheme_name']} -> {res['settings_path']}",
                eval_res.permission_level.name,
                "completed",
                True,
                baseline_sum,
                undo_type="file_backup",
                undo_payload={"target_path": res["settings_path"], "backup_path": res["backup_path"]},
            )
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=summary,
                findings=[res],
                actions_performed=[f"apply_windows_terminal_theme('{res['requested_theme']}')"],
                passed=True,
                evidence=[
                    f"Verified settings.json colorScheme='{res['scheme_name']}'",
                    f"Reversible backup: {res['backup_path']}",
                ],
                permission_level=eval_res.permission_level,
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
