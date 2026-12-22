"""Cooldown-aware multi-tier Speech-to-Text router for ADA & Skydive Live.

Tiers:
1. Groq `whisper-large-v3` (highest accuracy when quota is available)
2. Gemini Audio (`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite` -> `gemini-3.5-flash`; strong on Indian English/Hinglish)
3. Groq `whisper-large-v3-turbo` (fast backup when Gemini is busy/unavailable)
4. Google Web Speech (`en-IN`) via `speech_recognition` (zero API quota, great Hinglish)

All tiers share a clean desktop + Indian-English/Hinglish domain vocabulary prompt so
homophones like "this tab" vs "this type", "Google Forms" vs "farms", "BBS" vs "BDS",
and "GTA 6" vs "GT6" transcribe accurately.
"""

from __future__ import annotations

import io
import os
import re
import threading
import time
from typing import Dict, Optional, Tuple

from backend.core.logger import app_logger

# Pure noun vocabulary only (no imperative verbs!) so Whisper never hallucinates fake commands on quiet audio
_WHISPER_PROMPT = "Hey ADA, Hey Leon, Hey Wesker, Hey Dimitrescu, Hey JARVIS, Hey Arya, ADA, Leon, Wesker, Dimitrescu, JARVIS, Arya, Brave, Brave tab, Chrome, Google Forms, Google Docs, YouTube, WhatsApp Web, Notepad, Calculator, Skydive."

_GEMINI_STT_PROMPT = (
    "Transcribe the user's spoken voice command verbatim into text (English, Hindi, or Hinglish). "
    "Context: an Indian user is talking to their AI squad on a Windows laptop: "
    "'ADA' (lead), 'Leon', 'Wesker', 'Dimitrescu', 'JARVIS', and 'Arya'. "
    "Watch carefully for these exact words and common mis-hearings: "
    "'Hey ADA' or 'ADA' (NOT 'GTA', 'Heera', 'data', or 'Ida'), "
    "'Hey Leon', 'Hey Wesker', 'Hey Dimitrescu', 'Hey JARVIS', 'Hey Arya', "
    "'Brave tab' (NOT 'Brave type', 'BraveTel', or 'brave dare'), "
    "'this tab' (NOT 'this type'), 'Google Forms' (NOT 'farms'), "
    "'Brave', 'YouTube', 'WhatsApp Web', 'Notepad'. "
    "If the audio is just silence, music lyrics, clicks, or noise with no spoken speech, output EMPTY. "
    "Output ONLY the transcribed text, nothing else."
)

_STT_HALLUCINATIONS = {
    "", "empty", "none", "silence", "[silence]", "(silence)", "[music]", "(music)",
    "you", "thank you", "thanks", "thanks for watching", "thank you for watching",
    "obrigado", "obrigada", "gracias", "merci", "danke", "arigato", "grazie",
    "please subscribe", "subscribe", "bye", "goodbye", "i'm going to go", "im going to go",
    "okay", "ok", "um", "uh", "hmm", "hm", "no no no", "no, no, no", "no, no, no, no",
    "subtitles by the amara.org community", "amara.org",
}


def detect_audio_format(audio_bytes: bytes, hint_mime: str = "") -> Tuple[str, str]:
    """Return (filename, mime_type) detected from magic bytes or content-type hint."""
    b = audio_bytes or b""
    if b[:4] == b"RIFF" and b[8:12] == b"WAVE":
        return ("audio.wav", "audio/wav")
    if b[:4] == b"\x1a\x45\xdf\xa3":
        return ("audio.webm", "audio/webm")
    if b[4:8] == b"ftyp":
        return ("audio.mp4", "audio/mp4")
    if b[:4] == b"OggS":
        return ("audio.ogg", "audio/ogg")
    if b[:3] == b"ID3" or (len(b) >= 2 and b[0] == 0xFF and (b[1] & 0xE0) == 0xE0):
        return ("audio.mp3", "audio/mpeg")
    hm = (hint_mime or "").lower()
    if "wav" in hm:
        return ("audio.wav", "audio/wav")
    if "mp4" in hm or "m4a" in hm:
        return ("audio.mp4", "audio/mp4")
    if "ogg" in hm:
        return ("audio.ogg", "audio/ogg")
    return ("audio.webm", "audio/webm")


def clean_stt_transcript(raw: str) -> str:
    txt = (raw or "").strip().strip('"').strip("'")
    norm = re.sub(r"[.!?,;:\s]+$", "", txt.lower()).strip()
    if len(re.sub(r"[^a-zA-Z0-9\u0900-\u097F]", "", txt)) < 2:
        return ""
    if norm in _STT_HALLUCINATIONS:
        return ""
    # Drop pure bracketed descriptors like "[background noise]"
    if re.fullmatch(r"[\[\(][^\]\)]+[\]\)]", txt):
        return ""
    return txt


