import asyncio
import re
import socket
import time
import json
import sys
import subprocess
from collections import OrderedDict
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Response, Request
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional, Dict, Any, List, Tuple
from pydantic import BaseModel

# Globally guarantee that any subprocess invoked on Windows runs with CREATE_NO_WINDOW
_orig_subprocess_run = subprocess.run
def _silent_subprocess_run(cmd, *args, **kwargs):
    if sys.platform == 'win32' and 'creationflags' not in kwargs:
        kwargs['creationflags'] = 0x08000000
    return _orig_subprocess_run(cmd, *args, **kwargs)
subprocess.run = _silent_subprocess_run

from backend.settings.core import SettingsSystem
from backend.kernel.core import NovaKernel, KernelLogger
from backend.kernel.schema import KernelRequest, KernelState
from backend.kernel.events import KernelEventBus
from backend.chat.core import ChatSystem
from backend.chat.schema import ChatMessage, ChatMessageType
from backend.core.logger import app_logger
import os
from backend.core.environment import load_environment
load_environment()

from backend.providers.core import AIProviderManager
from backend.providers.schema import GenerationRequest, Message as ProviderMessage, Role as ProviderRole, ProviderType
from backend.core.di import di_container, bootstrap_di

# Dependency Injection Containers
bootstrap_di()
settings = SettingsSystem()
kernel = NovaKernel()
chat = di_container.resolve(ChatSystem)
provider_manager = di_container.resolve(AIProviderManager)
boot_time = time.time()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup Sequence
    app_logger.info("Initializing ADA Runtime Bootstrap...")

    # Load Settings
    await settings.initialize()
    app_logger.info(f"Loaded Settings Profile: {settings.active_profile.profile_id if settings.active_profile else 'None'}")

    # Initialize Kernel
    await kernel.startup()

    # Initialize Provider Manager
    provider_manager.bootstrap()

    from backend.core.environment import is_cloud_mode
    cloud_mode = is_cloud_mode()

    # Wire shared AIProviderManager into MemoryEngine consolidator for semantic summarization
    try:
        from backend.memory.core import MemoryEngine
        mem_engine = di_container.resolve(MemoryEngine)
        if mem_engine and getattr(mem_engine, "consolidator", None):
            mem_engine.consolidator.provider_manager = provider_manager
    except Exception as me:
        app_logger.debug(f"Memory consolidator provider wiring notice: {me}")

    if not cloud_mode:
        # Start Auto-ADB Scanner (Local mode only)
        try:
            from backend.devices.core import DeviceManager
            from backend.devices.auto_connect import start_auto_adb
            app.state.zeroconf_tuple = start_auto_adb(DeviceManager())
        except Exception as e:
            app_logger.error(f"Failed to start Auto-ADB: {e}")

        # Start Real-Time Phone Notification Watcher, Focus Shield & Privacy WindowObserver
        try:
            from backend.devices.notification_watcher import notification_watcher
            from backend.core.focus_shield import focus_shield
            from backend.context.window_observer import window_observer
            from backend.devices.telegram_bot_bridge import telegram_bot_bridge
            notification_watcher.start(events_manager=events_ws_manager, interval_seconds=5.0)
            focus_shield.start(events_manager=events_ws_manager, interval_seconds=3.0)
            window_observer.start(interval_seconds=10.0)
            telegram_bot_bridge.start()
        except Exception as nw_err:
            app_logger.warning(f"Failed to start Watchers / Focus Shield: {nw_err}")

        # Start Autonomous "Hey ADA" Wake Word Engine (Local mode only)
        try:
            from backend.voice.wake_word import WakeWordService
            loop = asyncio.get_running_loop()

            async def _async_wake_detected(wake_phrase: str, directive: str, oral_text: str):
                active_agent = getattr(app.state.wake_service, "last_wake_agent", "ada") if getattr(app.state, "wake_service", None) else "ada"
                await events_ws_manager.broadcast(json.dumps({
                    "type": "WAKE_WORD_DETECTED",
                    "wake_phrase": wake_phrase,
                    "directive": directive,
                    "oral_response": oral_text,
                    "agent": active_agent,
                }))
                # Show & speak the called specialist's own portrait/voice immediately (when no tail command yet)
                if active_agent != "ada" and not (directive or "").strip():
                    tagged = f"[{active_agent.upper()}] {oral_text}"
                    await chat_ws_manager.broadcast(json.dumps({
                        "type": "message_complete",
                        "message": {
                            "id": f"wake-{active_agent}-{int(time.time() * 1000)}",
                            "role": "assistant",
                            "content": tagged,
                            "agent": active_agent,
                        }
                    }))

            async def _async_listening_state(msg: str):
                if msg == "idle":
                    await events_ws_manager.broadcast(json.dumps({
                        "type": "RESPONSE_COMPLETED"
                    }))
                else:
                    await events_ws_manager.broadcast(json.dumps({
                        "type": "WAKE_WORD_LISTENING",
                        "message": msg
                    }))

            async def _async_directive_ready(directive_text: str):
                if not directive_text or not str(directive_text).strip():
                    return
                directive_clean = str(directive_text).strip()
                conv_id = "default"
                app_logger.info(f"[WakeWord Dispatch] Executing directive: '{directive_clean}'")

                user_msg = ChatMessage(type=ChatMessageType.USER, content=directive_clean)
                await chat.add_message(conv_id, user_msg)
                await chat_ws_manager.broadcast(json.dumps({
                    "type": "message_user",
                    "message": {
                        "id": user_msg.message_id,
                        "role": "user",
                        "content": directive_clean,
                        "timestamp": int(time.time() * 1000)
                    }
                }))

                ast_msg = ChatMessage(type=ChatMessageType.ASSISTANT, content="")
                await chat.add_message(conv_id, ast_msg)
                await chat_ws_manager.broadcast(json.dumps({
                    "type": "message_chunk",
                    "message": {
                        "id": ast_msg.message_id,
                        "role": "assistant",
                        "content": "Thinking..."
                    }
                }))

                try:
                    req = KernelRequest(user_input=directive_clean, conversation_id=conv_id)
                    res = await kernel.dispatch(req)
                    ast_content = res.content if res and res.content else "Directive completed, Boss."
                except Exception as ke:
                    app_logger.error(f"[WakeWord Dispatch] Kernel error: {ke}")
                    ast_content = f"Encountered an issue executing that command: {str(ke)}"

                active_agent = getattr(app.state.wake_service, "last_wake_agent", "ada") if getattr(app.state, "wake_service", None) else "ada"
                if active_agent != "ada" and not ast_content.lstrip().startswith("["):
                    ast_content = f"[{active_agent.upper()}] {ast_content}"
                ast_msg.content = ast_content
                await chat_ws_manager.broadcast(json.dumps({
                    "type": "message_complete",
                    "message": {
                        "id": ast_msg.message_id,
                        "role": "assistant",
                        "content": ast_content,
                        "agent": active_agent,
                    }
                }))

            def _sync_wake(w: str, d: str, o: str):
                asyncio.run_coroutine_threadsafe(_async_wake_detected(w, d, o), loop)

            def _sync_listening_state(msg: str):
                asyncio.run_coroutine_threadsafe(_async_listening_state(msg), loop)

            def _sync_directive(d: str):
                asyncio.run_coroutine_threadsafe(_async_directive_ready(d), loop)

            def _sync_barge_in():
                asyncio.run_coroutine_threadsafe(
                    events_ws_manager.broadcast(json.dumps({"type": "WAKE_WORD_BARGE_IN"})),
                    loop,
                )

            wake_service = WakeWordService(
                on_wake_detected=_sync_wake,
                on_listening_state=_sync_listening_state,
                on_directive_ready=_sync_directive,
                on_barge_in=_sync_barge_in,
            )
            wake_service.start()
            app.state.wake_service = wake_service
            app_logger.info("Autonomous Wake Word Listener Engine successfully initialized and active.")
        except Exception as e:
            app_logger.error(f"Failed to start Wake Word Engine: {e}")

        # Auto-start Cloudflare Remote Tunnel for Mobile Phone access (Local mode only)
        try:
            from backend.cloud.tunnel import tunnel_manager
            asyncio.create_task(asyncio.to_thread(tunnel_manager.start_tunnel, 8000))
        except Exception as te:
            app_logger.warning(f"Failed to auto-start Cloudflare tunnel: {te}")

        # Pre-probe fastest IPv6/IPv4 EdgeTTS route so ADA neural voice connects on first spoken phrase
        asyncio.create_task(_probe_edgetts_families())

        # Pre-warm local RVC specialist voices (LEON & WESKER) asynchronously on live server boot
        import sys as _sys
        _main_pkg = str(getattr(_sys.modules.get("__main__"), "__package__", "") or "").lower()
        _is_test_runner = (
            _main_pkg.startswith(("unittest", "pytest", "_pytest"))
            or bool(os.getenv("PYTEST_CURRENT_TEST"))
            or os.getenv("ADA_PRELOAD_RVC", "1").strip().lower() in ("0", "false", "no")
        )
        if not _is_test_runner:
            from backend.voice.providers import refresh_edgetts_voice_roster

            app.state.voice_roster_task = asyncio.create_task(refresh_edgetts_voice_roster())
            async def _prewarm_rvc_voices():
                try:
                    from backend.voice.kokoro_tts import kokoro_tts_engine
                    from backend.voice.rvc_engine import rvc_voice_engine
                    from backend.voice.sonia_cloner import sonia_voice_cloner

                    app_logger.info("[Voice] Pre-warming local voice engines (Kokoro offline + LEON/WESKER RVC) in background...")
                    kokoro_res = await asyncio.to_thread(kokoro_tts_engine.preload)
                    sonia_res = (
                        await asyncio.to_thread(sonia_voice_cloner.preload)
                        if sonia_voice_cloner.is_available()
                        else {"available": False, "loaded": False}
                    )
                    rvc_res = await asyncio.to_thread(rvc_voice_engine.preload)
                    app_logger.info(f"[Voice] Background pre-warm complete: kokoro={kokoro_res}, sonia={sonia_res}, rvc={rvc_res}")
                except asyncio.CancelledError:
                    pass
                except Exception as rvc_err:
                    app_logger.warning(f"[Voice] Background pre-warm skipped: {rvc_err}")

            app.state.rvc_preload_task = asyncio.create_task(_prewarm_rvc_voices())
    else:
        app_logger.info("ADA running in 24/7 CLOUD mode (local hardware listeners skipped; awaiting Windows worker via /ws/worker).")

    app_logger.info(f"ADA Runtime Successfully Booted in {(time.time() - boot_time) * 1000:.2f}ms")
    app_logger.info(f"Loaded Modules: SettingsSystem, NovaKernel, EventBus, ChatSystem, ProviderManager (cloud={cloud_mode})")
    app_logger.info(f"Version: 1.0.0, Environment: Production")

    yield

    # Shutdown Sequence
    app_logger.info("Initiating ADA Runtime Shutdown...")
    try:
        from backend.devices.notification_watcher import notification_watcher
        from backend.core.focus_shield import focus_shield
        from backend.context.window_observer import window_observer
        from backend.devices.telegram_bot_bridge import telegram_bot_bridge
        await notification_watcher.stop()
        await focus_shield.stop()
        await window_observer.stop()
        await telegram_bot_bridge.stop()
    except Exception:
        pass
    try:
        from backend.cloud.tunnel import tunnel_manager
        tunnel_manager.stop_tunnel()
    except Exception:
        pass
    try:
        if hasattr(app.state, "zeroconf_tuple"):
            zc, browser = app.state.zeroconf_tuple
            zc.close()
    except Exception:
        pass
    try:
        if hasattr(app.state, "wake_service") and app.state.wake_service:
            app.state.wake_service.stop()
    except Exception:
        pass
    try:
        for attr in ("rvc_preload_task", "voice_roster_task"):
            bg_task = getattr(app.state, attr, None)
            if bg_task and not bg_task.done():
                bg_task.cancel()
    except Exception:
        pass
    await kernel.shutdown()
    app_logger.info("ADA Runtime Terminated Gracefully.")

