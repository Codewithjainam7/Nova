"""DIMITRESCU Specialist Agent — Skydive Visual GUI, Software & Practicals Operator."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from backend.agents.cognitive_brain import AgentCognitiveBrain, agent_cognitive_brain
from backend.agents.coordination.schema import (
    AgentId,
    AgentResultSchema,
    DelegationTask,
    MissionStatus,
    PermissionLevel,
    ToolScope,
)
from backend.agents.personas import DIMITRESCU_PERSONA
from backend.agents.specialists.base import BaseSpecialistAgent
from backend.database.action_log import ActionAuditLog, action_audit_log
from backend.skydive.instant_and_safety import evaluate_gui_command
from backend.skydive.practical_runner import SkydivePracticalRunner, skydive_runner

if TYPE_CHECKING:
    from backend.security.approval_manager import SecurityApprovalManager


class DIMITRESCUSpecialist(BaseSpecialistAgent):
    """Handles visual GUI control, verified software installation, Blender bpy, and practicals."""

    agent_id = AgentId.DIMITRESCU
    persona = DIMITRESCU_PERSONA
    allowed_tools = frozenset(
        {
            ToolScope.GUI_OBSERVE,
            ToolScope.GUI_CONTROL,
            ToolScope.SOFTWARE_AUTOMATION,
            ToolScope.SOFTWARE_INSTALL,
            ToolScope.FILES_SCOPED,
            ToolScope.BROWSER,
        }
    )
    max_permission_level = PermissionLevel.LEVEL_3_ELEVATED

    def __init__(
        self,
        runner: Optional[SkydivePracticalRunner] = None,
        approval_manager: Optional["SecurityApprovalManager"] = None,
        audit_log: Optional[ActionAuditLog] = None,
        brain: Optional[AgentCognitiveBrain] = None,
    ):
        from backend.security.approval_manager import SecurityApprovalManager

        self.runner = runner or skydive_runner
        self.audit_log = audit_log or action_audit_log
        self.approval_manager = approval_manager or SecurityApprovalManager(audit_log=self.audit_log)
        self.brain = brain or agent_cognitive_brain

    def _audit(
        self,
        task: DelegationTask,
        intent: str,
        entity: str,
        risk_tier: str,
        status: str,
        verified: bool,
        summary: str,
    ) -> None:
        try:
            self.audit_log.log_action(
                execution_id=task.mission_id,
                task_id=task.task_id,
                intent=intent,
                app="dimitrescu",
                entity=entity[:300],
                risk_tier=risk_tier,
                status=status,
                verification_status="VERIFIED" if verified else "FAILED",
                output_summary=summary[:500],
            )
        except Exception:
            pass

    async def execute_task(
        self,
        task: DelegationTask,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResultSchema:
        denial = self.validate_task_authority(task)
        if denial:
            self._audit(task, "authority_block", task.description, "BLOCKED", "blocked", False, denial)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.BLOCKED,
                summary=denial,
                passed=False,
                evidence=[f"DIMITRESCU authority block: {denial}"],
                permission_level=task.requested_permission_level,
            )

        intent = (task.intent or "skydive_observe").strip().lower()
        inputs = dict(task.inputs or {})
        workspace = str(inputs.get("workspace") or (context or {}).get("workspace") or os.getcwd())
        approved = bool((context or {}).get("approved_by_user", False))
        unattended = bool((context or {}).get("unattended", inputs.get("unattended", False)))

        # 1. Read-only Skydive UIA + Screen Observation
        if intent == "skydive_observe":
            obs = self.runner.observe_screen()
            ok = bool(obs.get("ok"))
            win_title = obs.get("window_title") or "Desktop"
            baseline = (
                f"Observed active window '{win_title}' with {obs.get('uia_count', 0)} UI elements "
                f"({obs.get('frame_size', (0, 0))[0]}x{obs.get('frame_size', (0, 0))[1]} frame)."
                if ok
                else f"Screen observation failed: {obs.get('error', 'unknown error')}"
            )
            summary, detail = await self.brain.reason_and_synthesize(
                agent_id="dimitrescu",
                task_title=task.title,
                intent=intent,
                objective=task.description or baseline,
                grounded_data=obs,
                fallback_summary=baseline,
                prior_reports=(context or {}).get("prior_reports"),
            )
            if detail and isinstance(obs, dict):
                obs["analysis"] = detail
            self._audit(task, intent, win_title, "AUTO", "completed" if ok else "failed", ok, baseline)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                summary=summary,
                findings=[obs],
                actions_performed=["skydive_observe (UIA tree + FrameRing)"],
                passed=ok,
                evidence=[f"Window: {win_title}", f"UIA elements: {obs.get('uia_count', 0)}"] if ok else [obs.get("error", "failed")],
                permission_level=PermissionLevel.LEVEL_1_READ_ONLY,
            )

        # 2. Level-3 Software Download & Installation (explicit human approval required)
        if intent == "install_software":
            software = str(inputs.get("software") or inputs.get("entity") or inputs.get("target") or "Blender").strip()
            if not approved:
                if unattended:
                    msg = f"Blocked: unattended software installation for '{software}' requires explicit user approval."
                    self._audit(task, intent, software, "BLOCKED", "blocked", False, msg)
                    return self.build_result(
                        mission_id=task.mission_id,
                        task_id=task.task_id,
                        status=MissionStatus.BLOCKED,
                        summary=msg,
                        passed=False,
                        evidence=[msg],
                        permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                    )
                staged = self.approval_manager.stage_system_approval(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    capability_id="sys.elevated_config",
                    permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                    exact_action=f"Download and install '{software}' via winget",
                    expected_impact=f"Downloads and installs {software} onto Windows; requires explicit approval.",
                    readonly_precheck="Verified target software package catalog and installation scope.",
                    agent_id="dimitrescu",
                )
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.AWAITING_APPROVAL,
                    summary=f"Explicit approval required before installing {software}.",
                    findings=[{"confirmation_id": staged["confirmation_id"], "software": software}],
                    passed=False,
                    evidence=[f"Approval staged: {staged['confirmation_id']}"],
                    approval_required=True,
                    next_action="Approve software installation via ADA ('yes proceed') before executing.",
                    permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                )

            run_sync = bool(inputs.get("run_sync", True))
            res = self.runner.install_software_verified(software, run_sync=run_sync)
            summary, detail = await self.brain.reason_and_synthesize(
                agent_id="dimitrescu",
                task_title=task.title,
                intent=intent,
                objective=task.description or res.summary,
                grounded_data={"verified": res.ok, "software": software, "artifacts": res.artifacts, "notes": res.verification_notes},
                fallback_summary=res.summary,
                prior_reports=(context or {}).get("prior_reports"),
            )
            self._audit(task, intent, software, "CONFIRM", "completed" if res.ok else "failed", res.ok, res.summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if res.ok else MissionStatus.FAILED,
                summary=summary,
                findings=[{"software": software, "artifacts": res.artifacts, "notes": res.verification_notes, "analysis": detail}],
                actions_performed=[f"install_software_verified('{software}')"],
                passed=res.ok,
                evidence=res.verification_notes or [res.summary],
                permission_level=PermissionLevel.LEVEL_3_ELEVATED,
            )

        # 3. Blender Python (bpy) Script-First 3D Builder & Renderer
        if intent == "blender_script":
            goal = str(inputs.get("goal") or task.description or "3D model").strip()
            custom_script = inputs.get("script")
            launch_ui = bool(inputs.get("launch_ui", False))
            res = self.runner.execute_blender_task(
                goal=goal,
                workspace=workspace,
                custom_script=custom_script,
                launch_ui=launch_ui,
            )
            summary, detail = await self.brain.reason_and_synthesize(
                agent_id="dimitrescu",
                task_title=task.title,
                intent=intent,
                objective=goal,
                grounded_data={
                    "verified": res.ok,
                    "artifacts": res.artifacts,
                    "notes": res.verification_notes,
                    "stderr": res.stderr[:400],
                },
                fallback_summary=res.summary,
                prior_reports=(context or {}).get("prior_reports"),
            )
            self._audit(task, intent, goal, "AUTO", "completed" if res.ok else "failed", res.ok, res.summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if res.ok else MissionStatus.FAILED,
                summary=summary,
                findings=[{"artifacts": res.artifacts, "notes": res.verification_notes, "returncode": res.returncode, "analysis": detail}],
                actions_performed=[f"execute_blender_task('{goal[:60]}')"],
                passed=res.ok,
                evidence=res.verification_notes or [res.summary],
                permission_level=PermissionLevel.LEVEL_2_ROUTINE,
            )

        # 4. Scripted Practical Runner (real Android / Doc / Python — NEVER fake stubs!)
        if intent == "run_practical":
            from backend.skydive.doc_practical import (
                execute_document_practical,
                find_practical_document,
                generate_and_run_android_practical,
            )

            title = str(inputs.get("title") or task.title or "practical").strip()
            goal_text = str(inputs.get("goal") or inputs.get("instruction") or task.description or title).strip()
            code = str(inputs.get("code") or "").strip()
            target_plat = str(inputs.get("target_platform") or "").lower()
            is_android = ("android" in target_plat) or any(
                k in goal_text.lower() for k in ("android studio", "andriod studio", "android app", "apk", "andriod")
            )
            pm = getattr(self.brain, "provider_manager", None)

            if not code:
                matched_doc = find_practical_document(goal_text)
                if matched_doc is not None:
                    res = await execute_document_practical(
                        goal_text,
                        provider_manager=pm,
                        open_output=True,
                        explicit_doc_path=str(matched_doc),
                    )
                elif is_android:
                    res = await generate_and_run_android_practical(
                        goal_text,
                        provider_manager=pm,
                        open_output=True,
                    )
                else:
                    return self.build_result(
                        mission_id=task.mission_id,
                        task_id=task.task_id,
                        status=MissionStatus.FAILED,
                        summary=f"No executable code or matching practical document found for '{goal_text}'.",
                        passed=False,
                        evidence=["Refused fake stub execution (honest failure)"],
                        permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                    )
            else:
                res = self.runner.execute_python_practical(title=title, code=code, workspace=workspace)

            summary, detail = await self.brain.reason_and_synthesize(
                agent_id="dimitrescu",
                task_title=task.title,
                intent=intent,
                objective=task.description or res.summary,
                grounded_data={"verified": res.ok, "artifacts": res.artifacts, "stdout": res.stdout, "returncode": res.returncode, "notes": res.verification_notes},
                fallback_summary=res.summary,
                prior_reports=(context or {}).get("prior_reports"),
            )
            self._audit(task, intent, title, "AUTO", "completed" if res.ok else "failed", res.ok, res.summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if res.ok else MissionStatus.FAILED,
                summary=summary,
                findings=[{"artifacts": res.artifacts, "stdout": res.stdout, "returncode": res.returncode, "notes": res.verification_notes, "analysis": detail}],
                actions_performed=[f"run_practical('{title[:50]}')"],
                passed=res.ok,
                evidence=res.verification_notes or [res.summary],
                permission_level=PermissionLevel.LEVEL_2_ROUTINE,
            )

        # 4b. Autonomous Document Practical Runner (.docx/.txt/.md -> Excel / Android Studio / Python)
        if intent == "doc_practical":
            from backend.skydive.doc_practical import execute_document_practical

            goal = str(inputs.get("command") or inputs.get("document") or task.description or "").strip()
            explicit_doc = inputs.get("doc_path")
            res = await execute_document_practical(
                goal,
                provider_manager=getattr(self.brain, "provider_manager", None),
                open_output=bool(inputs.get("open_output", True)),
                explicit_doc_path=str(explicit_doc) if explicit_doc else None,
            )
            self._audit(task, intent, goal, "AUTO", "completed" if res.ok else "failed", res.ok, res.summary)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if res.ok else MissionStatus.FAILED,
                summary=res.summary,
                findings=[{"artifacts": res.artifacts, "notes": res.verification_notes}],
                actions_performed=[f"execute_document_practical('{goal[:50]}')"],
                passed=res.ok,
                evidence=res.verification_notes or [res.summary],
                permission_level=PermissionLevel.LEVEL_2_ROUTINE,
            )

        # 5. Live Skydive GUI Action (instant 0ms commands + offline Risk Gate + KillSwitch)
        if intent == "skydive_gui_action":
            instruction = str(inputs.get("command") or inputs.get("instruction") or task.description or "").strip()
            dry_run = bool(inputs.get("dry_run", False))
            target_el = str(inputs.get("target_element") or "")
            is_pw = bool(inputs.get("target_is_password", False))

            decision = evaluate_gui_command(
                instruction,
                target_element_name=target_el,
                target_is_password=is_pw,
                dry_run=dry_run,
            )
            if decision.verdict == "deny":
                self._audit(task, intent, instruction, "BLOCKED", "blocked", False, decision.reason)
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.BLOCKED,
                    summary=decision.reason,
                    passed=False,
                    evidence=[decision.reason],
                    permission_level=task.requested_permission_level,
                )

            if decision.verdict == "confirm" and not approved and not dry_run:
                staged = self.approval_manager.stage_system_approval(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    capability_id="sys.elevated_config",
                    permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                    exact_action=instruction,
                    expected_impact=decision.reason,
                    readonly_precheck="Skydive safety gate flagged irreversible or sensitive GUI keywords.",
                    agent_id="dimitrescu",
                )
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.AWAITING_APPROVAL,
                    summary=decision.reason,
                    findings=[{"confirmation_id": staged["confirmation_id"], "risk_words": list(decision.matched_risk_words)}],
                    passed=False,
                    evidence=[decision.reason, f"Approval staged: {staged['confirmation_id']}"],
                    approval_required=True,
                    next_action="Confirm GUI action via ADA ('yes proceed') before executing.",
                    permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                )

            exec_res = self.runner.execute_gui_command(instruction, dry_run=dry_run)
            if exec_res.get("status") == "needs_planner" and not dry_run:
                # Try the real-time closed-loop UIA AI planner before declaring honest failure
                try:
                    from backend.skydive.live_agent import skydive_live_session

                    live_res = await skydive_live_session.run_instruction(
                        instruction,
                        approved=approved,
                        allow_fast_path=False,
                    )
                    if live_res.get("status") == "awaiting_approval":
                        reason_ap = str(live_res.get("summary") or "Confirmation required.")
                        staged = self.approval_manager.stage_system_approval(
                            mission_id=task.mission_id,
                            task_id=task.task_id,
                            capability_id="sys.elevated_config",
                            permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                            exact_action=instruction,
                            expected_impact=reason_ap,
                            readonly_precheck="Skydive Live AI flagged a sensitive UI step.",
                            agent_id="dimitrescu",
                        )
                        return self.build_result(
                            mission_id=task.mission_id,
                            task_id=task.task_id,
                            status=MissionStatus.AWAITING_APPROVAL,
                            summary=reason_ap,
                            findings=[{"confirmation_id": staged["confirmation_id"], "live": live_res}],
                            passed=False,
                            evidence=[reason_ap, f"Approval staged: {staged['confirmation_id']}"],
                            approval_required=True,
                            next_action="Approve via ADA ('yes proceed') before continuing.",
                            permission_level=PermissionLevel.LEVEL_3_ELEVATED,
                        )
                    if live_res.get("ok"):
                        msg_ok = str(live_res.get("summary") or "Skydive Live completed the action.")
                        self._audit(task, intent, instruction, "AUTO", "completed", True, msg_ok)
                        return self.build_result(
                            mission_id=task.mission_id,
                            task_id=task.task_id,
                            status=MissionStatus.COMPLETED,
                            summary=msg_ok,
                            findings=[live_res],
                            actions_performed=list(live_res.get("actions") or [f"skydive_live('{instruction[:60]}')"]),
                            passed=True,
                            evidence=list(live_res.get("actions") or [msg_ok]),
                            permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                        )
                    exec_res["reason"] = str(live_res.get("summary") or exec_res.get("reason") or "")
                except Exception as live_exc:
                    exec_res["reason"] = f"{exec_res.get('reason', '')} (live planner error: {live_exc})"

            if exec_res.get("status") == "needs_planner":
                # Honest failure: observe screen for context, NEVER pretend an unexecuted GUI task succeeded!
                obs = self.runner.observe_screen()
                reason_msg = str(exec_res.get("reason") or "Unable to execute arbitrary GUI action reliably.")
                baseline = (
                    f"{reason_msg} Currently focused: '{obs.get('window_title') or 'Desktop'}' "
                    f"({obs.get('uia_count', 0)} UI elements visible)."
                )
                self._audit(task, intent, instruction, "AUTO", "failed", False, baseline)
                return self.build_result(
                    mission_id=task.mission_id,
                    task_id=task.task_id,
                    status=MissionStatus.FAILED,
                    summary=baseline,
                    findings=[{"observation": obs, "partial_actions": exec_res.get("actions", []), "reason": reason_msg}],
                    actions_performed=list(exec_res.get("actions") or []),
                    passed=False,
                    evidence=list(exec_res.get("evidence") or []) + [reason_msg],
                    permission_level=PermissionLevel.LEVEL_2_ROUTINE,
                )

            ok = bool(exec_res.get("ok"))
            msg = str(exec_res.get("summary") or exec_res.get("reason") or "GUI action finished.")
            actions_done = list(exec_res.get("actions") or [f"execute_gui_command('{instruction[:60]}')"])
            ev_list = list(exec_res.get("evidence") or [str(exec_res.get("command") or msg)])
            self._audit(task, intent, instruction, "AUTO", "completed" if ok else "failed", ok, msg)
            return self.build_result(
                mission_id=task.mission_id,
                task_id=task.task_id,
                status=MissionStatus.COMPLETED if ok else MissionStatus.FAILED,
                summary=msg,
                findings=[exec_res],
                actions_performed=actions_done,
                passed=ok,
                evidence=ev_list,
                permission_level=task.requested_permission_level,
            )

        msg = f"Unsupported DIMITRESCU intent '{intent}'."
        self._audit(task, intent, task.description, "BLOCKED", "blocked", False, msg)
        return self.build_result(
            mission_id=task.mission_id,
            task_id=task.task_id,
            status=MissionStatus.BLOCKED,
            summary=msg,
            passed=False,
            evidence=[msg],
            permission_level=task.requested_permission_level,
        )
