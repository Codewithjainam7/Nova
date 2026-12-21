import { useState, useRef, useCallback, useEffect } from 'react';
import { speakResponse, stopSpeaking, subscribeVoicePlayback } from './useVoiceRecognition';

export interface SkydiveLiveStep {
  ts: number;
  kind: string;
  detail: string;
}

export interface SkydiveLiveState {
  active: boolean;
  mode: string;
  current_goal: string;
  target_window: string;
  uia_count: number;
  last_action: string;
  steps: SkydiveLiveStep[];
  pending_confirm: { goal: string; reason: string; risk_words?: string[] } | null;
}

const API_BASE = 'http://127.0.0.1:8000';
const TARGET_SR = 16000;
const PREROLL_MS = 480;
const SILENCE_HANG_MS = 1050;
const MAX_UTTERANCE_MS = 11000;

function downsampleTo16k(input: Float32Array, srcRate: number): Float32Array {
  if (srcRate === TARGET_SR) return input;
  const ratio = srcRate / TARGET_SR;
  const outLen = Math.max(1, Math.floor(input.length / ratio));
  const out = new Float32Array(outLen);
  for (let i = 0; i < outLen; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    let cnt = 0;
    for (let j = start; j < end; j++) {
      sum += input[j];
      cnt += 1;
    }
    out[i] = cnt > 0 ? sum / cnt : input[start] || 0;
  }
  return out;
}

function encodeWav16k(chunks: Float32Array[], totalSamples: number): Blob {
  const byteLen = totalSamples * 2;
  const buffer = new ArrayBuffer(44 + byteLen);
  const view = new DataView(buffer);
  const writeStr = (off: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + byteLen, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, TARGET_SR, true);
  view.setUint32(28, TARGET_SR * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, byteLen, true);

  let offset = 44;
  for (const ch of chunks) {
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      offset += 2;
    }
  }
  return new Blob([buffer], { type: 'audio/wav' });
}

