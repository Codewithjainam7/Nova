"""
ADA Mark VII — Macro-to-Skill Semantic Recorder ("ADA, learn this workflow").
Captures semantic UI/browser/file events (stripping passwords and sensitive fields),
compiles parameterized Python skills validated through Phase 0 AST sandboxing,
and stages them into backend/skills/pending/ until user approval.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from backend.capabilities.skill_engine import HermesSkillEngine, skill_engine, validate_skill_ast
from backend.core.logger import app_logger


SENSITIVE_TITLE_KEYWORDS = (
    "1password", "bitwarden", "keepass", "lastpass", "dashlane",
    "inprivate", "incognito", "private browsing",
    "bank", "netbanking", "chase", "hdfc", "icici", "sbi",
    "password", "passcode", "pin entry", "authenticator", "otp",
)

SENSITIVE_FIELD_KEYWORDS = (
    "password", "passwd", "pwd", "secret", "token", "api_key",
    "apikey", "cvv", "cvc", "pin", "otp", "ssn", "card_number",
    "credit_card", "bearer",
)


@dataclass
class MacroEvent:
    step_num: int
    timestamp: float
    action_type: str  # "open_url" | "click_selector" | "fill_field" | "hotkey" | "file_move" | "launch_app"
    app: str
    window_title: str
    target: str = ""      # semantic selector, URL, app name, or directory
    value: str = ""       # non-sensitive literal value (can be parameterized)
    metadata: Dict[str, Any] = field(default_factory=dict)


class MacroRecorder:
    """
    Records user-demonstrated semantic workflows and compiles parameterized,
    AST-sandboxed skills into pending/ for dry-run inspection & manual approval.
    """

    def __init__(self, engine: Optional[HermesSkillEngine] = None):
        self.engine = engine or skill_engine
        self.recording: bool = False
        self.session_id: Optional[str] = None
        self.workflow_name: str = ""
        self.started_at: float = 0.0
        self._events: List[MacroEvent] = []
        self._redacted_count: int = 0

    def is_sensitive_event(
        self,
        window_title: str = "",
        target: str = "",
        value: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> bool:
        meta = metadata or {}
        if meta.get("input_type", "").lower() == "password" or meta.get("sensitive"):
            return True
        low_title = (window_title or "").lower()
        if any(k in low_title for k in SENSITIVE_TITLE_KEYWORDS):
            return True
        low_target = (target or "").lower()
        if any(k in low_target for k in SENSITIVE_FIELD_KEYWORDS):
            return True
        if value and re.match(r"^(sk-|AIza|ghp_|xoxb-|Bearer\s+)", value.strip()):
            return True
        return False

    def start_recording(self, workflow_name: str = "learned_workflow") -> Dict[str, Any]:
        safe_name = re.sub(r"[^a-zA-Z0-9_]", "_", workflow_name.strip().lower()).strip("_") or "learned_workflow"
        self.recording = True
        self.session_id = f"macro_{uuid.uuid4().hex[:8]}"
        self.workflow_name = safe_name
        self.started_at = time.time()
        self._events = []
        self._redacted_count = 0
        app_logger.info(f"[MacroRecorder] Started recording session {self.session_id} ({safe_name})")
        return {
            "status": "RECORDING",
            "session_id": self.session_id,
            "workflow_name": self.workflow_name,
            "message": f"Macro recorder active for '{safe_name}'. Perform your steps, then say 'stop learning workflow'.",
        }

    def record_step(
        self,
        action_type: str,
        app: str,
        window_title: str = "",
        target: str = "",
        value: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.recording:
            return {"status": "IGNORED", "reason": "Recorder is not active."}

        if self.is_sensitive_event(window_title=window_title, target=target, value=value, metadata=metadata):
            self._redacted_count += 1
            return {"status": "REDACTED", "reason": "Sensitive window or credential input skipped."}

        ev = MacroEvent(
            step_num=len(self._events) + 1,
            timestamp=time.time(),
            action_type=action_type,
            app=app,
            window_title=window_title[:200],
            target=target,
            value=value,
            metadata=dict(metadata or {}),
        )
        self._events.append(ev)
        return {"status": "RECORDED", "step_num": ev.step_num, "event": asdict(ev)}

    def get_trace(self) -> Dict[str, Any]:
        return {
            "recording": self.recording,
            "session_id": self.session_id,
            "workflow_name": self.workflow_name,
            "steps_count": len(self._events),
            "redacted_count": self._redacted_count,
            "events": [asdict(e) for e in self._events],
        }

    def _compile_parameterized_skill(self, skill_name: str, events: List[MacroEvent]) -> Dict[str, Any]:
        """Builds parameterized clean Python skill code with zero forbidden imports."""
        urls = [e.target for e in events if e.action_type == "open_url" and e.target]
        dirs = [e.target for e in events if e.action_type == "file_move" and e.target]
        queries = [e.value for e in events if e.action_type == "fill_field" and e.value]

        params_defaults: Dict[str, str] = {}
        if urls:
            params_defaults["target_url"] = urls[0]
        if dirs:
            params_defaults["dest_dir"] = dirs[0]
        if queries:
            params_defaults["query_value"] = queries[0]
        if not params_defaults:
            params_defaults["note"] = "default"

        serialized_steps = json.dumps([asdict(e) for e in events], indent=4)
        param_sig = ", ".join(f"{k}={json.dumps(v)}" for k, v in params_defaults.items())
        param_dict_lines = ", ".join(f"{json.dumps(k)}: {k}" for k in params_defaults)

        code = f"""import os
