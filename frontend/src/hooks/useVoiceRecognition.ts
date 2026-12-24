import { useRef, useCallback, useState, useEffect } from 'react';

interface VoiceRecognitionResult {
  transcript: string;
  isFinal: boolean;
}

interface UseVoiceRecognitionOptions {
  onResult?: (result: VoiceRecognitionResult) => void;
  onEnd?: () => void;
  continuous?: boolean;
  language?: string;
}

export const useVoiceRecognition = (options: UseVoiceRecognitionOptions = {}) => {
  const { onResult, onEnd } = options;
  const [isListening, setIsListening] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [amplitude, setAmplitude] = useState(0);
  const audioContextRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const animFrameRef = useRef<number>(0);
  const streamRef = useRef<MediaStream | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const silenceTimerRef = useRef<any>(null);

  const clearSilenceTimer = useCallback(() => {
    if (silenceTimerRef.current) clearTimeout(silenceTimerRef.current);
  }, []);

  const resetSilenceTimer = useCallback(() => {
    clearSilenceTimer();
    silenceTimerRef.current = setTimeout(() => {
      if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
        mediaRecorderRef.current.stop();
      }
    }, 4000); // 4 seconds of silence stops it
  }, [clearSilenceTimer]);

  // Setup audio analyser for amplitude tracking
  const startAudioAnalysis = useCallback(async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const audioContext = new AudioContext();
      const analyser = audioContext.createAnalyser();
      analyser.fftSize = 256;
      const source = audioContext.createMediaStreamSource(stream);
      source.connect(analyser);

      audioContextRef.current = audioContext;
      analyserRef.current = analyser;

      const dataArray = new Uint8Array(analyser.frequencyBinCount);

      const updateAmplitude = () => {
        analyser.getByteFrequencyData(dataArray);
        let sum = 0;
        for (let i = 0; i < dataArray.length; i++) {
          sum += dataArray[i];
        }
        const avg = sum / dataArray.length / 255;
        setAmplitude(avg);

        if (avg > 0.05) {
          resetSilenceTimer();
        }

        animFrameRef.current = requestAnimationFrame(updateAmplitude);
      };
      updateAmplitude();
    } catch (e) {
      console.error('Microphone access denied:', e);
    }
  }, [resetSilenceTimer]);

  const stopAudioAnalysis = useCallback(() => {
    cancelAnimationFrame(animFrameRef.current);
    if (audioContextRef.current) {
      audioContextRef.current.close();
      audioContextRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach(track => track.stop());
      streamRef.current = null;
    }
    setAmplitude(0);
  }, []);

  const startListening = useCallback(async () => {
    // Mute any old speech
    if (typeof window !== 'undefined' && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }

    try {
      stopAudioAnalysis();

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      let mimeType = 'audio/webm';
      if (typeof MediaRecorder !== 'undefined') {
        if (MediaRecorder.isTypeSupported('audio/webm;codecs=opus')) {
          mimeType = 'audio/webm;codecs=opus';
        } else if (MediaRecorder.isTypeSupported('audio/webm')) {
          mimeType = 'audio/webm';
        } else if (MediaRecorder.isTypeSupported('audio/mp4')) {
          mimeType = 'audio/mp4';
        }
      }

      const mediaRecorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      mediaRecorderRef.current = mediaRecorder;
      audioChunksRef.current = [];

      mediaRecorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) {
          audioChunksRef.current.push(event.data);
        }
      };

      mediaRecorder.onstart = () => {
        setIsListening(true);
        startAudioAnalysis();
        resetSilenceTimer();
        setInterimTranscript('Listening to your voice...');
      };

      mediaRecorder.onstop = async () => {
        clearSilenceTimer();
        setIsListening(false);
        stopAudioAnalysis();
        setInterimTranscript('Transcribing...');

        if (audioChunksRef.current.length === 0) {
          setInterimTranscript('');
          onEnd?.();
          return;
        }

        const audioBlob = new Blob(audioChunksRef.current, { type: mimeType || 'audio/webm' });

        try {
          const response = await fetch('http://127.0.0.1:8000/api/voice/transcribe', {
            method: 'POST',
            body: audioBlob
          });

          if (response.ok) {
            const data = await response.json();
            if (data.transcript && data.transcript.trim()) {
              setInterimTranscript('');
              const raw = data.transcript.trim();
              // Clean natural wake phrase prefix if present
              const clean = raw.replace(/^(hey|hi|hello|ok|okay)?\s*(ada|ayda|aida|eda|ida)[\s,.:;!?]*/i, '').trim() || raw;
              onResult?.({ transcript: clean, isFinal: true });
            } else {
              setInterimTranscript('');
            }
          } else {
            console.error('Transcription failed on server');
            setInterimTranscript('');
          }
        } catch (error) {
          console.error('Error uploading audio:', error);
          setInterimTranscript('');
        }

        onEnd?.();
      };

      mediaRecorder.start(200);
    } catch (e: any) {
      console.error('Microphone access error:', e);
      setIsListening(false);
    }
  }, [onResult, onEnd, startAudioAnalysis, stopAudioAnalysis, resetSilenceTimer, clearSilenceTimer]);

  const stopListening = useCallback(() => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
      mediaRecorderRef.current.stop();
    }
  }, []);

  const toggleListening = useCallback(() => {
    if (isListening) {
      stopListening();
    } else {
      startListening();
    }
  }, [isListening, startListening, stopListening]);

  useEffect(() => {
    return () => {
      stopListening();
      stopAudioAnalysis();
      clearSilenceTimer();
    };
  }, [clearSilenceTimer, stopAudioAnalysis, stopListening]);

  return {
    isListening,
    interimTranscript,
    amplitude,
    startListening,
    stopListening,
    toggleListening,
  };
};