app = FastAPI(title="ADA API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def remote_perimeter_guard(request: Request, call_next):
    """Requires signed PIN/TOTP session token for remote (tunnel/LAN) API access."""
    from fastapi.responses import JSONResponse
    from backend.core.auth import remote_auth

    path = request.url.path or "/"
    public_paths = {
        "/health",
        "/ready",
        "/mobile",
        "/api/cloud/auth/login",
        "/api/cloud/auth/status",
        "/api/communication/devices/pair",
    }
    if request.method == "OPTIONS" or path in public_paths or not remote_auth.is_remote_request(request):
        return await call_next(request)

    if not remote_auth.is_request_authenticated(request):
        return JSONResponse(
            status_code=401,
            content={"detail": "Authentication required. Open /mobile and unlock with your ADA PIN."},
        )
    return await call_next(request)

@app.get("/health")
async def health_check():
    from backend.core.environment import is_cloud_mode
    from backend.cloud.worker_relay import remote_worker_relay
    return {
        "status": "ok",
        "mode": "cloud" if is_cloud_mode() else "local",
        "windows_worker_online": remote_worker_relay.is_connected(),
        "providers": [p.provider_type.value for p in provider_manager.registry.list_providers()],
    }

@app.websocket("/ws/worker")
async def websocket_worker(websocket: WebSocket, token: Optional[str] = None):
    """Outbound WebSocket bridge for local Windows worker agents."""
    from backend.core.environment import is_cloud_mode
    expected = os.getenv("ADA_WORKER_TOKEN", "").strip()
    if is_cloud_mode() and not expected:
        await websocket.close(code=1008)
        return
    if expected and token != expected:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    from backend.cloud.worker_relay import remote_worker_relay
    await remote_worker_relay.register(websocket)
    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            if msg.get("type") == "TASK_RESULT":
                remote_worker_relay.resolve_response(msg)
    except WebSocketDisconnect:
        await remote_worker_relay.unregister(websocket)
    except Exception as e:
        app_logger.warning(f"Worker WS closed: {e}")
        await remote_worker_relay.unregister(websocket)

from backend.routers.integrations import router as integrations_router
app.include_router(integrations_router)

from backend.devices.touchpad import router as touchpad_router
app.include_router(touchpad_router)

from backend.cloud.tunnel import router as cloud_router
app.include_router(cloud_router)

from backend.communication.router import router as communication_router
app.include_router(communication_router)

from backend.routers.mission_control import router as mission_control_router
app.include_router(mission_control_router)

from backend.routers.taskbar import router as taskbar_router
app.include_router(taskbar_router)

from fastapi.responses import HTMLResponse
from backend.cloud.tunnel import get_mobile_hub
app.get("/mobile", response_class=HTMLResponse)(get_mobile_hub)

# Hermes Procedural Skills & Tiered Memory APIs
from backend.capabilities.skill_engine import skill_engine
from backend.memory.tiered_memory import tiered_memory

@app.get("/api/skills")
async def list_skills():
    """Returns list of auto-learned and built-in procedural skills."""
    return {"status": "SUCCESS", "skills": skill_engine.list_skills()}

@app.post("/api/skills/{skill_name}/run")
async def run_skill(skill_name: str, payload: dict = None):
    """Executes a procedural skill."""
    kwargs = payload or {}
    return skill_engine.execute_skill(skill_name, **kwargs)

@app.post("/api/skills/synthesize")
async def synthesize_skill(payload: dict):
    """Synthesizes and AST-validates a new skill, staging it in pending/ for approval."""
    name = payload.get("name", "")
    code = payload.get("code", "")
    desc = payload.get("description", "")
    return skill_engine.synthesize_skill(name, code, desc)

@app.post("/api/skills/{skill_name}/approve")
async def approve_skill(skill_name: str):
    """Promotes an AST-verified pending skill after user review."""
    return skill_engine.approve_skill(skill_name)

@app.post("/api/skills/{skill_name}/reject")
async def reject_skill(skill_name: str):
    """Removes a pending synthesized skill."""
    return skill_engine.reject_skill(skill_name)

@app.get("/api/actions/log")
async def get_action_audit_log(limit: int = 40):
    """Returns recent SQLite action audit records and 24h summary stats."""
    from backend.database.action_log import action_audit_log
    return {
        "status": "ok",
        "items": action_audit_log.get_recent(limit=limit),
        "stats_24h": action_audit_log.get_daily_stats(hours=24.0),
    }

@app.post("/api/actions/undo")
async def undo_last_action():
    """Undoes the most recent reversible action."""
    from backend.kernel.undo_manager import undo_manager
    res = await asyncio.to_thread(undo_manager.undo_last)
    await events_ws_manager.broadcast(json.dumps({"type": "ACTION_UNDONE", "payload": res}))
    return res

@app.get("/api/actions/pending")
async def get_pending_confirmations():
    """Lists actions waiting on ActionGuard approval."""
    from backend.core.permissions import permission_manager
    return {"status": "ok", "pending": permission_manager.get_pending()}

@app.post("/api/actions/confirm")
async def resolve_pending_confirmation(payload: dict):
    """Approves or rejects a staged ActionGuard confirmation and executes if approved."""
    from backend.core.permissions import permission_manager
    conf_id = payload.get("confirmation_id")
    approved = bool(payload.get("approved", False))
    rec = permission_manager.resolve_confirmation(conf_id, approved=approved)
    if not rec:
        return {"status": "ERROR", "message": "Pending confirmation not found."}
    if not approved:
        return {"status": "CANCELLED", "message": "Action rejected by user."}

    from backend.planner.schema import Task
    from backend.kernel.capability_router import CapabilityRouter
    from backend.browser.core import BrowserEngine
    from backend.desktop.core import DesktopEngine
    from backend.devices.core import DeviceManager
    from backend.services.api_manager import APIManager
    from backend.database.action_log import action_audit_log

    staged_task = Task(**rec["task"])
    staged_task.action_metadata["_confirmed"] = True
    browser = di_container.resolve(BrowserEngine)
    desktop = di_container.resolve(DesktopEngine)
    cap_r = CapabilityRouter(api_manager=APIManager(), browser_engine=browser, desktop_engine=desktop, device_manager=DeviceManager())
    ok = await cap_r.route_task(staged_task)
    out = staged_task.action_metadata.get("execution_output") or ("Done, Boss." if ok else "Action failed.")
    undo_meta = staged_task.action_metadata.get("undo_data") or {}
    action_audit_log.log_action(
        execution_id=conf_id or "manual",
        task_id=staged_task.task_id,
        intent=str(staged_task.action_metadata.get("intent", "")),
        app=str(staged_task.action_metadata.get("app", "")),
        entity=str(staged_task.action_metadata.get("entity", "")),
        risk_tier=rec.get("tier", "CONFIRM"),
        status="verified" if ok else "failed",
        verification_status="SUCCESS" if ok else "FAILED",
        output_summary=str(out),
        undo_type=undo_meta.get("undo_type"),
        undo_payload=undo_meta if undo_meta else None,
    )
    return {"status": "SUCCESS" if ok else "ERROR", "output": str(out)}

@app.get("/api/memory/tiered")
async def get_tiered_memory():
    """Returns USER.md and MEMORY.md profiles."""
    return {
        "status": "SUCCESS",
        "user_profile": tiered_memory.read_user_profile(),
        "system_facts": tiered_memory.read_system_facts()
    }

def _serialize_memory_item(item) -> Dict[str, Any]:
    return {
        "id": item.memory_id,
        "type": item.memory_type.value if hasattr(item.memory_type, "value") else str(item.memory_type),
        "content": item.content,
        "importance": round(float(getattr(item, "importance", 1.0)), 2),
        "created_at": item.created_at.isoformat() if getattr(item, "created_at", None) else "",
        "metadata": getattr(item, "metadata", {}) or {},
    }

@app.get("/api/memory/items")
async def list_or_search_memory_items(q: str = "", limit: int = 30):
    """Lists recent memories or performs semantic vector search over ChromaDB + SQLite."""
    from backend.memory.core import MemoryEngine
    from backend.memory.schema import MemoryQuery
    mem_engine = di_container.resolve(MemoryEngine)
    if not mem_engine:
        return {"status": "ok", "items": [], "mode": "unavailable"}

    safe_limit = max(1, min(int(limit), 100))
    query_clean = (q or "").strip()
    if query_clean:
        mem_q = MemoryQuery(query_text=query_clean, top_k=safe_limit, min_similarity=0.20)
        items = await mem_engine.search(mem_q)
        # Supplement with exact substring matches from SQLite if vector recall returned fewer
        if len(items) < safe_limit:
            seen_ids = {it.memory_id for it in items}
            q_low = query_clean.lower()
            for candidate in mem_engine.store.get_all():
                if candidate.memory_id not in seen_ids and q_low in (candidate.content or "").lower():
                    items.append(candidate)
                    seen_ids.add(candidate.memory_id)
                if len(items) >= safe_limit:
                    break
        return {"status": "ok", "mode": "semantic_search", "items": [_serialize_memory_item(it) for it in items]}

    all_items = mem_engine.store.get_all()
    all_items.sort(key=lambda it: getattr(it, "created_at", 0), reverse=True)
    return {"status": "ok", "mode": "recent", "items": [_serialize_memory_item(it) for it in all_items[:safe_limit]]}

class MemoryItemCreatePayload(BaseModel):
    content: str
    memory_type: str = "SEMANTIC_MEMORY"
    importance: float = 0.8

@app.post("/api/memory/items")
async def create_memory_item(payload: MemoryItemCreatePayload):
    from backend.memory.core import MemoryEngine
    from backend.memory.schema import MemoryItem, MemoryType
    mem_engine = di_container.resolve(MemoryEngine)
    text = (payload.content or "").strip()
    if not text:
        return {"status": "error", "message": "Memory content is required."}
    try:
        mtype = MemoryType(payload.memory_type)
    except Exception:
        mtype = MemoryType.SEMANTIC_MEMORY
    item = MemoryItem(memory_type=mtype, content=text, importance=max(0.0, min(1.0, float(payload.importance))))
    await mem_engine.add(item)
    return {"status": "ok", "item": _serialize_memory_item(item)}

@app.delete("/api/memory/items/{memory_id}")
async def delete_memory_item(memory_id: str):
    from backend.memory.core import MemoryEngine
    mem_engine = di_container.resolve(MemoryEngine)
    await mem_engine.forget(memory_id)
    return {"status": "ok", "deleted": memory_id}

@app.post("/api/memory/consolidate")
async def consolidate_memory_endpoint():
    from backend.memory.core import MemoryEngine
    mem_engine = di_container.resolve(MemoryEngine)
    mem_engine.consolidator.provider_manager = provider_manager
    summary = await mem_engine.run_maintenance()
    return summary or {"status": "ok"}

@app.get("/auth/{service_id}/callback")
async def oauth_callback(service_id: str, code: str):
    """OAuth callback endpoint (mock flow gated behind ADA_ALLOW_MOCK_OAUTH=1)."""
    from fastapi.responses import HTMLResponse, JSONResponse
    if os.getenv("ADA_ALLOW_MOCK_OAUTH", "0").strip().lower() not in ("1", "true", "yes"):
        return JSONResponse(
            status_code=501,
            content={"detail": "Mock OAuth callback is disabled. Configure real OAuth2 PKCE or set ADA_ALLOW_MOCK_OAUTH=1 for local dev."},
        )
    from backend.services.api_manager import APIManager
    api_manager = APIManager()

    # Store token securely
    api_manager._save_credentials(service_id, "oauth2", access_token=code, refresh_token="mock_refresh", expires_at=time.time() + 3600)

    # Return HTML that simulates a quick OAuth flow with premium styling
    return HTMLResponse(f'''
        <html>
            <head>
                <style>
                    body {{
                        background-color: #0f1115;
                        color: white;
                        font-family: system-ui, -apple-system, sans-serif;
                        display: flex;
                        flex-direction: column;
                        align-items: center;
                        justify-content: center;
                        height: 100vh;
                        margin: 0;
                    }}
                    .spinner {{
                        width: 40px;
                        height: 40px;
                        border: 3px solid rgba(255,255,255,0.1);
                        border-radius: 50%;
                        border-top-color: #3b82f6;
                        animation: spin 1s ease-in-out infinite;
                        margin-bottom: 20px;
                    }}
                    @keyframes spin {{
                        to {{ transform: rotate(360deg); }}
                    }}
                </style>
                <script>
                    setTimeout(() => {{
                        document.getElementById('status').innerText = 'Authentication Successful!';
                        document.getElementById('spinner').style.display = 'none';
                        document.getElementById('icon').style.display = 'block';
                        setTimeout(() => window.close(), 1000);
                    }}, 1500);
                </script>
            </head>
            <body>
                <div id="spinner" class="spinner"></div>
                <div id="icon" style="display:none; font-size: 40px; margin-bottom: 20px;">✅</div>
                <h2 id="status" style="font-weight: 500;">Authorizing {service_id.capitalize()}...</h2>
                <p style="color: rgba(255,255,255,0.5); text-align: center; max-width: 300px; line-height: 1.5; font-size: 14px;">
                    Securely connecting with ADA. This window will close automatically.
                </p>
            </body>
        </html>
    ''')

@app.get("/ready")
async def ready_check():
    return {"status": "ready", "kernel_state": kernel.state_manager.current_state}

@app.get("/version")
async def version_check():
    return {"version": "1.0.0", "environment": "production"}

@app.get("/metrics")
async def metrics_check():
    return {
        "kernel": kernel.metrics.model_dump(),
        "settings": settings.metrics.model_dump(),
        "chat": chat.metrics.model_dump()
    }

@app.get("/api/telemetry")
async def get_system_telemetry():
    """Returns accurate real-time hardware telemetry and ADB phone bridge stats."""
    import psutil
    import os
    import re
    import subprocess

    # 1. Real CPU Metrics
    per_cpu = psutil.cpu_percent(percpu=True)
    total_cpu = round(sum(per_cpu) / len(per_cpu), 1) if per_cpu else psutil.cpu_percent()
    logical_cores = psutil.cpu_count(logical=True) or 16
    physical_cores = psutil.cpu_count(logical=False) or 10

    cpu_freq = psutil.cpu_freq()
    freq_ghz = round(cpu_freq.current / 1000.0, 2) if cpu_freq else 2.40

    # 2. Real RAM Metrics
    vm = psutil.virtual_memory()
    ram_total_gb = round(vm.total / (1024**3), 1)
    ram_used_gb = round(vm.used / (1024**3), 1)
    ram_percent = vm.percent

    # 3. Real GPU Metrics (NVIDIA-SMI)
    gpu_info = {"name": "NVIDIA GeForce RTX 3050 6GB Laptop GPU", "temp": 59, "util": 0}
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=1
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.strip().split(",")]
            gpu_info = {
                "name": parts[0],
                "temp": int(float(parts[1])),
                "util": int(float(parts[2]))
            }
    except Exception:
        pass

    # 4. Real Laptop Battery Metrics
    batt = psutil.sensors_battery()
    laptop_batt = {
        "percent": batt.percent if batt else 100,
        "plugged": batt.power_plugged if batt else True
    }

    # 5. Real Display Refresh Rate
    display_info = {"hz": 144, "resolution": "1920x1080"}
    try:
        import win32api
        dm = win32api.EnumDisplaySettings(None, -1)
        display_info = {"hz": dm.DisplayFrequency, "resolution": f"{dm.PelsWidth}x{dm.PelsHeight}"}
    except Exception:
        pass

    # 6. Real Network I/O & Live Delta Bandwidth (MB/s)
    net_info = {"sent_mb": 0.0, "recv_mb": 0.0, "up_mbps": 0.0, "down_mbps": 0.0}
    try:
        net = psutil.net_io_counters()
        now_net_ts = time.time()
        prev_net = getattr(app.state, "_prev_net_io", None)
        up_mbps = 0.0
        down_mbps = 0.0
        if prev_net:
            dt = max(0.1, now_net_ts - prev_net[0])
            up_mbps = round(max(0.0, (net.bytes_sent - prev_net[1]) / (1024**2 * dt)), 2)
            down_mbps = round(max(0.0, (net.bytes_recv - prev_net[2]) / (1024**2 * dt)), 2)
        app.state._prev_net_io = (now_net_ts, net.bytes_sent, net.bytes_recv)
        net_info = {
            "sent_mb": round(net.bytes_sent / (1024**2), 1),
            "recv_mb": round(net.bytes_recv / (1024**2), 1),
            "up_mbps": up_mbps,
            "down_mbps": down_mbps,
        }
    except Exception:
        pass

    # 7. Real Phone Bridge Metrics (Non-blocking background cache with auto-discovery)
    phone_data = getattr(app.state, "_cached_phone_data", None)
    last_phone_check = getattr(app.state, "_last_phone_check", 0)
    now_ts = time.time()

    def _fetch_phone_quick():
        try:
            from backend.devices.core import DeviceManager
            dm = DeviceManager()
            devs = dm.get_connected_devices(auto_discover=True)
            if devs:
                dev_id = devs[0]
                b_str = dm.get_battery_level(dev_id)
                b_num = None
                if b_str:
                    m = re.search(r'(\d+)%', str(b_str)) or re.search(r'\b(\d+)\b', str(b_str))
                    if m:
                        b_num = int(m.group(1))
                return {"connected": True, "battery": b_num, "device_id": dev_id}
        except Exception:
            pass
        return {"connected": False, "battery": None, "device_id": None}

    async def _update_phone_bg():
        res = await asyncio.to_thread(_fetch_phone_quick)
        app.state._cached_phone_data = res

    if phone_data is None:
        app.state._last_phone_check = now_ts
        try:
            phone_data = await asyncio.wait_for(_update_phone_bg(), timeout=2.0)
            phone_data = getattr(app.state, "_cached_phone_data", {"connected": False, "battery": None, "device_id": None})
        except Exception:
            phone_data = {"connected": False, "battery": None, "device_id": None}
            asyncio.create_task(_update_phone_bg())
    elif now_ts - last_phone_check > (15.0 if phone_data.get("connected") else 6.0):
        app.state._last_phone_check = now_ts
        asyncio.create_task(_update_phone_bg())

    # 8. Active AI Provider & Model
    active_provider = "GROQ"
    active_model = "LLAMA 3.3 70B"
    try:
        if hasattr(provider_manager, "primary_provider") and provider_manager.primary_provider:
            active_provider = str(provider_manager.primary_provider).upper()
        p_obj = provider_manager.get_active_provider()
        if hasattr(p_obj, "model") and p_obj.model:
            active_model = str(p_obj.model).upper()
    except Exception:
        pass

    return {
        "status": "ok",
        "cpu": {
            "percent": total_cpu,
            "per_cpu": per_cpu,
            "threads": logical_cores,
            "cores": physical_cores,
            "freq_ghz": freq_ghz
        },
        "memory": {
            "total_gb": ram_total_gb,
            "used_gb": ram_used_gb,
            "percent": ram_percent
        },
        "gpu": gpu_info,
        "laptop_battery": laptop_batt,
        "display": display_info,
        "network": net_info,
        "phone": phone_data,
        "ai": {
            "provider": active_provider,
            "model": active_model
        }
    }

