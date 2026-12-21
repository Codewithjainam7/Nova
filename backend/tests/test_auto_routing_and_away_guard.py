import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.agents.cognitive_brain import AgentCognitiveBrain
from backend.agents.coordination import (
    AgentId,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    SharedMissionStore,
    ToolScope,
)
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.orchestrator.ada import classify_auto_specialist_route
from backend.agents.specialists import WESKERSpecialist
from backend.core.away_mode import (
    AwayModeManager,
    is_away_return_command,
    parse_away_arm_command,
)
from backend.core.focus_shield import FocusShieldManager
from backend.core.permissions import PermissionManager
from backend.database.action_log import ActionAuditLog
from backend.kernel.events import KernelEventBus
from backend.kernel.pipeline import KernelPipeline
from backend.kernel.schema import KernelRequest, KernelState
from backend.kernel.session import KernelSession
from backend.security import SecurityApprovalManager
from backend.security.tamper_notifier import (
    ScreenFlashOverlay,
    TamperNotifier,
    TelegramAlertChannel,
    capture_webcam_snapshot,
)


class TestAutoRoutingAndAwayGuard(unittest.IsolatedAsyncioTestCase):
    def test_auto_specialist_classification(self):
        # WESKER automatic
        self.assertEqual(classify_auto_specialist_route("check my cpu usage and listening ports"), "wesker")
        self.assertEqual(classify_auto_specialist_route("ti apply drdoom img in bg in cmd and powershell"), "wesker")
        self.assertEqual(classify_auto_specialist_route("scan for secrets in my project"), "wesker")

        # LEON automatic
        self.assertEqual(classify_auto_specialist_route("research FastAPI lifespan best practices"), "leon")
        self.assertEqual(classify_auto_specialist_route("review backend/core/auth.py"), "leon")
        self.assertEqual(classify_auto_specialist_route("draft a report on backend readiness"), "leon")

        # DIMITRESCU automatic
        self.assertEqual(classify_auto_specialist_route("open notepad and write i am ready"), "dimitrescu")
        self.assertEqual(classify_auto_specialist_route("download and install blender"), "dimitrescu")
        self.assertEqual(classify_auto_specialist_route("build a 3d car in blender"), "dimitrescu")

        # Keep existing ADA / PlannerCore fast-paths untouched
        for non_spec in (
            "hello",
            "give me my morning briefing",
            "who is virat kohli",
            "check my phone battery",
            "send whatsapp message to Rahul saying hi",
            "organize my downloads",
            "play faded on spotify",
            "what is python",
        ):
            self.assertIsNone(classify_auto_specialist_route(non_spec), msg=non_spec)

    def test_away_command_parsers(self):
        c1 = parse_away_arm_command("i am going for 30 minutes till that take care of my laptop")
        self.assertIsNotNone(c1)
        self.assertEqual(c1["eta_minutes"], 30.0)
        self.assertFalse(c1["should_lock"])
        self.assertTrue(c1["continue_work"])

        c2 = parse_away_arm_command("lock my laptop and watch it for 1 hour 15 mins")
        self.assertIsNotNone(c2)
        self.assertEqual(c2["eta_minutes"], 75.0)
        self.assertTrue(c2["should_lock"])

        c3 = parse_away_arm_command("stepping away, watch my pc")
        self.assertIsNotNone(c3)
        self.assertIsNone(c3["eta_minutes"])

        c4 = parse_away_arm_command("going for half an hour, take care")
        self.assertIsNotNone(c4)
        self.assertEqual(c4["eta_minutes"], 30.0)

        self.assertIsNone(parse_away_arm_command("going to open notepad"))
        self.assertIsNone(parse_away_arm_command("what happened while i was away"))

        self.assertTrue(is_away_return_command("i am back"))
        self.assertTrue(is_away_return_command("I'm back!"))
        self.assertTrue(is_away_return_command("disarm away mode"))
        self.assertTrue(is_away_return_command("back now"))
        self.assertFalse(is_away_return_command("back up my files"))

    def test_away_mode_early_late_no_eta_and_never_auto_disarms(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            mgr = AwayModeManager(state_path=str(root / "away.json"), policy_engine=MagicMock())
            act_log = root / "activity.jsonl"
            now = time.time()

            # 1. Early return: 30m ETA, returned after 10m
            t0 = now - 600
            st = mgr.enable(note="coffee", eta_minutes=30.0, armed_guard=True)
            with mgr._lock:
                mgr.state.enabled_at = datetime.fromtimestamp(t0, tz=timezone.utc).isoformat()
                mgr.state.eta_at = datetime.fromtimestamp(t0 + 1800, tz=timezone.utc).isoformat()
                mgr._persist()
            self.assertIsNone(mgr.check_overdue(now_ts=now))
            act_log.write_text(
                json.dumps({"timestamp": t0 - 300, "mode": "gaming", "process": "valorant.exe", "title": "old"}) + "\n"
                + json.dumps({"timestamp": t0 + 120, "mode": "gaming", "process": "re9.exe", "title": "RE9"}) + "\n",
                encoding="utf-8",
            )
            deb_early = mgr.disarm_with_debrief(
                audit_kwargs={
                    "recall_db_path": str(root / "none.db"),
                    "app_log_path": str(root / "none.log"),
                    "activity_log_path": str(act_log),
                    "audit_db_path": str(root / "none_a.db"),
                    "include_windows_events": False,
                },
                now_ts=now,
            )
            self.assertFalse(mgr.get_state().enabled)
            self.assertEqual(deb_early["return_timing"], "early")
            self.assertIn("Resident Evil (re9.exe)", deb_early["summary_text"])
            # Event from BEFORE enabled_at must NOT pollute debrief
            self.assertNotIn("valorant.exe", deb_early["summary_text"])

            # 2. Late return: 30m ETA, still armed at 90m; overdue notifies ONCE and NEVER auto-disarms
            t_late_start = now - 5400
            mgr.enable(note="errand", eta_minutes=30.0, armed_guard=True)
            with mgr._lock:
                mgr.state.enabled_at = datetime.fromtimestamp(t_late_start, tz=timezone.utc).isoformat()
                mgr.state.eta_at = datetime.fromtimestamp(t_late_start + 1800, tz=timezone.utc).isoformat()
                mgr._persist()

            ov1 = mgr.check_overdue(now_ts=now)
            self.assertIsNotNone(ov1)
            self.assertTrue(ov1["still_armed"])
            self.assertTrue(mgr.get_state().enabled)  # MUST remain armed!
            self.assertIsNone(mgr.check_overdue(now_ts=now + 60))  # fires once

            deb_late = mgr.disarm_with_debrief(
                audit_kwargs={
                    "recall_db_path": str(root / "none.db"),
                    "app_log_path": str(root / "none.log"),
                    "activity_log_path": str(act_log),
                    "audit_db_path": str(root / "none_a.db"),
                    "include_windows_events": False,
                },
                now_ts=now,
            )
            self.assertEqual(deb_late["return_timing"], "late")
            self.assertIn("protection stayed armed the entire time", deb_late["summary_text"])
            self.assertIn("Resident Evil (re9.exe)", deb_late["summary_text"])

            # 3. No ETA
            mgr.enable(note="brb", eta_minutes=None, armed_guard=True)
            self.assertIsNone(mgr.check_overdue(now_ts=now + 9999))
            deb_no_eta = mgr.disarm_with_debrief(
                audit_kwargs={
                    "recall_db_path": str(root / "none.db"),
                    "app_log_path": str(root / "none.log"),
                    "activity_log_path": str(root / "missing.jsonl"),
                    "audit_db_path": str(root / "none_a.db"),
                    "include_windows_events": False,
                },
                now_ts=now + 60,
            )
            self.assertEqual(deb_no_eta["return_timing"], "no_eta")

    def test_telegram_notifier_unconfigured_configured_and_cooldown(self):
        with tempfile.TemporaryDirectory() as tmpd:
            logp = Path(tmpd) / "alerts.jsonl"

            # Unconfigured logs locally cleanly
            n_off = TamperNotifier(
                channels=[TelegramAlertChannel(bot_token="", chat_id="")],
                log_path=str(logp),
                cooldown_seconds=120.0,
            )
            r0 = n_off.notify("game_launch", "RE9 opened", "Detected re9.exe", allow_webcam_check=False, now_ts=1000.0)
            self.assertFalse(r0["delivered"])
            self.assertEqual(r0["channels"][0]["status"], "unconfigured")
            self.assertTrue(logp.exists())

            # Configured with mocked urlopen + cooldown suppression + photo upload
            fake_resp = MagicMock()
            fake_resp.status = 200
            fake_resp.__enter__.return_value = fake_resp
            fake_resp.__exit__.return_value = False

            n_on = TamperNotifier(
                channels=[TelegramAlertChannel(bot_token="123:ABC", chat_id="999")],
                log_path=str(logp),
                cooldown_seconds=120.0,
            )
            with patch("backend.security.tamper_notifier.urllib.request.urlopen", return_value=fake_resp) as mock_open:
                r1 = n_on.notify("game_launch", "RE9 opened", "Detected re9.exe", dedup_key="game:re9.exe", allow_webcam_check=False, now_ts=2000.0)
                self.assertTrue(r1["delivered"])
                self.assertEqual(r1["channels"][0]["status"], "sent")
                self.assertEqual(mock_open.call_count, 1)

                # Suppressed inside cooldown
                r2 = n_on.notify("game_launch", "RE9 opened", "Again", dedup_key="game:re9.exe", allow_webcam_check=False, now_ts=2030.0)
                self.assertTrue(r2["suppressed"])
                self.assertEqual(mock_open.call_count, 1)

                # Sent again after cooldown with photo
                r3 = n_on.notify(
                    "game_launch",
                    "RE9 opened",
                    "With snap",
                    dedup_key="game:re9.exe",
                    image_bytes=b"\xff\xd8\xff\xe0fakejpeg",
                    allow_webcam_check=False,
                    now_ts=2200.0,
                )
                self.assertTrue(r3["delivered"])
                self.assertEqual(r3["channels"][0]["status"], "sent_photo")
                self.assertEqual(mock_open.call_count, 2)

    async def test_pipeline_auto_routes_and_handles_voice_away_guard(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            audit = ActionAuditLog(db_path=str(root / "audit.db"))
            store = SharedMissionStore(store_dir=root / "missions", audit_log=audit)
            offline_pm = SimpleNamespace(_bootstrapped=True, registry=SimpleNamespace(providers={}))
            brain = AgentCognitiveBrain(provider_manager=offline_pm)
            wesker = WESKERSpecialist(
                authorized_roots=[root],
                approval_manager=SecurityApprovalManager(perm_mgr=PermissionManager(), audit_log=audit),
                audit_log=audit,
                brain=brain,
            )
            orch = ADAOrchestrator(mission_store=store, wesker=wesker, brain=brain)

            # Seed one paused Level-1 mission (should auto-continue) and one paused Level-3 mission (must stay held!)
            m_safe = orch.create_mission(objective="check system health", workspace=str(root))
            orch.plan_mission(
                m_safe.mission_id,
                tasks=[
                    DelegationTask(
                        mission_id=m_safe.mission_id,
                        title="WESKER system diagnostics",
                        description="Check CPU/RAM",
                        target_agent=AgentId.WESKER,
                        intent="system_diagnostics",
                        required_tools=[ToolScope.WINDOWS_READONLY],
                        requested_permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                    )
                ],
            )
            orch.pause_mission(m_safe.mission_id, reason="Stepped out")

            m_risky = orch.create_mission(objective="change terminal theme to blue", workspace=str(root))
            orch.plan_mission(
                m_risky.mission_id,
                tasks=[
                    DelegationTask(
                        mission_id=m_risky.mission_id,
                        title="WESKER terminal theme",
                        description="Change terminal theme",
                        target_agent=AgentId.WESKER,
                        intent="configure_terminal_theme",
                        required_tools=[ToolScope.WINDOWS_ELEVATED],
                        requested_permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                    )
                ],
            )
            orch.pause_mission(m_risky.mission_id, reason="Needs approval")

            away_mgr = AwayModeManager(state_path=str(root / "away.json"), policy_engine=MagicMock())
            notifier = TamperNotifier(
                channels=[TelegramAlertChannel(bot_token="", chat_id="")],
                log_path=str(root / "alerts.jsonl"),
                cooldown_seconds=180.0,
            )
            fake_di = {
                "PlannerCore": MagicMock(),
                "MemoryEngine": None,
                "AIProviderManager": MagicMock(),
                "BrowserEngine": None,
                "DesktopEngine": None,
                "VisionEngine": None,
                "VoiceEngine": None,
                "VerificationManager": None,
                "ChatSystem": None,
                "ADAOrchestrator": orch,
            }
            pipeline = KernelPipeline(KernelEventBus())

            with patch("backend.kernel.pipeline.di_container.resolve", side_effect=lambda c: fake_di.get(c.__name__)), \
                 patch("backend.core.away_mode.away_mode_manager", away_mgr), \
                 patch("backend.security.tamper_notifier.tamper_notifier", notifier):

                # 1. Automatic-first routing without naming WESKER
                r_auto = await pipeline.execute(
                    KernelSession(),
                    KernelRequest(conversation_id="c1", user_input="check my cpu usage and listening ports"),
                )
                self.assertEqual(r_auto.status, KernelState.COMPLETED)
                self.assertIn("[WESKER]", r_auto.content)
                self.assertEqual(r_auto.metrics.get("agent_voice"), "wesker")

                # 2. Voice Away Guard arming + safe continuation + held Level-3 mission
                r_arm = await pipeline.execute(
                    KernelSession(),
                    KernelRequest(
                        conversation_id="c1",
                        user_input="i am going for 30 minutes till that take care of my laptop",
                    ),
                )
                self.assertEqual(r_arm.status, KernelState.COMPLETED)
                self.assertTrue(away_mgr.get_state().enabled)
                self.assertEqual(away_mgr.get_state().eta_minutes, 30.0)
                self.assertIn(m_safe.mission_id, r_arm.content)
                self.assertIn(m_risky.mission_id, r_arm.content)

                # Wait briefly for background resumed safe mission to finish
                import asyncio
                await asyncio.sleep(0.6)
                self.assertEqual(orch.mission_store.load(m_safe.mission_id).status, MissionStatus.COMPLETED)
                self.assertEqual(orch.mission_store.load(m_risky.mission_id).status, MissionStatus.PAUSED)

                # 3. Early return ("i'm back") disarms and reports debrief
                r_back = await pipeline.execute(
                    KernelSession(),
                    KernelRequest(conversation_id="c1", user_input="i'm back"),
                )
                self.assertEqual(r_back.status, KernelState.COMPLETED)
                self.assertFalse(away_mgr.get_state().enabled)
                self.assertIn("DISARMED", r_back.content)
                self.assertIn("Returned early", r_back.content)
                self.assertIn(m_safe.mission_id, r_back.content)

    async def test_focus_shield_triggers_tamper_alert_only_when_armed(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            away_mgr = AwayModeManager(state_path=str(root / "away.json"), policy_engine=MagicMock())
            notifier = TamperNotifier(
                channels=[TelegramAlertChannel(bot_token="", chat_id="")],
                log_path=str(root / "alerts.jsonl"),
                cooldown_seconds=180.0,
            )
            fs = FocusShieldManager(activity_log_path=str(root / "act.jsonl"))

            with patch("backend.core.away_mode.away_mode_manager", away_mgr), \
                 patch("backend.security.tamper_notifier.tamper_notifier", notifier):
                # Disarmed -> no alerts
                fs.active_process = "re9.exe"
                fs.mode = "gaming"
                await fs._check_away_guard_and_alert(prev_proc="explorer.exe")
                self.assertEqual(len(away_mgr.get_state().tamper_alerts), 0)

                # Armed -> re9.exe triggers game_launch alert
                away_mgr.enable(note="away", eta_minutes=20.0, armed_guard=True)
                await fs._check_away_guard_and_alert(prev_proc="explorer.exe")
                alerts = away_mgr.get_state().tamper_alerts
                self.assertEqual(len(alerts), 1)
                self.assertEqual(alerts[0]["event_kind"], "game_launch")

                # Armed -> lockapp.exe -> brave.exe triggers session_unlock alert
                fs.active_process = "brave.exe"
                fs.mode = "normal"
                await fs._check_away_guard_and_alert(prev_proc="lockapp.exe")
                alerts = away_mgr.get_state().tamper_alerts
                self.assertEqual(len(alerts), 2)
                self.assertEqual(alerts[1]["event_kind"], "session_unlock")

    def test_webcam_adaptive_white_screen_flash(self):
        import numpy as np

        class _SeqCap:
            def __init__(self, frames):
                self._frames = list(frames)
                self._idx = 0
                self.released = False

            def isOpened(self):
                return True

            def read(self):
                if not self._frames:
                    return False, None
                f = self._frames[min(self._idx, len(self._frames) - 1)]
                self._idx += 1
                return True, f

            def release(self):
                self.released = True

        dark = np.full((16, 16, 3), 15, dtype=np.uint8)
        mid = np.full((16, 16, 3), 68, dtype=np.uint8)
        lit = np.full((16, 16, 3), 112, dtype=np.uint8)
        bright = np.full((16, 16, 3), 135, dtype=np.uint8)

        entered = []

        class _FakeOverlay:
            def __init__(self, boost_brightness=True):
                self.active = True
                self.brightness_boosted = True

            def __enter__(self):
                entered.append("enter")
                return self

            def pump(self):
                pass

            def __exit__(self, exc_type, exc, tb):
                entered.append("exit")

        env_base = {
            "ADA_AWAY_CAPTURE_WEBCAM": "1",
            "ADA_WEBCAM_FLASH_MODE": "auto",
            "ADA_WEBCAM_FLASH_THRESHOLD": "45",
            "ADA_WEBCAM_FLASH_WARMUP_MS": "150",
        }
        with patch.dict("os.environ", env_base, clear=False):
            # 1. Auto + dark room -> flashes, picks brighter lit frame, releases cap
            cap_dark = _SeqCap([dark, dark, dark, mid, lit, lit])
            with patch("cv2.VideoCapture", return_value=cap_dark), \
                 patch("backend.security.tamper_notifier.ScreenFlashOverlay", _FakeOverlay):
                img, meta = capture_webcam_snapshot()
            self.assertIsNotNone(img)
            self.assertTrue(meta["flash_triggered"])
            self.assertEqual(meta["ambient_brightness"], 15.0)
            self.assertEqual(meta["brightness"], 112.0)
            self.assertTrue(meta["brightness_boosted"])
            self.assertEqual(entered, ["enter", "exit"])
            self.assertTrue(cap_dark.released)

            # 2. Auto + bright room -> skips flash
            entered.clear()
            cap_bright = _SeqCap([bright, bright, bright])
            with patch("cv2.VideoCapture", return_value=cap_bright), \
                 patch("backend.security.tamper_notifier.ScreenFlashOverlay", _FakeOverlay):
                img2, meta2 = capture_webcam_snapshot()
            self.assertIsNotNone(img2)
            self.assertFalse(meta2["flash_triggered"])
            self.assertEqual(entered, [])
            self.assertTrue(cap_bright.released)

            # 3. force_flash=True overrides ADA_WEBCAM_FLASH_MODE=off
            entered.clear()
            cap_force = _SeqCap([dark, dark, dark, lit, lit, lit])
            with patch.dict("os.environ", {"ADA_WEBCAM_FLASH_MODE": "off"}, clear=False), \
                 patch("cv2.VideoCapture", return_value=cap_force), \
                 patch("backend.security.tamper_notifier.ScreenFlashOverlay", _FakeOverlay):
                _, meta3 = capture_webcam_snapshot(force_flash=True)
            self.assertTrue(meta3["flash_triggered"])
            self.assertEqual(entered, ["enter", "exit"])

            # 4. ADA_WEBCAM_FLASH_MODE=off skips flash when dark
            entered.clear()
            cap_off = _SeqCap([dark, dark, dark])
            with patch.dict("os.environ", {"ADA_WEBCAM_FLASH_MODE": "off"}, clear=False), \
                 patch("cv2.VideoCapture", return_value=cap_off), \
                 patch("backend.security.tamper_notifier.ScreenFlashOverlay", _FakeOverlay):
                _, meta4 = capture_webcam_snapshot()
            self.assertFalse(meta4["flash_triggered"])
            self.assertEqual(entered, [])

            # 5. ADA_WEBCAM_FLASH_MODE=always flashes even when bright; force_flash=False suppresses
            entered.clear()
            cap_always = _SeqCap([bright, bright, bright, bright, bright, bright])
            with patch.dict("os.environ", {"ADA_WEBCAM_FLASH_MODE": "always"}, clear=False), \
                 patch("cv2.VideoCapture", return_value=cap_always), \
                 patch("backend.security.tamper_notifier.ScreenFlashOverlay", _FakeOverlay):
                _, meta5 = capture_webcam_snapshot()
            self.assertTrue(meta5["flash_triggered"])
            self.assertEqual(entered, ["enter", "exit"])

            entered.clear()
            cap_suppressed = _SeqCap([dark, dark, dark])
            with patch.dict("os.environ", {"ADA_WEBCAM_FLASH_MODE": "always"}, clear=False), \
                 patch("cv2.VideoCapture", return_value=cap_suppressed), \
                 patch("backend.security.tamper_notifier.ScreenFlashOverlay", _FakeOverlay):
                _, meta6 = capture_webcam_snapshot(force_flash=False)
            self.assertFalse(meta6["flash_triggered"])
            self.assertEqual(entered, [])

            # 6. Status exposes flash configuration
            notifier = TamperNotifier(channels=[TelegramAlertChannel(bot_token="", chat_id="")])
            st = notifier.status()
            self.assertEqual(st["flash_mode"], "auto")
            self.assertEqual(st["flash_threshold"], 45.0)
            self.assertEqual(st["flash_warmup_ms"], 150)

    def test_screen_flash_overlay_brightness_boost_and_restore(self):
        # Already at 100 -> skips _set_monitor_brightness completely
        with patch("backend.security.tamper_notifier._get_monitor_brightness", return_value=100), \
             patch("backend.security.tamper_notifier._set_monitor_brightness") as mock_set, \
             patch("win32gui.RegisterClass", side_effect=RuntimeError("mocked_no_gui")):
            with ScreenFlashOverlay(boost_brightness=True) as ov:
                self.assertFalse(ov.active)
                self.assertFalse(ov.brightness_boosted)
            mock_set.assert_not_called()

        # Below 100 -> boosts to 100 and restores even if Win32 window creation fails
        with patch("backend.security.tamper_notifier._get_monitor_brightness", return_value=42), \
             patch("backend.security.tamper_notifier._set_monitor_brightness", return_value=True) as mock_set, \
             patch("win32gui.RegisterClass", side_effect=RuntimeError("mocked_no_gui")):
            with ScreenFlashOverlay(boost_brightness=True) as ov:
                self.assertFalse(ov.active)
                self.assertTrue(ov.brightness_boosted)
            self.assertEqual(mock_set.call_args_list[0].args, (100,))
            self.assertEqual(mock_set.call_args_list[1].args, (42,))


if __name__ == "__main__":
    unittest.main()
