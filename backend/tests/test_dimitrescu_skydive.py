"""Verification suite for Lady Dimitrescu (4th Specialist) and Skydive Windows engine."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image, ImageDraw

from backend.agents.coordination import (
    AgentId,
    CommunicationMatrix,
    MissionStatus,
    PermissionLevel,
    SharedMissionStore,
    ThreeAgentRegistry,
)
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.specialists.dimitrescu import DIMITRESCUSpecialist
from backend.database.action_log import ActionAuditLog
from backend.skydive.capture_ring import ChangeGate, FrameRing, SkydiveCapturer
from backend.skydive.instant_and_safety import evaluate_gui_command, match_instant_command
from backend.skydive.practical_runner import (
    PracticalResult,
    SkydivePracticalRunner,
    build_procedural_car_bpy_script,
    validate_script_ast,
)
from backend.skydive.windows_control import KillSwitch
from backend.voice.rvc_engine import RVCVoiceEngine


class TestDimitrescuSkydive(unittest.IsolatedAsyncioTestCase):
    def test_change_gate_and_frame_ring_skip_identical_frames(self):
        img1 = Image.new("RGB", (1920, 1080), (15, 20, 30))
        img2 = img1.copy()
        img3 = img1.copy()
        ImageDraw.Draw(img3).rectangle((200, 200, 800, 600), fill=(240, 200, 40))

        seq_imgs = iter([img1, img2, img3])
        ring = FrameRing(size=4)
        cap = SkydiveCapturer(
            ring=ring,
            gate=ChangeGate(threshold=1.5, heartbeat_s=60.0),
            max_edge=1280,
            grab_fn=lambda: next(seq_imgs),
            window_info_fn=lambda: ("Blender 4.2", "blender.exe", 4242),
        )

        f1 = cap.capture_once()
        f2 = cap.capture_once()
        f3 = cap.capture_once()

        self.assertIsNotNone(f1)
        self.assertEqual(f1.width, 1280)
        self.assertEqual(f1.height, 720)
        self.assertIsNone(f2)  # Unchanged screen should not burn tokens/ring slots
        self.assertIsNotNone(f3)
        self.assertEqual(ring.changes, 2)
        self.assertEqual(cap.stats["skipped_unchanged"], 1)

    def test_instant_command_grammar_and_risky_safety_gate(self):
        act_scroll = match_instant_command("please scroll down 5")
        self.assertIsNotNone(act_scroll)
        self.assertEqual(act_scroll.verb, "scroll")
        self.assertEqual(act_scroll.args["notches"], 5)

        act_tab = match_instant_command("hey dimistreu next tab")
        self.assertIsNotNone(act_tab)
        self.assertEqual(act_tab.args["combo"], "ctrl+tab")

        # Compound requests MUST bypass 0ms instant grammar and go to multi-step planner
        self.assertIsNone(match_instant_command("download blender and make a 3d model of the car"))

        # Password fields & shell injections hard denied; Send/Delete/Close combos ask confirmation
        self.assertEqual(
            evaluate_gui_command("type secret", target_is_password=True).verdict,
            "deny",
        )
        self.assertEqual(
            evaluate_gui_command("powershell -EncodedCommand ZABpAHIA").verdict,
            "deny",
        )
        self.assertEqual(
            evaluate_gui_command("click Delete File", target_element_name="Delete File").verdict,
            "confirm",
        )
        self.assertEqual(evaluate_gui_command("press alt+f4").verdict, "confirm")
        self.assertEqual(evaluate_gui_command("scroll down 3").verdict, "allow")

    def test_kill_switch_double_escape_window(self):
        ks = KillSwitch(window_s=1.0)
        self.assertFalse(ks.on_escape(10.0))
        self.assertFalse(ks.stopped)
        # Outside window -> does not stop
        self.assertFalse(ks.on_escape(12.2))
        self.assertFalse(ks.stopped)
        # Double Esc inside 1.0s -> stops immediately
        self.assertTrue(ks.on_escape(12.8))
        self.assertTrue(ks.stopped)
        self.assertEqual(ks.reason, "Esc pressed twice")
        ks.reset()
        self.assertFalse(ks.stopped)

    def test_ast_safety_and_procedural_car_bpy_generation(self):
        with tempfile.TemporaryDirectory() as tmpd:
            blend_p = Path(tmpd) / "car.blend"
            render_p = Path(tmpd) / "car.png"
            car_py = build_procedural_car_bpy_script(blend_p, render_p)
            ok, msg = validate_script_ast(car_py)
            self.assertTrue(ok, msg)
            self.assertIn("Wheel_FR", car_py)
            self.assertIn("Car_Chassis", car_py)

            bad_ok, bad_msg = validate_script_ast("import subprocess\nsubprocess.run(['calc'])")
            self.assertFalse(bad_ok)
            self.assertIn("subprocess", bad_msg)

    def test_rvc_dimitrescu_alias_and_communication_matrix(self):
        self.assertEqual(RVCVoiceEngine.normalize_agent_id("dimistreu"), "dimitrescu")
        self.assertEqual(RVCVoiceEngine.normalize_agent_id("Lady Dimitrescu"), "dimitrescu")
        self.assertEqual(RVCVoiceEngine.normalize_agent_id("alcina"), "dimitrescu")
        self.assertTrue(CommunicationMatrix.check_channel("ada", "dimitrescu")[0])
        self.assertTrue(CommunicationMatrix.check_channel("dimitrescu", "ada", is_structured_report=True)[0])
        self.assertFalse(CommunicationMatrix.check_channel("dimitrescu", "user")[0])

    async def test_compound_blender_mission_stages_install_approval_then_runs_car_bpy(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            store = SharedMissionStore(
                store_dir=root / "missions",
                audit_log=ActionAuditLog(db_path=str(root / "audit.db")),
            )
            fake_runner = MagicMock(spec=SkydivePracticalRunner)
            fake_runner.install_software_verified.return_value = PracticalResult(
                ok=True,
                summary="Installed and verified Blender via winget.",
                artifacts=[str(root / "blender.exe")],
                returncode=0,
                verification_notes=["winget exit=0"],
            )
            car_blend = root / "workspace" / "skydive" / "blender" / "car.blend"
            car_blend.parent.mkdir(parents=True, exist_ok=True)
            car_blend.write_text("BLEND", encoding="utf-8")
            fake_runner.execute_blender_task.return_value = PracticalResult(
                ok=True,
                summary="Blender executed procedural car script cleanly.",
                artifacts=[str(car_blend)],
                returncode=0,
                verification_notes=["Saved .blend"],
            )

            offline_brain_pm = SimpleNamespace(_bootstrapped=True, registry=SimpleNamespace(providers={}))
            from backend.agents.cognitive_brain import AgentCognitiveBrain

            brain = AgentCognitiveBrain(provider_manager=offline_brain_pm)
            dim = DIMITRESCUSpecialist(
                runner=fake_runner,
                audit_log=store.audit_log,
                brain=brain,
            )
            ada = ADAOrchestrator(
                registry=ThreeAgentRegistry(),
                mission_store=store,
                dimitrescu=dim,
                brain=brain,
            )

            m = ada.create_mission(
                objective="download blender and make a 3d model of the car",
                workspace=tmpd,
            )
            planned = ada.plan_mission(m.mission_id)
            self.assertEqual([t.target_agent for t in planned.tasks], [AgentId.DIMITRESCU, AgentId.DIMITRESCU])
            self.assertEqual([t.intent for t in planned.tasks], ["install_software", "blender_script"])
            self.assertEqual(planned.tasks[1].dependencies, [planned.tasks[0].task_id])

            paused = await ada.run_mission(m.mission_id)
            self.assertEqual(paused.status, MissionStatus.AWAITING_APPROVAL)
            fake_runner.install_software_verified.assert_not_called()
            fake_runner.execute_blender_task.assert_not_called()

            appr_id = paused.approval_requests[0].approval_id
            completed = await ada.resolve_approval(m.mission_id, appr_id, approved=True, resolved_by="user")
            self.assertEqual(completed.status, MissionStatus.COMPLETED)
            fake_runner.install_software_verified.assert_called_once()
            fake_runner.execute_blender_task.assert_called_once()

    def test_skydive_rest_endpoints_status_and_stop(self):
        from fastapi.testclient import TestClient
        from backend.core.auth import remote_auth
        from backend.main import app
        from backend.skydive.windows_control import skydive_kill_switch

        client = TestClient(app)
        # Unauthenticated TestClient request must be rejected cleanly (401)
        self.assertEqual(client.get("/api/skydive/status").status_code, 401)
        self.assertEqual(client.post("/api/skydive/stop").status_code, 401)

        token = remote_auth.create_session_token(subject="test:dimitrescu")
        headers = {"Authorization": f"Bearer {token}"}

        res = client.get("/api/skydive/status", headers=headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("skydive", data)

        stop_res = client.post("/api/skydive/stop", headers=headers)
        self.assertEqual(stop_res.status_code, 200)
        self.assertEqual(stop_res.json()["status"], "STOPPED")
        self.assertTrue(skydive_kill_switch.stopped)
        skydive_kill_switch.reset()

    def test_agents_voices_includes_dimitrescu(self):
        from fastapi.testclient import TestClient
        from backend.main import app

        client = TestClient(app)
        resp = client.get("/api/agents/voices")
        self.assertEqual(resp.status_code, 200)
        voices = resp.json().get("voices", {})
        self.assertIn("dimitrescu", voices)
        self.assertTrue(voices["dimitrescu"]["available"])

    async def test_kernel_chat_fast_path_dimistreu_alias_say(self):
        from backend.kernel.core import NovaKernel
        from backend.kernel.schema import KernelRequest

        k = NovaKernel()
        await k.startup()
        try:
            resp = await k.dispatch(KernelRequest(user_input="ask dimistreu to say hello", conversation_id="test_dim_say"))
            self.assertIn("[DIMITRESCU]", resp.content)
            segs = (resp.metrics or {}).get("spoken_segments") or []
            self.assertEqual(len(segs), 1)
            self.assertEqual(segs[0]["agent"], "dimitrescu")

            # Bare prefix without "ask ... to" must also route cleanly
            resp_bare = await k.dispatch(KernelRequest(user_input="dimistreu say ready now", conversation_id="test_dim_say2"))
            # Bare "dimistreu ..." dispatches via single_task_m into DIMITRESCU orchestrator mission
            self.assertIn("DIMITRESCU", resp_bare.content)
        finally:
            await k.shutdown()

    async def test_compound_notepad_write_routing_and_honest_failure(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            store = SharedMissionStore(
                store_dir=root / "missions",
                audit_log=ActionAuditLog(db_path=str(root / "audit.db")),
            )
            fake_runner = MagicMock(spec=SkydivePracticalRunner)
            # 1. Verify honest failure when Skydive step cannot execute (must NEVER mark COMPLETED!)
            fake_runner.execute_gui_command.return_value = {
                "ok": False,
                "status": "needs_planner",
                "reason": "Could not execute GUI step automatically.",
                "actions": [],
                "evidence": [],
            }
            fake_runner.observe_screen.return_value = {"ok": True, "window_title": "Desktop", "uia_count": 3, "frame_size": (1280, 720)}
            from backend.agents.cognitive_brain import AgentCognitiveBrain
            offline_pm = SimpleNamespace(_bootstrapped=True, registry=SimpleNamespace(providers={}))
            brain = AgentCognitiveBrain(provider_manager=offline_pm)
            dim = DIMITRESCUSpecialist(runner=fake_runner, audit_log=store.audit_log, brain=brain)
            ada = ADAOrchestrator(registry=ThreeAgentRegistry(), mission_store=store, dimitrescu=dim, brain=brain)

            m_fail = ada.create_mission(objective="skydive: open unknownapp and frobnicate", workspace=tmpd)
            p_fail = ada.plan_mission(m_fail.mission_id)
            self.assertEqual(p_fail.tasks[0].target_agent, AgentId.DIMITRESCU)
            res_fail = await ada.run_mission(m_fail.mission_id)
            self.assertNotEqual(res_fail.status, MissionStatus.COMPLETED)

            # 2. Verify "open notepad and wirte i am ready" (even without "skydive:") routes to DIMITRESCU and executes
            fake_runner.execute_gui_command.return_value = {
                "ok": True,
                "status": "completed",
                "actions": ["open:notepad", "write:i am ready"],
                "evidence": ["Opened and verified Notepad.", "Verified text written into Notepad: 'i am ready'"],
                "summary": "Opened and verified Notepad; Verified text written into Notepad: 'i am ready'",
            }
            m_ok = ada.create_mission(objective="open notepad and wirte i am ready", workspace=tmpd)
            p_ok = ada.plan_mission(m_ok.mission_id)
            self.assertEqual(p_ok.tasks[0].target_agent, AgentId.DIMITRESCU)
            self.assertEqual(p_ok.tasks[0].intent, "skydive_gui_action")
            self.assertEqual(p_ok.tasks[0].inputs["command"], "open notepad and wirte i am ready")
            res_ok = await ada.run_mission(m_ok.mission_id)
            self.assertEqual(res_ok.status, MissionStatus.COMPLETED)

    def test_terminal_drdoom_bg_cmd_powershell_routing(self):
        with tempfile.TemporaryDirectory() as tmpd:
            store = SharedMissionStore(store_dir=Path(tmpd) / "missions")
            ada = ADAOrchestrator(mission_store=store)
            m = ada.create_mission(objective="ti apply drdoom img in bg in cmd and powershell", workspace=tmpd)
            planned = ada.plan_mission(m.mission_id)
            self.assertEqual(len(planned.tasks), 1)
            t = planned.tasks[0]
            self.assertEqual(t.target_agent, AgentId.WESKER)
            self.assertEqual(t.intent, "configure_terminal_theme")
            self.assertEqual(t.inputs.get("image_subject"), "drdoom")
            self.assertEqual(t.inputs.get("image_opacity"), 0.25)

    def test_download_telegram_from_brave_broswer_routing_and_runner(self):
        with tempfile.TemporaryDirectory() as tmpd:
            store = SharedMissionStore(store_dir=Path(tmpd) / "missions")
            ada = ADAOrchestrator(mission_store=store)
            m = ada.create_mission(objective="download telegram desktop from brave broswer", workspace=tmpd)
            planned = ada.plan_mission(m.mission_id)
            self.assertEqual(len(planned.tasks), 1)
            t = planned.tasks[0]
            self.assertEqual(t.target_agent, AgentId.DIMITRESCU)
            self.assertEqual(t.intent, "skydive_gui_action")

            from unittest.mock import patch

            runner = SkydivePracticalRunner()
            with patch("backend.skydive.practical_runner.subprocess.Popen") as popen_mock:
                res = runner.execute_gui_command("skydive: download telegram desktop from brave broswer")
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["status"], "completed")
            self.assertIn("https://desktop.telegram.org/", res["summary"])
            popen_mock.assert_called_once()
            args = popen_mock.call_args[0][0]
            self.assertIn("https://desktop.telegram.org/", args)


if __name__ == "__main__":
    unittest.main()
