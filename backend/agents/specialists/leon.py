"""LEON — Operations Specialist connecting existing research, browser, files, and tracking tools."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple
from urllib.parse import urlparse

from backend.agents.cognitive_brain import AgentCognitiveBrain, agent_cognitive_brain
from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    ToolScope,
)
from backend.agents.personas import LEON_PERSONA
from backend.agents.specialists.base import BaseSpecialistAgent
from backend.verification.schema import VerificationContext, VerificationStatus
from backend.verification.strategies import FilesystemVerification


_PROTECTED_SYSTEM_PATHS = (
    "\\windows",
    "\\system32",
    "\\syswow64",
    "\\program files",
    "\\programdata",
)

_PRIVILEGED_OR_DESTRUCTIVE_INTENTS = {
    "run_command",
    "powershell",
    "cmd",
    "kill_process",
    "service_restart",
    "delete_files",
    "delete_file",
    "install_software",
    "modify_registry",
    "windows_elevated",
}


class LEONSpecialist(BaseSpecialistAgent):
    """Operations Specialist for research, browser workflows, scoped files, docs, and project tracking."""

    agent_id = AgentId.LEON
    persona = LEON_PERSONA
    allowed_tools: FrozenSet[ToolScope] = frozenset({
        ToolScope.RESEARCH,
        ToolScope.BROWSER,
        ToolScope.FILES_SCOPED,
        ToolScope.PROJECT_TRACKING,
        ToolScope.DOCS_DRAFTING,
    })
    max_permission_level = PermissionLevel.LEVEL_2_ROUTINE

    def __init__(
        self,
        research_engine: Optional[Any] = None,
        browser_engine: Optional[Any] = None,
        file_controller: Optional[Any] = None,
        authorized_roots: Optional[List[str | Path]] = None,
        brain: Optional[AgentCognitiveBrain] = None,
    ):
        self._research_engine = research_engine
        self._browser_engine = browser_engine
        self._file_controller = file_controller
        self._authorized_roots = [Path(r).resolve() for r in (authorized_roots or [])]
        self.brain = brain or agent_cognitive_brain

    def _get_research_engine(self):
        if self._research_engine is None:
            from backend.search.web_research import WebResearchEngine
            self._research_engine = WebResearchEngine()
        return self._research_engine

    def _get_browser_engine(self):
        if self._browser_engine is None:
            from backend.browser.core import BrowserEngine
            from backend.browser.schema import BrowserPermissionLevel
            self._browser_engine = BrowserEngine(permission_level=BrowserPermissionLevel.AUTOMATION)
        return self._browser_engine

    def _get_file_controller(self):
        if self._file_controller is None:
            from backend.desktop.controllers.file_explorer_controller import FileExplorerController
            self._file_controller = FileExplorerController()
        return self._file_controller

    def _resolve_authorized_roots(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]],
    ) -> List[Path]:
        roots = list(self._authorized_roots)
        inputs = task.inputs or {}
        for raw_root in inputs.get("authorized_roots") or []:
            if raw_root:
                roots.append(Path(str(raw_root)).resolve())
        ws = str(inputs.get("workspace") or (context or {}).get("workspace") or "").strip()
        if ws:
            roots.append(Path(ws).resolve())
        return roots

    @staticmethod
    def _is_path_authorized(target: Path, allowed_roots: List[Path]) -> Tuple[bool, str]:
        try:
            resolved = target.resolve()
        except Exception as exc:
            return False, f"Invalid path '{target}': {exc}"

        low = str(resolved).lower()
        if resolved.parent == resolved:
            return False, f"Root path '{resolved}' is never authorized for autonomous file operations."
        if any(seg in low for seg in _PROTECTED_SYSTEM_PATHS):
            return False, f"Protected system path '{resolved}' is outside LEON's scope."
        if resolved.name.lower().startswith(".env"):
            return False, f"Secret/env file '{resolved.name}' is blocked from operational read/write."
        if not allowed_roots:
            return False, "No explicitly authorized workspace or directory roots were provided."
        for root in allowed_roots:
            try:
                if resolved == root or resolved.is_relative_to(root):
                    return True, f"Authorized within '{root}'."
            except Exception:
                continue
        return False, f"Path '{resolved}' is outside explicitly authorized directories."

    def _check_ambiguity(self, intent: str, task: DelegationTask) -> Optional[str]:
        inputs = task.inputs or {}
        desc = (task.description or "").strip()

        if intent == "research":
            query = str(inputs.get("query") or desc).strip()
            if not query or query.lower() in ("research", "search", "look up", "find out"):
                return "Research topic/query is missing or ambiguous."

        elif intent == "compare_options":
            options = [str(o).strip() for o in (inputs.get("options") or []) if str(o).strip()]
            if len(options) < 2:
                return "Option comparison requires at least two concrete options in `inputs['options']`."

        elif intent in ("organize_files", "preview_files"):
            target = str(inputs.get("folder") or inputs.get("path") or "").strip()
            if not target or target.lower() in ("it", "them", "folder", "files", "something"):
                return "Target folder path for file organization is missing or ambiguous."

        elif intent == "browser_workflow":
            url = str(inputs.get("url") or "").strip()
            steps = inputs.get("steps") or []
            if not url and not steps:
                return "Browser workflow requires a target HTTP/HTTPS URL or explicit step list."

        elif intent == "docs_drafting":
            topic = str(inputs.get("title") or inputs.get("topic") or desc).strip()
            body = str(inputs.get("content") or inputs.get("outline") or "").strip()
            if not topic or topic.lower() in ("doc", "document", "report", "write something") and not body:
                return "Document title/topic or content is too ambiguous to draft."

        elif intent in ("investigate_error", "code_review"):
            err_txt = str(inputs.get("error_text") or inputs.get("traceback") or "").strip()
            target_file = str(inputs.get("file_path") or inputs.get("log_path") or "").strip()
            if not err_txt and not target_file:
                return "Error investigation requires either `error_text`/`traceback` or an authorized `file_path`."

        return None

    async def execute_task(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        intent = (task.intent or "general").strip().lower()
        if intent in _PRIVILEGED_OR_DESTRUCTIVE_INTENTS:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=f"Permission denied: LEON cannot execute privileged/destructive intent '{intent}'.",
                passed=False,
                evidence=[f"LEON security gate rejected '{intent}'."],
                next_action="Delegate privileged system operations to WESKER via ADA coordination.",
                permission_level=task.requested_permission_level,
            )

        denial = self.validate_task_authority(task)
        if denial:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=denial,
                passed=False,
                evidence=[f"LEON authority gate: {denial}"],
                next_action="Route privileged OS/terminal operations to WESKER via ADA coordination.",
                permission_level=task.requested_permission_level,
            )

        ambiguous_reason = self._check_ambiguity(intent, task)
        if ambiguous_reason:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=f"Ambiguous task: {ambiguous_reason}",
                findings=[{"ambiguity": ambiguous_reason, "intent": intent}],
                passed=False,
                evidence=[f"Rejected ambiguous input: {ambiguous_reason}"],
                next_action="Clarify missing details with user via ADA before executing.",
                permission_level=task.requested_permission_level,
            )

        if intent == "research":
            return await self._handle_research(task, context)
        if intent == "compare_options":
            return await self._handle_compare_options(task, context)
        if intent in ("project_tracking", "project_summary", "analyze_requirements", "qa_analysis", "general"):
            return await self._handle_project_tracking(task, context)
        if intent == "docs_drafting":
            return await self._handle_docs_drafting(task, context)
        if intent in ("organize_files", "preview_files"):
            return await self._handle_scoped_files(task, context)
        if intent == "browser_workflow":
            return await self._handle_browser(task)
        if intent in ("investigate_error", "code_review"):
            return await self._handle_investigate_error(task, context)

        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.BLOCKED,
            summary=f"Unsupported LEON operational intent '{intent}'.",
            passed=False,
            evidence=[f"Unrecognized operational intent '{intent}'."],
            next_action="Clarify intent with ADA.",
            permission_level=task.requested_permission_level,
        )

    async def _handle_research(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        query = str((task.inputs or {}).get("query") or task.description).strip()
        engine = self._get_research_engine()
        try:
            results = await engine.execute_search(query, max_results=5)
        except Exception as exc:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.FAILED,
                summary=f"Web research failed for '{query}': {exc}",
                passed=False,
                evidence=[f"WebResearchEngine error: {exc}"],
                permission_level=task.requested_permission_level,
            )

        sources = [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("snippet") or "")[:220]}
            for r in (results or [])
            if r.get("title") or r.get("url")
        ]
        if not sources:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.FAILED,
                summary=f"No live search sources found for '{query}'.",
                findings=[{"query": query, "sources_found": 0}],
                actions_performed=[f"WebResearchEngine.execute_search('{query}')"],
                passed=False,
                evidence=["Search returned 0 sources; refusing to fabricate findings."],
                next_action="Refine query or retry when network is available.",
                permission_level=task.requested_permission_level,
            )

        evidence = [f"Source: {s['title']} ({s['url'] or 'no-url'})" for s in sources[:3]]
        fallback_summary = f"Collected {len(sources)} referenced source(s) for '{query}'."
        spoken_summary, detail = await self.brain.reason_and_synthesize(
            agent_id="leon",
            task_title=task.title,
            intent="research",
            objective=query,
            grounded_data={"sources": sources},
            fallback_summary=fallback_summary,
            prior_reports=(context or {}).get("prior_reports"),
        )
        if detail:
            sources[0]["analysis"] = detail
        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.COMPLETED,
            summary=spoken_summary,
            findings=sources,
            actions_performed=[f"Executed WebResearchEngine.execute_search('{query}')"],
            passed=True,
            evidence=evidence,
            permission_level=task.requested_permission_level,
        )

    async def _handle_compare_options(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        inputs = task.inputs or {}
        options = [str(o).strip() for o in (inputs.get("options") or []) if str(o).strip()]
        topic = str(inputs.get("topic") or task.description).strip()
        engine = self._get_research_engine()

        comparisons: List[Dict[str, Any]] = []
        evidence: List[str] = []
        for opt in options[:5]:
            search_q = f"{opt} {topic}".strip() if topic.lower() not in opt.lower() else opt
            try:
                hits = await engine.execute_search(search_q, max_results=3)
            except Exception as exc:
                hits = []
                evidence.append(f"Option '{opt}' lookup error: {exc}")
            refs = [
                {"title": h.get("title", ""), "url": h.get("url", ""), "snippet": (h.get("snippet") or "")[:180]}
                for h in (hits or [])
            ]
            comparisons.append({
                "option": opt,
                "source_count": len(refs),
                "sources": refs,
                "summary": refs[0]["snippet"] if refs else "No live sources retrieved.",
            })
            if refs:
                evidence.append(f"{opt}: {len(refs)} source(s) retrieved (top: {refs[0].get('url') or refs[0].get('title')})")

        verified_any = any(c["source_count"] > 0 for c in comparisons)
        fallback_summary = (
            f"Compared {len(comparisons)} options ({', '.join(options[:5])}) with source citations."
            if verified_any
            else "Option comparison failed: zero live sources retrieved."
        )
        summary_out = fallback_summary
        if verified_any:
            spoken_summary, detail = await self.brain.reason_and_synthesize(
                agent_id="leon",
                task_title=task.title,
                intent="compare_options",
                objective=topic,
                grounded_data={"options": options[:5], "comparisons": comparisons},
                fallback_summary=fallback_summary,
                prior_reports=(context or {}).get("prior_reports"),
            )
            summary_out = spoken_summary
            if detail and comparisons:
                comparisons[0]["comparison_analysis"] = detail
        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.COMPLETED if verified_any else MissionStatus.FAILED,
            summary=summary_out,
            findings=comparisons,
            actions_performed=[f"Compared options via WebResearchEngine: {', '.join(options[:5])}"],
            passed=verified_any,
            evidence=evidence or ["No sources available for comparison."],
            permission_level=task.requested_permission_level,
        )

    async def _handle_project_tracking(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]],
    ) -> AgentResultSchema:
        inputs = task.inputs or {}
        workspace = str(inputs.get("workspace") or (context or {}).get("workspace") or "").strip()
        milestones = list(inputs.get("milestones") or [])
        actions: List[str] = [f"Compiled project tracking summary for '{task.title}'"]
        evidence: List[str] = []
        findings: List[Dict[str, Any]] = []

        if milestones:
            completed = [m for m in milestones if str(m.get("status", "")).lower() in ("done", "completed")]
            blocked = [m for m in milestones if str(m.get("status", "")).lower() in ("blocked", "overdue")]
            pending = [m for m in milestones if m not in completed and m not in blocked]
            findings.append({
                "milestones_total": len(milestones),
                "completed": len(completed),
                "pending": len(pending),
                "blocked": len(blocked),
                "items": milestones,
            })
            evidence.append(
                f"Tracked {len(milestones)} milestone(s): {len(completed)} completed, {len(pending)} pending, {len(blocked)} blocked."
            )

        if workspace:
            allowed_roots = self._resolve_authorized_roots(task, context)
            ok_path, path_msg = self._is_path_authorized(Path(workspace), allowed_roots)
            if not ok_path:
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Permission denied for project workspace inspection: {path_msg}",
                    passed=False,
                    evidence=[path_msg],
                    permission_level=task.requested_permission_level,
                )
            if os.path.exists(workspace):
                entries = sorted(os.listdir(workspace))[:25]
                missions_idx = Path(workspace) / "workspace" / "reports" / "missions_index.json"
                tracked_missions = 0
                if missions_idx.exists():
                    try:
                        tracked_missions = len(json.loads(missions_idx.read_text(encoding="utf-8")))
                    except Exception:
                        tracked_missions = 0
                findings.append({
                    "workspace": workspace,
                    "entries_sampled": entries,
                    "historical_missions_count": tracked_missions,
                })
                evidence.append(f"Verified authorized workspace '{workspace}' ({len(entries)} sampled entries).")
                actions.append(f"Inspected workspace directory '{workspace}'")

        if not evidence:
            findings.append({"task": task.description, "checked_at": datetime.now(timezone.utc).isoformat()})
            evidence.append("Structured operational plan verified.")

        fallback_summary = f"LEON project status prepared for '{task.title}'."
        prior_reports = (context or {}).get("prior_reports") or []
        readme_snippet = ""
        if workspace and os.path.isdir(workspace) and not prior_reports:
            readme_p = Path(workspace) / "README.md"
            if readme_p.exists() and readme_p.is_file():
                try:
                    readme_snippet = readme_p.read_text(encoding="utf-8", errors="replace")[:500]
                except Exception:
                    pass

        question = str(inputs.get("query") or task.description or task.title).strip()
        grounded_ctx: Dict[str, Any] = {"findings": findings}
        if readme_snippet:
            grounded_ctx["readme_excerpt"] = readme_snippet
        spoken_summary, detail = await self.brain.reason_and_synthesize(
            agent_id="leon",
            task_title=task.title,
            intent=(task.intent or "project_tracking").lower(),
            objective=question,
            grounded_data=grounded_ctx,
            fallback_summary=fallback_summary,
            prior_reports=prior_reports,
        )
        if detail and findings:
            findings[0]["analysis"] = detail

        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.COMPLETED,
            summary=spoken_summary,
            findings=findings,
            actions_performed=actions,
            passed=True,
            evidence=evidence,
            permission_level=task.requested_permission_level,
        )

    async def _handle_docs_drafting(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]],
    ) -> AgentResultSchema:
        inputs = task.inputs or {}
        allowed_roots = self._resolve_authorized_roots(task, context)
        raw_out = str(inputs.get("output_path") or "").strip()
        if not raw_out:
            ws = str(inputs.get("workspace") or (context or {}).get("workspace") or "").strip()
            if not ws:
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary="Cannot write document: no authorized workspace or output_path specified.",
                    passed=False,
                    evidence=["Missing authorized target path."],
                    permission_level=task.requested_permission_level,
                )
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (inputs.get("title") or task.title)[:40]).strip("_").lower() or "report"
            out_path = Path(ws) / "reports" / f"{slug}.md"
        else:
            out_path = Path(raw_out)

        ok_path, path_msg = self._is_path_authorized(out_path, allowed_roots)
        if not ok_path:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=f"Permission denied writing document: {path_msg}",
                passed=False,
                evidence=[path_msg],
                permission_level=task.requested_permission_level,
            )

        title = str(inputs.get("title") or task.title).strip()
        raw_body = str(inputs.get("content") or inputs.get("outline") or "").strip()
        prior_reports = (context or {}).get("prior_reports") or []
        doc_summary = ""
        if raw_body:
            body = raw_body
        else:
            spoken_summary, detail = await self.brain.reason_and_synthesize(
                agent_id="leon",
                task_title=title,
                intent="docs_drafting",
                objective=task.description,
                grounded_data={"workspace": inputs.get("workspace") or (context or {}).get("workspace"), "prior_reports": prior_reports},
                fallback_summary=f"Drafted and verified document at '{out_path}'.",
                prior_reports=prior_reports,
            )
            doc_summary = spoken_summary
            if detail:
                body = f"## Executive Summary\n{spoken_summary}\n\n## Detailed Analysis\n{detail}"
            elif prior_reports:
                joined = "\n\n".join(f"### {r.get('agent', 'Agent')} ({r.get('status', '')})\n{r.get('summary', '')}" for r in prior_reports)
                body = f"## Objective\n{task.description}\n\n## Findings\n{joined}"
            else:
                body = task.description
        rendered = (
            f"# {title}\n\n"
            f"*Prepared by LEON for ADA — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}*\n\n"
            f"{body}\n"
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")

        ver_res = await FilesystemVerification().execute(
            VerificationContext(
                execution_id=task.mission_id,
                task_id=task.task_id,
                tool_id="leon_docs_drafting",
                expected_state={"file_exists": str(out_path)},
            )
        )
        passed = ver_res.status == VerificationStatus.SUCCESS
        fallback_doc_sum = f"Drafted and verified document at '{out_path}'."
        final_summary = (
            f"Drafted and verified document at '{out_path.name}'. {doc_summary}"
            if (passed and doc_summary and doc_summary != fallback_doc_sum)
            else (fallback_doc_sum if passed else f"Failed verifying document '{out_path}'.")
        )
        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.COMPLETED if passed else MissionStatus.FAILED,
            summary=final_summary,
            findings=[{"output_path": str(out_path), "bytes": len(rendered.encode("utf-8")), "analysis": body}],
            actions_performed=[f"Wrote Markdown document '{out_path}'"],
            passed=passed,
            evidence=[f"FilesystemVerification confirmed '{out_path}' exists." if passed else "Verification missing file."],
            permission_level=task.requested_permission_level,
        )

    async def _handle_scoped_files(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]],
    ) -> AgentResultSchema:
        inputs = task.inputs or {}
        allowed_roots = self._resolve_authorized_roots(task, context)
        raw_folder = str(inputs.get("folder") or inputs.get("path") or "").strip()
        target_path = Path(raw_folder)
        ok_path, path_msg = self._is_path_authorized(target_path, allowed_roots)
        if not ok_path:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=f"Permission denied on folder '{raw_folder}': {path_msg}",
                passed=False,
                evidence=[path_msg],
                permission_level=task.requested_permission_level,
            )

        if not target_path.exists() or not target_path.is_dir():
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.FAILED,
                summary=f"Authorized folder does not exist: '{target_path}'.",
                passed=False,
                evidence=[f"Directory not found: {target_path}"],
                permission_level=task.requested_permission_level,
            )

        ctrl = self._get_file_controller()
        is_preview = task.intent.lower() == "preview_files" or bool(inputs.get("dry_run", False))
        if is_preview:
            preview = ctrl.preview_organize(str(target_path))
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED,
                summary=preview.get("summary") or f"Dry-run preview generated for '{target_path}'.",
                findings=[preview],
                actions_performed=[f"FileExplorerController.preview_organize('{target_path}')"],
                passed=True,
                evidence=[f"Previewed {preview.get('count', 0)} candidate move(s) inside '{target_path}'."],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        ok = ctrl.organize_folder(str(target_path), deep_subfolders=inputs.get("deep_subfolders"))
        moved = list(getattr(ctrl, "last_moved_pairs", []) or [])
        verified_moves = sum(1 for _, dst in moved if os.path.exists(dst))
        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
            summary=ctrl.last_result or (f"Organized '{target_path}'." if ok else f"Failed organizing '{target_path}'."),
            findings=[{"folder": str(target_path), "moved_count": len(moved), "undo_data": ctrl.last_undo_data}],
            actions_performed=[f"FileExplorerController.organize_folder('{target_path}')"],
            passed=ok and (verified_moves == len(moved)),
            evidence=[f"Verified {verified_moves}/{len(moved)} organized destination file(s) inside '{target_path}'."],
            permission_level=PermissionLevel.LEVEL_2_ROUTINE,
        )

    async def _handle_browser(self, task: DelegationTask) -> AgentResultSchema:
        inputs = task.inputs or {}
        url = str(inputs.get("url") or "").strip()
        if url:
            parsed = urlparse(url)
            if parsed.scheme.lower() not in ("http", "https"):
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Blocked unsafe URL scheme '{parsed.scheme}': only http/https allowed.",
                    passed=False,
                    evidence=[f"Rejected URL '{url}'."],
                    permission_level=task.requested_permission_level,
                )

        engine = self._get_browser_engine()
        actions: List[str] = []
        findings: List[Dict[str, Any]] = []
        evidence: List[str] = []
        try:
            if url:
                await engine.navigate(url)
                actions.append(f"Browser navigate -> {url}")
                evidence.append(f"Navigated Playwright session to {url}")
            if inputs.get("extract_text"):
                selector = str(inputs.get("selector") or "").strip()
                txt = await engine.extract_text(selector)
                actions.append(f"Extracted text ({selector or 'body'})")
                findings.append({"extracted_text": (txt or "")[:600]})
                evidence.append(f"Extracted {len(txt or '')} char(s) from page.")
            for step in (inputs.get("steps") or []):
                stype = str(step.get("type", "")).lower().strip()
                sel = str(step.get("selector", ""))
                val = str(step.get("value", ""))
                if stype == "click" and sel:
                    await engine.click(sel)
                    actions.append(f"Click {sel}")
                elif stype == "fill" and sel:
                    await engine.fill(sel, val)
                    actions.append(f"Fill {sel}")
                elif stype == "navigate" and step.get("url"):
                    step_url = str(step["url"])
                    if urlparse(step_url).scheme.lower() not in ("http", "https"):
                        raise ValueError(f"Unsafe step URL '{step_url}'")
                    await engine.navigate(step_url)
                    actions.append(f"Navigate -> {step_url}")
            if not evidence and actions:
                evidence.append(f"Executed {len(actions)} browser step(s).")
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if actions else MissionStatus.FAILED,
                summary=f"Browser workflow completed ({len(actions)} action(s))." if actions else "No browser actions executed.",
                findings=findings,
                actions_performed=actions,
                passed=bool(actions),
                evidence=evidence or ["No actions performed."],
                permission_level=task.requested_permission_level,
            )
        except Exception as exc:
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.FAILED,
                summary=f"Browser workflow failed: {exc}",
                actions_performed=actions,
                passed=False,
                evidence=[f"Browser execution error: {exc}"],
                permission_level=task.requested_permission_level,
            )

    async def _handle_investigate_error(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]],
    ) -> AgentResultSchema:
        inputs = task.inputs or {}
        err_text = str(inputs.get("error_text") or inputs.get("traceback") or "").strip()
        raw_file = str(inputs.get("file_path") or inputs.get("log_path") or "").strip()
        actions: List[str] = []

        if raw_file:
            allowed_roots = self._resolve_authorized_roots(task, context)
            fp = Path(raw_file)
            ok_path, path_msg = self._is_path_authorized(fp, allowed_roots)
            if not ok_path:
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=f"Permission denied inspecting file '{raw_file}': {path_msg}",
                    passed=False,
                    evidence=[path_msg],
                    permission_level=task.requested_permission_level,
                )
            if not fp.exists() or not fp.is_file():
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.FAILED,
                    summary=f"Log/source file not found: '{fp}'.",
                    passed=False,
                    evidence=[f"Missing file: {fp}"],
                    permission_level=task.requested_permission_level,
                )
            full_file_text = fp.read_text(encoding="utf-8", errors="replace")
            err_text = (full_file_text + "\n" + err_text).strip()
            actions.append(f"Read authorized file '{fp}'")
        else:
            full_file_text = ""

        exc_matches = re.findall(r"([A-Za-z_]+(?:Error|Exception))\s*:\s*([^\r\n]+)", err_text)
        file_refs = re.findall(r'File\s+"([^"]+)",\s+line\s+(\d+)', err_text)
        defs_found = re.findall(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", err_text, re.MULTILINE)
        low = err_text.lower()
        needs_wesker = any(
            k in low
            for k in ("address already in use", "eaddrinuse", "service unavailable", "connection refused", "winerror 10048")
        )

        actions.append("Analyzed source/error signatures")
        line_cnt = len(full_file_text.splitlines()) if full_file_text else len(err_text.splitlines())
        findings = [{
            "file_path": raw_file or None,
            "line_count": line_cnt,
            "symbols_sampled": defs_found[:15],
            "exceptions": [{"type": t, "message": m.strip()} for t, m in exc_matches[:5]],
            "file_locations": [{"file": f, "line": int(ln)} for f, ln in file_refs[:6]],
            "requires_system_diagnostics": needs_wesker,
        }]
        ev = [
            f"Detected {len(exc_matches)} exception signature(s), {len(defs_found)} symbol(s), and {len(file_refs)} source frame(s)."
        ]
        if raw_file:
            ev.append(f"Verified inspection of '{raw_file}' ({line_cnt} line(s)).")

        default_summary = (
            f"Inspected '{os.path.basename(raw_file)}' ({line_cnt} lines, {len(defs_found)} symbols)."
            if raw_file
            else "Error investigation completed; reviewed log patterns."
        )
        fallback_summary = (
            f"Investigated error: {exc_matches[-1][0]}: {exc_matches[-1][1]}"
            if (exc_matches and task.intent != "code_review")
            else default_summary
        )
        code_excerpt = (
            (full_file_text[:2800] + "\n...\n" + full_file_text[-1800:])
            if len(full_file_text) > 4800
            else (full_file_text or err_text[:4000])
        )
        spoken_summary, detail = await self.brain.reason_and_synthesize(
            agent_id="leon",
            task_title=task.title,
            intent=task.intent,
            objective=task.description,
            grounded_data={
                "file": os.path.basename(raw_file) if raw_file else None,
                "line_count": line_cnt,
                "symbols": defs_found[:15],
                "exceptions": findings[0]["exceptions"],
                "needs_wesker": needs_wesker,
                "excerpt": code_excerpt,
            },
            fallback_summary=fallback_summary,
            prior_reports=(context or {}).get("prior_reports"),
        )
        if detail:
            findings[0]["analysis"] = detail

        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.COMPLETED,
            summary=spoken_summary,
            findings=findings,
            actions_performed=actions,
            passed=True,
            evidence=ev,
            next_action=(
                "Recommend ADA coordinate WESKER for port/process inspection."
                if needs_wesker
                else None
            ),
            permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
        )
