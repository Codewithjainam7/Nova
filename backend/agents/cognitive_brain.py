"""Cognitive LLM reasoning layer for NOVA's Three-Agent system (ADA, LEON, WESKER).

Bridges each agent's immutable PersonaProfile with `AIProviderManager` while enforcing:
1. Strict evidence grounding (synthesize only verified tool outputs/findings, never invent data).
2. Security & policy subordination (never override permission, ambiguity, or approval gates).
3. Clean offline/test resilience (fast timeout, pre-flight provider check, deterministic fallback).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.agents.personas import (
    ADA_PERSONA,
    DIMITRESCU_PERSONA,
    LEON_PERSONA,
    WESKER_PERSONA,
    PersonaProfile,
)
from backend.core.di import di_container
from backend.core.logger import app_logger
from backend.providers.schema import GenerationRequest, Message, ProviderType, Role


_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")
_SPEECH_CLEAN_RE = re.compile(r"[*#`~]+")

# Strictly allowlisted intents per specialist so LLM planning can never invent arbitrary tools
ALLOWED_PLAN_INTENTS: Dict[str, Dict[str, str]] = {
    "wesker": {
        "system_diagnostics": "windows_readonly",
        "port_audit": "windows_readonly",
        "process_audit": "windows_readonly",
        "dev_env_audit": "windows_readonly",
        "service_audit": "windows_readonly",
        "startup_audit": "security_audit",
        "secret_scan": "security_audit",
        "read_logs": "windows_readonly",
        "run_command": "windows_readonly",
        "restart_nova_service": "windows_service_allowlist",
        "security_advisory": "security_audit",
        "laptop_activity_audit": "security_audit",
    },
    "leon": {
        "research": "research",
        "compare_options": "research",
        "project_tracking": "project_tracking",
        "docs_drafting": "docs_drafting",
        "organize_files": "files_scoped",
        "preview_files": "files_scoped",
        "browser_workflow": "browser",
        "investigate_error": "project_tracking",
        "code_review": "project_tracking",
        "qa_analysis": "project_tracking",
    },
    "dimitrescu": {
        "skydive_observe": "gui_observe",
        "skydive_gui_action": "gui_control",
        "install_software": "software_install",
        "blender_script": "software_automation",
        "run_practical": "software_automation",
    },
}


def _strip_for_speech(text: str) -> str:
    """Make LLM prose clean for TTS/RVC voice output while keeping punctuation."""
    cleaned = (text or "").replace("\u202f", " ").replace("\u00a0", " ")
    cleaned = _SPEECH_CLEAN_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _parse_spoken_and_analysis(raw: str) -> Tuple[str, str]:
    """Extract spoken summary and detailed analysis from either JSON or SPOKEN/ANALYSIS sections."""
    if not raw or not raw.strip():
        return "", ""

    parsed = _parse_json_object(raw)
    if parsed and (parsed.get("spoken_summary") or parsed.get("detailed_analysis")):
        spoken = _strip_for_speech(str(parsed.get("spoken_summary") or ""))
        detail = str(parsed.get("detailed_analysis") or "").strip()
        return spoken, detail

    spoken_m = re.search(
        r"(?:^|\n)\s*\*{0,2}SPOKEN\*{0,2}\s*:\s*([\s\S]*?)(?=(?:\n\s*\*{0,2}ANALYSIS\*{0,2}\s*:)|$)",
        raw,
        flags=re.IGNORECASE,
    )
    analysis_m = re.search(
        r"(?:^|\n)\s*\*{0,2}ANALYSIS\*{0,2}\s*:\s*([\s\S]*)$",
        raw,
        flags=re.IGNORECASE,
    )
    if spoken_m:
        spoken = _strip_for_speech(spoken_m.group(1))
        detail = analysis_m.group(1).strip() if analysis_m else ""
        return spoken, detail

    clean_prose = _strip_for_speech(raw)
    sentences = re.split(r"(?<=[.!?])\s+", clean_prose)
    spoken = " ".join(sentences[:3]).strip()
    return spoken, raw.strip()


def _parse_json_object(raw: str) -> Optional[Dict[str, Any]]:
    if not raw or not raw.strip():
        return None
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = _JSON_BLOCK_RE.search(txt)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


def _compact_data(data: Any, max_chars: int = 3800) -> str:
    try:
        serialized = json.dumps(data, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(data)
    if len(serialized) > max_chars:
        return serialized[: max_chars - 32] + "... [truncated for brevity]"
    return serialized


class AgentCognitiveBrain:
    """Shared LLM cognitive helper grounded by each agent's PersonaProfile."""

    def __init__(self, provider_manager: Any = None):
        self._injected_pm = provider_manager

    def _resolve_provider_manager(self) -> Optional[Any]:
        if os.getenv("NOVA_DISABLE_AGENT_LLM", "").strip() in ("1", "true", "yes"):
            return None
        if self._injected_pm is not None:
            return self._injected_pm
        try:
            from backend.providers.core import AIProviderManager

            pm = di_container.resolve(AIProviderManager)
            if pm is None:
                return None
            if not getattr(pm, "_bootstrapped", False):
                pm.bootstrap()
            return pm
        except Exception:
            return None

    async def _has_usable_provider(self, pm: Any) -> bool:
        reg = getattr(pm, "registry", None)
        if reg is None:
            return False

        def _get(pt: ProviderType) -> Any:
            if hasattr(reg, "get_provider"):
                p = reg.get_provider(pt)
                if p is not None:
                    return p
            raw_map = getattr(reg, "_providers", None) or getattr(reg, "providers", None)
            if isinstance(raw_map, dict):
                return raw_map.get(pt)
            return None

        if any(_get(pt) is not None for pt in (ProviderType.GROQ, ProviderType.OPENROUTER, ProviderType.GEMINI, ProviderType.MOCK)):
            return True
        ollama_p = _get(ProviderType.OLLAMA)
        if ollama_p and hasattr(ollama_p, "check_health"):
            try:
                return bool(await asyncio.wait_for(ollama_p.check_health(), timeout=1.0))
            except Exception:
                return False
        return False

    async def _call_llm(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.25,
        max_tokens: int = 1600,
        timeout: float = 7.0,
    ) -> Optional[str]:
        pm = self._resolve_provider_manager()
        if pm is None:
            return None
        if self._injected_pm is None and not await self._has_usable_provider(pm):
            return None

        req = GenerationRequest(
            messages=[
                Message(role=Role.SYSTEM, content=system_prompt),
                Message(role=Role.USER, content=user_prompt),
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            retry_count=1,
        )
        try:
            resp = await asyncio.wait_for(pm.generate(req), timeout=max(14.0, timeout * 2.0))
            content = (getattr(resp, "content", None) or "").strip()
            return content or None
        except Exception as exc:
            app_logger.debug(f"[AgentCognitiveBrain] LLM fallback triggered: {type(exc).__name__}: {exc}")
            return None

    def _persona_for(self, agent_id: str) -> PersonaProfile:
        key = (agent_id or "ada").strip().lower()
        if key == "leon":
            return LEON_PERSONA
        if key == "wesker":
            return WESKER_PERSONA
        if key == "dimitrescu":
            return DIMITRESCU_PERSONA
        return ADA_PERSONA

    async def plan_mission_steps(
        self,
        objective: str,
        workspace: str,
        baseline_steps: List[Dict[str, Any]],
    ) -> Optional[List[Dict[str, Any]]]:
        """Use ADA's brain to decompose complex/ambiguous natural language into structured tasks."""
        sys_prompt = (
            f"{ADA_PERSONA.system_prompt}\n\n"
            "You are planning a Three-Agent mission across ADA -> WESKER (Windows OS, telemetry, ports, "
            "processes, services, dev env, startup/secrets audit, allowlisted commands, security_advisory) "
            "and LEON (research, compare_options, project_tracking, docs_drafting, organize_files, "
            "preview_files, browser_workflow, investigate_error, code_review, qa_analysis) "
            "and DIMITRESCU (skydive_observe, skydive_gui_action, install_software, blender_script, run_practical).\n"
            "Return STRICT JSON ONLY: {\"steps\": [{\"agent\": \"wesker\"|\"leon\"|\"dimitrescu\", \"intent\": \"...\", "
            "\"title\": \"...\", \"depends_on_prev\": bool, \"inputs\": {...}}]}.\n"
            "Rules:\n"
            "- Max 3 steps. Only assign real intents listed above.\n"
            "- For compare_options include concrete `options`: [\"OptA\", \"OptB\"] extracted from prompt.\n"
            "- For restart_nova_service only map `service` to adb_server, nova_backend, or nova_frontend_dev.\n"
            "- For general engineering/why/how/explain questions, assign leon with intent `qa_analysis` (or wesker `security_advisory` if security/OS posture).\n"
            "- Never drop a required specialist agent already present in BASELINE_HEURISTIC_PLAN.\n"
            "- Never invent raw shell commands or bypass safety boundaries."
        )
        user_prompt = (
            f"OBJECTIVE: {objective}\n"
            f"WORKSPACE: {workspace}\n"
            f"BASELINE_HEURISTIC_PLAN: {_compact_data(baseline_steps, 1200)}\n"
            "Produce an improved JSON step list (or match baseline if already optimal)."
        )
        raw = await self._call_llm(sys_prompt, user_prompt, temperature=0.15, max_tokens=1600, timeout=7.0)
        parsed = _parse_json_object(raw or "")
        if not parsed or not isinstance(parsed.get("steps"), list):
            return None

        validated: List[Dict[str, Any]] = []
        for step in parsed["steps"][:3]:
            if not isinstance(step, dict):
                continue
            ag = str(step.get("agent") or "").strip().lower()
            intent = str(step.get("intent") or "").strip().lower()
            if ag not in ALLOWED_PLAN_INTENTS or intent not in ALLOWED_PLAN_INTENTS[ag]:
                continue
            inputs = step.get("inputs") if isinstance(step.get("inputs"), dict) else {}
            validated.append({
                "agent": ag,
                "intent": intent,
                "tool_scope": ALLOWED_PLAN_INTENTS[ag][intent],
                "title": str(step.get("title") or f"{ag.upper()} {intent.replace('_', ' ')}").strip()[:90],
                "depends_on_prev": bool(step.get("depends_on_prev", False)) and len(validated) > 0,
                "inputs": inputs,
            })
        return validated or None

    async def reason_and_synthesize(
        self,
        agent_id: str,
        task_title: str,
        intent: str,
        objective: str,
        grounded_data: Any,
        fallback_summary: str,
        prior_reports: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[str, str]:
        """Produce a grounded, persona-aligned spoken summary + structured technical analysis."""
        persona = self._persona_for(agent_id)
        tone = ", ".join(persona.tone_traits)
        sys_prompt = (
            f"{persona.system_prompt}\n"
            f"Tone traits: {tone}.\n"
            "STRICT GROUNDING RULE: Base every metric, filename, port, process, secret hit, or source ONLY "
            "on GROUNDED_TOOL_DATA and PRIOR_SPECIALIST_REPORTS below. Never fabricate unverified data.\n"
            "APPROVAL HONESTY RULE: If task intent is Level-1 read-only diagnostics (`system_diagnostics`, "
            "`port_audit`, `process_audit`, etc.), NEVER claim approval has been requested or tell the user "
            "to say 'proceed'—state only observed facts and note honestly if a separate configuration tool is needed. "
            "Conversely, if GROUNDED_TOOL_DATA shows `verified: true` or `ALREADY_APPROVED_AND_APPLIED`, the change is ALREADY DONE: state that it has been applied and verified, and NEVER ask for approval again.\n"
            "Format your reply using EXACTLY these two section headers:\n"
            "SPOKEN: <2 to 3 crisp natural spoken sentences in character with exact key findings, plain text only, no markdown or asterisks>\n"
            "ANALYSIS: <2 to 4 concise bullet points with technical insights and concrete next recommendations>"
        )
        prior_block = _compact_data(prior_reports, 1400) if prior_reports else "None"
        user_prompt = (
            f"TASK: {task_title} (intent={intent})\n"
            f"OBJECTIVE: {objective}\n"
            f"PRIOR_SPECIALIST_REPORTS: {prior_block}\n"
            f"GROUNDED_TOOL_DATA: {_compact_data(grounded_data, 3600)}\n"
            f"BASELINE_SUMMARY: {fallback_summary}"
        )
        raw = await self._call_llm(sys_prompt, user_prompt, temperature=0.25, max_tokens=1600, timeout=7.0)
        if not raw:
            return fallback_summary, ""

        spoken, detail = _parse_spoken_and_analysis(raw)
        if spoken and not spoken.endswith((".", "!", "?")) and "." in spoken:
            # Trim incomplete trailing fragment if an upstream provider hit token limit
            spoken = spoken.rsplit(".", 1)[0].strip() + "."
        if len(spoken) < 18:
            return fallback_summary, detail
        return spoken, detail

    async def answer_advisory(
        self,
        agent_id: str,
        question: str,
        grounded_context: Any,
        fallback_summary: str,
    ) -> Tuple[str, str]:
        """Answer analytical or security advisory questions strictly within the agent's persona."""
        return await self.reason_and_synthesize(
            agent_id=agent_id,
            task_title=f"{agent_id.upper()} Advisory Analysis",
            intent="security_advisory" if agent_id.lower() == "wesker" else "qa_analysis",
            objective=question,
            grounded_data=grounded_context,
            fallback_summary=fallback_summary,
        )

    async def synthesize_final_brief(
        self,
        objective: str,
        status: str,
        completion_tier: str,
        specialist_reports: List[Dict[str, Any]],
        evidence: List[str],
        fallback_summary: str,
    ) -> str:
        """Let ADA compose a concise, verified executive final brief combining all specialist reports."""
        if not specialist_reports:
            return fallback_summary

        sys_prompt = (
            f"{ADA_PERSONA.system_prompt}\n"
            "Write a concise 2-4 sentence executive mission briefing summarizing ONLY verified findings, "
            "outcomes, and any blockers/remaining risks across specialist reports. Do not invent results."
        )
        user_prompt = (
            f"OBJECTIVE: {objective}\n"
            f"STATUS: {status} (verification tier: {completion_tier})\n"
            f"SPECIALIST_REPORTS: {_compact_data(specialist_reports, 2600)}\n"
            f"EVIDENCE: {_compact_data(evidence[:8], 1000)}"
        )
        raw = await self._call_llm(sys_prompt, user_prompt, temperature=0.2, max_tokens=1100, timeout=5.5)
        if not raw or len(raw.strip()) < 15:
            return fallback_summary
        return _strip_for_speech(raw) if len(raw) < 900 else raw.strip()


agent_cognitive_brain = AgentCognitiveBrain()
