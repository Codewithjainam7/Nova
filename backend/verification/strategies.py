import os
import sys
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from backend.verification.schema import VerificationContext, VerificationReport, VerificationStatus
from backend.core.logger import app_logger


class VerificationStrategy(ABC):
    """Base class for verification strategies."""

    @property
    @abstractmethod
    def strategy_name(self) -> str:
        pass

    @abstractmethod
    async def execute(self, context: VerificationContext) -> VerificationReport:
        pass


class FilesystemVerification(VerificationStrategy):
    @property
    def strategy_name(self) -> str:
        return "FilesystemVerification"

    async def execute(self, context: VerificationContext) -> VerificationReport:
        expected_file = context.expected_state.get("file_exists")
        expected_absent = context.expected_state.get("file_not_exists")

        if expected_file:
            exists = os.path.exists(str(expected_file))
            if exists:
                return VerificationReport(
                    execution_id=context.execution_id,
                    task_id=context.task_id,
                    status=VerificationStatus.SUCCESS,
                    confidence=1.0,
                    evidence={"file_exists": str(expected_file), "verified": True},
                    verification_method=self.strategy_name,
                    retry_count=context.retry_count,
                )
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.FAILED,
                confidence=0.95,
                evidence={"file_exists": str(expected_file), "verified": False},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
                failure_reason=f"Expected file/folder not found: {expected_file}",
                recovery_suggestion="Retry filesystem operation",
            )

        if expected_absent:
            still_there = os.path.exists(str(expected_absent))
            if not still_there:
                return VerificationReport(
                    execution_id=context.execution_id,
                    task_id=context.task_id,
                    status=VerificationStatus.SUCCESS,
                    confidence=1.0,
                    evidence={"removed": str(expected_absent)},
                    verification_method=self.strategy_name,
                    retry_count=context.retry_count,
                )
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.FAILED,
                confidence=0.9,
                evidence={"still_exists": str(expected_absent)},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
                failure_reason=f"Expected removal failed; still present: {expected_absent}",
                recovery_suggestion="Retry delete operation",
            )

        return VerificationReport(
            execution_id=context.execution_id,
            task_id=context.task_id,
            status=VerificationStatus.SUCCESS,
            confidence=0.75,
            evidence={"note": "No filesystem path precondition specified"},
            verification_method=self.strategy_name,
            retry_count=context.retry_count,
        )


class WindowAndProcessVerification(VerificationStrategy):
    @property
    def strategy_name(self) -> str:
        return "WindowAndProcessVerification"

    @staticmethod
    def _get_active_window_title() -> str:
        if sys.platform != "win32":
            return ""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return ""
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(max(1, length + 1))
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value or ""
        except Exception:
            return ""

    async def execute(self, context: VerificationContext) -> VerificationReport:
        exp_win = (context.expected_state.get("window_title") or "").strip().lower()
        exp_proc = (context.expected_state.get("process_name") or "").strip().lower()

        if not exp_win and not exp_proc:
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.SUCCESS,
                confidence=0.75,
                evidence={"note": "No window/process assertion requested"},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
            )

        evidence: Dict[str, Any] = {}
        matched = False

        if exp_win:
            title = self._get_active_window_title()
            evidence["active_window"] = title
            if exp_win in title.lower():
                matched = True

        if exp_proc:
            try:
                import psutil
                procs = [p.info.get("name", "").lower() for p in psutil.process_iter(["name"])]
                hit = any(exp_proc in pname for pname in procs if pname)
                evidence["process_found"] = hit
                if hit:
                    matched = True
            except Exception as e:
                evidence["process_error"] = str(e)

        if matched:
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.SUCCESS,
                confidence=0.95,
                evidence=evidence,
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
            )

        return VerificationReport(
            execution_id=context.execution_id,
            task_id=context.task_id,
            status=VerificationStatus.FAILED,
            confidence=0.85,
            evidence=evidence,
            verification_method=self.strategy_name,
            retry_count=context.retry_count,
            failure_reason=f"Expected window/process '{exp_win or exp_proc}' not verified",
            recovery_suggestion="Retry launch or wait for window focus",
        )


class OCRVerification(VerificationStrategy):
    @property
    def strategy_name(self) -> str:
        return "OCRVerification"

    async def execute(self, context: VerificationContext) -> VerificationReport:
        expected_text = (context.expected_state.get("expected_ocr_text") or "").strip()
        if not expected_text:
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.SUCCESS,
                confidence=0.75,
                evidence={"note": "No OCR assertion requested"},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
            )

        try:
            from backend.vision.capture import ScreenCaptureManager
            from backend.vision.analysis import OCRManager
            img_bytes = ScreenCaptureManager().capture_full_screen()
            ocr_res = await OCRManager().extract(img_bytes)
            ocr_text = getattr(ocr_res, "full_text", str(ocr_res or "")) or ""
            ok = expected_text.lower() in ocr_text.lower()
            if ok:
                return VerificationReport(
                    execution_id=context.execution_id,
                    task_id=context.task_id,
                    status=VerificationStatus.SUCCESS,
                    confidence=0.92,
                    evidence={"matched_ocr": expected_text},
                    verification_method=self.strategy_name,
                    retry_count=context.retry_count,
                )
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.FAILED,
                confidence=0.85,
                evidence={"expected": expected_text, "sample": (ocr_text or "")[:160]},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
                failure_reason=f"Expected screen text '{expected_text}' not visible via OCR",
                recovery_suggestion="Retry UI action",
            )
        except Exception as e:
            app_logger.debug(f"[OCRVerification] Skipped/unavailable: {e}")
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.UNKNOWN,
                confidence=0.5,
                evidence={"error": str(e)},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
            )


class ResultVerification(VerificationStrategy):
    @property
    def strategy_name(self) -> str:
        return "ResultVerification"

    async def execute(self, context: VerificationContext) -> VerificationReport:
        out = context.output_data or {}
        if not out:
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.FAILED,
                confidence=0.9,
                evidence={"output": None},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
                failure_reason="Tool produced no output",
                recovery_suggestion="Retry execution",
            )

        out_str = str(out.get("output", "")).lower()
        if any(err in out_str for err in ("failed ", "cannot execute action", "could not locate", "blocked ")):
            return VerificationReport(
                execution_id=context.execution_id,
                task_id=context.task_id,
                status=VerificationStatus.FAILED,
                confidence=0.88,
                evidence={"output": out.get("output")},
                verification_method=self.strategy_name,
                retry_count=context.retry_count,
                failure_reason=str(out.get("output"))[:200],
                recovery_suggestion="Retry execution",
            )

        return VerificationReport(
            execution_id=context.execution_id,
            task_id=context.task_id,
            status=VerificationStatus.SUCCESS,
            confidence=0.88,
            evidence={"output": out.get("output")},
            verification_method=self.strategy_name,
            retry_count=context.retry_count,
        )