// Active studio audio element tracking
const ADA_TTS_BOOT_TOKEN = Date.now().toString(36);
let activeAudio: HTMLAudioElement | null = null;
let activeAudioStartedAt = 0;
let lastSpokenText = '';
let lastSpokenTime = 0;

/**
 * Returns true while ADA's active studio audio element is actively playing
 * (bounded by a 10s safety window so a stalled stream never mutes future greetings).
 */
export const isAdaSpeaking = (): boolean =>
  Boolean(
    activeAudio &&
    !activeAudio.paused &&
    !activeAudio.ended &&
    (Date.now() - activeAudioStartedAt < 10000)
  );

export const stopAdaSpeaking = () => {
  if (activeAudio) {
    try {
      activeAudio.pause();
      activeAudio.currentTime = 0;
    } catch {}
    activeAudio = null;
    activeAudioStartedAt = 0;
  }
  if (typeof window !== 'undefined' && window.speechSynthesis) {
    try {
      window.speechSynthesis.cancel();
    } catch {}
  }
};

/**
 * ADA Single-Voice Engine:
 * Strictly uses the ADA V2 Studio Neural Voice (nazirlouis/ada_v2 en-GB-SoniaNeural / Kore persona).
 * Never uses Windows SAPI / Zira robotic voices.
 * Deduplicates calls to prevent two voices from ever playing at once.
 */
export interface SpokenSegment {
  text: string;
  agent?: string;
}

export interface VoicePlaybackStatus {
  active: boolean;
  phase: 'idle' | 'synthesizing' | 'playing';
  agent: string | null;
}

let activePlaybackSeqId = 0;
let currentVoiceStatus: VoicePlaybackStatus = { active: false, phase: 'idle', agent: null };
const voiceStatusListeners = new Set<(st: VoicePlaybackStatus) => void>();

function setVoicePlaybackStatus(next: VoicePlaybackStatus) {
  currentVoiceStatus = next;
  voiceStatusListeners.forEach((cb) => {
    try {
      cb(next);
    } catch {}
  });
}

export function subscribeVoicePlayback(cb: (st: VoicePlaybackStatus) => void): () => void {
  voiceStatusListeners.add(cb);
  try {
    cb(currentVoiceStatus);
  } catch {}
  return () => {
    voiceStatusListeners.delete(cb);
  };
}

export function stopSpeaking() {
  activePlaybackSeqId += 1;
  if (activeAudio) {
    try {
      activeAudio.pause();
      activeAudio.currentTime = 0;
    } catch {}
    activeAudio = null;
    activeAudioStartedAt = 0;
  }
  if (typeof window !== 'undefined' && window.speechSynthesis) {
    try {
      window.speechSynthesis.cancel();
    } catch {}
  }
  setVoicePlaybackStatus({ active: false, phase: 'idle', agent: null });
}

function buildTtsUrl(cleanText: string, normAgent: string): string {
  const agentParam = normAgent ? `&agent=${encodeURIComponent(normAgent)}` : '';
  return `http://127.0.0.1:8000/api/tts?text=${encodeURIComponent(cleanText)}${agentParam}&_v=${ADA_TTS_BOOT_TOKEN}`;
}

