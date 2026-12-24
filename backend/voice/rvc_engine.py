"""Local RVC v2 voice conversion engine for specialist agents (LEON & WESKER).

Pipeline:
1. Decode base EdgeTTS MP3 bytes to 16 kHz mono float32 PCM via PyAV (in-memory).
2. Extract 768-dim ContentVec (HubertModel) linguistic features at 50 Hz.
3. Optional FAISS .index k-NN feature blending for faithful vocal timbre.
4. Extract pitch contour via RMVPE (100 Hz) + octave/semitone shift + mel quantization.
5. Synthesize target waveform via SynthesizerTrnMs768NSFsid (40 kHz Leon / 32 kHz Wesker).
6. Match RMS dynamics, trim padding, and encode directly to MP3 bytes via PyAV.
"""

from __future__ import annotations

import io
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    from backend.utils.logger import app_logger
except Exception:  # pragma: no cover - standalone import fallback
    import logging

    app_logger = logging.getLogger("rvc_engine")


BASE_RVC_DIR = Path(__file__).resolve().parent / "models" / "rvc"
ASSETS_DIR = BASE_RVC_DIR / "assets"

SUPPORTED_MP3_RATES = (32000, 44100, 48000)


@dataclass(frozen=True)
class RVCVoiceSpec:
    agent_id: str
    display_name: str
    model_path: Path
    index_path: Path
    base_tts_voice: str
    default_pitch: int
    index_rate: float = 0.65
    rms_mix_rate: float = 0.25
    protect: float = 0.33


VOICE_SPECS: Dict[str, RVCVoiceSpec] = {
    "leon": RVCVoiceSpec(
        agent_id="leon",
        display_name="LEON (Leon S. Kennedy)",
        model_path=BASE_RVC_DIR / "leon" / "Leon S Kennedy (Resident Evil Requiem).pth",
        index_path=BASE_RVC_DIR / "leon" / "Leon S Kennedy (Resident Evil Requiem).index",
        base_tts_voice=os.getenv("LEON_TTS_VOICE", "en-US-GuyNeural"),
        default_pitch=int(os.getenv("LEON_RVC_PITCH", "0")),
        index_rate=0.46,
        rms_mix_rate=0.25,
        protect=0.42,
    ),
    "wesker": RVCVoiceSpec(
        agent_id="wesker",
        display_name="WESKER (Albert Wesker)",
        model_path=BASE_RVC_DIR / "wesker" / "AlbertWesker_835e_22545s.pth",
        index_path=BASE_RVC_DIR / "wesker" / "AlbertWesker.index",
        base_tts_voice=os.getenv("WESKER_TTS_VOICE", "en-GB-RyanNeural"),
        default_pitch=int(os.getenv("WESKER_RVC_PITCH", "0")),
        index_rate=0.48,
        rms_mix_rate=0.25,
        protect=0.42,
    ),
    "dimitrescu": RVCVoiceSpec(
        agent_id="dimitrescu",
        display_name="DIMITRESCU (Lady Alcina Dimitrescu)",
        model_path=BASE_RVC_DIR / "dimitrescu" / "AlcinaDimitrescu.pth",
        index_path=BASE_RVC_DIR / "dimitrescu" / "added_IVF761_Flat_nprobe_1_AlcinaDimitrescu_v2.index",
        base_tts_voice=os.getenv("DIMITRESCU_TTS_VOICE", "en-GB-LibbyNeural"),
        default_pitch=int(os.getenv("DIMITRESCU_RVC_PITCH", "-2")),
        index_rate=0.48,
        rms_mix_rate=0.25,
        protect=0.42,
    ),
    "doom": RVCVoiceSpec(
        agent_id="doom",
        display_name="DOOM (Doctor Doom)",
        model_path=BASE_RVC_DIR / "doom" / "DoctorDoom" / "DoctorDoom.pth",
        index_path=BASE_RVC_DIR / "doom" / "DoctorDoom" / "added_IVF1400_Flat_nprobe_1_DoctorDoom_v2.index",
        base_tts_voice=os.getenv("DOOM_TTS_VOICE", "en-GB-RyanNeural"),
        default_pitch=int(os.getenv("DOOM_RVC_PITCH", "-2")),
        index_rate=0.48,
        rms_mix_rate=0.25,
        protect=0.42,
    ),
}


