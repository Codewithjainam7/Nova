import asyncio
import base64
import ctypes
import datetime
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Dict, Any, Callable, Awaitable
from backend.core.logger import app_logger

try:
    import winsdk.windows.media.control as wmc
    import winsdk.windows.storage.streams as streams
    WINSDK_AVAILABLE = True
except ImportError:
    WINSDK_AVAILABLE = False
    app_logger.warning("[MediaController] winsdk not installed; media detection disabled.")

try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
except ImportError:
    PYAUTOGUI_AVAILABLE = False

try:
    from pycaw.pycaw import AudioUtilities
    PYCAW_AVAILABLE = True
except ImportError:
    PYCAW_AVAILABLE = False


def _run_in_mta_sync(coro_factory: Callable[[], Awaitable[Any]], timeout: float = 3.0) -> Any:
    """Executes WinRT GSMTC async operations inside an MTA COM apartment so Uvicorn never deadlocks."""
    if os.name == "nt":
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
        except Exception:
            pass

    async def _runner():
        return await asyncio.wait_for(coro_factory(), timeout=timeout)

    return asyncio.run(_runner())


def _select_active_session(manager):
    """Picks an actively playing session first, then current session, then any paused session with metadata."""
    sessions = list(manager.get_sessions() or [])
    for s in sessions:
        try:
            info = s.get_playback_info()
            if info and info.playback_status == 4:  # Playing
                return s
        except Exception:
            continue
    curr = manager.get_current_session()
    if curr:
        try:
            info = curr.get_playback_info()
            if info and info.playback_status in (4, 5):
                return curr
        except Exception:
            return curr
    for s in sessions:
        try:
            info = s.get_playback_info()
            if info and info.playback_status in (4, 5):
                return s
        except Exception:
            continue
    return curr or (sessions[0] if sessions else None)


