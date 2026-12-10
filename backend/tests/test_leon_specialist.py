import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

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
from backend.database.action_log import ActionAuditLog


class TestLEONSpecialistOperations(unittest.IsolatedAsyncioTestCase):
    def _build_env(self, tmpd: str, research_engine=None, browser_engine=None):
        root = Path(tmpd)
        store = SharedMissionStore(
            store_dir=root / "missions",
            audit_log=ActionAuditLog(db_path=str(root / "audit.db")),
        )
        registry = ThreeAgentRegistry()
        fake_term = MagicMock()
        fake_term.execute.return_value = True
        fake_term.last_output = "Listening ports: 8000 -> python.exe"
        wesker = WESKERSpecialist(terminal_controller=fake_term)
        leon = LEONSpecialist(
            research_engine=research_engine,
            browser_engine=browser_engine,
            authorized_roots=[root],
        )
        ada = ADAOrchestrator(
            registry=registry,
            mission_store=store,
            leon=leon,
            wesker=wesker,
        )
        return ada, leon, root

    async def test_research_and_compare_options_success_and_failure(self):
        mock_research = MagicMock()
        mock_research.execute_search = AsyncMock(
            return_value=[
                {
                    "title": "FastAPI Official Docs",
                    "url": "https://fastapi.tiangolo.com/",
                    "snippet": "Modern high-performance async web framework for Python.",
                },
                {
                    "title": "Flask Documentation",
                    "url": "https://flask.palletsprojects.com/",
                    "snippet": "Lightweight WSGI micro web framework for Python.",
                },
            ]
        )

        with tempfile.TemporaryDirectory() as tmpd:
            ada, _, root = self._build_env(tmpd, research_engine=mock_research)

            # Successful research via ADA orchestration
            m1 = ada.create_mission(
                objective="Research async Python API frameworks",
                acceptance_criteria=["Sources retrieved cleanly"],
                workspace=str(root),
            )
            t_res = DelegationTask(
                mission_id=m1.mission_id,
                title="Research FastAPI",
                description="Research FastAPI async support",
                target_agent=AgentId.LEON,
                intent="research",
                required_tools=[ToolScope.RESEARCH],
                inputs={"query": "FastAPI async features"},
            )
            ada.plan_mission(m1.mission_id, tasks=[t_res])
            done1 = await ada.run_mission(m1.mission_id)
            self.assertEqual(done1.status, MissionStatus.COMPLETED)
            self.assertTrue(done1.final_report["verification_passed"])
            self.assertIn("https://fastapi.tiangolo.com/", done1.evidence[0])

            # Successful option comparison
            t_cmp = DelegationTask(
                mission_id=m1.mission_id,
                title="Compare FastAPI vs Flask",
                description="Python web framework comparison",
                target_agent=AgentId.LEON,
                intent="compare_options",
                required_tools=[ToolScope.RESEARCH],
                inputs={"topic": "Python web API", "options": ["FastAPI", "Flask"]},
            )
            cmp_res = await ada.delegate_to_specialist(m1.mission_id, t_cmp)
            self.assertEqual(cmp_res.status, MissionStatus.COMPLETED.value)
            self.assertTrue(cmp_res.verification.passed)
            self.assertEqual(len(cmp_res.findings), 2)

            # Failed research (empty hits -> refuses to fabricate)
            mock_research.execute_search = AsyncMock(return_value=[])
            m_fail = ada.create_mission(objective="Research offline topic", workspace=str(root))
            t_empty = DelegationTask(
                mission_id=m_fail.mission_id,
                title="Offline lookup",
                description="Search non-existent",
                target_agent=AgentId.LEON,
                intent="research",
                required_tools=[ToolScope.RESEARCH],
                inputs={"query": "obscure offline query"},
            )
            res_empty = await ada.delegate_to_specialist(m_fail.mission_id, t_empty)
            self.assertEqual(res_empty.status, MissionStatus.FAILED.value)
            self.assertFalse(res_empty.verification.passed)

            # Failed research (exception -> handled cleanly)
            mock_research.execute_search = AsyncMock(side_effect=RuntimeError("network unreachable"))
            res_err = await ada.delegate_to_specialist(m_fail.mission_id, t_empty)
            self.assertEqual(res_err.status, MissionStatus.FAILED.value)
            self.assertIn("network unreachable", res_err.summary)

    async def test_scoped_files_docs_drafting_browser_and_project_tracking(self):
        mock_browser = MagicMock()
        mock_browser.navigate = AsyncMock(return_value=True)
        mock_browser.extract_text = AsyncMock(return_value="NOVA status page loaded OK")
        mock_browser.click = AsyncMock(return_value=True)
        mock_browser.fill = AsyncMock(return_value=True)

        with tempfile.TemporaryDirectory() as tmpd:
            ada, _, root = self._build_env(tmpd, browser_engine=mock_browser)
            inbox = root / "inbox"
            inbox.mkdir()
            (inbox / "invoice.pdf").write_bytes(b"%PDF-1.4")
            (inbox / "diagram.png").write_bytes(b"PNG")

            m = ada.create_mission(
                objective="Preview, organize authorized inbox, draft report, and track milestones",
                workspace=str(root),
            )

            # 1. Dry-run file preview
            t_prev = DelegationTask(
                mission_id=m.mission_id,
                title="Preview inbox organization",
                description="Dry run preview",
                target_agent=AgentId.LEON,
                intent="preview_files",
                required_tools=[ToolScope.FILES_SCOPED],
                inputs={"folder": str(inbox), "dry_run": True},
            )
            r_prev = await ada.delegate_to_specialist(m.mission_id, t_prev)
            self.assertEqual(r_prev.status, MissionStatus.COMPLETED.value)
            self.assertEqual(r_prev.findings[0]["count"], 2)

            # 2. Scoped organize_files moves real files and verifies targets
            t_org = DelegationTask(
                mission_id=m.mission_id,
                title="Organize inbox",
                description="Sort inbox into categories",
                target_agent=AgentId.LEON,
                intent="organize_files",
                required_tools=[ToolScope.FILES_SCOPED],
                requested_permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                inputs={"folder": str(inbox)},
            )
            r_org = await ada.delegate_to_specialist(m.mission_id, t_org)
            self.assertEqual(r_org.status, MissionStatus.COMPLETED.value)
            self.assertTrue(r_org.verification.passed)
            self.assertTrue((inbox / "Documents" / "invoice.pdf").exists())
            self.assertTrue((inbox / "Images" / "diagram.png").exists())

            # 3. Draft Markdown document & verify via FilesystemVerification
            out_doc = root / "reports" / "phase2_summary.md"
            t_doc = DelegationTask(
                mission_id=m.mission_id,
                title="Draft Phase 2 Summary",
                description="Write operational summary report",
                target_agent=AgentId.LEON,
                intent="docs_drafting",
                required_tools=[ToolScope.DOCS_DRAFTING],
                inputs={
                    "title": "Phase 2 Operational Summary",
                    "content": "Organized inbox and completed milestone review.",
                    "output_path": str(out_doc),
                },
            )
            r_doc = await ada.delegate_to_specialist(m.mission_id, t_doc)
            self.assertEqual(r_doc.status, MissionStatus.COMPLETED.value)
            self.assertTrue(r_doc.verification.passed)
            self.assertTrue(out_doc.exists())

            # 4. Project milestone tracking
            t_track = DelegationTask(
                mission_id=m.mission_id,
                title="Track NOVA milestones",
                description="Summarize project milestones",
                target_agent=AgentId.LEON,
                intent="project_tracking",
                required_tools=[ToolScope.PROJECT_TRACKING],
                inputs={
                    "workspace": str(root),
                    "milestones": [
                        {"name": "Phase 1 Foundation", "status": "completed"},
                        {"name": "Phase 2 LEON", "status": "pending"},
                        {"name": "Phase 5 Companion", "status": "blocked"},
                    ],
                },
            )
            r_track = await ada.delegate_to_specialist(m.mission_id, t_track)
            self.assertEqual(r_track.status, MissionStatus.COMPLETED.value)
            self.assertEqual(r_track.findings[0]["completed"], 1)
            self.assertEqual(r_track.findings[0]["blocked"], 1)

            # 5. Browser automation workflow via existing BrowserEngine interface
            t_web = DelegationTask(
                mission_id=m.mission_id,
                title="Inspect docs page",
                description="Open docs URL and extract status",
                target_agent=AgentId.LEON,
                intent="browser_workflow",
                required_tools=[ToolScope.BROWSER],
                inputs={
                    "url": "https://example.com/status",
                    "extract_text": True,
                    "steps": [{"type": "click", "selector": "#details"}],
                },
            )
            r_web = await ada.delegate_to_specialist(m.mission_id, t_web)
            self.assertEqual(r_web.status, MissionStatus.COMPLETED.value)
            self.assertTrue(r_web.verification.passed)
            mock_browser.navigate.assert_awaited_once_with("https://example.com/status")
            mock_browser.click.assert_awaited_once_with("#details")

    async def test_error_investigation_and_ada_coordinated_wesker_handoff(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada, _, root = self._build_env(tmpd)
            log_file = root / "backend_error.log"
            log_file.write_text(
                'Traceback (most recent call last):\n'
                '  File "backend/main.py", line 42, in startup\n'
                'OSError: [WinError 10048] Address already in use on port 8000\n',
                encoding="utf-8",
            )
            m = ada.create_mission(objective="Investigate backend startup error", workspace=str(root))
            t_err = DelegationTask(
                mission_id=m.mission_id,
                title="Analyze backend traceback",
                description="Inspect startup failure log",
                target_agent=AgentId.LEON,
                intent="investigate_error",
                required_tools=[ToolScope.PROJECT_TRACKING],
                inputs={"file_path": str(log_file)},
            )
            r_err = await ada.delegate_to_specialist(m.mission_id, t_err)
            self.assertEqual(r_err.status, MissionStatus.COMPLETED.value)
            self.assertTrue(r_err.findings[0]["requires_system_diagnostics"])
            self.assertIn("WESKER", r_err.next_action)

            # Follow recommended handoff strictly via ADA coordinator
            t_wesker = DelegationTask(
                mission_id=m.mission_id,
                title="Inspect port 8000 conflict",
                description="Check listening TCP ports",
                target_agent=AgentId.WESKER,
                intent="port_audit",
                required_tools=[ToolScope.WINDOWS_READONLY],
                inputs={"scope": "port 8000"},
            )
            r_w = await ada.coordinate_specialist_handoff(m.mission_id, "leon", t_wesker)
            self.assertEqual(r_w.status, MissionStatus.COMPLETED.value)
            self.assertTrue(r_w.verification.passed)

    async def test_ambiguous_and_permission_denied_tasks_blocked(self):
        with tempfile.TemporaryDirectory() as tmpd:
            ada, _, root = self._build_env(tmpd)
            m = ada.create_mission(objective="Security & ambiguity checks", workspace=str(root))

            # Ambiguous cases
            ambiguous_tasks = [
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Vague research",
                    description="research",
                    target_agent=AgentId.LEON,
                    intent="research",
                    required_tools=[ToolScope.RESEARCH],
                ),
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Single option compare",
                    description="compare FastAPI",
                    target_agent=AgentId.LEON,
                    intent="compare_options",
                    required_tools=[ToolScope.RESEARCH],
                    inputs={"options": ["FastAPI"]},
                ),
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Ambiguous folder",
                    description="organize it",
                    target_agent=AgentId.LEON,
                    intent="organize_files",
                    required_tools=[ToolScope.FILES_SCOPED],
                    inputs={"folder": "it"},
                ),
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Empty browser workflow",
                    description="open browser",
                    target_agent=AgentId.LEON,
                    intent="browser_workflow",
                    required_tools=[ToolScope.BROWSER],
                ),
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Missing error context",
                    description="fix error",
                    target_agent=AgentId.LEON,
                    intent="investigate_error",
                    required_tools=[ToolScope.PROJECT_TRACKING],
                ),
            ]
            for task in ambiguous_tasks:
                res = await ada.delegate_to_specialist(m.mission_id, task)
                self.assertEqual(res.status, MissionStatus.BLOCKED.value, msg=f"Expected blocked for {task.title}")
                self.assertIn("ambiguous", res.summary.lower())
                self.assertFalse(res.verification.passed)

            # Permission-denied cases
            denied_tasks = [
                # Path outside authorized workspace
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Outside directory access",
                    description="Organize external folder",
                    target_agent=AgentId.LEON,
                    intent="organize_files",
                    required_tools=[ToolScope.FILES_SCOPED],
                    inputs={"folder": r"C:\Windows\System32"},
                ),
                # Traversal escape attempt
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Path traversal write",
                    description="Write doc outside root",
                    target_agent=AgentId.LEON,
                    intent="docs_drafting",
                    required_tools=[ToolScope.DOCS_DRAFTING],
                    inputs={"title": "Escape", "content": "x", "output_path": str(root / ".." / "escape.md")},
                ),
                # Secret .env read blocked
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Read .env file",
                    description="Inspect env secrets",
                    target_agent=AgentId.LEON,
                    intent="investigate_error",
                    required_tools=[ToolScope.PROJECT_TRACKING],
                    inputs={"file_path": str(root / ".env")},
                ),
                # Unsafe browser URL scheme
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Unsafe file URL",
                    description="Navigate local file scheme",
                    target_agent=AgentId.LEON,
                    intent="browser_workflow",
                    required_tools=[ToolScope.BROWSER],
                    inputs={"url": "file:///C:/Windows/win.ini"},
                ),
                # Destructive delete blocked on LEON
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Delete files attempt",
                    description="Bulk delete",
                    target_agent=AgentId.LEON,
                    intent="delete_files",
                    required_tools=[ToolScope.FILES_SCOPED],
                ),
                # Unrestricted PowerShell blocked on LEON
                DelegationTask(
                    mission_id=m.mission_id,
                    title="Shell attempt",
                    description="Run powershell",
                    target_agent=AgentId.LEON,
                    intent="run_command",
                    required_tools=[ToolScope.FILES_SCOPED],
                ),
            ]
            for task in denied_tasks:
                res = await ada.delegate_to_specialist(m.mission_id, task)
                self.assertEqual(res.status, MissionStatus.BLOCKED.value, msg=f"Expected blocked for {task.title}")
                self.assertFalse(res.verification.passed)
