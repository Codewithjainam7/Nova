"""
ADA Mark VII — Stateful Closed-Loop Workflow Engine.
Manages multi-step execution state machine with disk checkpoints,
verification/retry handling, safe cancellation, failure resume, and LIFO rollback.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from backend.core.logger import app_logger
from backend.kernel.undo_manager import UndoManager, undo_manager


class WorkflowState(str, Enum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    VALIDATING = "VALIDATING"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    WAITING = "WAITING"
    RETRYING = "RETRYING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class WorkflowPauseException(Exception):
    """Raised when a workflow step requires user approval/input before continuing."""


@dataclass
class WorkflowStep:
    step_id: str
    description: str
    required_tools: List[str] = field(default_factory=list)
    action_metadata: Dict[str, Any] = field(default_factory=dict)
    dependencies: List[str] = field(default_factory=list)
    preconditions: Dict[str, Any] = field(default_factory=dict)
    expected_state: Dict[str, Any] = field(default_factory=dict)
    timeout_seconds: float = 60.0
    max_retries: int = 2
    retries_left: int = 2
    state: str = WorkflowState.CREATED.value
    output: str = ""
    error: str = ""
    undo_data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class WorkflowInstance:
    workflow_id: str
    query: str
    conversation_id: str = "default"
    state: str = WorkflowState.CREATED.value
    current_step_index: int = 0
    steps: List[WorkflowStep] = field(default_factory=list)
    completed_steps: List[str] = field(default_factory=list)
    cancel_requested: bool = False
    pause_reason: str = ""
    error: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "query": self.query,
            "conversation_id": self.conversation_id,
            "state": self.state,
            "current_step_index": self.current_step_index,
            "steps": [asdict(s) for s in self.steps],
            "completed_steps": list(self.completed_steps),
            "cancel_requested": self.cancel_requested,
            "pause_reason": self.pause_reason,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowInstance":
        steps = [WorkflowStep(**s) for s in (data.get("steps") or [])]
        return cls(
            workflow_id=data["workflow_id"],
            query=data.get("query", ""),
            conversation_id=data.get("conversation_id", "default"),
            state=data.get("state", WorkflowState.CREATED.value),
            current_step_index=int(data.get("current_step_index", 0)),
            steps=steps,
            completed_steps=list(data.get("completed_steps") or []),
            cancel_requested=bool(data.get("cancel_requested", False)),
            pause_reason=data.get("pause_reason", ""),
            error=data.get("error", ""),
            created_at=data.get("created_at", datetime.now().isoformat()),
            updated_at=data.get("updated_at", datetime.now().isoformat()),
        )


DEFAULT_CHECKPOINTS_DIR = Path.home() / ".ada" / "workflows"


class WorkflowEngine:
    """
    Persistent workflow state machine orchestrating:
    CREATED -> PLANNING -> VALIDATING -> RUNNING -> VERIFYING -> (RETRYING/FAILED/PAUSED/CANCELLED/COMPLETED)
    """

    def __init__(
        self,
        checkpoints_dir: Optional[str | Path] = None,
        undo_mgr: Optional[UndoManager] = None,
    ):
        self.checkpoints_dir = Path(checkpoints_dir) if checkpoints_dir else DEFAULT_CHECKPOINTS_DIR
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        self.undo_mgr = undo_mgr or undo_manager

    def _checkpoint_path(self, workflow_id: str) -> Path:
        safe_id = "".join(c for c in workflow_id if c.isalnum() or c in ("-", "_"))
        return self.checkpoints_dir / f"{safe_id}.json"

    def save_checkpoint(self, wf: WorkflowInstance) -> Path:
        wf.updated_at = datetime.now().isoformat()
        path = self._checkpoint_path(wf.workflow_id)
        tmp = path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(wf.to_dict(), fh, indent=2)
        os.replace(tmp, path)
        return path

    def load_workflow(self, workflow_id: str) -> Optional[WorkflowInstance]:
        path = self._checkpoint_path(workflow_id)
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return WorkflowInstance.from_dict(json.load(fh))

    def list_workflows(self, limit: int = 20) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        if not self.checkpoints_dir.exists():
            return items
        files = sorted(self.checkpoints_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for fp in files[:limit]:
            try:
                with open(fp, "r", encoding="utf-8") as fh:
                    items.append(json.load(fh))
            except Exception:
                continue
        return items

    def get_latest_resumable(self, conversation_id: Optional[str] = None) -> Optional[WorkflowInstance]:
        for item in self.list_workflows(limit=15):
            if conversation_id and item.get("conversation_id") not in (conversation_id, "default"):
                continue
            if item.get("state") in (WorkflowState.FAILED.value, WorkflowState.PAUSED.value, WorkflowState.CANCELLED.value):
                return WorkflowInstance.from_dict(item)
        return None

    def create_workflow(
        self,
        query: str,
        tasks: List[Any],
        conversation_id: str = "default",
        workflow_id: Optional[str] = None,
    ) -> WorkflowInstance:
        wf_id = workflow_id or f"wf_{uuid.uuid4().hex[:10]}"
        steps: List[WorkflowStep] = []
        for idx, t in enumerate(tasks):
            if isinstance(t, WorkflowStep):
                steps.append(t)
            elif isinstance(t, dict):
                meta = dict(t.get("action_metadata") or {})
                steps.append(
                    WorkflowStep(
                        step_id=str(t.get("step_id") or t.get("task_id") or f"step_{idx+1}"),
                        description=str(t.get("description") or f"Step {idx+1}"),
                        required_tools=list(t.get("required_tools") or []),
                        action_metadata=meta,
                        dependencies=list(t.get("dependencies") or []),
                        preconditions=dict(t.get("preconditions") or {}),
                        expected_state=dict(t.get("expected_state") or {}),
                        timeout_seconds=float(t.get("timeout_seconds", 60.0)),
                        max_retries=int(t.get("max_retries", 2)),
                        retries_left=int(t.get("max_retries", 2)),
                    )
                )
            else:
                meta = dict(getattr(t, "action_metadata", {}) or {})
                expected = {}
                if meta.get("created_file_path"):
                    expected["file_exists"] = meta["created_file_path"]
                if meta.get("expected_window_title"):
                    expected["window_title"] = meta["expected_window_title"]
                if meta.get("expected_ocr_text"):
                    expected["expected_ocr_text"] = meta["expected_ocr_text"]
                steps.append(
                    WorkflowStep(
                        step_id=str(getattr(t, "task_id", f"step_{idx+1}")),
                        description=str(getattr(t, "description", f"Step {idx+1}")),
                        required_tools=list(getattr(t, "required_tools", []) or []),
                        action_metadata=meta,
                        dependencies=list(getattr(t, "dependencies", []) or []),
                        expected_state=expected,
                    )
                )

        wf = WorkflowInstance(
            workflow_id=wf_id,
            query=query,
            conversation_id=conversation_id,
            state=WorkflowState.CREATED.value,
            steps=steps,
        )
        self.save_checkpoint(wf)
        return wf

    def request_cancel(self, workflow_id: Optional[str] = None) -> Optional[WorkflowInstance]:
        if workflow_id is None:
            wfs = self.list_workflows(limit=5)
            for item in wfs:
                if item.get("state") in (
                    WorkflowState.RUNNING.value,
                    WorkflowState.VERIFYING.value,
                    WorkflowState.RETRYING.value,
                    WorkflowState.PAUSED.value,
                    WorkflowState.WAITING.value,
                ):
                    workflow_id = item.get("workflow_id")
                    break
        if not workflow_id:
            return None
        wf = self.load_workflow(workflow_id)
        if not wf:
            return None
        wf.cancel_requested = True
        if wf.state in (WorkflowState.CREATED.value, WorkflowState.PAUSED.value, WorkflowState.WAITING.value):
            wf.state = WorkflowState.CANCELLED.value
        self.save_checkpoint(wf)
        return wf

    def rollback_steps(self, count: int = 1, workflow_id: Optional[str] = None) -> Dict[str, Any]:
        """Rolls back up to `count` executed steps via UndoManager (and updates workflow state if given)."""
        res = self.undo_mgr.undo_steps(count=count)
        if workflow_id:
            wf = self.load_workflow(workflow_id)
            if wf:
                wf.error = f"Rolled back {res.get('count', 0)} step(s)"
                self.save_checkpoint(wf)
        return res

    async def _broadcast_state(self, wf: WorkflowInstance):
        try:
            from backend.main import events_ws_manager
            payload = {
                "type": "WORKFLOW_STATE_CHANGED",
                "payload": {
                    "workflow_id": wf.workflow_id,
                    "state": wf.state,
                    "current_step_index": wf.current_step_index,
                    "total_steps": len(wf.steps),
                    "completed_count": len(wf.completed_steps),
                    "error": wf.error,
                },
            }
            await events_ws_manager.broadcast(json.dumps(payload))
        except Exception:
            pass

    async def run_workflow(
        self,
        workflow_id: str,
        step_executor: Callable[[WorkflowStep, WorkflowInstance], Awaitable[Dict[str, Any] | bool]],
        verifier: Optional[Callable[[WorkflowStep, WorkflowInstance], Awaitable[Dict[str, Any] | bool]]] = None,
        resume: bool = False,
    ) -> WorkflowInstance:
        wf = self.load_workflow(workflow_id)
        if not wf:
            raise FileNotFoundError(f"Workflow checkpoint '{workflow_id}' not found.")

        if resume:
            wf.cancel_requested = False
            wf.error = ""
            wf.pause_reason = ""

        wf.state = WorkflowState.VALIDATING.value
        self.save_checkpoint(wf)
        await self._broadcast_state(wf)

        for idx, step in enumerate(wf.steps):
            wf.current_step_index = idx

            # Skip previously completed steps cleanly on resume
            if resume and (step.step_id in wf.completed_steps or step.state == WorkflowState.COMPLETED.value):
                continue

            # Check external cancel checkpoint
            latest_disk = self.load_workflow(workflow_id)
            if latest_disk and latest_disk.cancel_requested:
                wf.cancel_requested = True
            if wf.cancel_requested:
                wf.state = WorkflowState.CANCELLED.value
                wf.error = "Workflow stopped at checkpoint by user."
                self.save_checkpoint(wf)
                await self._broadcast_state(wf)
                return wf

            # Verify dependencies completed
            unmet = [d for d in step.dependencies if d not in wf.completed_steps]
            if unmet:
                wf.state = WorkflowState.FAILED.value
                step.state = WorkflowState.FAILED.value
                step.error = f"Unmet dependencies: {unmet}"
                wf.error = step.error
                self.save_checkpoint(wf)
                await self._broadcast_state(wf)
                return wf

            attempts = max(1, step.max_retries + 1)
            step_ok = False
            for attempt in range(attempts):
                latest_disk = self.load_workflow(workflow_id)
                if latest_disk and latest_disk.cancel_requested:
                    wf.cancel_requested = True
                    wf.state = WorkflowState.CANCELLED.value
                    self.save_checkpoint(wf)
                    await self._broadcast_state(wf)
                    return wf

                wf.state = WorkflowState.RUNNING.value if attempt == 0 else WorkflowState.RETRYING.value
                step.state = wf.state
                step.retries_left = max(0, attempts - attempt - 1)
                self.save_checkpoint(wf)
                await self._broadcast_state(wf)

                try:
                    exec_res = await asyncio.wait_for(
                        step_executor(step, wf),
                        timeout=step.timeout_seconds,
                    )
                    if isinstance(exec_res, dict):
                        ok = bool(exec_res.get("success", True))
                        step.output = str(exec_res.get("output", step.output or "completed"))
                        if exec_res.get("undo_data"):
                            step.undo_data = dict(exec_res["undo_data"])
                        if not ok:
                            raise RuntimeError(exec_res.get("error") or step.output or "Step returned failure")
                    elif not exec_res:
                        raise RuntimeError(f"Step '{step.description}' returned False")

                    # Verification stage
                    wf.state = WorkflowState.VERIFYING.value
                    step.state = WorkflowState.VERIFYING.value
                    self.save_checkpoint(wf)

                    if verifier:
                        v_res = await verifier(step, wf)
                        v_ok = v_res.get("verified", True) if isinstance(v_res, dict) else bool(v_res)
                        if not v_ok:
                            reason = v_res.get("reason", "Post-action verification failed") if isinstance(v_res, dict) else "Verification failed"
                            raise RuntimeError(reason)

                    step.state = WorkflowState.COMPLETED.value
                    step.error = ""
                    if step.step_id not in wf.completed_steps:
                        wf.completed_steps.append(step.step_id)
                    self.save_checkpoint(wf)
                    step_ok = True
                    break

                except WorkflowPauseException as pause_exc:
                    wf.state = WorkflowState.PAUSED.value
                    step.state = WorkflowState.PAUSED.value
                    wf.pause_reason = str(pause_exc)
                    self.save_checkpoint(wf)
                    await self._broadcast_state(wf)
                    return wf

                except Exception as exc:
                    step.error = str(exc)
                    app_logger.warning(
                        f"[WorkflowEngine] {workflow_id} step={step.step_id} attempt {attempt+1}/{attempts} failed: {exc}"
                    )
                    self.save_checkpoint(wf)
                    if attempt + 1 < attempts:
                        await asyncio.sleep(min(0.25 * (2 ** attempt), 1.5))

            if not step_ok:
                wf.state = WorkflowState.FAILED.value
                step.state = WorkflowState.FAILED.value
                wf.error = f"Step '{step.description}' failed: {step.error}"
                self.save_checkpoint(wf)
                await self._broadcast_state(wf)
                return wf

        wf.state = WorkflowState.COMPLETED.value
        wf.current_step_index = len(wf.steps)
        self.save_checkpoint(wf)
        await self._broadcast_state(wf)
        return wf


workflow_engine = WorkflowEngine()