export function useSkydiveLive() {
  const [isLiveOn, setIsLiveOn] = useState(false);
  const [isListeningSpeech, setIsListeningSpeech] = useState(false);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [isExecuting, setIsExecuting] = useState(false);
  const [lastHeard, setLastHeard] = useState('');
  const [lastSttEngine, setLastSttEngine] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [liveState, setLiveState] = useState<SkydiveLiveState>({
    active: false,
    mode: 'idle',
    current_goal: '',
    target_window: '',
    uia_count: 0,
    last_action: '',
    steps: [],
    pending_confirm: null,
  });

  const liveRef = useRef(false);
  const executingRef = useRef(false);
  const transcribingRef = useRef(false);
  const speakingRef = useRef(false);
  const speakingSinceRef = useRef(0);
  const streamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const sinkRef = useRef<GainNode | null>(null);
  const prerollRef = useRef<Float32Array[]>([]);
  const prerollSamplesRef = useRef(0);
  const activeChunksRef = useRef<Float32Array[]>([]);
  const activeSamplesRef = useRef(0);
  const isRecordingRef = useRef(false);
  const loudTicksRef = useRef(0);
  const speechStartedAtRef = useRef(0);
  const lastLoudAtRef = useRef(0);
  const noiseFloorRef = useRef(0.01);
  const lastEscRef = useRef(0);

  useEffect(() => {
    return subscribeVoicePlayback((st) => {
      const next = Boolean(st.active);
      speakingRef.current = next;
      speakingSinceRef.current = next ? Date.now() : 0;
    });
  }, []);

  const stopMicHardware = useCallback(() => {
    isRecordingRef.current = false;
    activeChunksRef.current = [];
    activeSamplesRef.current = 0;
    prerollRef.current = [];
    prerollSamplesRef.current = 0;
    setIsListeningSpeech(false);
    try {
      processorRef.current?.disconnect();
    } catch {}
    processorRef.current = null;
    try {
      sinkRef.current?.disconnect();
    } catch {}
    sinkRef.current = null;
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
  }, []);

  const stopLive = useCallback(async () => {
    liveRef.current = false;
    setIsLiveOn(false);
    stopMicHardware();
    try {
      const r = await fetch(`${API_BASE}/api/skydive/session/stop`, { method: 'POST' });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d.live_session) setLiveState(d.live_session);
      }
    } catch {}
  }, [stopMicHardware]);

  const executeInstruction = useCallback(
    async (instruction: string, approved = false) => {
      const cmd = (instruction || '').trim();
      if (!cmd) return;
      executingRef.current = true;
      setIsExecuting(true);
      setLastHeard(cmd);
      setErrorMsg(null);
      try {
        const r = await fetch(`${API_BASE}/api/skydive/execute`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ instruction: cmd, approved, max_steps: 10 }),
        });
        const rawText = await r.text();
        let d: any = {};
        try {
          d = rawText ? JSON.parse(rawText) : {};
        } catch {
          setErrorMsg(rawText.slice(0, 160) || `HTTP ${r.status}`);
          return;
        }
        if (!r.ok && !d.status) {
          setErrorMsg(String(d.detail || d.summary || `HTTP ${r.status}`));
          return;
        }
        setLiveState((prev) => ({
          active: Boolean(d.active ?? prev.active),
          mode: String(d.mode || prev.mode),
          current_goal: String(d.current_goal || cmd),
          target_window: String(d.target_window || prev.target_window),
          uia_count: Number(d.uia_count ?? prev.uia_count),
          last_action: String(d.last_action || d.summary || ''),
          steps: Array.isArray(d.steps) ? d.steps : prev.steps,
          pending_confirm: d.needs_confirm || d.pending_confirm || null,
        }));

        if (d.status === 'stopped') {
          liveRef.current = false;
          setIsLiveOn(false);
          stopMicHardware();
        }
        const spoken = String(d.spoken_summary || d.summary || '').trim();
        if (spoken) {
          speakResponse(spoken.slice(0, 110), 'dimitrescu');
        }
      } catch (e: any) {
        setErrorMsg(e?.message || 'Skydive backend unreachable.');
      } finally {
        executingRef.current = false;
        setIsExecuting(false);
      }
    },
    [stopMicHardware]
  );

  const approvePending = useCallback(async () => {
    const goal = liveState.pending_confirm?.goal;
    if (!goal) return;
    await executeInstruction(goal, true);
  }, [executeInstruction, liveState.pending_confirm]);

  const cancelPending = useCallback(() => {
    setLiveState((prev) => ({ ...prev, pending_confirm: null, mode: liveRef.current ? 'listening' : 'idle' }));
    speakResponse('Cancelled.', 'dimitrescu');
  }, []);

  const flushAndTranscribe = useCallback(
    async (chunks: Float32Array[], totalSamples: number) => {
      if (!liveRef.current || totalSamples < TARGET_SR * 0.35) return;
      const wavBlob = encodeWav16k(chunks, totalSamples);
      transcribingRef.current = true;
      setIsTranscribing(true);
      try {
        const resp = await fetch(`${API_BASE}/api/voice/transcribe`, {
          method: 'POST',
          headers: { 'Content-Type': 'audio/wav' },
          body: wavBlob,
        });
        if (resp.ok) {
          const data = await resp.json().catch(() => ({}));
          const eng = data.model && data.model !== 'none' ? `${data.provider}/${data.model}` : '';
          if (eng) setLastSttEngine(eng);
          const text = String(data.transcript || '').trim();
          if (text.length >= 2 && liveRef.current) {
            await executeInstruction(text);
          }
        }
      } catch {}
      finally {
        transcribingRef.current = false;
        setIsTranscribing(false);
      }
    },
    [executeInstruction]
  );

  const startVadLoop = useCallback(async () => {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    if (!liveRef.current) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    streamRef.current = stream;

    const ctx = new AudioContext();
    await ctx.resume().catch(() => {});
    const src = ctx.createMediaStreamSource(stream);
    // 2048-sample PCM frame (~42ms at 48kHz) — zero requestAnimationFrame throttling behind Brave!
    const proc = ctx.createScriptProcessor(2048, 1, 1);
    const silentGain = ctx.createGain();
    silentGain.gain.value = 0;
    audioCtxRef.current = ctx;
    processorRef.current = proc;
    sinkRef.current = silentGain;

    const maxPrerollSamples = Math.floor((TARGET_SR * PREROLL_MS) / 1000);

    proc.onaudioprocess = (ev) => {
      if (!liveRef.current) return;
      const now = Date.now();

      // Safety unlock if playback status ever stalled
      if (speakingRef.current && speakingSinceRef.current > 0 && now - speakingSinceRef.current > 10000) {
        speakingRef.current = false;
        speakingSinceRef.current = 0;
      }

      const raw = ev.inputBuffer.getChannelData(0);
      let sq = 0;
      for (let i = 0; i < raw.length; i++) sq += raw[i] * raw[i];
      const rms = Math.sqrt(sq / raw.length);
      const down = downsampleTo16k(raw, ctx.sampleRate);

      const busy = speakingRef.current || executingRef.current || transcribingRef.current;
      if (busy) {
        if (isRecordingRef.current) {
          isRecordingRef.current = false;
          activeChunksRef.current = [];
          activeSamplesRef.current = 0;
          setIsListeningSpeech(false);
        }
        prerollRef.current = [];
        prerollSamplesRef.current = 0;
        loudTicksRef.current = 0;
        return;
      }

      // Maintain circular ~480ms PCM pre-roll buffer so opening syllables ("Open", "Switch") are NEVER clipped!
      if (!isRecordingRef.current) {
        prerollRef.current.push(down);
        prerollSamplesRef.current += down.length;
        while (prerollSamplesRef.current > maxPrerollSamples && prerollRef.current.length > 1) {
          const drop = prerollRef.current.shift()!;
          prerollSamplesRef.current -= drop.length;
        }
        // Track gentle ambient noise floor (slow upward, fast downward)
        if (rms < noiseFloorRef.current) {
          noiseFloorRef.current = noiseFloorRef.current * 0.8 + rms * 0.2;
        } else if (rms < noiseFloorRef.current * 2.1) {
          noiseFloorRef.current = noiseFloorRef.current * 0.985 + rms * 0.015;
        }
      }

      const threshold = Math.min(0.085, Math.max(0.036, noiseFloorRef.current * 2.9));

      if (rms > threshold) {
        loudTicksRef.current += 1;
        lastLoudAtRef.current = now;
        if (!isRecordingRef.current && loudTicksRef.current >= 3) {
          // Seed utterance with the full 480ms pre-roll buffer!
          isRecordingRef.current = true;
          activeChunksRef.current = [...prerollRef.current];
          activeSamplesRef.current = prerollSamplesRef.current;
          prerollRef.current = [];
          prerollSamplesRef.current = 0;
          speechStartedAtRef.current = now;
          setIsListeningSpeech(true);
        } else if (isRecordingRef.current) {
          activeChunksRef.current.push(down);
          activeSamplesRef.current += down.length;
        }
      } else {
        loudTicksRef.current = 0;
        if (isRecordingRef.current) {
          activeChunksRef.current.push(down);
          activeSamplesRef.current += down.length;
          const silentMs = now - lastLoudAtRef.current;
          const totalMs = now - speechStartedAtRef.current;
          if (silentMs > SILENCE_HANG_MS || totalMs > MAX_UTTERANCE_MS) {
            const chunks = activeChunksRef.current;
            const total = activeSamplesRef.current;
            isRecordingRef.current = false;
            activeChunksRef.current = [];
            activeSamplesRef.current = 0;
            setIsListeningSpeech(false);
            void flushAndTranscribe(chunks, total);
          }
        }
      }
    };

    src.connect(proc);
    proc.connect(silentGain);
    silentGain.connect(ctx.destination);
  }, [flushAndTranscribe]);

  const startLive = useCallback(async () => {
    setErrorMsg(null);
    stopSpeaking();
    liveRef.current = true;
    setIsLiveOn(true);
    try {
      const r = await fetch(`${API_BASE}/api/skydive/session/start`, { method: 'POST' });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d.live_session) setLiveState(d.live_session);
      }
      await startVadLoop();
      speakResponse('Skydive ready.', 'dimitrescu');
    } catch (e: any) {
      liveRef.current = false;
      setIsLiveOn(false);
      stopMicHardware();
      setErrorMsg(e?.message || 'Microphone or backend error starting Skydive Live.');
    }
  }, [startVadLoop, stopMicHardware]);

  const toggleLive = useCallback(() => {
    if (liveRef.current) stopLive();
    else startLive();
  }, [startLive, stopLive]);

  useEffect(() => {
    if (!isLiveOn) return;
    const id = window.setInterval(async () => {
      try {
        const r = await fetch(`${API_BASE}/api/skydive/status`);
        if (!r.ok) return;
        const d = await r.json().catch(() => ({}));
        if (d.live_session) setLiveState(d.live_session);
      } catch {}
    }, 1200);
    return () => window.clearInterval(id);
  }, [isLiveOn]);

  useEffect(() => {
    if (!isLiveOn) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        const now = Date.now();
        if (now - lastEscRef.current < 1000) stopLive();
        lastEscRef.current = now;
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isLiveOn, stopLive]);

  useEffect(() => {
    return () => {
      liveRef.current = false;
      stopMicHardware();
    };
  }, [stopMicHardware]);

  return {
    isLiveOn,
    isListeningSpeech,
    isTranscribing,
    isExecuting,
    lastHeard,
    lastSttEngine,
    errorMsg,
    liveState,
    startLive,
    stopLive,
    toggleLive,
    executeInstruction,
    approvePending,
    cancelPending,
  };
}
