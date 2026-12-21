"""Change-gated screen capture ring adapted from Freefall (MIT) for Windows."""

from __future__ import annotations

import io
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from PIL import Image, ImageChops, ImageStat

THUMB_SIZE: Tuple[int, int] = (96, 60)


def fit_size(width: int, height: int, max_edge: int) -> Tuple[int, int]:
    """Scale dimensions proportionally so the long edge <= max_edge without upscaling."""
    long_edge = max(width, height)
    if long_edge <= max_edge or max_edge <= 0:
        return width, height
    scale = max_edge / float(long_edge)
    return max(1, round(width * scale)), max(1, round(height * scale))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def make_thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB_SIZE, Image.Resampling.BILINEAR)


def diff_score(prev_thumb: Optional[Image.Image], cur_thumb: Image.Image) -> float:
    """Mean absolute pixel delta (0..255) between two grayscale thumbnails."""
    if prev_thumb is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(prev_thumb, cur_thumb)).mean[0])


class ChangeGate:
    """Retains a frame only when pixels changed >= threshold or heartbeat_s elapsed."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = float(threshold)
        self.heartbeat_s = float(heartbeat_s)
        self.last_thumb: Optional[Image.Image] = None
        self.last_kept_t: Optional[float] = None

    def check(self, img: Image.Image, t: Optional[float] = None) -> Tuple[bool, bool, float]:
        now = time.monotonic() if t is None else float(t)
        thumb = make_thumbnail(img)
        score = diff_score(self.last_thumb, thumb)
        changed = score >= self.threshold
        heartbeat = self.last_kept_t is None or (now - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if keep:
            self.last_thumb = thumb
            self.last_kept_t = now
        return keep, changed, round(score, 3)


@dataclass
class ScreenFrame:
    """Timestamped captured frame stored in FrameRing."""

    seq: int
    t: float
    width: int
    height: int
    changed: bool
    diff_score: float
    jpeg_bytes: bytes
    window_title: str = ""
    process_name: str = ""
    active_pid: Optional[int] = None
    meta: Dict[str, Any] = field(default_factory=dict)


class FrameRing:
    """Thread-safe bounded ring buffer of timestamped screen frames."""

    def __init__(self, size: int = 8):
        self._frames: Deque[ScreenFrame] = deque(maxlen=max(1, size))
        self._lock = threading.Lock()
        self._seq = 0
        self.changes = 0
        self.last_changed_t: Optional[float] = None

    def push(self, frame: ScreenFrame) -> ScreenFrame:
        with self._lock:
            self._seq += 1
            frame.seq = self._seq
            self._frames.append(frame)
            if frame.changed:
                self.changes += 1
                self.last_changed_t = frame.t
        return frame

    def newest(self) -> Optional[ScreenFrame]:
        with self._lock:
            return self._frames[-1] if self._frames else None

    def snapshot_stats(self) -> Dict[str, Any]:
        with self._lock:
            latest = self._frames[-1] if self._frames else None
            return {
                "buffered": len(self._frames),
                "seq": self._seq,
                "changes": self.changes,
                "last_changed_t": self.last_changed_t,
                "latest_window": latest.window_title if latest else "",
                "latest_process": latest.process_name if latest else "",
                "latest_size": (latest.width, latest.height) if latest else (0, 0),
                "latest_bytes": len(latest.jpeg_bytes) if latest else 0,
            }


def _foreground_window_info() -> Tuple[str, str, Optional[int]]:
    try:
        import win32gui
        import win32process
        import psutil

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return "", "", None
        title = win32gui.GetWindowText(hwnd) or ""
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        proc_name = ""
        if pid:
            try:
                proc_name = psutil.Process(pid).name()
            except Exception:
                pass
        return title, proc_name, int(pid) if pid else None
    except Exception:
        return "", "", None


def _grab_display_pil(monitor_index: int = 1) -> Image.Image:
    try:
        import mss

        with mss.mss() as sct:
            monitors = sct.monitors
            idx = monitor_index if 0 <= monitor_index < len(monitors) else 1
            if idx >= len(monitors):
                idx = 0
            shot = sct.grab(monitors[idx])
            raw = getattr(shot, "raw", None) or shot.bgra
            return Image.frombytes("RGB", shot.size, raw, "raw", "BGRX")
    except Exception:
        from PIL import ImageGrab

        return ImageGrab.grab(all_screens=False).convert("RGB")


class SkydiveCapturer:
    """Fast background/on-demand screen capturer writing changed frames to FrameRing."""

    def __init__(
        self,
        ring: Optional[FrameRing] = None,
        gate: Optional[ChangeGate] = None,
        *,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        grab_fn: Optional[Callable[[], Image.Image]] = None,
        window_info_fn: Optional[Callable[[], Tuple[str, str, Optional[int]]]] = None,
    ):
        self.ring = ring or FrameRing()
        self.gate = gate or ChangeGate()
        self.fps = max(0.5, float(fps))
        self.max_edge = int(max_edge)
        self.jpeg_quality = int(jpeg_quality)
        self._grab_fn = grab_fn or _grab_display_pil
        self._window_info_fn = window_info_fn or _foreground_window_info
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.stats: Dict[str, Any] = {
            "grabs": 0,
            "kept": 0,
            "skipped_unchanged": 0,
            "errors": 0,
            "grab_ms": 0.0,
            "encode_ms": 0.0,
            "running": False,
        }

    def capture_once(self, force: bool = False) -> Optional[ScreenFrame]:
        t0 = time.monotonic()
        try:
            raw_img = self._grab_fn()
        except Exception:
            self.stats["errors"] += 1
            raise
        t1 = time.monotonic()
        self.stats["grabs"] += 1
        self.stats["grab_ms"] = round((t1 - t0) * 1000.0, 2)

        scaled = downscale(raw_img, self.max_edge)
        keep, changed, score = self.gate.check(scaled, t1)
        if not keep and not force:
            self.stats["skipped_unchanged"] += 1
            newest = self.ring.newest()
            if newest is not None:
                newest.meta["verified_t"] = t1
            return None

        e0 = time.monotonic()
        jpeg = encode_jpeg(scaled, quality=self.jpeg_quality)
        self.stats["encode_ms"] = round((time.monotonic() - e0) * 1000.0, 2)
        self.stats["kept"] += 1

        title, proc_name, pid = self._window_info_fn()
        frame = ScreenFrame(
            seq=0,
            t=t1,
            width=scaled.width,
            height=scaled.height,
            changed=changed,
            diff_score=score,
            jpeg_bytes=jpeg,
            window_title=title,
            process_name=proc_name,
            active_pid=pid,
        )
        return self.ring.push(frame)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.stats["running"] = True
        self._thread = threading.Thread(target=self._run_loop, name="skydive-capturer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.stats["running"] = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _run_loop(self) -> None:
        interval = 1.0 / self.fps
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.capture_once()
            except Exception:
                pass
            remaining = interval - (time.monotonic() - started)
            if remaining > 0:
                self._stop.wait(remaining)