@app.get("/api/memory/profile")
async def get_memory_profile():
    """Returns the persistent profile graph, social contacts, rules, and habit statistics."""
    from backend.memory.profile_store import profile_store
    from backend.memory.routine_tracker import routine_tracker
    return {
        "status": "ok",
        "profile": profile_store.get_profile(),
        "routine": routine_tracker.get_routine_stats(),
        "active_context": routine_tracker.get_routine_context()
    }

class ContactUpsertPayload(BaseModel):
    name: str
    alias: Optional[str] = None
    platform: Optional[str] = None
    notes: Optional[str] = None

@app.post("/api/memory/profile/contact")
async def upsert_contact_endpoint(payload: ContactUpsertPayload):
    from backend.memory.profile_store import profile_store
    profile_store.upsert_contact(payload.name, payload.alias, payload.platform, payload.notes)
    return {"status": "ok", "message": f"Contact '{payload.name}' updated successfully."}

class GroupUpsertPayload(BaseModel):
    key: str
    display_name: str
    members: Optional[List[str]] = None
    aliases: Optional[List[str]] = None
    search_query: Optional[str] = None
    notes: Optional[str] = None

@app.post("/api/memory/profile/group")
async def upsert_group_endpoint(payload: GroupUpsertPayload):
    from backend.memory.profile_store import profile_store
    profile_store.upsert_group(
        key=payload.key,
        display_name=payload.display_name,
        members=payload.members,
        aliases=payload.aliases,
        search_query=payload.search_query,
        notes=payload.notes,
    )
    return {"status": "ok", "message": f"Group '{payload.display_name}' saved."}

@app.post("/api/devices/scan-phone")
async def scan_phone_endpoint():
    """Scans connected Android phone via ADB to import contacts, apps, files, and WhatsApp chats."""
    from backend.devices.core import DeviceManager
    dm = DeviceManager()
    summary = dm.execute_action("scan_phone", "")
    return {"status": "ok", "summary": summary}

@app.post("/api/devices/arm-wireless")
async def arm_wireless_adb_endpoint():
    """Arms ADB TCP/IP port 5555 on an attached USB phone and discovers its Wi-Fi endpoint."""
    from backend.devices.core import DeviceManager
    dm = DeviceManager()
    return await asyncio.to_thread(dm.arm_wireless_adb)

@app.get("/api/vision/faces")
async def list_faces_endpoint():
    from backend.vision.face_identity import face_identity
    people = await asyncio.to_thread(face_identity.list_enrolled)
    return {"status": "ok", "people": people}

class FaceEnrollPayload(BaseModel):
    name: str
    role: str = "friend"
    honorific: str = ""
    notes: str = ""
    image_paths: Optional[List[str]] = None
    images_base64: Optional[List[str]] = None


def _enroll_face_from_payload(payload: FaceEnrollPayload):
    from backend.vision.face_identity import face_identity
    imgs = list(payload.image_paths or []) + list(payload.images_base64 or [])
    return face_identity.enroll_person(
        name=payload.name,
        images=imgs,
        role=payload.role,
        honorific=payload.honorific,
        notes=payload.notes,
    )


@app.post("/api/vision/faces/enroll")
async def enroll_face_endpoint(payload: FaceEnrollPayload):
    return _enroll_face_from_payload(payload)


@app.post("/api/vision/faces/enroll-json")
async def enroll_face_json_endpoint(payload: FaceEnrollPayload):
    return _enroll_face_from_payload(payload)

@app.delete("/api/vision/faces/{name}")
async def delete_face_endpoint(name: str):
    from backend.vision.face_identity import face_identity
    removed = face_identity.remove_person(name)
    return {"status": "ok" if removed else "not_found", "removed": removed}

class CameraFramePayload(BaseModel):
    image_base64: Optional[str] = None
    live: bool = False

@app.post("/api/vision/camera-frame")
async def cache_camera_frame_endpoint(payload: CameraFramePayload):
    import base64
    from backend.vision.face_identity import face_identity
    if payload.image_base64:
        b64 = payload.image_base64.split(",", 1)[1] if "," in payload.image_base64 else payload.image_base64
        face_identity.update_live_camera_frame(base64.b64decode(b64))
    return {"status": "ok"}

@app.post("/api/vision/faces/identify")
async def identify_faces_endpoint(payload: Optional[CameraFramePayload] = None):
    from backend.vision.face_identity import face_identity
    img_in = payload.image_base64 if payload else None
    is_live = bool(payload.live) if payload else False
    res = await asyncio.to_thread(
        face_identity.identify_faces,
        image_input=img_in,
        allow_rotation=not is_live,
    )
    if is_live and res.get("recognized") and res.get("greeting"):
        _ensure_tts_task(res["greeting"])
    return res


@app.post("/api/vision/live/stop")
async def stop_live_vision_endpoint():
    from backend.vision.face_identity import face_identity
    released = await asyncio.to_thread(face_identity.stop_live_webcam)
    return {"status": "ok", "released": released}

class ScreenAnalyzePayload(BaseModel):
    question: str = "What is currently on my screen?"
    source: str = "desktop"
    image_base64: Optional[str] = None

@app.post("/api/vision/screen/analyze")
async def analyze_screen_endpoint(payload: Optional[ScreenAnalyzePayload] = None):
    """Captures desktop or connected phone screen and answers using Multimodal Vision AI + WinRT OCR."""
    import base64
    from backend.vision.screen_vision import analyze_screen_question
    from backend.devices.core import DeviceManager

    req_data = payload or ScreenAnalyzePayload()
    img_bytes = None
    if req_data.image_base64:
        b64 = req_data.image_base64.split(",", 1)[1] if "," in req_data.image_base64 else req_data.image_base64
        img_bytes = base64.b64decode(b64)

    dm = DeviceManager() if req_data.source == "phone" else None
    return await analyze_screen_question(
        question=req_data.question,
        source=req_data.source,
        image_bytes=img_bytes,
        provider_manager=provider_manager,
        device_manager=dm,
    )

