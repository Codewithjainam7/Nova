"""Two-way WebRTC + WebSocket voice streaming session reusing NOVA STT/TTS/ADA persona."""

from __future__ import annotations

import asyncio
import base64
import fractions
import io
import time
from collections import deque
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional

import numpy as np

from backend.agents.personas import ADA_PERSONA
from backend.core.logger import app_logger

try:
    import av
except ImportError:
    av = None

try:
    from aiortc import (
        MediaStreamTrack,
        RTCIceCandidate,
        RTCPeerConnection,
        RTCSessionDescription,
        RTCConfiguration,
        RTCIceServer,
    )
    HAS_AIORTC = True
except ImportError:
    HAS_AIORTC = False
    MediaStreamTrack = object  # type: ignore


DEFAULT_ICE_SERVERS = [
    {"urls": ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"]},
    {"urls": ["stun:stun.cloudflare.com:3478"]},
]


def decode_audio_to_pcm16_16k(audio_bytes: bytes) -> bytes:
    """Normalizes compressed or WAV/WebM audio into mono 16kHz signed-16 PCM; passes raw PCM through."""
    if not audio_bytes:
        return b""
    if av is None:
        return audio_bytes
    # Raw PCM heuristic: not starting with common container magics (RIFF, OggS, fLaC, ID3, 0x1a 0x45 WebM, MP3 frame)
    head = audio_bytes[:4]
    is_container = (
        head in (b"RIFF", b"OggS", b"fLaC")
        or head[:3] == b"ID3"
        or audio_bytes[:4] == b"\x1a\x45\xdf\xa3"
        or (len(audio_bytes) > 2 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0)
    )
    if not is_container:
        return audio_bytes

    try:
        container = av.open(io.BytesIO(audio_bytes))
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return audio_bytes
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        chunks: List[bytes] = []
        for frame in container.decode(stream):
            for rf in resampler.resample(frame):
                arr = rf.to_ndarray()
                chunks.append(arr.astype(np.int16).tobytes())
        return b"".join(chunks) or audio_bytes
    except Exception:
        return audio_bytes


def decode_audio_to_pcm16_48k_frames(audio_bytes: bytes, samples_per_frame: int = 960) -> List[bytes]:
    """Converts MP3/WAV/PCM output bytes into 20ms mono 48kHz PCM16 frame buffers for WebRTC outbound track."""
    if not audio_bytes or av is None:
        return []
    raw_chunks: List[bytes] = []
    head = audio_bytes[:4]
    is_container = (
        head in (b"RIFF", b"OggS", b"fLaC")
        or head[:3] == b"ID3"
        or (len(audio_bytes) > 2 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0)
    )
    if is_container:
        try:
            container = av.open(io.BytesIO(audio_bytes))
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is not None:
                resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
                for frame in container.decode(stream):
                    for rf in resampler.resample(frame):
                        raw_chunks.append(rf.to_ndarray().astype(np.int16).tobytes())
        except Exception as e:
            app_logger.debug(f"[VoiceStream] Audio frame decode notice: {e}")
    else:
        raw_chunks.append(audio_bytes)

    joined = b"".join(raw_chunks)
    frame_bytes = samples_per_frame * 2
    out: List[bytes] = []
    for i in range(0, len(joined), frame_bytes):
        sl = joined[i : i + frame_bytes]
        if len(sl) < frame_bytes:
            sl = sl + b"\x00" * (frame_bytes - len(sl))
        out.append(sl)
    return out


class WebRTCAudioTrack(MediaStreamTrack):
    """Outbound aiortc AudioStreamTrack streaming ADA TTS frames (or silence when idle)."""

    kind = "audio"

    def __init__(self):
        if HAS_AIORTC:
            super().__init__()
        self._sample_rate = 48000
        self._samples = 960  # 20ms at 48kHz
        self._pts = 0
        self._start: Optional[float] = None
        self._queue: Deque[bytes] = deque(maxlen=2500)
        self._silence = b"\x00" * (self._samples * 2)

    def enqueue_audio(self, audio_bytes: bytes) -> int:
        frames = decode_audio_to_pcm16_48k_frames(audio_bytes, samples_per_frame=self._samples)
        for fr in frames:
            self._queue.append(fr)
        return len(frames)

    def clear_queue(self) -> None:
        self._queue.clear()

    async def recv(self):
        if self._start is None:
            self._start = time.time()
        pts = self._pts
        self._pts += self._samples
        target = self._start + (pts / self._sample_rate)
        delay = target - time.time()
        if delay > 0:
            await asyncio.sleep(min(delay, 0.05))

        buf = self._queue.popleft() if self._queue else self._silence
        arr = np.frombuffer(buf, dtype=np.int16).reshape(1, self._samples)
        frame = av.AudioFrame.from_ndarray(arr, format="s16", layout="mono")
        frame.sample_rate = self._sample_rate
        frame.pts = pts
        frame.time_base = fractions.Fraction(1, self._sample_rate)
        return frame


class WebRTCPeerAdapter:
    """Manages an optional aiortc RTCPeerConnection with STUN config and bidirectional audio."""

    def __init__(
        self,
        ice_servers: Optional[List[Dict[str, Any]]] = None,
        on_inbound_pcm: Optional[Callable[[bytes], Any]] = None,
    ):
        self.ice_servers = ice_servers or list(DEFAULT_ICE_SERVERS)
        self.on_inbound_pcm = on_inbound_pcm
        self.pc = None
        self.outbound_track = WebRTCAudioTrack()
        self._inbound_tasks: List[asyncio.Task] = []
        self.connected = False

    @property
    def available(self) -> bool:
        return HAS_AIORTC

    async def accept_offer(self, sdp: str, sdp_type: str = "offer") -> Dict[str, Any]:
        if not HAS_AIORTC:
            raise RuntimeError("aiortc package is not installed; use WebSocket duplex audio transport.")

        if self.pc is not None:
            await self.close()

        rtc_servers = [RTCIceServer(urls=s["urls"]) for s in self.ice_servers]
        self.pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=rtc_servers))
        self.pc.addTrack(self.outbound_track)

        @self.pc.on("connectionstatechange")
        async def on_state_change():
            if self.pc:
                self.connected = self.pc.connectionState in ("connected", "completed")
                app_logger.debug(f"[WebRTC] Connection state -> {self.pc.connectionState}")

        @self.pc.on("track")
        def on_track(track):
            if track.kind == "audio":
                t = asyncio.create_task(self._consume_inbound_track(track))
                self._inbound_tasks.append(t)

        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=sdp_type))
        answer = await self.pc.createAnswer()
        await self.pc.setLocalDescription(answer)
        local = self.pc.localDescription
        return {
            "sdp": local.sdp,
            "type": local.type,
            "ice_servers": self.ice_servers,
            "connection_state": self.pc.connectionState,
        }

    async def add_ice_candidate(self, candidate: Dict[str, Any]) -> bool:
        if not HAS_AIORTC or self.pc is None:
            return False
        cand_str = str(candidate.get("candidate", "")).strip()
        if not cand_str:
            await self.pc.addIceCandidate(None)
            return True
        ice_obj = RTCIceCandidate(
            component=int(candidate.get("component", 1)),
            foundation=str(candidate.get("foundation", "1")),
            ip=str(candidate.get("ip", "127.0.0.1")),
            port=int(candidate.get("port", 9)),
            priority=int(candidate.get("priority", 1)),
            protocol=str(candidate.get("protocol", "udp")),
            type=str(candidate.get("type", "host")),
            sdpMid=candidate.get("sdpMid"),
            sdpMLineIndex=candidate.get("sdpMLineIndex"),
        )
        await self.pc.addIceCandidate(ice_obj)
        return True

    async def _consume_inbound_track(self, track) -> None:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000) if av else None
        try:
            while True:
                frame = await track.recv()
                if resampler is None:
                    continue
                for rf in resampler.resample(frame):
                    pcm = rf.to_ndarray().astype(np.int16).tobytes()
                    if pcm and self.on_inbound_pcm:
                        res = self.on_inbound_pcm(pcm)
                        if asyncio.iscoroutine(res):
                            await res
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def close(self) -> None:
        for t in self._inbound_tasks:
            if not t.done():
                t.cancel()
        self._inbound_tasks.clear()
        self.outbound_track.clear_queue()
        if self.pc is not None:
            try:
                await self.pc.close()
            except Exception:
                pass
            self.pc = None
        self.connected = False