def decode_audio_bytes(audio_bytes: bytes, target_rate: int = 16000) -> np.ndarray:
    """Decode arbitrary audio bytes (MP3/WAV) into normalized mono float32 PCM at `target_rate`."""
    import av

    resampler = av.AudioResampler(format="flt", layout="mono", rate=target_rate)
    chunks: List[np.ndarray] = []

    with av.open(io.BytesIO(audio_bytes)) as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            raise ValueError("Input audio contains no audio stream")

        for packet in container.demux(audio_stream):
            try:
                for frame in packet.decode():
                    for out_frame in resampler.resample(frame):
                        arr = out_frame.to_ndarray().reshape(-1)
                        if arr.size:
                            chunks.append(arr.astype(np.float32, copy=False))
            except av.error.EOFError:
                break

        try:
            for frame in audio_stream.decode(None):
                for out_frame in resampler.resample(frame):
                    arr = out_frame.to_ndarray().reshape(-1)
                    if arr.size:
                        chunks.append(arr.astype(np.float32, copy=False))
        except av.error.EOFError:
            pass

    for out_frame in resampler.resample(None):
        arr = out_frame.to_ndarray().reshape(-1)
        if arr.size:
            chunks.append(arr.astype(np.float32, copy=False))

    if not chunks:
        return np.zeros(0, dtype=np.float32)

    audio = np.concatenate(chunks).astype(np.float32, copy=False)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 0.99:
        audio = (audio / peak) * 0.95
    return audio


def decode_audio_bytes_16k(audio_bytes: bytes) -> np.ndarray:
    """Decode arbitrary audio bytes (MP3/WAV) into normalized 16 kHz mono float32 PCM."""
    return decode_audio_bytes(audio_bytes, target_rate=16000)


