"""API endpoints for safe, reversible Windows 11 taskbar customization and Modern Floating Dock."""

from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.core.auth import remote_auth
from backend.desktop.taskbar_customizer import modern_dock, taskbar_customizer

router = APIRouter(tags=["taskbar", "dock"])


def _require_auth(request: Request) -> None:
    if not remote_auth.is_request_authenticated(request, require_for_testclient=True):
        raise HTTPException(
            status_code=401,
            detail="Authentication required for Taskbar controls.",
        )


class ApplyPresetPayload(BaseModel):
    preset_id: str


class TogglePayload(BaseModel):
    key: str
    value: int


class DockConfigPayload(BaseModel):
    enabled: Optional[bool] = None
    theme_id: Optional[str] = None
    hide_native_taskbar: Optional[bool] = None
    show_notifications: Optional[bool] = None
    bottom_offset: Optional[int] = None
    scale: Optional[float] = None


class DockActionPayload(BaseModel):
    action: str
    target: str = ""


@router.get("/api/taskbar")
async def get_taskbar_status(request: Request):
    _require_auth(request)
    return taskbar_customizer.get_status()


@router.post("/api/taskbar/apply")
async def apply_taskbar_preset(payload: ApplyPresetPayload, request: Request):
    _require_auth(request)
    try:
        return taskbar_customizer.apply_preset(payload.preset_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to apply preset: {e}")


@router.post("/api/taskbar/toggle")
async def set_taskbar_toggle(payload: TogglePayload, request: Request):
    _require_auth(request)
    try:
        return taskbar_customizer.set_toggle(payload.key, payload.value)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update toggle: {e}")


@router.post("/api/taskbar/restore")
async def restore_taskbar(request: Request):
    _require_auth(request)
    try:
        return taskbar_customizer.restore_original()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to restore taskbar: {e}")


@router.get("/api/dock/state")
async def get_dock_state(request: Request):
    _require_auth(request)
    return modern_dock.get_state()


@router.post("/api/dock/config")
async def update_dock_config(payload: DockConfigPayload, request: Request):
    _require_auth(request)
    try:
        state = modern_dock.update_config(
            enabled=payload.enabled,
            theme_id=payload.theme_id,
            hide_native_taskbar=payload.hide_native_taskbar,
            show_notifications=payload.show_notifications,
            bottom_offset=payload.bottom_offset,
            scale=payload.scale,
        )
        return {"ok": True, "message": "Floating dock updated.", "state": state}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update dock: {e}")


@router.post("/api/dock/action")
async def run_dock_action(payload: DockActionPayload, request: Request):
    _require_auth(request)
    try:
        return modern_dock.perform_action(payload.action, payload.target)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Dock action failed: {e}")


@router.post("/api/dock/restore-native")
async def restore_native_taskbar(request: Request):
    _require_auth(request)
    return modern_dock.restore_native_taskbar()
