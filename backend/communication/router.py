"""Authenticated FastAPI REST & WebSocket signaling routes for Phase 5 Calling & Events."""

from __future__ import annotations

import base64
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.communication.android_bridge import android_bridge
from backend.communication.call_manager import CallStatus, call_manager
from backend.communication.voice_stream import DEFAULT_ICE_SERVERS
from backend.core.auth import remote_auth
from backend.core.logger import app_logger
from backend.events.event_bus import EventSource, nova_event_bus
from backend.events.event_classifier import EventClassifier
from backend.events.notification_policy import notification_policy


router = APIRouter(tags=["communication", "events"])


def _require_auth(request: Request) -> None:
    if not remote_auth.is_request_authenticated(request, require_for_testclient=True):
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Pair with a valid ADA PIN/TOTP or present a signed session token.",
        )


def _extract_device_subject(request_or_ws) -> Optional[str]:
    token = remote_auth.extract_token(request_or_ws)
    payload = remote_auth.verify_session_token(token)
    if payload:
        sub = str(payload.get("sub", ""))
        if sub.startswith("android:"):
            return sub.split(":", 1)[1]
    return None


class PairDevicePayload(BaseModel):
    device_id: str
    device_name: str = "Android Companion"
    pin: str = ""
    fcm_token: str = ""
    app_version: str = "1.0.0"
    capabilities: List[str] = Field(default_factory=lambda: ["ws_audio", "webrtc"])


class UpdateFcmPayload(BaseModel):
    fcm_token: str


class EvaluateEventPayload(BaseModel):
    source: str
    event_type: str
    title: str
    summary: str = ""
    mission_id: Optional[str] = None
    emitter: str = "ada_orchestrator"
    severity: str = ""
    metadata: Dict[str, Any] = Field(default_factory=dict)
    dedup_key: str = ""
    trigger_call: bool = False
    device_id: Optional[str] = None
    busy_mode: Optional[bool] = None


class InitiateCallPayload(BaseModel):
    reason: str
    summary: str = ""
    priority: str = "high"
    mission_id: Optional[str] = None
    dedup_key: str = ""
    initiator: str = "ada"
    device_id: Optional[str] = None


class DeclineCallPayload(BaseModel):
    reason: str = "Declined by user"
    acknowledge: bool = True


class EndCallPayload(BaseModel):
    ended_by: str = "user"


class MuteCallPayload(BaseModel):
    muted: bool


class WebRTCOfferPayload(BaseModel):
    sdp: str
    type: str = "offer"


class ICECandidatePayload(BaseModel):
    candidate: Dict[str, Any]


