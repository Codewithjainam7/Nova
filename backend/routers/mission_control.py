"""Phase 6 Unified Mission Control & Away Mode REST Endpoints."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.agents.coordination import SharedMissionStore, ThreeAgentRegistry
from backend.agents.coordination.schema import MissionStatus, PermissionLevel
from backend.agents.orchestrator import ADAOrchestrator
from backend.autonomous.antigravity_adapter import AntigravityAdapter
from backend.autonomous.git_manager import GitWorkspaceManager
from backend.communication import call_manager
from backend.core.auth import remote_auth
from backend.core.away_mode import away_mode_manager
from backend.core.di import di_container
from backend.core.permissions import permission_manager
from backend.events import EventSource, nova_event_bus, notification_policy
from backend.events.event_classifier import EventClassifier
from backend.providers.core import AIProviderManager


router = APIRouter(tags=["mission-control", "away-mode"])
_BACKGROUND_MISSION_TASKS: set[asyncio.Task] = set()


def _require_auth(request: Request) -> None:
    if not remote_auth.is_request_authenticated(request, require_for_testclient=True):
        raise HTTPException(
            status_code=401,
            detail="Authentication required for Mission Control / Away Mode controls.",
        )


def _get_orchestrator() -> ADAOrchestrator:
    orch = di_container.resolve(ADAOrchestrator)
    if orch is None:
        reg = ThreeAgentRegistry()
        store = SharedMissionStore()
        orch = ADAOrchestrator(registry=reg, mission_store=store)
        di_container.register_singleton(ThreeAgentRegistry, reg)
        di_container.register_singleton(SharedMissionStore, store)
        di_container.register_singleton(ADAOrchestrator, orch)
    return orch


class CreateMissionPayload(BaseModel):
    objective: str
    scope: str = "local"
    workspace: str = ""
    priority: str = "normal"
    deadline: Optional[str] = None
    acceptance_criteria: List[str] = Field(default_factory=list)
    unattended_authorized: bool = True
    requires_local_hardware: bool = False
    auto_run: bool = False


class MissionActionReasonPayload(BaseModel):
    reason: str = "Requested by user"


class ApprovalResolvePayload(BaseModel):
    approved: bool
    mission_id: Optional[str] = None
    kind: Optional[str] = None
    resolved_by: str = "user"


class AwayEnablePayload(BaseModel):
    note: str = ""
    suppress_routine_interruptions: bool = True
    keep_health_monitored: bool = True
    eta_minutes: Optional[float] = None
    armed_guard: bool = True


class AwayEvaluatePayload(BaseModel):
    task_id: str
    description: str
    mission_id: Optional[str] = None
    requires_local_hardware: bool = False
    requires_approval: bool = False
    permission_level: int = 1
    unattended_authorized: bool = True


@router.get("/api/agents")
async def get_agents_status(request: Request):
    _require_auth(request)
    orch = _get_orchestrator()
    reg = orch.registry

    agents_list: List[Dict[str, Any]] = []
    for item in reg.list_agents():
        agents_list.append({
            "agent_id": item["agent_id"],
            "name": item["name"],
            "role_summary": item.get("role_title", ""),
            "permission_level": PermissionLevel(int(item.get("max_permission_level", 1))).name,
            "tool_scopes": list(item.get("allowed_tools", [])),
            "status": "available" if item.get("is_available", True) else "busy",
            "health_status": item.get("health_status", "Healthy"),
        })

    agy_info = AntigravityAdapter().check_availability()
    agents_list.append({
        "agent_id": "antigravity",
        "name": "Antigravity Coding Engine",
        "role_summary": "External software development execution engine (isolated worktree + verification).",
        "permission_level": "SCOPED_WORKTREE",
        "tool_scopes": ["git_worktree", "code_edit", "test_verification"],
        "status": "available" if (agy_info.get("available") or agy_info.get("installed")) else "unavailable",
        "cli_path": agy_info.get("binary") or agy_info.get("cli_path", ""),
        "cli_version": agy_info.get("version") or "",
    })

    git_status = GitWorkspaceManager().inspect_repo(os.getcwd())
    return {
        "status": "ok",
        "agents": agents_list,
        "git": git_status,
        "away_mode": away_mode_manager.get_state().model_dump(),
    }


@router.get("/api/missions")
async def get_unified_missions(request: Request, limit: int = 30, status: Optional[str] = None):
    _require_auth(request)
    orch = _get_orchestrator()
    store_missions = orch.mission_store.list_missions(limit=limit)

    serialized_three_agent = []
    for m in store_missions:
        d = m.model_dump(mode="json")
        d["kind"] = "three_agent"
        if not status or d.get("status") == status:
            serialized_three_agent.append(d)

    legacy_overnight = []
    try:
        from backend.missions.mission_runner import MissionRunner

        pm = di_container.resolve(AIProviderManager) or AIProviderManager()
        legacy_overnight = MissionRunner(pm).get_all_missions()
    except Exception:
        pass

    return {
        "status": "ok",
        "missions": serialized_three_agent,
        "overnight_missions": legacy_overnight,
    }


@router.get("/api/missions/{mission_id}")
async def get_unified_mission_detail(mission_id: str, request: Request):
    _require_auth(request)
    orch = _get_orchestrator()
    m = orch.mission_store.load(mission_id)
    if m is not None:
        return {"status": "ok", "kind": "three_agent", "mission": m.model_dump(mode="json"), "content": m.final_report.get("summary_text", "") if isinstance(m.final_report, dict) else ""}

    from backend.missions.mission_runner import MissionRunner

    pm = di_container.resolve(AIProviderManager) or AIProviderManager()
    runner = MissionRunner(pm)
    legacy = runner.get_mission_by_id(mission_id)
    if not legacy:
        raise HTTPException(status_code=404, detail=f"Mission '{mission_id}' not found.")

    report_file = legacy.get("report_file")
    content = ""
    if report_file and os.path.exists(report_file):
        try:
            with open(report_file, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception:
            content = "Failed to read report file."
    return {"status": "ok", "kind": "overnight", "mission": legacy, "content": content}


@router.post("/api/missions/create")
async def create_three_agent_mission(payload: CreateMissionPayload, request: Request):
    _require_auth(request)
    orch = _get_orchestrator()
    mission = orch.create_mission(
        objective=payload.objective,
        scope=payload.scope,
        acceptance_criteria=payload.acceptance_criteria or None,
        workspace=payload.workspace or os.getcwd(),
        priority=payload.priority,
        deadline=payload.deadline,
    )
    away_gate = away_mode_manager.evaluate_task(
        task_id=mission.mission_id,
        description=payload.objective,
        mission_id=mission.mission_id,
        requires_local_hardware=payload.requires_local_hardware,
        unattended_authorized=payload.unattended_authorized,
    )
    evt = EventClassifier.classify(
        source=EventSource.MISSION,
        event_type="mission_started",
        title=f"Mission assigned: {mission.objective[:80]}",
        mission_id=mission.mission_id,
        emitter="ada_orchestrator",
    ).event
    await nova_event_bus.publish_event(evt)

    if payload.auto_run and away_gate.get("allowed", True):
        async def _run_bg(mid: str) -> None:
            try:
                await orch.plan_mission_async(mid)
                res_m = await orch.run_mission(mid)
                done_evt_type = (
                    "mission_completed"
                    if res_m.status == MissionStatus.COMPLETED
                    else ("mission_blocked" if res_m.status in (MissionStatus.BLOCKED, MissionStatus.AWAITING_APPROVAL) else "mission_failed")
                )
                done_evt = EventClassifier.classify(
                    source=EventSource.MISSION,
                    event_type=done_evt_type,
                    title=f"Mission {res_m.status.value}: {res_m.objective[:70]}",
                    summary=res_m.error or (res_m.final_report or {}).get("summary_text", ""),
                    mission_id=res_m.mission_id,
                    emitter="ada_orchestrator",
                ).event
                await call_manager.process_event(done_evt)
            except Exception as bg_err:
                m_cur = orch.mission_store.load(mid)
                if m_cur:
                    m_cur.error = str(bg_err)
                    orch.mission_store.add_checkpoint(
                        m_cur,
                        status=MissionStatus.FAILED,
                        actor="ada",
                        note=f"Background mission error: {bg_err}",
                    )

        bg_task = asyncio.create_task(_run_bg(mission.mission_id))
        _BACKGROUND_MISSION_TASKS.add(bg_task)
        bg_task.add_done_callback(_BACKGROUND_MISSION_TASKS.discard)

    return {
        "status": "ok",
        "mission": mission.model_dump(mode="json"),
        "away_gate": away_gate,
    }


@router.post("/api/missions/{mission_id}/pause")
async def pause_mission_endpoint(mission_id: str, request: Request, payload: Optional[MissionActionReasonPayload] = None):
    _require_auth(request)
    orch = _get_orchestrator()
    reason = payload.reason if payload else "Paused via Mission Control"
    rec = orch.pause_mission(mission_id, reason=reason)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Mission '{mission_id}' not found.")
    return {"status": "PAUSED", "mission": rec.model_dump(mode="json")}


@router.post("/api/missions/{mission_id}/cancel")
async def cancel_mission_endpoint(mission_id: str, request: Request, payload: Optional[MissionActionReasonPayload] = None):
    _require_auth(request)
    orch = _get_orchestrator()
    reason = payload.reason if payload else "Cancelled via Mission Control"
    rec = orch.cancel_mission(mission_id, reason=reason)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Mission '{mission_id}' not found.")
    return {"status": "CANCELLED", "mission": rec.model_dump(mode="json")}


@router.post("/api/missions/{mission_id}/resume")
async def resume_unified_mission_endpoint(mission_id: str, request: Request):
    _require_auth(request)
    orch = _get_orchestrator()
    existing = orch.mission_store.load(mission_id)
    if existing is not None:
        resumed = await orch.resume_mission(mission_id)
        return {"status": resumed.status.value.upper() if resumed else "ERROR", "mission": resumed.model_dump(mode="json") if resumed else None}

    from backend.missions.mission_runner import MissionRunner

    pm = di_container.resolve(AIProviderManager) or AIProviderManager()
    runner = MissionRunner(pm)
    return await runner.resume_mission(mission_id)


@router.get("/api/approvals")
async def list_pending_approvals(request: Request):
    _require_auth(request)
    orch = _get_orchestrator()
    pending: List[Dict[str, Any]] = []
    resolved: List[Dict[str, Any]] = []

    for m in orch.mission_store.list_missions(limit=40):
        for ap in m.approval_requests:
            item = {
                "kind": "mission_approval",
                "approval_id": ap.approval_id,
                "mission_id": m.mission_id,
                "mission_objective": m.objective,
                "task_id": ap.task_id,
                "requested_by": ap.requested_by_agent,
                "permission_level": ap.permission_level.name,
                "description": ap.action_description,
                "expected_impact": ap.expected_impact,
                "status": ap.status,
                "requested_at": ap.created_at,
                "resolved_at": ap.resolved_at,
                "resolved_by": ap.resolved_by,
            }
            if ap.status == "pending":
                pending.append(item)
            else:
                resolved.append(item)

    for conf in permission_manager.get_pending():
        pending.append({
            "kind": "action_guard",
            "approval_id": conf.get("confirmation_id"),
            "mission_id": (conf.get("task") or {}).get("mission_id"),
            "permission_level": conf.get("tier", "CONFIRM"),
            "description": conf.get("prompt", ""),
            "expected_impact": str((conf.get("preview") or {}).get("expected_impact", "")),
            "status": "pending",
            "requested_at": conf.get("created_at"),
        })

    for qt in away_mode_manager.list_queued_tasks(include_resolved=False):
        pending.append({
            "kind": "away_queued_task",
            "approval_id": qt.task_id,
            "mission_id": qt.mission_id,
            "permission_level": f"LEVEL_{qt.permission_level}",
            "description": qt.description,
            "expected_impact": qt.reason,
            "status": qt.status,
            "requested_at": qt.queued_at,
        })

    return {
        "status": "ok",
        "pending": pending,
        "resolved": resolved[:30],
    }


@router.post("/api/approvals/{approval_id}/resolve")
async def resolve_unified_approval(approval_id: str, payload: ApprovalResolvePayload, request: Request):
    _require_auth(request)
    orch = _get_orchestrator()

    # 1. Try Three-Agent mission approval first
    target_mission_id = payload.mission_id
    if not target_mission_id:
        for m in orch.mission_store.list_missions(limit=40):
            if any(ap.approval_id == approval_id for ap in m.approval_requests):
                target_mission_id = m.mission_id
                break

    if target_mission_id and (payload.kind in (None, "", "mission_approval")):
        updated = await orch.resolve_approval(
            mission_id=target_mission_id,
            approval_id=approval_id,
            approved=payload.approved,
            resolved_by=payload.resolved_by,
        )
        if updated is not None:
            return {
                "status": "APPROVED" if payload.approved else "REJECTED",
                "kind": "mission_approval",
                "mission": updated.model_dump(mode="json"),
            }

    # 2. Try ActionGuard / WESKER staged confirmation
    if payload.kind in (None, "", "action_guard"):
        conf_rec = permission_manager.resolve_confirmation(approval_id, approved=payload.approved)
        if conf_rec is not None:
            return {
                "status": "APPROVED" if payload.approved else "REJECTED",
                "kind": "action_guard",
                "record": conf_rec,
            }

    # 3. Try Away Mode queued task
    if payload.kind in (None, "", "away_queued_task"):
        qt = away_mode_manager.resolve_queued_task(
            task_id=approval_id,
            approved=payload.approved,
            resolved_by=payload.resolved_by,
        )
        if qt is not None:
            return {
                "status": "APPROVED" if payload.approved else "REJECTED",
                "kind": "away_queued_task",
                "queued_task": qt.model_dump(),
            }

    raise HTTPException(status_code=404, detail=f"Approval '{approval_id}' not found.")


@router.get("/api/calls")
async def get_calls_alias(request: Request, limit: int = 30, status: Optional[str] = None):
    _require_auth(request)
    calls = call_manager.list_calls(limit=limit, status=status)
    events = nova_event_bus.list_events(limit=limit)
    return {
        "status": "ok",
        "calls": [c.model_dump() for c in calls],
        "events": [e.model_dump() for e in events],
        "policy": notification_policy.get_preferences().model_dump(),
    }


@router.get("/api/away-mode")
async def get_away_mode_status(request: Request):
    _require_auth(request)
    from backend.security.tamper_notifier import tamper_notifier
    from backend.devices.telegram_bot_bridge import telegram_bot_bridge
    return {
        "status": "ok",
        "away_mode": away_mode_manager.get_state().model_dump(),
        "notifier": tamper_notifier.status(),
        "telegram_bridge": telegram_bot_bridge.status(),
    }


@router.post("/api/away-mode/enable")
async def enable_away_mode(request: Request, payload: Optional[AwayEnablePayload] = None):
    _require_auth(request)
    p = payload or AwayEnablePayload()
    state = away_mode_manager.enable(
        note=p.note,
        suppress_routine_interruptions=p.suppress_routine_interruptions,
        keep_health_monitored=p.keep_health_monitored,
        eta_minutes=getattr(p, "eta_minutes", None),
        armed_guard=bool(getattr(p, "armed_guard", True)),
    )
    return {"status": "ENABLED", "away_mode": state.model_dump()}


@router.post("/api/away-mode/disable")
async def disable_away_mode(request: Request):
    _require_auth(request)
    state = away_mode_manager.disable()
    return {"status": "DISABLED", "away_mode": state.model_dump()}


@router.post("/api/away-mode/return")
async def return_from_away_mode(request: Request):
    _require_auth(request)
    orch = _get_orchestrator()
    debrief = await asyncio.to_thread(away_mode_manager.disarm_with_debrief, orchestrator=orch)
    return {
        "status": "DISARMED",
        "away_mode": away_mode_manager.get_state().model_dump(),
        "debrief": debrief,
    }


@router.post("/api/away-mode/evaluate")
async def evaluate_away_mode_task(payload: AwayEvaluatePayload, request: Request):
    _require_auth(request)
    gate = away_mode_manager.evaluate_task(
        task_id=payload.task_id,
        description=payload.description,
        mission_id=payload.mission_id,
        requires_local_hardware=payload.requires_local_hardware,
        requires_approval=payload.requires_approval,
        permission_level=payload.permission_level,
        unattended_authorized=payload.unattended_authorized,
    )
    return {"status": "ok", "decision": gate}


@router.post("/api/away-mode/health-check")
async def away_mode_health_check(request: Request):
    _require_auth(request)
    snap = away_mode_manager.run_health_snapshot()
    return {"status": "ok", "health": snap}


@router.get("/api/briefing/structured")
async def get_structured_briefing(request: Request):
    _require_auth(request)
    from backend.proactive.briefing import BriefingEngine

    pm = di_container.resolve(AIProviderManager) or AIProviderManager()
    engine = BriefingEngine(pm)
    data = await engine.generate_structured_briefing()
    return {"status": "ok", "briefing": data}


@router.get("/api/skydive/status")
async def get_skydive_status(request: Request):
    _require_auth(request)
    from backend.skydive.live_agent import skydive_live_session
    from backend.skydive.practical_runner import skydive_runner

    return {
        "status": "ok",
        "skydive": skydive_runner.get_status(),
        "live_session": skydive_live_session.get_state(),
    }


@router.post("/api/skydive/stop")
async def stop_skydive_execution(request: Request):
    _require_auth(request)
    from backend.skydive.live_agent import skydive_live_session
    from backend.skydive.practical_runner import skydive_runner

    live = skydive_live_session.stop_session("Stopped from HUD / API panic button")
    st = skydive_runner.stop_all("Stopped from HUD / API panic button")
    return {"status": "STOPPED", "skydive": st, "live_session": live}


@router.post("/api/skydive/session/start")
async def start_skydive_live_session(request: Request):
    _require_auth(request)
    from backend.skydive.live_agent import skydive_live_session

    live = await skydive_live_session.start_session()
    return {"status": "ok", "live_session": live}


@router.post("/api/skydive/session/stop")
async def stop_skydive_live_session(request: Request):
    _require_auth(request)
    from backend.skydive.live_agent import skydive_live_session

    live = skydive_live_session.stop_session("Skydive Live turned off by user.")
    return {"status": "stopped", "live_session": live}


@router.post("/api/skydive/execute")
async def execute_skydive_live_instruction(request: Request):
    _require_auth(request)
    from backend.skydive.live_agent import skydive_live_session

    body = await request.json()
    instruction = str(body.get("instruction") or body.get("command") or "").strip()
    approved = bool(body.get("approved", False))
    max_steps = int(body.get("max_steps") or 8)
    result = await skydive_live_session.run_instruction(
        instruction,
        max_steps=max_steps,
        approved=approved,
    )
    return result


@router.post("/api/skydive/observe")
async def observe_skydive_screen(request: Request):
    _require_auth(request)
    from backend.skydive.practical_runner import skydive_runner

    obs = await asyncio.to_thread(skydive_runner.observe_screen)
    return {"status": "ok" if obs.get("ok") else "error", "observation": obs}