function splitSpeechChunks(text: string, normAgent: string): string[] {
  const clean = (text || '').replace(/\s+/g, ' ').trim();
  const isRvc = normAgent === 'leon' || normAgent === 'wesker' || normAgent === 'dimitrescu' || normAgent === 'doom';
  // Larger natural chunks eliminate choppy mid-sentence pauses while keeping first-byte latency snappy
  const maxChars = isRvc ? 170 : 260;
  if (clean.length <= maxChars) return [clean];

  const sentences = clean.match(/[^.!?;\n]+[.!?;]?/g) || [clean];
  const chunks: string[] = [];
  let cur = '';
  for (const raw of sentences) {
    const part = raw.trim();
    if (!part) continue;
    if (part.length > maxChars) {
      if (cur) {
        chunks.push(cur);
        cur = '';
      }
      const words = part.split(' ');
      let buf = '';
      for (const w of words) {
        if (!buf) buf = w;
        else if (buf.length + 1 + w.length <= maxChars) buf += ` ${w}`;
        else {
          chunks.push(buf);
          buf = w;
        }
      }
      if (buf) cur = buf;
      continue;
    }
    if (!cur) cur = part;
    else if (cur.length + 1 + part.length <= maxChars) cur += ` ${part}`;
    else {
      chunks.push(cur);
      cur = part;
    }
  }
  if (cur) chunks.push(cur);
  return chunks.length ? chunks : [clean];
}

// Real in-memory blob URL cache so prefetched chunks play instantaneously (<5ms) with zero double-synthesis
const ttsBlobCache = new Map<string, Promise<string | null>>();

function fetchTtsBlobUrl(cleanText: string, normAgent: string): Promise<string | null> {
  const url = buildTtsUrl(cleanText, normAgent);
  const cached = ttsBlobCache.get(url);
  if (cached) return cached;
  const p = fetch(url)
    .then((res) => (res.ok ? res.blob() : null))
    .then((blob) => (blob && blob.size > 64 ? URL.createObjectURL(blob) : null))
    .catch(() => null);
  ttsBlobCache.set(url, p);
  // Keep cache bounded
  if (ttsBlobCache.size > 24) {
    const oldestKey = ttsBlobCache.keys().next().value;
    if (oldestKey) {
      const oldP = ttsBlobCache.get(oldestKey);
      ttsBlobCache.delete(oldestKey);
      oldP?.then((objUrl) => {
        if (objUrl) URL.revokeObjectURL(objUrl);
      }).catch(() => {});
    }
  }
  return p;
}

function prefetchTtsChunk(cleanText: string, normAgent: string) {
  if (!cleanText) return;
  fetchTtsBlobUrl(cleanText, normAgent).catch(() => {});
}

async function playSingleUtterance(
  cleanText: string,
  normAgent: string,
  seqId: number,
  onFinished?: () => void,
  nextPrefetches?: { text: string; agent: string }[]
) {
  try {
    const speakerLabel = normAgent || 'ada';
    setVoicePlaybackStatus({ active: true, phase: 'synthesizing', agent: speakerLabel });
    console.info('[ADA Voice] Speaking:', speakerLabel, cleanText);

    // Kick off prefetch for upcoming chunks RIGHT AWAY (don't wait until onplaying!)
    if (nextPrefetches && nextPrefetches.length > 0) {
      for (const np of nextPrefetches.slice(0, 2)) {
        if (np.text) prefetchTtsChunk(np.text, np.agent);
      }
    }

    const blobUrl = await fetchTtsBlobUrl(cleanText, normAgent);
    if (seqId !== activePlaybackSeqId) return;

    const src = blobUrl || buildTtsUrl(cleanText, normAgent);
    const audio = new Audio(src);
    audio.preload = 'auto';
    audio.playbackRate = 1.0;
    activeAudio = audio;
    activeAudioStartedAt = Date.now();

    let finished = false;
    const finishOnce = (continueNext: boolean) => {
      if (finished) return;
      finished = true;
      if (activeAudio === audio) {
        activeAudio = null;
        activeAudioStartedAt = 0;
      }
      if (continueNext && seqId === activePlaybackSeqId && onFinished) {
        onFinished();
      } else if (seqId === activePlaybackSeqId) {
        setVoicePlaybackStatus({ active: false, phase: 'idle', agent: null });
      }
    };

    audio.onplaying = () => {
      if (seqId === activePlaybackSeqId && activeAudio === audio) {
        setVoicePlaybackStatus({ active: true, phase: 'playing', agent: speakerLabel });
      }
    };
    audio.onended = () => finishOnce(true);
    audio.onerror = () => finishOnce(true);
    audio.onpause = () => {
      if (!audio.ended) finishOnce(false);
    };

    audio.play().catch((err) => {
      console.warn('[ADA Voice] Audio playback note:', err);
      finishOnce(true);
    });
  } catch (e) {
    console.error('[ADA Voice] Playback initialization error:', e);
    activeAudio = null;
    activeAudioStartedAt = 0;
    if (seqId === activePlaybackSeqId && onFinished) {
      onFinished();
    } else if (seqId === activePlaybackSeqId) {
      setVoicePlaybackStatus({ active: false, phase: 'idle', agent: null });
    }
  }
}

