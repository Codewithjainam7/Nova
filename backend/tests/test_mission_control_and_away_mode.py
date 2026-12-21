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

        # 2. /api/agents shows ADA, LEON, WESKER, DIMITRESCU, Antigravity + Git status preserving uncommitted edits
        ag_resp = self.client.get("/api/agents", headers=self.headers)
        self.assertEqual(ag_resp.status_code, 200)
        ag_data = ag_resp.json()
        ids = {a["agent_id"] for a in ag_data["agents"]}
        self.assertEqual(ids, {"ada", "leon", "wesker", "dimitrescu", "antigravity"})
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

    def test_runtime_regressions_routing_auth_agy_tts(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from backend.core.auth import RemoteAuthManager
        from backend.autonomous.antigravity_adapter import AntigravityAdapter
        import backend.main as main_mod

        # 1. ANDROID_PIN fallback & IPv6 loopback host handling
        tmp_pin_mgr = RemoteAuthManager()
        with patch.dict(os.environ, {"ADA_MOBILE_PIN": "", "ANDROID_PIN": "654321"}, clear=False):
            self.assertEqual(tmp_pin_mgr.get_or_init_pin(), "654321")

        req_v6 = SimpleNamespace(
            client=SimpleNamespace(host="::1"),
            headers={"host": "[::1]:8000"},
        )
        self.assertFalse(remote_auth.is_remote_request(req_v6))

        # 2. Antigravity availability mapping in /api/agents
        with patch.object(
            AntigravityAdapter,
            "check_availability",
            return_value={"available": True, "binary": "C:\\agy.EXE", "version": "1.5.27"},
        ):
            ag_resp = self.client.get("/api/agents", headers=self.headers)
        self.assertEqual(ag_resp.status_code, 200)
        agy_row = next(a for a in ag_resp.json()["agents"] if a["agent_id"] == "antigravity")
        self.assertEqual(agy_row["status"], "available")
        self.assertEqual(agy_row["cli_version"], "1.5.27")

        # 3. Word-boundary & code-inspection routing (no false WESKER port_audit on "report" or code files)
        orch = ADAOrchestrator(mission_store=self.test_store)
        m_rep = orch.create_mission(objective="Research FastAPI lifespan best practices and prepare report")
        tasks_rep = orch._decompose_objective(m_rep)
        self.assertTrue(tasks_rep)
        self.assertTrue(all(t.target_agent == AgentId.LEON for t in tasks_rep))

        m_code = orch.create_mission(
            objective="Inspect backend/core/auth.py health endpoint protection without editing",
            workspace=os.getcwd(),
        )
        tasks_code = orch._decompose_objective(m_code)
        self.assertEqual([t.target_agent for t in tasks_code], [AgentId.LEON])
        self.assertEqual(tasks_code[0].intent, "code_review")
        self.assertTrue(tasks_code[0].inputs.get("file_path", "").endswith("auth.py"))

        # 4. Briefing TTS normalization & sentence chunking
        cleaned = main_mod._clean_tts_text("Time is 03:03\u202fAM \u2014 all nominal.")
        self.assertNotIn("\u202f", cleaned)
        self.assertNotIn("\u2014", cleaned)
        long_txt = "Sentence one confirms status. " * 12
        chunks = main_mod._split_tts_chunks(long_txt.strip(), max_chars=120)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(len(c) <= 120 for c in chunks))

        # 5. Media controller active-session selection (playing beats stale paused current)
        from backend.island.media_controller import _select_active_session

        class _Sess:
            def __init__(self, pb_status):
                self._st = pb_status

            def get_playback_info(self):
                return SimpleNamespace(playback_status=self._st)

        paused_cur = _Sess(5)
        playing_spotify = _Sess(4)
        fake_mgr = SimpleNamespace(
            get_sessions=lambda: [paused_cur, playing_spotify],
            get_current_session=lambda: paused_cur,
        )
        self.assertIs(_select_active_session(fake_mgr), playing_spotify)

        # 6. FaceIdentity idle auto-release timer cleans up _live_cap when frontend disconnects
        import time
        from backend.vision.face_identity import FaceIdentityEngine

        released_flags = []

        class _FakeAutoRelCap:
            def __init__(self, *args, **kwargs):
                self.opened = True

            def isOpened(self):
                return self.opened

            def set(self, *args):
                return True

            def get(self, *args):
                return 0.0

            def grab(self):
                return True

            def read(self):
                import numpy as np
                return (True, np.full((64, 64, 3), 100, dtype=np.uint8))

            def release(self):
                if self.opened:
                    self.opened = False
                    released_flags.append(True)

        with tempfile.TemporaryDirectory() as tmpd:
            eng_rel = FaceIdentityEngine(gallery_path=Path(tmpd) / "g.json", sync_profile=False, watch_dirs=[])
            with patch("cv2.VideoCapture", _FakeAutoRelCap):
                frm_rel = eng_rel.capture_webcam_frame(warmup_frames=1, keep_open=True)
            self.assertIsNotNone(frm_rel)
            with eng_rel._live_cam_lock:
                eng_rel._schedule_live_cap_release_locked(idle_seconds=0.1)
            time.sleep(0.35)
            self.assertEqual(released_flags, [True])

    def test_rvc_voice_engine_and_api_tts_specialist_routing(self):
        import asyncio
        import numpy as np
        from unittest.mock import AsyncMock, patch
        import backend.main as main_mod
        from backend.agents.personas.leon_persona import LEON_PERSONA
        from backend.agents.personas.wesker_persona import WESKER_PERSONA
        from backend.voice.providers import SpeechSynthesizer
        from backend.voice.rvc_engine import (
            decode_audio_bytes_16k,
            encode_mp3_bytes,
            rvc_voice_engine,
        )

        # 1. Personas keep governance locked (never address user directly) & base voices set
        self.assertFalse(LEON_PERSONA.can_address_user_directly)
        self.assertFalse(WESKER_PERSONA.can_address_user_directly)
        self.assertEqual(rvc_voice_engine.normalize_agent_id("LEON"), "leon")
        self.assertEqual(rvc_voice_engine.normalize_agent_id("rvc-wesker"), "wesker")
        self.assertIsNone(rvc_voice_engine.normalize_agent_id("ada"))
        self.assertEqual(rvc_voice_engine.get_base_tts_voice("leon"), "en-US-GuyNeural")
        self.assertEqual(rvc_voice_engine.get_base_tts_voice("wesker"), "en-GB-RyanNeural")

        # 2. PyAV in-memory MP3 encode/decode roundtrip check at 40 kHz (non-standard MPEG rate -> 44.1 kHz)
        t = np.arange(8000, dtype=np.float32) / 40000.0
        pcm_in = 0.25 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
        encoded_mp3 = encode_mp3_bytes(pcm_in, sample_rate=40000)
        self.assertGreater(len(encoded_mp3), 500)
        decoded_16k = decode_audio_bytes_16k(encoded_mp3)
        self.assertGreater(decoded_16k.size, 2500)

        # 3. GET /api/agents/voices status endpoint reports ADA, LEON, WESKER
        v_resp = self.client.get("/api/agents/voices", headers=self.headers)
        self.assertEqual(v_resp.status_code, 200)
        voices_payload = v_resp.json()["voices"]
        self.assertIn("ada", voices_payload)
        self.assertIn("leon", voices_payload)
        self.assertIn("wesker", voices_payload)

        # 4. /api/tts routes LEON & WESKER through their base EdgeTTS voices -> RVC engine, preserving ADA Sonia
        seen_calls = []

        async def _fake_edgetts_hedged(clean_text, target_voice):
            seen_calls.append(("tts", clean_text, target_voice))
            return encoded_mp3

        def _fake_convert_mp3(agent_id, mp3_bytes):
            seen_calls.append(("rvc", agent_id, len(mp3_bytes)))
            return b"RVC_MP3_" + agent_id.encode("ascii") + mp3_bytes[:32]

        main_mod._TTS_CACHE.clear()
        with (
            patch.object(main_mod, "_synthesize_edgetts_hedged", side_effect=_fake_edgetts_hedged),
            patch.object(rvc_voice_engine, "is_available", return_value=True),
            patch.object(rvc_voice_engine, "convert_mp3", side_effect=_fake_convert_mp3),
        ):
            r_leon = self.client.get("/api/tts", params={"text": "Leon unit check", "agent": "leon"}, headers=self.headers)
            self.assertEqual(r_leon.status_code, 200)
            self.assertEqual(r_leon.headers.get("X-ADA-Voice"), "rvc-leon")
            self.assertTrue(r_leon.content.startswith(b"RVC_MP3_leon"))

            r_wesker = self.client.get("/api/tts", params={"text": "Wesker unit check", "agent": "wesker"}, headers=self.headers)
            self.assertEqual(r_wesker.status_code, 200)
            self.assertEqual(r_wesker.headers.get("X-ADA-Voice"), "rvc-wesker")
            self.assertTrue(r_wesker.content.startswith(b"RVC_MP3_wesker"))

            # Graceful fallback when convert_mp3 returns None
            with patch.object(rvc_voice_engine, "convert_mp3", return_value=None):
                r_fb = self.client.get("/api/tts", params={"text": "Leon fallback line", "agent": "leon"}, headers=self.headers)
                self.assertEqual(r_fb.status_code, 200)
                self.assertEqual(r_fb.content, encoded_mp3)

        self.assertIn(("tts", "Leon unit check", "en-US-GuyNeural"), seen_calls)
        self.assertIn(("tts", "Wesker unit check", "en-GB-RyanNeural"), seen_calls)
        self.assertIn(("rvc", "leon", len(encoded_mp3)), seen_calls)
        self.assertIn(("rvc", "wesker", len(encoded_mp3)), seen_calls)

        # 5. SpeechSynthesizer instantiates cleanly and passes agent_id cleanly
        synth = SpeechSynthesizer()
        self.assertEqual(synth.voice, os.getenv("ADA_VOICE", "en-GB-SoniaNeural"))
        async def _check_synth_none():
            with (
                patch("edge_tts.Communicate") as mock_comm,
                patch.object(rvc_voice_engine, "is_available", return_value=True),
                patch.object(rvc_voice_engine, "convert_mp3", return_value=b"SYNTH_RVC_LEON"),
            ):
                class _FakeComm:
                    async def stream(self):
                        yield {"type": "audio", "data": encoded_mp3}
                mock_comm.return_value = _FakeComm()
                res = await synth.synthesize("Status verified.", agent_id="leon")
                self.assertEqual(res, b"SYNTH_RVC_LEON")
                mock_comm.assert_called_once_with("Status verified.", "en-US-GuyNeural")
        asyncio.run(_check_synth_none())

    def test_kernel_pipeline_chat_delegation_and_spoken_segments(self):
        import asyncio
        from backend.kernel.events import KernelEventBus
        from backend.kernel.pipeline import KernelPipeline
        from backend.kernel.schema import KernelRequest, KernelState
        from backend.kernel.session import KernelSession

        async def _run():
            pipe = KernelPipeline(KernelEventBus())
            sess1 = KernelSession()
            r1 = await pipe.execute(
                sess1,
                KernelRequest(user_input="Ask Leon to say all diagnostics verified", conversation_id="conv_say"),
            )
            self.assertEqual(r1.status, KernelState.COMPLETED)
            self.assertIn("[LEON]", r1.content)
            self.assertEqual(
                r1.metrics.get("spoken_segments"),
                [{"agent": "leon", "text": "all diagnostics verified"}],
            )

            sess2 = KernelSession()
            r2 = await pipe.execute(
                sess2,
                KernelRequest(
                    user_input="Ask Wesker to check CPU, RAM, and system health",
                    conversation_id="conv_wesker",
                ),
            )
            self.assertEqual(r2.status, KernelState.COMPLETED)
            segs2 = r2.metrics.get("spoken_segments") or []
            self.assertTrue(any(s.get("agent") == "wesker" for s in segs2))

            sess3 = KernelSession()
            r3 = await pipe.execute(
                sess3,
                KernelRequest(
                    user_input="Have Leon and Wesker check CPU, RAM, and analyze backend readiness",
                    conversation_id="conv_both",
                ),
            )
            self.assertEqual(r3.status, KernelState.COMPLETED)
            segs3 = r3.metrics.get("spoken_segments") or []
            agents_spoken = {s.get("agent") for s in segs3}
            self.assertTrue({"wesker", "leon"}.issubset(agents_spoken), f"Expected both wesker and leon in {segs3}")

        asyncio.run(_run())

    def test_ada_sonia_compat_roster_resolution_and_pitch_tuning(self):
        import asyncio
        from unittest.mock import patch
        import backend.main as main_mod
        from backend.voice.providers import (
            SpeechSynthesizer,
            resolve_ada_tts_profile,
            set_cached_edgetts_roster,
        )
        from backend.voice.sonia_cloner import sonia_voice_cloner

        set_cached_edgetts_roster({"en-gb-hollieneural", "en-gb-oliverneural"})
        try:
            # 1. When OpenVoice Sonia Cloner is available and Sonia is absent from Edge roster,
            #    ADA keeps Edge Hollie unwarped (+0Hz, +12%) and applies local Sonia timbre cloning.
            with patch.object(sonia_voice_cloner, "is_available", return_value=True):
                eff_voice, eff_rate, eff_pitch, is_compat = resolve_ada_tts_profile("en-GB-SoniaNeural")
                self.assertEqual(eff_voice, "en-GB-HollieNeural")
                self.assertEqual(eff_rate, "+12%")
                self.assertEqual(eff_pitch, "+0Hz")
                self.assertTrue(is_compat)

                # Specialist base voice remains untouched
                sp_voice, _, sp_pitch, sp_compat = resolve_ada_tts_profile("en-GB-RyanNeural")
                self.assertEqual(sp_voice, "en-GB-RyanNeural")
                self.assertEqual(sp_pitch, "+0Hz")
                self.assertFalse(sp_compat)

                synth = SpeechSynthesizer()

                async def _check_clone_synth():
                    with (
                        patch("edge_tts.Communicate") as mock_comm,
                        patch.object(sonia_voice_cloner, "convert_mp3", return_value=b"CLONED_SONIA_MP3") as mock_conv,
                    ):
                        class _FakeAdaComm:
                            async def stream(self):
                                yield {"type": "audio", "data": b"RAW_HOLLIE_MP3"}

                        mock_comm.return_value = _FakeAdaComm()
                        audio = await synth.synthesize("Good afternoon, Boss.")
                        self.assertEqual(audio, b"CLONED_SONIA_MP3")
                        mock_comm.assert_called_once_with(
                            "Good afternoon, Boss.",
                            "en-GB-HollieNeural",
                            rate="+12%",
                            pitch="+0Hz",
                        )
                        mock_conv.assert_called_once_with(b"RAW_HOLLIE_MP3")

                asyncio.run(_check_clone_synth())

                # /api/tts routes ADA through EdgeTTS -> Sonia timbre cloner and stamps X-ADA-Voice header
                async def _fake_edge_single(txt, tv):
                    return b"FAKE_HOLLIE_API_MP3"

                main_mod._TTS_CACHE.clear()
                with (
                    patch.object(main_mod, "_synthesize_edgetts_single", side_effect=_fake_edge_single),
                    patch.object(sonia_voice_cloner, "convert_mp3", return_value=b"API_CLONED_SONIA_MP3") as mock_api_conv,
                ):
                    tts_resp = self.client.get("/api/tts", params={"text": "Welcome back, Boss."}, headers=self.headers)
                    self.assertEqual(tts_resp.status_code, 200)
                    self.assertEqual(tts_resp.content, b"API_CLONED_SONIA_MP3")
                    self.assertEqual(tts_resp.headers.get("X-ADA-Voice"), "en-GB-HollieNeural (sonia-clone)")
                    mock_api_conv.assert_called_once_with(b"FAKE_HOLLIE_API_MP3")

                # Azure Speech F0/S0 bypasses local cloning (uses native Microsoft Sonia directly)
                async def _fake_azure(txt, tv, rate="+12%", timeout_s=10.0):
                    return b"NATIVE_AZURE_SONIA_MP3"

                main_mod._TTS_CACHE.clear()
                with (
                    patch.dict(os.environ, {"AZURE_SPEECH_KEY": "test-key", "AZURE_SPEECH_REGION": "eastus"}),
                    patch("backend.voice.providers.synthesize_azure_speech", side_effect=_fake_azure),
                    patch.object(sonia_voice_cloner, "convert_mp3") as mock_no_conv,
                ):
                    az_resp = self.client.get("/api/tts", params={"text": "Azure native check."}, headers=self.headers)
                    self.assertEqual(az_resp.status_code, 200)
                    self.assertEqual(az_resp.content, b"NATIVE_AZURE_SONIA_MP3")
                    self.assertIn("azure", (az_resp.headers.get("X-ADA-Voice") or "").lower())
                    mock_no_conv.assert_not_called()

                # /api/agents/voices reflects Sonia cloner metadata cleanly
                v_resp = self.client.get("/api/agents/voices", headers=self.headers)
                self.assertEqual(v_resp.status_code, 200)
                ada_info = v_resp.json()["voices"]["ada"]
                self.assertEqual(ada_info["base_tts_voice"], "en-GB-SoniaNeural")
                self.assertEqual(ada_info["effective_tts_voice"], "en-GB-HollieNeural")
                self.assertTrue(ada_info["sonia_compat_active"])
                self.assertTrue(ada_info["sonia_clone_active"])

            # 2. Default zero-distortion studio path (OpenVoice opt-in off):
            #    Uses un-smeared Edge HollieNeural (-4Hz, +12%) -> lossless 2-ch stereo WAV + Kokoro offline fallback
            with patch.object(sonia_voice_cloner, "is_available", return_value=False):
                fb_voice, fb_rate, fb_pitch, fb_compat = resolve_ada_tts_profile("en-GB-SoniaNeural")
                self.assertEqual(fb_voice, "en-GB-HollieNeural")
                self.assertEqual(fb_rate, "+12%")
                self.assertEqual(fb_pitch, "-4Hz")
                self.assertTrue(fb_compat)

                v_fb = self.client.get("/api/agents/voices", headers=self.headers)
                self.assertEqual(v_fb.status_code, 200)
                ada_fb = v_fb.json()["voices"]["ada"]
                self.assertFalse(ada_fb["sonia_clone_active"])
                self.assertEqual(ada_fb["pitch_shift"], "-4Hz")

                # When Edge fails offline, /api/tts falls back cleanly to Kokoro offline British WAV (never robotic SAPI)
                from backend.voice.kokoro_tts import kokoro_tts_engine

                async def _edge_down(*args, **kwargs):
                    return None

                main_mod._TTS_CACHE.clear()
                with (
                    patch.object(main_mod, "_synthesize_edgetts_hedged", side_effect=_edge_down),
                    patch.object(kokoro_tts_engine, "is_available", return_value=True),
                    patch.object(kokoro_tts_engine, "synthesize_wav", return_value=b"RIFF_KOKORO_WAV") as mock_kok,
                ):
                    r_off = self.client.get("/api/tts", params={"text": "Offline voice check."}, headers=self.headers)
                    self.assertEqual(r_off.status_code, 200)
                    self.assertEqual(r_off.content, b"RIFF_KOKORO_WAV")
                    self.assertEqual(r_off.headers.get("X-ADA-Voice"), "offline-kokoro")
                    mock_kok.assert_called_once()

            # 3. If Microsoft restores native en-GB-SoniaNeural, revert to native automatically
            set_cached_edgetts_roster({"en-gb-sonianeural", "en-gb-hollieneural"})
            nat_voice, nat_rate, nat_pitch, nat_compat = resolve_ada_tts_profile("en-GB-SoniaNeural")
            self.assertEqual(nat_voice, "en-GB-SoniaNeural")
            self.assertEqual(nat_rate, "+12%")
            self.assertEqual(nat_pitch, "+0Hz")
            self.assertFalse(nat_compat)
        finally:
            main_mod._TTS_CACHE.clear()
            set_cached_edgetts_roster(None)

    def test_real_kokoro_offline_british_voice_and_stereo_wav(self):
        import io as _io, wave as _wave
        import numpy as np
        from backend.voice.kokoro_tts import kokoro_tts_engine
        from backend.voice.rvc_engine import encode_mp3_bytes, ensure_balanced_stereo_wav

        if not kokoro_tts_engine.is_available():
            self.skipTest("Kokoro ONNX model weights not present on disk")

        pre = kokoro_tts_engine.preload()
        self.assertTrue(pre.get("available"))
        self.assertTrue(pre.get("loaded"))

        wav_bytes = kokoro_tts_engine.synthesize_wav("System online. Good afternoon, Boss.")
        self.assertIsNotNone(wav_bytes)
        self.assertGreater(len(wav_bytes), 40000)

        with _wave.open(_io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 2)
            self.assertEqual(wf.getframerate(), 24000)
            frames = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).reshape(-1, 2)
            self.assertTrue(np.array_equal(frames[:, 0], frames[:, 1]))

        # Lossless Edge MP3 -> balanced stereo WAV preserves exact L==R channels
        t = np.linspace(0.0, 0.5, 12000, dtype=np.float32)
        src_mp3 = encode_mp3_bytes(0.2 * np.sin(2 * np.pi * 220.0 * t), sample_rate=24000, channels=1)
        bal_wav = ensure_balanced_stereo_wav(src_mp3, target_rate=24000)
        self.assertIsNotNone(bal_wav)
        with _wave.open(_io.BytesIO(bal_wav), "rb") as wf2:
            self.assertEqual(wf2.getnchannels(), 2)
            f2 = np.frombuffer(wf2.readframes(wf2.getnframes()), dtype=np.int16).reshape(-1, 2)
            self.assertTrue(np.array_equal(f2[:, 0], f2[:, 1]))

    def test_real_openvoice_sonia_cloner_preload_and_conversion(self):
        from unittest.mock import patch
        import numpy as np
        from backend.voice.rvc_engine import decode_audio_bytes, encode_mp3_bytes
        from backend.voice.sonia_cloner import sonia_voice_cloner

        with patch.dict(os.environ, {"ADA_SONIA_CLONE": "1"}):
            if not sonia_voice_cloner.is_available():
                self.skipTest("OpenVoice V2 ONNX weights not present on disk")

            pre = sonia_voice_cloner.preload()
            self.assertTrue(pre.get("available"))
            self.assertTrue(pre.get("loaded"))
            status = sonia_voice_cloner.get_status()
            self.assertGreaterEqual(status["reference_count"], 5)

            t = np.linspace(0.0, 1.2, int(22050 * 1.2), dtype=np.float32)
            synth_wave = (0.18 * np.sin(2 * np.pi * 230.0 * t) + 0.08 * np.sin(2 * np.pi * 460.0 * t)).astype(np.float32)
            in_mp3 = encode_mp3_bytes(synth_wave, sample_rate=22050)
            out_mp3 = sonia_voice_cloner.convert_mp3(in_mp3)
            self.assertIsNotNone(out_mp3)
            self.assertGreater(len(out_mp3), 1000)

            decoded = decode_audio_bytes(out_mp3, target_rate=22050)
            self.assertGreater(decoded.size, 15000)
            self.assertFalse(bool(np.isnan(decoded).any()))

            import av, io as _io
            with av.open(_io.BytesIO(out_mp3)) as container:
                st = container.streams.audio[0]
                self.assertEqual(st.codec_context.channels, 2)
                ch_frames = [fr.to_ndarray() for pkt in container.demux(st) for fr in pkt.decode()]
                lr = np.concatenate(ch_frames, axis=1).astype(np.float32)
                l_rms = float(np.sqrt(np.mean(lr[0] ** 2)))
                r_rms = float(np.sqrt(np.mean(lr[1] ** 2)))
                self.assertAlmostEqual(l_rms, r_rms, places=3)


if __name__ == "__main__":
    unittest.main()