@app.get("/api/briefing")
async def get_briefing_endpoint(boot: bool = False):
    """Generates a dynamic, time-aware and mission-aware Jarvis executive briefing."""
    from backend.proactive.briefing import BriefingEngine
    engine = BriefingEngine(provider_manager)
    if boot:
        briefing = await engine.generate_boot_briefing()
    else:
        briefing = await engine.generate_comprehensive_briefing()
    if briefing:
        _ensure_tts_task(briefing)
    return {"status": "ok", "briefing": briefing}

class MissionRunPayload(BaseModel):
    query: str

@app.post("/api/missions/run")
async def run_mission_endpoint(payload: MissionRunPayload):
    """Triggers an autonomous mission immediately."""
    from backend.missions.mission_runner import MissionRunner
    runner = MissionRunner(provider_manager)
    result = await runner.execute_mission(payload.query)
    return {"status": "ok", "mission": result}

class ChatPayload(BaseModel):
    content: Optional[str] = None
    message: Optional[str] = None
    conversation_id: str = "default"

    @property
    def text(self) -> str:
        return (self.content or self.message or "").strip()

@app.post("/chat")
@app.post("/api/chat")
async def post_chat(payload: ChatPayload):
    text = payload.text
    if not text:
        return {"status": "error", "response": "Empty message"}
    conv_id = payload.conversation_id or "default"

    # Save user message to persistent SQLite
    user_msg = ChatMessage(type=ChatMessageType.USER, content=text)
    await chat.add_message(conv_id, user_msg)

    # Broadcast to desktop app WebSocket in real time
    try:
        await chat_ws_manager.broadcast(json.dumps({
            "type": "message_user",
            "message": {
                "id": user_msg.message_id,
                "role": "user",
                "content": text,
                "timestamp": int(time.time() * 1000)
            }
        }))
        await chat_ws_manager.broadcast(json.dumps({
            "type": "message_chunk",
            "message": {
                "id": f"thinking_{int(time.time())}",
                "role": "assistant",
                "content": "Thinking..."
            }
        }))
    except Exception:
        pass

    req = KernelRequest(user_input=text, conversation_id=conv_id)
    response = await kernel.dispatch(req)
    res_content = response.content if response.content else "I've processed your request."

    # Save assistant message to persistent SQLite
    ast_msg = ChatMessage(type=ChatMessageType.ASSISTANT, content=res_content)
    await chat.add_message(conv_id, ast_msg)

    # Pre-warm Sonia voice into RAM cache so text and speech arrive together
    await _prewarm_tts(res_content)

    # Broadcast completed response to desktop app
    try:
        await chat_ws_manager.broadcast(json.dumps({
            "type": "message_complete",
            "message": {
                "id": ast_msg.message_id,
                "role": "assistant",
                "content": res_content
            }
        }))
    except Exception:
        pass

    return {"status": "success", "response": res_content}


_TTS_CACHE: "OrderedDict[Tuple[str, str], Tuple[bytes, str]]" = OrderedDict()
_TTS_INFLIGHT: Dict[Tuple[str, str], asyncio.Task] = {}
_TTS_CACHE_MAX = 128
_EDGE_TTS_FAMILY: Optional[int] = None
_EDGE_TTS_IPV6_DEAD: bool = False


def _clean_tts_text(raw: str) -> str:
    import re as _re

    txt = (raw or "").replace("\u202f", " ").replace("\u00a0", " ").replace("\u2014", ", ").replace("\u2013", ", ")
    txt = txt.replace("*", "").replace("#", "").replace("`", "")
    # Pronounce dotted/ALL-CAPS agent acronyms naturally as words without leaving stray dots
    txt = _re.sub(r"\bJ\.A\.R\.V\.I\.S\.?(?=\s|$|[,;!?])", "Jarvis", txt, flags=_re.IGNORECASE)
    txt = _re.sub(r"\bJARVIS\b", "Jarvis", txt, flags=_re.IGNORECASE)
    txt = _re.sub(r"\bA\.D\.A\.?(?=\s|$|[,;!?])", "Ada", txt, flags=_re.IGNORECASE)
    txt = _re.sub(r"\bADA\b", "Ada", txt)
    txt = _re.sub(r"\bN\.O\.V\.A\.?(?=\s|$|[,;!?])", "Nova", txt, flags=_re.IGNORECASE)
    txt = _re.sub(r"\bNOVA\b", "Nova", txt)
    txt = _re.sub(r"\bARYA\b", "Arya", txt)
    return " ".join(txt.split()).strip()


def _split_tts_chunks(clean_text: str, max_chars: int = 220) -> List[str]:
    """Splits long briefings into natural sentence chunks so EdgeTTS streams quickly without timeouts."""
    if len(clean_text) <= max_chars:
        return [clean_text] if clean_text else []
    import re
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_text) if s.strip()]
    chunks: List[str] = []
    cur = ""
    for sent in sentences:
        if len(cur) + len(sent) + 1 <= max_chars:
            cur = f"{cur} {sent}".strip() if cur else sent
        else:
            if cur:
                chunks.append(cur)
            if len(sent) <= max_chars:
                cur = sent
            else:
                parts = re.split(r"(?<=[,;:])\s+", sent)
                sub = ""
                for p in parts:
                    if len(sub) + len(p) + 1 <= max_chars:
                        sub = f"{sub} {p}".strip() if sub else p
                    else:
                        if sub:
                            chunks.append(sub)
                        sub = p
                cur = sub
    if cur:
        chunks.append(cur)
    return chunks or [clean_text]


def _cache_tts_payload(cache_key: Tuple[str, str], payload: Tuple[bytes, str]) -> Tuple[bytes, str]:
    """Stores genuine neural TTS audio in the LRU cache without caching emergency robot fallbacks."""
    _TTS_CACHE[cache_key] = payload
    while len(_TTS_CACHE) > _TTS_CACHE_MAX:
        _TTS_CACHE.popitem(last=False)
    return payload


async def _probe_edgetts_families(timeout: float = 0.8) -> List[int]:
    """Selects fast IPv4/IPv6 family for speech.platform.bing.com:443, skipping dead IPv6."""
    global _EDGE_TTS_FAMILY
    if _EDGE_TTS_IPV6_DEAD:
        _EDGE_TTS_FAMILY = socket.AF_INET
        return [socket.AF_INET]
    if _EDGE_TTS_FAMILY is not None:
        other = socket.AF_INET if _EDGE_TTS_FAMILY == socket.AF_INET6 else socket.AF_INET6
        return [_EDGE_TTS_FAMILY, other]

    loop = asyncio.get_running_loop()

    async def _try_fam(fam: int) -> bool:
        try:
            transport, _ = await asyncio.wait_for(
                loop.create_connection(asyncio.Protocol, "speech.platform.bing.com", 443, family=fam),
                timeout=timeout,
            )
            transport.close()
            return True
        except Exception:
            return False

    ipv4_ok, ipv6_ok = await asyncio.gather(
        _try_fam(socket.AF_INET),
        _try_fam(socket.AF_INET6),
    )
    if ipv4_ok:
        _EDGE_TTS_FAMILY = socket.AF_INET
        return [socket.AF_INET, socket.AF_INET6]
    if ipv6_ok:
        _EDGE_TTS_FAMILY = socket.AF_INET6
        return [socket.AF_INET6, socket.AF_INET]
    return [socket.AF_INET, socket.AF_INET6]


async def _synthesize_winsdk_wav(clean_text: str, prefer_male: bool = False) -> bytes:
    """Fast local Windows OneCore fallback if cloud EdgeTTS is offline/unreachable."""
    try:
        from winsdk.windows.media.speechsynthesis import SpeechSynthesizer
        from winsdk.windows.storage.streams import DataReader

        synth = SpeechSynthesizer()
        voices = list(SpeechSynthesizer.all_voices)
        prefs = (
            ("Microsoft George", "Microsoft Mark", "Microsoft David", "Microsoft Ravi", "Microsoft Heera", "Microsoft Zira")
            if prefer_male
            else ("Microsoft Heera", "Microsoft Zira")
        )
        for pref in prefs:
            match = next((v for v in voices if pref.lower() in v.display_name.lower()), None)
            if match is not None:
                synth.voice = match
                break
        stream = await synth.synthesize_text_to_stream_async(clean_text)
        size = int(stream.size)
        reader = DataReader(stream.get_input_stream_at(0))
        await reader.load_async(size)
        buf = bytearray(size)
        reader.read_bytes(buf)
        return bytes(buf)
    except Exception:
        return b""


def _build_edgetts_communicate(clean_text: str, target_voice: str, connector: Any, receive_timeout: int):
    """Builds EdgeTTS Communicate with unified Sonia-compatibility pitch/rate calibration."""
    import edge_tts
    from backend.voice.providers import resolve_ada_tts_profile

    eff_voice, eff_rate, eff_pitch, _ = resolve_ada_tts_profile(target_voice)
    return edge_tts.Communicate(
        clean_text,
        eff_voice,
        rate=eff_rate,
        pitch=eff_pitch,
        connector=connector,
        connect_timeout=6,
        receive_timeout=receive_timeout,
    )


def _resolve_tts_target_spec(
    raw_voice: Optional[str] = None,
    raw_agent: Optional[str] = None,
) -> Tuple[Optional[str], bool, str, str, str]:
    """Resolves (norm_agent, use_rvc, base_tts_voice, cache_scope, voice_header)."""
    from backend.voice.providers import is_sonia_clone_active, resolve_ada_tts_profile
    from backend.voice.rvc_engine import rvc_voice_engine
    from backend.voice.sonia_cloner import sonia_voice_cloner

    norm_agent = rvc_voice_engine.normalize_agent_id(raw_agent or raw_voice)
    raw_low = (raw_agent or raw_voice or "").strip().lower()
    if raw_low == "ada":
        # Map persona alias 'ada' directly to ADA's studio EdgeTTS voice so EdgeTTS never fails with Invalid voice 'ada'
        raw_voice = os.getenv("ADA_VOICE") or os.getenv("ADA_TTS_VOICE") or "en-GB-SoniaNeural"
        raw_agent = None
        norm_agent = None
    # Non-RVC studio neural personas (zero-download, crystal-clear balanced stereo WAV)
    studio_voices = {
        "jarvis": os.getenv("JARVIS_TTS_VOICE", "en-GB-RyanNeural"),
        "arya": os.getenv("ARYA_TTS_VOICE", "hi-IN-SwaraNeural"),
    }
    if raw_low in studio_voices:
        sv = studio_voices[raw_low]
        return raw_low, False, sv, f"studio:{raw_low}:{sv}", sv

    use_rvc = bool(norm_agent and rvc_voice_engine.is_available(norm_agent))
    base_voice = (
        rvc_voice_engine.get_base_tts_voice(norm_agent)
        if norm_agent
        else (raw_voice or os.getenv("ADA_VOICE") or os.getenv("ADA_TTS_VOICE") or "en-GB-SoniaNeural")
    )
    if use_rvc and norm_agent:
        return norm_agent, True, base_voice, f"rvc:{norm_agent}", f"rvc-{norm_agent}"
    if norm_agent:
        return norm_agent, False, base_voice, base_voice, base_voice

    eff_voice, eff_rate, eff_pitch, is_compat = resolve_ada_tts_profile(base_voice)
    if is_compat and is_sonia_clone_active(base_voice):
        cache_scope = f"sonia-clone:{eff_voice}:{eff_rate}:{sonia_voice_cloner.cache_tag}"
        voice_header = f"{eff_voice} (sonia-clone)"
        return None, False, base_voice, cache_scope, voice_header

    cache_scope = f"{eff_voice}:{eff_rate}:{eff_pitch}"
    voice_header = f"{eff_voice} (sonia-compat)" if is_compat else eff_voice
    return None, False, base_voice, cache_scope, voice_header


