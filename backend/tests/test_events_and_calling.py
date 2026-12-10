"""Phase 5 verification tests: Event Intelligence, Deterministic Notification Policy, Auth, WebRTC & WS Calling."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.communication.android_bridge import AndroidCompanionBridge
from backend.communication.call_manager import CallManager, CallStatus
from backend.communication.router import (
    android_bridge as global_bridge,
    call_manager as global_call_manager,
    notification_policy as global_policy,
    nova_event_bus as global_event_bus,
)
from backend.communication.voice_stream import HAS_AIORTC, VoiceCallSession
from backend.core.auth import remote_auth
from backend.events.event_bus import EventActionType, EventPriority, EventSource, NovaEventBus
from backend.events.event_classifier import EventClassifier
from backend.events.notification_policy import NotificationPolicyEngine


class TestEventIntelligenceAndPolicy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bus = NovaEventBus(store_path=str(root / "events.json"))
        self.policy = NotificationPolicyEngine(state_path=str(root / "policy.json"))
        self.bridge = AndroidCompanionBridge(store_path=str(root / "companions.json"))
        self.calls = CallManager(
            history_path=str(root / "calls.json"),
            policy_engine=self.policy,
            event_bus=self.bus,
            bridge=self.bridge,
        )

    def tearDown(self):
        self.tmp.cleanup()

    async def test_classification_source_verification_and_routine_suppression(self):
        # 1. Verified Critical security incident permits call (during daytime, not busy)
        sec_cls = EventClassifier.classify(
            source=EventSource.SECURITY,
            event_type="secret_exposed",
            title="Exposed secret detected in commit",
            summary="WESKER secret scanner flagged high-risk token.",
            emitter="wesker_specialist",
            severity="critical",
            metadata={"incident_id": "inc_101", "findings": ["pattern:ghp"]},
        )
        self.assertTrue(sec_cls.source_verified)
        self.assertEqual(sec_cls.recommended_priority, EventPriority.CRITICAL)

        daytime = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
        sec_dec = self.policy.evaluate(sec_cls.event, now_ts=1000.0, now_dt=daytime, busy_mode=False)
        self.assertTrue(sec_dec.call_permitted)
        self.assertEqual(sec_dec.action, EventActionType.CALL)

        # 2. Unverified calendar / synthetic meeting MUST NOT invent urgency or place a call
        fake_cal = EventClassifier.classify(
            source=EventSource.CALENDAR,
            event_type="imminent_meeting",
            title="Important board sync",
            emitter="llm_guess",
            metadata={"start_time": "2026-12-11T14:05:00Z"},
            now_dt=daytime,
        )
        self.assertFalse(fake_cal.source_verified)
        fake_dec = self.policy.evaluate(fake_cal.event, now_ts=1000.0, now_dt=daytime, busy_mode=False)
        self.assertFalse(fake_dec.call_permitted)
        self.assertEqual(fake_dec.action, EventActionType.LOG)

        # 3. Verified imminent calendar event classifies HIGH and permits call
        real_cal = EventClassifier.classify(
            source=EventSource.CALENDAR,
            event_type="meeting_reminder",
            title="Design Review",
            emitter="google_calendar",
            metadata={
                "provider": "google_calendar",
                "calendar_event_id": "gcal_889",
                "start_time": "2026-12-11T14:10:00+00:00",
            },
            now_dt=daytime,
        )
        self.assertTrue(real_cal.source_verified)
        self.assertEqual(real_cal.recommended_priority, EventPriority.HIGH)

        # 4. Routine Low progress stays silent even if calls are enabled
        prog = EventClassifier.classify(
            source=EventSource.MISSION,
            event_type="mission_progress",
            title="Step 2 completed",
            mission_id="NOVA-123",
            emitter="ada_orchestrator",
        )
        self.assertTrue(prog.source_verified)
        self.assertEqual(prog.recommended_priority, EventPriority.LOW)
        prog_dec = self.policy.evaluate(prog.event, now_ts=1000.0, now_dt=daytime, busy_mode=False)
        self.assertFalse(prog_dec.call_permitted)
        self.assertEqual(prog_dec.action, EventActionType.LOG)

    async def test_quiet_hours_busy_mode_dedup_retries_and_acknowledgement(self):
        daytime = datetime(2026, 12, 11, 15, 0)
        night_quiet = datetime(2026, 12, 11, 23, 30)

        blocked = EventClassifier.classify(
            source=EventSource.MISSION,
            event_type="mission_blocked",
            title="Migration approval needed",
            summary="Awaiting decision to alter staging schema.",
            mission_id="NOVA-500",
            emitter="ada_orchestrator",
        ).event

        # Quiet hours blocks High call -> downgrades to push
        q_dec = self.policy.evaluate(blocked, now_ts=100.0, now_dt=night_quiet, busy_mode=False)
        self.assertFalse(q_dec.call_permitted)
        self.assertEqual(q_dec.action, EventActionType.PUSH)

        # Busy mode (FocusShield gaming/deep_work) blocks call -> downgrades to push
        b_dec = self.policy.evaluate(blocked, now_ts=100.0, now_dt=daytime, busy_mode=True)
        self.assertFalse(b_dec.call_permitted)
        self.assertEqual(b_dec.action, EventActionType.PUSH)

        # Normal daytime permits call 1 -> rings -> missed -> backoff enforced -> retry permitted -> limit enforced
        self.policy.update_preferences({"max_call_retries": 1, "retry_backoff_seconds": [60]})
        res1 = await self.calls.process_event(blocked, now_ts=1000.0, now_dt=daytime, busy_mode=False)
        self.assertIsNotNone(res1["call"])
        call1_id = res1["call"]["call_id"]
        missed1 = await self.calls.mark_missed(call1_id, now_ts=1020.0)
        self.assertEqual(missed1.status, CallStatus.MISSED)

        # Within 60s backoff -> blocked
        too_soon = self.policy.evaluate(blocked, now_ts=1040.0, now_dt=daytime, busy_mode=False)
        self.assertFalse(too_soon.call_permitted)
        self.assertTrue(too_soon.dedup_suppressed)
        self.assertGreater(too_soon.next_retry_delay_seconds, 0)

        # Past 60s backoff -> retry 1 permitted
        res2 = await self.calls.process_event(blocked, now_ts=1100.0, now_dt=daytime, busy_mode=False)
        self.assertIsNotNone(res2["call"])
        call2_id = res2["call"]["call_id"]
        await self.calls.mark_missed(call2_id, now_ts=1120.0)

        # Max attempts (1 initial + 1 retry = 2) exhausted -> blocked permanently for this event
        exhausted = self.policy.evaluate(blocked, now_ts=5000.0, now_dt=daytime, busy_mode=False)
        self.assertFalse(exhausted.call_permitted)
        self.assertFalse(exhausted.retry_allowed)

        # Duplicate answered/acknowledged event is suppressed
        fresh_evt = EventClassifier.classify(
            source=EventSource.ANTIGRAVITY,
            event_type="antigravity_test_failed",
            title="Unit test suite failed",
            mission_id="NOVA-501",
            emitter="antigravity_adapter",
        ).event
        res3 = await self.calls.process_event(fresh_evt, now_ts=6000.0, now_dt=daytime, busy_mode=False)
        call3_id = res3["call"]["call_id"]
        await self.calls.decline_call(call3_id, acknowledge=True, now_ts=6010.0)
        dup_dec = self.policy.evaluate(fresh_evt, now_ts=6050.0, now_dt=daytime, busy_mode=False)
        self.assertFalse(dup_dec.call_permitted)
        self.assertTrue(dup_dec.dedup_suppressed)
        self.assertTrue(dup_dec.acknowledged)

    async def test_fcm_unconfigured_honesty_and_communication_matrix_enforcement(self):
        with self.assertRaises(PermissionError):
            await self.calls.initiate_call(reason="Unauthorized", initiator="leon")
        with self.assertRaises(PermissionError):
            await self.calls.initiate_call(reason="Unauthorized", initiator="wesker")

        self.bridge.pair_device(device_id="poco_x6", device_name="POCO X6 Neo", fcm_token="fcm_tok_123")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ADA_FIREBASE_CREDENTIALS", None)
            os.environ.pop("FIREBASE_CREDENTIALS", None)
            os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
            rec = await self.calls.initiate_call(
                reason="Build verification requires decision",
                initiator="ada",
                device_id="poco_x6",
            )
            self.assertFalse(rec.fcm_delivery["fcm_configured"])
            self.assertEqual(rec.fcm_delivery["fcm_status"], "unconfigured_no_credentials")

        # When mock FCM sender + credentials file path exist, reports sent cleanly
        fake_sa = Path(self.tmp.name) / "sa.json"
        fake_sa.write_text(json.dumps({"project_id": "nova-test"}), encoding="utf-8")

        def mock_fcm(creds_path, token, data_payload, title, body):
            return {"ok": True, "status": 200, "token": token, "type": data_payload["type"]}

        with patch.dict(os.environ, {"ADA_FIREBASE_CREDENTIALS": str(fake_sa)}):
            rec2 = await self.calls.initiate_call(
                reason="Deployment check",
                initiator="ada",
                device_id="poco_x6",
                fcm_sender=mock_fcm,
            )
            self.assertTrue(rec2.fcm_delivery["fcm_configured"])
            self.assertEqual(rec2.fcm_delivery["fcm_status"], "sent")
            self.assertEqual(rec2.fcm_delivery["fcm_sent_count"], 1)


class TestCallingAuthWebRTCAndWebSocket(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pin = "654321"
        os.environ["ADA_MOBILE_PIN"] = self.pin
        self._orig_state_paths = (
            global_event_bus.store_path,
            global_policy.state_path,
            global_bridge.store_path,
            global_call_manager.history_path,
        )
        root = Path(self.tmp.name)
        global_event_bus.store_path = root / "events.json"
        global_event_bus._records.clear()
        global_policy.state_path = root / "policy.json"
        global_policy._attempts.clear()
        global_policy.preferences = global_policy.preferences.model_copy(update={
            "quiet_hours_enabled": False,
            "respect_busy_mode": False,
            "calls_enabled": True,
        })
        global_bridge.store_path = root / "companions.json"
        global_bridge._devices.clear()
        global_call_manager.history_path = root / "calls.json"
        global_call_manager._calls.clear()
        global_call_manager._sessions.clear()

        from backend.main import app
        self.client = TestClient(app)

    def tearDown(self):
        os.environ.pop("ADA_MOBILE_PIN", None)
        remote_auth._failed_attempts.clear()
        remote_auth._locked_until.clear()
        (
            global_event_bus.store_path,
            global_policy.state_path,
            global_bridge.store_path,
            global_call_manager.history_path,
        ) = self._orig_state_paths
        self.tmp.cleanup()

    def test_authenticated_pairing_signaling_voice_turns_interrupt_mute_and_webrtc(self):
        # 1. Unauthenticated endpoints & WebSockets rejected
        self.assertEqual(self.client.get("/api/communication/calls").status_code, 401)
        self.assertEqual(self.client.get("/api/communication/devices").status_code, 401)
        with self.assertRaises(Exception):
            with self.client.websocket_connect("/ws/companion"):
                pass

        # Wrong PIN rejected cleanly
        bad_pair = self.client.post(
            "/api/communication/devices/pair",
            json={"device_id": "poco_x6", "device_name": "POCO X6 Neo", "pin": "000000"},
        )
        self.assertEqual(bad_pair.status_code, 401)

        # Valid PIN pairs and issues scoped token
        good_pair = self.client.post(
            "/api/communication/devices/pair",
            json={"device_id": "poco_x6", "device_name": "POCO X6 Neo", "pin": self.pin},
        )
        self.assertEqual(good_pair.status_code, 200)
        pair_data = good_pair.json()
        token = pair_data["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Specialist direct initiation blocked (403)
        blocked_resp = self.client.post(
            "/api/communication/calls/initiate",
            headers=headers,
            json={"reason": "Test", "initiator": "leon"},
        )
        self.assertEqual(blocked_resp.status_code, 403)

        # Connect persistent companion socket & trigger ADA call
        with self.client.websocket_connect(f"/ws/companion?token={token}") as comp_ws:
            hello = comp_ws.receive_json()
            self.assertEqual(hello["type"], "companion_connected")
            self.assertEqual(hello["device_id"], "poco_x6")

            init_resp = self.client.post(
                "/api/communication/calls/initiate",
                headers=headers,
                json={
                    "reason": "Phase 4 push completed; approve staging check",
                    "summary": "All 50 tests passed.",
                    "priority": "high",
                    "initiator": "ada",
                    "device_id": "poco_x6",
                },
            )
            self.assertEqual(init_resp.status_code, 200)
            call_obj = init_resp.json()["call"]
            call_id = call_obj["call_id"]
            self.assertIn("poco_x6", call_obj["fcm_delivery"]["ws_delivered_devices"])

            push_msg = comp_ws.receive_json()
            self.assertEqual(push_msg["type"], "ada_incoming_call")
            self.assertEqual(push_msg["call_id"], call_id)

        # Inject deterministic offline STT/Reply/TTS callbacks for two-way voice turn testing
        async def fake_stt(pcm_bytes: bytes) -> str:
            return "Yes, proceed with the staging check."

        async def fake_reply(text: str, _hist) -> str:
            return f"Copy that. Approving staging check after hearing: {text}"

        async def fake_tts(text: str) -> bytes:
            return b"FAKE_MP3_AUDIO:" + text.encode("utf-8")

        global_call_manager.get_or_create_session(
            call_id,
            stt_fn=fake_stt,
            reply_fn=fake_reply,
            tts_fn=fake_tts,
        )

        # Unauthenticated call WS blocked
        with self.assertRaises(Exception):
            with self.client.websocket_connect(f"/ws/call/{call_id}"):
                pass

        # Authenticated two-way call session with greeting, audio chunk, mute, interrupt, WebRTC SDP & end
        with self.client.websocket_connect(f"/ws/call/{call_id}?token={token}") as call_ws:
            opening = call_ws.receive_json()
            self.assertEqual(opening["type"], "ada_speech")
            self.assertIn("Phase 4 push completed", opening["text"])
            self.assertTrue(len(opening["audio_base64"]) > 0)

            # Audio chunk -> utterance_end -> STT -> ADA -> TTS
            pcm_b64 = base64.b64encode(b"\x01\x00" * 320).decode("ascii")
            call_ws.send_json({"type": "audio_chunk", "audio_base64": pcm_b64})
            call_ws.send_json({"type": "utterance_end"})
            turn = call_ws.receive_json()
            self.assertEqual(turn["type"], "ada_turn")
            self.assertEqual(turn["caller_text"], "Yes, proceed with the staging check.")
            self.assertIn("Approving staging check", turn["ada_text"])
            decoded_tts = base64.b64decode(turn["audio_base64"]).decode("utf-8")
            self.assertTrue(decoded_tts.startswith("FAKE_MP3_AUDIO:"))

            # Mute -> audio should be ignored cleanly
            call_ws.send_json({"type": "mute", "muted": True})
            mute_ack = call_ws.receive_json()
            self.assertTrue(mute_ack["muted"])
            call_ws.send_json({"type": "audio_chunk", "audio_base64": pcm_b64})
            call_ws.send_json({"type": "utterance_end"})

            # Interrupt (barge-in)
            call_ws.send_json({"type": "interrupt"})
            int_ack = call_ws.receive_json()
            self.assertEqual(int_ack["type"], "interrupted")

            # Real aiortc WebRTC SDP offer/answer verification
            if HAS_AIORTC:
                from aiortc import RTCPeerConnection, RTCSessionDescription

                rtc_loop = asyncio.new_event_loop()
                pc = None
                try:
                    async def _make_offer():
                        nonlocal pc
                        pc = RTCPeerConnection()
                        pc.addTransceiver("audio", direction="sendrecv")
                        offer = await pc.createOffer()
                        await pc.setLocalDescription(offer)
                        return pc.localDescription.sdp, pc.localDescription.type

                    offer_sdp, offer_type = rtc_loop.run_until_complete(_make_offer())
                    call_ws.send_json({"type": "webrtc_offer", "sdp": offer_sdp, "sdp_type": offer_type})
                    ans_msg = call_ws.receive_json()
                    self.assertEqual(ans_msg["type"], "webrtc_answer")
                    self.assertTrue(ans_msg.get("sdp", "").startswith("v=0"))

                    async def _set_ans():
                        await pc.setRemoteDescription(
                            RTCSessionDescription(sdp=ans_msg["sdp"], type=ans_msg.get("sdp_type", "answer"))
                        )

                    rtc_loop.run_until_complete(_set_ans())
                finally:
                    if pc is not None:
                        async def _cleanup_pc():
                            await pc.close()
                            await asyncio.sleep(0.05)

                        rtc_loop.run_until_complete(_cleanup_pc())
                    rtc_loop.close()

            # End call cleanly -> verify transcript + outcome_summary recorded
            call_ws.send_json({"type": "end_call"})
            ended_msg = call_ws.receive_json()
            self.assertEqual(ended_msg["type"], "call_ended")
            ended_call = ended_msg["call"]
            self.assertEqual(ended_call["status"], "completed")
            self.assertEqual(ended_call["interrupted_count"], 1)
            self.assertIn("Turns:", ended_call["outcome_summary"])
            self.assertGreaterEqual(len(ended_call["transcript"]), 3)


if __name__ == "__main__":
    unittest.main()
