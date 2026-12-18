"""Local zero-distortion Kokoro-82M ONNX British neural TTS engine (24 kHz studio clarity).

Serves crisp offline British female speech (`bf_isabella`) in lossless 2-channel balanced
stereo WAV (`L == R`), eliminating both OpenVoice vocoder grain and robotic Windows SAPI
fallbacks whenever cloud TTS experiences DNS or connectivity drops.
"""

from __future__ import annotations

import importlib.util
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np

from backend.core.logger import app_logger
from backend.voice.rvc_engine import encode_stereo_wav_bytes

_KOKORO_DIR = Path(__file__).resolve().parent / "models" / "kokoro"
_MODEL_CANDIDATES = (
    "kokoro-v1.0.fp16.onnx",
    "kokoro-v1.0.onnx",
    "kokoro-v1.0.int8.onnx",
)


class KokoroTTSEngine:
    """Thread-safe lazy singleton around kokoro-onnx for crisp local British TTS."""

    def __init__(self, model_dir: Optional[Path] = None):
        self._model_dir = Path(model_dir) if model_dir else _KOKORO_DIR
        self._lock = threading.Lock()
        self._kokoro = None
        self._model_path: Optional[Path] = None
        self._last_error: Optional[str] = None
        self._voice = (os.getenv("ADA_KOKORO_VOICE") or "bf_isabella").strip()
        try:
            self._speed = float(os.getenv("ADA_KOKORO_SPEED", "1.08"))
        except ValueError:
            self._speed = 1.08
        self._speed = float(min(1.5, max(0.75, self._speed)))

    @property
    def voices_path(self) -> Path:
        return self._model_dir / "voices-v1.0.bin"

    def _find_model_path(self) -> Optional[Path]:
        for name in _MODEL_CANDIDATES:
            cand = self._model_dir / name
            if cand.exists():
                return cand
        return None

    def is_available(self) -> bool:
        if os.getenv("ADA_KOKORO_ENABLED", "1").strip().lower() in ("0", "false", "no"):
            return False
        if importlib.util.find_spec("kokoro_onnx") is None:
            return False
        return self._find_model_path() is not None and self.voices_path.exists()

    def get_status(self) -> Dict[str, Any]:
        model_p = self._model_path or self._find_model_path()
        return {
            "available": self.is_available(),
            "loaded": self._kokoro is not None,
            "model_dir": str(self._model_dir),
            "model_file": model_p.name if model_p and model_p.exists() else None,
            "voices_file": self.voices_path.name if self.voices_path.exists() else None,
            "voice": self._voice,
            "speed": self._speed,
            "sample_rate": 24000,
            "error": self._last_error,
        }

    def _ensure_loaded(self) -> None:
        if self._kokoro is not None:
            return
        with self._lock:
            if self._kokoro is not None:
                return
            model_p = self._find_model_path()
            if model_p is None or not self.voices_path.exists():
                raise FileNotFoundError("Kokoro ONNX model or voices-v1.0.bin missing")

            from kokoro_onnx import Kokoro

            t0 = time.perf_counter()
            self._kokoro = Kokoro(str(model_p), str(self.voices_path))
            self._model_path = model_p
            self._last_error = None
            app_logger.info(
                f"[KokoroTTS] Loaded {model_p.name} ({self._voice}, speed={self._speed:.2f}) in {time.perf_counter() - t0:.2f}s"
            )

    def preload(self) -> Dict[str, Any]:
        if not self.is_available():
            return {"available": False, "loaded": False}
        try:
            self._ensure_loaded()
            return {"available": True, "loaded": True}
        except Exception as e:
            self._last_error = str(e)
            app_logger.warning(f"[KokoroTTS] Preload notice: {e}")
            return {"available": True, "loaded": False, "error": str(e)}

    def synthesize_wav(
        self,
        text: str,
        voice: Optional[str] = None,
        speed: Optional[float] = None,
    ) -> Optional[bytes]:
        """Synthesize clean 24 kHz 2-channel balanced stereo WAV bytes offline."""
        clean = (text or "").strip()
        if not clean or not self.is_available():
            return None

        target_voice = (voice or self._voice).strip()
        target_speed = float(self._speed if speed is None else speed)
        t0 = time.perf_counter()
        try:
            self._ensure_loaded()
            with self._lock:
                samples, sr = self._kokoro.create(
                    clean,
                    voice=target_voice,
                    speed=target_speed,
                    lang="en-gb",
                )
            pcm = np.asarray(samples, dtype=np.float32).reshape(-1)
            if pcm.size == 0:
                return None
            wav_bytes = encode_stereo_wav_bytes(pcm, sample_rate=int(sr), channels=2)
            dur = pcm.size / float(sr)
            app_logger.info(
                f"[KokoroTTS] Synthesized '{target_voice}' ({dur:.2f}s -> {len(wav_bytes)} B stereo WAV) in {time.perf_counter() - t0:.2f}s"
            )
            return wav_bytes or None
        except Exception as e:
            self._last_error = str(e)
            app_logger.warning(f"[KokoroTTS] Synthesis notice: {type(e).__name__}: {e}")
            return None


kokoro_tts_engine = KokoroTTSEngine()