async def _single_edgetts_attempt(clean_text: str, target_voice: str, fam: int, timeout_s: float = 14.0) -> Optional[bytes]:
    """Runs one EdgeTTS synthesis attempt over a specific IP address family (IPv6 or IPv4)."""
    global _EDGE_TTS_FAMILY
    import aiohttp

    conn = aiohttp.TCPConnector(family=fam, ttl_dns_cache=300)
    try:
        communicate = _build_edgetts_communicate(
            clean_text,
            target_voice,
            connector=conn,
            receive_timeout=max(12, int(timeout_s)),
        )
        audio_chunks: List[bytes] = []

        async def _collect_audio():
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_chunks.append(chunk["data"])

        await asyncio.wait_for(_collect_audio(), timeout=timeout_s)
        if audio_chunks:
            _EDGE_TTS_FAMILY = fam
            return b"".join(audio_chunks)
    except Exception as e:
        global _EDGE_TTS_IPV6_DEAD
        if fam == socket.AF_INET6:
            _EDGE_TTS_FAMILY = socket.AF_INET
            err_s = str(e).lower()
            if "dns" in type(e).__name__.lower() or "cannot connect" in err_s or "getaddrinfo" in err_s:
                _EDGE_TTS_IPV6_DEAD = True
        elif _EDGE_TTS_FAMILY == fam:
            _EDGE_TTS_FAMILY = None
        app_logger.warning(f"[API TTS] EdgeTTS fam={fam} attempt notice: {type(e).__name__}: {e}")
    finally:
        if not getattr(conn, "closed", True):
            await conn.close()
    return None


async def _synthesize_edgetts_single(clean_text: str, target_voice: str) -> Optional[bytes]:
    """Fetches neural TTS audio cleanly (Azure Speech if keyed, else hedged EdgeTTS)."""
    from backend.voice.providers import resolve_ada_tts_profile, synthesize_azure_speech

    _, eff_rate, _, _ = resolve_ada_tts_profile(target_voice)
    azure_mp3 = await synthesize_azure_speech(clean_text, target_voice, rate=eff_rate)
    if azure_mp3:
        return azure_mp3

    families = await _probe_edgetts_families()
    dyn_timeout = max(20.0, min(32.0, 12.0 + len(clean_text) / 22.0))
    primary = asyncio.create_task(_single_edgetts_attempt(clean_text, target_voice, families[0], timeout_s=dyn_timeout))
    done, _ = await asyncio.wait({primary}, timeout=2.2)
    if primary in done:
        res = primary.result()
        if res:
            return res

    # Primary socket is still waiting (>2.2s): hedge fresh socket (+ alternate family if alive)
    hedged = [
        asyncio.create_task(_single_edgetts_attempt(clean_text, target_voice, families[0], timeout_s=dyn_timeout)),
    ]
    if len(families) > 1:
        hedged.append(
            asyncio.create_task(_single_edgetts_attempt(clean_text, target_voice, families[1], timeout_s=dyn_timeout))
        )
    if not primary.done():
        hedged.append(primary)
    try:
        for fut in asyncio.as_completed(hedged, timeout=dyn_timeout):
            try:
                res = await fut
                if res:
                    return res
            except Exception:
                continue
    except asyncio.TimeoutError:
        pass
    finally:
        for t in hedged:
            if not t.done():
                t.cancel()
    return None


def _join_mp3_chunks_gapless(parts: List[bytes], target_rate: int = 24000) -> Optional[bytes]:
    """Decode EdgeTTS MP3 chunks to PCM, trim dead leading/trailing silence, and re-encode gaplessly."""
    try:
        import numpy as np
        from backend.voice.rvc_engine import decode_audio_bytes, encode_mp3_bytes

        pcm_list = []
        gap = np.zeros(int(target_rate * 0.08), dtype=np.float32)  # crisp 80ms natural sentence breath
        for raw in parts:
            if not raw:
                continue
            arr = decode_audio_bytes(raw, target_rate=target_rate)
            if arr.size == 0:
                continue
            # Trim dead leading/trailing silence so chunks never pause awkwardly
            active = np.where(np.abs(arr) > 0.008)[0]
            if active.size > 0:
                s0 = max(0, int(active[0]) - int(target_rate * 0.02))
                s1 = min(arr.size, int(active[-1]) + int(target_rate * 0.04))
                arr = arr[s0:s1]
            if pcm_list:
                pcm_list.append(gap)
            pcm_list.append(arr)
        if not pcm_list:
            return None
        merged = np.concatenate(pcm_list)
        return encode_mp3_bytes(merged, sample_rate=target_rate, bit_rate=192000, channels=2) or None
    except Exception:
        return None


async def _synthesize_edgetts_hedged(clean_text: str, target_voice: str) -> Optional[bytes]:
    """Synthesizes long briefings cleanly by chunking sentences concurrently with gapless PCM stitching."""
    chunks = _split_tts_chunks(clean_text, max_chars=280)
    if len(chunks) <= 1:
        return await _synthesize_edgetts_single(clean_text, target_voice)
    parts = await asyncio.gather(*(_synthesize_edgetts_single(ch, target_voice) for ch in chunks))
    if all(parts):
        joined = await asyncio.to_thread(_join_mp3_chunks_gapless, [p for p in parts if p], 24000)
        if joined:
            return joined
        return b"".join(p for p in parts if p)
    # Retry failed whole text once before any offline fallback
    return await _synthesize_edgetts_single(clean_text, target_voice)


async def _synthesize_tts_bytes(
    clean_text: str,
    target_voice: str,
    rvc_agent: Optional[str] = None,
) -> Tuple[bytes, str]:
    """Synthesizes neural TTS audio in lossless balanced stereo WAV (with RVC/Kokoro support)."""
    from backend.voice.kokoro_tts import kokoro_tts_engine
    from backend.voice.providers import resolve_ada_tts_profile, synthesize_azure_speech
    from backend.voice.rvc_engine import ensure_balanced_stereo_wav, rvc_voice_engine
    from backend.voice.sonia_cloner import sonia_voice_cloner

    norm_agent, use_rvc, resolved_voice, cache_scope, voice_header = _resolve_tts_target_spec(target_voice, rvc_agent)
    use_sonia_clone = bool(not norm_agent and "(sonia-clone)" in voice_header)
    cache_key = (clean_text, cache_scope)
    if cache_key in _TTS_CACHE:
        _TTS_CACHE.move_to_end(cache_key)
        return _TTS_CACHE[cache_key]

    if not norm_agent:
        _, eff_rate, _, _ = resolve_ada_tts_profile(resolved_voice)
        azure_mp3 = await synthesize_azure_speech(clean_text, resolved_voice, rate=eff_rate)
        if azure_mp3:
            stereo_wav = await asyncio.to_thread(ensure_balanced_stereo_wav, azure_mp3, 24000)
            if stereo_wav:
                return _cache_tts_payload(cache_key, (stereo_wav, "audio/wav"))
            return _cache_tts_payload(cache_key, (azure_mp3, "audio/mpeg"))

    mp3_bytes = await _synthesize_edgetts_hedged(clean_text, resolved_voice)
    if mp3_bytes:
        if use_rvc and norm_agent:
            try:
                rvc_mp3 = await asyncio.to_thread(rvc_voice_engine.convert_mp3, norm_agent, mp3_bytes)
                if rvc_mp3:
                    return _cache_tts_payload(cache_key, (rvc_mp3, "audio/mpeg"))
            except Exception as rvc_err:
                app_logger.warning(f"[API TTS] RVC conversion fallback for '{norm_agent}': {rvc_err}")
        elif use_sonia_clone:
            try:
                cloned_mp3 = await asyncio.to_thread(sonia_voice_cloner.convert_mp3, mp3_bytes)
                if cloned_mp3:
                    return _cache_tts_payload(cache_key, (cloned_mp3, "audio/mpeg"))
            except Exception as clone_err:
                app_logger.warning(f"[API TTS] Sonia clone conversion fallback: {clone_err}")
        else:
            stereo_wav = await asyncio.to_thread(ensure_balanced_stereo_wav, mp3_bytes, 24000)
            if stereo_wav:
                return _cache_tts_payload(cache_key, (stereo_wav, "audio/wav"))
        return _cache_tts_payload(cache_key, (mp3_bytes, "audio/mpeg"))

    if not norm_agent and kokoro_tts_engine.is_available():
        kokoro_wav = await asyncio.to_thread(kokoro_tts_engine.synthesize_wav, clean_text)
        if kokoro_wav:
            return (kokoro_wav, "audio/wav")
    if norm_agent == "jarvis" and kokoro_tts_engine.is_available():
        kokoro_wav = await asyncio.to_thread(kokoro_tts_engine.synthesize_wav, clean_text, "bm_george", 1.04)
        if kokoro_wav:
            return (kokoro_wav, "audio/wav")

    wav_bytes = await _synthesize_winsdk_wav(clean_text, prefer_male=(norm_agent in ("leon", "wesker")))
    if wav_bytes:
        if use_rvc and norm_agent:
            try:
                rvc_mp3 = await asyncio.to_thread(rvc_voice_engine.convert_mp3, norm_agent, wav_bytes)
                if rvc_mp3:
                    return _cache_tts_payload(cache_key, (rvc_mp3, "audio/mpeg"))
            except Exception as rvc_err:
                app_logger.warning(f"[API TTS] Offline RVC fallback error for '{norm_agent}': {rvc_err}")
        return (wav_bytes, "audio/wav")
    return (b"", "audio/mpeg")


def _ensure_tts_task(
    text: str,
    voice: Optional[str] = None,
    agent: Optional[str] = None,
) -> Optional[asyncio.Task]:
    clean_text = _clean_tts_text(text)
    if not clean_text:
        return None
    norm_agent, _, target_voice, cache_scope, _ = _resolve_tts_target_spec(voice, agent)
    cache_key = (clean_text, cache_scope)
    if cache_key in _TTS_CACHE:
        _TTS_CACHE.move_to_end(cache_key)
        return None
    existing = _TTS_INFLIGHT.get(cache_key)
    if existing and not existing.done():
        return existing

    async def _runner() -> Tuple[bytes, str]:
        try:
            return await _synthesize_tts_bytes(clean_text, target_voice, rvc_agent=norm_agent)
        finally:
            _TTS_INFLIGHT.pop(cache_key, None)

    task = asyncio.create_task(_runner())
    _TTS_INFLIGHT[cache_key] = task
    return task


async def _prewarm_tts(text: str, max_wait: float = 2.8):
    task = _ensure_tts_task(text)
    if task is None:
        return
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=max_wait)
    except asyncio.TimeoutError:
        pass
    except Exception:
        pass


