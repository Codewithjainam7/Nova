"""Tests for ADA, LEON, and WESKER cognitive LLM brains, planning, and chaining."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.agents.cognitive_brain import AgentCognitiveBrain
from backend.agents.coordination.schema import AgentId, DelegationTask, MissionStatus, PermissionLevel, ToolScope
from backend.agents.coordination.shared_context import SharedMissionStore
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.specialists.leon import LEONSpecialist
from backend.agents.specialists.wesker import WESKERSpecialist
from backend.providers.schema import GenerationResponse, ProviderType


class _FakeProviderManager:
    def __init__(self, payload_by_marker=None):
        self.calls = []
        self.payload_by_marker = payload_by_marker or {}
        self._bootstrapped = True
        self.registry = SimpleNamespace(providers={ProviderType.GROQ: object()})

    async def generate(self, request):
        sys_msg = request.messages[0].content
        usr_msg = request.messages[1].content
        self.calls.append((sys_msg, usr_msg))
        for marker, response_text in self.payload_by_marker.items():
            if marker in sys_msg or marker in usr_msg:
                return GenerationResponse(
                    content=response_text,
                    provider_used=ProviderType.GROQ,
                    model_used="mock-cognitive-model",
                )
        return GenerationResponse(
            content=json.dumps({
                "spoken_summary": "Grounded cognitive analysis complete with verified telemetry.",
                "detailed_analysis": "- Verified system context and metrics.",
            }),
            provider_used=ProviderType.GROQ,
            model_used="mock-cognitive-model",
        )


class _FakeResearch:
    async def execute_search(self, query, max_results=5):
        return [
            {
                "title": f"Docs for {query}",
                "url": f"https://example.org/{abs(hash(query)) % 999}",
                "snippet": f"Technical overview covering {query} latency and trade-offs.",
            }
        ]


class TestAgentCognitiveBrains(unittest.IsolatedAsyncioTestCase):
    async def test_cognitive_brain_grounding_validation_and_offline_fallback(self):
        fake_pm = _FakeProviderManager({
            "planning a Three-Agent mission": json.dumps({
                "steps": [
                    {"agent": "wesker", "intent": "port_audit", "title": "WESKER port audit", "depends_on_prev": False},
                    {"agent": "hacker", "intent": "rm_rf", "title": "Invalid step"},
                    {"agent": "leon", "intent": "docs_drafting", "title": "LEON readiness report", "depends_on_prev": True},
                ]
            })
        })
        brain = AgentCognitiveBrain(provider_manager=fake_pm)

        steps = await brain.plan_mission_steps(
            objective="Check open ports and prepare readiness report",
            workspace=os.getcwd(),
            baseline_steps=[],
        )
        self.assertIsNotNone(steps)
        assert steps is not None
        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]["agent"], "wesker")
        self.assertEqual(steps[1]["agent"], "leon")
        self.assertTrue(steps[1]["depends_on_prev"])

        spoken, detail = await brain.reason_and_synthesize(
            agent_id="leon",
            task_title="Check workspace",
            intent="qa_analysis",
            objective="Summarize architecture",
            grounded_data={"files": ["main.py"]},
            fallback_summary="Fallback summary",
        )
        self.assertIn("Grounded cognitive analysis complete", spoken)
        self.assertIn("Verified system context", detail)

        # Offline fallback when no providers exist
        offline_pm = SimpleNamespace(_bootstrapped=True, registry=SimpleNamespace(providers={}))
        offline_brain = AgentCognitiveBrain(provider_manager=offline_pm)
        fb_spoken, fb_detail = await offline_brain.reason_and_synthesize(
            agent_id="wesker",
            task_title="Telemetry",
            intent="system_diagnostics",
            objective="Check telemetry",
            grounded_data={"cpu_percent": 12.0},
            fallback_summary="Deterministic fallback.",
        )
        self.assertEqual(fb_spoken, "Deterministic fallback.")
        self.assertEqual(fb_detail, "")

    async def test_natural_language_decomposition_compare_service_and_context_chaining(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            large_py = root / "sample_big.py"
            large_py.write_text(
                "\n".join([f"def fn_{i}():\n    return {i}" for i in range(450)]),
                encoding="utf-8",
            )

            seen_upstream = {}

            class _InspectingBrain(AgentCognitiveBrain):
                async def reason_and_synthesize(
                    self, agent_id, task_title, intent, objective, grounded_data, fallback_summary, prior_reports=None
                ):
                    if agent_id == "leon" and prior_reports:
                        seen_upstream["prior"] = prior_reports
                    return f"[{agent_id.upper()}-BRAIN] {fallback_summary}", "Detailed cognitive insight."

            brain = _InspectingBrain(
                provider_manager=_FakeProviderManager({
                    "Albert Wesker": json.dumps({
                        "spoken_summary": "Wesker posture check confirms local ports and memory nominal.",
                        "detailed_analysis": "- Host posture nominal.",
                    }),
                })
            )
            leon = LEONSpecialist(research_engine=_FakeResearch(), authorized_roots=[root], brain=brain)
            wesker = WESKERSpecialist(authorized_roots=[root], brain=brain)
            orch = ADAOrchestrator(
                mission_store=SharedMissionStore(store_dir=str(root / "m")),
                leon=leon,
                wesker=wesker,
                brain=brain,
            )

            # 1. Compare X vs Y extracts concrete options automatically
            m_cmp = orch.create_mission(objective="Compare SQLite FTS vs ChromaDB for local memory", workspace=str(root))
            m_cmp = orch.plan_mission(m_cmp.mission_id)
            self.assertEqual(m_cmp.tasks[0].intent, "compare_options")
            self.assertEqual(m_cmp.tasks[0].inputs.get("options"), ["SQLite FTS", "ChromaDB"])
            res_cmp = await orch.run_mission(m_cmp.mission_id)
            self.assertEqual(res_cmp.status, MissionStatus.COMPLETED)
            self.assertEqual(len(res_cmp.specialist_reports[0].findings), 2)
            self.assertIn("comparison_analysis", res_cmp.specialist_reports[0].findings[0])

            # 2. Allowlisted service extraction ("Restart nova backend" -> service="nova_backend")
            m_svc = orch.create_mission(objective="Restart nova backend", workspace=str(root))
            m_svc = orch.plan_mission(m_svc.mission_id)
            self.assertEqual(m_svc.tasks[0].inputs.get("service"), "nova_backend")

            # 3. Full file analysis without truncating line_count to last 6KB
            t_code = DelegationTask(
                mission_id="m_code",
                title="Inspect big file",
                description=f"Inspect {large_py}",
                target_agent=AgentId.LEON,
                intent="code_review",
                required_tools=[ToolScope.PROJECT_TRACKING],
                inputs={"file_path": str(large_py), "workspace": str(root)},
            )
            r_code = await leon.execute_task(t_code, context={"workspace": str(root)})
            self.assertEqual(r_code.status, MissionStatus.COMPLETED.value)
            self.assertGreaterEqual(r_code.findings[0]["line_count"], 900)
            self.assertIn("analysis", r_code.findings[0])

            # 4. Upstream WESKER -> LEON context forwarding on chained mission
            m_chain = orch.create_mission(
                objective="Check listening ports and analyze backend readiness",
                workspace=str(root),
            )
            orch.plan_mission(m_chain.mission_id)
            res_chain = await orch.run_mission(m_chain.mission_id)
            self.assertEqual(res_chain.status, MissionStatus.COMPLETED)
            self.assertTrue(any(r.get("agent") == "WESKER" for r in seen_upstream.get("prior", [])))

            # 5. WESKER security_advisory Level-1 posture task runs & stays read-only
            t_adv = DelegationTask(
                mission_id="m_adv",
                title="WESKER security posture",
                description="Assess my host security posture",
                target_agent=AgentId.WESKER,
                intent="security_advisory",
                required_tools=[ToolScope.SECURITY_AUDIT],
                requested_permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
                inputs={"workspace": str(root)},
            )
            r_adv = await wesker.execute_task(t_adv, context={"workspace": str(root)})
            self.assertEqual(r_adv.status, MissionStatus.COMPLETED.value)
            self.assertIn("analysis", r_adv.findings[0])

    async def test_terminal_theme_approval_proceed_execution_and_undo(self):
        from unittest.mock import patch
        from backend.core.di import di_container
        from backend.database.action_log import ActionAuditLog
        from backend.kernel.events import KernelEventBus
        from backend.kernel.pipeline import KernelPipeline
        from backend.kernel.schema import KernelRequest
        from backend.kernel.session import KernelSession
        from backend.kernel.undo_manager import UndoManager
        from backend.security.diagnostics import apply_windows_terminal_theme

        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            wt_file = root / "settings.json"
            original_payload = {
                "profiles": {"defaults": {}, "list": [{"name": "Windows PowerShell"}]},
                "schemes": [],
                "themes": [],
            }
            wt_file.write_text(json.dumps(original_payload, indent=4), encoding="utf-8")

            audit = ActionAuditLog(db_path=str(root / "audit.db"))
            store = SharedMissionStore(store_dir=root / "missions", audit_log=audit)
            fake_pm = _FakeProviderManager()
            brain = AgentCognitiveBrain(provider_manager=fake_pm)
            wesker = WESKERSpecialist(authorized_roots=[root], audit_log=audit, brain=brain)
            leon = LEONSpecialist(research_engine=_FakeResearch(), authorized_roots=[root], brain=brain)
            orch = ADAOrchestrator(mission_store=store, leon=leon, wesker=wesker, brain=brain)

            prev_orch = di_container.resolve(ADAOrchestrator)
            di_container.register_singleton(ADAOrchestrator, orch)
            try:
                pipeline = KernelPipeline(KernelEventBus())
                # 1. Assign WESKER to change terminal theme -> pauses in AWAITING_APPROVAL + speaks as wesker
                req1 = KernelRequest(
                    user_input="assign wesker this work make my terminal great looking change the theme colour of the terminal to blue",
                    conversation_id="conv_wt_test",
                )
                with patch.dict(os.environ, {"NOVA_DISABLE_AGENT_LLM": "1"}):
                    resp1 = await pipeline.execute(KernelSession(), req1)
                self.assertIn("approval", resp1.content.lower())
                self.assertIn("yes proceed", resp1.content.lower())
                self.assertEqual(resp1.metrics.get("agent_voice"), "wesker")
                self.assertEqual(resp1.metrics["spoken_segments"][0]["agent"], "wesker")
                # Ensure settings.json was NOT touched before approval
                self.assertEqual(json.loads(wt_file.read_text(encoding="utf-8")), original_payload)

                # 2. Follow up with "yes proceed" -> resolves approval, executes on settings.json, speaks as wesker
                def _apply_isolated(**kwargs):
                    kwargs["settings_path"] = wt_file
                    return apply_windows_terminal_theme(**kwargs)

                req2 = KernelRequest(user_input="yes proceed", conversation_id="conv_wt_test")
                with patch("backend.agents.specialists.wesker.apply_windows_terminal_theme", side_effect=_apply_isolated), \
                     patch.dict(os.environ, {"NOVA_DISABLE_AGENT_LLM": "1"}):
                    resp2 = await pipeline.execute(KernelSession(), req2)

                self.assertIn("ADA Cobalt Blue", resp2.content)
                self.assertEqual(resp2.metrics.get("agent_voice"), "wesker")
                self.assertEqual(resp2.metrics["spoken_segments"][0]["agent"], "wesker")
                updated_json = json.loads(wt_file.read_text(encoding="utf-8"))
                self.assertEqual(updated_json["profiles"]["defaults"]["colorScheme"], "ADA Cobalt Blue")
                self.assertTrue((root / "settings.json.ada.bak").exists())

                # 3. Verify reversible UndoManager restores original settings.json
                um = UndoManager(audit_log=audit)
                undo_res = um.undo_last()
                self.assertEqual(undo_res.get("status"), "SUCCESS")
                self.assertEqual(undo_res.get("undo_type"), "file_backup")
                self.assertEqual(json.loads(wt_file.read_text(encoding="utf-8")), original_payload)
            finally:
                if prev_orch is not None:
                    di_container.register_singleton(ADAOrchestrator, prev_orch)

    async def test_tts_offline_rvc_fallback_preserves_character_voice(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        import backend.main as main_mod

        with patch.object(main_mod, "_synthesize_edgetts_hedged", AsyncMock(return_value=None)), \
             patch.object(main_mod, "_synthesize_winsdk_wav", AsyncMock(return_value=b"RIFF....WAVEfmt ")), \
             patch("backend.voice.rvc_engine.rvc_voice_engine.is_available", return_value=True), \
             patch("backend.voice.rvc_engine.rvc_voice_engine.convert_mp3", return_value=b"ID3_FAKE_RVC_MP3") as mock_conv:
            main_mod._TTS_CACHE.pop(("Offline voice test.", "rvc:wesker"), None)
            audio, mime = await main_mod._synthesize_tts_bytes("Offline voice test.", "en-GB-RyanNeural", rvc_agent="wesker")
            self.assertEqual(mime, "audio/mpeg")
            self.assertEqual(audio, b"ID3_FAKE_RVC_MP3")
            mock_conv.assert_called_once()

    async def test_direct_terminal_image_font_opacity_normal_bg_and_natural_undo(self):
        from unittest.mock import patch
        from backend.core.di import di_container
        from backend.database.action_log import ActionAuditLog
        from backend.kernel.events import KernelEventBus
        from backend.kernel.pipeline import KernelPipeline
        from backend.kernel.schema import KernelRequest
        from backend.kernel.session import KernelSession
        from backend.kernel.undo_manager import UndoManager
        from backend.security.diagnostics import apply_windows_terminal_theme

        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            wt_file = root / "settings.json"
            fake_img = root / "tony_stark.jpg"
            fake_img.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 1024)
            original_payload = {
                "profiles": {"defaults": {"colorScheme": "ADA Cobalt Blue", "opacity": 92}, "list": [{"name": "Windows PowerShell"}]},
                "schemes": [],
                "themes": [],
            }
            wt_file.write_text(json.dumps(original_payload, indent=4), encoding="utf-8")

            audit = ActionAuditLog(db_path=str(root / "audit.db"))
            store = SharedMissionStore(store_dir=root / "missions", audit_log=audit)
            brain = AgentCognitiveBrain(provider_manager=_FakeProviderManager())
            wesker = WESKERSpecialist(authorized_roots=[root], audit_log=audit, brain=brain)
            leon = LEONSpecialist(research_engine=_FakeResearch(), authorized_roots=[root], brain=brain)
            orch = ADAOrchestrator(mission_store=store, leon=leon, wesker=wesker, brain=brain)

            prev_orch = di_container.resolve(ADAOrchestrator)
            di_container.register_singleton(ADAOrchestrator, orch)
            um = UndoManager(audit_log=audit)
            try:
                pipeline = KernelPipeline(KernelEventBus())
                prompt = (
                    "add tony stark img in bakcground in terminal and also add proper opacity in "
                    "whihc i can see the things in terimnal and also change the backgorund colour to normal "
                    "and change the font colour to green"
                )
                with patch.dict(os.environ, {"NOVA_DISABLE_AGENT_LLM": "1"}):
                    r1 = await pipeline.execute(KernelSession(), KernelRequest(user_input=prompt, conversation_id="conv_wt_custom"))
                self.assertIn("yes proceed", r1.content.lower())
                self.assertEqual(r1.metrics.get("agent_voice"), "wesker")

                def _apply_custom(**kwargs):
                    kwargs["settings_path"] = wt_file
                    kwargs["background_image"] = str(fake_img)
                    return apply_windows_terminal_theme(**kwargs)

                with patch("backend.agents.specialists.wesker.apply_windows_terminal_theme", side_effect=_apply_custom), \
                     patch.dict(os.environ, {"NOVA_DISABLE_AGENT_LLM": "1"}):
                    r2 = await pipeline.execute(KernelSession(), KernelRequest(user_input="proceed", conversation_id="conv_wt_custom"))

                self.assertIn("ADA Custom Terminal", r2.content)
                self.assertEqual(r2.metrics.get("agent_voice"), "wesker")
                applied = json.loads(wt_file.read_text(encoding="utf-8"))
                defaults = applied["profiles"]["defaults"]
                self.assertEqual(defaults["colorScheme"], "ADA Custom Terminal")
                self.assertEqual(defaults["backgroundImage"], str(fake_img))
                self.assertEqual(defaults["backgroundImageOpacity"], 0.25)
                scheme = next(s for s in applied["schemes"] if s["name"] == "ADA Custom Terminal")
                self.assertEqual(scheme["background"], "#0C0C0C")
                self.assertEqual(scheme["foreground"], "#4ADE80")

                # Natural Undo phrasing must restore original settings.json
                with patch("backend.kernel.undo_manager.undo_manager", um):
                    r3 = await pipeline.execute(
                        KernelSession(),
                        KernelRequest(user_input="undo the colour change u did in terminal", conversation_id="conv_wt_custom"),
                    )
                self.assertIn("restored", r3.content.lower())
                self.assertEqual(json.loads(wt_file.read_text(encoding="utf-8")), original_payload)
            finally:
                if prev_orch is not None:
                    di_container.register_singleton(ADAOrchestrator, prev_orch)


if __name__ == "__main__":
    unittest.main()
