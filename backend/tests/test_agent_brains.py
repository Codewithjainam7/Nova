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


if __name__ == "__main__":
    unittest.main()
