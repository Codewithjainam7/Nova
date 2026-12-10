import os
import json
import uuid
import asyncio
from datetime import datetime
from typing import Dict, Any, List, Optional
from pathlib import Path
from backend.core.logger import app_logger
from backend.providers.core import AIProviderManager
from backend.providers.schema import GenerationRequest, Message, Role, CognitiveDomain

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
REPORTS_DIR = ROOT_DIR / "workspace" / "reports"
MISSIONS_STATE_DIR = ROOT_DIR / "workspace" / "missions"
MISSIONS_INDEX_FILE = REPORTS_DIR / "missions_index.json"

class MissionRunner:
    """
    Autonomous Background & Overnight Mission Runner for ADA.
    Executes multi-stage unattended tasks with hard LLM call/token budgets
    and per-step disk checkpoints (`workspace/missions/<id>/state.json`) so
    interrupted missions resume cleanly from the last completed step.
    """
    def __init__(
        self,
        provider_manager: AIProviderManager,
        reports_dir: Optional[Path] = None,
        missions_dir: Optional[Path] = None,
        max_llm_calls: Optional[int] = None,
        max_total_tokens: Optional[int] = None,
    ):
        self.provider_manager = provider_manager
        self.reports_dir = Path(reports_dir) if reports_dir else REPORTS_DIR
        self.missions_dir = Path(missions_dir) if missions_dir else MISSIONS_STATE_DIR
        self.index_file = self.reports_dir / "missions_index.json"
        self.max_llm_calls = int(max_llm_calls if max_llm_calls is not None else os.getenv("ADA_MISSION_MAX_CALLS", "25"))
        self.max_total_tokens = int(max_total_tokens if max_total_tokens is not None else os.getenv("ADA_MISSION_MAX_TOKENS", "32000"))
        os.makedirs(self.reports_dir, exist_ok=True)
        os.makedirs(self.missions_dir, exist_ok=True)
        self._ensure_index_file()

    def _ensure_index_file(self):
        if not os.path.exists(self.index_file):
            try:
                with open(self.index_file, "w", encoding="utf-8") as f:
                    json.dump([], f, indent=2)
            except Exception as e:
                app_logger.error(f"Failed to create missions_index.json: {e}")

    def get_all_missions(self) -> List[Dict[str, Any]]:
        """Returns the list of all historical and active missions."""
        self._ensure_index_file()
        try:
            with open(self.index_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def _save_mission_to_index(self, mission_record: Dict[str, Any]):
        """Persists a new or updated mission record to the missions index."""
        missions = self.get_all_missions()
        updated = False
        for idx, m in enumerate(missions):
            if m.get("mission_id") == mission_record.get("mission_id"):
                missions[idx] = mission_record
                updated = True
                break
        if not updated:
            missions.insert(0, mission_record)

        try:
            with open(self.index_file, "w", encoding="utf-8") as f:
                json.dump(missions, f, indent=2)
        except Exception as e:
            app_logger.error(f"Failed to save missions index: {e}")

    def _mission_state_path(self, mission_id: str) -> Path:
        safe_id = "".join(c for c in mission_id if c.isalnum() or c in ("-", "_"))
        m_dir = self.missions_dir / safe_id
        os.makedirs(m_dir, exist_ok=True)
        return m_dir / "state.json"

    def save_state(self, state: Dict[str, Any]) -> Path:
        path = self._mission_state_path(state["mission_id"])
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
        os.replace(tmp, path)
        return path

    def load_state(self, mission_id: str) -> Optional[Dict[str, Any]]:
        path = self._mission_state_path(mission_id)
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def get_mission_by_id(self, mission_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a single mission by its ID."""
        missions = self.get_all_missions()
        for m in missions:
            if m.get("mission_id") == mission_id:
                return m
        return None

    def is_away_or_night_mission(self, user_query: str) -> bool:
        """Determines if a query represents an unattended overnight or away mission."""
        q = user_query.lower()
        triggers = [
            "sleep", "sleeping", "going to bed", "night", "overnight",
            "while i am away", "while i'm away", "while i am out",
            "till i am back", "till i'm back", "unattended", "in the background",
            "while i sleep", "while i rest", "night mission", "night shift"
        ]
        return any(t in q for t in triggers)

    async def _guarded_generate(
        self,
        state: Dict[str, Any],
        prompt: str,
        domain: CognitiveDomain = CognitiveDomain.DEEP_PLANNING,
        temperature: float = 0.6,
        max_tokens: int = 1200,
    ) -> str:
        """Executes an LLM generation call while strictly enforcing call/token budgets."""
        if state["llm_calls_used"] >= self.max_llm_calls:
            raise RuntimeError(f"Mission LLM call budget exhausted ({state['llm_calls_used']}/{self.max_llm_calls})")
        if state["tokens_used"] >= self.max_total_tokens:
            raise RuntimeError(f"Mission token budget exhausted ({state['tokens_used']}/{self.max_total_tokens})")

        req = GenerationRequest(
            messages=[Message(role=Role.USER, content=prompt)],
            cognitive_domain=domain,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        state["llm_calls_used"] += 1
        resp = await self.provider_manager.generate(req)
        text = (resp.content or "").strip()
        usage = getattr(resp, "usage", None) or {}
        tok = int(usage.get("total_tokens") or ((len(prompt) + len(text)) // 4))
        state["tokens_used"] += max(1, tok)
        self.save_state(state)
        return text

    async def resume_mission(self, mission_id: str) -> Dict[str, Any]:
        """Resumes an interrupted or paused mission from its saved step checkpoint."""
        state = self.load_state(mission_id)
        if not state:
            return {"status": "ERROR", "message": f"No checkpoint state found for mission '{mission_id}'."}
        return await self.execute_mission(state["query"], mission_id=mission_id, resume=True)

    async def execute_mission(
        self,
        user_query: str,
        mission_id: Optional[str] = None,
        resume: bool = False,
        stop_after_step: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Executes a checkpointed autonomous mission with LLM call/token budget caps.
        Each subtask writes its output to `workspace/missions/<id>/state.json`.
        """
        loaded = self.load_state(mission_id) if (resume and mission_id) else None
        if loaded:
            state = loaded
            mission_id = state["mission_id"]
            report_path = Path(state["report_file"])
            safe_title = state.get("safe_title", mission_id)
            state["status"] = "RUNNING"
        else:
            mission_id = mission_id or str(uuid.uuid4())[:8]
            timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            safe_title = "".join(c for c in user_query[:40] if c.isalnum() or c in (" ", "_", "-")).strip().replace(" ", "_") or "mission"
            report_filename = f"mission_{safe_title}_{timestamp}.md"
            report_path = self.reports_dir / report_filename
            state = {
                "mission_id": mission_id,
                "safe_title": safe_title,
                "query": user_query,
                "status": "RUNNING",
                "started_at": datetime.now().isoformat(),
                "report_file": str(report_path),
                "llm_calls_used": 0,
                "tokens_used": 0,
                "max_llm_calls": self.max_llm_calls,
                "max_total_tokens": self.max_total_tokens,
                "subtasks": [],
                "completed_steps": [],
                "step_outputs": {},
                "summary": "",
                "error": "",
            }
        self.save_state(state)

        app_logger.info(f"[Mission Runner] Launching checkpointed mission {mission_id} (resume={resume}): {user_query}")

        mission_record = {
            "mission_id": mission_id,
            "title": safe_title.replace("_", " "),
            "query": user_query,
            "status": "RUNNING",
            "started_at": state["started_at"],
            "completed_at": None,
            "report_file": str(report_path),
            "summary": "Mission in progress...",
            "llm_calls_used": state["llm_calls_used"],
            "tokens_used": state["tokens_used"],
        }
        self._save_mission_to_index(mission_record)

        try:
            from backend.memory.profile_store import profile_store
            user_profile_context = profile_store.get_core_profile_prompt()
        except Exception:
            user_profile_context = ""

        try:
            # Stage 0: Plan Mission Breakdown (if not already checkpointed)
            if "plan_subtasks" not in state["completed_steps"]:
                plan_prompt = (
                    f"Break down this overnight mission into 3 focused subtasks (return JSON list of short titles only):\n"
                    f"Mission: \"{user_query}\"\nContext: {user_profile_context[:400]}"
                )
                raw_plan = await self._guarded_generate(
                    state, plan_prompt, domain=CognitiveDomain.DEEP_PLANNING, temperature=0.4, max_tokens=400
                )
                parsed_tasks: List[str] = []
                try:
                    import re as _re
                    cleaned = _re.sub(r"```json\n?|```\n?", "", raw_plan).strip()
                    cand = json.loads(cleaned)
                    if isinstance(cand, list):
                        parsed_tasks = [str(x).strip() for x in cand if str(x).strip()][:4]
                except Exception:
                    pass
                if not parsed_tasks:
                    parsed_tasks = [
                        "Executive Analysis & Strategy",
                        "Tangible Blueprint & Implementation Steps",
                        "Verification & Morning Action Items",
                    ]
                state["subtasks"] = parsed_tasks
                state["completed_steps"].append("plan_subtasks")
                self.save_state(state)

            # Stage 1..N: Execute Subtasks with per-step checkpoints
            for idx, subtask in enumerate(state["subtasks"]):
                step_key = f"subtask_{idx}"
                if step_key in state["completed_steps"]:
                    continue

                if stop_after_step is not None and idx >= stop_after_step:
                    state["status"] = "PAUSED"
                    state["error"] = f"Checkpointed before subtask_{idx}"
                    self.save_state(state)
                    mission_record["status"] = "PAUSED"
                    self._save_mission_to_index(mission_record)
                    return {**mission_record, "completed_steps": list(state["completed_steps"])}

                sub_prompt = (
                    f"You are ADA's Autonomous Night-Shift Agent.\n"
                    f"Overall Mission: \"{user_query}\"\n"
                    f"Current Focus ({idx + 1}/{len(state['subtasks'])}): \"{subtask}\"\n"
                    f"User Context: {user_profile_context[:400]}\n"
                    f"Produce concrete, structured Markdown for this section only."
                )
                section_md = await self._guarded_generate(
                    state, sub_prompt, domain=CognitiveDomain.DEEP_PLANNING, temperature=0.65, max_tokens=1500
                )
                state["step_outputs"][step_key] = section_md
                state["completed_steps"].append(step_key)
                self.save_state(state)

            # Final Stage: Assemble Deliverable Report & Executive Summary
            report_sections = [
                f"## {sub}\n\n{state['step_outputs'].get(f'subtask_{i}', '')}"
                for i, sub in enumerate(state["subtasks"])
            ]
            report_content = "\n\n".join(report_sections)
            full_doc = (
                f"# Autonomous Mission Deliverable: {user_query}\n"
                f"*Executed by ADA Autonomous Night Shift Agent*  \n"
                f"*Mission ID*: `{mission_id}`  \n"
                f"*Initiated*: `{datetime.now().strftime('%A, %B %d, %Y - %I:%M %p')}`  \n"
                f"*Status*: `COMPLETED` | *LLM Calls*: `{state['llm_calls_used']}/{self.max_llm_calls}` | *Tokens*: `{state['tokens_used']}/{self.max_total_tokens}`\n\n"
                f"---\n\n{report_content}\n\n---\n*Report autonomously generated by ADA. Stored in `{report_path}`.*"
            )
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(full_doc)

            summary_prompt = (
                f"User assigned overnight mission: \"{user_query}\".\n"
                f"Deliverable saved to {report_path.name}.\n"
                f"Provide a sharp 1-sentence executive summary for Jainam's morning briefing."
            )
            try:
                brief_summary = (await self._guarded_generate(
                    state, summary_prompt, domain=CognitiveDomain.SOCIAL_SYNTHESIS, temperature=0.5, max_tokens=150
                )).strip().strip('"').strip("'")
            except Exception:
                brief_summary = f"Completed overnight mission for '{user_query[:50]}' and saved deliverable to {report_path.name}."

            state["status"] = "COMPLETED"
            state["summary"] = brief_summary
            if "assemble_report" not in state["completed_steps"]:
                state["completed_steps"].append("assemble_report")
            self.save_state(state)

        except RuntimeError as budget_err:
            state["status"] = "PAUSED_BUDGET"
            state["error"] = str(budget_err)
            self.save_state(state)
            mission_record.update({
                "status": "PAUSED_BUDGET",
                "summary": str(budget_err),
                "llm_calls_used": state["llm_calls_used"],
                "tokens_used": state["tokens_used"],
            })
            self._save_mission_to_index(mission_record)
            return {**mission_record, "completed_steps": list(state["completed_steps"])}
        except Exception as e:
            state["status"] = "FAILED"
            state["error"] = str(e)
            self.save_state(state)
            mission_record.update({
                "status": "FAILED",
                "summary": f"Mission interrupted: {e}",
                "llm_calls_used": state["llm_calls_used"],
                "tokens_used": state["tokens_used"],
            })
            self._save_mission_to_index(mission_record)
            return {**mission_record, "completed_steps": list(state["completed_steps"])}

        # Update Final Index Record
        mission_record["status"] = "COMPLETED"
        mission_record["completed_at"] = datetime.now().isoformat()
        mission_record["summary"] = brief_summary
        mission_record["llm_calls_used"] = state["llm_calls_used"]
        mission_record["tokens_used"] = state["tokens_used"]
        self._save_mission_to_index(mission_record)

        # Update latest_overnight_summary.json for Morning Boot Briefing
        summary_path = self.reports_dir / "latest_overnight_summary.json"
        summary_data = {
            "status": "COMPLETED",
            "mission_id": mission_id,
            "query": user_query,
            "completed_at": datetime.now().isoformat(),
            "report_file": str(report_path),
            "summary": brief_summary,
            "briefed": False,
            "llm_calls_used": state["llm_calls_used"],
            "tokens_used": state["tokens_used"],
            "completed_steps": list(state["completed_steps"]),
        }
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary_data, f, indent=2)

        try:
            from backend.main import events_ws_manager
            payload = {
                "type": "MISSION_COMPLETED",
                "payload": {
                    "mission_id": mission_id,
                    "title": safe_title.replace("_", " "),
                    "summary": brief_summary,
                    "report_file": str(report_path),
                },
            }
            asyncio.create_task(events_ws_manager.broadcast(json.dumps(payload)))
        except Exception:
            pass

        app_logger.info(f"[Mission Runner] Mission {mission_id} completed successfully. Saved to {report_path}")
        return summary_data
