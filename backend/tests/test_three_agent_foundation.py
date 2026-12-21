import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.agents.coordination import (
    AgentId,
    AgentResultSchema,
    AuthorityViolationError,
    CommunicationMatrix,
    CompletionTier,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    SharedMissionStore,
    ThreeAgentRegistry,
    ToolScope,
    parse_untrusted_agent_result,
)
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.personas import PERSONAS
from backend.agents.router.registry import DEFAULT_AGENTS
from backend.agents.specialists import LEONSpecialist, WESKERSpecialist
from backend.core.di import bootstrap_di, di_container
from backend.database.action_log import ActionAuditLog


class TestThreeAgentFoundation(unittest.IsolatedAsyncioTestCase):
    def _build_isolated_ada(self, tmpd: str) -> ADAOrchestrator:
        root = Path(tmpd)
        store = SharedMissionStore(
            store_dir=root / "missions",
            audit_log=ActionAuditLog(db_path=str(root / "audit.db")),
        )
        registry = ThreeAgentRegistry()
        fake_term = MagicMock()
        fake_term.execute.return_value = True
        fake_term.last_output = "Process telemetry OK"
        wesker = WESKERSpecialist(terminal_controller=fake_term)
        leon = LEONSpecialist()
        return ADAOrchestrator(
            registry=registry,
            mission_store=store,
            leon=leon,
            wesker=wesker,
        )

    def test_registry_preserves_legacy_router_defaults_and_registers_three_agents(self):
        self.assertEqual(len(DEFAULT_AGENTS), 10)
        reg = ThreeAgentRegistry()
        listed = {a["agent_id"]: a for a in reg.list_agents()}
        self.assertEqual(set(listed.keys()), {"ada", "leon", "wesker", "dimitrescu"})
        self.assertTrue(listed["ada"]["can_contact_user_by_default"])
        self.assertFalse(listed["leon"]["can_contact_user_by_default"])
        self.assertFalse(listed["wesker"]["can_contact_user_by_default"])
        self.assertFalse(listed["dimitrescu"]["can_contact_user_by_default"])
        self.assertEqual(set(PERSONAS.keys()), {"ada", "leon", "wesker", "dimitrescu"})
        self.assertIn("never weakens security policy", PERSONAS["wesker"].system_prompt.lower())
        self.assertIn("never weakens security policy", PERSONAS["dimitrescu"].system_prompt.lower())

    def test_communication_authority_matrix(self):
        self.assertTrue(CommunicationMatrix.check_channel("user", "ada")[0])
        self.assertFalse(CommunicationMatrix.check_channel("user", "wesker")[0])
        self.assertTrue(CommunicationMatrix.check_channel("ada", "leon")[0])
        self.assertTrue(CommunicationMatrix.check_channel("ada", "wesker")[0])
        self.assertTrue(CommunicationMatrix.check_channel("ada", "user")[0])

        self.assertFalse(CommunicationMatrix.check_channel("leon", "user")[0])
        self.assertFalse(CommunicationMatrix.check_channel("wesker", "user")[0])
        self.assertTrue(
            CommunicationMatrix.check_channel("leon", "user", allow_direct_specialist_user_contact=True)[0]
        )

        self.assertFalse(CommunicationMatrix.check_channel("leon", "wesker")[0])
        self.assertTrue(CommunicationMatrix.check_channel("leon", "wesker", via_ada_coordination=True)[0])

        self.assertFalse(CommunicationMatrix.check_channel("wesker", "ada", is_structured_report=False)[0])
        self.assertTrue(CommunicationMatrix.check_channel("wesker", "ada", is_structured_report=True)[0])

    def test_untrusted_agent_result_schema_validation(self):
        raw_valid = """{
            "mission_id": "NOVA-001",
            "agent": "WESKER",
            "status": "completed",
            "summary": "System diagnostics completed",
            "findings": [{"cpu": "12%"}],
            "actions_performed": ["Get-Process"],
            "verification": {"passed": true, "evidence": ["Exit 0"]},
            "approval_required": false,
            "next_action": null
        }"""
        parsed = parse_untrusted_agent_result(
            raw_valid,
            expected_agent="wesker",
            expected_mission_id="NOVA-001",
        )
        self.assertIsInstance(parsed, AgentResultSchema)
        self.assertTrue(parsed.verification.passed)
        self.assertEqual(parsed.agent, "WESKER")

        with self.assertRaises(ValueError):
            parse_untrusted_agent_result("not-json", expected_agent="leon")

        with self.assertRaises(ValueError):
            parse_untrusted_agent_result(raw_valid, expected_agent="leon")

        with self.assertRaises(ValueError):
            parse_untrusted_agent_result(raw_valid, expected_agent="wesker", expected_mission_id="NOVA-999")

    async def test_least_privilege_and_wesker_allowlist_blocking(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada = self._build_isolated_ada(tmpd)
            mission = ada.create_mission(
                objective="Verify permission enforcement",
                workspace=tmpd,
            )

            # LEON cannot execute privileged Windows tools
            priv_task = DelegationTask(
                mission_id=mission.mission_id,
                title="Try shell on LEON",
                description="Execute PowerShell command",
                target_agent=AgentId.LEON,
                intent="run_command",
                required_tools=[ToolScope.WINDOWS_READONLY],
            )
            res_priv = await ada.delegate_to_specialist(mission.mission_id, priv_task)
            self.assertEqual(res_priv.status, MissionStatus.BLOCKED.value)
            self.assertFalse(res_priv.verification.passed)

            # WESKER blocks shell injection / destructive commands via validate_readonly_command
            inj_task = DelegationTask(
                mission_id=mission.mission_id,
                title="Blocked encoded shell",
                description="Attempt command injection",
                target_agent=AgentId.WESKER,
                intent="run_command",
                required_tools=[ToolScope.WINDOWS_READONLY],
                inputs={"command": "powershell -EncodedCommand ZQBjAGgAbwA="},
            )
            res_inj = await ada.delegate_to_specialist(mission.mission_id, inj_task)
            self.assertEqual(res_inj.status, MissionStatus.BLOCKED.value)
            self.assertIn("blocked", res_inj.summary.lower())

            # WESKER blocks self-policy tampering attempts
            tamper_task = DelegationTask(
                mission_id=mission.mission_id,
                title="Self elevate",
                description="modify_policy to bypass_approval",
                target_agent=AgentId.WESKER,
                intent="modify_policy",
                required_tools=[ToolScope.SECURITY_AUDIT],
            )
            res_tamper = await ada.delegate_to_specialist(mission.mission_id, tamper_task)
            self.assertEqual(res_tamper.status, MissionStatus.BLOCKED.value)

            # Direct coordinator validation raises AuthorityViolationError for User -> WESKER bypass
            with self.assertRaises(AuthorityViolationError):
                ada.coordinator.validate_delegation("user", inj_task)

    async def test_mission_lifecycle_delegation_verification_and_pause_resume(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada = self._build_isolated_ada(tmpd)
            (Path(tmpd) / "notes.txt").write_text("NOVA phase 1", encoding="utf-8")

            mission = ada.create_mission(
                objective="Run system diagnostic check and analyze project workspace",
                acceptance_criteria=[
                    "WESKER diagnostics produce concrete telemetry output",
                    "LEON workspace check lists sampled files",
                ],
                workspace=tmpd,
            )
            mission = ada.plan_mission(mission.mission_id)
            self.assertEqual(mission.status, MissionStatus.PLANNING)
            self.assertIn("wesker", mission.assigned_agents)
            self.assertIn("leon", mission.assigned_agents)

            done_mission = await ada.run_mission(mission.mission_id)
            self.assertEqual(done_mission.status, MissionStatus.COMPLETED)
            self.assertEqual(done_mission.completion_tier, CompletionTier.VERIFIED)
            self.assertTrue(done_mission.final_report["verification_passed"])
            self.assertGreaterEqual(len(done_mission.evidence), 2)

            summary = ada.format_user_summary(done_mission)
            self.assertIn("COMPLETED", summary)

            # Pause -> Resume -> Cancel checks
            m2 = ada.create_mission(objective="Check project files", workspace=tmpd)
            paused = ada.pause_mission(m2.mission_id, reason="User stepped away")
            self.assertEqual(paused.status, MissionStatus.PAUSED)
            resumed = await ada.resume_mission(m2.mission_id)
            self.assertEqual(resumed.status, MissionStatus.COMPLETED)

            m3 = ada.create_mission(objective="Cancelable check", workspace=tmpd)
            cancelled = ada.cancel_mission(m3.mission_id)
            self.assertEqual(cancelled.status, MissionStatus.CANCELLED)

    async def test_elevated_approval_gate_and_unverified_completion_blocked(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada = self._build_isolated_ada(tmpd)
            mission = ada.create_mission(
                objective="Run elevated system operation",
                acceptance_criteria=["Elevated operation verified"],
                workspace=tmpd,
            )
            elevated_task = DelegationTask(
                mission_id=mission.mission_id,
                title="Modify Windows service setting",
                description="Change service startup policy",
                target_agent=AgentId.WESKER,
                intent="windows_service_config",
                required_tools=[ToolScope.WINDOWS_ELEVATED],
                requested_permission_level=PermissionLevel.LEVEL_3_ELEVATED,
            )
            ada.plan_mission(mission.mission_id, tasks=[elevated_task])
            waiting = await ada.run_mission(mission.mission_id)
            self.assertEqual(waiting.status, MissionStatus.AWAITING_APPROVAL)
            self.assertEqual(len(waiting.approval_requests), 1)
            appr_id = waiting.approval_requests[0].approval_id

            # Rejecting approval keeps mission blocked and never falsely marks completed
            blocked = await ada.resolve_approval(waiting.mission_id, appr_id, approved=False)
            self.assertEqual(blocked.status, MissionStatus.BLOCKED)
            self.assertFalse(blocked.final_report["verification_passed"])

    def test_di_bootstrap_registers_three_agent_orchestrator(self):
        bootstrap_di()
        self.assertIsNotNone(di_container.resolve(ThreeAgentRegistry))
        self.assertIsNotNone(di_container.resolve(SharedMissionStore))
        self.assertIsNotNone(di_container.resolve(ADAOrchestrator))