@app.get("/api/tts")
@app.post("/api/tts")
async def api_tts(
    request: Request,
    text: Optional[str] = None,
    voice: Optional[str] = None,
    agent: Optional[str] = None,
):
    """
    ADA V2 Studio Neural Voice Synthesizer
    Serves pre-warmed/cached audio instantaneously (<2ms), applies local RVC character
    voices for 'leon' and 'wesker', or streams EdgeTTS Sonia progressively.
    Default: 'en-GB-SoniaNeural' (ADA's signature witty British studio persona).
    """
    from backend.voice.rvc_engine import rvc_voice_engine

    content_text = text or ""
    if request.method == "POST":
        try:
            body = await request.json()
            if not content_text:
                content_text = body.get("text", "")
            voice = voice or body.get("voice")
            agent = agent or body.get("agent")
        except Exception:
            if not content_text:
                try:
                    raw_bytes = await request.body()
                    content_text = raw_bytes.decode('utf-8')
                except Exception:
                    pass

    content_text = _clean_tts_text(content_text)
    if not content_text:
        return Response(status_code=400, content="Missing text")

    rvc_agent, use_rvc, target_voice, cache_scope, voice_header = _resolve_tts_target_spec(voice, agent)
    cache_key = (content_text, cache_scope)

    wake_service = getattr(request.app.state, "wake_service", None)
    if wake_service:
        wake_service.set_speaking(True)

    def _schedule_unmute():
        if wake_service:
            async def _unmute():
                await asyncio.sleep(1.5)
                wake_service.set_speaking(False)
            asyncio.create_task(_unmute())

    # 1. Instant RAM Cache Hit or In-Flight Prewarm Task
    cached = _TTS_CACHE.get(cache_key)
    if cached:
        _TTS_CACHE.move_to_end(cache_key)
        _schedule_unmute()
        audio_bytes, media_type = cached
        return Response(
            content=audio_bytes,
            media_type=media_type,
            headers={
                "Content-Length": str(len(audio_bytes)),
                "Accept-Ranges": "bytes",
                "Cache-Control": "public, max-age=3600",
                "X-ADA-Voice": voice_header,
            },
        )

    inflight = _TTS_INFLIGHT.get(cache_key)
    if inflight:
        try:
            audio_bytes, media_type = await inflight
            if audio_bytes:
                is_cached = (cache_key in _TTS_CACHE) or (media_type == "audio/mpeg")
                _schedule_unmute()
                return Response(
                    content=audio_bytes,
                    media_type=media_type,
                    headers={
                        "Content-Length": str(len(audio_bytes)),
                        "Accept-Ranges": "bytes",
                        "Cache-Control": "public, max-age=3600" if is_cached else "no-store",
                        "X-ADA-Voice": voice_header if is_cached else "offline-neural",
                    },
                )
        except Exception:
            pass

    # 2. Native Azure Speech (when configured) always wins over local fallback/cloning
    use_sonia_clone = bool(not rvc_agent and "(sonia-clone)" in voice_header)
    if not rvc_agent:
        from backend.voice.providers import resolve_ada_tts_profile, synthesize_azure_speech
        from backend.voice.rvc_engine import ensure_balanced_stereo_wav

        _, eff_rate, _, _ = resolve_ada_tts_profile(target_voice)
        azure_mp3 = await synthesize_azure_speech(content_text, target_voice, rate=eff_rate)
        if azure_mp3:
            azure_hdr = f"{target_voice} (azure)"
            stereo_wav = await asyncio.to_thread(ensure_balanced_stereo_wav, azure_mp3, 24000)
            payload = (stereo_wav, "audio/wav") if stereo_wav else (azure_mp3, "audio/mpeg")
            _cache_tts_payload(cache_key, payload)
            _schedule_unmute()
            return Response(
                content=payload[0],
                media_type=payload[1],
                headers={
                    "Content-Length": str(len(payload[0])),
                    "Accept-Ranges": "bytes",
                    "Cache-Control": "public, max-age=3600",
                    "X-ADA-Voice": azure_hdr,
                },
            )

    # 3. Unified high-clarity TTS task:
    #    - RVC specialists ('leon' / 'wesker')
    #    - ADA crisp EdgeTTS (-4Hz) -> lossless balanced 2-ch stereo WAV (+ Kokoro offline fallback)
    try:
        task = _ensure_tts_task(content_text, voice=target_voice, agent=rvc_agent)
        if task is not None:
            audio_bytes, media_type = await task
            if audio_bytes:
                is_cached = (cache_key in _TTS_CACHE) or (media_type == "audio/mpeg")
                _schedule_unmute()
                return Response(
                    content=audio_bytes,
                    media_type=media_type,
                    headers={
                        "Content-Length": str(len(audio_bytes)),
                        "Accept-Ranges": "bytes",
                        "Cache-Control": "public, max-age=3600" if is_cached else "no-store",
                        "X-ADA-Voice": voice_header if is_cached else ("offline-kokoro" if media_type == "audio/wav" else "fallback"),
                    },
                )
    except Exception as synth_err:
        app_logger.warning(f"[API TTS] Unified synthesis fallback ({'rvc:' + rvc_agent if rvc_agent else 'ada'}): {synth_err}")

    global _EDGE_TTS_FAMILY
    import aiohttp

    families = await _probe_edgetts_families()
    primary_fam = families[0]
    conn = aiohttp.TCPConnector(family=primary_fam, ttl_dns_cache=300)
    stream_iter = None
    handed_off = False
    chunks = _split_tts_chunks(content_text, max_chars=240)
    stream_text = chunks[0] if chunks else content_text
    remaining_chunks = chunks[1:] if len(chunks) > 1 else []
    remaining_tasks = [asyncio.create_task(_synthesize_edgetts_single(ch, target_voice)) for ch in remaining_chunks]

    try:
        communicate = _build_edgetts_communicate(
            stream_text,
            target_voice,
            connector=conn,
            receive_timeout=14,
        )
        stream_iter = communicate.stream().__aiter__()

        async def _pull_first_chunk():
            while True:
                item = await stream_iter.__anext__()
                if item.get("type") == "audio" and item.get("data"):
                    return item["data"]

        first_chunk = await asyncio.wait_for(_pull_first_chunk(), timeout=9.0)
        if first_chunk:
            _EDGE_TTS_FAMILY = primary_fam
            handed_off = True

            async def _mp3_stream(first=first_chunk, it=stream_iter, active_conn=conn, tail_tasks=remaining_tasks):
                buf = [first]
                yield first
                all_ok = True
                try:
                    async for item in it:
                        if item.get("type") == "audio" and item.get("data"):
                            d = item["data"]
                            buf.append(d)
                            yield d
                    for idx, t in enumerate(tail_tasks):
                        part = await t
                        if not part:
                            part = await _synthesize_edgetts_single(remaining_chunks[idx], target_voice)
                        if part:
                            buf.append(part)
                            yield part
                        else:
                            all_ok = False
                finally:
                    try:
                        await it.aclose()
                    except Exception:
                        pass
                    if not getattr(active_conn, "closed", True):
                        await active_conn.close()
                    if buf and all_ok and not use_rvc:
                        _cache_tts_payload(cache_key, (b"".join(buf), "audio/mpeg"))

            _schedule_unmute()
            return StreamingResponse(
                _mp3_stream(),
                media_type="audio/mpeg",
                headers={"X-ADA-Voice": voice_header},
            )
    except Exception as e:
        for t in remaining_tasks:
            if not t.done():
                t.cancel()
        if _EDGE_TTS_FAMILY == primary_fam:
            _EDGE_TTS_FAMILY = None
        app_logger.warning(f"[API TTS] Streaming EdgeTTS fam={primary_fam} hedged fallback: {e}")
    finally:
        if not handed_off:
            if stream_iter is not None:
                try:
                    await stream_iter.aclose()
                except Exception:
                    pass
            if not getattr(conn, "closed", True):
                await conn.close()

    mp3_bytes = await _synthesize_edgetts_hedged(content_text, target_voice)
    if mp3_bytes:
        if not use_rvc:
            _cache_tts_payload(cache_key, (mp3_bytes, "audio/mpeg"))
        _schedule_unmute()
        return Response(
            content=mp3_bytes,
            media_type="audio/mpeg",
            headers={
                "Content-Length": str(len(mp3_bytes)),
                "Accept-Ranges": "bytes",
                "Cache-Control": "public, max-age=3600",
                "X-ADA-Voice": voice_header,
            },
        )

    wav_bytes = await _synthesize_winsdk_wav(content_text)
    if wav_bytes:
        _schedule_unmute()
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "Content-Length": str(len(wav_bytes)),
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-store",
                "X-ADA-Voice": "fallback",
            },
        )

    return Response(status_code=500, content="TTS synthesis failed")


@app.get("/api/agents/voices")
async def get_agent_voices():
    """Return installed voice engine status for ADA, LEON, and WESKER."""
    from backend.voice.kokoro_tts import kokoro_tts_engine
    from backend.voice.providers import is_sonia_clone_active, resolve_ada_tts_profile
    from backend.voice.rvc_engine import rvc_voice_engine
    from backend.voice.sonia_cloner import sonia_voice_cloner

    status = rvc_voice_engine.get_status()
    sonia_status = sonia_voice_cloner.get_status()
    kokoro_status = kokoro_tts_engine.get_status()
    ada_voice = os.getenv("ADA_VOICE") or os.getenv("ADA_TTS_VOICE") or "en-GB-SoniaNeural"
    eff_voice, eff_rate, eff_pitch, is_compat = resolve_ada_tts_profile(ada_voice)
    azure_keyed = bool(
        (os.getenv("AZURE_SPEECH_KEY") or os.getenv("SPEECH_KEY") or "").strip()
        and (os.getenv("AZURE_SPEECH_REGION") or os.getenv("SPEECH_REGION") or "").strip()
    )
    sonia_clone_active = bool(not azure_keyed and is_compat and is_sonia_clone_active(ada_voice))
    if azure_keyed:
        engine_desc = f"Azure Speech Neural ({ada_voice}, balanced stereo WAV)"
    elif sonia_clone_active:
        engine_desc = f"OpenVoice V2 Sonia Timbre Clone ({eff_voice} -> {ada_voice}, rate={eff_rate}, tau={sonia_status['tau']})"
    elif is_compat:
        kokoro_tag = f" + Kokoro {kokoro_status['voice']} offline" if kokoro_status["available"] else ""
        engine_desc = f"EdgeTTS Neural ({eff_voice}, {eff_pitch}, balanced 2ch stereo WAV, rate={eff_rate}){kokoro_tag}"
    else:
        engine_desc = f"EdgeTTS Neural ({eff_voice}, balanced 2ch stereo WAV, rate={eff_rate})"
    status["voices"]["ada"] = {
        "agent_id": "ada",
        "display_name": "ADA (Executive British Sonia)",
        "available": True,
        "loaded": bool(sonia_status["loaded"]) if sonia_clone_active else True,
        "model_file": sonia_status["converter_file"] if sonia_clone_active else kokoro_status.get("model_file"),
        "index_file": None,
        "base_tts_voice": ada_voice,
        "effective_tts_voice": ada_voice if azure_keyed else eff_voice,
        "pitch_shift": 0 if (azure_keyed or sonia_clone_active) else eff_pitch,
        "sonia_compat_active": bool(is_compat and not azure_keyed),
        "sonia_clone_active": sonia_clone_active,
        "sonia_clone_loaded": bool(sonia_status["loaded"]),
        "kokoro_offline_available": bool(kokoro_status["available"]),
        "kokoro_offline_loaded": bool(kokoro_status["loaded"]),
        "engine": engine_desc,
    }
    status["voices"]["jarvis"] = {
        "agent_id": "jarvis",
        "display_name": "J.A.R.V.I.S. (Diagnostics & Briefing Officer)",
        "available": True,
        "loaded": True,
        "model_file": kokoro_status.get("model_file") if kokoro_status["available"] else None,
        "index_file": None,
        "base_tts_voice": os.getenv("JARVIS_TTS_VOICE", "en-GB-RyanNeural"),
        "effective_tts_voice": os.getenv("JARVIS_TTS_VOICE", "en-GB-RyanNeural"),
        "pitch_shift": 0,
        "engine": f"EdgeTTS Neural ({os.getenv('JARVIS_TTS_VOICE', 'en-GB-RyanNeural')}, balanced 2ch stereo WAV)"
        + (" + Kokoro bm_george offline" if kokoro_status["available"] else ""),
    }
    status["voices"]["arya"] = {
        "agent_id": "arya",
        "display_name": "ARYA (Hindi / Hinglish Co-Pilot)",
        "available": True,
        "loaded": True,
        "model_file": None,
        "index_file": None,
        "base_tts_voice": os.getenv("ARYA_TTS_VOICE", "hi-IN-SwaraNeural"),
        "effective_tts_voice": os.getenv("ARYA_TTS_VOICE", "hi-IN-SwaraNeural"),
        "pitch_shift": 0,
        "engine": f"EdgeTTS Native Hindi/Hinglish Neural ({os.getenv('ARYA_TTS_VOICE', 'hi-IN-SwaraNeural')}, balanced 2ch stereo WAV)",
    }
    status["sonia_cloner"] = sonia_status
    status["kokoro_tts"] = kokoro_status
    return status


@app.post("/api/agents/voices/preload")
async def preload_agent_voices(agent: Optional[str] = None):
    """Warm local voice models (Kokoro offline + LEON/WESKER RVC v2 + optional Sonia cloner) in RAM."""
    from backend.voice.kokoro_tts import kokoro_tts_engine
    from backend.voice.rvc_engine import rvc_voice_engine
    from backend.voice.sonia_cloner import sonia_voice_cloner

    norm = (agent or "").strip().lower()
    loaded: Dict[str, Any] = {}
    if not norm or norm in ("ada", "kokoro", "sonia"):
        loaded["kokoro"] = await asyncio.to_thread(kokoro_tts_engine.preload)
        if sonia_voice_cloner.is_available() or norm == "sonia":
            loaded["ada_sonia_clone"] = await asyncio.to_thread(sonia_voice_cloner.preload)
    if not norm or norm in ("leon", "wesker", "dimitrescu", "rvc-leon", "rvc-wesker", "rvc-dimitrescu"):
        loaded["rvc"] = await asyncio.to_thread(rvc_voice_engine.preload, None if not norm or norm in ("ada", "kokoro", "sonia") else agent)
    return {
        "ok": True,
        "loaded": loaded,
        "status": rvc_voice_engine.get_status(),
        "kokoro_tts": kokoro_tts_engine.get_status(),
        "sonia_cloner": sonia_voice_cloner.get_status(),
    }

