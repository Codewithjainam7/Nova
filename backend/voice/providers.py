import asyncio
import os
import time
from typing import AsyncGenerator, Dict, Optional, Set, Tuple
from xml.sax.saxutils import escape as _xml_escape
from backend.core.logger import app_logger

# Microsoft removed several legacy en-GB neural voices (notably en-GB-SoniaNeural)
# from the public Edge ReadAloud service and silently routes requests to en-GB-HollieNeural
# at a higher pitch (~255-272 Hz vs Sonia's ~212-222 Hz). When Sonia is absent from the
# live Edge roster, calibrate Hollie's pitch/rate to preserve ADA's warmer midrange Sonia timbre.
_RETIRED_EDGE_SONIA_VOICES = {
    "en-gb-sonianeural",
    "en-gb-libbyneural",
    "en-gb-maisieneural",
}
_ROSTER_TTL_SECONDS = 6 * 3600
_EDGE_ACTIVE_VOICES: Optional[Set[str]] = None
_EDGE_ROSTER_CHECKED_AT: float = 0.0


def set_cached_edgetts_roster(voices: Optional[Set[str]]) -> None:
    """Explicitly update cached active EdgeTTS voice ShortNames (primarily for diagnostics/tests)."""
    global _EDGE_ACTIVE_VOICES, _EDGE_ROSTER_CHECKED_AT
    _EDGE_ACTIVE_VOICES = {v.lower() for v in voices} if voices is not None else None
    _EDGE_ROSTER_CHECKED_AT = time.monotonic() if voices is not None else 0.0


async def refresh_edgetts_voice_roster(timeout: float = 3.0) -> Optional[Set[str]]:
    """Queries EdgeTTS active voice list lazily to detect whether native Sonia is served."""
    global _EDGE_ACTIVE_VOICES, _EDGE_ROSTER_CHECKED_AT
    now = time.monotonic()
    if _EDGE_ACTIVE_VOICES is not None and (now - _EDGE_ROSTER_CHECKED_AT) < _ROSTER_TTL_SECONDS:
        return _EDGE_ACTIVE_VOICES
    try:
        import edge_tts

        listed = await asyncio.wait_for(edge_tts.list_voices(), timeout=timeout)
        names = {
            str(v.get("ShortName", "")).strip().lower()
            for v in (listed or [])
            if isinstance(v, dict) and v.get("ShortName")
        }
        if names:
            _EDGE_ACTIVE_VOICES = names
            _EDGE_ROSTER_CHECKED_AT = now
            return _EDGE_ACTIVE_VOICES
    except Exception as e:
        app_logger.debug(f"[VoiceRoster] EdgeTTS voice list lookup skipped: {e}")
    return _EDGE_ACTIVE_VOICES


def _compat_fallback_voice() -> str:
    return (os.getenv("ADA_EDGE_FALLBACK_VOICE") or "en-GB-HollieNeural").strip()


def _sonia_compat_enabled() -> bool:
    return os.getenv("ADA_SONIA_COMPAT", "1").strip().lower() not in ("0", "false", "no")


def is_sonia_clone_active(target_voice: Optional[str] = None) -> bool:
    """True when EdgeTTS falls back from retired Sonia and local OpenVoice V2 cloner restores Sonia timbre."""
    raw_voice = (target_voice or os.getenv("ADA_VOICE") or os.getenv("ADA_TTS_VOICE") or "en-GB-SoniaNeural").strip()
    if raw_voice.lower() not in _RETIRED_EDGE_SONIA_VOICES or not _sonia_compat_enabled():
        return False
    native_live = _EDGE_ACTIVE_VOICES is not None and raw_voice.lower() in _EDGE_ACTIVE_VOICES
    if native_live:
        return False
    try:
        from backend.voice.sonia_cloner import sonia_voice_cloner

        return sonia_voice_cloner.is_available()
    except Exception:
        return False


def resolve_ada_tts_profile(
    target_voice: Optional[str] = None,
    rate: Optional[str] = None,
    pitch: Optional[str] = None,
) -> Tuple[str, str, str, bool]:
    """Resolves (effective_voice, rate, pitch, is_compat_fallback) for EdgeTTS requests.

    Keeps specialist RVC base voices untouched, uses native Sonia automatically if Microsoft
    exposes it on Edge ReadAloud, and pairs clean Hollie speech with subtle -4Hz warmth (or
    unwarped +0Hz if opt-in OpenVoice cloning is explicitly enabled).
    """
    raw_voice = (target_voice or os.getenv("ADA_VOICE") or os.getenv("ADA_TTS_VOICE") or "en-GB-SoniaNeural").strip()
    eff_rate = (rate or os.getenv("ADA_TTS_RATE") or "+12%").strip()
    if pitch is not None:
        return raw_voice, eff_rate, pitch.strip(), False

    if raw_voice.lower() in _RETIRED_EDGE_SONIA_VOICES:
        native_live = _EDGE_ACTIVE_VOICES is not None and raw_voice.lower() in _EDGE_ACTIVE_VOICES
        if _sonia_compat_enabled() and not native_live:
            fallback_voice = _compat_fallback_voice()
            if is_sonia_clone_active(raw_voice):
                clone_base_pitch = (os.getenv("ADA_SONIA_CLONE_BASE_PITCH") or "+0Hz").strip()
                return fallback_voice, eff_rate, clone_base_pitch, True
            compat_pitch = (os.getenv("ADA_SONIA_COMPAT_PITCH") or "-4Hz").strip()
            return fallback_voice, eff_rate, compat_pitch, True

    return raw_voice, eff_rate, "+0Hz", False


