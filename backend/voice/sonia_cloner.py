"""Local OpenVoice V2 ONNX timbre restoration for ADA's signature en-GB-SoniaNeural voice.

When Microsoft omits `en-GB-SoniaNeural` from the free Edge ReadAloud service and routes
requests to `en-GB-HollieNeural`, this module preserves British phrasing/pronunciation from
EdgeTTS while transferring original Sonia vocal timbre extracted from ADA's own studio clips
(`wake_responses/yes_boss_*.mp3` and `devices/ada_call_greeting.mp3`).
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from backend.core.logger import app_logger
from backend.voice.rvc_engine import (
    _split_audio_windows,
    decode_audio_bytes,
    encode_mp3_bytes,
)

TARGET_SR = 22050
N_FFT = 1024
HOP_LENGTH = 256
_CROSSFADE_SAMPLES = int(0.012 * TARGET_SR)  # 12ms linear splice smoothing
_OPENVOICE_DIR = Path(__file__).resolve().parent / "models" / "openvoice_v2"
_WAKE_DIR = Path(__file__).resolve().parent / "wake_responses"
_CALL_GREETING = Path(__file__).resolve().parents[1] / "devices" / "ada_call_greeting.mp3"


def _periodic_hann(n_fft: int = N_FFT) -> np.ndarray:
    """Periodic Hann window matching torch.hann_window(N_FFT, periodic=True)."""
    try:
        from scipy.signal.windows import hann

        return hann(n_fft, sym=False).astype(np.float32)
    except Exception:
        return np.hanning(n_fft + 1)[:-1].astype(np.float32)


def _linear_spectrogram(audio_22k: np.ndarray, window: np.ndarray) -> np.ndarray:
    """Compute OpenVoice V2 linear magnitude spectrogram [frames, 513] at 22,050 Hz."""
    pad = (N_FFT - HOP_LENGTH) // 2
    y = np.asarray(audio_22k, dtype=np.float32).reshape(-1)
    if y.size <= pad:
        y = np.pad(y, (0, pad + 1 - y.size))
    yp = np.pad(y, (pad, pad), mode="reflect")
    n_frames = 1 + (yp.size - N_FFT) // HOP_LENGTH
    shape = (n_frames, N_FFT)
    strides = (yp.strides[0] * HOP_LENGTH, yp.strides[0])
    frames = np.lib.stride_tricks.as_strided(yp, shape=shape, strides=strides)
    spec_c = np.fft.rfft(frames * window[None, :], axis=1)
    return np.sqrt(spec_c.real**2 + spec_c.imag**2 + 1e-6).astype(np.float32)


def _trim_silence(audio_22k: np.ndarray, top_db: float = 30.0) -> np.ndarray:
    """Keep active voiced speech frames so pauses do not dilute speaker embeddings."""
    y = np.asarray(audio_22k, dtype=np.float32).reshape(-1)
    if y.size == 0:
        return y
    rms = float(np.sqrt(np.mean(y**2) + 1e-12))
    thresh = max(1e-4, rms * (10.0 ** (-top_db / 20.0)) * 2.5)
    win = int(0.03 * TARGET_SR)
    hop = int(0.01 * TARGET_SR)
    keep = np.zeros(y.size, dtype=bool)
    for start in range(0, y.size, hop):
        seg = y[start : min(y.size, start + win)]
        if seg.size > 0 and float(np.sqrt(np.mean(seg**2))) >= thresh:
            keep[max(0, start - hop) : min(y.size, start + win + hop)] = True
    return y[keep] if np.any(keep) else y


def _discover_sonia_references() -> Tuple[List[Path], Optional[Path]]:
    """Locate original full-band en-GB-SoniaNeural reference clips inside the workspace."""
    wake_clips: List[Path] = []
    if _WAKE_DIR.exists():
        # Prefer full-band 24kHz .mp3 originals; fall back to .wav per stem.
        stems: Dict[str, Path] = {}
        for p in sorted(_WAKE_DIR.glob("yes_boss_*.wav")):
            stems[p.stem] = p
        for p in sorted(_WAKE_DIR.glob("yes_boss_*.mp3")):
            stems[p.stem] = p
        wake_clips = [stems[k] for k in sorted(stems.keys())]

    call_clip = _CALL_GREETING if _CALL_GREETING.exists() else None
    return wake_clips, call_clip


class SoniaTimbreCloner:
    """Singleton OpenVoice V2 ONNX timbre converter restoring ADA's Sonia voice locally on CPU."""

    def __init__(self, model_dir: Optional[Path] = None):
        self._model_dir = Path(model_dir) if model_dir else _OPENVOICE_DIR
        self._lock = threading.Lock()
        self._encoder = None
        self._converter = None
        self._target_se: Optional[np.ndarray] = None
        self._window = _periodic_hann(N_FFT)
        self._last_error: Optional[str] = None
        try:
            self._tau = float(os.getenv("ADA_SONIA_CLONE_TAU", "0.40"))
        except ValueError:
            self._tau = 0.40
        self._tau = float(min(1.0, max(0.1, self._tau)))

    @property
    def encoder_path(self) -> Path:
        return self._model_dir / "tone_encoder.onnx"

    @property
    def converter_path(self) -> Path:
        return self._model_dir / "tone_converter.onnx"

    @property
    def target_se_cache_path(self) -> Path:
        return self._model_dir / "sonia_target_se.npy"

    @property
    def cache_tag(self) -> str:
        return f"tau{int(round(self._tau * 100))}"

    def is_available(self) -> bool:
        """True when opt-in OpenVoice cloning is enabled and local ONNX models + references exist."""
        if os.getenv("ADA_SONIA_CLONE", "0").strip().lower() not in ("1", "true", "yes"):
            return False
        if importlib.util.find_spec("onnxruntime") is None:
            return False
        if not (self.encoder_path.exists() and self.converter_path.exists()):
            return False
        wake_clips, call_clip = _discover_sonia_references()
        return bool(wake_clips or call_clip or self.target_se_cache_path.exists())

    def get_status(self) -> Dict[str, Any]:
        wake_clips, call_clip = _discover_sonia_references()
        return {
            "available": self.is_available(),
            "loaded": self._encoder is not None and self._converter is not None and self._target_se is not None,
            "model_dir": str(self._model_dir),
            "encoder_file": self.encoder_path.name if self.encoder_path.exists() else None,
            "converter_file": self.converter_path.name if self.converter_path.exists() else None,
            "reference_count": len(wake_clips) + (1 if call_clip else 0),
            "tau": self._tau,
            "sample_rate": TARGET_SR,
            "cache_tag": self.cache_tag,
            "error": self._last_error,
        }

    def _encode_clip_se(self, audio_22k: np.ndarray) -> np.ndarray:
        yt = _trim_silence(audio_22k)
        if yt.size < int(0.4 * TARGET_SR):
            yt = audio_22k
        segs = [
            yt[i : i + 6 * TARGET_SR]
            for i in range(0, yt.size, 6 * TARGET_SR)
            if yt[i : i + 6 * TARGET_SR].size >= int(0.25 * TARGET_SR)
        ] or [yt]

        embeddings = []
        weights = []
        for seg in segs:
            spec = _linear_spectrogram(seg, self._window)[None, :, :]
            se = self._encoder.run(["tone"], {"spec_t": spec})[0]
            embeddings.append(se.astype(np.float32, copy=False))
            weights.append(float(seg.size))

        w = np.asarray(weights, dtype=np.float32)[:, None, None, None]
        stacked = np.stack(embeddings, axis=0)
        return (np.sum(stacked * w, axis=0) / np.sum(w)).astype(np.float32)

    def _reference_signature(self, refs: List[Path]) -> Dict[str, Any]:
        return {
            "files": [
                {"name": p.name, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)}
                for p in refs
            ]
        }

    def _load_or_build_target_se(self) -> np.ndarray:
        wake_clips, call_clip = _discover_sonia_references()
        all_refs = wake_clips + ([call_clip] if call_clip else [])
        meta_path = self._model_dir / "sonia_target_se.meta.json"
        sig = self._reference_signature(all_refs)

        if self.target_se_cache_path.exists() and meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as mf:
                    cached_sig = json.load(mf)
                if not all_refs or cached_sig == sig:
                    arr = np.load(self.target_se_cache_path).astype(np.float32)
                    if arr.shape == (1, 256, 1):
                        return arr
            except Exception:
                pass

        wake_ses: List[np.ndarray] = []
        for path in wake_clips:
            pcm = decode_audio_bytes(path.read_bytes(), target_rate=TARGET_SR)
            if pcm.size >= int(0.25 * TARGET_SR):
                wake_ses.append(self._encode_clip_se(pcm))

        call_se: Optional[np.ndarray] = None
        if call_clip is not None:
            pcm = decode_audio_bytes(call_clip.read_bytes(), target_rate=TARGET_SR)
            if pcm.size >= int(0.5 * TARGET_SR):
                call_se = self._encode_clip_se(pcm)

        if wake_ses and call_se is not None:
            wake_mean = np.mean(wake_ses, axis=0).astype(np.float32)
            target_se = (0.5 * wake_mean + 0.5 * call_se).astype(np.float32)
        elif wake_ses:
            target_se = np.mean(wake_ses, axis=0).astype(np.float32)
        elif call_se is not None:
            target_se = call_se.astype(np.float32)
        else:
            raise FileNotFoundError("No valid en-GB-SoniaNeural reference audio found")

        try:
            np.save(self.target_se_cache_path, target_se)
            with open(meta_path, "w", encoding="utf-8") as mf:
                json.dump(sig, mf)
        except Exception as cache_err:
            app_logger.debug(f"[SoniaClone] Skipped SE cache write: {cache_err}")

        return target_se

    def _ensure_loaded(self) -> None:
        if self._encoder is not None and self._converter is not None and self._target_se is not None:
            return

        with self._lock:
            if self._encoder is not None and self._converter is not None and self._target_se is not None:
                return

            import onnxruntime as ort

            t0 = time.perf_counter()
            sess_opts = ort.SessionOptions()
            cpu_threads = min(6, max(2, (os.cpu_count() or 4) // 2))
            sess_opts.intra_op_num_threads = cpu_threads
            sess_opts.inter_op_num_threads = 1

            self._encoder = ort.InferenceSession(
                str(self.encoder_path),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            self._converter = ort.InferenceSession(
                str(self.converter_path),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            self._target_se = self._load_or_build_target_se()
            self._last_error = None
            app_logger.info(
                f"[SoniaClone] OpenVoice V2 ONNX loaded in {time.perf_counter() - t0:.2f}s "
                f"(threads={cpu_threads}, tau={self._tau:.2f})"
            )

    def preload(self) -> Dict[str, Any]:
        """Warm encoder/converter sessions and Sonia speaker embedding in RAM."""
        if not self.is_available():
            return {"available": False, "loaded": False}
        try:
            self._ensure_loaded()
            return {"available": True, "loaded": True}
        except Exception as e:
            self._last_error = str(e)
            app_logger.warning(f"[SoniaClone] Preload failed: {e}")
            return {"available": True, "loaded": False, "error": str(e)}

    def _convert_window(self, audio_22k: np.ndarray, tau: float) -> np.ndarray:
        src_se = self._encode_clip_se(audio_22k)
        spec = _linear_spectrogram(audio_22k, self._window)
        out = self._converter.run(
            ["audio"],
            {
                "spec": spec.T[None, :, :],
                "lengths": np.array([spec.shape[0]], dtype=np.int64),
                "source": src_se,
                "target": self._target_se,
                "tau": np.array([tau], dtype=np.float32),
            },
        )[0].reshape(-1).astype(np.float32, copy=False)

        out = np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)
        fade = min(int(0.005 * TARGET_SR), out.size // 4)
        if fade > 2:
            ramp = np.linspace(0.0, 1.0, num=fade, dtype=np.float32)
            out[:fade] *= ramp
            out[-fade:] *= ramp[::-1]
        return out

    def _merge_windows(self, chunks: List[np.ndarray]) -> np.ndarray:
        if len(chunks) == 1:
            return chunks[0]
        acc = chunks[0]
        for nxt in chunks[1:]:
            ov = min(_CROSSFADE_SAMPLES, acc.size // 3, nxt.size // 3)
            if ov > 4:
                fade_out = np.linspace(1.0, 0.0, num=ov, dtype=np.float32)
                fade_in = 1.0 - fade_out
                blended = acc[-ov:] * fade_out + nxt[:ov] * fade_in
                acc = np.concatenate([acc[:-ov], blended, nxt[ov:]])
            else:
                acc = np.concatenate([acc, nxt])
        return acc

    def convert_mp3(self, audio_bytes: bytes, tau: Optional[float] = None) -> Optional[bytes]:
        """Convert base EdgeTTS audio bytes (e.g. HollieNeural) to genuine Sonia vocal timbre MP3."""
        if not audio_bytes or not self.is_available():
            return None

        eff_tau = float(self._tau if tau is None else tau)
        t0 = time.perf_counter()
        try:
            self._ensure_loaded()
            audio_22k = decode_audio_bytes(audio_bytes, target_rate=TARGET_SR)
            if audio_22k.size < int(0.15 * TARGET_SR):
                return None

            windows = _split_audio_windows(audio_22k, max_window_sec=9.0, sr=TARGET_SR)
            out_chunks = [self._convert_window(win, eff_tau) for win in windows]
            merged = self._merge_windows(out_chunks)
            if merged.size == 0:
                return None

            peak = float(np.max(np.abs(merged)))
            if peak > 0.94:
                merged = merged * (0.94 / peak)

            mp3_out = encode_mp3_bytes(merged, sample_rate=TARGET_SR, bit_rate=128000, channels=2)
            elapsed = time.perf_counter() - t0
            dur = merged.size / float(TARGET_SR)
            app_logger.info(
                f"[SoniaClone] Converted ({len(windows)} win, {dur:.2f}s audio -> {len(mp3_out)} bytes MP3) in {elapsed:.2f}s"
            )
            return mp3_out or None
        except Exception as e:
            self._last_error = str(e)
            app_logger.warning(f"[SoniaClone] Conversion fallback: {type(e).__name__}: {e}")
            return None


sonia_voice_cloner = SoniaTimbreCloner()