class VoiceCallSession:
    """
    Authenticated two-way voice conversation session binding incoming call audio -> NOVA STT ->
    ADA response generation -> NOVA TTS audio response, with mute and barge-in interrupt support.
    """

    def __init__(
        self,
        call_id: str,
        reason: str,
        summary: str = "",
        stt_fn: Optional[Callable[[bytes], Awaitable[str]]] = None,
        reply_fn: Optional[Callable[[str, List[Dict[str, str]]], Awaitable[str]]] = None,
        tts_fn: Optional[Callable[[str], Awaitable[bytes]]] = None,
        ice_servers: Optional[List[Dict[str, Any]]] = None,
    ):
        self.call_id = call_id
        self.reason = reason
        self.summary = summary
        self.muted = False
        self.ended = False
        self.interrupted_count = 0
        self._utterance_epoch = 0
        self._audio_buffer = bytearray()
        self._transcript: List[Dict[str, str]] = []
        self._stt_fn = stt_fn or self._default_stt
        self._reply_fn = reply_fn or self._default_reply
        self._tts_fn = tts_fn or self._default_tts
        self._active_task: Optional[asyncio.Task] = None
        self.webrtc = WebRTCPeerAdapter(
            ice_servers=ice_servers,
            on_inbound_pcm=self.append_audio_chunk,
        )

    @property
    def transcript(self) -> List[Dict[str, str]]:
        return list(self._transcript)

    def set_muted(self, muted: bool) -> bool:
        self.muted = bool(muted)
        if self.muted:
            self._audio_buffer.clear()
        return self.muted

    def interrupt(self) -> int:
        """Cancels any ongoing ADA reply/TTS stream immediately so caller speech takes precedence."""
        self._utterance_epoch += 1
        self.interrupted_count += 1
        self.webrtc.outbound_track.clear_queue()
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        return self._utterance_epoch

    def append_audio_chunk(self, raw_bytes: bytes) -> None:
        if self.muted or self.ended or not raw_bytes:
            return
        self._audio_buffer.extend(raw_bytes)

    async def generate_opening_greeting(self) -> Dict[str, Any]:
        greeting = (
            f"Hello Jainam, this is ADA. I called regarding: {self.reason}. "
            + (f"{self.summary} " if self.summary else "")
            + "How would you like me to proceed?"
        ).strip()
        self._transcript.append({"role": "assistant", "text": greeting})
        audio_bytes = await self._tts_fn(greeting)
        if audio_bytes:
            self.webrtc.outbound_track.enqueue_audio(audio_bytes)
        return {
            "type": "ada_speech",
            "text": greeting,
            "audio_base64": base64.b64encode(audio_bytes).decode("ascii") if audio_bytes else "",
            "mime_type": "audio/mpeg",
        }

    async def flush_audio_buffer(self) -> Optional[Dict[str, Any]]:
        if self.muted or self.ended or not self._audio_buffer:
            self._audio_buffer.clear()
            return None
        payload = bytes(self._audio_buffer)
        self._audio_buffer.clear()
        return await self.process_caller_audio(payload)

    async def process_caller_audio(self, raw_audio: bytes) -> Optional[Dict[str, Any]]:
        if self.muted or self.ended or not raw_audio:
            return None

        epoch = self._utterance_epoch
        pcm_audio = decode_audio_to_pcm16_16k(raw_audio)
        transcript_text = (await self._stt_fn(pcm_audio)).strip()
        if epoch != self._utterance_epoch or not transcript_text:
            return None

        return await self.process_caller_text(transcript_text, epoch_guard=epoch)

    async def process_caller_text(self, caller_text: str, epoch_guard: Optional[int] = None) -> Optional[Dict[str, Any]]:
        if self.ended or not caller_text.strip():
            return None

        epoch = self._utterance_epoch if epoch_guard is None else epoch_guard
        clean_in = caller_text.strip()
        self._transcript.append({"role": "user", "text": clean_in})

        reply_text = (await self._reply_fn(clean_in, list(self._transcript))).strip()
        if epoch != self._utterance_epoch:
            return None

        audio_bytes = await self._tts_fn(reply_text)
        if epoch != self._utterance_epoch:
            return None

        self._transcript.append({"role": "assistant", "text": reply_text})
        if audio_bytes:
            self.webrtc.outbound_track.enqueue_audio(audio_bytes)

        return {
            "type": "ada_turn",
            "caller_text": clean_in,
            "ada_text": reply_text,
            "audio_base64": base64.b64encode(audio_bytes).decode("ascii") if audio_bytes else "",
            "mime_type": "audio/mpeg",
            "webrtc_frames_queued": bool(audio_bytes and self.webrtc.connected),
        }

    @staticmethod
    async def _default_stt(pcm_audio: bytes) -> str:
        from backend.voice.providers import SpeechRecognizer

        recognizer = SpeechRecognizer()
        return await recognizer.transcribe(pcm_audio)

    async def _default_reply(self, caller_text: str, history: List[Dict[str, str]]) -> str:
        try:
            from backend.core.di import di_container
            from backend.providers.core import AIProviderManager
            from backend.providers.schema import GenerationRequest

            pm = di_container.resolve(AIProviderManager)
            if pm and pm.registry.list_providers():
                history_lines = "\n".join(f"{t['role'].upper()}: {t['text']}" for t in history[-6:])
                prompt = (
                    f"{ADA_PERSONA.system_prompt}\n"
                    f"Call reason: {self.reason}\nSummary: {self.summary}\n"
                    f"Recent call turns:\n{history_lines}\n\n"
                    f"Respond concisely in 1-2 spoken sentences to Jainam's latest message: {caller_text}"
                )
                resp = await pm.generate(GenerationRequest(prompt=prompt, temperature=0.4, max_tokens=160))
                if resp and getattr(resp, "content", ""):
                    return str(resp.content).strip()
        except Exception as e:
            app_logger.debug(f"[VoiceCallSession] AIProvider reply fallback: {e}")

        low = caller_text.lower()
        if any(w in low for w in ("stop", "pause", "cancel")):
            return "Understood. I have noted your instruction to pause and will reflect it immediately."
        if any(w in low for w in ("approve", "yes", "proceed", "go ahead")):
            return "Confirmed. I am recording your approval for this item right now."
        return f"Got it: {caller_text}. I have logged your response against this alert."

    @staticmethod
    async def _default_tts(text: str) -> bytes:
        from backend.voice.providers import SpeechSynthesizer

        synth = SpeechSynthesizer()
        return await synth.synthesize(text)

    async def close(self) -> None:
        self.ended = True
        self._utterance_epoch += 1
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
        await self.webrtc.close()
