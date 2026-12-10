import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from backend.agents.coordination import (
    CompletionTier,
    MissionStatus,
    SharedMissionStore,
    ThreeAgentRegistry,
)
from backend.agents.orchestrator import ADAOrchestrator
from backend.agents.specialists import LEONSpecialist, WESKERSpecialist
from backend.autonomous import (
    AntigravityAdapter,
    CodeVerificationEngine,
    GitWorkspaceManager,
)
from backend.database.action_log import ActionAuditLog


def _init_temp_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "nova-test@example.com"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "NOVA Test"], cwd=str(repo_dir), check=True, capture_output=True)
    (repo_dir / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo_dir / "test_app.py").write_text(
        "import unittest\nfrom app import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=str(repo_dir), check=True, capture_output=True)


class TestAntigravityAutonomousPhase4(unittest.IsolatedAsyncioTestCase):
    def test_local_agy_cli_detection_and_arg_builder(self):
        adapter = AntigravityAdapter()
        # Local agy.EXE is verified on this workstation
        avail = adapter.check_availability()
        if shutil.which("agy"):
            self.assertTrue(avail["available"])
            self.assertIsNotNone(avail["version"])

        adapter_custom = AntigravityAdapter(agy_binary="agy.EXE")
        args = adapter_custom.build_cli_args(
            prompt="Implement divide()",
            mode="accept-edits",
            effort="medium",
            conversation_id="conv_123",
            sandbox=True,
            print_timeout=120,
        )
        self.assertIn("--print", args)
        self.assertIn("--sandbox", args)
        self.assertIn("--output-format", args)
        self.assertIn("--conversation", args)
        self.assertNotIn("--dangerously-skip-permissions", args)

    async def test_isolated_worktree_retry_verification_and_preserve_uncommitted_edits(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            repo = root / "repo"
            wt_root = root / "worktrees"
            repo.mkdir()
            _init_temp_git_repo(repo)

            # Create uncommitted user work on main repo that MUST stay completely untouched
            dirty_note = repo / "user_uncommitted_notes.txt"
            dirty_note.write_text("Keep my local notes untouched!", encoding="utf-8")
            (repo / "app.py").write_text("def add(a, b):\n    return a + b\n# user local edit\n", encoding="utf-8")

            store = SharedMissionStore(
                store_dir=root / "missions",
                audit_log=ActionAuditLog(db_path=str(root / "audit.db")),
            )

            call_counter = {"n": 0}

            def _mock_agy_runner(argv, cwd, timeout_sec):
                call_counter["n"] += 1
                wt = Path(cwd)
                if call_counter["n"] == 1:
                    # Attempt 1 writes buggy multiply implementation -> real unittest MUST fail and trigger retry
                    (wt / "app.py").write_text(
                        "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a + b  # bug\n",
                        encoding="utf-8",
                    )
                    (wt / "test_app.py").write_text(
                        "import unittest\nfrom app import add, mul\n\n"
                        "class T(unittest.TestCase):\n"
                        "    def test_add(self): self.assertEqual(add(2, 3), 5)\n"
                        "    def test_mul(self): self.assertEqual(mul(3, 4), 12)\n",
                        encoding="utf-8",
                    )
                    return {
                        "returncode": 0,
                        "stdout": json.dumps({"result": "Added mul()", "conversation_id": "conv_retry_1"}),
                        "stderr": "",
                        "duration_ms": 50,
                    }

                # Attempt 2 fixes bug cleanly
                (wt / "app.py").write_text(
                    "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n",
                    encoding="utf-8",
                )
                return {
                    "returncode": 0,
                    "stdout": json.dumps({"result": "Fixed mul()", "conversation_id": "conv_retry_1"}),
                    "stderr": "",
                    "duration_ms": 40,
                }

            adapter = AntigravityAdapter(
                agy_binary="agy.EXE",
                git_manager=GitWorkspaceManager(),
                verifier=CodeVerificationEngine(),
                mission_store=store,
                cli_runner=_mock_agy_runner,
            )
            ada = ADAOrchestrator(
                registry=ThreeAgentRegistry(),
                mission_store=store,
                leon=LEONSpecialist(authorized_roots=[repo, wt_root]),
                wesker=WESKERSpecialist(authorized_roots=[repo, wt_root]),
                antigravity_adapter=adapter,
            )

            done = await ada.run_coding_mission(
                objective="Implement tested multiply function",
                repository=str(repo),
                worktrees_root=str(wt_root),
                test_commands=[f'"{sys.executable}" -m unittest test_app.py'],
                build_commands=[f'"{sys.executable}" -m py_compile app.py test_app.py'],
                expected_files=["app.py", "test_app.py"],
                authorize_commit=True,
                authorize_push=False,
                max_retries=2,
                require_leon_review=True,
            )

            try:
                self.assertEqual(call_counter["n"], 2)
                self.assertEqual(done.status, MissionStatus.COMPLETED)
                self.assertEqual(done.completion_tier, CompletionTier.VERIFIED)
                self.assertTrue(done.final_report["verification_passed"])

                ag_finding = done.specialist_reports[0].findings[0]
                self.assertTrue(ag_finding["branch"].startswith("nova/mission-"))
                self.assertTrue(ag_finding["commit"]["committed"])
                self.assertFalse(ag_finding["push"]["pushed"])

                # User's main repo uncommitted changes remained 100% intact on main branch
                self.assertEqual(dirty_note.read_text(encoding="utf-8"), "Keep my local notes untouched!")
                self.assertIn("# user local edit", (repo / "app.py").read_text(encoding="utf-8"))
                self.assertNotIn("def mul", (repo / "app.py").read_text(encoding="utf-8"))
                main_branch = subprocess.run(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                self.assertEqual(main_branch, "main")
            finally:
                for p in wt_root.glob("*"):
                    adapter.git_manager.remove_worktree(repo, p, force=True)

    async def test_git_safety_remote_block_and_pause_cancel_resume(self):
        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            repo = root / "repo"
            wt_root = root / "worktrees"
            repo.mkdir()
            _init_temp_git_repo(repo)

            store = SharedMissionStore(
                store_dir=root / "missions",
                audit_log=ActionAuditLog(db_path=str(root / "audit.db")),
            )

            def _passing_runner(argv, cwd, timeout_sec):
                (Path(cwd) / "app.py").write_text("def add(a, b):\n    return a + b\n# updated\n", encoding="utf-8")
                return {"returncode": 0, "stdout": "done", "stderr": "", "duration_ms": 10}

            adapter = AntigravityAdapter(
                agy_binary="agy.EXE",
                git_manager=GitWorkspaceManager(),
                verifier=CodeVerificationEngine(),
                mission_store=store,
                cli_runner=_passing_runner,
            )
            ada = ADAOrchestrator(
                registry=ThreeAgentRegistry(),
                mission_store=store,
                leon=LEONSpecialist(authorized_roots=[repo, wt_root]),
                wesker=WESKERSpecialist(authorized_roots=[repo, wt_root]),
                antigravity_adapter=adapter,
            )

            # 1. Cloud/remote execution blocked out of initial scope
            blocked_remote = await ada.run_coding_mission(
                objective="Cloud edit",
                repository=str(repo),
                remote=True,
            )
            self.assertEqual(blocked_remote.status, MissionStatus.BLOCKED)

            # 2. Protected branch & force-push blocked cleanly by GitWorkspaceManager
            gm = GitWorkspaceManager()
            self.assertFalse(gm.push_branch(repo, "main", authorize_push=True)["pushed"])
            self.assertFalse(gm.push_branch(repo, "nova/mission-x", authorize_push=True, force=True)["pushed"])
            self.assertFalse(gm.push_branch(repo, "nova/mission-x", authorize_push=False)["pushed"])

            # 3. Staging .env blocked
            _, _, wt_info = gm.create_isolated_worktree(repo, "env-guard", worktrees_root=wt_root)
            (Path(wt_info.worktree_path) / ".env").write_text("SECRET=abc", encoding="utf-8")
            cm_res = gm.commit_worktree(wt_info.worktree_path, "bad stage")
            self.assertFalse(cm_res["committed"])
            self.assertIn("Blocked staging", cm_res["reason"])

            # 4. Pause -> Resume & Cancel lifecycle
            m_pause = ada.create_mission(objective="Resumable coding task", workspace=str(repo))
            ada.mission_store.add_checkpoint(
                m_pause,
                status=MissionStatus.PLANNING,
                actor="ada",
                note="Saved coding config",
                data={
                    "coding_config": {
                        "kind": "antigravity_coding",
                        "repository": str(repo),
                        "prompt": "Update comment",
                        "worktrees_root": str(wt_root),
                        "test_commands": [f'"{sys.executable}" -m unittest test_app.py'],
                        "authorize_commit": True,
                    }
                },
            )
            ada.pause_mission(m_pause.mission_id, reason="Stepping away")
            self.assertEqual(ada.mission_store.load(m_pause.mission_id).status, MissionStatus.PAUSED)

            resumed = await ada.resume_mission(m_pause.mission_id)
            self.assertEqual(resumed.status, MissionStatus.COMPLETED)

            m_cancel = ada.create_mission(objective="Cancelable coding task", workspace=str(repo))
            ada.cancel_mission(m_cancel.mission_id)
            after_cancel = await ada.resume_mission(m_cancel.mission_id)
            self.assertEqual(after_cancel.status, MissionStatus.CANCELLED)

            for p in wt_root.glob("*"):
                gm.remove_worktree(repo, p, force=True)