import io

@app.post("/api/voice/transcribe")
async def voice_transcribe(request: Request):
    from backend.voice.stt_router import stt_router

    audio_bytes = await request.body()
    if not audio_bytes:
        return {"transcript": "", "provider": "none", "model": "none"}

    hint_mime = request.headers.get("content-type", "")
    app_logger.info(f"Received audio blob: {len(audio_bytes)} bytes ({hint_mime or 'auto'}) for transcription")
    result = await asyncio.to_thread(
        stt_router.transcribe,
        audio_bytes,
        hint_mime=hint_mime,
        prefer_accuracy=True,
    )
    return result

class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            await connection.send_text(message)

chat_ws_manager = ConnectionManager()
events_ws_manager = ConnectionManager()

@app.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket):
    from backend.core.auth import remote_auth
    if not remote_auth.is_request_authenticated(websocket):
        await websocket.close(code=1008)
        return
    await chat_ws_manager.connect(websocket)
    send_lock = asyncio.Lock()

    async def _send_safe(payload: dict):
        async with send_lock:
            await websocket.send_json(payload)

    async def _send_boot_greeting():
        # Run greeting asynchronously so incoming user messages never block behind camera/LLM/TTS warmup
        try:
            from backend.proactive.briefing import BriefingEngine
            from backend.vision.face_identity import face_identity

            observed_people = None
            unknown_count = 0
            if face_identity.list_enrolled():
                try:
                    vis_res = await asyncio.wait_for(asyncio.to_thread(face_identity.identify_faces), timeout=2.5)
                    if vis_res.get("status") == "ok":
                        observed_people = vis_res.get("recognized") or []
                        unknown_count = vis_res.get("unknown_count", 0)
                except Exception:
                    pass

            briefing_engine = BriefingEngine(provider_manager)
            try:
                greeting = await asyncio.wait_for(
                    briefing_engine.generate_boot_briefing(
                        observed_people=observed_people,
                        unknown_count=unknown_count,
                    ),
                    timeout=5.5,
                )
            except asyncio.TimeoutError:
                greeting = briefing_engine.get_time_fallback_greeting()

            await _prewarm_tts(greeting, max_wait=3.5)
            await _send_safe({
                "type": "message_complete",
                "is_greeting": True,
                "message": {
                    "role": "assistant",
                    "content": greeting
                }
            })
        except asyncio.CancelledError:
            raise
        except Exception as e:
            app_logger.error(f"Failed to send boot greeting: {e}")

    greeting_task = None
    if websocket.query_params.get("greeting", "1") != "0":
        greeting_task = asyncio.create_task(_send_boot_greeting())

    try:
        while True:
            data = await websocket.receive_text()
            try:
                try:
                    payload = json.loads(data)
                    content = payload.get("content", "")
                    conv_id = payload.get("conversation_id", "default")
                except Exception:
                    content = data
                    conv_id = "default"

                if not content or not str(content).strip():
                    continue

                # Log User Message
                user_msg = ChatMessage(type=ChatMessageType.USER, content=str(content))
                await chat.add_message(conv_id, user_msg)

                # Dispatch to Kernel for full pipeline processing
                req = KernelRequest(user_input=str(content), conversation_id=conv_id)

                ast_msg = ChatMessage(type=ChatMessageType.ASSISTANT, content="")
                await chat.add_message(conv_id, ast_msg)

                # Simulate a "thinking" chunk
                await _send_safe({
                    "type": "message_chunk",
                    "message": {
                        "id": ast_msg.message_id,
                        "role": "assistant",
                        "content": "Thinking..."
                    }
                })

                # Wait for kernel response
                response = await kernel.dispatch(req)

                ast_msg.content = response.content if response.content else "Processing complete."
                await chat.update_message(conv_id, ast_msg.message_id, ast_msg.content)
                spoken_segments = None
                if isinstance(getattr(response, "metrics", None), dict):
                    raw_segs = response.metrics.get("spoken_segments")
                    if isinstance(raw_segs, list) and raw_segs:
                        spoken_segments = raw_segs
                if spoken_segments:
                    first_seg = spoken_segments[0]
                    _ensure_tts_task(
                        str(first_seg.get("text", "")),
                        agent=first_seg.get("agent"),
                    )
                    for tail_seg in spoken_segments[1:]:
                        _ensure_tts_task(
                            str(tail_seg.get("text", "")),
                            agent=tail_seg.get("agent"),
                        )
                else:
                    await _prewarm_tts(ast_msg.content, max_wait=4.5)

                msg_payload = {
                    "id": ast_msg.message_id,
                    "role": "assistant",
                    "content": ast_msg.content,
                }
                if spoken_segments:
                    msg_payload["spoken_segments"] = spoken_segments

                await _send_safe({
                    "type": "message_complete",
                    "message": msg_payload,
                })
            except WebSocketDisconnect:
                raise
            except Exception as e:
                app_logger.error(f"Error processing chat message: {e}", exc_info=True)
                try:
                    await _send_safe({
                        "type": "message_complete",
                        "message": {
                            "role": "assistant",
                            "content": f"Encountered an issue executing that command: {str(e)}"
                        }
                    })
                except Exception:
                    break
    except WebSocketDisconnect:
        pass
    except Exception as e:
        app_logger.error(f"WebSocket unhandled error: {e}")
    finally:
        if greeting_task and not greeting_task.done():
            greeting_task.cancel()
            try:
                await greeting_task
            except BaseException:
                pass
        chat_ws_manager.disconnect(websocket)

@app.websocket("/ws/events")
async def websocket_events(websocket: WebSocket):
    from backend.core.auth import remote_auth
    if not remote_auth.is_request_authenticated(websocket):
        await websocket.close(code=1008)
        return
    await events_ws_manager.connect(websocket)

    async def event_listener(payload, event_type=None):
        try:
            if hasattr(payload, "model_dump"):
                safe_payload = payload.model_dump()
            elif hasattr(payload, "dict"):
                safe_payload = payload.dict()
            else:
                safe_payload = payload if isinstance(payload, dict) else str(payload)

            content = str(safe_payload.get("message", safe_payload.get("content", ""))) if isinstance(safe_payload, dict) else str(safe_payload)

            await websocket.send_json({
                "type": event_type.value if event_type else "UNKNOWN",
                "content": content,
                "payload": safe_payload
            })
        except Exception as e:
            import logging
            logging.error(f"Failed to serialize event: {e}")

    # Subscribe to all kernel events by wrapping the callback to include the event_type
    from backend.kernel.events import KernelEventType

    # Store listeners to unsubscribe later
    listeners = []
    for et in KernelEventType:
        def make_listener(et_bound):
            async def wrapper(payload):
                await event_listener(payload, event_type=et_bound)
            return wrapper
        listener = make_listener(et)
        listeners.append((et, listener))
        kernel.event_bus.subscribe(et, listener)

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        events_ws_manager.disconnect(websocket)
        for et, listener in listeners:
            try:
                kernel.event_bus._subscribers[et].remove(listener)
            except (ValueError, KeyError):
                pass
    except Exception as e:
        app_logger.error(f"WebSocket events error: {e}")
        events_ws_manager.disconnect(websocket)
        for et, listener in listeners:
            try:
                kernel.event_bus._subscribers[et].remove(listener)
            except (ValueError, KeyError):
                pass

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, reload=True)

@app.get("/api/voice/wake/status")
async def get_wake_status():
    wake_service = getattr(app.state, "wake_service", None)
    if wake_service:
        return wake_service.status()
    return {"running": False, "speaking": False}

@app.post("/api/voice/wake/toggle")
async def toggle_wake_status():
    wake_service = getattr(app.state, "wake_service", None)
    if wake_service:
        if wake_service.is_running:
            wake_service.stop()
        else:
            wake_service.start()
        return wake_service.status()
    return {"running": False}

# -------------------------------------------------------------
# Autonomous Messaging Hub & Dynamic Island Heads-Up Quick-Reply
# -------------------------------------------------------------
@app.get("/api/messaging/active")
async def get_active_message():
    from backend.devices.messaging import messaging_hub
    return {
        "active_message": messaging_hub.active_message.dict() if messaging_hub.active_message else None
    }

@app.post("/api/messaging/incoming")
async def receive_incoming_message(payload: dict):
    from backend.devices.messaging import messaging_hub
    sender = payload.get("sender", "Unknown")
    platform = payload.get("platform", "whatsapp")
    message = payload.get("message", "")
    suggested_reply = payload.get("suggested_reply")

    msg = await messaging_hub.receive_message(
        sender=sender,
        platform=platform,
        message=message,
        suggested_reply=suggested_reply,
        events_manager=events_ws_manager
    )
    return {"status": "success", "data": msg.dict()}

@app.post("/api/messaging/simulate")
async def simulate_incoming_message(payload: dict = None):
    from backend.devices.messaging import messaging_hub
    payload = payload or {}
    sender = payload.get("sender", "Devisri")
    platform = payload.get("platform", "whatsapp")
    pkg = payload.get("pkg", "")
    message = payload.get("message", "Hey! Are you free for the meeting right now?")
    suggested_reply = payload.get("suggested_reply")

    msg = await messaging_hub.receive_message(
        sender=sender,
        platform=platform,
        message=message,
        suggested_reply=suggested_reply,
        pkg=pkg,
        events_manager=events_ws_manager
    )
    return {"status": "success", "simulated": True, "data": msg.dict()}

@app.post("/api/messaging/reply")
async def reply_incoming_message(payload: dict):
    from backend.devices.messaging import messaging_hub
    reply_text = payload.get("reply_text", "")
    message_id = payload.get("message_id")
    res = await messaging_hub.send_reply(
        reply_text=reply_text,
        message_id=message_id,
        events_manager=events_ws_manager
    )
    return res

@app.post("/api/messaging/dismiss")
async def dismiss_incoming_message(payload: dict = None):
    from backend.devices.messaging import messaging_hub
    payload = payload or {}
    message_id = payload.get("message_id")
    clear_all = bool(payload.get("clear_all", False))
    res = await messaging_hub.dismiss_message(
        message_id=message_id,
        clear_all=clear_all,
        events_manager=events_ws_manager
    )
    return res

@app.post("/api/messaging/poll")
async def poll_phone_notifications(include_existing: bool = False):
    """Polls connected Android phone notifications once and forwards any new message to Dynamic Island."""
    from backend.devices.notification_watcher import notification_watcher
    from backend.devices.messaging import messaging_hub
    fresh = await asyncio.to_thread(
        notification_watcher.poll_once,
        None,
        False if include_existing else None,
        bool(include_existing),
    )
    pending_by_sig = {
        m.source_sig: m
        for m in messaging_hub.history
        if m.status == "pending" and m.source_sig
    }
    dispatched = []
    for item in fresh:
        sig = item.get("signature", "")
        if sig and sig in pending_by_sig:
            existing_msg = pending_by_sig[sig]
            await events_ws_manager.broadcast(json.dumps({
                "type": "INCOMING_MESSAGE",
                "payload": existing_msg.dict(),
            }))
            dispatched.append(existing_msg.dict())
            continue
        msg = await messaging_hub.receive_message(
            sender=item["sender"],
            platform=item["platform"],
            message=item["message"],
            messages=item.get("messages"),
            thread_key=item.get("thread_key", ""),
            pkg=item.get("pkg", ""),
            source_sig=sig,
            events_manager=events_ws_manager,
        )
        dispatched.append(msg.dict())
    dismissed_ids: list = []
    if notification_watcher.last_poll_valid:
        dismissed_ids = await messaging_hub.sync_active_signatures(
            notification_watcher.last_active_sigs,
            events_manager=events_ws_manager,
        )
    return {"status": "ok", "count": len(dispatched), "messages": dispatched, "dismissed_ids": dismissed_ids}

@app.get("/api/messaging/watcher/status")
async def notification_watcher_status():
    from backend.devices.notification_watcher import notification_watcher
    return notification_watcher.get_status()

