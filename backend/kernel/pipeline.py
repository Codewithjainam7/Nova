from backend.kernel.schema import KernelRequest, KernelResponse, KernelState
from backend.kernel.session import KernelSession
from backend.kernel.events import KernelEventBus, KernelEventType
from backend.agents.coordination.schema import AgentId, MissionStatus
from backend.core.logger import app_logger
from backend.core.di import di_container
import os
import time
import asyncio
import json
from typing import Any

_AWAY_BACKGROUND_TASKS: set[asyncio.Task] = set()


class KernelPipeline:
    """
    Orchestrates the synchronous or asynchronous flow between subsystems.
    Implements a fully autonomous execution loop with planning, execution, verification, and recovery.
    """
    def __init__(self, event_bus: KernelEventBus):
        self.event_bus = event_bus
        self._pending_open_files = {}
        self._pending_confirmations = {}

    async def _stream_progress(self, session: KernelSession, message: str):
        """Phase 8: Progress Streaming"""
        # Send a WebSocket payload. The exact format depends on how main.py handles it,
        # but here we emit an event that main.py could listen to, or we just rely on KernelEventType.
        await self.event_bus.publish(KernelEventType.STREAM_CHUNK, {"session_id": session.session_id, "content": message})

    async def _speak_if_voice(self, is_voice: bool, voice: Any, text: str):
        """Sanitize markdown/paths and play TTS only when invoked from voice input."""
        if not (is_voice and voice):
            return
        import re as _re
        app_logger.info("Routing to VoiceEngine for TTS")
        tts_text = _re.sub(r"```[\s\S]*?```", "", text or "")
        tts_text = _re.sub(r"https?://\S+", "", tts_text)
        tts_text = _re.sub(r"[A-Za-z]:\\[^\s`\"']+", "the folder", tts_text)
        tts_text = _re.sub(r"[`*_#]", "", tts_text)
        tts_text = " ".join(tts_text.split()).strip() or "Done, Boss."
        audio_out = await voice.manager.tts.synthesize(tts_text)
        await voice.manager.player.play(audio_out)

    def _build_offline_chat_fallback(
        self,
        user_intent: str,
        execution_context: str,
        memory: Any,
        err: Exception,
    ) -> str:
        """Graceful local response when all cloud/local LLM providers fail (e.g. 429 RPD exhaustion)."""
        from backend.security.activity_audit import is_laptop_activity_query, inspect_laptop_activity

        if is_laptop_activity_query(user_intent):
            return inspect_laptop_activity(query=user_intent)["summary_text"]

        # Only surface retrieved memory lines that are genuinely relevant to the user's message
        q_low = (user_intent or "").lower()
        internal_rule_markers = (
            "always default to whatsapp",
            "never attempt to launch mobile apps",
            "maintain a natural, warm",
            "resolve whatsapp groups by ascii",
            "- name:",
            "- preferred tone:",
            "- primary devices:",
            "- primary apps:",
        )
        asking_messaging = any(k in q_low for k in ("whatsapp", "instagram", "insta", "telegram", "message", "msg", "group", "reply", "tone"))
        asking_profile = any(k in q_low for k in ("my name", "who am i", "my device", "my phone", "my laptop model", "my apps", "my profile"))
        mem_lines: list[str] = []
        if execution_context and q_low and not set(q_low.strip()) <= {"?", "!"}:
            for ln in execution_context.splitlines():
                s = ln.strip()
                if not (s.startswith("- ") or "[Recall]" in s):
                    continue
                s_low = s.lower()
                if not asking_messaging and any(m in s_low for m in internal_rule_markers[:4]):
                    continue
                if not asking_profile and any(s_low.startswith(m) for m in internal_rule_markers[4:]):
                    continue
                mem_lines.append(s)
                if len(mem_lines) >= 4:
                    break

        note_parts = [
            "All configured cloud LLM providers (Groq, Gemini, OpenRouter) have hit their current API rate/quota limits and local Ollama is not active.",
        ]
        if mem_lines:
            note_parts.append("Relevant local memory entries:\n" + "\n".join(mem_lines))
        else:
            note_parts.append(
                "Local commands still work right now:\n"
                "- Check laptop status / battery / disk / running apps\n"
                "- Open settings and check for updates\n"
                "- Did anyone use my laptop in my absence\n"
                "- Take screenshot / webcam photo / lock laptop\n"
                "- Open/control apps & Notepad, terminal themes, and ADB phone controls"
            )
        app_logger.warning(f"[Pipeline] Using offline chat fallback after provider error: {err}")
        return "\n\n".join(note_parts)

    async def execute(self, session: KernelSession, request: KernelRequest) -> KernelResponse:
        try:
            # 0. Resolve Subsystems via DI
            from backend.planner.core import PlannerCore
            from backend.memory.core import MemoryEngine
            from backend.providers.core import AIProviderManager
            from backend.browser.core import BrowserEngine
            from backend.desktop.core import DesktopEngine
            from backend.vision.core import VisionEngine
            from backend.voice.core import VoiceEngine
            from backend.verification.core import VerificationManager
            from backend.providers.schema import GenerationRequest, Message, Role, ProviderType

            if not di_container.resolve(PlannerCore):
                from backend.core.di import bootstrap_di
                bootstrap_di()

            planner = di_container.resolve(PlannerCore)
            memory = di_container.resolve(MemoryEngine)
            provider_manager = di_container.resolve(AIProviderManager)
            browser = di_container.resolve(BrowserEngine)
            desktop = di_container.resolve(DesktopEngine)
            vision = di_container.resolve(VisionEngine)
            voice = di_container.resolve(VoiceEngine)
            verification = di_container.resolve(VerificationManager)
            user_intent = request.user_input

            # Get connected services for context (only if query mentions external services)
            from backend.services.api_manager import APIManager
            from backend.services.api_registry import API_REGISTRY
            from backend.chat.core import ChatSystem

            api_manager = APIManager()
            chat_sys = di_container.resolve(ChatSystem)

            connected_services = []
            service_keywords = ["email", "gmail", "spotify", "music", "calendar", "inbox", "mail"]
            if any(k in user_intent.lower() for k in service_keywords):
                for key, meta in API_REGISTRY.items():
                    if api_manager.authenticate(key):
                        connected_services.append(meta.service_name)

            execution_context = f"Currently Authenticated Services: {', '.join(connected_services)}\n" if connected_services else ""

            # Inject Recent Conversation History
            conv = None
            history_str = ""
            if chat_sys and hasattr(chat_sys, 'manager') and chat_sys.manager:
                try:
                    conv = chat_sys.manager.store.get_conversation(request.conversation_id)
                except Exception:
                    pass
            if conv and conv.messages:
                prior_msgs = [m for m in conv.messages if m.content and m.content.strip() and m.content != user_intent][-8:]
                if prior_msgs:
                    history_str = "\n".join([f"[{'User' if m.type.name == 'USER' else 'ADA'}]: {m.content}" for m in prior_msgs])
                    execution_context += f"\nRecent Conversation History:\n{history_str}\n"

            # 1. Voice STT
            is_voice = request.metadata.get('is_voice', False)
            audio_bytes = request.metadata.get('audio_bytes', None)
            if is_voice and audio_bytes and voice:
                user_intent = await voice.manager.stt.transcribe(audio_bytes)
                app_logger.info(f"Voice transcript: {user_intent}")

            # 1.5. Follow-up ActionGuard Confirm / Reject + Open / Apply Handler + Undo Handler
            conv_key = getattr(request, "conversation_id", None) or "default"
            q_follow = user_intent.lower().strip().rstrip(".!?")

            # Multi-step & single-step reversible Undo fast-path
            import re as _undo_re
            multi_undo_m = _undo_re.match(r"^(?:ada\s+)?(?:undo|revert|rollback)\s+(?:the\s+)?last\s+(\d+)\s+steps?$", q_follow)
            is_undo_req = (
                not q_follow.startswith(("how ", "what ", "why ", "when ", "can i ", "explain ", "tell me "))
                and (
                    bool(multi_undo_m)
                    or q_follow in {
                        "undo", "undo that", "undo last action", "ada undo that",
                        "revert that", "revert last action", "rollback that",
                    }
                    or bool(_undo_re.match(
                        r"^(?:hey\s+ada[,:\s]+|ada[,:\s]+|please\s+)?(?:undo|revert|rollback)\s+(?:the\s+)?(?:last|previous|recent|colour|color|theme|terminal|wallpaper|background|setting|file|action|change|it|that)\b",
                        q_follow,
                    ))
                )
            )
            if is_undo_req:
                from backend.kernel.undo_manager import undo_manager
                step_cnt = int(multi_undo_m.group(1)) if multi_undo_m else 1
                undo_res = await asyncio.to_thread(undo_manager.undo_steps, step_cnt)
                reply_txt = undo_res.get("message", "Undo finished.")
                await self.event_bus.publish(KernelEventType.ACTION_UNDONE, undo_res)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=reply_txt,
                )

            # Phase 4 Fast-Paths: Workflow Control & Macro-to-Skill Recorder
            if q_follow in {"stop workflow", "cancel workflow", "pause workflow", "ada stop workflow"}:
                from backend.kernel.workflow_engine import workflow_engine
                cancelled_wf = workflow_engine.request_cancel()
                reply_txt = (
                    f"Stopped workflow checkpoint `{cancelled_wf.workflow_id}`, Boss."
                    if cancelled_wf
                    else "No active workflow checkpoint is currently running, Boss."
                )
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=reply_txt)

            if any(k in q_follow for k in ("learn this workflow", "start recording workflow", "start learning workflow", "record this macro")):
                from backend.capabilities.macro_recorder import macro_recorder
                wf_name = q_follow.replace("learn this workflow", "").replace("start recording workflow", "").replace("start learning workflow", "").strip() or "learned_workflow"
                rec_res = macro_recorder.start_recording(wf_name)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=rec_res.get("message", "Recording started."))

            if any(k in q_follow for k in ("stop learning", "stop recording workflow", "finish learning workflow", "save recorded workflow")):
                from backend.capabilities.macro_recorder import macro_recorder
                syn_res = await macro_recorder.stop_and_synthesize(provider_manager=provider_manager)
                msg = syn_res.get("message") or f"Compiled skill status: {syn_res.get('status')}"
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=msg)

            # Phase 5 Fast-Paths: Workspace Profile Snapshot/Restore & Ghost Scribe
            if any(k in q_follow for k in ("save my workspace", "save coding workspace", "snapshot my workspace")):
                from backend.services.workspace_profiles import workspace_profiles
                wp = workspace_profiles.save_profile(name="coding", capture_live=True)
                msg = f"Saved coding workspace snapshot ({len(wp['profile'].get('ide_paths', []))} IDE paths, {len(wp['profile'].get('urls', []))} safe URLs), Boss."
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=msg)

            if any(k in q_follow for k in ("restore my dev workspace", "restore my development workspace", "restore my coding workspace", "load my coding setup", "restore workspace")):
                from backend.services.workspace_profiles import workspace_profiles
                res_wp = await asyncio.to_thread(workspace_profiles.restore_profile, "coding")
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=res_wp.get("message", "Done."))

            if any(k in q_follow for k in ("start ghost scribe", "arm ghost scribe", "enable ghost scribe")):
                from backend.voice.ghost_scribe import ghost_scribe
                ghost_scribe.start()
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content="Ghost Scribe RAM-only 60s audio ring buffer is now active, Boss.")

            if any(k in q_follow for k in ("stop ghost scribe", "clear ghost scribe", "disable ghost scribe")):
                from backend.voice.ghost_scribe import ghost_scribe
                ghost_scribe.stop(clear_on_stop=True)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content="Ghost Scribe stopped and RAM audio buffer cleared, Boss.")

            if any(k in q_follow for k in ("what did i just miss", "what did they just say", "summarize recent audio", "ghost scribe summary")):
                from backend.voice.ghost_scribe import ghost_scribe
                sc_res = await ghost_scribe.summarize_recent(provider_manager=provider_manager)
                msg = sc_res.get("summary") or sc_res.get("message") or "No recent audio summary available."
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=msg)

            # Phase 3 Fast-Paths: Snap-to-PC, Find My Phone, Recall Search/Pause, Error Co-Pilot, Clipboard Sync
            if any(k in q_follow for k in ("grab my last photo", "grab my latest photo", "grab last photo", "grab my latest screenshot", "grab last screenshot")):
                from backend.devices.clipboard_bridge import clipboard_bridge
                kind = "screenshot" if "screenshot" in q_follow else "photo"
                snap_res = await clipboard_bridge.grab_latest_phone_media(kind=kind, extract_ocr=True)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=snap_res.get("message", "Done."))

            if any(k in q_follow for k in ("find my phone", "ring my phone", "where is my phone")):
                from backend.devices.clipboard_bridge import clipboard_bridge
                ring_res = await asyncio.to_thread(clipboard_bridge.find_my_phone)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=ring_res.get("message", "Done."))

            if "sync clipboard" in q_follow or "send clipboard to phone" in q_follow:
                from backend.devices.clipboard_bridge import clipboard_bridge
                cb_res = await asyncio.to_thread(clipboard_bridge.sync_windows_to_phone)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=cb_res.get("message", "Synced."))

            if "pause recall" in q_follow or "stop recall" in q_follow:
                from backend.context.window_observer import window_observer
                window_observer.pause(True)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content="Paused window-change Recall capture, Boss.")

            if "resume recall" in q_follow or "start recall" in q_follow:
                from backend.context.window_observer import window_observer
                window_observer.pause(False)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content="Resumed privacy-filtered window-change Recall, Boss.")

            if any(k in q_follow for k in ("what error did i see", "which github repo", "what was i working on earlier", "search recall")):
                from backend.context.window_observer import window_observer
                hits = window_observer.search_recall(user_intent, limit=4)
                if hits:
                    bullets = "\n".join([f"• [{h['process_name'] or 'app'}] **{h['window_title']}**: {h['snippet'][:140]}" for h in hits])
                    reply_txt = f"Here is what I found in your encrypted Recall history, Boss:\n\n{bullets}"
                else:
                    reply_txt = "No matching Recall snapshots were found for that query yet, Boss."
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=reply_txt)

            # Voice Away Guard: Arm (with optional ETA & safe ongoing work continuation) & Early/Late Return Debrief
            from backend.core.away_mode import away_mode_manager, parse_away_arm_command, is_away_return_command
            from backend.security.tamper_notifier import tamper_notifier

            if is_away_return_command(user_intent):
                from backend.agents.orchestrator import ADAOrchestrator
                orch_ret = di_container.resolve(ADAOrchestrator)
                debrief = await asyncio.to_thread(
                    away_mode_manager.disarm_with_debrief,
                    orchestrator=orch_ret,
                )
                reply_txt = debrief.get("summary_text") or "Welcome back, Boss. Away Guard is now disarmed."
                try:
                    from backend.main import events_ws_manager
                    await events_ws_manager.broadcast(json.dumps({
                        "type": "AWAY_MODE_CHANGED",
                        "payload": away_mode_manager.get_state().model_dump(),
                    }))
                except Exception:
                    pass
                await self._speak_if_voice(is_voice, voice, reply_txt)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                try:
                    from backend.memory.tiered_memory import tiered_memory
                    tiered_memory.index_conversation_turn("user", user_intent, session_id=session.session_id)
                    tiered_memory.index_conversation_turn("assistant", reply_txt, session_id=session.session_id)
                except Exception:
                    pass
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=reply_txt,
                    metrics={"away_debrief": debrief},
                )

            arm_cfg = parse_away_arm_command(user_intent)
            if arm_cfg is not None:
                from backend.agents.orchestrator import ADAOrchestrator
                from backend.agents.coordination.schema import ToolScope
                orch_aw = di_container.resolve(ADAOrchestrator)
                if orch_aw is None:
                    orch_aw = ADAOrchestrator()
                    di_container.register_singleton(ADAOrchestrator, orch_aw)

                ws_snap_name = None
                try:
                    from backend.services.workspace_profiles import workspace_profiles
                    wp = await asyncio.to_thread(workspace_profiles.save_profile, "away_resume", True)
                    ws_snap_name = (wp.get("profile") or {}).get("name", "away_resume")
                except Exception:
                    pass

                continued_ids = []
                skipped_notes = []
                if arm_cfg.get("continue_work"):
                    try:
                        candidates = orch_aw.mission_store.list_missions(limit=15)
                        for m_rec in candidates:
                            if m_rec.status not in (MissionStatus.PAUSED, MissionStatus.PLANNING):
                                continue
                            has_pending_ap = any(ap.status == "pending" for ap in m_rec.approval_requests)
                            unsafe_tasks = [
                                t for t in m_rec.tasks
                                if t.status != MissionStatus.COMPLETED
                                and (
                                    t.requested_permission_level.value >= 3
                                    or ToolScope.GUI_CONTROL in t.required_tools
                                    or ToolScope.SOFTWARE_INSTALL in t.required_tools
                                )
                            ]
                            if has_pending_ap or unsafe_tasks:
                                skipped_notes.append(f"`{m_rec.mission_id}` (needs approval/active screen)")
                                continue
                            if m_rec.tasks:
                                continued_ids.append(m_rec.mission_id)
                                _t = asyncio.create_task(orch_aw.resume_mission(m_rec.mission_id))
                                _AWAY_BACKGROUND_TASKS.add(_t)
                                _t.add_done_callback(_AWAY_BACKGROUND_TASKS.discard)
                    except Exception as ae:
                        app_logger.debug(f"[AwayGuard] Mission continuation check skipped: {ae}")

                away_state = away_mode_manager.enable(
                    note=arm_cfg.get("note", ""),
                    eta_minutes=arm_cfg.get("eta_minutes"),
                    armed_guard=True,
                    continued_missions=continued_ids,
                    workspace_snapshot=ws_snap_name,
                )
                locked_now = False
                if arm_cfg.get("should_lock"):
                    try:
                        import ctypes, sys
                        if sys.platform == "win32":
                            await asyncio.to_thread(ctypes.windll.user32.LockWorkStation)
                            locked_now = True
                    except Exception:
                        pass

                try:
                    from backend.main import events_ws_manager
                    await events_ws_manager.broadcast(json.dumps({
                        "type": "AWAY_MODE_CHANGED",
                        "payload": away_state.model_dump(),
                    }))
                except Exception:
                    pass

                eta_txt = (
                    f"ETA: **{arm_cfg['eta_minutes']:g} min** (I will stay armed even if you return late, and disarm whenever you say **\"I'm back\"** — early or late)."
                    if arm_cfg.get("eta_minutes") is not None
                    else "No ETA set — I will stay armed until you say **\"I'm back\"**."
                )
                ch_list = tamper_notifier.configured_channels()
                alert_txt = (
                    f"Phone tamper alerts: **ACTIVE** via `{', '.join(ch_list)}`."
                    if ch_list
                    else "Phone tamper alerts: **logging locally** (add `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` to `.env` for instant free Telegram push alerts)."
                )
                lines = [
                    "Away Guard is now **ARMED**, Boss.",
                    eta_txt,
                    alert_txt,
                    "Note: keep the PC powered on and awake so local monitoring and background tasks continue.",
                ]
                if locked_now:
                    lines.append("Windows Workstation has been **locked**.")
                if ws_snap_name:
                    lines.append(f"Workspace snapshot saved (`{ws_snap_name}`).")
                if continued_ids:
                    lines.append(f"Continuing safe background mission(s): {', '.join(f'`{mid}`' for mid in continued_ids)}.")
                if skipped_notes:
                    lines.append(f"Held safely for your return: {', '.join(skipped_notes)}.")
                reply_txt = "\n".join(lines)

                await self._speak_if_voice(is_voice, voice, reply_txt)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                try:
                    from backend.memory.tiered_memory import tiered_memory
                    tiered_memory.index_conversation_turn("user", user_intent, session_id=session.session_id)
                    tiered_memory.index_conversation_turn("assistant", reply_txt, session_id=session.session_id)
                except Exception:
                    pass
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=reply_txt,
                    metrics={"away_mode": away_state.model_dump()},
                )

            # Local Absence / Tamper / Laptop Activity Fast-Path (zero cloud LLM dependency)
            from backend.security.activity_audit import is_laptop_activity_query, inspect_laptop_activity
            if is_laptop_activity_query(user_intent):
                audit_res = await asyncio.to_thread(inspect_laptop_activity, user_intent)
                reply_txt = audit_res.get("summary_text") or "No recent local activity records found, Boss."
                try:
                    from backend.database.action_log import action_audit_log
                    action_audit_log.log_action(
                        execution_id=session.session_id,
                        task_id="laptop_activity_audit",
                        intent="laptop_activity_audit",
                        app="security",
                        entity=user_intent[:120],
                        risk_tier="AUTO",
                        status="verified",
                        verification_status="VERIFIED",
                        output_summary=reply_txt[:240],
                    )
                except Exception:
                    pass
                await self._speak_if_voice(is_voice, voice, reply_txt)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                try:
                    from backend.memory.tiered_memory import tiered_memory
                    tiered_memory.index_conversation_turn("user", user_intent, session_id=session.session_id)
                    tiered_memory.index_conversation_turn("assistant", reply_txt, session_id=session.session_id)
                except Exception:
                    pass
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=reply_txt)

            # Real Windows Update Install/Check (Software + Drivers) & Offline Laptop Controls Fast-Path
            from backend.desktop.windows_maintenance import (
                check_windows_updates,
                close_desktop_app,
                format_network_status_text,
                format_recent_files_text,
                format_time_date_text,
                format_update_install_status,
                handle_brightness_command,
                handle_media_command,
                handle_volume_command,
                is_brightness_command,
                is_close_app_command,
                is_install_updates_command,
                is_media_command,
                is_network_status_query,
                is_recent_files_query,
                is_time_date_query,
                is_update_progress_query,
                is_volume_command,
                is_wake_screen_command,
                is_windows_update_query,
                read_update_install_status,
                should_open_settings_for_updates,
                start_windows_updates_install,
                try_safe_math,
                wake_screen,
            )
            local_fast_reply: Optional[str] = None
            if is_wake_screen_command(user_intent):
                _, local_fast_reply = await asyncio.to_thread(wake_screen)
            elif is_update_progress_query(user_intent):
                data = await asyncio.to_thread(read_update_install_status)
                local_fast_reply = format_update_install_status(data)
            elif is_install_updates_command(user_intent):
                inst_res = await asyncio.to_thread(start_windows_updates_install, True, True)
                local_fast_reply = inst_res.get("summary_text") or "Triggered Windows Update installation."
            elif is_windows_update_query(user_intent):
                open_ui = should_open_settings_for_updates(user_intent)
                upd_res = await asyncio.to_thread(check_windows_updates, open_ui, True, 35.0)
                local_fast_reply = upd_res.get("summary_text") or "Windows Update check completed."
            elif is_network_status_query(user_intent):
                local_fast_reply = await asyncio.to_thread(format_network_status_text)
            elif is_volume_command(user_intent):
                local_fast_reply = await asyncio.to_thread(handle_volume_command, user_intent)
            elif is_brightness_command(user_intent):
                local_fast_reply = await asyncio.to_thread(handle_brightness_command, user_intent)
            elif is_media_command(user_intent):
                local_fast_reply = await asyncio.to_thread(handle_media_command, user_intent)
            elif is_recent_files_query(user_intent):
                local_fast_reply = await asyncio.to_thread(format_recent_files_text, user_intent)
            elif is_time_date_query(user_intent):
                local_fast_reply = format_time_date_text()
            elif is_close_app_command(user_intent):
                local_fast_reply = await asyncio.to_thread(close_desktop_app, user_intent)
            else:
                local_fast_reply = try_safe_math(user_intent)

            if local_fast_reply is not None:
                await self._speak_if_voice(is_voice, voice, local_fast_reply)
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=local_fast_reply,
                )

            if any(k in q_follow for k in ("why is this failing", "fix this error", "what is this error")):
                from backend.vision.screen_vision import analyze_active_window_error
                cop = await analyze_active_window_error(provider_manager=provider_manager)
                ans = cop.get("answer", "Could not detect an error.")
                if cop.get("copyable_command"):
                    ans += f"\nCopyable Fix: `{cop['copyable_command']}`"
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(request_id=request.request_id, session_id=session.session_id, status=KernelState.COMPLETED, content=ans)

            # Check pending ActionGuard confirmation
            from backend.core.permissions import permission_manager, ActionTier
            pending_conf = self._pending_confirmations.get(conv_key) or self._pending_confirmations.get("_latest")
            if pending_conf and pending_conf.get("status") == "pending":
                yes_confirm = q_follow in {
                    "yes", "yeah", "yep", "sure", "ok", "okay", "confirm", "approve",
                    "approve it", "approve this", "yes approve", "do it", "go ahead",
                    "proceed", "yes proceed", "yes, proceed", "send it", "yes send it", "yes delete",
                }
                no_confirm = q_follow in {"no", "nope", "nah", "cancel", "cancel it", "no cancel", "stop", "abort", "dont", "don't", "reject", "deny"}
                if yes_confirm or no_confirm:
                    resolved = permission_manager.resolve_confirmation(pending_conf["confirmation_id"], approved=yes_confirm, conversation_id=conv_key)
                    self._pending_confirmations.pop(conv_key, None)
                    self._pending_confirmations.pop("_latest", None)
                    if not yes_confirm:
                        reply_txt = "Understood, Boss. Cancelled that action cleanly."
                        session.update_state(KernelState.COMPLETED)
                        await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                        return KernelResponse(
                            request_id=request.request_id,
                            session_id=session.session_id,
                            status=KernelState.COMPLETED,
                            content=reply_txt,
                        )
                    # Execute confirmed staged task immediately
                    from backend.planner.schema import Task
                    staged_task = Task(**resolved["task"])
                    staged_task.action_metadata["_confirmed"] = True
                    from backend.kernel.capability_router import CapabilityRouter
                    from backend.devices.core import DeviceManager
                    cap_r = CapabilityRouter(api_manager=api_manager, browser_engine=browser, desktop_engine=desktop, device_manager=DeviceManager())
                    ok_exec = await cap_r.route_task(staged_task)
                    out_txt = staged_task.action_metadata.get("execution_output") or ("Done, Boss." if ok_exec else "Action failed during execution.")
                    from backend.database.action_log import action_audit_log
                    undo_meta = staged_task.action_metadata.get("undo_data") or {}
                    action_audit_log.log_action(
                        execution_id=session.session_id,
                        task_id=staged_task.task_id,
                        intent=str(staged_task.action_metadata.get("intent", "")),
                        app=str(staged_task.action_metadata.get("app", "")),
                        entity=str(staged_task.action_metadata.get("entity", "")),
                        risk_tier=resolved.get("tier", "CONFIRM"),
                        status="verified" if ok_exec else "failed",
                        verification_status="SUCCESS" if ok_exec else "FAILED",
                        output_summary=str(out_txt),
                        undo_type=undo_meta.get("undo_type"),
                        undo_payload=undo_meta if undo_meta else None,
                    )
                    session.update_state(KernelState.COMPLETED)
                    await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                    return KernelResponse(
                        request_id=request.request_id,
                        session_id=session.session_id,
                        status=KernelState.COMPLETED,
                        content=str(out_txt),
                    )

            # Check pending Three-Agent Mission elevated approval (e.g. WESKER Level 3 actions)
            yes_mission_tokens = {
                "yes", "yeah", "yep", "sure", "ok", "okay", "confirm", "approve",
                "approve it", "approve this", "yes approve", "do it", "go ahead",
                "proceed", "yes proceed", "yes, proceed",
            }
            no_mission_tokens = {
                "no", "nope", "nah", "cancel", "cancel it", "no cancel",
                "stop", "abort", "dont", "don't", "reject", "deny",
            }
            if q_follow in (yes_mission_tokens | no_mission_tokens):
                from backend.agents.orchestrator import ADAOrchestrator
                orch_m = di_container.resolve(ADAOrchestrator)
                if orch_m is None:
                    orch_m = ADAOrchestrator()
                    di_container.register_singleton(ADAOrchestrator, orch_m)
                pending_mission = None
                pending_ap = None
                for m_rec in orch_m.mission_store.list_missions(limit=10):
                    if m_rec.status == MissionStatus.AWAITING_APPROVAL:
                        ap_rec = next((a for a in m_rec.approval_requests if a.status == "pending"), None)
                        if ap_rec:
                            pending_mission = m_rec
                            pending_ap = ap_rec
                            break
                if pending_mission and pending_ap:
                    is_approved = q_follow in yes_mission_tokens
                    await self._stream_progress(session, f"Resolving approval for mission {pending_mission.mission_id}...")
                    prev_report_count = len(pending_mission.specialist_reports)
                    updated_m = await orch_m.resolve_approval(
                        mission_id=pending_mission.mission_id,
                        approval_id=pending_ap.approval_id,
                        approved=is_approved,
                        resolved_by="user",
                    )
                    spoken_segments = []
                    req_agent = (pending_ap.requested_by_agent or "ada").strip().lower()
                    if not is_approved:
                        cancel_line = f"Approval rejected for `{pending_ap.action_description}`. No changes were applied."
                        reply_txt = f"Mission `{pending_mission.mission_id}` (`REJECTED`):\n• **[{req_agent.upper()}]**: {cancel_line}"
                        spoken_segments = [{"agent": req_agent, "text": f"Approval rejected. {pending_ap.action_description} has been cancelled."}]
                    elif updated_m:
                        new_reports = updated_m.specialist_reports[prev_report_count:] or updated_m.specialist_reports
                        lines = [f"Mission `{updated_m.mission_id}` ({updated_m.status.value.upper()} • tier `{updated_m.completion_tier.value}`):"]
                        for rep in new_reports:
                            ag_k = str(rep.agent or req_agent).strip().lower()
                            lines.append(f"• **[{rep.agent}]** ({rep.status}): {rep.summary}")
                            if rep.summary:
                                spoken_segments.append({"agent": ag_k, "text": rep.summary})
                        if not spoken_segments:
                            sum_txt = (updated_m.final_report or {}).get("summary_text") or updated_m.error or "Approved task finished."
                            lines.append(sum_txt)
                            spoken_segments.append({"agent": req_agent, "text": sum_txt})
                        reply_txt = "\n".join(lines)
                    else:
                        reply_txt = "Could not locate pending mission approval to resolve."
                        spoken_segments = [{"agent": "ada", "text": reply_txt}]

                    session.update_state(KernelState.COMPLETED)
                    await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                    return KernelResponse(
                        request_id=request.request_id,
                        session_id=session.session_id,
                        status=KernelState.COMPLETED,
                        content=reply_txt,
                        metrics={
                            "spoken_segments": spoken_segments,
                            "agent_voice": spoken_segments[0]["agent"] if len(spoken_segments) == 1 else "multi",
                        },
                    )

            pending_file = self._pending_open_files.get(conv_key) or self._pending_open_files.get("_latest")
            if pending_file:
                yes_open = q_follow in {
                    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "please",
                    "open", "open it", "open that", "open file", "open the file",
                    "yes open it", "yes please", "yes open", "show me", "show it",
                    "go ahead", "do it", "han", "ha", "karde", "open the collage", "yes open the file"
                }
                apply_wp = q_follow in {
                    "set it as wallpaper", "set as wallpaper", "apply it", "apply wallpaper",
                    "make it my wallpaper", "put it as wallpaper", "put as wallpaper"
                }
                no_skip = q_follow in {"no", "nope", "nah", "no thanks", "not now", "leave it", "dont", "don't"}

                if yes_open or apply_wp or no_skip:
                    self._pending_open_files.pop(conv_key, None)
                    self._pending_open_files.pop("_latest", None)
                    if yes_open:
                        if os.path.exists(pending_file):
                            await asyncio.to_thread(os.startfile, pending_file)
                            reply_txt = "Opening it for you now, Boss."
                        else:
                            reply_txt = "That file seems to have moved or been deleted, Boss."
                    elif apply_wp:
                        if os.path.exists(pending_file) and pending_file.lower().endswith((".jpg", ".jpeg", ".png")):
                            import ctypes
                            abs_p = os.path.abspath(pending_file)
                            await asyncio.to_thread(ctypes.windll.user32.SystemParametersInfoW, 20, 0, abs_p, 3)
                            reply_txt = "Done, Boss. Applied it as your desktop wallpaper."
                        else:
                            reply_txt = "I couldn't apply that file as a wallpaper, Boss."
                    else:
                        reply_txt = "Got it, Boss. Keeping it saved cleanly for later."

                    if is_voice and voice:
                        try:
                            audio_out = await voice.manager.tts.synthesize(reply_txt)
                            await voice.manager.player.play(audio_out)
                        except Exception:
                            pass
                    session.update_state(KernelState.COMPLETED)
                    await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                    return KernelResponse(
                        request_id=request.request_id,
                        session_id=session.session_id,
                        status=KernelState.COMPLETED,
                        content=reply_txt
                    )

            # Three-Agent Specialist Delegation & Voice Fast-Path (ADA -> LEON / WESKER)
            import re as _agent_re
            raw_clean = user_intent.strip()
            norm_term_low = _agent_re.sub(
                r"\b(?:temrinal|terimnal|termial|terminl)\b", "terminal", raw_clean.lower(), flags=_agent_re.IGNORECASE
            )
            norm_term_low = _agent_re.sub(
                r"\b(?:bakcground|backgorund|backgroung|backgroud)\b", "background", norm_term_low, flags=_agent_re.IGNORECASE
            )
            norm_term_low = _agent_re.sub(r"\bbg\b", "background", norm_term_low, flags=_agent_re.IGNORECASE)
            both_spec_m = _agent_re.match(
                r"^(?:hey\s+ada[,:\s]+|ada[,:\s]+)?(?:ask|tell|have|let|make|test)\s+(?:leon\s+and\s+wesker|wesker\s+and\s+leon|all\s+(?:agents?|specialists?)|both\s+(?:agents?|specialists?))\b(.*)$",
                raw_clean,
                flags=_agent_re.IGNORECASE,
            )
            single_say_m = None if both_spec_m else _agent_re.match(
                r"^(?:hey\s+ada[,:\s]+|ada[,:\s]+)?(?:ask|tell|have|let|make)\s+(leon|wesker|(?:lady\s+)?dimitrescu|(?:lady\s+)?dimistreu|alcina)\s+(?:to\s+)?(?:say|speak|read|talk)\b[\s:,-]*(.*)$",
                raw_clean,
                flags=_agent_re.IGNORECASE,
            )
            single_task_m = None if (both_spec_m or single_say_m) else _agent_re.match(
                r"^(?:hey\s+ada[,:\s]+|ada[,:\s]+)?(?:(?:ask|tell|have|let|assign)\s+(leon|wesker|(?:lady\s+)?dimitrescu|(?:lady\s+)?dimistreu|alcina)\s+(?:to\s+)?|(leon|wesker|(?:lady\s+)?dimitrescu|(?:lady\s+)?dimistreu|alcina)[,:\s]+(?!is\b|was\b|what\b|why\b|how\b)|run\s+(?:a\s+)?(?:(?:three|four)[- ]agent\s+)?mission\s+(?:to|for)?\s*)([\s\S]+)$",
                raw_clean,
                flags=_agent_re.IGNORECASE,
            )
            from backend.agents.orchestrator.ada import classify_auto_specialist_route
            auto_specialist = None if (both_spec_m or single_say_m or single_task_m) else classify_auto_specialist_route(raw_clean)
            is_skydive_intent = (
                not (both_spec_m or single_say_m or single_task_m)
                and (
                    auto_specialist == "dimitrescu"
                    or (
                        not norm_term_low.startswith(("how ", "what ", "why ", "when ", "explain ", "tell me "))
                        and (
                            bool(_agent_re.search(r"\b(?:skydive|blender|3d\s+car|3d\s+model|bpy)\b", norm_term_low))
                            or (
                                bool(_agent_re.search(r"\b(?:open|launch|start)\s+(?:notepad|notpad|calculator|calc)\b", norm_term_low))
                                and bool(_agent_re.search(r"\b(?:and|then)\b", norm_term_low))
                            )
                            or (
                                bool(_agent_re.search(r"\b(?:practical|lab\s+assignment)\b", norm_term_low))
                                and bool(_agent_re.search(r"\b(?:run|do|make|create|build|write|automate)\b", norm_term_low))
                            )
                        )
                    )
                )
            )
            is_direct_terminal_custom = (
                not (both_spec_m or single_say_m or single_task_m)
                and not norm_term_low.startswith(("how ", "what ", "why ", "when ", "explain ", "tell me ", "can wesker "))
                and not any(u in norm_term_low for u in ("undo", "revert", "rollback"))
                and any(t in norm_term_low for t in ("terminal", "console", "command prompt", "cmd", "powershell"))
                and any(a in norm_term_low for a in (
                    "theme", "colour", "color", "background", "wallpaper", "image", "img",
                    "photo", "pic", "picture", "opacity", "transparent", "font", "foreground",
                    "great looking", "look better", "look great",
                ))
            )

            if both_spec_m or single_say_m or single_task_m or is_direct_terminal_custom or is_skydive_intent or auto_specialist:
                from backend.agents.orchestrator import ADAOrchestrator
                orch = di_container.resolve(ADAOrchestrator)
                if orch is None:
                    orch = ADAOrchestrator()
                    di_container.register_singleton(ADAOrchestrator, orch)

                def _canon_ag(raw_name: str) -> str:
                    low_n = (raw_name or "").strip().lower()
                    if any(k in low_n for k in ("dimitrescu", "dimistreu", "alcina")):
                        return "dimitrescu"
                    return low_n

                spoken_segments = []
                if single_say_m:
                    target_ag = _canon_ag(single_say_m.group(1))
                    phrase = single_say_m.group(2).strip().strip('"\'')
                    if not phrase or phrase.lower() in {"hello", "hi", "something", "anything", "introduce yourself", "intro", "status", "report"}:
                        spoken_line = {
                            "leon": "Leon S. Kennedy reporting. Research, file inspection, and operational drafting are standing by under ADA coordination.",
                            "wesker": "Albert Wesker here. All system diagnostics, port audits, and security verification protocols are operational.",
                            "dimitrescu": "Lady Alcina Dimitrescu here. Visual screen automation, Blender scripting, and software workflows await your command.",
                        }.get(target_ag, "Specialist standing by.")
                    else:
                        spoken_line = phrase
                    spoken_segments = [{"agent": target_ag, "text": spoken_line}]
                    reply_txt = f"**[{target_ag.upper()}]**: {spoken_line}"
                else:
                    if both_spec_m:
                        tail = (both_spec_m.group(1) or "").strip()
                        tail_low = _agent_re.sub(r"^(?:to\s+)?(?:say|speak|talk|introduce|report|check|give\s+status)\s*", "", tail, flags=_agent_re.IGNORECASE).strip()
                        if not tail_low or tail_low.lower() in {"something", "anything", "yourself", "yourselves", "hello", "status"}:
                            objective_text = "Check system health, listening ports, and summarize project workspace readiness"
                        else:
                            objective_text = tail_low
                    elif is_direct_terminal_custom or is_skydive_intent or auto_specialist:
                        objective_text = raw_clean
                    else:
                        raw_ag = (single_task_m.group(1) or single_task_m.group(2)) if single_task_m else None
                        explicit_ag = _canon_ag(raw_ag) if raw_ag else None
                        objective_text = (single_task_m.group(3) if single_task_m else raw_clean).strip()
                        if explicit_ag == "wesker" and not any(
                            k in objective_text.lower()
                            for k in (
                                "health", "cpu", "ram", "gpu", "disk", "port", "process",
                                "secret", "startup", "git", "diagnostic", "powershell", "cmd",
                                "security", "firewall", "hardening", "vulnerability", "safe",
                                "terminal", "temrinal", "terimnal", "theme", "colour", "color",
                                "scheme", "restart", "appearance", "config", "bakcground",
                                "backgorund", "background", "font", "opacity", "img", "image",
                            )
                        ):
                            objective_text = f"system diagnostics: {objective_text}"
                        elif explicit_ag == "dimitrescu" and not any(
                            k in objective_text.lower()
                            for k in (
                                "blender", "3d", "bpy", "practical", "download", "donwload",
                                "install", "isntall", "skydive", "observe", "screen", "scroll",
                                "tab", "zoom", "open", "click", "type",
                            )
                        ):
                            objective_text = f"skydive: {objective_text}"

                    await self._stream_progress(session, "Delegating task via ADA Orchestrator...")
                    mission = orch.create_mission(objective=objective_text, workspace=os.getcwd())
                    planned = (await orch.plan_mission_async(mission.mission_id)).tasks
                    if single_task_m and (single_task_m.group(1) or single_task_m.group(2)):
                        wanted_ag = _canon_ag(single_task_m.group(1) or single_task_m.group(2))
                        if wanted_ag == "leon" and not any(t.target_agent == AgentId.LEON for t in planned):
                            mission = orch.create_mission(objective=f"analyze {objective_text}", workspace=os.getcwd())
                            await orch.plan_mission_async(mission.mission_id)
                        elif wanted_ag == "dimitrescu" and not any(t.target_agent == AgentId.DIMITRESCU for t in planned):
                            mission = orch.create_mission(objective=f"skydive: {objective_text}", workspace=os.getcwd())
                            await orch.plan_mission_async(mission.mission_id)
                    elif auto_specialist == "leon" and not any(t.target_agent == AgentId.LEON for t in planned):
                        mission = orch.create_mission(objective=f"analyze {objective_text}", workspace=os.getcwd())
                        await orch.plan_mission_async(mission.mission_id)
                    elif auto_specialist == "dimitrescu" and not any(t.target_agent == AgentId.DIMITRESCU for t in planned):
                        mission = orch.create_mission(objective=f"skydive: {objective_text}", workspace=os.getcwd())
                        await orch.plan_mission_async(mission.mission_id)
                    res_m = await orch.run_mission(mission.mission_id)

                    lines = [f"Mission `{res_m.mission_id}` ({res_m.status.value.upper()} • tier `{res_m.completion_tier.value}`):"]
                    for rep in res_m.specialist_reports:
                        ag_key = str(rep.agent or "ada").strip().lower()
                        lines.append(f"• **[{rep.agent}]** ({rep.status}): {rep.summary}")
                        if rep.summary:
                            spoken_txt = rep.summary
                            if res_m.status == MissionStatus.AWAITING_APPROVAL and rep.status == MissionStatus.AWAITING_APPROVAL.value:
                                spoken_txt = f"{spoken_txt} Say yes proceed to apply, or cancel to abort."
                            spoken_segments.append({"agent": ag_key, "text": spoken_txt})
                    if res_m.status == MissionStatus.AWAITING_APPROVAL:
                        lines.append("Approval required before execution. Reply **\"yes proceed\"** (or **\"approve\"**) to execute, or **\"cancel\"** to abort.")
                    if not spoken_segments:
                        summary_txt = (res_m.final_report or {}).get("summary_text") or f"Mission {res_m.mission_id} finished with status {res_m.status.value}."
                        lines.append(summary_txt)
                        spoken_segments.append({"agent": "ada", "text": summary_txt})
                    reply_txt = "\n".join(lines)

                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=reply_txt,
                    metrics={
                        "spoken_segments": spoken_segments,
                        "agent_voice": spoken_segments[0]["agent"] if len(spoken_segments) == 1 else "multi",
                    },
                )

            # Phase 4: Memory Integration (Two-Tier Cognitive Injection)
            session.update_state(KernelState.PLANNING)
            await self.event_bus.publish(KernelEventType.PLANNING_STARTED, session)
            await self._stream_progress(session, "Retrieving memory context...")

            # Tier 1: Core User Profile, Social Graph, and Daily Routine Perception
            try:
                from backend.memory.profile_store import profile_store
                from backend.memory.routine_tracker import routine_tracker
                core_profile = profile_store.get_core_profile_prompt()
                routine_ctx = routine_tracker.get_routine_context()
                if core_profile:
                    execution_context += f"\n[Core User Profile & Social Graph]:\n{core_profile}\n"
                if routine_ctx:
                    execution_context += f"\n[Active Routine & Habit Context]:\n{routine_ctx}\n"
            except Exception as pe:
                app_logger.debug(f"Profile context injection notice: {pe}")

            # Tier 2: Vector Semantic Memory (ChromaDB / SQLite top-k)
            if memory:
                try:
                    from backend.memory.schema import MemoryQuery
                    mem_query = MemoryQuery(query_text=user_intent, top_k=3)
                    retrieved_items = await memory.retriever.retrieve(mem_query)
                    if retrieved_items:
                        mem_bullets = "\n".join([f"- {item.content}" for item in retrieved_items if item and getattr(item, "content", None)])
                        if mem_bullets:
                            execution_context += f"\n[Episodic & Past Memory]:\n{mem_bullets}\n"
                            app_logger.info(f"Injected {len(retrieved_items)} memory items into context.")
                except Exception as me:
                    app_logger.debug(f"Memory retrieval notice: {me}")

            # Tier 3: Hermes Tiered Architecture (USER.md + MEMORY.md + FTS5 Episodic Retrieval)
            try:
                from backend.memory.tiered_memory import tiered_memory
                tiered_prompt = tiered_memory.get_system_prompt_tier()
                if tiered_prompt:
                    execution_context += f"\n[Hermes Memory Tier]:\n{tiered_prompt}\n"

                fts_results = tiered_memory.search_episodic_memory(user_intent, limit=3)
                if fts_results:
                    fts_bullets = "\n".join([f"- [{time.strftime('%Y-%m-%d', time.localtime(r['timestamp']))}] ({r['role']}): {r['content'][:200]}" for r in fts_results if r.get('content')])
                    if fts_bullets:
                        execution_context += f"\n[Hermes Episodic Recall (FTS5)]:\n{fts_bullets}\n"
            except Exception as te:
                app_logger.debug(f"Hermes tiered memory injection notice: {te}")

            # Phase 0.5: Autonomous Overnight & Away Mission Intercept
            from backend.missions.mission_runner import MissionRunner
            mission_runner = MissionRunner(provider_manager)
            if mission_runner.is_away_or_night_mission(user_intent):
                await self._stream_progress(session, "Initializing autonomous night-shift mission...")
                mission_res = await mission_runner.execute_mission(user_intent)
                report_path = mission_res.get("report_file", "")
                if report_path:
                    self._pending_open_files[conv_key] = report_path
                    self._pending_open_files["_latest"] = report_path
                report_name = os.path.basename(report_path or "report.md")
                final_response_text = (
                    f"Done, Boss. I completed your autonomous mission and saved the report as {report_name}. Should I open it for you?"
                )
                session.update_state(KernelState.COMPLETED)
                await self._stream_progress(session, "Mission prepared.")
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=final_response_text
                )

            # Phase 0.6: Autonomous Executive Briefing Intercept
            briefing_triggers = ["briefing", "brief me", "morning briefing", "daily briefing", "status briefing", "give me a briefing", "give briefing", "what's my briefing", "what is my briefing"]
            if any(bt in user_intent.lower() for bt in briefing_triggers):
                await self._stream_progress(session, "Synthesizing executive briefing...")
                from backend.proactive.briefing import BriefingEngine
                b_engine = BriefingEngine(provider_manager)
                final_response_text = await b_engine.generate_comprehensive_briefing()
                session.update_state(KernelState.COMPLETED)
                await self._stream_progress(session, "Briefing ready.")
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=final_response_text
                )

            # Phase 0.6: Hardware & Device Status Intercept (Instant phone battery, laptop telemetry)
            q_lower = user_intent.lower().strip()
            is_phone_battery = any(k in q_lower for k in [
                "phone battery", "mobile battery", "battery in mobile", "battery of mobile",
                "battery of phone", "battery in phone", "phone charge", "mobile charge",
                "battery percent is there in mobile", "battery percent in mobile", "battery percentage in mobile",
                "battery on phone", "battery on mobile", "battery percentage of phone", "battery of my phone",
                "how much battery is in phone", "how much battery is in mobile", "how much charge in phone",
                "how much battery percent is there in mobile"
            ])
            is_laptop_battery = any(k in q_lower for k in [
                "laptop battery", "pc battery", "computer battery", "battery of laptop", "battery in laptop"
            ])
            is_telemetry_query = any(k in q_lower for k in [
                "system telemetry", "telemetry status", "hardware status", "system status", "laptop telemetry"
            ])

            if is_phone_battery or is_laptop_battery or is_telemetry_query:
                if is_phone_battery:
                    await self._stream_progress(session, "Querying mobile device via ADB bridge...")
                    from backend.devices.core import DeviceManager
                    dm = DeviceManager()
                    final_response_text = dm.execute_action("get_battery", "")
                elif is_laptop_battery:
                    import psutil
                    b = psutil.sensors_battery()
                    if b:
                        final_response_text = f"Boss, your laptop battery is currently at {round(b.percent)}% ({'plugged in' if b.power_plugged else 'on battery'})."
                    else:
                        final_response_text = "Boss, your laptop battery telemetry is currently unavailable."
                else:
                    import psutil
                    cpu = psutil.cpu_percent()
                    vm = psutil.virtual_memory()
                    final_response_text = f"Boss, live telemetry: CPU load is {cpu}%, RAM usage is {vm.percent}% ({round(vm.used / (1024**3), 1)} / {round(vm.total / (1024**3), 1)} GB)."

                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=final_response_text
                )

            # Phase 0.65: Hermes Procedural Skill Intercept (List, Run, Synthesize)
            is_skill_list = any(k in q_lower for k in ["list skills", "show skills", "available skills", "what skills do you have"])
            is_skill_run = q_lower.startswith(("run skill", "execute skill")) or any(k in q_lower for k in ["run skill ", "execute skill "])
            is_skill_synth = any(q_lower.startswith(p) for p in ["synthesize skill", "create skill", "make skill", "generate skill", "write skill"])

            if is_skill_list or is_skill_run or is_skill_synth:
                from backend.capabilities.skill_engine import skill_engine
                if is_skill_list:
                    skills = skill_engine.list_skills()
                    if skills:
                        skill_bullets = "\n".join([f"• **{s['name']}**: {s['description']}" for s in skills])
                        final_response_text = f"Boss, here are your active Hermes procedural skills:\n\n{skill_bullets}\n\nYou can execute any of them by saying *'run skill <name>'* or asking me to synthesize a new one."
                    else:
                        final_response_text = "No procedural skills currently installed in `backend/skills/`."
                elif is_skill_run:
                    import re
                    clean_name = re.sub(r'^(?:please\s+)?(?:run|execute)\s+skill\s+', '', user_intent, flags=re.IGNORECASE).strip().lower()
                    clean_name = clean_name.replace(" ", "_").replace("-", "_")
                    app_logger.info(f"[Hermes] Executing skill '{clean_name}'")
                    res = skill_engine.execute_skill(clean_name)
                    if res.get("status") == "SUCCESS":
                        dur = res.get("duration_ms", 0)
                        inner = res.get("result", {})
                        if isinstance(inner, dict):
                            inner_fmt = "\n".join([f"• **{k}**: {v}" for k, v in inner.items()])
                        else:
                            inner_fmt = str(inner)
                        final_response_text = f"Skill `{clean_name}` executed successfully in {dur}ms:\n\n{inner_fmt}"
                    else:
                        final_response_text = f"Failed to execute skill `{clean_name}`: {res.get('message', res.get('error', 'Unknown error'))}"
                elif is_skill_synth:
                    await self._stream_progress(session, "Synthesizing procedural skill code...")
                    import re
                    target_topic = re.sub(r'^(?:please\s+)?(?:synthesize|create|make|generate|write)\s+skill\s+(?:named\s+|for\s+|to\s+)?', '', user_intent, flags=re.IGNORECASE).strip()

                    synth_prompt = (
                        f"You are the Hermes Skill Synthesizer for ADA.\n"
                        f"The user wants a safe, sandboxed procedural Python skill for: '{target_topic}'.\n\n"
                        f"RULES:\n"
                        f"1. Generate ONLY valid, standalone Python code defining a single entrypoint function: `def run(**kwargs):`\n"
                        f"2. The function MUST return a dictionary with a key 'status': 'SUCCESS' or 'ERROR', plus any useful data.\n"
                        f"3. Use ONLY safe standard/telemetry libraries (`math`, `re`, `json`, `time`, `datetime`, `psutil`, `os.path`, `pathlib`, `shutil.disk_usage`).\n"
                        f"4. NEVER import or call `subprocess`, `winreg`, `ctypes`, `socket`, `requests`, `shutil.rmtree`, `os.system`, `os.popen`, `os.remove`, `eval`, or `exec`.\n"
                        f"5. Output ONLY raw Python code. First docstring explains the skill name and purpose."
                    )

                    groq_key = os.getenv("GROQ_API_KEY", "").strip()
                    generated_code = ""
                    if groq_key:
                        try:
                            import requests
                            headers = {"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"}
                            body = {
                                "model": "llama-3.3-70b-versatile",
                                "messages": [
                                    {"role": "system", "content": "You are a Python systems automation engineer. Output ONLY valid Python code."},
                                    {"role": "user", "content": synth_prompt}
                                ],
                                "max_tokens": 800,
                                "temperature": 0.1
                            }
                            resp = requests.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=body, timeout=15)
                            if resp.status_code == 200:
                                generated_code = resp.json()["choices"][0]["message"]["content"].strip()
                        except Exception as ge:
                            app_logger.warning(f"Groq skill synthesis warning: {ge}")

                    if not generated_code and provider_manager:
                        from backend.providers.schema import GenerationRequest, Message, Role, ProviderType
                        g_req = GenerationRequest(
                            messages=[Message(role=Role.USER, content=synth_prompt)],
                            model="nvidia/nemotron-3.5-super-vl:free",
                            provider_type=ProviderType.OPENROUTER,
                            stream=False
                        )
                        g_resp = await provider_manager.generate(g_req)
                        generated_code = g_resp.content.strip()

                    clean_code = re.sub(r'^```python\s*', '', generated_code, flags=re.MULTILINE)
                    clean_code = re.sub(r'^```\s*', '', clean_code, flags=re.MULTILINE).strip()

                    name_match = re.search(r'Skill:\s*([a-zA-Z0-9_]+)', clean_code, re.IGNORECASE)
                    if name_match:
                        skill_name = name_match.group(1).lower().strip()
                    else:
                        first_word = target_topic.split()[0].replace("-", "_").lower() if target_topic else "custom"
                        skill_name = re.sub(r'[^a-zA-Z0-9_]', '', first_word) or f"skill_{int(time.time())}"

                    save_res = skill_engine.synthesize_skill(skill_name, clean_code, description=target_topic)
                    if save_res.get("status") == "PENDING_APPROVAL":
                        final_response_text = (
                            f"Boss, I synthesized and AST-verified skill `{skill_name}` and staged it for your approval.\n\n"
                            f"**Pending File:** `backend/skills/pending/{skill_name}.py`\n"
                            f"**Review Required:** Approve it via `/api/skills/{skill_name}/approve` before its first execution.\n\n"
                            f"```python\n{clean_code[:1000]}\n```"
                        )
                    elif save_res.get("status") == "SUCCESS":
                        final_response_text = f"Boss, synthesized skill `{skill_name}` at `backend/skills/{skill_name}.py`."
                    else:
                        final_response_text = f"Skill `{skill_name}` was blocked by the security sandbox: {save_res.get('message')}"

                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=final_response_text
                )

            # Phase 0.7: Autonomous Silent Web Research & Search Intercept (Zero browser popups, Zero CAPTCHAs)
            search_markers = [
                "search the web", "search on the web", "web search", "search online",
                "search for", "search about", "look up", "lookup", "research",
                "find out about", "find out what", "find out who", "find information on",
                "what happened to", "case of", "case about", "latest news on",
                "latest updates on", "who is the", "who was", "who is", "what is the latest",
                "tell me about", "tell me more about", "how does", "how do", "why does",
                "why did", "when did", "explain the", "overview of", "details about",
                "who founded", "history of", "release date of", "features of"
            ]
            q_lower = user_intent.lower().strip()
            is_explicit_browser = any(k in q_lower for k in [
                "open brave", "open chrome", "open edge", "open browser",
                "launch browser", "launch brave", "launch chrome", "play on youtube", "on youtube"
            ])
            is_local_command = any(q_lower.startswith(act) for act in [
                "open ", "launch ", "close ", "kill ", "lock ", "volume ", "set volume", "play ", "pause ", "skip ", "organize "
            ])
            is_question = q_lower.startswith(("who ", "what ", "why ", "when ", "where ", "how ", "is there ", "can you tell me", "tell me about", "explain "))
            is_identity_or_profile_query = any(k in q_lower for k in [
                "who am i", "what is my name", "what are my devices", "my profile", "about me",
                "my preferences", "do you remember me", "what do you know about me", "who are you",
                "what can you do", "who made you", "your name", "who are we"
            ])
            is_image_or_wallpaper = any(k in q_lower for k in [
                "wallpaper", "wallapaper", "walppaer", "walpaper", "4k photo", "4 k photo", "4k image", "4k pic",
                "high quality photo", "highquality photo", "photos of", "pictures of", "images of",
                "collage", "college of", "make the college"
            ])
            from backend.vision.face_identity import is_face_greet_query
            is_camera_face_greet = is_face_greet_query(q_lower)
            is_screen_vision_query = any(kw in q_lower for kw in [
                "what's on my screen", "what is on my screen", "look at my screen",
                "what am i looking at", "describe my screen", "read my screen", "see my screen"
            ])
            is_device_or_phone_intent = any(k in q_lower for k in [
                "scan my phone", "scan phone", "sync my phone", "sync phone", "see all things",
                "train from phone", "whatsapp", "telegram", "instagram", "insta", "mobile"
            ])
            is_known_person_lookup = False
            try:
                from backend.memory.profile_store import profile_store
                contacts = profile_store.get_profile().get("contacts", {})
                for ck, cv in contacts.items():
                    tokens = {ck.lower(), str(cv.get("name", "")).lower()}
                    tokens.update(str(a).lower() for a in cv.get("aliases", []))
                    if any(tok and tok in q_lower for tok in tokens):
                        is_known_person_lookup = True
                        break
            except Exception:
                pass

            is_search_intent = (
                (any(marker in q_lower for marker in search_markers) or is_question) and
                not is_explicit_browser and
                not is_local_command and
                not is_identity_or_profile_query and
                not is_image_or_wallpaper and
                not is_camera_face_greet and
                not is_screen_vision_query and
                not is_device_or_phone_intent and
                not is_known_person_lookup and
                len(user_intent.split()) >= 2
            )

            # 0-latency local clock/date fast-path (works even when all cloud LLMs are busy/rate-limited)
            import re as _re_clock
            if _re_clock.fullmatch(
                r"(?:what(?:'s|\s+is)\s+(?:the\s+)?(?:current\s+)?(?:time|date)(?:\s+now|\s+today)?|tell\s+me\s+(?:the\s+)?(?:time|date)|time\s+now|current\s+time|today(?:'s)?\s+date|abhi\s+kya\s+time\s+hai|kitna\s+baja\s+hai)[?!.]*",
                q_lower.strip(),
            ):
                from datetime import datetime as _dt
                _now = _dt.now()
                if "date" in q_lower:
                    final_response_text = f"Today is {_now.strftime('%A, %B %d, %Y')}, Boss."
                else:
                    final_response_text = f"It's {_now.strftime('%I:%M %p').lstrip('0')}, Boss."
                session.update_state(KernelState.COMPLETED)
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=final_response_text,
                )

            if is_search_intent:
                await self._stream_progress(session, "Searching live web intelligence on backend...")
                from backend.search.web_research import WebResearchEngine
                research_engine = WebResearchEngine(provider_manager)

                # Extract clean search query
                import re
                clean_search_q = re.sub(
                    r'^(?:please\s+)?(?:can\s+you\s+)?(?:search\s+the\s+web\s+(?:about|for)?|search\s+(?:about|for)?|look\s+up|lookup|research\s+(?:about|for)?|find\s+out\s+(?:about|what|who)?|find\s+information\s+on)\s*',
                    '', user_intent, flags=re.IGNORECASE
                ).strip()
                if not clean_search_q:
                    clean_search_q = user_intent

                final_response_text = await research_engine.research_and_synthesize(
                    clean_search_q,
                    conversation_history=history_str if history_str else None
                )

                # Output TTS if voice
                if is_voice and voice:
                    try:
                        audio_out = await voice.manager.tts.synthesize(final_response_text)
                        await voice.manager.player.play(audio_out)
                    except Exception as ve:
                        app_logger.warning(f"Voice TTS notice: {ve}")

                session.update_state(KernelState.COMPLETED)
                await self._stream_progress(session, "Research complete.")
                await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)

                if memory and user_intent and final_response_text:
                    asyncio.create_task(self._extract_and_learn(user_intent, final_response_text, memory, provider_manager))

                return KernelResponse(
                    request_id=request.request_id,
                    session_id=session.session_id,
                    status=KernelState.COMPLETED,
                    content=final_response_text
                )

            # Phase 1: Real Planner Integration
            await self._stream_progress(session, "Planning execution...")
            plan = await planner.generate_plan(user_intent, context=execution_context)

            # Intercept Vision Queries
            v_lower = user_intent.lower()
            is_call_or_organize = any(ex in v_lower for ex in ["screening", "call", "screenshot", "organize", "lock screen", "lock the screen"])
            vision_phrases = ["what's on my screen", "what is on my screen", "look at my screen", "what am i looking at", "describe my screen", "read my screen", "see my screen"]
            is_vision_query = not is_call_or_organize and any(kw in v_lower for kw in vision_phrases)
            if is_vision_query:
                app_logger.info("Vision query detected. Bypassing execution phase.")
                plan.tasks = []

            app_logger.info(f"Generated autonomous plan with {len(plan.tasks)} tasks.")
            app_logger.info(f"Planner JSON: {plan.model_dump_json(indent=2)}")

            # Phase 2: Execution Orchestrator & Phase 7: Checkpointed Workflow Recovery
            session.update_state(KernelState.EXECUTING)
            await self.event_bus.publish(KernelEventType.EXECUTION_STARTED, session)

            from backend.kernel.workflow_engine import WorkflowState, workflow_engine
            wf_instance = None
            if plan.tasks:
                wf_instance = workflow_engine.create_workflow(user_intent, plan.tasks, conversation_id=conv_key)

            for step_idx, task in enumerate(plan.tasks):
                if wf_instance:
                    disk_wf = workflow_engine.load_workflow(wf_instance.workflow_id)
                    if disk_wf and disk_wf.cancel_requested:
                        wf_instance.state = WorkflowState.CANCELLED.value
                        workflow_engine.save_checkpoint(wf_instance)
                        execution_context += f"\n[Workflow] Stopped at step {step_idx + 1} by user cancellation."
                        break
                    wf_instance.current_step_index = step_idx
                    wf_instance.state = WorkflowState.RUNNING.value
                    wf_instance.steps[step_idx].state = WorkflowState.RUNNING.value
                    workflow_engine.save_checkpoint(wf_instance)
                tools = [t.lower().strip() for t in task.required_tools]

                # Intercept API Authorization Requirement
                if "require_auth" in tools:
                    service_name = task.action_metadata.get("app", "the requested service")
                    response_msg = f"{service_name} is not connected. Would you like to connect {service_name} now?"
                    app_logger.warning(f"Intercepted require_auth intent for {service_name}")
                    return KernelResponse(
                        request_id=request.request_id,
                        session_id=session.session_id,
                        status=KernelState.COMPLETED,
                        content=response_msg
                    )

                # Phase 1: ActionGuard Tiered Permission Check & Dry-Run Staging
                meta = task.action_metadata or {}
                t_intent = str(meta.get("intent", ""))
                t_app = str(meta.get("app", ""))
                t_entity = str(meta.get("entity", ""))
                tier = permission_manager.classify_action(
                    intent=t_intent,
                    app=t_app,
                    entity=t_entity,
                    tools=tools,
                    description=task.description,
                )
                guard_strict = (
                    os.getenv("ADA_ACTION_GUARD_STRICT", "0").strip() == "1"
                    or bool(request.metadata.get("require_confirmation"))
                )
                from backend.database.action_log import action_audit_log
                if guard_strict and permission_manager.enforce_confirmations and tier in (ActionTier.CONFIRM, ActionTier.DRY_RUN_THEN_CONFIRM) and not meta.get("_confirmed"):
                    preview = permission_manager.build_dry_run_preview(t_intent, t_entity) if tier == ActionTier.DRY_RUN_THEN_CONFIRM else {}
                    preview_note = f" ({preview.get('summary')})" if preview.get("summary") else ""
                    prompt_txt = f"Confirm action ({tier.value}): {task.description}{preview_note}. Reply 'Yes' or 'Cancel'."
                    conf_rec = permission_manager.stage_confirmation(
                        task_dict=task.model_dump(),
                        conversation_id=conv_key,
                        tier=tier,
                        prompt_text=prompt_txt,
                        preview=preview,
                    )
                    self._pending_confirmations[conv_key] = conf_rec
                    self._pending_confirmations["_latest"] = conf_rec
                    action_audit_log.log_action(
                        execution_id=session.session_id,
                        task_id=task.task_id,
                        intent=t_intent,
                        app=t_app,
                        entity=t_entity,
                        risk_tier=tier.value,
                        status="pending_confirm",
                        verification_status="PENDING",
                        output_summary=prompt_txt,
                    )
                    await self.event_bus.publish(KernelEventType.ACTION_CONFIRM_REQUIRED, conf_rec)
                    session.update_state(KernelState.COMPLETED)
                    await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)
                    return KernelResponse(
                        request_id=request.request_id,
                        session_id=session.session_id,
                        status=KernelState.COMPLETED,
                        content=prompt_txt,
                    )

                audit_row_id = action_audit_log.log_action(
                    execution_id=session.session_id,
                    task_id=task.task_id,
                    intent=t_intent,
                    app=t_app,
                    entity=t_entity,
                    risk_tier=tier.value,
                    status="attempted",
                )

                await self._stream_progress(session, f"Executing: {task.description}")

                success = False
                retries = 2

                while retries >= 0 and not success:
                    try:
                        desc = task.description.lower()
                        app_logger.info(f"Task dispatch: tools={tools}, desc={task.description}")

                        # Cloud-mode worker relay for desktop/device tasks when running headless off-laptop
                        from backend.core.environment import is_cloud_mode
                        if is_cloud_mode() and any(tl in ("desktop", "device") for tl in tools):
                            from backend.cloud.worker_relay import remote_worker_relay
                            relay_res = await remote_worker_relay.dispatch_task(task.model_dump())
                            task.action_metadata["execution_output"] = relay_res.get("output", "Executed via remote worker.")
                            if relay_res.get("success") or relay_res.get("offline"):
                                execution_result = True
                            else:
                                raise RuntimeError(relay_res.get("output", "Remote worker failed."))
                        else:
                            # Initialize CapabilityRouter and dependencies (local Windows mode)
                            from backend.kernel.capability_router import CapabilityRouter
                            from backend.devices.core import DeviceManager
                            try:
                                from backend.providers.native_windows import NativeWindowsProvider
                                native_eng = NativeWindowsProvider()
                            except Exception:
                                native_eng = None

                            device_manager = DeviceManager()
                            capability_router = CapabilityRouter(
                                api_manager=api_manager,
                                browser_engine=browser,
                                desktop_engine=desktop,
                                native_engine=native_eng,
                                device_manager=device_manager
                            )

                            # Route task
                            app_logger.info(f"Routing task {task.task_id} via CapabilityRouter...")
                            execution_result = await capability_router.route_task(task)

                        if execution_result:
                            created_path = task.action_metadata.get("created_file_path")
                            if created_path:
                                self._pending_open_files[conv_key] = created_path
                                self._pending_open_files["_latest"] = created_path
                            exec_out = task.action_metadata.get("execution_output", "")
                            if exec_out:
                                execution_context += f"\n[CapabilityRouter] Successfully executed task: {task.description}. Output: {exec_out}"
                            else:
                                execution_context += f"\n[CapabilityRouter] Successfully executed task: {task.description}"
                        else:
                            raise RuntimeError(f"CapabilityRouter failed to execute task: {task.description}")

                        # Phase 3: Real Verification Loop (VerificationManager)
                        await self._stream_progress(session, "Verifying action...")
                        verify_status_str = "VERIFIED"
                        if verification:
                            from backend.verification.schema import VerificationContext, VerificationLevel, VerificationStatus
                            expected_state = {}
                            if task.action_metadata.get("created_file_path"):
                                expected_state["file_exists"] = task.action_metadata["created_file_path"]
                            if task.action_metadata.get("expected_window_title"):
                                expected_state["window_title"] = task.action_metadata["expected_window_title"]
                            if task.action_metadata.get("expected_ocr_text"):
                                expected_state["expected_ocr_text"] = task.action_metadata["expected_ocr_text"]
                            v_level = VerificationLevel.STANDARD if expected_state else VerificationLevel.BASIC
                            v_ctx = VerificationContext(
                                execution_id=session.session_id,
                                task_id=task.task_id,
                                tool_id=",".join(tools) or "kernel",
                                level=v_level,
                                input_data=dict(task.action_metadata or {}),
                                output_data={"output": task.action_metadata.get("execution_output", "completed")},
                                expected_state=expected_state,
                                retry_count=(2 - retries),
                                max_retries=2,
                            )
                            v_report = await verification.verify_task(v_ctx)
                            verify_status_str = v_report.status.value
                            app_logger.info(f"VerificationManager: task={task.task_id} status={verify_status_str} conf={v_report.confidence}")
                            if v_report.status in (VerificationStatus.FAILED, VerificationStatus.RETRY_REQUIRED) and retries > 0:
                                raise RuntimeError(v_report.failure_reason or "Verification failed")

                        undo_meta = task.action_metadata.get("undo_data") or {}
                        action_audit_log.update_action(
                            audit_row_id,
                            status="verified",
                            verification_status=verify_status_str,
                            output_summary=str(task.action_metadata.get("execution_output", "")),
                            undo_type=undo_meta.get("undo_type"),
                            undo_payload=undo_meta if undo_meta else None,
                        )
                        if wf_instance and step_idx < len(wf_instance.steps):
                            wf_instance.steps[step_idx].state = WorkflowState.COMPLETED.value
                            wf_instance.steps[step_idx].output = str(task.action_metadata.get("execution_output", ""))
                            wf_instance.steps[step_idx].undo_data = dict(undo_meta or {})
                            if wf_instance.steps[step_idx].step_id not in wf_instance.completed_steps:
                                wf_instance.completed_steps.append(wf_instance.steps[step_idx].step_id)
                            workflow_engine.save_checkpoint(wf_instance)
                        success = True
                    except Exception as e:
                        app_logger.error(f"Task {task.task_id} failed: {e}. Retries left: {retries}")
                        retries -= 1
                        if retries < 0:
                            action_audit_log.update_action(
                                audit_row_id,
                                status="failed",
                                verification_status="FAILED",
                                output_summary=str(e),
                            )
                            if wf_instance and step_idx < len(wf_instance.steps):
                                wf_instance.state = WorkflowState.FAILED.value
                                wf_instance.steps[step_idx].state = WorkflowState.FAILED.value
                                wf_instance.steps[step_idx].error = str(e)
                                wf_instance.error = str(e)
                                workflow_engine.save_checkpoint(wf_instance)
                            execution_context += f"\n[Error] Task failed after retries: {e}"
                            app_logger.error("Autonomous Recovery failed for task. Aborting pipeline.")
                            raise RuntimeError(f"Automation execution failed: {e}")

            if wf_instance and wf_instance.state not in (WorkflowState.CANCELLED.value, WorkflowState.FAILED.value):
                wf_instance.state = WorkflowState.COMPLETED.value
                workflow_engine.save_checkpoint(wf_instance)

            # Phase 8 & Final LLM Response
            session.update_state(KernelState.STREAMING)
            await self.event_bus.publish(KernelEventType.PROVIDER_INVOKED, session)
            await self._stream_progress(session, "Generating answer...")

            final_response_text = ""
            tools_used = []
            if plan and plan.tasks:
                for t in plan.tasks:
                    tools_used.extend([tl.lower().strip() for tl in t.required_tools])

            # If the task was purely automation, vision greet, or device, produce a clean confirmation
            if any(t in tools_used for t in ["desktop", "browser", "device", "vision"]):
                outputs = []
                if plan and plan.tasks:
                    for t in plan.tasks:
                        out = t.action_metadata.get("execution_output")
                        if out and isinstance(out, str):
                            outputs.append(out)
                if outputs:
                    if len(outputs) == 1:
                        final_response_text = outputs[0]
                    else:
                        final_response_text = ", and ".join(outputs)
                else:
                    final_response_text = "Done, Boss. I've executed the requested action for you."
                app_logger.info(f"Automation intent response: {final_response_text}")
            elif provider_manager:
                ada_system_persona = (
                    "You are ADA (Autonomous Digital Assistant), the lead female AI orchestrator of the NOVA squad. "
                    "Your DISTINCT squad teammates (separate agents — NOT aliases for you!) are: "
                    "LEON (Leon S. Kennedy — tactical field executor & coding/system ops), "
                    "WESKER (Albert Wesker — strategy, architecture & security analysis), "
                    "DIMITRESCU (Lady Alcina Dimitrescu — live Skydive GUI control & autonomous practicals), "
                    "DOOM (Doctor Doom — strategic command & high-stakes architecture), "
                    "JARVIS (British executive assistant & briefing persona), and "
                    "ARYA (native Hindi/Hinglish co-pilot). "
                    "You are running directly on the user's Windows laptop with full local operating system access (desktop automation, application launching, browser control, file management, and hardware integration). "
                    "You are confident, articulate, technically brilliant, concise, and proactive. "
                    "NEVER apologize or say you cannot open applications, control browsers, or perform actions on the laptop. "
                    "CRITICAL HONESTY RULE: If Execution Context contains no executed tool output from this turn, NEVER invent fake 'Mission NOVA-...' logs, "
                    "NEVER impersonate or claim to be DOOM, JARVIS, ARYA, LEON, WESKER, or DIMITRESCU (they are your separate teammates, never aliases for ADA), "
                    "and NEVER claim you edited a file, applied a wallpaper/image, or changed a system setting—"
                    "instead tell the user honestly that no system change executed yet. "
                    "Always refer to yourself as ADA. Never call yourself Nova, Jarvis, Arya, or a generic language model."
                )
                try:
                    from backend.memory.tiered_memory import tiered_memory
                    t_tier = tiered_memory.get_system_prompt_tier()
                    if t_tier:
                        ada_system_persona += f"\n\n{t_tier}"
                except Exception:
                    pass
                messages = [Message(role=Role.SYSTEM, content=ada_system_persona)]
                # Fetch history again for pure conversational mapping
                conv = None
                if chat_sys and hasattr(chat_sys, 'manager') and chat_sys.manager:
                    try:
                        conv = chat_sys.manager.store.get_conversation(request.conversation_id)
                    except Exception:
                        pass
                if conv and conv.messages:
                    prior_msgs = [m for m in conv.messages if m.content and m.content.strip() and m.content != user_intent][-8:]
                    for m in prior_msgs:
                        role = Role.USER if m.type.name == "USER" else Role.ASSISTANT
                        messages.append(Message(role=role, content=m.content))

                full_prompt = f"User Request: {user_intent}\nExecution Context: {execution_context}\n\nPlease provide a helpful response."

                # Multimodal Vision Intercept
                images_to_attach = []
                if is_vision_query:
                    await self._stream_progress(session, "Analyzing visual data...")
                    try:
                        import pyautogui
                        import io
                        screenshot = pyautogui.screenshot()
                        img_byte_arr = io.BytesIO()
                        screenshot.save(img_byte_arr, format='PNG')
                        images_to_attach.append(img_byte_arr.getvalue())

                        full_prompt += "\n\n[Vision System Note]: A screenshot of the user's active screen is attached. Answer their question based on what you see in the image."
                    except Exception as e:
                        app_logger.error(f"Vision capture failed: {e}")

                msg = Message(role=Role.USER, content=full_prompt)
                if images_to_attach:
                    msg.images = images_to_attach
                messages.append(msg)
                gen_req = GenerationRequest(
                    messages=messages,
                    model="nvidia/nemotron-3.5-super-vl:free",
                    provider_type=ProviderType.OPENROUTER,
                    stream=False
                )
                try:
                    resp = await provider_manager.generate(gen_req)
                    final_response_text = resp.content

                    # Phase 4: Memory Integration (Store)
                    if memory and user_intent and final_response_text:
                        asyncio.create_task(self._extract_and_learn(user_intent, final_response_text, memory, provider_manager))
                except Exception as e:
                    final_response_text = self._build_offline_chat_fallback(
                        user_intent=user_intent,
                        execution_context=execution_context,
                        memory=memory,
                        err=e,
                    )
            else:
                final_response_text = f"Processed intent: {user_intent}"
                if memory and user_intent:
                    asyncio.create_task(self._extract_and_learn(user_intent, final_response_text, memory, provider_manager))

            # Output TTS (sanitize code blocks, URLs, and raw Windows paths before speaking)
            await self._speak_if_voice(is_voice, voice, final_response_text)

            session.update_state(KernelState.COMPLETED)
            await self._stream_progress(session, "Completed.")
            await self.event_bus.publish(KernelEventType.RESPONSE_COMPLETED, session)

            # Phase 4.5: Hermes Tiered Memory Turn Indexing (FTS5)
            try:
                from backend.memory.tiered_memory import tiered_memory
                if user_intent and final_response_text:
                    tiered_memory.index_conversation_turn("user", user_intent, session_id=session.session_id)
                    tiered_memory.index_conversation_turn("assistant", final_response_text, session_id=session.session_id)
            except Exception:
                pass

            return KernelResponse(
                request_id=request.request_id,
                session_id=session.session_id,
                status=KernelState.COMPLETED,
                content=final_response_text
            )

        except Exception as e:
            err_detail = str(e).strip() or e.__class__.__name__
            app_logger.error(f"Pipeline error for session {session.session_id}: {err_detail}")
            session.update_state(KernelState.ERROR)
            await self.event_bus.publish(KernelEventType.ERROR, err_detail)
            if "provider" in err_detail.lower() or "api_key" in err_detail.lower():
                friendly_msg = f"AI provider issue: {err_detail}. Please check your `.env` API keys or network connection."
            else:
                friendly_msg = f"I hit an execution issue: {err_detail}"
            return KernelResponse(
                request_id=request.request_id,
                session_id=session.session_id,
                status=KernelState.ERROR,
                content=friendly_msg,
                error=err_detail
            )

    async def _extract_and_learn(self, user_intent: str, assistant_response: str, memory, provider_manager):
        """
        Background Cognitive Memory Extractor:
        Extracts user profile facts, contacts, habits, and preferences using Gemini/Groq
        and stores them into SQLite and ChromaDB for continuous long-term learning.
        """
        try:
            from backend.providers.schema import GenerationRequest, Message, Role, CognitiveDomain
            from backend.memory.schema import MemoryItem, MemoryType
            import re

            # Skip trivial short phrases
            trivial = ["hello", "hi", "hey", "test", "ping", "who are you", "what is your name"]
            if user_intent.lower().strip() in trivial:
                return

            prompt = (
                f"You are ADA's Continuous Memory Extractor.\n"
                f"Analyze this interaction between User (Jainam) and ADA:\n"
                f"User: \"{user_intent}\"\n"
                f"ADA: \"{assistant_response}\"\n\n"
                f"Extract ANY long-term facts, contacts (like friends or colleagues), user preferences, daily habits, or career goals mentioned.\n"
                f"If there is nothing new or noteworthy to remember, output an empty JSON list: [].\n"
                f"Otherwise, output a JSON list of objects:\n"
                f"[\n"
                f"  {{\n"
                f"    \"type\": \"contact|habit|preference|goal|fact\",\n"
                f"    \"content\": \"Concise fact (e.g. 'Vedya is a close friend of Jainam', 'User is targeting AI/ML Engineer jobs')\",\n"
                f"    \"importance\": 0.8\n"
                f"  }}\n"
                f"]\n"
                f"Output ONLY raw JSON. No markdown fences."
            )
            req = GenerationRequest(
                messages=[Message(role=Role.USER, content=prompt)],
                cognitive_domain=CognitiveDomain.SOCIAL_SYNTHESIS,
                temperature=0.2,
                max_tokens=200,
                json_mode=True
            )
            resp = await provider_manager.generate(req)
            text = resp.content.strip()
            # Clean markdown
            text = re.sub(r'```json\n?', '', text)
            text = re.sub(r'```\n?', '', text).strip()
            if text.startswith("[") and text.endswith("]"):
                items = json.loads(text)
                from backend.memory.profile_store import profile_store
                from backend.memory.routine_tracker import routine_tracker

                for item in items:
                    content = item.get("content", "").strip()
                    m_type = item.get("type", "fact").lower()
                    if content:
                        mem_type = MemoryType.EPISODIC if m_type in ["habit", "contact"] else MemoryType.PREFERENCE_MEMORY
                        importance = float(item.get("importance", 0.7))
                        mem_item = MemoryItem(
                            memory_type=mem_type,
                            content=content,
                            importance=importance,
                            metadata={"extracted_from_interaction": True}
                        )
                        if memory:
                            await memory.add(mem_item)
                        app_logger.info(f"[Continuous Memory] Learned & Stored: {content}")

                        # Update profile store for persistent rules or contacts
                        if "rule" in m_type or any(k in content.lower() for k in ["always", "never", "default to"]):
                            profile_store.add_rule(content)
                        elif "contact" in m_type:
                            words = content.split()
                            if words:
                                profile_store.upsert_contact(words[0], notes=content)

                        # Update Hermes Tiered Memory (USER.md / MEMORY.md)
                        try:
                            from backend.memory.tiered_memory import tiered_memory
                            if m_type == "preference" or "prefer" in content.lower():
                                user_p = tiered_memory.read_user_profile()
                                if content not in user_p:
                                    with open(tiered_memory.user_md_path, "a", encoding="utf-8") as uf:
                                        uf.write(f"- {content}\n")
                            else:
                                tiered_memory.append_lesson(content)
                        except Exception:
                            pass

                routine_tracker.record_activity(action_type=user_intent[:30])
        except Exception as e:
            app_logger.debug(f"Continuous memory extraction skipped: {e}")
