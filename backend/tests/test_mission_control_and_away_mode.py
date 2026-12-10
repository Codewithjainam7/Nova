"""Phase 6 verification tests: Away Mode, Grounded Briefing, Mission Control & Remote Auth."""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from backend.agents.coordination import SharedMissionStore
from backend.agents.coordination.schema import (
    AgentId,
    ApprovalRequestRecord,
    MissionStatus,
    PermissionLevel,
)
from backend.agents.orchestrator import ADAOrchestrator
from backend.core.auth import remote_auth
from backend.core.away_mode import AwayModeManager, LOCAL_PC_CONSTRAINT_NOTICE, away_mode_manager
from backend.core.di import di_container
from backend.database.action_log import ActionAuditLog
from backend.events import EventSource, NovaEventBus, NotificationPolicyEngine, nova_event_bus
from backend.events.event_classifier import EventClassifier
from backend.proactive.briefing import BriefingEngine


class TestAwayModeAndBriefing(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.policy = NotificationPolicyEngine(state_path=str(self.root / "policy.json"))
        self.away = AwayModeManager(state_path=str(self.root / "away.json"), policy_engine=self.policy)
        self.store = SharedMissionStore(store_dir=str(self.root / "missions"))
        self.bus = NovaEventBus(store_path=str(self.root / "events.json"))
        self.audit = ActionAuditLog(db_path=str(self.root / "audit.db"))

    def tearDown(self):
        self.tmp.cleanup()

    async def test_away_mode_enforces_local_pc_notice_queues_hardware_and_suppresses_routine(self):
        st = self.away.enable(note="Stepped out for 2 hours")
        self.assertTrue(st.enabled)
        self.assertIn("powered on", st.local_pc_notice.lower())
        self.assertIn("sleeping or powered-off", st.local_pc_notice.lower())
        self.assertTrue(self.policy.get_preferences().away_mode)
        self.assertFalse(self.policy.get_preferences().normal_call_enabled)

        # Safe unattended diagnostic task runs allowed
        safe_gate = self.away.evaluate_task(
            task_id="t_safe",
            description="Run read-only diagnostic check",
            permission_level=1,
            unattended_authorized=True,
        )
        self.assertTrue(safe_gate["allowed"])
        self.assertFalse(safe_gate["queued"])

        # Task requiring local hardware or elevated permission is queued for review
        hw_gate = self.away.evaluate_task(
            task_id="t_cam",
            description="Capture live webcam verification",
            mission_id="NOVA-TEST1",
            requires_local_hardware=True,
        )
        self.assertFalse(hw_gate["allowed"])
        self.assertTrue(hw_gate["queued"])

        elev_gate = self.away.evaluate_task(
            task_id="t_elev",
            description="Install new system service",
            mission_id="NOVA-TEST1",
            permission_level=3,
            requires_approval=True,
        )
        self.assertFalse(elev_gate["allowed"])
        self.assertTrue(elev_gate["queued"])
        self.assertEqual(len(self.away.list_queued_tasks()), 2)

        resolved = self.away.resolve_queued_task("t_cam", approved=True, resolved_by="remote_user")
        self.assertEqual(resolved.status, "approved")
        self.assertEqual(len(self.away.list_queued_tasks()), 1)

        snap = self.away.run_health_snapshot()
        self.assertTrue(snap["pc_online"])

        st_off = self.away.disable()
        self.assertFalse(st_off.enabled)
        self.assertFalse(self.policy.get_preferences().away_mode)

    async def test_briefing_grounds_missions_approvals_and_never_invents_meetings(self):
        orch = ADAOrchestrator(mission_store=self.store)
        m_done = orch.create_mission(objective="Completed health check")
        self.store.add_checkpoint(m_done, status=MissionStatus.COMPLETED, actor="ada", note="Done")

        m_blk = orch.create_mission(objective="Blocked staging push")
        self.store.stage_approval_request(
            m_blk,
            ApprovalRequestRecord(
                mission_id=m_blk.mission_id,
                task_id="t_push",
                requested_by_agent=AgentId.WESKER.value,
                permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                action_description="Restart backend worker service",
                expected_impact="Briefly interrupts worker socket",
            ),
        )
        self.store.add_checkpoint(m_blk, status=MissionStatus.BLOCKED, actor="ada", note="Awaiting restart approval")

        self.audit.log_action("ex1", "t1", "system_health", "wesker", "ports", status="verified")
        pm = MagicMock()
        pm.generate = None

        engine = BriefingEngine(pm)
        b1 = await engine.generate_structured_briefing(
            audit_log=self.audit,
            mission_store=self.store,
            event_bus=self.bus,
            away_mgr=self.away,
        )
        self.assertFalse(b1["calendar_connected"])
        self.assertEqual(len(b1["upcoming_deadlines"]), 0)
        self.assertIn("No verified calendar integration connected", b1["calendar_notice"])
        self.assertEqual(len(b1["completed_work"]), 1)
        self.assertEqual(len(b1["blocked_tasks"]), 1)
        self.assertGreaterEqual(len(b1["awaiting_decisions"]), 1)

        # Now add a verified calendar event and confirm it surfaces honestly
        cal_evt = EventClassifier.classify(
            source=EventSource.CALENDAR,
            event_type="meeting_reminder",
            title="Capstone Review",
            emitter="google_calendar",
            metadata={
                "provider": "google_calendar",
                "calendar_event_id": "cal_77",
                "start_time": "2026-12-11T16:00:00+00:00",
            },
        ).event
        await self.bus.publish_event(cal_evt)

        b2 = await engine.generate_structured_briefing(
            audit_log=self.audit,
            mission_store=self.store,
            event_bus=self.bus,
            away_mgr=self.away,
        )
        self.assertTrue(b2["calendar_connected"])
        self.assertEqual(b2["upcoming_deadlines"][0]["title"], "Capstone Review")


class TestMissionControlAPIAndAuth(unittest.TestCase):
    def setUp(self):
        from backend.main import app

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.orig_away_path = away_mode_manager.state_path
        self.orig_away_state = away_mode_manager.state.model_copy(deep=True)
        away_mode_manager.state_path = self.root / "away.json"
        away_mode_manager.state = away_mode_manager.state.model_copy(update={"enabled": False, "queued_tasks": []})

        self.orig_orch = di_container.resolve(ADAOrchestrator)
        self.test_store = SharedMissionStore(store_dir=str(self.root / "missions"))
        self.test_orch = ADAOrchestrator(mission_store=self.test_store)
        di_container.register_singleton(SharedMissionStore, self.test_store)
        di_container.register_singleton(ADAOrchestrator, self.test_orch)

        self.token = remote_auth.create_session_token(subject="mobile:test_phase6")
        self.headers = {"Authorization": f"Bearer {self.token}"}

        self.client = TestClient(app)

    def tearDown(self):
        away_mode_manager.state_path = self.orig_away_path
        away_mode_manager.state = self.orig_away_state
        if self.orig_orch is not None:
            di_container.register_singleton(ADAOrchestrator, self.orig_orch)
            di_container.register_singleton(SharedMissionStore, self.orig_orch.mission_store)
        self.tmp.cleanup()

    def test_unauthenticated_mission_control_blocked_and_authenticated_flows_work(self):
        # 1. Auth enforcement across all Phase 6 endpoints
        for route in (
            "/api/agents",
            "/api/missions",
            "/api/approvals",
            "/api/calls",
            "/api/away-mode",
            "/api/briefing/structured",
        ):
            self.assertEqual(self.client.get(route).status_code, 401, f"Expected 401 on {route}")

        # 2. /api/agents shows ADA, LEON, WESKER, Antigravity + Git status preserving uncommitted edits
        ag_resp = self.client.get("/api/agents", headers=self.headers)
        self.assertEqual(ag_resp.status_code, 200)
        ag_data = ag_resp.json()
        ids = {a["agent_id"] for a in ag_data["agents"]}
        self.assertEqual(ids, {"ada", "leon", "wesker", "antigravity"})
        self.assertTrue(ag_data["git"]["ok"])

        # 3. Create mission, pause, resume, stage approval -> resolve remotely, and toggle Away Mode
        c_resp = self.client.post(
            "/api/missions/create",
            headers=self.headers,
            json={"objective": "Verify Phase 6 Mission Control end-to-end", "priority": "high"},
        )
        self.assertEqual(c_resp.status_code, 200)
        mission_id = c_resp.json()["mission"]["mission_id"]

        m_list = self.client.get("/api/missions", headers=self.headers).json()["missions"]
        self.assertTrue(any(m["mission_id"] == mission_id for m in m_list))

        p_resp = self.client.post(
            f"/api/missions/{mission_id}/pause",
            headers=self.headers,
            json={"reason": "Remote pause test"},
        )
        self.assertEqual(p_resp.status_code, 200)
        self.assertEqual(p_resp.json()["mission"]["status"], "paused")

        # Stage elevated approval directly on mission & resolve via /api/approvals/{id}/resolve
        mission_obj = self.test_store.load(mission_id)
        ap_rec = ApprovalRequestRecord(
            mission_id=mission_id,
            task_id="t_remote_check",
            requested_by_agent=AgentId.WESKER.value,
            permission_level=PermissionLevel.LEVEL_3_ELEVATED,
            action_description="Apply allowlisted diagnostic check",
            expected_impact="Safe read/restart operation",
        )
        self.test_store.stage_approval_request(mission_obj, ap_rec)

        ap_list = self.client.get("/api/approvals", headers=self.headers).json()["pending"]
        self.assertTrue(any(a["approval_id"] == ap_rec.approval_id for a in ap_list))

        res_ap = self.client.post(
            f"/api/approvals/{ap_rec.approval_id}/resolve",
            headers=self.headers,
            json={"approved": True, "mission_id": mission_id, "kind": "mission_approval", "resolved_by": "mobile_remote"},
        )
        self.assertEqual(res_ap.status_code, 200)
        self.assertEqual(res_ap.json()["status"], "APPROVED")

        # Enable & verify Away Mode remotely
        aw_on = self.client.post(
            "/api/away-mode/enable",
            headers=self.headers,
            json={"note": "Away test"},
        )
        self.assertEqual(aw_on.status_code, 200)
        self.assertTrue(aw_on.json()["away_mode"]["enabled"])
        self.assertEqual(aw_on.json()["away_mode"]["local_pc_notice"], LOCAL_PC_CONSTRAINT_NOTICE)

        br = self.client.get("/api/briefing/structured", headers=self.headers)
        self.assertEqual(br.status_code, 200)
        self.assertIn("summary", br.json()["briefing"])

        aw_off = self.client.post("/api/away-mode/disable", headers=self.headers)
        self.assertEqual(aw_off.status_code, 200)
        self.assertFalse(aw_off.json()["away_mode"]["enabled"])


if __name__ == "__main__":
    unittest.main()
