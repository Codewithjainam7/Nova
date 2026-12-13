"""ADA — Chief AI Orchestrator tying missions, routing, delegation, and verification together."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from backend.agents.cognitive_brain import AgentCognitiveBrain, agent_cognitive_brain
from backend.agents.coordination.agent_registry import ThreeAgentRegistry
from backend.agents.coordination.delegation import DelegationCoordinator
from backend.agents.coordination.mission_reports import MissionReportBuilder
from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    CommunicationMatrix,
    DelegationTask,
    ExternalEngineId,
    MissionRecord,
    MissionStatus,
    PermissionLevel,
    ToolScope,
    VerificationBlock,
)
from backend.agents.coordination.shared_context import SharedMissionStore
from backend.agents.personas import ADA_PERSONA
from backend.agents.specialists.leon import LEONSpecialist
from backend.agents.specialists.wesker import WESKERSpecialist
from backend.core.logger import app_logger

if TYPE_CHECKING:
    from backend.autonomous.antigravity_adapter import AntigravityAdapter


class ADAOrchestrator:
    """Chief AI Orchestrator and sole default user-facing agent in NOVA."""

    agent_id = AgentId.ADA
    persona = ADA_PERSONA

    def __init__(
        self,
        registry: Optional[ThreeAgentRegistry] = None,
        mission_store: Optional[SharedMissionStore] = None,
        leon: Optional[LEONSpecialist] = None,
        wesker: Optional[WESKERSpecialist] = None,
        antigravity_adapter: Optional[AntigravityAdapter] = None,
        brain: Optional[AgentCognitiveBrain] = None,
    ):
        self.registry = registry or ThreeAgentRegistry()
        self.mission_store = mission_store or SharedMissionStore()
        self.coordinator = DelegationCoordinator(
            registry=self.registry,
            mission_store=self.mission_store,
        )
        self.brain = brain or agent_cognitive_brain
        self.leon = leon or LEONSpecialist(brain=self.brain)
        self.wesker = wesker or WESKERSpecialist(brain=self.brain)
        self._antigravity = antigravity_adapter
        self.coordinator.register_specialist(AgentId.LEON.value, self.leon)
        self.coordinator.register_specialist(AgentId.WESKER.value, self.wesker)

    def get_antigravity_adapter(self) -> "AntigravityAdapter":
        from backend.autonomous.antigravity_adapter import AntigravityAdapter

        if self._antigravity is None:
            self._antigravity = AntigravityAdapter(mission_store=self.mission_store)
        elif self._antigravity.mission_store is None:
            self._antigravity.mission_store = self.mission_store
        return self._antigravity

    def create_mission(
        self,
        objective: str,
        scope: str = "local",
        acceptance_criteria: Optional[List[str]] = None,
        constraints: Optional[List[str]] = None,
        workspace: str = "",
        priority: str = "normal",
        deadline: Optional[str] = None,
        created_by: str = "user",
    ) -> MissionRecord:
        allowed, reason = CommunicationMatrix.check_channel(created_by, AgentId.ADA.value)
        if not allowed:
            raise PermissionError(reason)

        mission = MissionRecord(
            created_by=created_by,
            objective=objective.strip(),
            scope=scope,
            acceptance_criteria=list(acceptance_criteria or ["At least one verified specialist or orchestrator check."]),
            constraints=list(constraints or ["Least-privilege execution", "Preserve uncommitted user changes"]),
            workspace=workspace or os.getcwd(),
            priority=priority,
            deadline=deadline,
            status=MissionStatus.ASSIGNED,
        )
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.ASSIGNED,
            actor="ada",
            note=f"Mission created from {created_by}: {mission.objective[:140]}",
        )
        return mission

    def plan_mission(
        self,
        mission_id: str,
        tasks: Optional[List[DelegationTask]] = None,
    ) -> MissionRecord:
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")

        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.PLANNING,
            actor="ada",
            note="Planning specialist delegation and acceptance verification.",
        )

        planned_tasks = list(tasks) if tasks is not None else self._decompose_objective(mission)
        mission.tasks = planned_tasks

        agents = [AgentId.ADA.value]
        deps: Dict[str, List[str]] = {}
        perm_reqs: List[str] = []
        for t in planned_tasks:
            if t.target_agent.value not in agents:
                agents.append(t.target_agent.value)
            deps[t.task_id] = list(t.dependencies)
            if t.requested_permission_level >= PermissionLevel.LEVEL_3_ELEVATED:
                perm_reqs.append(f"{t.task_id}:{t.requested_permission_level.name}")

        mission.assigned_agents = agents
        mission.dependencies = deps
        mission.permission_requirements = perm_reqs
        self.mission_store.save(mission)
        return mission

    @staticmethod
    def _has_kw(low: str, *keywords: str) -> bool:
        for kw in keywords:
            if " " in kw or "." in kw or "-" in kw or "/" in kw:
                if kw in low:
                    return True
            else:
                if re.search(rf"\b{re.escape(kw)}s?\b", low):
                    return True
        return False

    @staticmethod
    def _extract_file_path(objective: str) -> str:
        m = re.search(
            r"(?:[A-Za-z]:)?[\w./\\-]+\.(?:py|tsx?|jsx?|kt|java|md|json|ya?ml|css|html|log)\b",
            objective,
        )
        return m.group(0).strip() if m else ""

    @staticmethod
    def _extract_options(objective: str) -> List[str]:
        m = re.search(
            r"(?:compare|between|choose\s+between)?\s*([A-Za-z0-9_.+/# -]{2,45}?)\s+(?:vs\.?|versus|or)\s+([A-Za-z0-9_.+/# -]{2,45}?)(?:\s+(?:for|on|in|to|with)\b|[?.!,]|$)",
            objective,
            flags=re.IGNORECASE,
        )
        if not m:
            return []
        left = re.sub(r"^(?:ask\s+\w+\s+to\s+|please\s+)?(?:compare|between)\s+", "", m.group(1), flags=re.IGNORECASE).strip(" :,-")
        right = m.group(2).strip(" :,-")
        if left and right and left.lower() != right.lower():
            return [left, right]
        return []

    @staticmethod
    def _extract_allowlisted_service(objective: str) -> str:
        low = objective.lower()
        if "adb" in low:
            return "adb_server"
        if "frontend" in low or "vite" in low:
            return "nova_frontend_dev"
        if "backend" in low or "nova service" in low or "nova_backend" in low or "server" in low:
            return "nova_backend"
        return ""

    @staticmethod
    def _normalize_terminal_text(text: str) -> str:
        norm = (text or "").strip()
        for pat, rep in (
            (r"\b(?:temrinal|terimnal|termial|terminl)\b", "terminal"),
            (r"\b(?:bakcground|backgorund|backgroung|backgroud)\b", "background"),
            (r"\b(?:opactiy|opcity)\b", "opacity"),
        ):
            norm = re.sub(pat, rep, norm, flags=re.IGNORECASE)
        return norm

    @classmethod
    def _extract_terminal_config(cls, objective: str) -> Dict[str, Any]:
        low = cls._normalize_terminal_text(objective).lower()

        bg_match = re.search(
            r"\bbackground\s+(?:colou?r\s+)?(?:to|as|back\s+to|=)?\s*(normal|default|classic|black|dark|obsidian|cobalt blue|cobalt|blue|cyan|green|purple|violet|red|crimson|amber)\b",
            low,
        )
        bg_color = bg_match.group(1).strip() if bg_match else ""
        if not bg_color and re.search(r"\b(?:normal|default)\s+background\b", low):
            bg_color = "normal"

        font_match = re.search(
            r"\b(?:font|text|foreground)\s+(?:colou?r\s+)?(?:to|as|is|=)?\s*(green|emerald|matrix|cyan|blue|white|normal|default|amber|gold|yellow|red|crimson|purple|violet)\b",
            low,
        )
        font_color = font_match.group(1).strip() if font_match else ""

        clear_image = bool(re.search(r"\b(?:remove|clear|delete|disable)\b.*\b(?:image|img|photo|wallpaper|picture)\b", low))
        img_subject = ""
        if not clear_image:
            m1 = re.search(
                r"\b(?:add|set|put|use|apply|show)\s+(?:a\s+|an\s+|the\s+)?([a-z0-9 _-]{2,35}?)\s+(?:img|image|photo|pic|picture|wallpaper)\b",
                low,
            )
            if m1:
                cand = re.sub(r"\b(?:as|for|in|on|to|the|my)\b$", "", m1.group(1)).strip()
                if cand and cand not in ("background", "terminal", "new"):
                    img_subject = cand
            if not img_subject:
                m2 = re.search(
                    r"\b(?:img|image|photo|pic|picture|wallpaper)\s+of\s+([a-z0-9 _-]{2,35}?)(?:\s+(?:in|on|as|for|to)\b|[,.]|$)",
                    low,
                )
                if m2:
                    img_subject = m2.group(1).strip()

        image_opacity: Optional[float] = None
        op_match = re.search(r"\bopacity\s*(?:of|to|=)?\s*(\d{1,3})\s*%?", low) or re.search(r"(\d{1,3})\s*%?\s*(?:image\s+)?opacity\b", low)
        if op_match:
            val = int(op_match.group(1))
            image_opacity = round(max(0.10, min(0.85, val / 100.0)), 2)
        elif img_subject or "opacity" in low or "transparent" in low or "see the things" in low:
            image_opacity = 0.25

        theme = bg_color or ""
        if not theme:
            stripped_font = re.sub(
                r"\b(?:font|text|foreground)\s+(?:colou?r\s+)?(?:to|as|is|=)?\s*[a-z]+\b",
                "",
                low,
            )
            for cand in (
                "normal", "default", "cobalt blue", "dark blue", "blue", "cobalt", "cyan",
                "emerald", "green", "matrix", "purple", "violet",
                "crimson", "red", "amber", "gold", "obsidian", "dark",
            ):
                if re.search(rf"\b{re.escape(cand)}\b", stripped_font):
                    theme = cand
                    break
        if not theme:
            theme = "normal" if (font_color or img_subject or clear_image) else "blue"

        return {
            "theme": theme,
            "background_color": bg_color or None,
            "font_color": font_color or None,
            "image_subject": img_subject or None,
            "image_opacity": image_opacity,
            "clear_image": clear_image,
        }

    @classmethod
    def _extract_terminal_theme(cls, objective: str) -> str:
        return str(cls._extract_terminal_config(objective)["theme"])

    @staticmethod
    def _extract_url(objective: str) -> str:
        m = re.search(r"https?://[^\s'\"<>]+", objective, flags=re.IGNORECASE)
        return m.group(0).strip() if m else ""

    @staticmethod
    def _extract_folder(objective: str, workspace: str) -> str:
        win_m = re.search(r"([A-Za-z]:\\[^\s'\";]+)", objective)
        if win_m:
            return win_m.group(1).strip()
        for folder_name in ("Downloads", "Desktop", "Documents"):
            if re.search(rf"\b{folder_name.lower()}\b", objective.lower()):
                return os.path.join(os.path.expanduser("~"), folder_name)
        return workspace or os.getcwd()

    @staticmethod
    def _scope_for_str(scope_name: str, intent: str) -> ToolScope:
        mapping = {
            "windows_readonly": ToolScope.WINDOWS_READONLY,
            "windows_service_allowlist": ToolScope.WINDOWS_SERVICE_ALLOWLIST,
            "security_audit": ToolScope.SECURITY_AUDIT,
            "research": ToolScope.RESEARCH,
            "project_tracking": ToolScope.PROJECT_TRACKING,
            "docs_drafting": ToolScope.DOCS_DRAFTING,
            "files_scoped": ToolScope.FILES_SCOPED,
            "browser": ToolScope.BROWSER,
        }
        if scope_name in mapping:
            return mapping[scope_name]
        if intent in ("organize_files", "preview_files"):
            return ToolScope.FILES_SCOPED
        return ToolScope.PROJECT_TRACKING

    async def plan_mission_async(self, mission_id: str) -> MissionRecord:
        """Intelligently plan mission steps with ADA's LLM brain when complex, else deterministic fallback."""
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")

        baseline_tasks = self._decompose_objective(mission)
        low = mission.objective.lower()
        baseline_agents = {t.target_agent.value for t in baseline_tasks}
        baseline_intents = {t.intent for t in baseline_tasks}
        has_generic_only = baseline_intents.issubset({"project_tracking", "qa_analysis"})
        is_complex = (
            has_generic_only
            and len(mission.objective.split()) >= 5
        ) and not any(bad in low for bad in ("-encodedcommand", "-enc", "reg query", "powershell", "rm -rf"))

        planned_tasks = baseline_tasks
        if is_complex:
            baseline_dicts = [
                {
                    "agent": t.target_agent.value,
                    "intent": t.intent,
                    "title": t.title,
                    "depends_on_prev": bool(t.dependencies),
                }
                for t in baseline_tasks
            ]
            llm_steps = await self.brain.plan_mission_steps(
                objective=mission.objective,
                workspace=mission.workspace,
                baseline_steps=baseline_dicts,
            )
            llm_agents = {s["agent"] for s in (llm_steps or [])}
            if llm_steps and baseline_agents.issubset(llm_agents):
                built: List[DelegationTask] = []
                extracted_file = self._extract_file_path(mission.objective)
                extracted_url = self._extract_url(mission.objective)
                for step in llm_steps:
                    ag_enum = AgentId.WESKER if step["agent"] == "wesker" else AgentId.LEON
                    intent = step["intent"]
                    inputs = dict(step.get("inputs") or {})
                    inputs.setdefault("workspace", mission.workspace)
                    if ag_enum == AgentId.LEON:
                        inputs.setdefault("query", mission.objective)
                        if intent == "compare_options" and not inputs.get("options"):
                            opts = self._extract_options(mission.objective)
                            if opts:
                                inputs["options"] = opts
                        if intent in ("code_review", "investigate_error") and extracted_file and not inputs.get("file_path"):
                            ws_root = mission.workspace or os.getcwd()
                            inputs["file_path"] = os.path.abspath(os.path.join(ws_root, extracted_file)) if not os.path.isabs(extracted_file) else extracted_file
                        if intent == "browser_workflow" and extracted_url and not inputs.get("url"):
                            inputs["url"] = extracted_url
                        if intent in ("organize_files", "preview_files") and not inputs.get("folder"):
                            inputs["folder"] = self._extract_folder(mission.objective, mission.workspace)
                    else:
                        inputs.setdefault("scope", mission.objective)
                        if intent == "restart_nova_service" and not inputs.get("service"):
                            svc = self._extract_allowlisted_service(mission.objective)
                            if svc:
                                inputs["service"] = svc
                        if intent == "run_command" and not inputs.get("command") and "git status" in low:
                            inputs["command"] = "git status"

                    perm = PermissionLevel.LEVEL_1_READ_ONLY
                    if intent in ("restart_nova_service", "organize_files"):
                        perm = PermissionLevel.LEVEL_2_ROUTINE

                    dep_ids = [built[-1].task_id] if (step.get("depends_on_prev") and built) else []
                    built.append(
                        DelegationTask(
                            mission_id=mission.mission_id,
                            title=step["title"],
                            description=mission.objective,
                            target_agent=ag_enum,
                            intent=intent,
                            required_tools=[self._scope_for_str(step["tool_scope"], intent)],
                            requested_permission_level=perm,
                            dependencies=dep_ids,
                            inputs=inputs,
                            acceptance_criteria=[
                                "Diagnostics output and verification captured."
                                if ag_enum == AgentId.WESKER
                                else "Structured operational findings compiled with evidence."
                            ],
                        )
                    )
                if built:
                    planned_tasks = built

        return self.plan_mission(mission_id, tasks=planned_tasks)

    def _decompose_objective(self, mission: MissionRecord) -> List[DelegationTask]:
        """Deterministically routes an objective across WESKER / LEON and extracts structured inputs."""
        low = mission.objective.lower()
        tasks: List[DelegationTask] = []
        extracted_file = self._extract_file_path(mission.objective)
        extracted_options = self._extract_options(mission.objective)
        extracted_url = self._extract_url(mission.objective)

        explicit_code_inspection = bool(extracted_file) or self._has_kw(
            low, "code review", "inspect", "endpoint", "traceback", "refactor", "debug log"
        )
        norm_low = self._normalize_terminal_text(low)
        explicit_terminal_theme = (
            self._has_kw(norm_low, "terminal", "console", "command prompt")
            and self._has_kw(
                norm_low, "theme", "colour", "color", "color scheme", "background",
                "wallpaper", "image", "img", "photo", "pic", "picture", "opacity",
                "transparent", "font", "foreground",
                "appearance", "great looking", "look better", "look great",
            )
        )
        explicit_security_advisory = self._has_kw(
            low, "security posture", "security audit", "hardening", "vulnerability", "firewall", "is my pc safe"
        )
        explicit_os_health = explicit_terminal_theme or explicit_security_advisory or self._has_kw(
            low,
            "system health", "system diagnostics", "pc health", "hardware health",
            "cpu", "ram", "gpu", "disk", "storage", "port audit", "listening port",
            "open port", "process audit", "running process", "windows service",
            "powershell", "cmd", "secret scan", "secret", "git status",
            "startup", "dev env", "python --version", "node --version", "restart nova",
            "diagnostic",
        )
        needs_sys = explicit_os_health or (
            not explicit_code_inspection
            and self._has_kw(low, "health", "port", "process", "service")
        )
        needs_ops = explicit_code_inspection or self._has_kw(
            low,
            "research", "compare", "document", "report", "project", "organize",
            "plan", "summarize", "summary", "browser", "analyze", "investigate",
            "traceback", "error", "milestone", "audit", "review",
        ) or (
            not explicit_os_health
            and self._has_kw(low, "explain", "why", "how", "what", "recommend", "architecture", "advise")
        ) or bool(extracted_options) or bool(extracted_url)

        if needs_sys:
            if explicit_terminal_theme:
                sys_intent = "configure_terminal_theme"
                sys_tools = [ToolScope.WINDOWS_ELEVATED]
            elif explicit_security_advisory and not self._has_kw(low, "secret", "port", "process", "startup"):
                sys_intent = "security_advisory"
                sys_tools = [ToolScope.SECURITY_AUDIT]
            elif self._has_kw(low, "secret"):
                sys_intent = "secret_scan"
                sys_tools = [ToolScope.SECURITY_AUDIT]
            elif self._has_kw(low, "startup"):
                sys_intent = "startup_audit"
                sys_tools = [ToolScope.SECURITY_AUDIT]
            elif self._has_kw(low, "port", "listening port", "open port", "port audit"):
                sys_intent = "port_audit"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            elif self._has_kw(low, "process", "running process", "process audit"):
                sys_intent = "process_audit"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            elif self._has_kw(low, "dev env", "python --version", "node --version"):
                sys_intent = "dev_env_audit"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            elif self._has_kw(low, "restart nova"):
                sys_intent = "restart_nova_service"
                sys_tools = [ToolScope.WINDOWS_SERVICE_ALLOWLIST]
            elif self._has_kw(low, "powershell", "cmd", "git status"):
                sys_intent = "run_command"
                sys_tools = [ToolScope.WINDOWS_READONLY]
            else:
                sys_intent = "system_diagnostics"
                sys_tools = [ToolScope.WINDOWS_READONLY]

            sys_inputs = {"scope": mission.objective, "workspace": mission.workspace}
            if sys_intent == "run_command" and "git status" in low:
                sys_inputs["command"] = "git status"
            if sys_intent == "restart_nova_service":
                svc = self._extract_allowlisted_service(mission.objective)
                if svc:
                    sys_inputs["service"] = svc
            if sys_intent == "configure_terminal_theme":
                cfg = self._extract_terminal_config(mission.objective)
                sys_inputs.update({k: v for k, v in cfg.items() if v is not None and v is not False})
                if cfg.get("clear_image"):
                    sys_inputs["clear_image"] = True
                desc_parts = [f"theme={cfg['theme']}"]
                if cfg.get("background_color"):
                    desc_parts.append(f"bg={cfg['background_color']}")
                if cfg.get("font_color"):
                    desc_parts.append(f"font={cfg['font_color']}")
                if cfg.get("image_subject"):
                    desc_parts.append(f"img={cfg['image_subject']}")
                if cfg.get("image_opacity") is not None:
                    desc_parts.append(f"img_opacity={int(round(cfg['image_opacity'] * 100))}%")
                sys_inputs["target"] = f"Windows Terminal ({', '.join(desc_parts)})"

            sys_perm = (
                PermissionLevel.LEVEL_3_ELEVATED
                if sys_intent == "configure_terminal_theme"
                else (
                    PermissionLevel.LEVEL_2_ROUTINE
                    if sys_intent == "restart_nova_service"
                    else PermissionLevel.LEVEL_1_READ_ONLY
                )
            )

            tasks.append(
                DelegationTask(
                    mission_id=mission.mission_id,
                    title=f"WESKER {sys_intent.replace('_', ' ')}",
                    description=mission.objective,
                    target_agent=AgentId.WESKER,
                    intent=sys_intent,
                    required_tools=sys_tools,
                    requested_permission_level=sys_perm,
                    inputs=sys_inputs,
                    acceptance_criteria=["Diagnostics output and verification captured."],
                )
            )

        if needs_ops or not tasks:
            dep_ids = [tasks[0].task_id] if tasks else []
            leon_inputs: Dict[str, Any] = {"workspace": mission.workspace, "query": mission.objective}
            if self._has_kw(low, "compare") or extracted_options:
                intent = "compare_options"
                tools = [ToolScope.RESEARCH]
                if extracted_options:
                    leon_inputs["options"] = extracted_options
            elif self._has_kw(low, "research", "search online", "look up"):
                intent = "research"
                tools = [ToolScope.RESEARCH]
            elif self._has_kw(low, "organize"):
                intent = "organize_files"
                tools = [ToolScope.FILES_SCOPED]
                leon_inputs["folder"] = self._extract_folder(mission.objective, mission.workspace)
            elif "browser" in low or extracted_url:
                intent = "browser_workflow"
                tools = [ToolScope.BROWSER]
                if extracted_url:
                    leon_inputs["url"] = extracted_url
            elif self._has_kw(low, "traceback", "investigate error", "debug log") or extracted_file:
                intent = "code_review" if (extracted_file and not self._has_kw(low, "traceback", "error")) else "investigate_error"
                tools = [ToolScope.PROJECT_TRACKING]
                if extracted_file:
                    ws_root = mission.workspace or os.getcwd()
                    resolved_fp = os.path.abspath(os.path.join(ws_root, extracted_file)) if not os.path.isabs(extracted_file) else extracted_file
                    leon_inputs["file_path"] = resolved_fp
                else:
                    leon_inputs["error_text"] = mission.objective
            elif self._has_kw(low, "draft report", "write report", "prepare document", "prepare report"):
                intent = "docs_drafting"
                tools = [ToolScope.DOCS_DRAFTING]
            elif self._has_kw(low, "explain", "why", "how", "what", "recommend", "architecture", "advise"):
                intent = "qa_analysis"
                tools = [ToolScope.PROJECT_TRACKING]
            else:
                intent = "project_tracking"
                tools = [ToolScope.PROJECT_TRACKING]

            tasks.append(
                DelegationTask(
                    mission_id=mission.mission_id,
                    title=f"LEON {intent.replace('_', ' ')}",
                    description=mission.objective,
                    target_agent=AgentId.LEON,
                    intent=intent,
                    required_tools=tools,
                    requested_permission_level=(
                        PermissionLevel.LEVEL_2_ROUTINE if intent == "organize_files" else PermissionLevel.LEVEL_1_READ_ONLY
                    ),
                    dependencies=dep_ids,
                    inputs=leon_inputs,
                    acceptance_criteria=["Structured operational findings compiled with evidence."],
                )
            )

        return tasks

    async def delegate_to_specialist(
        self,
        mission_id: str,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")
        return await self.coordinator.dispatch_task(
            mission=mission,
            task=task,
            sender="ada",
            context=context,
        )

    async def coordinate_specialist_handoff(
        self,
        mission_id: str,
        requesting_agent: str,
        task: DelegationTask,
    ) -> AgentResultSchema:
        """Mediates LEON <-> WESKER requests strictly through ADA coordination (Section 4)."""
        allowed, reason = CommunicationMatrix.check_channel(
            sender=requesting_agent,
            recipient=task.target_agent.value,
            via_ada_coordination=True,
        )
        if not allowed:
            raise PermissionError(reason)
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.RUNNING,
            actor="ada",
            note=f"ADA coordinated handoff from {requesting_agent.upper()} -> {task.target_agent.value.upper()}: {task.title}",
        )
        return await self.coordinator.dispatch_task(
            mission=mission,
            task=task,
            sender="ada",
            via_ada_coordination=True,
        )

    async def run_mission(self, mission_id: str) -> MissionRecord:
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")

        if mission.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
            return mission

        if not mission.tasks:
            mission = await self.plan_mission_async(mission_id)

        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.RUNNING,
            actor="ada",
            note=f"Executing {len(mission.tasks)} planned task(s).",
        )

        completed_task_ids = {
            t.task_id for t in mission.tasks if t.status == MissionStatus.COMPLETED
        }

        for idx, task in enumerate(mission.tasks):
            latest = self.mission_store.load(mission_id)
            if latest and latest.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
                return latest

            if task.task_id in completed_task_ids:
                continue

            if any(dep not in completed_task_ids for dep in task.dependencies):
                task.status = MissionStatus.BLOCKED
                mission.error = f"Task '{task.task_id}' blocked by incomplete dependencies: {task.dependencies}"
                self.mission_store.add_checkpoint(
                    mission,
                    status=MissionStatus.BLOCKED,
                    actor="ada",
                    note=mission.error,
                )
                break

            task_ctx = {
                "workspace": mission.workspace,
                "mission_objective": mission.objective,
                "prior_reports": [
                    r.model_dump(mode="json")
                    for r in mission.specialist_reports
                    if r.status != MissionStatus.AWAITING_APPROVAL.value
                ],
            }
            result = await self.coordinator.dispatch_task(mission, task, sender="ada", context=task_ctx)
            mission = self.mission_store.load(mission_id) or mission
            mission.tasks[idx].status = MissionStatus(result.status)

            if result.status == MissionStatus.AWAITING_APPROVAL.value:
                self.mission_store.save(mission)
                mission.final_report = MissionReportBuilder.build_final_report(mission)
                self.mission_store.save(mission)
                return mission

            if result.status in (MissionStatus.FAILED.value, MissionStatus.BLOCKED.value):
                mission.error = result.summary
                self.mission_store.add_checkpoint(
                    mission,
                    status=MissionStatus(result.status),
                    actor="ada",
                    note=f"Stopped at task '{task.task_id}': {result.summary}",
                )
                mission.final_report = MissionReportBuilder.build_final_report(mission)
                self.mission_store.save(mission)
                return mission

            if result.status == MissionStatus.COMPLETED.value and result.verification.passed:
                completed_task_ids.add(task.task_id)

        # Independent verification gate (Section 7): never mark COMPLETED unless evidence checks pass
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.VERIFYING,
            actor="ada",
            note="Running ADA independent verification gate across acceptance criteria.",
        )
        ver_check = MissionReportBuilder.verify_acceptance_criteria(mission)
        if ver_check["passed"]:
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.COMPLETED,
                actor="ada",
                note=f"Mission verified with {ver_check['evidence_count']} evidence record(s).",
            )
        else:
            mission.error = "Independent verification did not satisfy all acceptance criteria."
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.BLOCKED,
                actor="ada",
                note=mission.error,
            )

        mission.final_report = MissionReportBuilder.build_final_report(mission)
        if mission.specialist_reports and isinstance(mission.final_report, dict):
            base_summary = str(mission.final_report.get("summary_text") or "").strip()
            if not base_summary:
                joined = " ".join(f"[{r.agent}] {r.summary}" for r in mission.specialist_reports if r.summary)
                base_summary = f"Mission {mission.status.value}: {joined}".strip()
            synth_brief = await self.brain.synthesize_final_brief(
                objective=mission.objective,
                status=mission.status.value,
                completion_tier=mission.completion_tier.value,
                specialist_reports=[r.model_dump(mode="json") for r in mission.specialist_reports],
                evidence=list(mission.evidence or []),
                fallback_summary=base_summary,
            )
            mission.final_report["summary_text"] = synth_brief or base_summary
        self.mission_store.save(mission)
        return mission

    async def run_coding_mission(
        self,
        objective: str = "",
        repository: Optional[str] = None,
        prompt: Optional[str] = None,
        mission_id: Optional[str] = None,
        branch_name: Optional[str] = None,
        worktrees_root: Optional[str] = None,
        acceptance_criteria: Optional[List[str]] = None,
        test_commands: Optional[List[str]] = None,
        build_commands: Optional[List[str]] = None,
        expected_files: Optional[List[str]] = None,
        authorize_commit: bool = True,
        authorize_push: bool = False,
        force_push: bool = False,
        remote: bool = False,
        max_retries: int = 1,
        require_leon_review: bool = False,
    ) -> MissionRecord:
        """Executes an Antigravity coding mission in an isolated git worktree with independent checks."""
        if mission_id:
            mission = self.mission_store.load(mission_id)
            if not mission:
                raise KeyError(f"Mission '{mission_id}' not found.")
        else:
            mission = self.create_mission(
                objective=objective or "Antigravity autonomous coding mission",
                scope="repository",
                acceptance_criteria=acceptance_criteria or ["Code verification checks pass cleanly."],
                constraints=["Isolated branch/worktree", "Preserve uncommitted user changes", "Local execution only"],
                workspace=repository or os.getcwd(),
            )

        if mission.status in (MissionStatus.PAUSED, MissionStatus.CANCELLED):
            return mission

        coding_cfg = {
            "kind": "antigravity_coding",
            "repository": repository or mission.workspace,
            "prompt": prompt or objective or mission.objective,
            "branch_name": branch_name,
            "worktrees_root": worktrees_root,
            "test_commands": list(test_commands or []),
            "build_commands": list(build_commands or []),
            "expected_files": list(expected_files or []),
            "authorize_commit": authorize_commit,
            "authorize_push": authorize_push,
            "force_push": force_push,
            "remote": remote,
            "max_retries": max_retries,
            "require_leon_review": require_leon_review,
        }
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.PLANNING,
            actor="ada",
            note="Prepared isolated Antigravity coding mission plan.",
            data={"coding_config": coding_cfg},
        )
        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.RUNNING,
            actor="ada",
            note="Delegating coding execution to local Antigravity adapter.",
        )

        adapter = self.get_antigravity_adapter()
        ag_result = await adapter.execute_coding_mission(
            mission=mission,
            repo_path=coding_cfg["repository"],
            prompt=coding_cfg["prompt"],
            branch_name=branch_name,
            worktrees_root=worktrees_root,
            test_commands=test_commands,
            build_commands=build_commands,
            expected_files=expected_files,
            authorize_commit=authorize_commit,
            authorize_push=authorize_push,
            force_push=force_push,
            remote=remote,
            max_retries=max_retries,
        )
        mission = self.mission_store.load(mission.mission_id) or mission
        self.mission_store.record_specialist_report(mission, ag_result)

        if ag_result.status in (MissionStatus.PAUSED.value, MissionStatus.CANCELLED.value):
            mission.status = MissionStatus(ag_result.status)
            mission.final_report = MissionReportBuilder.build_final_report(mission)
            self.mission_store.save(mission)
            return mission

        if ag_result.status != MissionStatus.COMPLETED.value or not ag_result.verification.passed:
            mission.error = ag_result.summary
            target_st = MissionStatus.BLOCKED if ag_result.status == MissionStatus.BLOCKED.value else MissionStatus.FAILED
            self.mission_store.add_checkpoint(
                mission,
                status=target_st,
                actor="ada",
                note=ag_result.summary,
            )
            mission.final_report = MissionReportBuilder.build_final_report(mission)
            self.mission_store.save(mission)
            return mission

        if require_leon_review:
            wt_dir = None
            for f in ag_result.findings:
                if isinstance(f, dict) and f.get("worktree_path"):
                    wt_dir = str(f["worktree_path"])
                    break
            rev_task = DelegationTask(
                mission_id=mission.mission_id,
                title="Review coding mission worktree",
                description="Inspect isolated worktree files and verify changes cleanly.",
                target_agent=AgentId.LEON,
                intent="project_tracking",
                required_tools=[ToolScope.PROJECT_TRACKING],
                inputs={"workspace": wt_dir or coding_cfg["repository"]},
            )
            await self.coordinator.dispatch_task(mission, rev_task, sender="ada")
            mission = self.mission_store.load(mission.mission_id) or mission

        self.mission_store.add_checkpoint(
            mission,
            status=MissionStatus.VERIFYING,
            actor="ada",
            note="Verifying Antigravity diff, test, build, and acceptance evidence.",
        )
        ver_check = MissionReportBuilder.verify_acceptance_criteria(mission)
        if ver_check["passed"]:
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.COMPLETED,
                actor="ada",
                note=f"Coding mission independently verified ({ver_check['evidence_count']} evidence record(s)).",
            )
        else:
            mission.error = "Coding mission verification gate failed."
            self.mission_store.add_checkpoint(
                mission,
                status=MissionStatus.BLOCKED,
                actor="ada",
                note=mission.error,
            )

        mission.final_report = MissionReportBuilder.build_final_report(mission)
        if mission.specialist_reports and isinstance(mission.final_report, dict):
            base_summary = str(mission.final_report.get("summary_text") or "").strip()
            if not base_summary:
                joined = " ".join(f"[{r.agent}] {r.summary}" for r in mission.specialist_reports if r.summary)
                base_summary = f"Mission {mission.status.value}: {joined}".strip()
            synth_brief = await self.brain.synthesize_final_brief(
                objective=mission.objective,
                status=mission.status.value,
                completion_tier=mission.completion_tier.value,
                specialist_reports=[r.model_dump(mode="json") for r in mission.specialist_reports],
                evidence=list(mission.evidence or []),
                fallback_summary=base_summary,
            )
            mission.final_report["summary_text"] = synth_brief or base_summary
        self.mission_store.save(mission)
        return mission

    def record_external_engine_intent(
        self,
        mission_id: str,
        repository: str,
        summary: str,
    ) -> MissionRecord:
        """Marks an Antigravity coding mission plan entry (Phase 4 execution adapter)."""
        mission = self.mission_store.load(mission_id)
        if not mission:
            raise KeyError(f"Mission '{mission_id}' not found.")
        report = AgentResultSchema(
            mission_id=mission_id,
            agent=ExternalEngineId.ANTIGRAVITY.value.upper(),
            status=MissionStatus.BLOCKED.value,
            summary=f"Planned Antigravity coding target ({repository}): {summary}",
            verification=VerificationBlock(
                passed=False,
                evidence=["Phase 4 AntigravityAdapter execution required before marking completed."],
            ),
            approval_required=False,
            next_action="Execute via Phase 4 isolated git worktree + agy adapter.",
        )
        self.mission_store.record_specialist_report(mission, report)
        return mission

    def pause_mission(self, mission_id: str, reason: str = "Paused by user") -> Optional[MissionRecord]:
        return self.mission_store.pause_mission(mission_id, reason=reason)

    def cancel_mission(self, mission_id: str, reason: str = "Cancelled by user") -> Optional[MissionRecord]:
        return self.mission_store.cancel_mission(mission_id, reason=reason)

    async def resume_mission(self, mission_id: str) -> Optional[MissionRecord]:
        resumed = self.mission_store.resume_mission(mission_id)
        if not resumed or resumed.status == MissionStatus.CANCELLED:
            return resumed
        for cp in reversed(resumed.checkpoints):
            cfg = (cp.data or {}).get("coding_config")
            if cfg and cfg.get("kind") == "antigravity_coding":
                return await self.run_coding_mission(
                    mission_id=mission_id,
                    objective=resumed.objective,
                    repository=cfg.get("repository"),
                    prompt=cfg.get("prompt"),
                    branch_name=cfg.get("branch_name"),
                    worktrees_root=cfg.get("worktrees_root"),
                    test_commands=cfg.get("test_commands"),
                    build_commands=cfg.get("build_commands"),
                    expected_files=cfg.get("expected_files"),
                    authorize_commit=bool(cfg.get("authorize_commit", True)),
                    authorize_push=bool(cfg.get("authorize_push", False)),
                    force_push=bool(cfg.get("force_push", False)),
                    remote=bool(cfg.get("remote", False)),
                    max_retries=int(cfg.get("max_retries", 1)),
                    require_leon_review=bool(cfg.get("require_leon_review", False)),
                )
        return await self.run_mission(mission_id)

    async def resolve_approval(
        self,
        mission_id: str,
        approval_id: str,
        approved: bool,
        resolved_by: str = "user",
    ) -> Optional[MissionRecord]:
        updated = self.mission_store.resolve_approval(
            mission_id=mission_id,
            approval_id=approval_id,
            approved=approved,
            resolved_by=resolved_by,
        )
        if not updated:
            return None
        if approved:
            return await self.run_mission(mission_id)
        updated.final_report = MissionReportBuilder.build_final_report(updated)
        self.mission_store.save(updated)
        return updated

    @staticmethod
    def format_user_summary(mission: MissionRecord) -> str:
        """Synthesizes ADA's user-facing summary from verified mission evidence."""
        report = mission.final_report or MissionReportBuilder.build_final_report(mission)
        lines = [
            f"Mission {mission.mission_id} ({mission.status.value.upper()} — {report.get('completion_tier', 'none')}):",
            f"Objective: {mission.objective}",
        ]
        ev = report.get("verified_evidence") or []
        if ev:
            lines.append("Verified evidence:")
            for item in ev[:5]:
                lines.append(f"- {item}")
        unverified = report.get("unverified_items") or []
        if unverified:
            lines.append("Unverified / pending:")
            for item in unverified[:5]:
                lines.append(f"- {item}")
        risks = report.get("remaining_risks") or []
        if risks:
            lines.append("Risks / blockers:")
            for r in risks[:5]:
                lines.append(f"- {r}")
        return "\n".join(lines)
