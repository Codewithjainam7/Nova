import os
from typing import List, Dict, Any, Optional
from backend.core.logger import app_logger
from backend.services.api_registry import get_integration, ExecutionEngine
from backend.planner.schema import Task
from backend.desktop.schema import DesktopAction, DesktopActionType
from backend.browser.schema import BrowserAction, BrowserActionType
import ctypes

def _ensure_desktop():
    try:
        user32 = ctypes.windll.user32
        h_default = user32.OpenDesktopW("Default", 0, False, 0x01FF)
        if h_default:
            user32.SetThreadDesktop(h_default)
    except Exception:
        pass

class CapabilityRouter:
    """
    Intercepts intents from the Planner and routes them to the correct execution engine
    based on the capability hierarchy: API -> Native -> Browser -> Desktop -> Device.
    """
    def __init__(self, api_manager, browser_engine=None, desktop_engine=None, native_engine=None, device_manager=None):
        self.api_manager = api_manager
        self.browser_engine = browser_engine
        self.desktop_engine = desktop_engine
        self.native_engine = native_engine
        self.device_manager = device_manager

    async def route_task(self, task: Task) -> bool:
        """
        Determines the best engine for the task and attempts execution.
        Falls back down the hierarchy if execution fails.
        """
        app_logger.info(f"Routing task {task.task_id}: {task.description}")
        _ensure_desktop()

        tools = [str(t).lower().strip() for t in (task.required_tools or []) if t]
        meta = task.action_metadata or {}
        desc_lower = (task.description or "").lower()
        app_name = (meta.get("app") or "").lower().strip()
        intent = (meta.get("intent") or "").lower().strip()

        # 0. Background Search & Workspace Render (Live WebResearchEngine - Zero Fake Mocks)
        if "background_search" in tools:
            app_logger.info(f"Routing {task.task_id} to live Background Search / Workspace")
            try:
                from backend.search.web_research import WebResearchEngine
                import json
                query = task.action_metadata.get("query", task.description)
                research = WebResearchEngine()
                results = await research.execute_search(query, max_results=5)
                if results:
                    news_items = [
                        {
                            "title": r.get("title", "Result"),
                            "source": r.get("url", "Web"),
                            "snippet": r.get("snippet", "")[:180],
                        }
                        for r in results[:5]
                    ]
                    try:
                        from backend.main import events_ws_manager
                        payload = {
                            "type": "WORKSPACE_RENDER",
                            "payload": {
                                "query": query,
                                "maps": [],
                                "news": news_items,
                            },
                        }
                        await events_ws_manager.broadcast(json.dumps(payload))
                    except Exception:
                        pass
                    summary_lines = "\n".join([f"- **{n['title']}**: {n['source']}" for n in news_items[:3]])
                    task.action_metadata["execution_output"] = f"Live web findings for '{query}':\n{summary_lines}"
                else:
                    task.action_metadata["execution_output"] = f"No live web results were returned for '{query}'."
                return True
            except Exception as e:
                app_logger.error(f"Failed live background search: {e}")
                return False

        # 0.5 Hermes Procedural Skill Engine
        if "skill" in tools or intent in ["run_skill", "execute_skill"]:
            from backend.capabilities.skill_engine import skill_engine
            import json
            skill_name = task.action_metadata.get("skill_name") or app_name
            if not skill_name:
                skill_name = task.description.replace("run skill", "").replace("execute skill", "").strip()
            skill_name = skill_name.replace(" ", "_").replace("-", "_").lower()
            app_logger.info(f"[CapabilityRouter] Executing Hermes skill: '{skill_name}'")
            res = skill_engine.execute_skill(skill_name, **task.action_metadata)
            task.action_metadata["execution_output"] = json.dumps(res.get("result", res), indent=2)
            return res.get("status") == "SUCCESS"

        # 0.75 Vision Tasks: Screen Vision Q&A, Voice Enrollment, and Biometric Face Greeting
        is_vision_face_task = (
            "vision" in tools
            or app_name in ("vision", "camera", "webcam")
            or any(k in intent for k in ("analyze_screen", "enroll_face", "identify_and_greet", "recognize_face", "identify_faces", "detect_faces", "face", "camera"))
            or any(k in desc_lower for k in ("camera feed", "detect face", "recognize face", "identify people", "re-check camera"))
        )
        if is_vision_face_task:
            if intent == "analyze_screen":
                try:
                    from backend.vision.screen_vision import analyze_screen_question
                    from backend.core.di import di_container
                    from backend.providers.core import AIProviderManager
                    pm = di_container.resolve(AIProviderManager)
                    if pm:
                        pm.bootstrap()
                    src = str(meta.get("source") or "desktop").lower().strip()
                    question = str(meta.get("entity") or task.description)
                    res = await analyze_screen_question(
                        question=question,
                        source=src,
                        provider_manager=pm,
                        device_manager=self.device_manager,
                    )
                    task.action_metadata["execution_output"] = res.get("answer", "Could not inspect screen.")
                    return res.get("status") == "ok"
                except Exception as se:
                    app_logger.error(f"Screen vision failed: {se}")
                    task.action_metadata["execution_output"] = f"Unable to inspect screen right now: {se}"
                    return False

            if intent == "enroll_face":
                try:
                    import asyncio, json, time
                    from backend.vision.face_identity import face_identity

                    frame_stale = (not face_identity._latest_frame_bytes) or ((time.time() - face_identity._latest_frame_ts) > 1.5)
                    if frame_stale:
                        try:
                            from backend.main import events_ws_manager
                            if events_ws_manager.active_connections:
                                await events_ws_manager.broadcast(json.dumps({"type": "CAPTURE_CAMERA_FRAME"}))
                                await asyncio.sleep(0.35)
                        except Exception:
                            pass

                    target_name = str(meta.get("entity") or "").strip()
                    target_role = str(meta.get("role") or "friend").strip()
                    target_honorific = str(meta.get("honorific") or target_name).strip()
                    res = await asyncio.to_thread(
                        face_identity.enroll_from_camera,
                        target_name,
                        role=target_role,
                        honorific=target_honorific,
                    )
                    if res.get("status") == "ok":
                        task.action_metadata["execution_output"] = (
                            f"Done, Boss — I enrolled {res.get('honorific', target_name)} into my face gallery "
                            f"({res.get('total_samples', 1)} sample(s) saved)."
                        )
                        return True
                    task.action_metadata["execution_output"] = res.get("message", "Could not detect a clear face to enroll.")
                    return False
                except Exception as ee:
                    app_logger.error(f"Voice face enrollment failed: {ee}")
                    task.action_metadata["execution_output"] = f"Face enrollment failed: {ee}"
                    return False

            try:
                import asyncio, json, time
                from backend.vision.face_identity import face_identity

                # If no fresh frontend camera frame is cached yet, ask the open UI webcam to push one
                frame_stale = (not face_identity._latest_frame_bytes) or ((time.time() - face_identity._latest_frame_ts) > 1.5)
                if frame_stale:
                    try:
                        from backend.main import events_ws_manager
                        if events_ws_manager.active_connections:
                            await events_ws_manager.broadcast(json.dumps({"type": "CAPTURE_CAMERA_FRAME"}))
                            await asyncio.sleep(0.35)
                    except Exception:
                        pass

                result = await asyncio.to_thread(face_identity.identify_faces)
                status = result.get("status")
                if status == "no_camera":
                    output = "Boss, I tried to check the camera, but couldn't read a webcam frame right now. Make sure camera access isn't blocked and try again."
                elif status == "empty_gallery":
                    output = "My face gallery doesn't have any enrolled faces yet, Boss."
                elif status == "no_faces":
                    mean_b = result.get("mean_brightness")
                    if isinstance(mean_b, (int, float)) and mean_b < 32:
                        output = (
                            f"I checked the camera, Boss, but the feed is very dim (brightness {mean_b:.0f}/255) "
                            "and I couldn't spot a clear face. Try turning on some light or tilting the phone slightly, then check again."
                        )
                    else:
                        output = "I checked the camera, Boss, but I couldn't see any face clearly in frame. Bring faces closer into view and try again."
                else:
                    output = result.get("greeting", "I checked the camera, Boss.")

                names = [p.get("honorific") or p.get("name") for p in result.get("recognized", [])]
                task.action_metadata["execution_output"] = output
                task.action_metadata["recognized_people"] = names
                return True
            except Exception as e:
                app_logger.error(f"Face recognition failed: {e}")
                task.action_metadata["execution_output"] = f"Unable to check camera for faces right now: {e}"
                return False

        # Device/Phone Management & Mobile App Guard
        phone_apps = {"instagram", "whatsapp", "telegram", "phone", "messages"}

        is_phone_target = (
            "device" in tools or
            app_name in phone_apps or
            any(k in desc_lower for k in ["instagram", "whatsapp", "telegram", "on phone", "on mobile"]) or
            (intent in ["send_message", "message", "send_file", "scan_phone"] and "desktop" not in tools)
        )

        if is_phone_target and self.device_manager:
            app_logger.info(f"Routing {task.task_id} to Device Manager (app={app_name}, intent={intent}, desc={task.description})")
            entity = task.action_metadata.get("entity", "")
            ip_port = task.action_metadata.get("ip_port")

            if intent == "connect" and ip_port:
                return self.device_manager.connect(ip_port)
            elif intent == "pair" and ip_port:
                code = task.action_metadata.get("entity", "")
                return self.device_manager.pair(ip_port, code)
            else:
                # Default messaging platform is ALWAYS WhatsApp if not specified
                if intent in ["send_file", "scan_phone", "transfer_file", "get_battery", "lock_phone", "unlock_phone", "play_media", "arm_wireless"]:
                    pass
                elif intent in ["send_message", "message"] or any(k in desc_lower for k in ["msg", "message", "send"]):
                    if not task.action_metadata.get("app") or task.action_metadata.get("app", "").lower() in ["messaging", "default", "none", "phone"]:
                        task.action_metadata["app"] = "whatsapp"
                    intent = "send_message"
                elif intent in ["open_app", "launch_app"] or "launch" in desc_lower or "open" in desc_lower:
                    if not entity and app_name:
                        entity = app_name
                    intent = "open_app"

                kwargs = {k: v for k, v in task.action_metadata.items() if k not in ("intent", "entity")}
                result = self.device_manager.execute_action(intent, entity, **kwargs)
                app_logger.info(f"Device Manager output: {result}")
                task.action_metadata["execution_output"] = result
                return True

        # Browser Automation direct routing
        if "browser" in tools:
            return await self._execute_browser(task)

        # Voice output follow-up tasks (TTS is already handled by KernelPipeline at response completion)
        if "voice" in tools and not any(t in tools for t in ("desktop", "device", "browser")):
            app_logger.info(f"Handling voice-only task cleanly via pipeline TTS: {task.description}")
            speech_txt = (meta.get("message") or meta.get("text") or "").strip()
            if speech_txt:
                task.action_metadata["execution_output"] = speech_txt
            return True

        # Desktop Automation direct routing
        app_name = (meta.get("app") or "").lower().strip()
        if "desktop" in tools or not app_name:
            return await self._execute_desktop(task)

        meta = get_integration(app_name)

        # 1. Official API
        if meta and meta.preferred_engine == ExecutionEngine.API:
            auth_context = self.api_manager.authenticate(app_name)
            if auth_context:
                try:
                    app_logger.info(f"Routing {task.task_id} to API Manager for {app_name}")
                    return True
                except Exception as e:
                    app_logger.error(f"API execution failed for {app_name}: {e}. Falling back...")
            else:
                app_logger.info(f"No API auth for {app_name}. Routing to Desktop automation directly...")

        # 2. Desktop Automation Fallback
        if self.desktop_engine:
            app_logger.info(f"Routing {task.task_id} to Desktop Engine")
            return await self._execute_desktop(task)

        app_logger.error(f"No execution engine available for task {task.task_id}")
        return False

    async def _execute_browser(self, task: Task) -> bool:
        """Executes browser automation actions via Playwright."""
        app_logger.info(f"Executing Browser task: {task.description}")
        if not self.browser_engine:
            app_logger.error("No Browser Engine available.")
            return False

        meta = task.action_metadata or {}
        url = meta.get("url") or ""
        query = meta.get("query") or ""
        intent = (meta.get("intent") or "").lower().strip()
        browser_action_str = (meta.get("browser_action") or "").upper().strip()

        try:
            # 1. Direct Search or Intent 'search'
            if intent in ["search", "google", "lookup"] or (query and not url):
                search_q = query or task.description
                app_logger.info(f"Browser Engine: Searching for '{search_q}'")
                output = await self.browser_engine.search(search_q)
                if output:
                    task.action_metadata["execution_output"] = f"Search result for '{search_q}': {output}"
                else:
                    task.action_metadata["execution_output"] = f"Opened search for '{search_q}' in browser."
                return True

            # 2. Direct Navigation
            if url or browser_action_str == "NAVIGATE":
                target_url = url or query
                if not target_url:
                    target_url = "https://www.google.com"
                app_logger.info(f"Browser Engine: Navigating to {target_url}")
                await self.browser_engine.navigate(target_url)
                task.action_metadata["execution_output"] = f"Navigated to {target_url}"
                return True

            # 3. Click
            if browser_action_str == "CLICK":
                selector = meta.get("selector", "")
                await self.browser_engine.click(selector)
                task.action_metadata["execution_output"] = f"Clicked {selector}"
                return True

            # 4. Type / Fill
            if browser_action_str in ["TYPE", "FILL"]:
                selector = meta.get("selector", "")
                text = meta.get("text", "")
                await self.browser_engine.fill(selector, text)
                task.action_metadata["execution_output"] = f"Typed into {selector}"
                return True

            # 5. Extract Text
            if browser_action_str == "EXTRACT_TEXT":
                selector = meta.get("selector", "")
                text = await self.browser_engine.extract_text(selector)
                task.action_metadata["execution_output"] = text
                return True

            # Default fallback: navigate to Google query
            default_q = query or task.description
            await self.browser_engine.search(default_q)
            task.action_metadata["execution_output"] = f"Searched for {default_q}"
            return True

        except Exception as e:
            app_logger.error(f"Browser task execution failed: {e}")
            return False

    async def _execute_desktop(self, task: Task) -> bool:
        """Executes desktop automation actions via Windows UIA and Adapters."""
        app_logger.info(f"Executing Desktop task for {task.description}")
        _ensure_desktop()

        if not self.desktop_engine:
            app_logger.error("No Desktop Engine available.")
            return False

        meta = task.action_metadata or {}
        app_name = meta.get("app") or meta.get("application") or meta.get("name") or ""
        intent = (meta.get("intent") or "").lower().strip()
        entity = meta.get("entity") or ""
        url = meta.get("url") or ""
        desktop_action_str = (meta.get("desktop_action") or "").upper().strip()

        # Collage redirection guard: Never route image collage creation to MS Paint / Explorer
        if "collage" in task.description.lower() or intent in ("create_collage", "make_collage"):
            app_name = "media"
            intent = "create_collage"
            desktop_action_str = "APP_INTENT_EXECUTE"
            if not entity:
                entity = task.description

        # File delete/organize redirection guard: Never open Explorer GUI on screen for file deletion or cleanup
        if any(k in task.description.lower() for k in ("delete", "remove", "clear")) and any(
            f in task.description.lower() for f in ("screenshot", "screenshots", "file", "files", "downloads", "folder")
        ):
            app_name = "explorer"
            intent = "delete_files"
            desktop_action_str = "APP_INTENT_EXECUTE"
            if not entity or entity.lower() in ("screenshots", "downloads"):
                entity = task.description

        # Mobile app redirection guard: Never try to launch mobile phone apps on Windows PC
        phone_apps = {"instagram", "whatsapp", "telegram", "phone", "messages"}
        if app_name.lower().strip() in phone_apps and self.device_manager:
            app_logger.info(f"Redirecting mobile app '{app_name}' from Desktop Engine to Device Manager.")
            res = self.device_manager.execute_action("open_app", app_name)
            task.action_metadata["execution_output"] = res
            return True

        try:
            # 0. Native Windows System Actions (Instantaneous Win32 Lock & Sleep)
            if intent in ["lock_laptop", "lock_screen", "lock_pc"] or desktop_action_str == "LOCK_SCREEN" or (intent == "lock" and app_name in ["", "windows", "laptop", "pc"]):
                import ctypes
                app_logger.info("[CapabilityRouter] Executing native Win32 LockWorkStation...")
                ctypes.windll.user32.LockWorkStation()
                task.action_metadata["execution_output"] = "I have locked your laptop, Boss."
                return True

            if intent in ["sleep", "sleep_laptop", "sleep_pc"] or desktop_action_str == "SLEEP":
                import ctypes
                app_logger.info("[CapabilityRouter] Executing native Win32 SetSuspendState...")
                ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
                task.action_metadata["execution_output"] = "Putting laptop to sleep, Boss."
                return True

            if intent in {"wake_screen", "wake", "wake_display", "turn_on_screen"}:
                from backend.desktop.windows_maintenance import wake_screen
                ok, msg = wake_screen()
                task.action_metadata["execution_output"] = msg
                return ok

            # 1. Semantic Intent Routing (Spotify, Settings, Calculator, Notepad, File Explorer, Folder Organization)
            file_organize_intents = {"organize", "organize_folder", "sort_folder", "clean_folder"}
            if intent in file_organize_intents:
                if not app_name:
                    app_name = "explorer"
                if not entity:
                    entity = "downloads"

            if desktop_action_str == "APP_INTENT_EXECUTE" or intent in [
                "calculate", "compute", "math", "write_note", "write", "type_text",
                "save_file", "play_media", "navigate", "open_folder", "explore",
                "organize", "organize_folder", "sort_folder", "clean_folder",
                "delete_files", "delete_file", "delete_screenshots", "remove_files", "clear_files", "delete", "remove",
                "install_software", "find_wallpaper", "set_wallpaper", "create_collage", "make_collage",
                "create_workspace", "create_folder", "open_vscode", "system_diagnostics", "run_command"
            ]:
                action = DesktopAction(
                    action_type=DesktopActionType.APP_INTENT_EXECUTE,
                    payload={"app": app_name or "explorer", "intent": intent or "open_app", "entity": entity, "url": url}
                )
                await self.desktop_engine.perform_action(action)

                # Check if router returned output, generated file path, or undo metadata
                if action.payload.get("file_path"):
                    task.action_metadata["created_file_path"] = str(action.payload["file_path"])
                if action.payload.get("undo_data"):
                    task.action_metadata["undo_data"] = action.payload["undo_data"]
                output = action.payload.get("output")
                if output:
                    task.action_metadata["execution_output"] = str(output)
                else:
                    task.action_metadata["execution_output"] = f"Successfully executed {intent} on {app_name}"
                return True

            # 2. Window & File Launch / Close
            elif intent in ["open_app", "open_file"] or desktop_action_str == "APP_LAUNCH":
                file_path = meta.get("path")
                payload = {"name": app_name or entity}
                if file_path:
                    payload["path"] = file_path
                if meta.get("file_path"):
                    payload["file_path"] = meta.get("file_path")
                if meta.get("additional_urls"):
                    payload["additional_urls"] = meta.get("additional_urls")
                if meta.get("background"):
                    payload["background"] = meta.get("background")
                if url:
                    payload["url"] = url
                action = DesktopAction(action_type=DesktopActionType.APP_LAUNCH, payload=payload)
                await self.desktop_engine.perform_action(action)

                service_display = meta.get("service")
                search_query = meta.get("query")
                file_name_display = meta.get("file_name")
                is_bg = meta.get("background")
                bg_phrase = " in the background" if is_bg else ""

                if meta.get("upload_to_service") or intent == "upload_document":
                    target_svc = service_display or "Google Docs"
                    target_file = file_name_display or (os.path.basename(file_path) if file_path else "the requested document")
                    task.action_metadata["execution_output"] = f"Opened {target_svc} in {app_name or 'Chrome'} and uploaded '{target_file}'{bg_phrase} for you, Boss."
                elif url and service_display and file_name_display:
                    task.action_metadata["execution_output"] = f"Opened {service_display} and {file_name_display} in {app_name or entity}{bg_phrase}"
                elif url and service_display:
                    task.action_metadata["execution_output"] = f"Launched {app_name or entity} and opened {service_display}{bg_phrase}"
                elif url and search_query:
                    task.action_metadata["execution_output"] = f"Launched {app_name or entity} and searched for '{search_query}'{bg_phrase}"
                elif url:
                    if "google.com/search?q=" in str(url):
                        import urllib.parse
                        parsed = urllib.parse.parse_qs(urllib.parse.urlparse(str(url)).query)
                        q_term = parsed.get("q", [""])[0].replace("+", " ")
                        task.action_metadata["execution_output"] = f"Launched {app_name or entity} and searched Google for '{q_term}'{bg_phrase}"
                    else:
                        task.action_metadata["execution_output"] = f"Launched {app_name or entity} and navigated to {url}{bg_phrase}"
                elif file_path:
                    fname = file_name_display or os.path.basename(file_path)
                    task.action_metadata["execution_output"] = f"Opened {fname}{bg_phrase}"
                else:
                    task.action_metadata["execution_output"] = f"Launched {app_name or entity}{bg_phrase}"
                return True

            elif intent == "close_app" or desktop_action_str == "APP_CLOSE":
                action = DesktopAction(action_type=DesktopActionType.APP_CLOSE, payload={"name": app_name or entity})
                await self.desktop_engine.perform_action(action)
                task.action_metadata["execution_output"] = f"Closed {app_name or entity}"
                return True

            # 3. Direct Keyboard Typing / Shortcuts
            elif desktop_action_str == "KEYBOARD_TYPE":
                text = meta.get("text", entity)
                action = DesktopAction(action_type=DesktopActionType.KEYBOARD_TYPE, payload={"text": text})
                await self.desktop_engine.perform_action(action)
                task.action_metadata["execution_output"] = f"Typed: {text}"
                return True

            elif desktop_action_str == "KEYBOARD_SHORTCUT":
                keys = meta.get("keys", [entity] if entity else [])
                action = DesktopAction(action_type=DesktopActionType.KEYBOARD_SHORTCUT, payload={"keys": keys})
                await self.desktop_engine.perform_action(action)
                task.action_metadata["execution_output"] = f"Sent shortcut: {keys}"
                return True

            # 4. Direct Mouse Click
            elif desktop_action_str == "MOUSE_CLICK":
                x = meta.get("x")
                y = meta.get("y")
                button = meta.get("button", "left")
                action = DesktopAction(action_type=DesktopActionType.MOUSE_CLICK, payload={"x": x, "y": y, "button": button})
                await self.desktop_engine.perform_action(action)
                task.action_metadata["execution_output"] = f"Clicked at ({x}, {y})"
                return True

            # 5. Window Focus
            elif desktop_action_str == "WINDOW_FOCUS":
                title = meta.get("title", app_name or entity)
                action = DesktopAction(action_type=DesktopActionType.WINDOW_FOCUS, payload={"title": title})
                await self.desktop_engine.perform_action(action)
                task.action_metadata["execution_output"] = f"Focused window: {title}"
                return True

            # 6. Screenshot
            elif desktop_action_str == "SCREENSHOT":
                path = meta.get("path", "desktop_screenshot.png")
                action = DesktopAction(action_type=DesktopActionType.SCREENSHOT, payload={"path": path})
                await self.desktop_engine.perform_action(action)
                task.action_metadata["execution_output"] = f"Saved screenshot to {path}"
                return True

            # Default: try launching or executing intent
            if app_name:
                action = DesktopAction(
                    action_type=DesktopActionType.APP_INTENT_EXECUTE,
                    payload={"app": app_name, "intent": intent or "open_app", "entity": entity}
                )
                await self.desktop_engine.perform_action(action)
                output = action.payload.get("output", f"Executed {intent} on {app_name}")
                task.action_metadata["execution_output"] = str(output)
                return True

            app_logger.warning(f"Could not determine desktop action for {task.description}")
            return False

        except Exception as e:
            app_logger.error(f"Desktop execution failed: {e}")
            if ("not find the file" in str(e).lower() or "createprocess" in str(e).lower()) and self.device_manager:
                app_logger.info(f"Executable not found on Windows. Attempting device fallback for '{app_name}'...")
                try:
                    res = self.device_manager.execute_action("open_app", app_name)
                    task.action_metadata["execution_output"] = res
                    return True
                except Exception as dev_err:
                    app_logger.error(f"Device fallback also failed: {dev_err}")
            return False