def encode_mp3_bytes(
    audio_float32: np.ndarray,
    sample_rate: int,
    bit_rate: int = 192000,
    channels: int = 2,
) -> bytes:
    """Encode 1D float32 PCM into in-memory MP3 bytes via PyAV (`stereo` duplicates mono symmetrically to prevent APO panning skew)."""
    import av

    pcm = np.asarray(audio_float32, dtype=np.float32).reshape(-1)
    if pcm.size == 0:
        return b""

    target_rate = sample_rate if sample_rate in SUPPORTED_MP3_RATES else 44100
    out_channels = 2 if channels >= 2 else 1
    layout_name = "stereo" if out_channels == 2 else "mono"
    in_fmt = "fltp" if out_channels == 2 else "flt"
    buf = io.BytesIO()

    with av.open(buf, mode="w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=target_rate, layout=layout_name)
        stream.bit_rate = bit_rate

        target_fmt = stream.codec_context.format.name
        resampler = av.AudioResampler(format=target_fmt, layout=layout_name, rate=target_rate)

        chunk_samples = max(4096, sample_rate // 2)
        for start in range(0, pcm.size, chunk_samples):
            sl = np.ascontiguousarray(pcm[start : start + chunk_samples])
            arr = np.ascontiguousarray(np.vstack([sl, sl])) if out_channels == 2 else sl[None, :]
            frame = av.AudioFrame.from_ndarray(arr, format=in_fmt, layout=layout_name)
            frame.sample_rate = sample_rate
            for resampled in resampler.resample(frame):
                for packet in stream.encode(resampled):
                    container.mux(packet)

        for resampled in resampler.resample(None):
            for packet in stream.encode(resampled):
                container.mux(packet)

        for packet in stream.encode(None):
            container.mux(packet)

    return buf.getvalue()


def encode_stereo_wav_bytes(
    audio_float32: np.ndarray,
    sample_rate: int = 24000,
    channels: int = 2,
) -> bytes:
    """Encode 1D float32 PCM into lossless s16le WAV (`channels=2` duplicates mono identically onto L & R)."""
    import wave

    pcm = np.asarray(audio_float32, dtype=np.float32).reshape(-1)
    if pcm.size == 0:
        return b""

    pcm16 = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype(np.int16)
    out_channels = 2 if channels >= 2 else 1
    payload = np.column_stack([pcm16, pcm16]).reshape(-1) if out_channels == 2 else pcm16

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(out_channels)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(payload.tobytes())
    return buf.getvalue()


def ensure_balanced_stereo_wav(audio_bytes: bytes, target_rate: int = 24000) -> Optional[bytes]:
    """Decode EdgeTTS MP3/WAV bytes and re-wrap losslessly as balanced 2-ch stereo WAV (L == R)."""
    if not audio_bytes:
        return None
    try:
        pcm = decode_audio_bytes(audio_bytes, target_rate=target_rate)
        if pcm.size == 0:
            return None
        return encode_stereo_wav_bytes(pcm, sample_rate=target_rate, channels=2) or None
    except Exception:
        return None


def _compute_rms_envelope(samples: np.ndarray, frame_length: int, hop_length: int, out_len: int) -> np.ndarray:
    """Framewise RMS envelope interpolated linearly to match `out_len` samples."""
    if samples.size == 0 or out_len <= 0:
        return np.ones(max(1, out_len), dtype=np.float32) * 1e-3

    pad = frame_length // 2
    padded = np.pad(samples.astype(np.float32, copy=False), (pad, pad), mode="reflect" if samples.size > pad else "constant")
    sq = padded * padded
    n_frames = max(1, 1 + (padded.size - frame_length) // hop_length)
    rms_vals = np.empty(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = sq[i * hop_length : i * hop_length + frame_length]
        rms_vals[i] = float(np.sqrt(np.mean(seg) + 1e-9))

    x_old = np.linspace(0.0, 1.0, num=n_frames, dtype=np.float32)
    x_new = np.linspace(0.0, 1.0, num=out_len, dtype=np.float32)
    return np.interp(x_new, x_old, rms_vals).astype(np.float32)


def _split_audio_windows(audio_16k: np.ndarray, max_window_sec: float = 7.5, sr: int = 16000) -> List[np.ndarray]:
    """Split long utterances on lowest-energy silence frames to keep RVC Transformer latency bounded."""
    max_samples = int(max_window_sec * sr)
    if audio_16k.size <= max_samples:
        return [audio_16k]

    min_samples = int(2.5 * sr)
    search_radius = int(1.2 * sr)
    win = int(0.04 * sr)  # 40ms energy window

    segments: List[np.ndarray] = []
    pos = 0
    total = audio_16k.size

    while total - pos > max_samples:
        target = pos + max_samples - search_radius // 2
        lo = max(pos + min_samples, target - search_radius)
        hi = min(total - int(0.5 * sr), pos + max_samples)
        if hi <= lo + win:
            split_at = pos + max_samples
        else:
            region = np.abs(audio_16k[lo:hi])
            kernel = np.ones(win, dtype=np.float32) / win
            smooth = np.convolve(region, kernel, mode="valid")
            split_at = lo + int(np.argmin(smooth)) + win // 2
        segments.append(audio_16k[pos:split_at])
        pos = split_at

    if pos < total:
        segments.append(audio_16k[pos:])
    return segments


class _LoadedRVCModel:
    """Holds one loaded RVC generator + optional FAISS index."""

    def __init__(self, spec: RVCVoiceSpec, device: str):
        import faiss
        import torch
        from backend.voice.rvc_models_arch import SynthesizerTrnMs768NSFsid

        self.spec = spec
        self.device = torch.device(device)

        ckpt = torch.load(str(spec.model_path), map_location="cpu", weights_only=False)
        cfg = ckpt.get("config")
        if not isinstance(cfg, (list, tuple)) or len(cfg) < 18:
            raise ValueError(f"Unsupported RVC checkpoint config in {spec.model_path}")

        raw_sr = ckpt.get("sr", cfg[-1])
        if isinstance(raw_sr, str):
            sr_txt = raw_sr.strip().lower()
            if sr_txt.endswith("k") and sr_txt[:-1].isdigit():
                self.tgt_sr = int(sr_txt[:-1]) * 1000
            elif sr_txt.isdigit():
                self.tgt_sr = int(sr_txt)
            else:
                self.tgt_sr = int(cfg[-1])
        else:
            self.tgt_sr = int(raw_sr or cfg[-1])
        # RVC config[16] is spk_embed_dim (usually 109); align config[-1] as integer sr.
        net_g = SynthesizerTrnMs768NSFsid(*cfg)
        # Clear dec.enc references if present in v2 ckpt; standard v2 excludes enc_q during inference
        net_g.load_state_dict(ckpt["weight"], strict=True)
        net_g.eval().to(self.device)
        net_g.remove_weight_norm()
        self.net_g = net_g

        self.index = None
        self.big_npy: Optional[np.ndarray] = None
        if spec.index_path.exists():
            try:
                index = faiss.read_index(str(spec.index_path))
                self.index = index
                if getattr(index, "ntotal", 0) > 0:
                    self.big_npy = index.reconstruct_n(0, index.ntotal)
            except Exception as idx_err:
                app_logger.warning(f"[RVC] FAISS index load skipped for {spec.agent_id}: {idx_err}")


class RVCVoiceEngine:
    """Thread-safe local RVC v2 engine converting EdgeTTS audio into LEON and WESKER voices."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._device: Optional[str] = None
        self._hubert = None
        self._rmvpe = None
        self._models: Dict[str, _LoadedRVCModel] = {}
        self._highpass_ba: Optional[Tuple[np.ndarray, np.ndarray]] = None

    @staticmethod
    def normalize_agent_id(agent_or_voice: Optional[str]) -> Optional[str]:
        if not agent_or_voice:
            return None
        key = str(agent_or_voice).strip().lower()
        if key in ("leon", "rvc-leon", "leon_kennedy", "leon s kennedy"):
            return "leon"
        if key in ("wesker", "rvc-wesker", "albert_wesker", "albert wesker"):
            return "wesker"
        if key in ("dimitrescu", "dimistreu", "rvc-dimitrescu", "lady dimitrescu", "alcina dimitrescu", "alcina"):
            return "dimitrescu"
        if key in ("doom", "rvc-doom", "dr doom", "dr. doom", "doctor doom", "victor von doom"):
            return "doom"
        return None

    def get_base_tts_voice(self, agent_id: str) -> str:
        norm = self.normalize_agent_id(agent_id)
        if norm and norm in VOICE_SPECS:
            return VOICE_SPECS[norm].base_tts_voice
        return os.getenv("ADA_VOICE") or os.getenv("ADA_TTS_VOICE") or "en-GB-SoniaNeural"

    def is_available(self, agent_id: str) -> bool:
        norm = self.normalize_agent_id(agent_id)
        if not norm or norm not in VOICE_SPECS:
            return False
        spec = VOICE_SPECS[norm]
        assets_ok = (
            (ASSETS_DIR / "contentvec_config.json").exists()
            and (ASSETS_DIR / "contentvec_pytorch_model.bin").exists()
            and (ASSETS_DIR / "rmvpe.pt").exists()
        )
        return assets_ok and spec.model_path.exists()

    def get_status(self) -> Dict[str, Any]:
        assets_ok = {
            "contentvec": (ASSETS_DIR / "contentvec_pytorch_model.bin").exists()
            and (ASSETS_DIR / "contentvec_config.json").exists(),
            "rmvpe": (ASSETS_DIR / "rmvpe.pt").exists(),
        }
        voices: Dict[str, Any] = {}
        for key, spec in VOICE_SPECS.items():
            voices[key] = {
                "agent_id": key,
                "display_name": spec.display_name,
                "available": self.is_available(key),
                "loaded": key in self._models,
                "model_file": spec.model_path.name,
                "index_file": spec.index_path.name if spec.index_path.exists() else None,
                "base_tts_voice": spec.base_tts_voice,
                "pitch_shift": spec.default_pitch,
                "engine": "RVC v2 (ContentVec + RMVPE + HiFi-GAN)" if self.is_available(key) else "EdgeTTS fallback",
            }
        return {
            "device": self._device or "auto",
            "assets": assets_ok,
            "voices": voices,
        }

    def _ensure_shared_assets(self) -> None:
        import torch
        from scipy.signal import butter
        from transformers import HubertConfig, HubertModel
        from backend.voice.rvc_models_arch import RMVPEPitchExtractor

        if self._device is None:
            self._device = "cuda" if torch.cuda.is_available() else "cpu"
            if self._device == "cpu":
                try:
                    cpu_threads = min(8, max(2, os.cpu_count() or 4))
                    torch.set_num_threads(cpu_threads)
                except Exception:
                    pass

        if self._highpass_ba is None:
            self._highpass_ba = butter(N=5, Wn=48, btype="high", fs=16000)

        if self._hubert is None:
            cfg_path = ASSETS_DIR / "contentvec_config.json"
            bin_path = ASSETS_DIR / "contentvec_pytorch_model.bin"
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg_dict = json.load(f)
            hubert_cfg = HubertConfig(**cfg_dict)
            hubert = HubertModel(hubert_cfg)
            state_dict = torch.load(str(bin_path), map_location="cpu", weights_only=False)
            hubert.load_state_dict(state_dict, strict=False)
            hubert.eval().to(self._device)
            self._hubert = hubert

        if self._rmvpe is None:
            rmvpe_path = ASSETS_DIR / "rmvpe.pt"
            self._rmvpe = RMVPEPitchExtractor(str(rmvpe_path), device=self._device)

    def _get_or_load_model(self, agent_id: str) -> _LoadedRVCModel:
        if agent_id not in self._models:
            self._ensure_shared_assets()
            spec = VOICE_SPECS[agent_id]
            t0 = time.perf_counter()
            self._models[agent_id] = _LoadedRVCModel(spec, device=self._device or "cpu")
            app_logger.info(
                f"[RVC] Loaded voice model '{agent_id}' ({spec.model_path.name}, sr={self._models[agent_id].tgt_sr}) in {time.perf_counter() - t0:.2f}s"
            )
        return self._models[agent_id]

    def preload(self, agent_id: Optional[str] = None) -> Dict[str, bool]:
        """Preload shared assets and one or all RVC voice models."""
        with self._lock:
            results: Dict[str, bool] = {}
            targets = [self.normalize_agent_id(agent_id)] if agent_id else list(VOICE_SPECS.keys())
            for target in targets:
                if not target or not self.is_available(target):
                    if target:
                        results[target] = False
                    continue
                self._get_or_load_model(target)
                results[target] = True
            return results

    def _convert_window(
        self,
        model: _LoadedRVCModel,
        audio_16k: np.ndarray,
        f0_up_key: int,
        index_rate: float,
        rms_mix_rate: float,
        protect: float,
    ) -> np.ndarray:
        import torch
        import torch.nn.functional as F
        from scipy.signal import filtfilt

        if audio_16k.size < 320:
            return np.zeros(int(audio_16k.size * model.tgt_sr / 16000), dtype=np.float32)

        assert self._highpass_ba is not None
        assert self._hubert is not None
        assert self._rmvpe is not None

        bh, ah = self._highpass_ba
        filtered = filtfilt(bh, ah, audio_16k) if audio_16k.size > 36 else audio_16k

        # Short fade/reflection padding preserves consonants cleanly without long CPU overhead
        t_pad = 4800  # 0.30 s @ 16 kHz = 30 frames @ 100 Hz
        pad_mode = "reflect" if filtered.size > t_pad else "constant"
        audio_pad = np.pad(filtered, (t_pad, t_pad), mode=pad_mode).astype(np.float32, copy=False)

        # Pad tail slightly so 50 Hz ContentVec frames cover full duration cleanly
        rem = (320 - (audio_pad.size % 320)) % 320
        if rem > 0:
            audio_pad = np.pad(audio_pad, (0, rem), mode="constant")

        # 1. Normalized ContentVec feature extraction (50 Hz, 768-dim)
        mean = float(audio_pad.mean())
        std = float(np.sqrt(audio_pad.var() + 1e-7))
        norm_wav = ((audio_pad - mean) / std).astype(np.float32, copy=False)

        with torch.no_grad():
            wav_tensor = torch.from_numpy(norm_wav).unsqueeze(0).to(model.device)
            feats = self._hubert(wav_tensor).last_hidden_state.float()  # [1, T_50, 768]

            if protect < 0.5:
                feats0 = feats.clone()
            else:
                feats0 = None

            # 2. FAISS Index Retrieval at 50 Hz
            if model.index is not None and model.big_npy is not None and index_rate > 0:
                npy = feats[0].detach().cpu().numpy().astype(np.float32, copy=False)
                k = min(8, int(model.index.ntotal))
                if k >= 1:
                    scores, ix = model.index.search(npy, k=k)
                    valid_entries = (ix >= 0) & np.isfinite(scores) & (scores < 1e12)
                    valid_rows = np.any(valid_entries, axis=1)
                    if np.any(valid_rows):
                        safe_ix = np.clip(ix, 0, model.big_npy.shape[0] - 1)
                        safe_scores = np.where(valid_entries, scores.astype(np.float64), 1.0)
                        inv_sq = np.where(valid_entries, 1.0 / np.maximum(safe_scores * safe_scores, 1e-6), 0.0)
                        row_sums = np.maximum(inv_sq.sum(axis=1, keepdims=True), 1e-12)
                        weights = (inv_sq / row_sums).astype(np.float32)
                        retrieved = np.sum(model.big_npy[safe_ix] * weights[:, :, None], axis=1)
                        blended = npy.copy()
                        blended[valid_rows] = retrieved[valid_rows] * index_rate + npy[valid_rows] * (1.0 - index_rate)
                        feats = torch.from_numpy(blended.astype(np.float32)).unsqueeze(0).to(model.device)

            # 3. Upsample 50 Hz -> 100 Hz to match RMVPE & Synthesizer grid
            feats = F.interpolate(feats.permute(0, 2, 1), scale_factor=2, mode="nearest").permute(0, 2, 1)
            if feats0 is not None:
                feats0 = F.interpolate(feats0.permute(0, 2, 1), scale_factor=2, mode="nearest").permute(0, 2, 1)

            # 4. RMVPE F0 extraction (100 Hz) + octave/semitone shift
            f0 = self._rmvpe.infer_f0(audio_pad, thred=0.03)
            if f0_up_key != 0:
                voiced = f0 > 0
                f0[voiced] *= 2.0 ** (float(f0_up_key) / 12.0)

            p_len = min(int(feats.shape[1]), int(f0.shape[0]))
            feats = feats[:, :p_len, :]
            if feats0 is not None:
                feats0 = feats0[:, :p_len, :]
            f0 = f0[:p_len]

            # 5. Apply `protect` on unvoiced/breathy frames to preserve EdgeTTS diction
            if feats0 is not None and protect < 0.5:
                pitchff = f0.copy()
                pitchff[pitchff > 0] = 1.0
                pitchff[pitchff < 1] = protect
                pitchff_t = torch.from_numpy(pitchff.astype(np.float32)).to(model.device).view(1, p_len, 1)
                feats = feats * pitchff_t + feats0 * (1.0 - pitchff_t)

            # 6. Coarse mel-bin pitch quantization (0 = unvoiced, 1..255 = voiced)
            f0_mel_min = 1127.0 * np.log(1.0 + 50.0 / 700.0)
            f0_mel_max = 1127.0 * np.log(1.0 + 1100.0 / 700.0)
            f0_mel = 1127.0 * np.log(1.0 + np.maximum(f0, 0.0) / 700.0)
            voiced_mask = f0_mel > 0
            f0_mel[voiced_mask] = (f0_mel[voiced_mask] - f0_mel_min) * 254.0 / (f0_mel_max - f0_mel_min) + 1.0
            f0_mel[f0_mel <= 1.0] = 1.0
            f0_mel[f0_mel > 255.0] = 255.0
            f0_mel[~voiced_mask] = 0.0
            pitch_coarse = np.rint(f0_mel).astype(np.int64)

            p_len_t = torch.tensor([p_len], dtype=torch.long, device=model.device)
            pitch_t = torch.from_numpy(pitch_coarse).unsqueeze(0).to(model.device)
            nsff0_t = torch.from_numpy(f0.astype(np.float32)).unsqueeze(0).to(model.device)
            sid_t = torch.tensor([0], dtype=torch.long, device=model.device)

            audio_out = model.net_g.infer(feats, p_len_t, pitch_t, nsff0_t, sid_t)[0, 0].detach().cpu().numpy()

        # 7. RMS energy matching against source signal
        if audio_out.size > 0 and rms_mix_rate < 1.0:
            hop_out = max(1, model.tgt_sr // 100)
            rms_src = _compute_rms_envelope(audio_pad, frame_length=640, hop_length=160, out_len=audio_out.size)
            rms_opt = _compute_rms_envelope(audio_out, frame_length=4 * hop_out, hop_length=hop_out, out_len=audio_out.size)
            rms_opt = np.maximum(rms_opt, 1e-3)
            gain = np.power(rms_src, 1.0 - rms_mix_rate) * np.power(rms_opt, rms_mix_rate - 1.0)
            audio_out = (audio_out * gain).astype(np.float32, copy=False)

        # 8. Trim front/back reflection padding and tail alignment samples
        t_pad_tgt = int(t_pad * model.tgt_sr / 16000)
        rem_tgt = int(rem * model.tgt_sr / 16000)
        end_idx = audio_out.size - t_pad_tgt - rem_tgt
        if end_idx > t_pad_tgt + 160:
            trimmed = audio_out[t_pad_tgt:end_idx]
        else:
            trimmed = audio_out

        # Exact duration match to original unpadded 16k window
        expected_len = max(1, int(round(audio_16k.size * model.tgt_sr / 16000)))
        if trimmed.size > expected_len:
            trimmed = trimmed[:expected_len]

        # Short edge micro-fade (5ms) prevents clicks across split windows
        fade = min(int(0.005 * model.tgt_sr), trimmed.size // 4)
        if fade > 2:
            ramp = np.linspace(0.0, 1.0, num=fade, dtype=np.float32)
            trimmed[:fade] *= ramp
            trimmed[-fade:] *= ramp[::-1]

        return trimmed.astype(np.float32, copy=False)

    def convert_mp3(
        self,
        agent_id: str,
        mp3_bytes: bytes,
        f0_up_key: Optional[int] = None,
        index_rate: Optional[float] = None,
    ) -> Optional[bytes]:
        """Convert EdgeTTS MP3 bytes to target RVC character voice MP3 bytes.

        Returns None if the requested agent has no RVC model installed so caller can
        fall back to base EdgeTTS seamlessly.
        """
        norm = self.normalize_agent_id(agent_id)
        if not norm or not mp3_bytes or not self.is_available(norm):
            return None

        spec = VOICE_SPECS[norm]
        pitch = spec.default_pitch if f0_up_key is None else int(f0_up_key)
        idx_rate = spec.index_rate if index_rate is None else float(index_rate)

        t0 = time.perf_counter()
        audio_16k = decode_audio_bytes_16k(mp3_bytes)
        if audio_16k.size < 320:
            return None

        windows = _split_audio_windows(audio_16k)

        with self._lock:
            model = self._get_or_load_model(norm)
            out_chunks = [
                self._convert_window(
                    model=model,
                    audio_16k=win,
                    f0_up_key=pitch,
                    index_rate=idx_rate,
                    rms_mix_rate=spec.rms_mix_rate,
                    protect=spec.protect,
                )
                for win in windows
            ]

        merged = np.concatenate(out_chunks) if len(out_chunks) > 1 else out_chunks[0]
        peak = float(np.max(np.abs(merged))) if merged.size else 0.0
        if peak > 0.96:
            merged = (merged / peak) * 0.92
        elif 0.0 < peak < 0.45:
            # Gentle loudness lift when generator output sits quiet
            merged = merged * min(2.0, 0.78 / peak)

        mp3_out = encode_mp3_bytes(merged, sample_rate=model.tgt_sr)
        elapsed = time.perf_counter() - t0
        audio_dur = merged.size / float(model.tgt_sr)
        app_logger.info(
            f"[RVC] Converted '{norm}' ({len(windows)} win, {audio_dur:.2f}s audio -> {len(mp3_out)} bytes MP3) in {elapsed:.2f}s"
        )
        return mp3_out


rvc_voice_engine = RVCVoiceEngine()