class SystemMediaController:
    """
    Global Windows Media Transport Controller for ADA Dynamic Island.
    Extracts real-time now-playing song title, artist, album art thumbnail,
    duration, and playback status from Spotify, YouTube, Chrome, Edge, and media players.
    Supports playback control (toggle, next, prev, seek) and system master volume.
    """

    def __init__(self):
        self._cached_thumb: Optional[str] = None
        self._cached_track_key: Optional[str] = None
        self._last_media_info: Optional[Dict[str, Any]] = None
        self._gsmtc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gsmtc-mta")

    async def _run_gsmtc(self, coro_factory: Callable[[], Awaitable[Any]], timeout: float = 3.5) -> Any:
        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(
            loop.run_in_executor(self._gsmtc_executor, _run_in_mta_sync, coro_factory, timeout),
            timeout=timeout + 1.0,
        )

    async def _get_current_media_impl(self) -> Optional[Dict[str, Any]]:
        manager = await asyncio.wait_for(
            wmc.GlobalSystemMediaTransportControlsSessionManager.request_async(),
            timeout=1.5,
        )
        curr = _select_active_session(manager)
        if not curr:
            self._last_media_info = None
            return None

        info = curr.get_playback_info()
        status_num = info.playback_status if info else 0
        status_map = {4: "playing", 5: "paused", 3: "stopped", 2: "changing", 1: "opened", 0: "closed"}
        status = status_map.get(status_num, "idle")

        # We show active media if it's playing or paused
        if status not in ["playing", "paused"]:
            self._last_media_info = None
            return None

        props = await asyncio.wait_for(curr.try_get_media_properties_async(), timeout=1.5)
        if not props or not props.title:
            return None

        title = props.title.strip()
        artist = (props.artist or "").strip()
        album = (props.album_title or "").strip()
        track_key = f"{title}::{artist}"

        # Cached thumbnail extraction (bounded timeout so artwork never blocks playback controls)
        thumbnail_url = None
        if track_key == self._cached_track_key and self._cached_thumb:
            thumbnail_url = self._cached_thumb
        elif props.thumbnail:
            try:
                stream = await asyncio.wait_for(props.thumbnail.open_read_async(), timeout=1.5)
                if stream and stream.size > 0:
                    reader = streams.DataReader(stream)
                    await asyncio.wait_for(reader.load_async(stream.size), timeout=1.5)
                    buf = bytearray(stream.size)
                    reader.read_bytes(buf)
                    b64_str = base64.b64encode(buf).decode("ascii")
                    thumbnail_url = f"data:image/jpeg;base64,{b64_str}"
                    self._cached_thumb = thumbnail_url
                    self._cached_track_key = track_key
            except Exception as e:
                app_logger.debug(f"[MediaController] Thumbnail load notice: {e}")

        # Timeline properties (Real-time GSMTC calculation)
        pos = 0.0
        dur = 0.0
        try:
            tl = curr.get_timeline_properties()
            if tl:
                base_pos = tl.position.total_seconds() if tl.position else 0.0
                dur = tl.end_time.total_seconds() if tl.end_time else 0.0
                if status == "playing" and tl.last_updated_time:
                    now_utc = datetime.datetime.now(datetime.timezone.utc)
                    delta = (now_utc - tl.last_updated_time).total_seconds()
                    if 0 <= delta <= (dur if dur > 0 else 7200):
                        base_pos += delta
                pos = min(dur, base_pos) if dur > 0 else base_pos
        except Exception as e:
            app_logger.debug(f"[MediaController] Timeline calc notice: {e}")

        app_id = curr.source_app_user_model_id or ""
        clean_app = app_id.split("!")[0].split(".exe")[0].split("\\")[-1]
        if not clean_app:
            clean_app = "Media Player"

        data = {
            "title": title,
            "artist": artist if artist else "Unknown Artist",
            "album": album,
            "status": status,
            "app": clean_app,
            "position": round(pos, 1),
            "duration": round(dur, 1),
            "thumbnail": thumbnail_url
        }
        self._last_media_info = data
        return data

    async def get_current_media(self) -> Optional[Dict[str, Any]]:
        if not WINSDK_AVAILABLE:
            return None
        try:
            return await self._run_gsmtc(self._get_current_media_impl, timeout=3.5)
        except Exception as e:
            app_logger.debug(f"[MediaController] Query error: {e}")
            return self._last_media_info

    async def _toggle_play_pause_impl(self) -> bool:
        manager = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
        curr = _select_active_session(manager)
        if curr:
            return bool(await curr.try_toggle_play_pause_async())
        return False

    async def toggle_play_pause(self) -> bool:
        if WINSDK_AVAILABLE:
            try:
                if await self._run_gsmtc(self._toggle_play_pause_impl, timeout=2.5):
                    return True
            except Exception as e:
                app_logger.warning(f"[MediaController] WinRT toggle play/pause notice: {e}")

        if PYAUTOGUI_AVAILABLE:
            try:
                pyautogui.press("playpause")
                return True
            except Exception:
                pass
        return False

    async def _skip_next_impl(self) -> bool:
        manager = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
        curr = _select_active_session(manager)
        if curr:
            return bool(await curr.try_skip_next_async())
        return False

    async def skip_next(self) -> bool:
        if WINSDK_AVAILABLE:
            try:
                if await self._run_gsmtc(self._skip_next_impl, timeout=2.5):
                    return True
            except Exception as e:
                app_logger.warning(f"[MediaController] WinRT skip next notice: {e}")

        if PYAUTOGUI_AVAILABLE:
            try:
                pyautogui.press("nexttrack")
                return True
            except Exception:
                pass
        return False

    async def _skip_previous_impl(self) -> bool:
        manager = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
        curr = _select_active_session(manager)
        if curr:
            return bool(await curr.try_skip_previous_async())
        return False

    async def skip_previous(self) -> bool:
        if WINSDK_AVAILABLE:
            try:
                if await self._run_gsmtc(self._skip_previous_impl, timeout=2.5):
                    return True
            except Exception as e:
                app_logger.warning(f"[MediaController] WinRT skip previous notice: {e}")

        if PYAUTOGUI_AVAILABLE:
            try:
                pyautogui.press("prevtrack")
                return True
            except Exception:
                pass
        return False

    async def _seek_impl(self, position_seconds: float) -> bool:
        manager = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
        curr = _select_active_session(manager)
        if curr:
            # 100-nanosecond units (1 second = 10,000,000 hns)
            hns = int(max(0.0, position_seconds) * 10000000)
            return bool(await curr.try_change_playback_position_async(hns))
        return False

    async def seek(self, position_seconds: float) -> bool:
        if WINSDK_AVAILABLE:
            try:
                return bool(await self._run_gsmtc(lambda: self._seek_impl(position_seconds), timeout=2.5))
            except Exception as e:
                app_logger.warning(f"[MediaController] Seek notice: {e}")
        return False

    def get_system_volume(self) -> int:
        if PYCAW_AVAILABLE:
            try:
                speaker = AudioUtilities.GetSpeakers()
                return int(round(speaker.volume_percent))
            except Exception as e:
                app_logger.debug(f"[MediaController] Get volume notice: {e}")
        return 75

    def set_system_volume(self, percent: float) -> bool:
        if PYCAW_AVAILABLE:
            try:
                speaker = AudioUtilities.GetSpeakers()
                val = max(0.0, min(100.0, float(percent)))
                speaker.volume_percent = val
                return True
            except Exception as e:
                app_logger.warning(f"[MediaController] Set volume notice: {e}")
        return False

system_media_controller = SystemMediaController()