@app.post("/api/messaging/watcher/toggle")
async def toggle_notification_watcher(payload: dict = None):
    from backend.devices.notification_watcher import notification_watcher
    enabled = payload.get("enabled") if isinstance(payload, dict) and "enabled" in payload else (not notification_watcher.enabled)
    notification_watcher.enabled = bool(enabled)
    if notification_watcher.enabled and not notification_watcher._running:
        notification_watcher.start(events_manager=events_ws_manager, interval_seconds=5.0)
    return notification_watcher.get_status()

@app.get("/api/focus/status")
async def get_focus_shield_status():
    from backend.core.focus_shield import focus_shield
    return focus_shield.get_status()

@app.post("/api/focus/mode")
async def set_focus_shield_mode(payload: dict):
    from backend.core.focus_shield import focus_shield
    mode = str((payload or {}).get("mode", "auto"))
    active_mode = focus_shield.set_override(mode)
    await events_ws_manager.broadcast(json.dumps({
        "type": "FOCUS_SHIELD_CHANGED",
        "payload": focus_shield.get_status(),
    }))
    if active_mode == "normal":
        drained = focus_shield.drain_queued_notifications()
        return {"status": "ok", **focus_shield.get_status(), "drained_notifications": drained}
    return {"status": "ok", **focus_shield.get_status()}

@app.post("/api/devices/clipboard/sync")
async def sync_pc_clipboard_to_phone(payload: dict = None):
    from backend.devices.clipboard_bridge import clipboard_bridge
    txt = (payload or {}).get("text") if isinstance(payload, dict) else None
    return await asyncio.to_thread(clipboard_bridge.sync_windows_to_phone, txt)

@app.post("/api/devices/clipboard/push")
async def push_phone_clipboard_to_pc(payload: dict):
    from backend.devices.clipboard_bridge import clipboard_bridge
    txt = str((payload or {}).get("text", ""))
    return await asyncio.to_thread(clipboard_bridge.push_from_phone, txt)

@app.get("/api/devices/clipboard/history")
async def get_clipboard_history(q: str = ""):
    from backend.devices.clipboard_bridge import clipboard_bridge
    return {"status": "ok", "items": clipboard_bridge.get_history(query=q)}

@app.post("/api/devices/snap")
async def snap_latest_phone_media(payload: dict = None):
    from backend.devices.clipboard_bridge import clipboard_bridge
    kind = str((payload or {}).get("kind", "photo"))
    extract_ocr = bool((payload or {}).get("extract_ocr", True))
    return await clipboard_bridge.grab_latest_phone_media(kind=kind, extract_ocr=extract_ocr)

@app.post("/api/devices/find-phone")
async def find_linked_phone():
    from backend.devices.clipboard_bridge import clipboard_bridge
    return await asyncio.to_thread(clipboard_bridge.find_my_phone)

@app.get("/api/context/recall")
async def search_window_recall(q: str = "", limit: int = 12):
    from backend.context.window_observer import window_observer
    return {
        "status": "ok",
        "meta": window_observer.status(),
        "items": window_observer.search_recall(query=q, limit=limit),
    }

@app.post("/api/context/recall/toggle")
async def toggle_window_recall(payload: dict = None):
    from backend.context.window_observer import window_observer
    paused = payload.get("paused") if isinstance(payload, dict) and "paused" in payload else (not window_observer.paused)
    window_observer.pause(bool(paused))
    return window_observer.status()

@app.delete("/api/context/recall/{item_id}")
async def delete_window_recall_item(item_id: str):
    from backend.context.window_observer import window_observer
    if item_id == "all":
        removed = window_observer.delete_record(None)
    else:
        removed = window_observer.delete_record(int(item_id))
    return {"status": "ok", "removed": removed}

@app.post("/api/vision/screen/copilot")
async def run_screen_error_copilot():
    from backend.vision.screen_vision import analyze_active_window_error
    return await analyze_active_window_error(provider_manager=provider_manager)

@app.get("/api/workflows")
async def list_workflows(limit: int = 20):
    from backend.kernel.workflow_engine import workflow_engine
    return {"status": "ok", "workflows": workflow_engine.list_workflows(limit=limit)}

@app.post("/api/workflows/{workflow_id}/cancel")
async def cancel_workflow(workflow_id: str):
    from backend.kernel.workflow_engine import workflow_engine
    wf = workflow_engine.request_cancel(workflow_id)
    if not wf:
        return {"status": "ERROR", "message": "Workflow not found."}
    return {"status": "CANCELLED", "workflow": wf.to_dict()}

@app.post("/api/workflows/{workflow_id}/rollback")
async def rollback_workflow(workflow_id: str, payload: dict = None):
    from backend.kernel.workflow_engine import workflow_engine
    cnt = int((payload or {}).get("count", 1))
    return workflow_engine.rollback_steps(count=cnt, workflow_id=workflow_id)

@app.get("/api/macros/status")
async def macro_recorder_status():
    from backend.capabilities.macro_recorder import macro_recorder
    return macro_recorder.get_trace()

@app.post("/api/macros/start")
async def start_macro_recording(payload: dict = None):
    from backend.capabilities.macro_recorder import macro_recorder
    name = str((payload or {}).get("name", "learned_workflow"))
    return macro_recorder.start_recording(name)

@app.post("/api/macros/record")
async def record_macro_step(payload: dict):
    from backend.capabilities.macro_recorder import macro_recorder
    return macro_recorder.record_step(
        action_type=str(payload.get("action_type", "click_selector")),
        app=str(payload.get("app", "desktop")),
        window_title=str(payload.get("window_title", "")),
        target=str(payload.get("target", "")),
        value=str(payload.get("value", "")),
        metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None,
    )

@app.post("/api/macros/stop")
async def stop_macro_recording(payload: dict = None):
    from backend.capabilities.macro_recorder import macro_recorder
    name = (payload or {}).get("name") if isinstance(payload, dict) else None
    return await macro_recorder.stop_and_synthesize(skill_name=name, provider_manager=provider_manager)

@app.get("/api/proactive/suggestions")
async def list_proactive_suggestions(status: Optional[str] = None):
    from backend.proactive.repetition_watcher import repetition_watcher
    return {"status": "ok", "suggestions": repetition_watcher.list_suggestions(status=status)}

@app.post("/api/proactive/suggestions/{suggestion_id}/accept")
async def accept_proactive_suggestion(suggestion_id: str, payload: dict = None):
    from backend.proactive.repetition_watcher import repetition_watcher
    body = payload or {}
    return await repetition_watcher.accept_suggestion(
        suggestion_id=suggestion_id,
        form_rows=body.get("form_rows"),
        research_topics=body.get("research_topics"),
    )

@app.post("/api/proactive/suggestions/{suggestion_id}/dismiss")
async def dismiss_proactive_suggestion(suggestion_id: str):
    from backend.proactive.repetition_watcher import repetition_watcher
    ok = repetition_watcher.dismiss_suggestion(suggestion_id)
    return {"status": "ok" if ok else "not_found", "suggestion_id": suggestion_id}

@app.get("/api/processes")
async def list_system_processes(limit: int = 25):
    import psutil
    def _collect():
        procs = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "status"]):
            try:
                info = p.info
                mem_mb = round((info["memory_info"].rss / (1024 * 1024)), 1) if info.get("memory_info") else 0.0
                procs.append({
                    "pid": info["pid"],
                    "name": info.get("name") or "unknown",
                    "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                    "memory_mb": mem_mb,
                    "status": info.get("status") or "running",
                })
            except Exception:
                continue
        procs.sort(key=lambda x: (x["memory_mb"], x["cpu_percent"]), reverse=True)
        return procs[: max(1, min(limit, 100))]
    items = await asyncio.to_thread(_collect)
    return {"status": "ok", "processes": items}

@app.get("/api/workspace/profiles")
async def list_workspace_profiles():
    from backend.services.workspace_profiles import workspace_profiles
    return {"status": "ok", "profiles": workspace_profiles.list_profiles()}

@app.post("/api/workspace/save")
async def save_workspace_profile(payload: dict = None):
    from backend.services.workspace_profiles import workspace_profiles
    body = payload or {}
    return workspace_profiles.save_profile(
        name=str(body.get("name", "coding")),
        ide_paths=body.get("ide_paths"),
        terminal_cwds=body.get("terminal_cwds"),
        urls=body.get("urls"),
        note=str(body.get("note", "")),
        capture_live=bool(body.get("capture_live", True)),
    )

@app.post("/api/workspace/restore")
async def restore_workspace_profile(payload: dict = None):
    from backend.services.workspace_profiles import workspace_profiles
    name = str((payload or {}).get("name", "coding"))
    return await asyncio.to_thread(workspace_profiles.restore_profile, name)

@app.delete("/api/workspace/{name}")
async def delete_workspace_profile(name: str):
    from backend.services.workspace_profiles import workspace_profiles
    ok = workspace_profiles.delete_profile(name)
    return {"status": "ok" if ok else "not_found", "name": name}

@app.get("/api/voice/scribe/status")
async def get_ghost_scribe_status():
    from backend.voice.ghost_scribe import ghost_scribe
    return ghost_scribe.status()

@app.post("/api/voice/scribe/toggle")
async def toggle_ghost_scribe(payload: dict = None):
    from backend.voice.ghost_scribe import ghost_scribe
    active = payload.get("active") if isinstance(payload, dict) and "active" in payload else (not ghost_scribe.active)
    if active:
        return ghost_scribe.start()
    return ghost_scribe.stop(clear_on_stop=bool((payload or {}).get("clear", False)))

@app.post("/api/voice/scribe/summarize")
async def summarize_ghost_scribe():
    from backend.voice.ghost_scribe import ghost_scribe
    return await ghost_scribe.summarize_recent(provider_manager=provider_manager)

@app.post("/api/voice/scribe/clear")
async def clear_ghost_scribe():
    from backend.voice.ghost_scribe import ghost_scribe
    return ghost_scribe.clear()

@app.get("/api/providers/ollama/status")
async def get_ollama_provider_status():
    return await provider_manager.get_ollama_status()

@app.get("/api/system/media/current")
async def get_current_system_media():
    """Returns currently playing media metadata (track, artist, thumbnail, duration) via GSMTC."""
    from backend.island.media_controller import system_media_controller
    media = await system_media_controller.get_current_media()
    return {"success": True, "media": media}

@app.get("/api/system/media/lyrics")
async def get_current_media_lyrics(title: str = "", artist: str = "", duration: float = 0.0):
    """Returns cached synced/plain lyrics for any playing song via lrclib.net."""
    from backend.island.lyrics_service import lyrics_service
    lyrics = await asyncio.to_thread(lyrics_service.get_lyrics, title, artist, duration)
    return {"success": True, "lyrics": lyrics}

class MediaControlPayload(BaseModel):
    action: str  # toggle, next, prev

@app.post("/api/system/media/control")
async def control_system_media(payload: MediaControlPayload):
    """Executes media playback control (toggle play/pause, next, previous)."""
    from backend.island.media_controller import system_media_controller
    act = (payload.action or "").lower().strip()
    result = False
    if act in ["toggle", "play", "pause"]:
        result = await system_media_controller.toggle_play_pause()
    elif act in ["next", "skip"]:
        result = await system_media_controller.skip_next()
    elif act in ["prev", "previous"]:
        result = await system_media_controller.skip_previous()
    return {"success": result, "action": act}

class SeekPayload(BaseModel):
    position: float

@app.post("/api/system/media/seek")
async def seek_system_media(payload: SeekPayload):
    """Seeks track to specified position in seconds via GSMTC."""
    from backend.island.media_controller import system_media_controller
    res = await system_media_controller.seek(payload.position)
    return {"success": res, "position": payload.position}

class VolumePayload(BaseModel):
    volume: float

@app.get("/api/system/volume")
async def get_system_volume():
    """Returns current Windows system master volume (0-100)."""
    from backend.island.media_controller import system_media_controller
    vol = system_media_controller.get_system_volume()
    return {"success": True, "volume": vol}

@app.post("/api/system/volume")
async def set_system_volume(payload: VolumePayload):
    """Sets Windows system master volume (0-100)."""
    from backend.island.media_controller import system_media_controller
    res = system_media_controller.set_system_volume(payload.volume)
    return {"success": res, "volume": payload.volume}
