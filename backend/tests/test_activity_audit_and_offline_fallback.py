import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from backend.agents.cognitive_brain import AgentCognitiveBrain
from backend.agents.coordination import AgentId, MissionStatus, SharedMissionStore
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.specialists import WESKERSpecialist
from backend.context.window_observer import WindowObserver
from backend.core.focus_shield import FocusShieldManager
from backend.core.permissions import PermissionManager
from backend.database.action_log import ActionAuditLog
from backend.kernel.events import KernelEventBus
from backend.kernel.pipeline import KernelPipeline
from backend.kernel.schema import KernelRequest, KernelState
from backend.kernel.session import KernelSession
from backend.security import SecurityApprovalManager
from backend.security.activity_audit import inspect_laptop_activity, is_laptop_activity_query


class TestActivityAuditAndOfflineFallback(unittest.IsolatedAsyncioTestCase):
    def test_focus_shield_lockapp_vs_re9_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmpd:
            log_file = Path(tmpd) / "activity.jsonl"
            fs = FocusShieldManager(activity_log_path=str(log_file))

            _, mode_game = fs.evaluate_once(proc_name="re9.exe", title="RESIDENT EVIL requiem", is_fullscreen=True)
            self.assertEqual(mode_game, "gaming")

            _, mode_lock = fs.evaluate_once(proc_name="lockapp.exe", title="Windows Default Lock Screen", is_fullscreen=True)
            self.assertEqual(mode_lock, "normal")

            _, mode_bank = fs.evaluate_once(proc_name="chrome.exe", title="HDFC NetBanking", is_fullscreen=False)
            self.assertEqual(mode_bank, "normal")

            lines = [json.loads(x) for x in log_file.read_text(encoding="utf-8").splitlines() if x.strip()]
            self.assertGreaterEqual(len(lines), 3)
            self.assertEqual(lines[0]["process"], "re9.exe")
            self.assertEqual(lines[0]["mode"], "gaming")
            self.assertEqual(lines[1]["process"], "lockapp.exe")
            self.assertEqual(lines[1]["mode"], "normal")
            self.assertEqual(lines[2]["title"], "[redacted]")

    def test_query_detection_and_offline_forensic_summary(self):
        self.assertTrue(is_laptop_activity_query("bro when i was not there did anyone temper or use my laptop in my absence"))
        self.assertTrue(is_laptop_activity_query("did anyone tamper with my pc while i was away?"))
        self.assertTrue(is_laptop_activity_query("who used my laptop tonight"))
        self.assertFalse(is_laptop_activity_query("open notepad and write hello"))
        self.assertFalse(is_laptop_activity_query("what is the weather today"))

        now = time.time()
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            rdb = root / "recall.db"
            obs = WindowObserver(db_path=str(rdb), cooldown_seconds=0.0)
            obs.record_snapshot("re9.exe", "RESIDENT EVIL requiem - Crash", "An unhandled exception occurred re9.exe", force=True)
            obs.record_snapshot("msinfo32.exe", "System Information", "Crash Report Tool RESIDENT EVIL requiem", force=True)
            obs.record_snapshot("brave.exe", "WhatsApp - Brave", "Messages open", force=True)

            app_log = root / "app.log"
            from datetime import datetime
            t_game = datetime.fromtimestamp(now - 600).strftime("%Y-%m-%d %H:%M:%S")
            t_lock = datetime.fromtimestamp(now - 300).strftime("%Y-%m-%d %H:%M:%S")
            app_log.write_text(
                f"{t_game} | INFO | backend.core.focus_shield:evaluate_once:147 - [FocusShield] Mode transition: normal -> gaming (proc=re9.exe)\n"
                f"{t_lock} | INFO | backend.core.focus_shield:evaluate_once:147 - [FocusShield] Mode transition: normal -> gaming (proc=lockapp.exe)\n",
                encoding="utf-8",
            )

            report = inspect_laptop_activity(
                query="bro when i was not there did anyone temper or use my laptop in my absence",
                hours=2.0,
                recall_db_path=str(rdb),
                app_log_path=str(app_log),
                activity_log_path=str(root / "missing.jsonl"),
                audit_db_path=str(root / "missing_audit.db"),
                include_windows_events=False,
                now_ts=now + 5,
            )
            self.assertEqual(report["status"], "ok")
            self.assertTrue(report["tamper_detected"])
            self.assertIn("Resident Evil (re9.exe)", report["summary_text"])
            # lockapp.exe must be listed under screen lock events, NOT as a game launch
            self.assertTrue(any("lockapp.exe" in le["label"] for le in report["lock_events"]))
            self.assertFalse(any("lockapp.exe" in ga.get("process", "") for ga in report["game_alerts"]))

    async def test_pipeline_offline_tamper_fastpath_and_graceful_provider_fallback(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            rdb = root / "recall.db"
            obs = WindowObserver(db_path=str(rdb), cooldown_seconds=0.0)
            obs.record_snapshot("re9.exe", "RESIDENT EVIL requiem - Crash", "An unhandled exception occurred re9.exe", force=True)

            pipeline = KernelPipeline(KernelEventBus())
            mock_pm = MagicMock()
            mock_pm.generate = AsyncMock(side_effect=RuntimeError("All AI providers failed."))
            mock_planner = MagicMock()
            mock_planner.generate_plan = AsyncMock(side_effect=AssertionError("Should not invoke planner on fast-path"))

            fake_di = {
                "PlannerCore": mock_planner,
                "MemoryEngine": None,
                "AIProviderManager": mock_pm,
                "BrowserEngine": None,
                "DesktopEngine": None,
                "VisionEngine": None,
                "VoiceEngine": None,
                "VerificationManager": None,
                "ChatSystem": None,
            }

            def _resolve(cls):
                return fake_di.get(cls.__name__)

            with patch("backend.kernel.pipeline.di_container.resolve", side_effect=_resolve), \
                 patch("backend.security.activity_audit.inspect_laptop_activity", wraps=lambda q: inspect_laptop_activity(
                     q,
                     recall_db_path=str(rdb),
                     app_log_path=str(root / "none.log"),
                     activity_log_path=str(root / "none.jsonl"),
                     audit_db_path=str(root / "none.db"),
                     include_windows_events=False,
                 )):
                sess = KernelSession()
                req = KernelRequest(
                    request_id="req_audit",
                    conversation_id="c1",
                    user_input="bro when i was not there did anyone temper or use my laptop in my absence",
                )
                resp = await pipeline.execute(sess, req)
                self.assertEqual(resp.status, KernelState.COMPLETED)
                self.assertIn("Resident Evil (re9.exe)", resp.content)
                self.assertNotIn("Provider Error", resp.content)
                mock_pm.generate.assert_not_called()

            # Also check general conversational fallback when providers are exhausted
            from backend.planner.schema import Goal, Intent, IntentType, Plan
            empty_plan = Plan(
                plan_id="p_empty",
                intent=Intent(primary_intent=IntentType.UNKNOWN, confidence=0.0, raw_query="tell me a random joke"),
                goal=Goal(primary_goal="Fallback"),
                tasks=[],
            )
            mock_planner2 = MagicMock()
            mock_planner2.generate_plan = AsyncMock(return_value=empty_plan)
            fake_di["PlannerCore"] = mock_planner2
            with patch("backend.kernel.pipeline.di_container.resolve", side_effect=_resolve):
                sess2 = KernelSession()
                req2 = KernelRequest(request_id="req_fallback", conversation_id="c1", user_input="tell me a random joke")
                resp2 = await pipeline.execute(sess2, req2)
                self.assertEqual(resp2.status, KernelState.COMPLETED)
                self.assertNotIn("Provider Error:", resp2.content)
                self.assertIn("rate/quota limits", resp2.content)

    async def test_mission_control_routes_absence_tamper_to_wesker(self):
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
            ada = ADAOrchestrator(mission_store=store, wesker=wesker, brain=brain)

            m = ada.create_mission(
                objective="when i was not there did anyone temper or use my laptop in my absence",
                workspace=str(root),
            )
            planned = await ada.plan_mission_async(m.mission_id)
            self.assertEqual(len(planned.tasks), 1)
            self.assertEqual(planned.tasks[0].target_agent, AgentId.WESKER)
            self.assertEqual(planned.tasks[0].intent, "laptop_activity_audit")

            with patch("backend.agents.specialists.wesker.inspect_laptop_activity", return_value={
                "status": "ok",
                "hours": 12.0,
                "tamper_detected": True,
                "game_alerts": [{"process": "re9.exe"}],
                "lock_events": [],
                "apps_observed": [],
                "summary_text": "Yes, Boss — Resident Evil (re9.exe) was launched.",
            }):
                done = await ada.run_mission(m.mission_id)
                self.assertEqual(done.status, MissionStatus.COMPLETED)
                self.assertTrue(any("Resident Evil (re9.exe)" in r.summary for r in done.specialist_reports))


if __name__ == "__main__":
    unittest.main()