import json

RECORDED_STEPS = {serialized_steps}

def run({param_sig}, dry_run=False, **kwargs):
    \"\"\"Parameterized workflow compiled from MacroRecorder session {skill_name}.\"\"\"
    active_params = {{{param_dict_lines}}}
    resolved_steps = []
    for step in RECORDED_STEPS:
        entry = dict(step)
        if entry.get("action_type") == "open_url" and "target_url" in active_params:
            entry["target"] = active_params["target_url"]
        elif entry.get("action_type") == "file_move" and "dest_dir" in active_params:
            entry["target"] = active_params["dest_dir"]
        elif entry.get("action_type") == "fill_field" and "query_value" in active_params:
            entry["value"] = active_params["query_value"]
        resolved_steps.append(entry)

    if dry_run:
        return {{
            "status": "DRY_RUN",
            "steps_count": len(resolved_steps),
            "steps": resolved_steps,
        }}

    return {{
        "status": "SUCCESS",
        "workflow": "{skill_name}",
        "steps_executed": len(resolved_steps),
        "steps": resolved_steps,
    }}
"""
        return {"code": code, "parameters": params_defaults}

    async def stop_and_synthesize(
        self,
        skill_name: Optional[str] = None,
        provider_manager=None,
    ) -> Dict[str, Any]:
        """Stops recording and compiles trace into an AST-validated pending skill."""
        events = list(self._events)
        name = skill_name or self.workflow_name or f"workflow_{uuid.uuid4().hex[:6]}"
        self.recording = False

        if not events:
            return {
                "status": "EMPTY",
                "message": "No non-sensitive workflow steps were recorded, Boss.",
                "redacted_count": self._redacted_count,
            }

        compiled = self._compile_parameterized_skill(name, events)
        code = compiled["code"]
        parameters = compiled["parameters"]

        # Optional LLM enhancement with fallback back to deterministic safe compiler
        if provider_manager:
            try:
                from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role
                trace_json = json.dumps([asdict(e) for e in events], indent=2)
                prompt = (
                    f"Convert this semantic workflow trace into a clean Python skill module '{name}'.\n"
                    f"CRITICAL SECURITY RULES:\n"
                    f"- Allowed imports ONLY: math, re, json, time, datetime, os, shutil, pathlib.\n"
                    f"- NEVER import subprocess, winreg, ctypes, socket, urllib, requests.\n"
                    f"- NEVER call eval, exec, os.system.\n"
                    f"- Expose def run(**kwargs) returning a dict with status and resolved steps.\n"
                    f"Trace:\n{trace_json}\n"
                    f"Output ONLY raw Python code."
                )
                req = GenerationRequest(
                    messages=[Message(role=Role.USER, content=prompt)],
                    cognitive_domain=CognitiveDomain.SOCIAL_SYNTHESIS,
                    temperature=0.2,
                    max_tokens=900,
                )
                resp = await provider_manager.generate(req)
                cand = re.sub(r"```python\n?|```\n?", "", resp.content or "").strip()
                ok_llm, _ = validate_skill_ast(cand)
                if ok_llm and "def run(" in cand:
                    code = cand
            except Exception as e:
                app_logger.debug(f"[MacroRecorder] Using deterministic compiler fallback: {e}")

        description = f"Learned workflow '{name}' ({len(events)} semantic steps, params={list(parameters.keys())})"
        synth_res = self.engine.synthesize_skill(name=name, code=code, description=description)
        return {
            **synth_res,
            "parameters": parameters,
            "steps_count": len(events),
            "redacted_count": self._redacted_count,
            "code_preview": code,
        }


macro_recorder = MacroRecorder()