export const speakSequence = (segments: SpokenSegment[]) => {
  const expanded: { text: string; agent: string }[] = [];
  for (const seg of segments || []) {
    const raw = (seg.text || '').replace(/[*#_`]/g, '').trim();
    if (!raw) continue;
    const norm = (seg.agent || '').trim().toLowerCase();
    const resolved = norm === 'ada' ? '' : norm;
    for (const chunk of splitSpeechChunks(raw, resolved)) {
      expanded.push({ text: chunk, agent: resolved });
    }
  }
  if (expanded.length === 0) return;

  stopSpeaking();
  const seqId = activePlaybackSeqId;
  const playAt = (idx: number) => {
    if (seqId !== activePlaybackSeqId || idx >= expanded.length) {
      if (seqId === activePlaybackSeqId) {
        setVoicePlaybackStatus({ active: false, phase: 'idle', agent: null });
      }
      return;
    }
    const item = expanded[idx];
    const upcoming = expanded.slice(idx + 1, idx + 3);
    playSingleUtterance(item.text, item.agent, seqId, () => playAt(idx + 1), upcoming);
  };
  playAt(0);
};

export const speakResponse = (text: string, agent?: string) => {
  if (!text || !text.trim()) return;

  let cleanText = text.replace(/[*#_`]/g, '').trim();
  if (!cleanText) return;

  // Auto-detect leading [AGENT] speaker tag (e.g. "[LEON] ...", "[WESKER] ...", "[J.A.R.V.I.S.] ...")
  // so every squad member speaks in their own voice AND the bracket tag is never read aloud.
  let detectedAgent = '';
  const tagMatch = cleanText.match(/^\[(ada|leon|wesker|dimitrescu|doom|jarvis|j\.?a\.?r\.?v\.?i\.?s\.?|arya)\]\s*/i);
  if (tagMatch) {
    const rawTag = tagMatch[1].toLowerCase().replace(/\./g, '');
    detectedAgent = rawTag === 'jarvis' ? 'jarvis' : rawTag;
    cleanText = cleanText.slice(tagMatch[0].length).trim();
  }
  if (!cleanText) return;

  const normAgent = (agent ? agent.trim().toLowerCase() : '') || detectedAgent;
  const resolvedAgent = normAgent === 'ada' ? '' : normAgent;
  const dedupeKey = resolvedAgent ? `${resolvedAgent}:${cleanText}` : cleanText;

  // Prevent duplicate execution if triggered multiple times within 3 seconds
  const now = Date.now();
  if (dedupeKey === lastSpokenText && (now - lastSpokenTime < 3000)) {
    return;
  }
  lastSpokenText = dedupeKey;
  lastSpokenTime = now;

  const chunks = splitSpeechChunks(cleanText, resolvedAgent);
  stopSpeaking();
  const seqId = activePlaybackSeqId;
  const playAt = (idx: number) => {
    if (seqId !== activePlaybackSeqId || idx >= chunks.length) {
      if (seqId === activePlaybackSeqId) {
        setVoicePlaybackStatus({ active: false, phase: 'idle', agent: null });
      }
      return;
    }
    const upcoming = chunks.slice(idx + 1, idx + 3).map((t) => ({ text: t, agent: resolvedAgent }));
    playSingleUtterance(chunks[idx], resolvedAgent, seqId, () => playAt(idx + 1), upcoming);
  };
  playAt(0);
};