def _wav_rms(audio_bytes: bytes) -> Optional[float]:
    """Compute int16 RMS amplitude for WAV bytes (returns None if non-WAV/unreadable)."""
    if not (audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"):
        return None
    try:
        import wave
        import numpy as np

        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            if wf.getsampwidth() != 2:
                return None
            frames = wf.readframes(wf.getnframes())
        if not frames:
            return 0.0
        pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
        return float(np.sqrt(np.mean(pcm * pcm))) if pcm.size else 0.0
    except Exception:
        return None


def _to_wav_16k_bytes(audio_bytes: bytes, mime: str) -> Optional[bytes]:
    """Decode WebM/MP4/OGG bytes to 16 kHz mono PCM16 WAV via PyAV for Google Speech fallback."""
    if mime == "audio/wav":
        return audio_bytes
    try:
        import wave
        import av
        import numpy as np

        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        pcm_parts = []
        with av.open(io.BytesIO(audio_bytes)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                return None
            for pkt in container.demux(stream):
                for frame in pkt.decode():
                    for out in resampler.resample(frame):
                        pcm_parts.append(out.to_ndarray().reshape(-1).astype(np.int16, copy=False))
            for out in resampler.resample(None):
                pcm_parts.append(out.to_ndarray().reshape(-1).astype(np.int16, copy=False))
        if not pcm_parts:
            return None
        pcm = np.concatenate(pcm_parts)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pcm.tobytes())
        return buf.getvalue()
    except Exception as exc:
        app_logger.debug(f"[STTRouter] WAV decode skipped: {exc}")
        return None


class STTRouter:
    """Thread-safe multi-tier STT router with per-model rate-limit cooldowns."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cooldowns: Dict[str, float] = {}

    def is_cooled_down(self, model_key: str) -> bool:
        with self._lock:
            return time.monotonic() < self._cooldowns.get(model_key, 0.0)

    def mark_cooldown(self, model_key: str, seconds: float) -> None:
        with self._lock:
            self._cooldowns[model_key] = time.monotonic() + max(5.0, float(seconds))

    def _cooldown_seconds_from_error(self, err_msg: str) -> float:
        low = (err_msg or "").lower()
        # Try parsing "try again in 12m30s" or "in 45s"
        m = re.search(r"try\s+again\s+in\s+(?:(\d+)h)?(?:(\d+)m)?(\d+(?:\.\d+)?)?s?", low)
        if m and any(m.groups()):
            hrs = int(m.group(1) or 0)
            mins = int(m.group(2) or 0)
            secs = float(m.group(3) or 0.0)
            total = hrs * 3600 + mins * 60 + secs
            if total > 0:
                return min(1800.0, max(30.0, total))
        if "429" in low or "rate_limit" in low or "rate limit" in low or "quota" in low:
            return 180.0
        if "503" in low or "unavailable" in low:
            return 45.0
        return 0.0

    def transcribe(
        self,
        audio_bytes: bytes,
        *,
        hint_mime: str = "",
        prefer_accuracy: bool = True,
        skip_google_fallback: bool = False,
    ) -> Dict[str, str]:
        """Transcribe bytes and return {'transcript', 'provider', 'model'}."""
        if not audio_bytes or len(audio_bytes) < 512:
            return {"transcript": "", "provider": "none", "model": "none"}

        filename, mime = detect_audio_format(audio_bytes, hint_mime)
        wav_rms = _wav_rms(audio_bytes)
        if wav_rms is not None and wav_rms < 320.0:
            app_logger.debug(f"[STTRouter] Dropped low-energy/noise WAV chunk (rms={wav_rms:.1f})")
            return {"transcript": "", "provider": "vad_gate", "model": "rms"}
        stt_lang = (os.getenv("ADA_STT_LANGUAGE") or "").strip() or None

        def _try_groq(model_id: str) -> Optional[Dict[str, str]]:
            groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
            if not groq_key:
                return None
            ck = f"groq:{model_id}"
            if self.is_cooled_down(ck):
                return None
            try:
                from groq import Groq

                client = Groq(api_key=groq_key)
                kwargs = {
                    "file": (filename, audio_bytes),
                    "model": model_id,
                    "response_format": "verbose_json",
                    "temperature": 0.0,
                    "prompt": _WHISPER_PROMPT,
                }
                if stt_lang:
                    kwargs["language"] = stt_lang
                res = client.audio.transcriptions.create(**kwargs)
                raw_text = (getattr(res, "text", None) or "").strip()
                segs = getattr(res, "segments", None) or []
                if segs:
                    # Drop high-uncertainty silence hallucinations reported by Whisper itself
                    avg_no_speech = sum(float((s.get("no_speech_prob", 0.0) if isinstance(s, dict) else getattr(s, "no_speech_prob", 0.0)) or 0.0) for s in segs) / len(segs)
                    avg_logprob = sum(float((s.get("avg_logprob", 0.0) if isinstance(s, dict) else getattr(s, "avg_logprob", 0.0)) or 0.0) for s in segs) / len(segs)
                    if avg_no_speech >= 0.55 and avg_logprob < -0.75:
                        app_logger.debug(f"[STTRouter] Dropped low-confidence Whisper segment ({model_id}: ns={avg_no_speech:.2f}, lp={avg_logprob:.2f}): {raw_text!r}")
                        return {"transcript": "", "provider": "groq", "model": model_id}
                cleaned = clean_stt_transcript(raw_text)
                app_logger.info(f"[STTRouter] Groq {model_id}: {raw_text!r} -> {cleaned!r}")
                return {"transcript": cleaned, "provider": "groq", "model": model_id}
            except Exception as exc:
                msg = str(exc)
                cd = self._cooldown_seconds_from_error(msg)
                if cd > 0:
                    self.mark_cooldown(ck, cd)
                    app_logger.warning(f"[STTRouter] Groq {model_id} cooled down {cd:.0f}s ({msg[:110]})")
                else:
                    app_logger.warning(f"[STTRouter] Groq {model_id} error: {msg[:130]}")
                return None

        # 1. Groq whisper-large-v3 first when prefer_accuracy=True (skip turbo until AFTER Gemini!)
        if prefer_accuracy:
            out = _try_groq("whisper-large-v3")
            if out is not None:
                return out
        else:
            for model_id in ("whisper-large-v3-turbo", "whisper-large-v3"):
                out = _try_groq(model_id)
                if out is not None:
                    return out

        # 2. Gemini Audio (much stronger than whisper-large-v3-turbo on Indian English 'tab' vs 'dare' & Hinglish)
        gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip()
        if gemini_key:
            gemini_models = list(
                dict.fromkeys(
                    [
                        os.getenv("GEMINI_STT_MODEL", "gemini-3.5-flash-lite"),
                        "gemini-3.1-flash-lite",
                        os.getenv("GEMINI_DEFAULT_MODEL", "gemini-3.5-flash"),
                    ]
                )
            )
            for g_model in gemini_models:
                ck = f"gemini:{g_model}"
                if self.is_cooled_down(ck):
                    continue
                try:
                    from google import genai
                    from google.genai import types

                    g_client = genai.Client(api_key=gemini_key)
                    resp = g_client.models.generate_content(
                        model=g_model,
                        contents=[
                            types.Part.from_bytes(data=audio_bytes, mime_type=mime),
                            _GEMINI_STT_PROMPT,
                        ],
                    )
                    raw_text = (resp.text or "").strip()
                    cleaned = clean_stt_transcript(raw_text)
                    app_logger.info(f"[STTRouter] Gemini {g_model}: {raw_text!r} -> {cleaned!r}")
                    return {"transcript": cleaned, "provider": "gemini", "model": g_model}
                except Exception as exc:
                    msg = str(exc)
                    cd = self._cooldown_seconds_from_error(msg)
                    if cd > 0:
                        self.mark_cooldown(ck, cd)
                    app_logger.warning(f"[STTRouter] Gemini {g_model} notice: {msg[:130]}")

        # 3. Groq whisper-large-v3-turbo backup (only if v3 and Gemini were unavailable)
        if prefer_accuracy:
            out = _try_groq("whisper-large-v3-turbo")
            if out is not None:
                return out

        # 4. Zero-quota Google Speech fallback (`en-IN` handles Indian English + Hinglish well)
        if not skip_google_fallback:
            wav_bytes = _to_wav_16k_bytes(audio_bytes, mime)
            if wav_bytes:
                try:
                    import speech_recognition as sr

                    recognizer = sr.Recognizer()
                    with sr.AudioFile(io.BytesIO(wav_bytes)) as src:
                        audio_data = recognizer.record(src)
                    raw_text = recognizer.recognize_google(
                        audio_data,
                        language=os.getenv("ADA_GOOGLE_STT_LANG", "en-IN"),
                    )
                    cleaned = clean_stt_transcript(raw_text)
                    app_logger.info(f"[STTRouter] Google(en-IN): {raw_text!r} -> {cleaned!r}")
                    return {"transcript": cleaned, "provider": "google_sr", "model": "en-IN"}
                except Exception as exc:
                    app_logger.debug(f"[STTRouter] Google SR notice: {exc}")

        return {"transcript": "", "provider": "none", "model": "none"}


stt_router = STTRouter()
