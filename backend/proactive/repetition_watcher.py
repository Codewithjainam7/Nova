"""
ADA Mark VII — Proactive Repetitive Task Watcher & Co-Pilot Runner.
Detects when the user repeats form filling or multi-tab research cycles,
prompts non-intrusively via the Dynamic Island, and executes Playwright batch forms
or structured web research only after explicit user approval.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional

from backend.core.logger import app_logger


@dataclass
class ObservedActionEvent:
    timestamp: float
    kind: str  # "window_switch" | "form_fill" | "research_query" | "clipboard_paste" | "browser_nav"
    app: str
    title: str
    url: str = ""
    target: str = ""
    detail: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RepetitionSuggestion:
    suggestion_id: str
    pattern_type: str  # "form_autofill" | "batch_research" | "workflow_macro"
    title: str
    message: str
    app: str
    url: str = ""
    sample_targets: List[str] = field(default_factory=list)
    events_count: int = 0
    created_at: float = field(default_factory=time.time)
    status: str = "pending"  # pending | approved | dismissed | completed | failed
    result_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class RepetitionWatcher:
    """
    Watches sanitized user interaction traces to spot repetitive patterns
    (e.g., repeated form entry / source-to-form toggling or repeated topic lookups).
    """

    def __init__(
        self,
        window_seconds: float = 180.0,
        min_repetitions: int = 3,
        cooldown_seconds: float = 120.0,
    ):
        self.window_seconds = window_seconds
        self.min_repetitions = min_repetitions
        self.cooldown_seconds = cooldown_seconds
        self._events: Deque[ObservedActionEvent] = deque(maxlen=120)
        self._suggestions: Dict[str, RepetitionSuggestion] = {}
        self._last_prompted_by_signature: Dict[str, float] = {}
        self.enabled: bool = True

    @staticmethod
    def _normalize_title(title: str) -> str:
        t = re.sub(r"[\d\[\]\(\)#]+", "", (title or "").lower())
        t = re.sub(r"\s+", " ", t).strip()
        return t[:80]

    def record_event(
        self,
        kind: str,
        app: str,
        title: str,
        url: str = "",
        target: str = "",
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
        timestamp: Optional[float] = None,
    ) -> Optional[RepetitionSuggestion]:
        if not self.enabled:
            return None

        now = float(timestamp if timestamp is not None else time.time())
        ev = ObservedActionEvent(
            timestamp=now,
            kind=kind,
            app=(app or "").lower().strip(),
            title=(title or "").strip(),
            url=(url or "").strip(),
            target=(target or "").strip(),
            detail=(detail or "").strip(),
            metadata=dict(metadata or {}),
        )
        self._events.append(ev)

        recent = [e for e in self._events if (now - e.timestamp) <= self.window_seconds]
        if len(recent) < self.min_repetitions:
            return None

        # 1. Explicit repetitive form fill or source-to-form ping-pong detection
        form_events = [
            e for e in recent
            if e.kind in ("form_fill", "clipboard_paste")
            or any(k in e.title.lower() for k in ("form", "sheet", "application", "survey", "entry", "portal"))
        ]
        if len(form_events) >= self.min_repetitions:
            sig = f"form:{form_events[-1].app}:{self._normalize_title(form_events[-1].title)}"
            return self._maybe_emit_suggestion(
                signature=sig,
                pattern_type="form_autofill",
                title="Repetitive Form Entry Detected",
                message=f"You've repeated similar form actions in {form_events[-1].title or form_events[-1].app} {len(form_events)} times. Want ADA to auto-fill the remaining entries via Playwright?",
                app=form_events[-1].app,
                url=form_events[-1].url,
                sample_targets=[e.target or e.detail or e.title for e in form_events[-4:]],
                events_count=len(form_events),
                now=now,
            )

        # 2. Alternating two-window cycle (e.g. Excel/Notepad -> Browser Form -> Excel/Notepad -> Browser Form)
        if len(recent) >= (self.min_repetitions * 2):
            tail = recent[-(self.min_repetitions * 2):]
            sigs = [f"{e.app}:{self._normalize_title(e.title)}" for e in tail]
            if len(set(sigs)) == 2 and all(sigs[i] == sigs[i % 2] for i in range(len(sigs))):
                sig = f"alt:{'|'.join(sorted(set(sigs)))}"
                return self._maybe_emit_suggestion(
                    signature=sig,
                    pattern_type="workflow_macro",
                    title="Repetitive Cross-Window Task",
                    message=f"Looks like you're repeating a copy/entry loop between {tail[0].app} and {tail[1].app}. Want ADA to automate the rest or turn it into a reusable workflow?",
                    app=tail[-1].app,
                    url=tail[-1].url,
                    sample_targets=[e.title for e in tail[-2:]],
                    events_count=self.min_repetitions,
                    now=now,
                )

        # 3. Batch research pattern
        research_events = [e for e in recent if e.kind in ("research_query", "browser_nav")]
        if len(research_events) >= self.min_repetitions:
            sig = f"research:{research_events[-1].app}"
            return self._maybe_emit_suggestion(
                signature=sig,
                pattern_type="batch_research",
                title="Multi-Item Research Pattern",
                message=f"You've run {len(research_events)} similar research steps in a row. Want ADA to complete and summarize the remaining topics in the background?",
                app=research_events[-1].app or "browser",
                url=research_events[-1].url,
                sample_targets=[e.detail or e.title for e in research_events[-4:]],
                events_count=len(research_events),
                now=now,
            )

        return None

    def _maybe_emit_suggestion(
        self,
        signature: str,
        pattern_type: str,
        title: str,
        message: str,
        app: str,
        url: str,
        sample_targets: List[str],
        events_count: int,
        now: float,
    ) -> Optional[RepetitionSuggestion]:
        last_t = self._last_prompted_by_signature.get(signature, 0.0)
        if (now - last_t) < self.cooldown_seconds:
            return None

        self._last_prompted_by_signature[signature] = now
        sug = RepetitionSuggestion(
            suggestion_id=f"sug_{uuid.uuid4().hex[:8]}",
            pattern_type=pattern_type,
            title=title,
            message=message,
            app=app,
            url=url,
            sample_targets=[t for t in sample_targets if t],
            events_count=events_count,
            created_at=now,
        )
        self._suggestions[sug.suggestion_id] = sug
        self._schedule_broadcast(sug)
        return sug

    def _schedule_broadcast(self, sug: RepetitionSuggestion):
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._broadcast_suggestion(sug))
        except RuntimeError:
            pass

    async def _broadcast_suggestion(self, sug: RepetitionSuggestion):
        try:
            from backend.main import events_ws_manager
            payload = {"type": "REPETITIVE_TASK_DETECTED", "payload": sug.to_dict()}
            await events_ws_manager.broadcast(json.dumps(payload))
        except Exception:
            pass

    def list_suggestions(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        items = list(self._suggestions.values())
        if status:
            items = [s for s in items if s.status == status]
        items.sort(key=lambda s: s.created_at, reverse=True)
        return [s.to_dict() for s in items]

    def dismiss_suggestion(self, suggestion_id: str) -> bool:
        sug = self._suggestions.get(suggestion_id)
        if not sug:
            return False
        sug.status = "dismissed"
        return True

    async def accept_suggestion(
        self,
        suggestion_id: str,
        form_rows: Optional[List[Dict[str, Any]]] = None,
        research_topics: Optional[List[str]] = None,
        playwright_runner: Optional[Callable[..., Any]] = None,
        research_runner: Optional[Callable[..., Any]] = None,
    ) -> Dict[str, Any]:
        """Executes the repetitive form autofill or batch research job ONLY after explicit approval."""
        sug = self._suggestions.get(suggestion_id)
        if not sug:
            return {"status": "ERROR", "message": f"Suggestion '{suggestion_id}' not found."}

        sug.status = "approved"
        try:
            if sug.pattern_type == "form_autofill" and form_rows:
                filled = 0
                if playwright_runner:
                    res = await playwright_runner(url=sug.url, rows=form_rows)
                    filled = int(res.get("filled", len(form_rows))) if isinstance(res, dict) else len(form_rows)
                else:
                    from backend.browser.playwright_adapter import PlaywrightAdapter
                    adapter = PlaywrightAdapter()
                    await adapter.ensure_browser()
                    if sug.url:
                        await adapter.navigate(sug.url)
                    for row in form_rows:
                        for selector, val in row.items():
                            await adapter.fill(selector, str(val))
                        filled += 1
                sug.status = "completed"
                sug.result_summary = f"Auto-filled {filled} form row(s) cleanly."
                return {"status": "COMPLETED", "suggestion": sug.to_dict(), "filled": filled}

            if sug.pattern_type == "batch_research":
                topics = research_topics or sug.sample_targets or [sug.title]
                if research_runner:
                    res = await research_runner(topics)
                    sug.status = "completed"
                    sug.result_summary = f"Completed research on {len(topics)} item(s)."
                    return {"status": "COMPLETED", "suggestion": sug.to_dict(), "research": res}
                from backend.search.core import WebResearchEngine
                engine = WebResearchEngine()
                findings = []
                for t in topics[:5]:
                    r = await engine.search(str(t))
                    findings.append({"topic": t, "result": r})
                sug.status = "completed"
                sug.result_summary = f"Completed background research for {len(findings)} topic(s)."
                return {"status": "COMPLETED", "suggestion": sug.to_dict(), "findings": findings}

            # Fallback: offer to launch Macro Recorder or acknowledge workflow automation
            sug.status = "completed"
            sug.result_summary = f"Automation approved for '{sug.title}'."
            return {"status": "COMPLETED", "suggestion": sug.to_dict()}
        except Exception as e:
            sug.status = "failed"
            sug.result_summary = str(e)
            app_logger.error(f"[RepetitionWatcher] Execution error for {suggestion_id}: {e}")
            return {"status": "FAILED", "message": str(e), "suggestion": sug.to_dict()}


repetition_watcher = RepetitionWatcher()
