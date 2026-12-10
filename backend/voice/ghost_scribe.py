"""
ADA Mark VII — Ghost Scribe (Opt-In RAM-Only System Audio Memory).
Maintains a rolling 60-second in-memory PCM ring buffer (NEVER written to disk)
with strict explicit user opt-in, visible HUD active indicator, and immediate wipe control.
"""

from __future__ import annotations

import io
import time
import wave
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, Optional

from backend.core.logger import app_logger


@dataclass
class AudioChunk:
    timestamp: float
    data: bytes
    duration_seconds: float


class GhostScribeBuffer:
    """
    Privacy-first rolling 60s RAM ring buffer for authorized audio summaries
    ("ADA, what did they just say?"). Off by default; zero disk persistence.
    """

    def __init__(self, max_seconds: float = 60.0, sample_rate: int = 16000, channels: int = 1):
        self.max_seconds = max_seconds
        self.sample_rate = sample_rate
        self.channels = channels
        self.active: bool = False  # Strictly opt-in; default OFF
        self._chunks: Deque[AudioChunk] = deque()

    def _prune(self, now: float):
        cutoff = now - self.max_seconds
        while self._chunks and self._chunks[0].timestamp < cutoff:
            self._chunks.popleft()

    def start(self) -> Dict[str, Any]:
        self.active = True
        app_logger.info("[GhostScribe] Opt-in RAM-only loopback ring buffer ARMED.")
        return self.status()

    def stop(self, clear_on_stop: bool = False) -> Dict[str, Any]:
        self.active = False
        if clear_on_stop:
            self.clear()
        app_logger.info("[GhostScribe] Ring buffer STOPPED.")
        return self.status()

    def clear(self) -> Dict[str, Any]:
        self._chunks.clear()
        return {"status": "CLEARED", **self.status()}

    def ingest_chunk(self, pcm_bytes: bytes, timestamp: Optional[float] = None) -> bool:
        if not self.active or not pcm_bytes:
            return False
        now = float(timestamp if timestamp is not None else time.time())
        bytes_per_sec = max(1, self.sample_rate * self.channels * 2)  # 16-bit PCM
        dur = len(pcm_bytes) / float(bytes_per_sec)
        self._chunks.append(AudioChunk(timestamp=now, data=bytes(pcm_bytes), duration_seconds=dur))
        self._prune(now)
        return True

    def total_buffered_seconds(self) -> float:
        return round(sum(c.duration_seconds for c in self._chunks), 2)

    def get_wav_bytes(self) -> bytes:
        if not self._chunks:
            return b""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(self.channels)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            for chunk in self._chunks:
                wf.writeframes(chunk.data)
        return buf.getvalue()

    def status(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "max_seconds": self.max_seconds,
            "buffered_seconds": self.total_buffered_seconds(),
            "chunk_count": len(self._chunks),
            "ram_only": True,
            "disk_persisted": False,
        }

    async def summarize_recent(
        self,
        provider_manager=None,
        transcriber_fn: Optional[Callable[[bytes], Any]] = None,
        transcript_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Transcribes the RAM-only WAV buffer and summarizes key points on explicit user request."""
        if not self.active and not self._chunks and not transcript_override:
            return {
                "status": "INACTIVE",
                "message": "Ghost Scribe is currently off and the RAM buffer is empty. Toggle Ghost Scribe on first to buffer recent audio.",
            }

        wav_bytes = self.get_wav_bytes()
        transcript = (transcript_override or "").strip()

        if not transcript and wav_bytes:
            if transcriber_fn:
                res = transcriber_fn(wav_bytes)
                transcript = await res if hasattr(res, "__await__") else str(res)
            else:
                try:
                    from backend.core.di import di_container
                    from backend.voice.core import VoiceEngine
                    ve = di_container.resolve(VoiceEngine)
                    if ve and getattr(ve, "manager", None) and getattr(ve.manager, "stt", None):
                        transcript = await ve.manager.stt.transcribe(wav_bytes)
                except Exception as e:
                    app_logger.debug(f"[GhostScribe] STT transcribe fallback notice: {e}")

        if not transcript:
            return {
                "status": "EMPTY",
                "message": "No spoken words detected in the 60-second RAM audio buffer yet.",
                "buffered_seconds": self.total_buffered_seconds(),
            }

        summary = transcript
        if provider_manager:
            try:
                from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role
                req = GenerationRequest(
                    messages=[Message(role=Role.USER, content=f"Summarize what was just said concisely in 2 sentences:\n{transcript}")],
                    cognitive_domain=CognitiveDomain.SOCIAL_SYNTHESIS,
                    temperature=0.4,
                    max_tokens=200,
                )
                resp = await provider_manager.generate(req)
                if resp and resp.content:
                    summary = resp.content.strip()
            except Exception:
                pass

        return {
            "status": "OK",
            "transcript": transcript,
            "summary": summary,
            "buffered_seconds": self.total_buffered_seconds(),
            "ram_only": True,
        }


ghost_scribe = GhostScribeBuffer()