@router.post("/api/communication/devices/pair")
async def pair_android_device(payload: PairDevicePayload, request: Request):
    ip = remote_auth.extract_client_ip(request)
    already_authed = remote_auth.is_request_authenticated(request, require_for_testclient=True)
    if not already_authed:
        ok, msg = remote_auth.verify_credentials(payload.pin, ip)
        if not ok:
            status_code = 429 if ("Locked" in msg or "terminated" in msg) else 401
            return JSONResponse(status_code=status_code, content={"status": "ERROR", "message": msg})

    try:
        paired = android_bridge.pair_device(
            device_id=payload.device_id,
            device_name=payload.device_name,
            fcm_token=payload.fcm_token,
            app_version=payload.app_version,
            capabilities=payload.capabilities,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    return {
        "status": "SUCCESS",
        "device": paired["device"],
        "token": paired["token"],
        "expires_in": paired["expires_in"],
        "ice_servers": DEFAULT_ICE_SERVERS,
        "fcm_configured": android_bridge.is_fcm_configured(),
    }


@router.get("/api/communication/devices")
async def list_companion_devices(request: Request):
    _require_auth(request)
    return {
        "devices": android_bridge.list_devices(),
        "fcm_configured": android_bridge.is_fcm_configured(),
    }


@router.post("/api/communication/devices/{device_id}/fcm-token")
async def update_companion_fcm_token(device_id: str, payload: UpdateFcmPayload, request: Request):
    _require_auth(request)
    dev = android_bridge.update_fcm_token(device_id, payload.fcm_token)
    if not dev:
        raise HTTPException(status_code=404, detail=f"Companion device '{device_id}' not found.")
    return {"status": "SUCCESS", "device_id": dev.device_id, "has_fcm_token": bool(dev.fcm_token)}


@router.delete("/api/communication/devices/{device_id}")
async def unpair_companion_device(device_id: str, request: Request):
    _require_auth(request)
    removed = android_bridge.remove_device(device_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Companion device '{device_id}' not found.")
    return {"status": "SUCCESS", "device_id": device_id}


@router.get("/api/communication/policy")
async def get_notification_policy(request: Request):
    _require_auth(request)
    return {
        "preferences": notification_policy.get_preferences().model_dump(),
        "quiet_hours_active": notification_policy.is_quiet_hours(),
    }


@router.put("/api/communication/policy")
async def update_notification_policy(request: Request):
    _require_auth(request)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON object required.")
    updated = notification_policy.update_preferences(body)
    return {
        "status": "SUCCESS",
        "preferences": updated.model_dump(),
        "quiet_hours_active": notification_policy.is_quiet_hours(),
    }


@router.get("/api/communication/events")
async def list_intelligence_events(
    request: Request,
    limit: int = 50,
    source: Optional[str] = None,
    priority: Optional[str] = None,
):
    _require_auth(request)
    records = nova_event_bus.list_events(limit=limit, source=source, priority=priority)
    return {"events": [r.model_dump() for r in records]}


@router.post("/api/communication/events/evaluate")
async def evaluate_and_route_event(payload: EvaluateEventPayload, request: Request):
    _require_auth(request)
    try:
        src = EventSource(payload.source.strip().lower())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid event source '{payload.source}'.")

    classified = EventClassifier.classify(
        source=src,
        event_type=payload.event_type,
        title=payload.title,
        summary=payload.summary,
        mission_id=payload.mission_id,
        emitter=payload.emitter,
        severity=payload.severity,
        metadata=payload.metadata,
        dedup_key=payload.dedup_key,
    )
    if payload.trigger_call:
        return await call_manager.process_event(
            classified.event,
            busy_mode=payload.busy_mode,
            device_id=payload.device_id,
        )

    decision = notification_policy.evaluate(classified.event, busy_mode=payload.busy_mode)
    await nova_event_bus.publish_event(classified.event, decision=decision.model_dump())
    return {
        "event": classified.event.model_dump(),
        "decision": decision.model_dump(),
        "call": None,
    }


@router.post("/api/communication/calls/initiate")
async def initiate_call_endpoint(payload: InitiateCallPayload, request: Request):
    _require_auth(request)
    try:
        call = await call_manager.initiate_call(
            reason=payload.reason,
            summary=payload.summary,
            priority=payload.priority,
            dedup_key=payload.dedup_key or None,
            mission_id=payload.mission_id,
            initiator=payload.initiator,
            device_id=payload.device_id,
        )
        return {"status": "SUCCESS", "call": call.model_dump()}
    except PermissionError as pe:
        raise HTTPException(status_code=403, detail=str(pe))


@router.get("/api/communication/calls")
async def list_calls_endpoint(request: Request, limit: int = 50, status: Optional[str] = None):
    _require_auth(request)
    calls = call_manager.list_calls(limit=limit, status=status)
    return {"calls": [c.model_dump() for c in calls]}


@router.get("/api/communication/calls/{call_id}")
async def get_call_endpoint(call_id: str, request: Request):
    _require_auth(request)
    rec = call_manager.get_call(call_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    return {"call": rec.model_dump()}


@router.post("/api/communication/calls/{call_id}/answer")
async def answer_call_endpoint(call_id: str, request: Request):
    _require_auth(request)
    device_id = _extract_device_subject(request)
    rec = await call_manager.answer_call(call_id, device_id=device_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    return {"status": "SUCCESS", "call": rec.model_dump(), "ice_servers": DEFAULT_ICE_SERVERS}


@router.post("/api/communication/calls/{call_id}/decline")
async def decline_call_endpoint(call_id: str, payload: DeclineCallPayload, request: Request):
    _require_auth(request)
    rec = await call_manager.decline_call(call_id, reason=payload.reason, acknowledge=payload.acknowledge)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    return {"status": "SUCCESS", "call": rec.model_dump()}


@router.post("/api/communication/calls/{call_id}/end")
async def end_call_endpoint(call_id: str, payload: EndCallPayload, request: Request):
    _require_auth(request)
    rec = await call_manager.end_call(call_id, ended_by=payload.ended_by)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    return {"status": "SUCCESS", "call": rec.model_dump()}


@router.post("/api/communication/calls/{call_id}/mute")
async def mute_call_endpoint(call_id: str, payload: MuteCallPayload, request: Request):
    _require_auth(request)
    rec = call_manager.set_muted(call_id, payload.muted)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    return {"status": "SUCCESS", "call": rec.model_dump()}


@router.post("/api/communication/calls/{call_id}/interrupt")
async def interrupt_call_endpoint(call_id: str, request: Request):
    _require_auth(request)
    rec = call_manager.interrupt_call(call_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    return {"status": "SUCCESS", "call": rec.model_dump()}


@router.post("/api/communication/calls/{call_id}/acknowledge")
async def acknowledge_call_endpoint(call_id: str, request: Request):
    _require_auth(request)
    rec = call_manager.get_call(call_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    state = notification_policy.mark_acknowledged(rec.dedup_key or rec.call_id)
    return {"status": "SUCCESS", "acknowledgement": state.model_dump()}


@router.post("/api/communication/calls/{call_id}/webrtc/offer")
async def webrtc_offer_endpoint(call_id: str, payload: WebRTCOfferPayload, request: Request):
    _require_auth(request)
    sess = call_manager.get_or_create_session(call_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    try:
        answer = await sess.webrtc.accept_offer(payload.sdp, payload.type)
        return {"status": "SUCCESS", **answer}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/communication/calls/{call_id}/webrtc/ice")
async def webrtc_ice_endpoint(call_id: str, payload: ICECandidatePayload, request: Request):
    _require_auth(request)
    sess = call_manager.get_or_create_session(call_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Call '{call_id}' not found.")
    try:
        ok = await sess.webrtc.add_ice_candidate(payload.candidate)
        return {"status": "SUCCESS" if ok else "IGNORED", "ok": ok}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.websocket("/ws/companion")
async def websocket_companion(websocket: WebSocket):
    if not remote_auth.is_request_authenticated(websocket, require_for_testclient=True):
        await websocket.close(code=1008)
        return

    dev_id = (
        _extract_device_subject(websocket)
        or websocket.query_params.get("device_id", "").strip()
        or "companion_default"
    )
    await websocket.accept()
    android_bridge.register_ws(dev_id, websocket)
    try:
        pending_ringing = [c.model_dump() for c in call_manager.list_calls(limit=10, status=CallStatus.RINGING.value)]
        await websocket.send_json(
            {
                "type": "companion_connected",
                "device_id": dev_id,
                "pending_calls": pending_ringing,
                "ice_servers": DEFAULT_ICE_SERVERS,
            }
        )
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            mtype = str(msg.get("type", "")).strip().lower()
            if mtype == "ping":
                android_bridge.touch_device(dev_id)
                await websocket.send_json({"type": "pong"})
            elif mtype == "fcm_token" and msg.get("fcm_token"):
                android_bridge.update_fcm_token(dev_id, str(msg["fcm_token"]))
                await websocket.send_json({"type": "fcm_ack", "ok": True})
            elif mtype == "answer" and msg.get("call_id"):
                rec = await call_manager.answer_call(str(msg["call_id"]), device_id=dev_id)
                await websocket.send_json({"type": "call_answered", "call": rec.model_dump() if rec else None})
            elif mtype == "decline" and msg.get("call_id"):
                rec = await call_manager.decline_call(
                    str(msg["call_id"]),
                    reason=str(msg.get("reason", "Declined on Android companion")),
                )
                await websocket.send_json({"type": "call_declined", "call": rec.model_dump() if rec else None})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        app_logger.debug(f"[WS Companion] Disconnected ({dev_id}): {e}")
    finally:
        android_bridge.unregister_ws(dev_id, websocket)


@router.websocket("/ws/call/{call_id}")
async def websocket_call_session(websocket: WebSocket, call_id: str):
    if not remote_auth.is_request_authenticated(websocket, require_for_testclient=True):
        await websocket.close(code=1008)
        return

    rec = call_manager.get_call(call_id)
    if not rec:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    dev_id = _extract_device_subject(websocket) or websocket.query_params.get("device_id", "").strip() or None
    if rec.status == CallStatus.RINGING or rec.status == CallStatus.INITIATING:
        await call_manager.answer_call(call_id, device_id=dev_id)
    sess = call_manager.get_or_create_session(call_id)
    if not sess:
        await websocket.close(code=1011)
        return

    try:
        send_greeting = websocket.query_params.get("greeting", "1") != "0"
        if send_greeting and not sess.transcript:
            opening = await sess.generate_opening_greeting()
            await websocket.send_json(opening)

        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            if "bytes" in message and message["bytes"]:
                sess.append_audio_chunk(message["bytes"])
                continue
            if "text" not in message or not message["text"]:
                continue

            try:
                payload = json.loads(message["text"])
            except Exception:
                continue
            mtype = str(payload.get("type", "")).strip().lower()

            if mtype == "webrtc_offer":
                try:
                    ans = await sess.webrtc.accept_offer(str(payload.get("sdp", "")), str(payload.get("sdp_type", "offer")))
                    await websocket.send_json({**ans, "type": "webrtc_answer", "sdp_type": ans.get("type", "answer")})
                except Exception as we:
                    await websocket.send_json({"type": "error", "message": str(we)})
            elif mtype == "ice_candidate":
                ok = await sess.webrtc.add_ice_candidate(dict(payload.get("candidate") or {}))
                await websocket.send_json({"type": "ice_ack", "ok": ok})
            elif mtype == "audio_chunk":
                b64 = str(payload.get("audio_base64", ""))
                if b64:
                    sess.append_audio_chunk(base64.b64decode(b64))
            elif mtype == "utterance_end":
                turn = await sess.flush_audio_buffer()
                if turn:
                    await websocket.send_json(turn)
            elif mtype == "text_turn":
                turn = await sess.process_caller_text(str(payload.get("text", "")))
                if turn:
                    await websocket.send_json(turn)
            elif mtype == "mute":
                rec_updated = call_manager.set_muted(call_id, bool(payload.get("muted", True)))
                await websocket.send_json(
                    {"type": "mute_state", "muted": rec_updated.muted if rec_updated else sess.muted}
                )
            elif mtype == "interrupt":
                rec_int = call_manager.interrupt_call(call_id)
                epoch = sess._utterance_epoch if rec_int else sess.interrupt()
                await websocket.send_json({"type": "interrupted", "epoch": epoch})
            elif mtype == "end_call":
                ended = await call_manager.end_call(call_id, ended_by="user_ws")
                await websocket.send_json({"type": "call_ended", "call": ended.model_dump() if ended else None})
                break
    except WebSocketDisconnect:
        pass
    except Exception as e:
        app_logger.debug(f"[WS Call] Error in call {call_id}: {e}")
    finally:
        current = call_manager.get_call(call_id)
        if current and current.status == CallStatus.ACTIVE:
            await call_manager.end_call(call_id, ended_by="disconnect")