async def synthesize_azure_speech(
    clean_text: str,
    target_voice: str,
    rate: str = "+12%",
    timeout_s: float = 10.0,
) -> Optional[bytes]:
    """Uses Azure Cognitive Services Speech REST API when user provides a free/paid Speech key."""
    key = (os.getenv("AZURE_SPEECH_KEY") or os.getenv("SPEECH_KEY") or "").strip()
    region = (os.getenv("AZURE_SPEECH_REGION") or os.getenv("SPEECH_REGION") or "").strip()
    if not key or not region or not clean_text:
        return None

    endpoint = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    lang = "-".join(target_voice.split("-")[:2]) if "-" in target_voice else "en-GB"
    ssml = (
        f"<speak version='1.0' xml:lang='{_xml_escape(lang)}'>"
        f"<voice name='{_xml_escape(target_voice)}'>"
        f"<prosody rate='{_xml_escape(rate)}'>{_xml_escape(clean_text)}</prosody>"
        f"</voice></speak>"
    )
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
        "User-Agent": "ADA-MarkVII",
    }
    try:
        import aiohttp

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as session:
            async with session.post(endpoint, data=ssml.encode("utf-8"), headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    if data:
                        return data
                else:
                    app_logger.warning(f"[AzureTTS] HTTP {resp.status} for {target_voice}")
    except Exception as e:
        app_logger.warning(f"[AzureTTS] Request notice: {type(e).__name__}: {e}")
    return None
try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None

try:
    import edge_tts
except ImportError:
    edge_tts = None
import numpy as np

class SpeechRecognizer:
    """Abstracts STT provider logic using faster-whisper."""
    def __init__(self, provider_name: str = "whisper", model_size: str = "base"):
        self.provider = provider_name
        self.model_size = model_size
        self.model = None

    def _ensure_model(self):
        if self.model is None:
            # Using CPU and int8 for maximum compatibility on the host
            self.model = WhisperModel(self.model_size, device="cpu", compute_type="int8")

    async def transcribe(self, audio: bytes) -> str:
        app_logger.debug(f"[{self.provider}] Transcribing {len(audio)} bytes of audio.")
        if not audio:
            return ""

        def _transcribe_sync():
            groq_api_key = os.getenv("GROQ_API_KEY", "")
            if groq_api_key:
                try:
                    from groq import Groq
                    import wave, io
                    buf = io.BytesIO()
                    with wave.open(buf, 'wb') as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(16000)
                        wf.writeframes(audio)
                    buf.seek(0)
                    g_client = Groq(api_key=groq_api_key)
                    t = g_client.audio.transcriptions.create(
                        file=("audio.wav", buf.read()),
                        model="whisper-large-v3-turbo",
                        response_format="json",
                        language="en",
                        prompt="Ada, WhatsApp, Telegram, Spotify, Jainam"
                    )
                    return t.text.strip()
                except Exception as ge:
                    app_logger.warning(f"Groq STT in SpeechRecognizer failed: {ge}")

            self._ensure_model()
            # Convert raw int16 PCM bytes to float32 numpy array
            audio_array = np.frombuffer(audio, np.int16).astype(np.float32) / 32768.0
            segments, info = self.model.transcribe(audio_array, beam_size=5, initial_prompt="Vedya, WhatsApp, ADA, Jainam")
            text = " ".join([segment.text for segment in segments])
            return text.strip()

        return await asyncio.to_thread(_transcribe_sync)

    async def transcribe_stream(self, audio_stream: AsyncGenerator[bytes, None]) -> AsyncGenerator[str, None]:
        buffer = b""
        async for chunk in audio_stream:
            buffer += chunk
            if len(buffer) > 16000 * 2 * 2: # Every ~2 seconds
                partial = await self.transcribe(buffer)
                if partial:
                    yield partial
                buffer = b""

class SpeechSynthesizer:
    """
    ADA V2 Studio Neural Voice Synthesizer
    Integrates high-definition neural voice synthesis matching the Ada V2 voice pack (nazirlouis/ada_v2).
    Default: 'en-GB-SoniaNeural' (ADA's signature British studio persona).
    """
    def __init__(self, provider_name: str = "edge_tts", voice: str = "en-GB-SoniaNeural"):
        self.provider = provider_name
        # Allow override via environment variable ADA_VOICE
        self.voice = os.getenv("ADA_VOICE", voice)

        # Optional Cartesia fallback if user provides CARTESIA_API_KEY
        self.cartesia_client = None
        api_key = os.environ.get("CARTESIA_API_KEY", "")
        if api_key:
            try:
                from cartesia import AsyncCartesia
                self.cartesia_client = AsyncCartesia(api_key=api_key)
            except ImportError:
                pass

    async def synthesize(self, text: str, agent_id: Optional[str] = None) -> bytes:
        clean_text = text.replace("*", "").replace("#", "").replace("`", "").strip()
        from backend.voice.rvc_engine import rvc_voice_engine

        norm_agent = rvc_voice_engine.normalize_agent_id(agent_id)
        target_voice = rvc_voice_engine.get_base_tts_voice(norm_agent) if norm_agent else self.voice
        app_logger.info(
            f"[SpeechSynthesizer] Synthesizing speech with voice '{target_voice}' (agent={norm_agent or 'ada'}): {clean_text[:40]}..."
        )

        # 1. Primary: Azure Speech (if key configured) or Edge Neural Voice (+ Sonia compatibility & RVC)
        if not norm_agent:
            azure_bytes = await synthesize_azure_speech(
                clean_text,
                target_voice,
                rate=os.getenv("ADA_TTS_RATE", "+12%"),
            )
            if azure_bytes:
                return azure_bytes

        try:
            import edge_tts
            if norm_agent:
                communicate = edge_tts.Communicate(clean_text, target_voice)
            else:
                eff_voice, eff_rate, eff_pitch, _ = resolve_ada_tts_profile(target_voice)
                communicate = edge_tts.Communicate(clean_text, eff_voice, rate=eff_rate, pitch=eff_pitch)
            audio_chunks = []
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_chunks.append(chunk["data"])
            if audio_chunks:
                raw_mp3 = b"".join(audio_chunks)
                if norm_agent and rvc_voice_engine.is_available(norm_agent):
                    try:
                        converted = await asyncio.to_thread(rvc_voice_engine.convert_mp3, norm_agent, raw_mp3)
                        if converted:
                            return converted
                    except Exception as rvc_err:
                        app_logger.warning(f"[SpeechSynthesizer] RVC conversion fallback for '{norm_agent}': {rvc_err}")
                elif not norm_agent and is_sonia_clone_active(target_voice):
                    try:
                        from backend.voice.sonia_cloner import sonia_voice_cloner

                        cloned = await asyncio.to_thread(sonia_voice_cloner.convert_mp3, raw_mp3)
                        if cloned:
                            return cloned
                    except Exception as clone_err:
                        app_logger.warning(f"[SpeechSynthesizer] Sonia clone fallback: {clone_err}")
                elif not norm_agent:
                    from backend.voice.rvc_engine import ensure_balanced_stereo_wav

                    stereo_wav = await asyncio.to_thread(ensure_balanced_stereo_wav, raw_mp3, 24000)
                    if stereo_wav:
                        return stereo_wav
                return raw_mp3
        except Exception as ee:
            app_logger.warning(f"[SpeechSynthesizer] EdgeTTS notice: {ee}")

        # 2. Offline crisp neural fallback: Kokoro British female before Cartesia
        if not norm_agent:
            try:
                from backend.voice.kokoro_tts import kokoro_tts_engine

                if kokoro_tts_engine.is_available():
                    kokoro_wav = await asyncio.to_thread(kokoro_tts_engine.synthesize_wav, clean_text)
                    if kokoro_wav:
                        return kokoro_wav
            except Exception as ke:
                app_logger.warning(f"[SpeechSynthesizer] Kokoro fallback notice: {ke}")

        # 2. Fallback: Cartesia if configured
        if self.cartesia_client:
            try:
                audio_data = b""
                async for chunk in await self.cartesia_client.tts.sse(
                    model_id="sonic-english",
                    transcript=clean_text,
                    voice_id=os.getenv("CARTESIA_VOICE_ID", "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"),
                    stream=True,
                    output_format={"container": "raw", "encoding": "pcm_f32le", "sample_rate": 24000}
                ):
                    audio_data += chunk["audio"]
                return audio_data
            except Exception as ce:
                app_logger.warning(f"[SpeechSynthesizer] Cartesia error: {ce}")

        # Fallback if EdgeTTS fails: return empty bytes (never use robotic system voice)
        return b""

    async def synthesize_stream(self, text: str):
        clean_text = text.replace("*", "").replace("#", "").replace("`", "").strip()
        if not clean_text:
            return
        azure_keyed = bool(
            (os.getenv("AZURE_SPEECH_KEY") or os.getenv("SPEECH_KEY") or "").strip()
            and (os.getenv("AZURE_SPEECH_REGION") or os.getenv("SPEECH_REGION") or "").strip()
        )
        if azure_keyed or is_sonia_clone_active(self.voice):
            full_audio = await self.synthesize(clean_text)
            if full_audio:
                yield full_audio
            return
        try:
            import edge_tts

            eff_voice, eff_rate, eff_pitch, _ = resolve_ada_tts_profile(self.voice)
            communicate = edge_tts.Communicate(clean_text, eff_voice, rate=eff_rate, pitch=eff_pitch)
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    yield chunk["data"]
            return
        except Exception as e:
            app_logger.warning(f"[SpeechSynthesizer] Stream fallback notice: {e}")

        # Non-streaming fallback
        full_audio = await self.synthesize(text)
        if full_audio:
            yield full_audio
