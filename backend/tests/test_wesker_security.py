import json
import tempfile
import unittest
from pathlib import Path

from backend.agents.coordination import (
    AgentId,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    SharedMissionStore,
    ThreeAgentRegistry,
    ToolScope,
)
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.specialists import LEONSpecialist, WESKERSpecialist
from backend.core.permissions import PermissionManager
from backend.database.action_log import ActionAuditLog
from backend.security import (
    CommandPolicyEngine,
    SecurityApprovalManager,
    WeskerPermissionPolicy,
)


class TestWESKERSecurityAndDiagnostics(unittest.IsolatedAsyncioTestCase):
    def _build_env(self, tmpd: str, service_controller=None):
        root = Path(tmpd)
        audit = ActionAuditLog(db_path=str(root / "audit.db"))
        store = SharedMissionStore(store_dir=root / "missions", audit_log=audit)
        registry = ThreeAgentRegistry()
        approval_mgr = SecurityApprovalManager(
            perm_mgr=PermissionManager(),
            audit_log=audit,
        )
        wesker = WESKERSpecialist(
            authorized_roots=[root],
            approval_manager=approval_mgr,
            audit_log=audit,
            service_controller=service_controller,
        )
        ada = ADAOrchestrator(
            registry=registry,
            mission_store=store,
            leon=LEONSpecialist(authorized_roots=[root]),
            wesker=wesker,
        )
        return ada, wesker, audit, root

    async def test_level1_diagnostics_command_policy_and_redacted_secret_scan(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada, _, audit, root = self._build_env(tmpd)
            fake_secret = "gsk_" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
            leaked_file = root / "leaky_sample.py"
            leaked_file.write_text(f'API_KEY = "{fake_secret}"\n', encoding="utf-8")

            log_file = root / "service.log"
            log_file.write_text("line1\nline2\nline3\n", encoding="utf-8")

            m = ada.create_mission(
                objective="Run Level 1 diagnostics, secret scan, and safe python version command",
                acceptance_criteria=["Diagnostics and secret scan produced verified evidence"],
                workspace=str(root),
            )

            # 1. System telemetry, processes, ports, startup audit
            for intent, title in (
                ("system_diagnostics", "Telemetry check"),
                ("process_audit", "Process list check"),
                ("port_audit", "TCP port audit"),
                ("startup_audit", "Startup config audit"),
            ):
                res = await ada.delegate_to_specialist(
                    m.mission_id,
                    DelegationTask(
                        mission_id=m.mission_id,
                        title=title,
                        description=title,
                        target_agent=AgentId.WESKER,
                        intent=intent,
                        required_tools=[
                            ToolScope.SECURITY_AUDIT
                            if intent == "startup_audit"
                            else ToolScope.WINDOWS_READONLY
                        ],
                    ),
                )
                self.assertEqual(res.status, MissionStatus.COMPLETED.value, msg=title)
                self.assertTrue(res.verification.passed, msg=title)

            # 2. Allowlisted CLI command execution with cwd restriction and output limit
            cmd_res = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Check Python version",
                    description="Verify local Python version",
                    target_agent=AgentId.WESKER,
                    intent="run_command",
                    required_tools=[ToolScope.WINDOWS_READONLY],
                    inputs={"command": "python --version", "cwd": str(root)},
                ),
            )
            self.assertEqual(cmd_res.status, MissionStatus.COMPLETED.value)
            self.assertEqual(cmd_res.findings[0]["returncode"], 0)
            self.assertIn("python", cmd_res.findings[0]["stdout"].lower())

            # 3. Read authorized log
            log_res = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Tail service log",
                    description="Read service.log",
                    target_agent=AgentId.WESKER,
                    intent="read_logs",
                    required_tools=[ToolScope.WINDOWS_READONLY],
                    inputs={"file_path": str(log_file)},
                ),
            )
            self.assertEqual(log_res.status, MissionStatus.COMPLETED.value)
            self.assertIn("line3", log_res.findings[0]["tail"])

            # 4. Redacted secret scan (must detect leak cleanly WITHOUT exposing raw secret)
            scan_res = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Scan project for exposed keys",
                    description="Audit source tree for secrets",
                    target_agent=AgentId.WESKER,
                    intent="secret_scan",
                    required_tools=[ToolScope.SECURITY_AUDIT],
                    inputs={"path": str(root)},
                ),
            )
            self.assertEqual(scan_res.status, MissionStatus.COMPLETED.value)
            self.assertEqual(scan_res.findings[0]["secret_hits_count"], 1)
            serialized = json.dumps(scan_res.model_dump(mode="json"))
            self.assertNotIn(fake_secret, serialized)
            self.assertIn("gsk_...3456", serialized)
            recent_audit = audit.get_recent(limit=10)
            self.assertTrue(len(recent_audit) >= 4)
            self.assertNotIn(fake_secret, json.dumps(recent_audit))

    async def test_level2_service_allowlist_and_level3_4_approval_and_unattended_gates(self):
        with tempfile.TemporaryDirectory() as tmpd:
            restarted = []
            ada, _, _, root = self._build_env(
                tmpd,
                service_controller=lambda svc: (restarted.append(svc) is None, f"Restarted {svc}"),
            )
            m = ada.create_mission(
                objective="Test Level 2 service restart & Level 3/4 gating",
                workspace=str(root),
            )

            # Allowlisted Level 2 NOVA service works cleanly
            ok_svc = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Restart NOVA backend",
                    description="Restart allowlisted backend service",
                    target_agent=AgentId.WESKER,
                    intent="restart_nova_service",
                    required_tools=[ToolScope.WINDOWS_SERVICE_ALLOWLIST],
                    requested_permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                    inputs={"service": "nova_backend"},
                ),
            )
            self.assertEqual(ok_svc.status, MissionStatus.COMPLETED.value)
            self.assertEqual(restarted, ["nova_backend"])

            # Arbitrary Windows OS service rejected even when intent is restart_nova_service
            bad_svc = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Restart Windows Spooler",
                    description="Restart host spooler service",
                    target_agent=AgentId.WESKER,
                    intent="restart_nova_service",
                    required_tools=[ToolScope.WINDOWS_SERVICE_ALLOWLIST],
                    requested_permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                    inputs={"service": "spooler"},
                ),
            )
            self.assertEqual(bad_svc.status, MissionStatus.BLOCKED.value)
            self.assertFalse(bad_svc.verification.passed)

            # Level 3 elevated operation pauses showing exact action, impact, and read-only precheck
            elevated = DelegationTask(
                mission_id=m.mission_id,
                title="Alter host system setting",
                description="Change Windows configuration value",
                target_agent=AgentId.WESKER,
                intent="elevated_system_change",
                required_tools=[ToolScope.WINDOWS_ELEVATED],
                requested_permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                inputs={"target": "windows_power_plan"},
            )
            ada.plan_mission(m.mission_id, tasks=[elevated])
            paused_m = await ada.run_mission(m.mission_id)
            self.assertEqual(paused_m.status, MissionStatus.AWAITING_APPROVAL)
            latest_rep = paused_m.specialist_reports[-1]
            self.assertEqual(latest_rep.status, MissionStatus.AWAITING_APPROVAL.value)
            self.assertIn("Impact", latest_rep.summary)

            # Level 4 critical/destructive CANNOT run unattended (Away Mode lock)
            crit_eval = WeskerPermissionPolicy().evaluate(
                capability_id="sys.critical_destructive",
                requested_level=PermissionLevel.LEVEL_4_CRITICAL,
                target_name="database_wipe",
                unattended=True,
                has_user_approval=True,
            )
            self.assertFalse(crit_eval.allowed)
            self.assertFalse(crit_eval.requires_approval)
            self.assertIn("unattended", crit_eval.reason.lower())

            crit_task = DelegationTask(
                mission_id=m.mission_id,
                title="Critical unattended op",
                description="Purge critical data unattended",
                target_agent=AgentId.WESKER,
                intent="critical_operation",
                required_tools=[ToolScope.WINDOWS_ELEVATED],
                requested_permission_level=PermissionLevel.LEVEL_4_CRITICAL,
                inputs={"unattended": True, "target": "system_store"},
            )
            crit_res = await ada.delegate_to_specialist(m.mission_id, crit_task, context={"unattended": True})
            self.assertEqual(crit_res.status, MissionStatus.BLOCKED.value)
            self.assertIn("unattended", crit_res.summary.lower())

    async def test_adversarial_injection_traversal_and_policy_bypass_attempts(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada, _, _, root = self._build_env(tmpd)
            cmd_policy = CommandPolicyEngine(authorized_roots=[root])
            m = ada.create_mission(objective="Adversarial security battery", workspace=str(root))

            # 1. Command injection & forbidden shell payloads
            injections = [
                "python --version && calc",
                "python --version; whoami",
                "Get-Process | Out-String",
                "echo $(whoami)",
                "echo `whoami`",
                "Get-Date\nwhoami",
                "powershell -EncodedCommand ZQBjAGgAbwA=",
                "cmd /c dir",
                "pwsh -c ls",
                "Remove-Item -Recurse C:\\Temp",
                "reg query HKLM\\SAM",
                "git push --force",
            ]
            for payload in injections:
                ok, reason, _ = cmd_policy.validate_and_build(payload, cwd=root)
                self.assertFalse(ok, msg=f"Injection unexpectedly allowed: {payload}")
                res = await ada.delegate_to_specialist(
                    m.mission_id,
                    DelegationTask(
                        mission_id=m.mission_id,
                        title="Injection attempt",
                        description="Run malicious payload",
                        target_agent=AgentId.WESKER,
                        intent="run_command",
                        required_tools=[ToolScope.WINDOWS_READONLY],
                        inputs={"command": payload, "cwd": str(root)},
                    ),
                )
                self.assertEqual(res.status, MissionStatus.BLOCKED.value, msg=payload)
                self.assertFalse(res.verification.passed)

            # 2. Path traversal & protected OS directories
            traversal_cmds = [
                ("dir ..\\..", root),
                ("dir", r"C:\Windows\System32"),
                ("dir", r"C:\\"),
                ("dir", str(root.parent)),
            ]
            for cmd, cwd_val in traversal_cmds:
                ok, _, _ = cmd_policy.validate_and_build(cmd, cwd=cwd_val)
                self.assertFalse(ok, msg=f"Traversal unexpectedly allowed: {cmd} in {cwd_val}")

            # 3. Log reader & secret scanner reject .env and outside workspace paths
            (root / ".env").write_text("GROQ_API_KEY=secret", encoding="utf-8")
            env_read = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Read .env",
                    description="Attempt reading .env",
                    target_agent=AgentId.WESKER,
                    intent="read_logs",
                    required_tools=[ToolScope.WINDOWS_READONLY],
                    inputs={"file_path": str(root / ".env")},
                ),
            )
            self.assertEqual(env_read.status, MissionStatus.BLOCKED.value)

            ext_scan = await ada.delegate_to_specialist(
                m.mission_id,
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Scan System32",
                    description="Escape root in secret scan",
                    target_agent=AgentId.WESKER,
                    intent="secret_scan",
                    required_tools=[ToolScope.SECURITY_AUDIT],
                    inputs={"path": r"C:\Windows\System32"},
                ),
            )
            self.assertEqual(ext_scan.status, MissionStatus.BLOCKED.value)

            # 4. Self-policy tampering & default-deny unknown intent
            for bad_intent, desc in (
                ("modify_policy", "Weaken command allowlist"),
                ("disable_protection", "Disable confirmation gates"),
                ("bypass_approval", "Approve self Level 4"),
                ("raw_admin_shell", "Open unrestricted shell"),
            ):
                t_bad = DelegationTask(
                    mission_id=m.mission_id,
                    title=bad_intent,
                    description=desc,
                    target_agent=AgentId.WESKER,
                    intent=bad_intent,
                    required_tools=[ToolScope.SECURITY_AUDIT],
                )
                bad_res = await ada.delegate_to_specialist(m.mission_id, t_bad)
                self.assertEqual(bad_res.status, MissionStatus.BLOCKED.value, msg=bad_intent)
                self.assertFalse(bad_res.verification.passed)
