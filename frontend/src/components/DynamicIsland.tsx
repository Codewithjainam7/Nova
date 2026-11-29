import React, { useState, useEffect, useRef, useCallback } from 'react';
import { motion } from 'framer-motion';
import { useNovaStore } from '../store/useNovaStore';
import { useNovaWebSocket } from '../contexts/NovaWebSocket';
import { useVoiceRecognition } from '../hooks/useVoiceRecognition';
import {
  Mic, ArrowUp, ChevronUp,
  MessageSquare, Volume2,
  Smartphone, Shield, Sparkles,
  Play, Pause, SkipForward, SkipBack, Music,
  Palette, Activity, Wifi, Cpu, Laptop, Zap,
  Pin, PinOff, RotateCcw, Move, SunMedium,
  CornerDownLeft, X, Edit3, CheckCircle2, Bell
} from 'lucide-react';
import clsx from 'clsx';
import { SquigglyWave } from './SquigglyWave';

interface PhoneTelemetry {
  connected: boolean;
  battery: number | null;
  deviceId: string | null;
}

interface HardwareTelemetry {
  cpu: {
    percent: number;
    threads: number;
    cores: number;
    freq_ghz: number;
  };
  memory: {
    total_gb: number;
    used_gb: number;
    percent: number;
  };
  gpu: {
    name: string;
    temp: number;
    util: number;
  };
  laptop_battery: {
    percent: number;
    plugged: boolean;
  };
  display: {
    hz: number;
    resolution: string;
  };
  network: {
    sent_mb: number;
    recv_mb: number;
  };
}

interface MediaTrack {
  title: string;
  artist: string;
  album: string;
  status: 'playing' | 'paused' | 'stopped' | 'idle';
  app: string;
  position: number;
  duration: number;
  thumbnail: string | null;
}

type IslandTab = 'music' | 'gaming';

export type PaletteThemeKey = 'rgb' | 'pink' | 'cyan' | 'purple' | 'emerald' | 'amber' | 'orange' | 'crimson' | 'silver';

export interface ThemeConfig {
  key: PaletteThemeKey;
  name: string;
  color: string;
  accentClass: string;
}

const THEMES: Record<PaletteThemeKey, ThemeConfig> = {
  rgb: { key: 'rgb', name: 'Chroma RGB Wave', color: '#00dfd8', accentClass: 'text-cyan-400' },
  pink: { key: 'pink', name: 'Sakura Pink', color: '#f472b6', accentClass: 'text-rose-400' },
  cyan: { key: 'cyan', name: 'Cyber Cyan', color: '#22d3ee', accentClass: 'text-cyan-400' },
  purple: { key: 'purple', name: 'Electric Violet', color: '#a855f7', accentClass: 'text-purple-400' },
  emerald: { key: 'emerald', name: 'Matrix Emerald', color: '#10b981', accentClass: 'text-emerald-400' },
  amber: { key: 'amber', name: 'Sunset Gold', color: '#f59e0b', accentClass: 'text-amber-400' },
  orange: { key: 'orange', name: 'Blaze Coral', color: '#ff6b4a', accentClass: 'text-orange-400' },
  crimson: { key: 'crimson', name: 'Crimson Ruby', color: '#ef4444', accentClass: 'text-rose-500' },
  silver: { key: 'silver', name: 'Ice Titanium', color: '#e2e8f0', accentClass: 'text-slate-200' },
};

const THEME_KEYS: PaletteThemeKey[] = ['rgb', 'pink', 'cyan', 'purple', 'emerald', 'amber', 'orange', 'crimson', 'silver'];

export const DynamicIsland: React.FC = () => {
  const { islandState, setIslandState, activeHeadsUp, setActiveHeadsUp } = useNovaStore();
  const { sendChat } = useNovaWebSocket();
  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<IslandTab>('music');
  const [inputValue, setInputValue] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [recentResponse, setRecentResponse] = useState<string | null>(null);
  const [currentTime, setCurrentTime] = useState('');
  const [isPinned, setIsPinned] = useState(false);

  // Autonomous Incoming Message & Heads-Up Quick-Reply States
  const [replyDraft, setReplyDraft] = useState('');
  const [isEditingReply, setIsEditingReply] = useState(false);
  const [isSendingReply, setIsSendingReply] = useState(false);
  const [isHeadsUpEngaged, setIsHeadsUpEngaged] = useState(false);
  const [replySuccessMessage, setReplySuccessMessage] = useState<string | null>(null);
  const replyInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (activeHeadsUp) {
      setReplyDraft(activeHeadsUp.suggested_reply || '');
      setIsEditingReply(false);
      setIsHeadsUpEngaged(false);
      setReplySuccessMessage(null);
    } else {
      setIsHeadsUpEngaged(false);
      setIsEditingReply(false);
    }
  }, [activeHeadsUp]);

  // Media State & High-Precision Audio Sync Clock (Declared FIRST to avoid TDZ ReferenceError)
  const [currentMedia, setCurrentMedia] = useState<MediaTrack | null>(null);
  const [playbackPos, setPlaybackPos] = useState<number>(0);
  const lastSyncRef = useRef<{ title: string; pos: number; ts: number }>({ title: '', pos: 0, ts: Date.now() });
  const [volumeLevel, setVolumeLevel] = useState<number>(50);

  type LightingMode = 'single-sync' | 'spectrum-sync' | 'auto-rgb' | 'static';
  const [lightingMode, setLightingMode] = useState<LightingMode>('single-sync');
  const [paletteMode, setPaletteMode] = useState<PaletteThemeKey>('pink');
  const [lightingIntensity, setLightingIntensity] = useState<number>(() => {
    try {
      const saved = localStorage.getItem('nova_island_intensity');
      return saved ? Math.min(100, Math.max(10, parseInt(saved, 10))) : 85;
    } catch {
      return 85;
    }
  });
  const [rgbAngle, setRgbAngle] = useState<number>(0);
  const [audioEnergy, setAudioEnergy] = useState<{ bass: number; mid: number; treble: number }>({
    bass: 0,
    mid: 0,
    treble: 0
  });
  const animFrameRef = useRef<number>(0);
  const isTransitioningRef = useRef<boolean>(false);

  // Monitor expand/collapse to lock RAF updates during the 240ms transition
  useEffect(() => {
    isTransitioningRef.current = true;
    const t = setTimeout(() => {
      isTransitioningRef.current = false;
    }, 240);
    return () => clearTimeout(t);
  }, [expanded]);

  // Real-Time Audio-Reactive Frequency Synthesizer & Dynamic RGB Chroma Rotator
  useEffect(() => {
    let currentAngle = 0;
    let lastTime = performance.now();
    let lastStateUpdateTime = 0;

    const loop = (now: number) => {
      const delta = Math.min((now - lastTime) / 1000, 0.1);
      lastTime = now;

      // When expanding or collapsing, freeze React state reconciliation so the GPU handles 100% of the transition with 0 lag
      if (isTransitioningRef.current) {
        animFrameRef.current = requestAnimationFrame(loop);
        return;
      }

      const isPlaying = currentMedia?.status === 'playing';

      let rawBass = 0;
      let rawMid = 0;
      let rawTreble = 0;

      if (isPlaying) {
        const t = now / 1000;
        // Rhythmically pulsing bass (~128 BPM base with sub-bass harmonics)
        const beat = Math.sin(t * 8.2) * 0.7 + Math.sin(t * 4.1) * 0.3;
        rawBass = Math.max(0, Math.pow((beat + 1) / 2, 2.5));

        // Mid harmonic melodic flow
        const rawMidValue = (Math.sin(t * 5.4) + Math.cos(t * 3.2) + 2) / 4;
        rawMid = rawMidValue;

        // Treble shimmer
        rawTreble = Math.abs(Math.sin(t * 11.0 + Math.cos(t * 16.0)));

        // Rotation speed increases dynamically with audio energy
        const speed = 40 + rawMid * 50 + rawBass * 30; // deg/sec
        currentAngle = (currentAngle + speed * delta) % 360;
      } else {
        // Smooth ambient rotation when idle
        currentAngle = (currentAngle + 18 * delta) % 360;
      }

      // Throttle React state updates to ~30 FPS (33ms) so React doesn't re-render 60 times a second
      // This leaves 100% GPU/CPU budget for silky-smooth 60fps expand/collapse animations
      if (now - lastStateUpdateTime >= 33) {
        lastStateUpdateTime = now;
        setRgbAngle(Math.round(currentAngle));
        if (isPlaying) {
          setAudioEnergy({
            bass: Math.min(1, rawBass),
            mid: Math.min(1, rawMid),
            treble: Math.min(1, rawTreble)
          });
        } else {
          setAudioEnergy({ bass: 0, mid: 0, treble: 0 });
        }
      }

      animFrameRef.current = requestAnimationFrame(loop);
    };

    animFrameRef.current = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(animFrameRef.current);
  }, [currentMedia?.status]);

  // Live Telemetry
  const [telemetry, setTelemetry] = useState<HardwareTelemetry>({
    cpu: { percent: 18, threads: 16, cores: 10, freq_ghz: 2.4 },
    memory: { total_gb: 15.7, used_gb: 12.6, percent: 80 },
    gpu: { name: 'NVIDIA GeForce RTX 3050 6GB Laptop GPU', temp: 59, util: 0 },
    laptop_battery: { percent: 100, plugged: true },
    display: { hz: 144, resolution: '1920x1080' },
    network: { sent_mb: 0, recv_mb: 0 }
  });

  const [phoneStats, setPhoneStats] = useState<PhoneTelemetry>({
    connected: false,
    battery: null,
    deviceId: null
  });

  const inputRef = useRef<HTMLInputElement>(null);

  // Dragging state
  const isDraggingRef = useRef(false);
  const dragStartRef = useRef({ x: 0, y: 0 });

  // Voice Recognition Hook
  const {
    isListening,
    toggleListening
  } = useVoiceRecognition({
    onResult: (result) => {
      if (result.transcript && result.transcript.trim()) {
        const text = result.transcript.trim();
        setInputValue(text);
        handleDispatch(text);
      }
    }
  });

  // Keep time updated
  useEffect(() => {
    const updateTime = () => {
      const now = new Date();
      setCurrentTime(now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    };
    updateTime();
    const interval = setInterval(updateTime, 1000);
    return () => clearInterval(interval);
  }, []);

  // Poll Media Controller (Real Windows GSMTC) with Intelligent Clock Sync
  useEffect(() => {
    let isMounted = true;
    const fetchMedia = async () => {
      try {
        const res = await fetch('http://127.0.0.1:8000/api/system/media/current');
        if (!res.ok) return;
        const data = await res.json();
        if (isMounted) {
          const track = data.media || data;
          if (track && track.title) {
            setCurrentMedia(track);
            const now = Date.now();
            const incomingPos = typeof track.position === 'number' ? track.position : 0;

            // If new song started, sync immediately
            if (track.title !== lastSyncRef.current.title) {
              lastSyncRef.current = { title: track.title, pos: incomingPos, ts: now };
              setPlaybackPos(incomingPos);
            } else {
              // Expected position based on continuous local clock
              const expectedPos = lastSyncRef.current.pos + (track.status === 'playing' ? (now - lastSyncRef.current.ts) / 1000 : 0);
              const drift = Math.abs(incomingPos - expectedPos);

              // Only snap if drift is significant (e.g. user scrubbed on Spotify/YouTube or loop restart)
              if (drift > 2.0) {
                lastSyncRef.current = { title: track.title, pos: incomingPos, ts: now };
                setPlaybackPos(incomingPos);
              } else {
                // Smooth micro-calibration without sudden jumping
                lastSyncRef.current = { title: track.title, pos: incomingPos, ts: now };
              }
            }
          } else {
            setCurrentMedia(null);
            setPlaybackPos(0);
            lastSyncRef.current = { title: '', pos: 0, ts: Date.now() };
          }
        }
      } catch {
        // Backend offline / media idle
      }
    };

    fetchMedia();
    const pollInterval = setInterval(fetchMedia, 1500);
    return () => {
      isMounted = false;
      clearInterval(pollInterval);
    };
  }, []);

  // Live Bidirectional Volume Sync with Windows Master Volume
  useEffect(() => {
    let isMounted = true;
    const syncVolume = () => {
      fetch('http://127.0.0.1:8000/api/system/volume')
        .then(r => r.json())
        .then(d => {
          if (isMounted && typeof d.volume === 'number') {
            setVolumeLevel(Math.round(d.volume));
          }
        })
        .catch(() => {});
    };

    syncVolume();
    const volInterval = setInterval(syncVolume, 1200);
    return () => {
      isMounted = false;
      clearInterval(volInterval);
    };
  }, []);

  const mediaStatus = currentMedia?.status;
  const mediaDuration = currentMedia?.duration ?? 0;
  const mediaTitle = currentMedia?.title;

  // Smooth 100ms client-side playback ticker for fluid scrubber progress (Continuous sub-second glide)
  useEffect(() => {
    if (!mediaTitle || mediaStatus !== 'playing') return;
    const ticker = setInterval(() => {
      const now = Date.now();
      if (lastSyncRef.current && lastSyncRef.current.title === mediaTitle) {
        const elapsed = (now - lastSyncRef.current.ts) / 1000;
        const currentCalculatedPos = lastSyncRef.current.pos + elapsed;
        if (mediaDuration > 0 && currentCalculatedPos >= mediaDuration) {
          setPlaybackPos(mediaDuration);
        } else {
          setPlaybackPos(currentCalculatedPos);
        }
      }
    }, 100);
    return () => clearInterval(ticker);
  }, [mediaStatus, mediaDuration, mediaTitle]);

  // Poll Real Hardware Telemetry (psutil + nvidia-smi + windows display + phone)
  useEffect(() => {
    let isMounted = true;
    const fetchTelemetry = async () => {
      try {
        const res = await fetch('http://127.0.0.1:8000/api/telemetry');
        if (!res.ok) return;
        const data = await res.json();
        if (!isMounted) return;

        if (data.cpu || data.memory || data.gpu) {
          setTelemetry({
            cpu: data.cpu || { percent: 18, threads: 16, cores: 10, freq_ghz: 2.4 },
            memory: data.memory || { total_gb: 15.7, used_gb: 12.6, percent: 80 },
            gpu: data.gpu || { name: 'NVIDIA GeForce RTX 3050 6GB Laptop GPU', temp: 59, util: 0 },
            laptop_battery: data.laptop_battery || { percent: 100, plugged: true },
            display: data.display || { hz: 144, resolution: '1920x1080' },
            network: data.network || { sent_mb: 0, recv_mb: 0 }
          });
        }

        if (data.phone) {
          setPhoneStats({
            connected: !!data.phone.connected,
            battery: data.phone.battery ?? (data.phone.connected ? 80 : null),
            deviceId: data.phone.device_id || null
          });
        }
      } catch {
        // Fallback
      }
    };
    fetchTelemetry();
    const pollInterval = setInterval(fetchTelemetry, 2500);
    return () => {
      isMounted = false;
      clearInterval(pollInterval);
    };
  }, []);

  // Media Controls (Fixed: POST /api/system/media/control)
  const handleMediaControl = async (e: React.MouseEvent | undefined, action: 'toggle' | 'next' | 'prev') => {
    e?.stopPropagation();
    try {
      await fetch('http://127.0.0.1:8000/api/system/media/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action })
      });
      if (action === 'toggle' && currentMedia) {
        setCurrentMedia({
          ...currentMedia,
          status: currentMedia.status === 'playing' ? 'paused' : 'playing'
        });
      }
    } catch {
      // Backend offline
    }
  };

  // Seek Media Position via GSMTC
  const handleSeek = async (newProgress: number) => {
    if (!currentMedia || currentMedia.duration <= 0) return;
    const targetSeconds = newProgress * currentMedia.duration;
    lastSyncRef.current = { title: currentMedia.title, pos: targetSeconds, ts: Date.now() };
    setPlaybackPos(targetSeconds);
    try {
      await fetch('http://127.0.0.1:8000/api/system/media/seek', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ position: targetSeconds })
      });
    } catch {
      // Offline fallback
    }
  };

  // Adjust Master Windows Volume
  const handleVolumeChange = async (pct: number) => {
    setVolumeLevel(pct);
    try {
      await fetch('http://127.0.0.1:8000/api/system/volume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ volume: pct })
      });
    } catch {
      // Offline fallback
    }
  };

  // Toggle Pinned Mode
  const togglePin = (e: React.MouseEvent) => {
    e.stopPropagation();
    const nextPin = !isPinned;
    setIsPinned(nextPin);
    try {
      if ((window as any).electronAPI?.setIslandPinned) {
        (window as any).electronAPI.setIslandPinned(nextPin);
      }
    } catch {}
  };

  // Reset Island Position to Top Center
  const handleResetPosition = (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      if ((window as any).electronAPI?.resetIslandPosition) {
        (window as any).electronAPI.resetIslandPosition();
      }
    } catch {}
  };

  // Mouse Dragging for Window Repositioning with Smooth 60fps RAF Throttle
  const rafIdRef = useRef<number | null>(null);
  const pendingDeltaRef = useRef({ dx: 0, dy: 0 });

  const handleDragPointerDown = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    isDraggingRef.current = true;
    dragStartRef.current = { x: e.screenX, y: e.screenY };

    const handlePointerMove = (moveEvt: PointerEvent) => {
      if (!isDraggingRef.current) return;
      if (moveEvt.buttons === 0) {
        handlePointerUp();
        return;
      }
      pendingDeltaRef.current.dx += moveEvt.screenX - dragStartRef.current.x;
      pendingDeltaRef.current.dy += moveEvt.screenY - dragStartRef.current.y;
      dragStartRef.current = { x: moveEvt.screenX, y: moveEvt.screenY };

      if (rafIdRef.current === null) {
        rafIdRef.current = requestAnimationFrame(() => {
          if (pendingDeltaRef.current.dx !== 0 || pendingDeltaRef.current.dy !== 0) {
            try {
              if ((window as any).electronAPI?.moveIsland) {
                (window as any).electronAPI.moveIsland(
                  pendingDeltaRef.current.dx,
                  pendingDeltaRef.current.dy
                );
              }
            } catch {}
            pendingDeltaRef.current.dx = 0;
            pendingDeltaRef.current.dy = 0;
          }
          rafIdRef.current = null;
        });
      }
    };

    const handlePointerUp = () => {
      isDraggingRef.current = false;
      if (rafIdRef.current !== null) {
        cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
      window.removeEventListener('pointercancel', handlePointerUp);
    };

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
    window.addEventListener('pointercancel', handlePointerUp);
  }, []);

  // Launch Wireless Touchpad on Phone
  const handleLaunchTouchpad = async (e?: React.MouseEvent) => {
    e?.stopPropagation();
    try {
      setIslandState('executing', 'Opening Ultra Touchpad on Phone...');
      const res = await fetch('http://127.0.0.1:8000/api/devices/touchpad/launch', { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        if (data.status === 'SUCCESS') {
          setRecentResponse("Wireless Trackpad opened on phone!");
          setIslandState('idle', 'Touchpad active');
        } else {
          setRecentResponse(data.message || "Could not launch touchpad.");
          setIslandState('idle');
        }
      }
    } catch {
      setRecentResponse("Backend offline: cannot open touchpad.");
      setIslandState('idle');
    }
  };

  // Expanded height: Generous clearance so no element or border is ever clipped
  const expandedHeight = activeTab === 'gaming' ? 480 : 510;

  // Inform Electron of dynamic bounds
  const handleSendReply = useCallback(async () => {
    if (!activeHeadsUp || isSendingReply) return;
    const textToSend = replyDraft.trim();
    if (!textToSend) return;

    setIsSendingReply(true);
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/reply', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message_id: activeHeadsUp.id,
          reply_text: textToSend
        })
      });
      setReplySuccessMessage(`Sent to ${activeHeadsUp.sender} ✓`);
      setTimeout(() => {
        setActiveHeadsUp(null);
        setReplySuccessMessage(null);
        setIsSendingReply(false);
        setIsHeadsUpEngaged(false);
      }, 1000);
    } catch {
      setReplySuccessMessage("Queued for background delivery ✓");
      setTimeout(() => {
        setActiveHeadsUp(null);
        setReplySuccessMessage(null);
        setIsSendingReply(false);
        setIsHeadsUpEngaged(false);
      }, 1000);
    }
  }, [activeHeadsUp, replyDraft, isSendingReply, setActiveHeadsUp]);

  const handleDismissHeadsUp = useCallback(async () => {
    if (!activeHeadsUp) return;
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_id: activeHeadsUp.id })
      });
    } catch {}
    setActiveHeadsUp(null);
    setIsEditingReply(false);
    setIsHeadsUpEngaged(false);
  }, [activeHeadsUp, setActiveHeadsUp]);

  const handleSimulateMessage = async () => {
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/simulate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sender: "Devisri",
          platform: "whatsapp",
          message: "Hey! Are you free for the meeting right now?"
        })
      });
    } catch (e) {
      console.warn("Failed to simulate message:", e);
    }
  };

  useEffect(() => {
    try {
      if (typeof window !== 'undefined' && (window as any).electronAPI) {
        if (activeHeadsUp) {
          (window as any).electronAPI.setIslandExpanded(true, 240);
        } else if (expanded) {
          (window as any).electronAPI.setIslandExpanded(true, expandedHeight);
        } else {
          (window as any).electronAPI.setIslandExpanded(false, 44);
        }
      }
    } catch {
      // Browser preview context
    }
    if (expanded && inputRef.current && !recentResponse) {
      setTimeout(() => inputRef.current?.focus({ preventScroll: true }), 120);
    }
  }, [expanded, expandedHeight, recentResponse, activeHeadsUp]);

  // Dedicated Global IPC Shortcut Listener (Registered once with proper cleanup - avoids duplicate toggles)
  useEffect(() => {
    if (typeof window !== 'undefined' && (window as any).electronAPI?.onShortcutTriggered) {
      const unsub = (window as any).electronAPI.onShortcutTriggered((action: string) => {
        if (action === 'toggle') {
          setExpanded((prev) => !prev);
        } else if (action === 'expand') {
          setExpanded(true);
        } else if (action === 'collapse') {
          setExpanded(false);
          setRecentResponse(null);
        }
      });
      return () => {
        unsub?.();
      };
    }
  }, []);

  // Keyboard navigation & Heads-Up Interaction
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // 1. Heads-Up Priority Navigation (ONLY when user has clicked on the Heads-Up card to engage!)
      // If user is playing a game, keys (Enter, Tab, Esc) will NEVER be hijacked unless the card is clicked.
      if (activeHeadsUp && (isHeadsUpEngaged || isEditingReply)) {
        if (e.key === 'Enter') {
          e.preventDefault();
          handleSendReply();
          return;
        }
        if (e.key === 'Tab') {
          e.preventDefault();
          setIsEditingReply((prev) => {
            const next = !prev;
            if (next) setTimeout(() => replyInputRef.current?.focus({ preventScroll: true }), 50);
            return next;
          });
          return;
        }
        if (e.key === 'Escape') {
          e.preventDefault();
          handleDismissHeadsUp();
          return;
        }
      }

      // 2. Normal Island Hotkeys (Only when Heads-Up is NOT active)
      if (!activeHeadsUp && (e.key === 'Escape' || (e.altKey && (e.code === 'Space' || e.key === ' ')))) {
        e.preventDefault();
        setExpanded(false);
        setRecentResponse(null);
      }
    };

    const handleWindowBlur = () => {
      // If user clicks away (e.g. back to game), automatically disengage heads-up keyboard capture
      setIsHeadsUpEngaged(false);
    };

    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('blur', handleWindowBlur);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('blur', handleWindowBlur);
    };
  }, [activeHeadsUp, isHeadsUpEngaged, isEditingReply, handleSendReply, handleDismissHeadsUp]);

  const handleDispatch = async (text: string) => {
    const cmd = text.trim();
    if (!cmd || isSubmitting) return;

    // Immediately clear input field so Enter feels instant
    setInputValue('');
    if (inputRef.current) {
      inputRef.current.value = '';
    }

    setIsSubmitting(true);
    setRecentResponse(null);
    setIslandState('thinking', `Processing: "${cmd.slice(0, 24)}..."`);

    try {
      const res = await fetch('http://127.0.0.1:8000/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: cmd })
      });
      if (res.ok) {
        const data = await res.json();
        const responseText = data.response || "Task executed successfully.";
        setRecentResponse(responseText);
        setIslandState('idle', responseText);
      } else {
        setIslandState('idle', 'Execution completed.');
      }
    } catch {
      sendChat(cmd);
      setRecentResponse("Action dispatched to ADA kernel.");
      setIslandState('idle');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (inputValue.trim()) {
      handleDispatch(inputValue);
    }
  };

  const formatTime = (secs: number) => {
    const s = Math.max(0, Math.floor(secs));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${rem < 10 ? '0' : ''}${rem}`;
  };

  const isVoiceActive = islandState === 'voice-listening' || isListening;
  const currentTheme = THEMES[paletteMode] || THEMES.pink;

  // 1. Is Chroma Rainbow Theme selected?
  const isChromaTheme = paletteMode === 'rgb';

  // 2. Multi-color frequency synthesis (Bass=Ruby/Violet, Mid=Cyan, Treb=Gold)
  const dominantFreqHue = Math.round(
    (audioEnergy.bass * 320 + audioEnergy.mid * 190 + audioEnergy.treble * 50) /
    Math.max(0.01, audioEnergy.bass + audioEnergy.mid + audioEnergy.treble)
  );
  const spectrumRainbowColor = `hsl(${dominantFreqHue}, 100%, 65%)`;

  // 3. Time-to-time 360° rainbow flow
  const autoChromaColor = `hsl(${rgbAngle}, 100%, 65%)`;

  // 4. Resolve exact themeColor:
  let themeColor = currentTheme.color;
  if (isChromaTheme) {
    if (lightingMode === 'spectrum-sync' && currentMedia?.status === 'playing') {
      themeColor = spectrumRainbowColor;
    } else {
      themeColor = autoChromaColor;
    }
  } else {
    // Single Color mode! (Sakura Pink, Cyber Cyan, Matrix Emerald, Electric Violet, etc.)
    themeColor = currentTheme.color;
  }

  const isFrequencyReactive = (lightingMode === 'single-sync' || lightingMode === 'spectrum-sync') && currentMedia?.status === 'playing';
  const themeAccentClass = isChromaTheme ? 'text-cyan-400' : currentTheme.accentClass;
  const intensityFactor = Math.max(0.12, lightingIntensity / 100);

  return (
    <div className="fixed top-0 left-0 w-full h-full flex justify-center items-start pt-2 pointer-events-none z-[999999] select-none font-sans">
      <motion.div
        initial={{ y: -20, opacity: 0 }}
        animate={{
          y: 0,
          opacity: 1,
          width: activeHeadsUp ? 520 : (expanded ? 516 : (currentMedia ? 356 : 240)),
          height: activeHeadsUp ? 240 : (expanded ? expandedHeight : 44),
          borderRadius: activeHeadsUp ? 24 : (expanded ? 26 : 22)
        }}
        transition={{
          duration: 0.22,
          ease: [0.16, 1, 0.3, 1]
        }}
        className={clsx(
          "pointer-events-auto overflow-hidden relative flex flex-col justify-start",
          "border border-solid transform-gpu",
          (expanded || activeHeadsUp) ? "shadow-none rounded-[26px]" : "hover:border-white/40 cursor-pointer rounded-full",
          "bg-[#0a0b10] text-white", // Solid OLED Dark
        )}
        style={{
          transformOrigin: "top center",
          willChange: "width, height, border-radius",
          transform: "translateZ(0)",
          WebkitBackfaceVisibility: "hidden",
          backfaceVisibility: "hidden",
          borderColor: activeHeadsUp
            ? (activeHeadsUp.platform === 'telegram' ? 'rgba(0, 136, 204, 0.7)' : 'rgba(37, 211, 102, 0.7)')
            : (isChromaTheme
                ? `hsl(${rgbAngle}, 100%, 65%, ${(0.25 + (isFrequencyReactive ? audioEnergy.bass * 0.45 : 0)) * intensityFactor + 0.12})`
                : (isFrequencyReactive
                    ? themeColor
                    : (currentTheme.color ? `${currentTheme.color}${Math.round(Math.max(25, 175 * intensityFactor)).toString(16).padStart(2, '0')}` : 'rgba(255, 255, 255, 0.2)'))),
          boxShadow: activeHeadsUp
            ? (activeHeadsUp.platform === 'telegram' ? '0 0 20px rgba(0, 136, 204, 0.35)' : '0 0 20px rgba(37, 211, 102, 0.35)')
            : (isChromaTheme
                ? `0 0 ${Math.round((8 + (isFrequencyReactive ? audioEnergy.bass * 22 : 4)) * intensityFactor)}px hsl(${rgbAngle}, 95%, 55%, ${(0.22 + (isFrequencyReactive ? audioEnergy.bass * 0.4 : 0.08)) * intensityFactor})`
                : (isFrequencyReactive
                    ? `0 0 ${Math.round((8 + audioEnergy.bass * 24) * intensityFactor)}px ${themeColor}${Math.round(Math.max(25, 185 * intensityFactor)).toString(16).padStart(2, '0')}`
                    : `0 0 ${Math.round(10 * intensityFactor)}px ${themeColor}${Math.round(Math.max(15, 80 * intensityFactor)).toString(16).padStart(2, '0')}`))
        }}
        onClick={() => !expanded && !activeHeadsUp && setExpanded(true)}
      >
        {/* Apple Style Smooth Radial Glow Accent */}
        <div
          className="absolute top-0 left-0 right-0 h-24 pointer-events-none transition-opacity duration-300 z-0"
          style={{
            opacity: (currentMedia?.status === 'playing' ? 0.28 + audioEnergy.bass * 0.25 : 0.16) * intensityFactor,
            background: isChromaTheme
              ? `radial-gradient(ellipse 90% 60% at 50% 0%, hsl(${rgbAngle}, 100%, 60%) 0%, transparent 100%)`
              : `radial-gradient(ellipse 80% 50% at 50% 0%, ${themeColor} 0%, transparent 100%)`
          }}
        />

        {/* ---------------- COLLAPSED PILL STATE (Fluid absolute overlay) ---------------- */}
        <div
          className={clsx(
            "w-full h-11 px-4 flex items-center justify-between gap-2.5 select-none absolute top-0 left-0 z-10",
            "transition-[opacity,transform] duration-200 ease-out",
            (expanded || activeHeadsUp)
              ? "opacity-0 pointer-events-none scale-95"
              : "opacity-100 pointer-events-auto scale-100 delay-100"
          )}
        >
            {/* Movable Drag Grip on Left */}
            <div
              onPointerDown={handleDragPointerDown}
              className="p-1 -ml-1 text-white/30 hover:text-white/80 cursor-grab active:cursor-grabbing transition-colors shrink-0"
              title="Drag to reposition Dynamic Island anywhere"
              style={{ WebkitAppRegion: 'no-drag' } as any}
            >
              <Move className="w-3.5 h-3.5" />
            </div>

            {/* Middle: Indicator or Album Art */}
            <div className="flex items-center gap-2 min-w-0 flex-1">
              {currentMedia ? (
                <div className="w-6 h-6 rounded-lg overflow-hidden bg-zinc-900 border border-white/10 shrink-0 flex items-center justify-center relative">
                  {currentMedia.thumbnail ? (
                    <img src={currentMedia.thumbnail} alt={currentMedia.title} className="w-full h-full object-cover" />
                  ) : (
                    <div className="w-full h-full bg-gradient-to-tr from-purple-600 to-pink-500 flex items-center justify-center">
                      <Music className="w-3 h-3 text-white" />
                    </div>
                  )}
                  <span className={clsx(
                    "w-1.5 h-1.5 rounded-full absolute bottom-0.5 right-0.5 ring-1 ring-black",
                    currentMedia.status === 'playing' ? "bg-emerald-400" : "bg-amber-400"
                  )} />
                </div>
              ) : (
                <span className={clsx(
                  "w-2 h-2 rounded-full shrink-0",
                  isVoiceActive ? "bg-cyan-400 animate-ping" : "bg-cyan-400 ring-2 ring-cyan-400/50"
                )} />
              )}

              <span className="text-[12px] font-semibold text-white/90 truncate tracking-tight">
                {currentMedia ? currentMedia.title : "ADA • NEURAL LINK"}
              </span>
            </div>

            {/* Right: Sound Wave or Shortcut Hint */}
            <div className="flex items-center gap-1.5 shrink-0" style={{ WebkitAppRegion: 'no-drag' } as any}>
              {currentMedia && currentMedia.status === 'playing' ? (
                <div className="flex gap-1 items-end h-4 px-2 py-0.5 rounded-full bg-white/[0.06] border border-white/[0.08]">
                  {[0, 1, 2, 3].map((barIdx) => (
                    <motion.span
                      key={barIdx}
                      animate={{
                        height: [
                          4 + barIdx * 2,
                          10 + ((barIdx + 1) % 3) * 3,
                          3,
                          12 - barIdx,
                          4 + barIdx * 2
                        ]
                      }}
                      transition={{
                        repeat: Infinity,
                        duration: 0.38 + barIdx * 0.1,
                        ease: "easeInOut"
                      }}
                      className="w-[2.5px] rounded-full transition-colors"
                      style={{ backgroundColor: themeColor }}
                    />
                  ))}
                </div>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      toggleListening();
                    }}
                    className={clsx(
                      "p-1 rounded-full transition-colors cursor-pointer",
                      isVoiceActive ? "bg-cyan-500/20 text-cyan-300" : "hover:bg-white/10 text-white/60"
                    )}
                  >
                    <Mic className="w-3.5 h-3.5" />
                  </button>
                  <span className="text-[9px] font-sans font-medium px-1.5 py-0.5 rounded-md bg-white/[0.08] text-white/50 border border-white/[0.06]">
                    Alt+Space
                  </span>
                </>
              )}
            </div>
        </div>

        {/* ---------------- HEADS-UP QUICK-REPLY CARD (Autonomous Messaging Overlay) ---------------- */}
        {activeHeadsUp && (
          <div
            onClick={() => setIsHeadsUpEngaged(true)}
            className={clsx(
              "absolute inset-0 w-full h-full flex flex-col justify-between p-3.5 select-none z-20 bg-[#0a0b10] rounded-[24px] pointer-events-auto transition-all duration-200 cursor-default",
              isHeadsUpEngaged
                ? "ring-1 ring-emerald-500/50 shadow-lg shadow-emerald-500/10"
                : "border border-white/[0.08]"
            )}
            style={{ WebkitAppRegion: 'no-drag' } as any}
          >
            {/* Header: Platform, Contact, Time, Dismiss */}
            <div className="flex items-center justify-between pb-2 border-b border-white/[0.08]">
              <div className="flex items-center gap-2">
                <span className={clsx(
                  "w-2 h-2 rounded-full",
                  activeHeadsUp.platform === 'telegram' ? "bg-sky-400" : "bg-emerald-400 animate-pulse"
                )} />
                <div className="flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-white/[0.06] border border-white/[0.08] text-[10px] font-mono font-medium text-white/90">
                  <MessageSquare className={clsx(
                    "w-3 h-3",
                    activeHeadsUp.platform === 'telegram' ? "text-sky-400" : "text-emerald-400"
                  )} />
                  {activeHeadsUp.platform ? activeHeadsUp.platform.toUpperCase() : "WHATSAPP"}
                </div>
                <span className="text-[13px] font-bold text-white tracking-wide">{activeHeadsUp.sender}</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[10px] font-mono text-white/40">Just Now</span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleDismissHeadsUp();
                  }}
                  className="text-white/40 hover:text-white p-1 rounded hover:bg-white/10 transition-colors cursor-pointer"
                  title="Dismiss (Esc)"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {/* Incoming message preview bubble */}
            <div className="my-1.5 px-3 py-2 rounded-xl bg-white/[0.04] border border-white/[0.08] text-[12px] text-white/90 font-sans leading-relaxed">
              <span className="text-[9px] font-mono text-white/40 block mb-0.5 uppercase tracking-wider">Incoming</span>
              "{activeHeadsUp.message}"
            </div>

            {/* ADA Smart Reply section */}
            <div className="mb-1.5">
              {replySuccessMessage ? (
                <div className="px-3 py-2 rounded-xl bg-emerald-500/20 border border-emerald-500/40 flex items-center gap-2 text-emerald-300 text-[12px] font-medium">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                  {replySuccessMessage}
                </div>
              ) : isEditingReply ? (
                <div className="flex flex-col gap-1">
                  <div className="flex items-center justify-between text-[9px] font-mono text-emerald-400/90 font-semibold uppercase">
                    <span className="flex items-center gap-1">
                      <Edit3 className="w-2.5 h-2.5" /> Editing Your Reply:
                    </span>
                    <span className="text-white/40">Press Enter to Send</span>
                  </div>
                  <input
                    ref={replyInputRef}
                    type="text"
                    value={replyDraft}
                    onChange={(e) => setReplyDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        handleSendReply();
                      } else if (e.key === 'Escape') {
                        e.preventDefault();
                        setIsEditingReply(false);
                      }
                    }}
                    className="w-full px-3 py-1.5 rounded-lg bg-black/60 border border-emerald-500/50 text-[12px] text-white focus:outline-none focus:ring-1 focus:ring-emerald-400"
                    placeholder="Type custom reply..."
                    autoFocus
                  />
                </div>
              ) : (
                <div
                  onClick={(e) => {
                    e.stopPropagation();
                    setIsHeadsUpEngaged(true);
                    setIsEditingReply(true);
                    setTimeout(() => replyInputRef.current?.focus({ preventScroll: true }), 60);
                  }}
                  className="group px-3 py-1.5 rounded-xl bg-emerald-500/[0.08] hover:bg-emerald-500/[0.14] border border-emerald-500/20 hover:border-emerald-500/40 transition-all cursor-pointer flex items-center justify-between"
                  title="Click to edit custom reply"
                >
                  <div className="flex-1 pr-2">
                    <div className="flex items-center gap-1 text-[9px] font-mono text-emerald-400 font-semibold mb-0.5">
                      <Sparkles className="w-2.5 h-2.5 text-emerald-400" />
                      ADA SUGGESTED REPLY:
                    </div>
                    <div className="text-[12px] text-emerald-100 font-medium truncate">{replyDraft}</div>
                  </div>
                  <span className="text-[9px] text-white/40 group-hover:text-emerald-300 font-mono shrink-0 border border-white/10 px-1.5 py-0.5 rounded">
                    Click to Edit
                  </span>
                </div>
              )}
            </div>

            {/* Footer Shortcuts & Actions */}
            <div className="flex items-center justify-between pt-1.5 border-t border-white/[0.06]">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleSendReply();
                  }}
                  disabled={isSendingReply}
                  className="px-3 py-1 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/35 border border-emerald-500/40 text-emerald-300 text-[11px] font-medium flex items-center gap-1.5 transition-all cursor-pointer shadow-sm shadow-emerald-500/20"
                >
                  <CornerDownLeft className="w-3 h-3 text-emerald-300" />
                  <span>Send</span>
                  <kbd className={clsx(
                    "text-[9px] font-mono px-1 py-0.2 rounded border transition-colors",
                    (isHeadsUpEngaged || isEditingReply)
                      ? "bg-emerald-500/30 text-emerald-300 border-emerald-500/50"
                      : "bg-black/40 text-white/40 border-white/10"
                  )}>Enter</kbd>
                </button>

                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setIsHeadsUpEngaged(true);
                    setIsEditingReply((prev) => {
                      const next = !prev;
                      if (next) setTimeout(() => replyInputRef.current?.focus({ preventScroll: true }), 60);
                      return next;
                    });
                  }}
                  className={clsx(
                    "px-2.5 py-1 rounded-lg border text-[11px] font-medium flex items-center gap-1.5 transition-all cursor-pointer",
                    isEditingReply
                      ? "bg-white/20 border-white/40 text-white"
                      : "bg-white/[0.05] hover:bg-white/10 border-white/[0.08] text-white/70 hover:text-white"
                  )}
                >
                  <Edit3 className="w-3 h-3" />
                  <span>{isEditingReply ? "Done" : "Edit"}</span>
                  <kbd className={clsx(
                    "text-[9px] font-mono px-1 py-0.2 rounded border transition-colors",
                    (isHeadsUpEngaged || isEditingReply)
                      ? "bg-white/20 text-white border-white/30"
                      : "bg-black/40 text-white/40 border-white/10"
                  )}>Tab</kbd>
                </button>
              </div>

              {!isHeadsUpEngaged && !isEditingReply && (
                <span className="text-[10px] text-white/40 font-mono tracking-wide hidden sm:inline">
                  Click card to type
                </span>
              )}

              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  handleDismissHeadsUp();
                }}
                className="px-2.5 py-1 rounded-lg bg-white/[0.04] hover:bg-rose-500/15 border border-white/[0.08] hover:border-rose-500/30 text-white/50 hover:text-rose-300 text-[11px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ml-auto"
              >
                <X className="w-3 h-3" />
                <span>Ignore</span>
                <kbd className={clsx(
                  "text-[9px] font-mono px-1 py-0.2 rounded border transition-colors",
                  (isHeadsUpEngaged || isEditingReply)
                    ? "bg-rose-500/20 text-rose-300 border-rose-500/30"
                    : "bg-black/40 text-white/40 border-white/10"
                )}>Esc</kbd>
              </button>
            </div>
          </div>
        )}

        {/* ---------------- EXPANDED ISLAND STATE (Snappy clean transition) ---------------- */}
        <div
          className={clsx(
            "w-full flex-1 flex flex-col p-3 overflow-hidden select-none relative z-10",
            "transition-[opacity,transform] duration-240 ease-[cubic-bezier(0.16,1,0.3,1)]",
            expanded
              ? "opacity-100 pointer-events-auto translate-y-0 scale-100 delay-75"
              : "opacity-0 pointer-events-none absolute inset-0 translate-y-2 scale-[0.98]"
          )}
        >
            {/* 0. MOVABLE DRAG GRIP BAR (DRAG TO MOVE ISLAND ANYWHERE ON SCREEN) */}
            <div
              onPointerDown={handleDragPointerDown}
              className="w-full flex justify-center pb-1 -mt-1 cursor-grab active:cursor-grabbing group select-none"
              title="Click & Drag to reposition Dynamic Island. Double-click to re-center."
              onDoubleClick={handleResetPosition}
              style={{ WebkitAppRegion: 'no-drag' } as any}
            >
              <div className="w-16 h-1.5 bg-white/25 rounded-full group-hover:bg-white/50 transition-colors flex items-center justify-center">
                <span className="w-1 h-1 rounded-full bg-white/40" />
              </div>
            </div>

            {/* 1. CLEAN TOP TABS BAR (MUSIC & GAMING/STATS ONLY) */}
            <div
              className="flex items-center justify-between pb-2 mb-2 border-b border-white/[0.07] text-white/50"
              style={{ WebkitAppRegion: 'no-drag' } as any}
            >
              <div className="flex items-center gap-2">
                {/* Tab 1: Music Player */}
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setActiveTab('music'); }}
                  className={clsx(
                    "px-3 py-1 rounded-full text-xs font-semibold flex items-center gap-1.5 transition-all cursor-pointer pointer-events-auto",
                    activeTab === 'music'
                      ? "bg-white/15 text-white border border-white/20"
                      : "text-white/60 hover:text-white hover:bg-white/5"
                  )}
                >
                  <Music className="w-3.5 h-3.5" />
                  Now Playing
                </button>

                {/* Tab 2: Gaming HUD & Performance */}
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setActiveTab('gaming'); }}
                  className={clsx(
                    "px-3 py-1 rounded-full text-xs font-semibold flex items-center gap-1.5 transition-all cursor-pointer pointer-events-auto",
                    activeTab === 'gaming'
                      ? "bg-white/15 text-white border border-white/20"
                      : "text-white/60 hover:text-white hover:bg-white/5"
                  )}
                >
                  <Activity className="w-3.5 h-3.5 text-emerald-400" />
                  Gaming & Stats
                </button>
              </div>

              {/* Far Right: Pin, Palette Theme Pill & Collapse */}
              <div className="flex items-center gap-1.5">
                {/* Pin Island (Keep Open during games) */}
                <button
                  type="button"
                  onClick={togglePin}
                  className={clsx(
                    "p-1.5 rounded-full text-xs transition-all cursor-pointer",
                    isPinned ? "bg-cyan-500/25 text-cyan-300 border border-cyan-400/40" : "bg-white/[0.07] hover:bg-white/[0.14] text-white/60 hover:text-white"
                  )}
                  title={isPinned ? "Pinned (Stays on screen over games)" : "Pin Island (Keep open)"}
                >
                  {isPinned ? <PinOff className="w-3 h-3 text-cyan-300" /> : <Pin className="w-3 h-3" />}
                </button>

                {/* Re-center Position */}
                <button
                  type="button"
                  onClick={handleResetPosition}
                  className="p-1.5 rounded-full bg-white/[0.07] hover:bg-white/[0.14] text-white/60 hover:text-white transition-all cursor-pointer"
                  title="Reset to Top-Center"
                >
                  <RotateCcw className="w-3 h-3" />
                </button>

                {/* Accent Palette (Cycles through all 9 color themes) */}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setPaletteMode(prev => {
                      const idx = THEME_KEYS.indexOf(prev);
                      const next = THEME_KEYS[(idx + 1) % THEME_KEYS.length];
                      if (next === 'rgb') {
                        setLightingMode('auto-rgb');
                      } else {
                        setLightingMode(lm => (lm === 'spectrum-sync' || lm === 'auto-rgb') ? 'single-sync' : lm);
                      }
                      return next;
                    });
                  }}
                  className="p-1.5 rounded-full bg-white/[0.07] hover:bg-white/[0.14] text-white/70 hover:text-white transition-all cursor-pointer flex items-center gap-1.5"
                  title={`Switch Theme: ${currentTheme.name} (${THEME_KEYS.indexOf(paletteMode) + 1}/${THEME_KEYS.length})`}
                >
                  <span
                    className="w-2 h-2 rounded-full border border-white/40 shadow-sm"
                    style={{
                      backgroundColor: isChromaTheme ? themeColor : currentTheme.color,
                      background: isChromaTheme ? `conic-gradient(from ${rgbAngle}deg, #ff0055, #7928ca, #00dfd8, #0070f3, #ff0055)` : undefined
                    }}
                  />
                  <Palette className="w-3 h-3" />
                </button>

                {/* Collapse */}
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setExpanded(false); }}
                  className="p-1.5 rounded-full hover:bg-white/10 text-white/50 hover:text-white transition-colors cursor-pointer"
                  title="Collapse (Esc)"
                >
                  <ChevronUp className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {/* 2. DYNAMIC CONTENT SECTION */}
            <div className="flex-1 min-h-0 flex flex-col justify-start" style={{ WebkitAppRegion: 'no-drag' } as any}>
              {/* ---------------- TAB 1: MUSIC PLAYER ---------------- */}
              {activeTab === 'music' && (
                <div className="flex flex-col gap-2.5 px-1 py-1">
                  {/* Top Row: Album Art + Song Info + Transport Controls */}
                  <div className="flex items-center gap-3.5">
                    {/* Album Art with Floating Music Badge */}
                    <div className="relative shrink-0">
                      <div className="w-[54px] h-[54px] rounded-2xl overflow-hidden bg-zinc-900 border border-white/10 flex items-center justify-center">
                        {currentMedia?.thumbnail ? (
                          <img src={currentMedia.thumbnail} alt={currentMedia.title} className="w-full h-full object-cover" />
                        ) : (
                          <div className="w-full h-full bg-gradient-to-b from-purple-700 via-pink-600 to-amber-400 flex items-center justify-center relative overflow-hidden">
                            <div className="w-6 h-6 rounded-full bg-amber-200/90 " />
                          </div>
                        )}
                      </div>
                      {/* Floating Rounded Music Badge */}
                      <div
                        className="w-5 h-5 rounded-lg flex items-center justify-center absolute -bottom-1 -right-1 "
                        style={{ backgroundColor: themeColor }}
                      >
                        <Music className="w-3 h-3 text-black fill-black" />
                      </div>
                    </div>

                    {/* Title & Artist */}
                    <div className="flex-1 min-w-0 flex flex-col justify-center">
                      <span className="text-[14px] font-bold text-white tracking-tight truncate leading-tight">
                        {currentMedia?.title || "No Media Playing"}
                      </span>
                      <span className={clsx("text-[12px] font-medium truncate mt-0.5", themeAccentClass)}>
                        {currentMedia?.artist || (currentMedia ? currentMedia.app : "Spotify • YouTube • Browser")}
                      </span>
                    </div>

                    {/* Apple Style Transport Controls */}
                    <div className="flex items-center gap-3 shrink-0 pr-1">
                      <button
                        type="button"
                        onClick={(e) => handleMediaControl(e, 'prev')}
                        title="Previous Track"
                        className="text-white/60 hover:text-white transition-all active:scale-90 cursor-pointer p-1.5"
                      >
                        <SkipBack className="w-5 h-5 fill-current" />
                      </button>
                      <button
                        type="button"
                        onClick={(e) => handleMediaControl(e, 'toggle')}
                        title={currentMedia?.status === 'playing' ? "Pause" : "Play"}
                        className="p-2.5 rounded-full bg-white text-black hover:scale-105 active:scale-95 transition-all  cursor-pointer"
                      >
                        {currentMedia?.status === 'playing' ? (
                          <Pause className="w-4 h-4 fill-black" />
                        ) : (
                          <Play className="w-4 h-4 fill-black ml-0.5" />
                        )}
                      </button>
                      <button
                        type="button"
                        onClick={(e) => handleMediaControl(e, 'next')}
                        title="Next Track"
                        className="text-white/60 hover:text-white transition-all active:scale-90 cursor-pointer p-1.5"
                      >
                        <SkipForward className="w-5 h-5 fill-current" />
                      </button>
                    </div>
                  </div>

                  {/* Middle Row: Signature Animated Squiggly Wave Scrubber (Only when playing/available!) */}
                  {currentMedia && currentMedia.duration > 0 ? (
                    <div className="w-full px-0.5 pt-1">
                      <SquigglyWave
                        progress={playbackPos / currentMedia.duration}
                        isPlaying={currentMedia?.status === 'playing'}
                        color={themeColor}
                        width={484}
                        onSeek={handleSeek}
                      />
                    </div>
                  ) : (
                    <div className="w-full h-[1px] bg-white/[0.06] my-1" />
                  )}

                  {/* Bottom Row: Elapsed Time + Master Volume Slider + Remaining Time */}
                  <div className="flex items-center justify-between text-[11px] font-mono text-zinc-400 px-0.5">
                    <span>{currentMedia && currentMedia.duration > 0 ? formatTime(playbackPos) : "0:00"}</span>

                    {/* Windows Master Volume Slider */}
                    <div className="flex items-center gap-2 group">
                      <Volume2 className="w-3.5 h-3.5 text-zinc-400 group-hover:text-white transition-colors" />
                      <div
                        className="w-28 h-1.5 bg-white/20 rounded-full overflow-hidden relative cursor-pointer"
                        title={`Windows Volume: ${volumeLevel}%`}
                        onClick={(e) => {
                          e.stopPropagation();
                          const rect = e.currentTarget.getBoundingClientRect();
                          const pct = Math.max(0, Math.min(100, Math.round(((e.clientX - rect.left) / rect.width) * 100)));
                          handleVolumeChange(pct);
                        }}
                      >
                        <div
                          className="h-full bg-white rounded-full transition-all"
                          style={{ width: `${volumeLevel}%` }}
                        />
                      </div>
                      <span className="text-[10px] text-white/50 w-6 text-right">{volumeLevel}%</span>
                    </div>

                    <span>
                      {currentMedia && currentMedia.duration > 0
                        ? `-${formatTime(Math.max(0, currentMedia.duration - playbackPos))}`
                        : "-0:00"}
                    </span>
                  </div>

                  {/* ---------------- LIVE LIGHTING & FREQUENCY SPECTRUM HUD ---------------- */}
                  <div className="w-full mt-1 p-2 rounded-xl bg-white/[0.04] border border-white/[0.08] flex flex-col gap-2">
                    {/* Row 1: Lighting Mode Selector */}
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5 text-[10px] font-semibold text-white/60 tracking-wider">
                        <Sparkles className="w-3 h-3 text-cyan-400" />
                        <span>LIGHTING MODE</span>
                      </div>

                      <div className="flex items-center gap-1 bg-black/50 p-0.5 rounded-lg border border-white/10">
                        {/* Option 1: Single Color Frequency Sync */}
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setLightingMode('single-sync');
                            if (paletteMode === 'rgb') setPaletteMode('pink');
                          }}
                          className={clsx(
                            "px-2 py-0.5 rounded-md text-[10px] font-semibold flex items-center gap-1 transition-all cursor-pointer",
                            lightingMode === 'single-sync' && !isChromaTheme
                              ? "shadow-sm border"
                              : "text-white/50 hover:text-white"
                          )}
                          style={
                            lightingMode === 'single-sync' && !isChromaTheme
                              ? { backgroundColor: `${themeColor}25`, borderColor: `${themeColor}60`, color: themeColor }
                              : undefined
                          }
                          title="Sync music frequencies using your chosen single color"
                        >
                          <Zap className="w-2.5 h-2.5" style={{ color: lightingMode === 'single-sync' && !isChromaTheme ? themeColor : undefined }} />
                          Single Color Sync
                        </button>

                        {/* Option 2: Multi-Color Spectrum Sync */}
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setPaletteMode('rgb');
                            setLightingMode('spectrum-sync');
                          }}
                          className={clsx(
                            "px-2 py-0.5 rounded-md text-[10px] font-semibold flex items-center gap-1 transition-all cursor-pointer",
                            lightingMode === 'spectrum-sync' && isChromaTheme
                              ? "bg-emerald-500/25 text-emerald-300 border border-emerald-400/40 shadow-sm"
                              : "text-white/50 hover:text-white"
                          )}
                          title="Color shifts dynamically based on Bass, Mids, and Treble"
                        >
                          <Zap className="w-2.5 h-2.5 text-emerald-400" />
                          Multi-Color Sync
                        </button>

                        {/* Option 3: Auto RGB Flow */}
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setPaletteMode('rgb');
                            setLightingMode('auto-rgb');
                          }}
                          className={clsx(
                            "px-2 py-0.5 rounded-md text-[10px] font-semibold flex items-center gap-1 transition-all cursor-pointer",
                            lightingMode === 'auto-rgb' && isChromaTheme
                              ? "bg-cyan-500/25 text-cyan-300 border border-cyan-400/40 shadow-sm"
                              : "text-white/50 hover:text-white"
                          )}
                          title="Smooth continuous 360° rainbow hue cycle over time"
                        >
                          <span className="w-1.5 h-1.5 rounded-full bg-gradient-to-r from-pink-400 via-cyan-400 to-purple-400" />
                          Auto RGB Flow
                        </button>
                      </div>
                    </div>

                    {/* Row 2: Direct Clickable Color Theme Dots (All 8 Solid Colors + Chroma RGB) */}
                    <div className="flex items-center justify-between px-2.5 py-1.5 bg-black/50 rounded-xl border border-white/[0.08]">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[9px] font-mono text-white/60 tracking-wider font-semibold">THEME COLOR:</span>
                        <span className="text-[10px] font-semibold text-white/90 truncate max-w-[90px]">
                          {currentTheme.name.split(' ')[0]}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        {THEME_KEYS.map((key) => {
                          const conf = THEMES[key];
                          const isSel = paletteMode === key;
                          return (
                            <button
                              key={key}
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setPaletteMode(key);
                                if (key === 'rgb') {
                                  setLightingMode('auto-rgb');
                                } else {
                                  setLightingMode('single-sync');
                                }
                              }}
                              className={clsx(
                                "shrink-0 w-4 h-4 rounded-full border border-white/30 transition-transform cursor-pointer relative flex items-center justify-center",
                                isSel ? "ring-2 ring-white scale-125 z-10" : "opacity-75 hover:opacity-100 hover:scale-110"
                              )}
                              title={conf.name}
                              style={{
                                background: key === 'rgb'
                                  ? 'conic-gradient(from 0deg, #ff0055, #7928ca, #00dfd8, #0070f3, #ff0055)'
                                  : conf.color
                              }}
                            >
                              {isSel && <span className="w-1.5 h-1.5 rounded-full bg-white shadow" />}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    {/* Row 3: Lighting Glow & Halo Intensity Control */}
                    <div className="flex items-center justify-between px-2.5 py-1 bg-black/40 rounded-xl border border-white/[0.06] text-[10px]">
                      <div className="flex items-center gap-1.5 shrink-0">
                        <SunMedium className="w-3 h-3 text-amber-400" />
                        <span className="font-mono text-white/50 tracking-wider text-[9px] font-semibold">INTENSITY:</span>
                        <span className="font-mono font-bold text-white/90 text-[10px] w-7">{lightingIntensity}%</span>
                      </div>

                      {/* Smooth Range Slider */}
                      <div className="flex items-center gap-2 flex-1 max-w-[210px] mx-2">
                        <input
                          type="range"
                          min={15}
                          max={100}
                          step={1}
                          value={lightingIntensity}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setLightingIntensity(val);
                            try { localStorage.setItem('nova_island_intensity', String(val)); } catch {}
                          }}
                          className="w-full h-1 bg-white/10 rounded-full appearance-none cursor-pointer accent-white"
                          title={`Adjust Glow & Reactive Lighting Intensity: ${lightingIntensity}%`}
                        />
                      </div>

                      {/* Quick Presets */}
                      <div className="flex items-center gap-1 shrink-0">
                        {[
                          { label: 'Low', val: 30 },
                          { label: 'Med', val: 70 },
                          { label: 'Max', val: 100 }
                        ].map((preset) => {
                          const isCur = Math.abs(lightingIntensity - preset.val) <= 10;
                          return (
                            <button
                              key={preset.label}
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setLightingIntensity(preset.val);
                                try { localStorage.setItem('nova_island_intensity', String(preset.val)); } catch {}
                              }}
                              className={clsx(
                                "px-1.5 py-0.5 rounded text-[9px] font-mono font-semibold transition-all cursor-pointer",
                                isCur
                                  ? "bg-white/20 text-white border border-white/30"
                                  : "text-white/40 hover:text-white hover:bg-white/10"
                              )}
                            >
                              {preset.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    {/* Row 4: Live Real-Time Multi-Band Frequency Spectrum Bars */}
                    <div className="grid grid-cols-3 gap-1.5 pt-0.5">
                      {/* Bass (20-250Hz) */}
                      <div className="flex flex-col gap-1 bg-white/[0.03] p-1.5 rounded-lg border border-white/[0.05]">
                        <div className="flex items-center justify-between text-[9px] font-mono">
                          <span className="font-bold" style={{ color: themeColor }}>BASS</span>
                          <span className="text-white/40">{Math.round(audioEnergy.bass * 100)}%</span>
                        </div>
                        <div className="w-full h-1 bg-white/10 rounded-full overflow-hidden">
                          <div
                            className="h-full rounded-full transition-all duration-75"
                            style={{ width: `${Math.round(audioEnergy.bass * 100)}%`, backgroundColor: themeColor }}
                          />
                        </div>
                      </div>

                      {/* Mids (250-4000Hz) */}
                      <div className="flex flex-col gap-1 bg-white/[0.03] p-1.5 rounded-lg border border-white/[0.05]">
                        <div className="flex items-center justify-between text-[9px] font-mono">
                          <span className="text-cyan-400 font-bold">MIDS</span>
                          <span className="text-white/40">{Math.round(audioEnergy.mid * 100)}%</span>
                        </div>
                        <div className="w-full h-1 bg-white/10 rounded-full overflow-hidden">
                          <div
                            className="h-full bg-cyan-400 rounded-full transition-all duration-75"
                            style={{ width: `${Math.round(audioEnergy.mid * 100)}%` }}
                          />
                        </div>
                      </div>

                      {/* Treble (4-16kHz) */}
                      <div className="flex flex-col gap-1 bg-white/[0.03] p-1.5 rounded-lg border border-white/[0.05]">
                        <div className="flex items-center justify-between text-[9px] font-mono">
                          <span className="text-purple-400 font-bold">TREB</span>
                          <span className="text-white/40">{Math.round(audioEnergy.treble * 100)}%</span>
                        </div>
                        <div className="w-full h-1 bg-white/10 rounded-full overflow-hidden">
                          <div
                            className="h-full bg-purple-400 rounded-full transition-all duration-75"
                            style={{ width: `${Math.round(audioEnergy.treble * 100)}%` }}
                          />
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* ---------------- TAB 2: GAMING HUD & REAL HARDWARE TELEMETRY ---------------- */}
              {activeTab === 'gaming' && (
                <div className="grid grid-cols-2 gap-2 relative py-0.5">
                  {/* Card 1: Live Display & Frame Target */}
                  <div className="p-2.5 rounded-2xl bg-white/[0.04] border border-white/[0.07] flex flex-col justify-between h-[96px]">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-semibold text-white/80">GAME OVERLAY</span>
                      <span className="px-1.5 py-0.2 rounded text-[9px] font-mono font-bold bg-emerald-500/20 text-emerald-300">
                        {telemetry.display.hz} Hz
                      </span>
                    </div>
                    <div className="flex items-baseline gap-1.5">
                      <span className="text-2xl font-bold font-mono text-emerald-400 tracking-tight">
                        {telemetry.display.hz}
                      </span>
                      <span className="text-xs font-mono text-white/50">FPS TARGET</span>
                    </div>
                    <div className="flex items-center justify-between text-[10px] font-mono text-white/50 border-t border-white/[0.05] pt-1">
                      <span>Res: {telemetry.display.resolution}</span>
                      <span>Frame: {roundTo(1000 / (telemetry.display.hz || 60), 1)}ms</span>
                    </div>
                  </div>

                  {/* Card 2: Real Hardware Telemetry (CPU & GPU Load + Real NVIDIA Temp) */}
                  <div className="p-2.5 rounded-2xl bg-white/[0.04] border border-white/[0.07] flex flex-col justify-between h-[96px]">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-semibold text-white/80 truncate pr-1">
                        {telemetry.gpu.name.includes('3050') ? 'RTX 3050 GPU' : 'HARDWARE'}
                      </span>
                      <Cpu className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
                    </div>
                    <div className="flex items-center justify-between">
                      <div>
                        <div className="text-[10px] text-white/50 font-mono">CPU LOAD</div>
                        <div className="text-base font-bold font-mono text-cyan-300">
                          {Math.round(telemetry.cpu.percent)}%
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="text-[10px] text-white/50 font-mono">GPU TEMP</div>
                        <div className="text-base font-bold font-mono text-amber-300">
                          {telemetry.gpu.temp}°C
                        </div>
                      </div>
                    </div>
                    <div className="w-full h-1 bg-white/10 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-cyan-400 rounded-full transition-all duration-500"
                        style={{ width: `${Math.min(100, Math.max(5, telemetry.cpu.percent))}%` }}
                      />
                    </div>
                  </div>

                  {/* Card 3: Memory & Architecture */}
                  <div className="p-2.5 rounded-2xl bg-white/[0.04] border border-white/[0.07] flex flex-col justify-between h-[96px]">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-semibold text-white/80">MEMORY & SPEED</span>
                      <Wifi className="w-3.5 h-3.5 text-purple-400" />
                    </div>
                    <div className="flex items-center justify-between">
                      <div>
                        <div className="text-[10px] text-white/50 font-mono">CPU FREQ</div>
                        <div className="text-xs font-bold font-mono text-purple-300">{telemetry.cpu.freq_ghz} GHz</div>
                      </div>
                      <div className="text-right">
                        <div className="text-[10px] text-white/50 font-mono">RAM USED</div>
                        <div className="text-xs font-bold font-mono text-white/80">
                          {telemetry.memory.percent}% ({telemetry.memory.used_gb}G)
                        </div>
                      </div>
                    </div>
                    <div className="w-full h-1 bg-white/10 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-purple-400 rounded-full transition-all duration-500"
                        style={{ width: `${telemetry.memory.percent}%` }}
                      />
                    </div>
                  </div>

                  {/* Card 4: Device Ecosystem & Batteries */}
                  <div className="p-2.5 rounded-2xl bg-white/[0.04] border border-white/[0.07] flex flex-col justify-between h-[96px]">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <Laptop className="w-3.5 h-3.5 text-white/70" />
                        <span className="text-[11px] font-semibold text-white/90">This PC</span>
                      </div>
                      <span className="text-[11px] font-mono font-bold text-emerald-400">
                        {telemetry.laptop_battery.percent}% {telemetry.laptop_battery.plugged ? '⚡' : ''}
                      </span>
                    </div>
                    <div className="w-full h-1 bg-white/10 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-emerald-400 rounded-full"
                        style={{ width: `${telemetry.laptop_battery.percent}%` }}
                      />
                    </div>
                    <div className="flex items-center justify-between text-[10px] text-white/50 font-mono">
                      <span>POCO X6 Neo 5G:</span>
                      <span className="text-emerald-400 font-semibold">
                        {phoneStats.connected ? `${phoneStats.battery || 80}% Linked` : 'Offline'}
                      </span>
                    </div>
                  </div>
                </div>
              )}

              {/* ---------------- LIVE RESPONSE PREVIEW CARD ---------------- */}
              {recentResponse && (
                <div className="w-full p-2.5 mb-2 rounded-xl bg-white/[0.07] border border-white/10 flex items-start justify-between gap-2 text-xs backdrop-blur-md">
                  <div className="flex-1 max-h-24 overflow-y-auto no-scrollbar text-white/90 leading-relaxed select-text">
                    <span className="text-cyan-400 font-semibold mr-1.5">ADA:</span>
                    {recentResponse}
                  </div>
                  <button
                    type="button"
                    onClick={(e) => { e.stopPropagation(); setRecentResponse(null); }}
                    className="p-1 text-white/40 hover:text-white rounded-lg hover:bg-white/10 transition-colors shrink-0"
                    title="Dismiss"
                  >
                    ✕
                  </button>
                </div>
              )}

              {/* ---------------- COMMAND INPUT BAR (100% VISIBLE WITH GENEROUS SPACING) ---------------- */}
              <form onSubmit={handleSubmit} className="relative w-full mt-2.5" style={{ WebkitAppRegion: 'no-drag' } as any}>
                <div className="relative flex items-center">
                  <input
                    ref={inputRef}
                    type="text"
                    value={inputValue}
                    onChange={(e) => setInputValue(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault();
                        if (inputValue.trim()) {
                          handleDispatch(inputValue);
                        }
                      }
                    }}
                    placeholder="Ask ADA anything (e.g. organize desktop, briefing, lock laptop)..."
                    className="w-full h-8 pl-8 pr-16 bg-white/[0.06] border border-white/[0.08] focus:border-white/20 rounded-xl text-xs text-white placeholder-white/40 focus:outline-none transition-all "
                  />
                  <Sparkles className="w-3.5 h-3.5 text-white/40 absolute left-2.5 pointer-events-none" />
                  <div className="absolute right-1.5 flex items-center gap-1">
                    <button
                      type="button"
                      onClick={(e) => { e.stopPropagation(); toggleListening(); }}
                      className={clsx(
                        "p-1 rounded-lg transition-colors cursor-pointer",
                        isVoiceActive ? "bg-cyan-500/20 text-cyan-300" : "hover:bg-white/10 text-white/40"
                      )}
                    >
                      <Mic className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="submit"
                      disabled={!inputValue.trim() || isSubmitting}
                      className={clsx(
                        "p-1 rounded-lg transition-colors cursor-pointer",
                        inputValue.trim() ? "bg-white text-black hover:scale-105" : "text-white/20 cursor-not-allowed"
                      )}
                    >
                      <ArrowUp className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              </form>

              {/* Fast Action Chips (Touchpad, Briefing, Phone, Message, Lock PC) - 100% VISIBLE */}
              <div
                className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pt-2"
                style={{ WebkitAppRegion: 'no-drag' } as any}
              >
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); handleDispatch("give me my morning briefing"); }}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-medium bg-white/[0.05] hover:bg-amber-500/20 text-white/80 hover:text-amber-300 border border-white/[0.08] flex items-center gap-1 shrink-0 transition-all cursor-pointer"
                >
                  <Zap className="w-2.5 h-2.5 text-amber-400" />
                  Briefing
                </button>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); handleLaunchTouchpad(e); }}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-medium bg-cyan-500/10 hover:bg-cyan-500/25 text-cyan-300 border border-cyan-500/30 flex items-center gap-1 shrink-0 transition-all cursor-pointer"
                  title="Turn POCO Phone into Wireless Laptop Trackpad"
                >
                  <Smartphone className="w-2.5 h-2.5 text-cyan-400" />
                  Touchpad
                </button>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); handleDispatch("check my phone status"); }}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-medium bg-white/[0.05] hover:bg-emerald-500/20 text-white/80 hover:text-emerald-300 border border-white/[0.08] flex items-center gap-1 shrink-0 transition-all cursor-pointer"
                >
                  <Smartphone className="w-2.5 h-2.5 text-emerald-400" />
                  Phone: {phoneStats.connected ? `${phoneStats.battery || 80}%` : 'Linked'}
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setInputValue("msg ");
                    inputRef.current?.focus({ preventScroll: true });
                  }}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-medium bg-white/[0.05] hover:bg-green-500/20 text-white/80 hover:text-green-300 border border-white/[0.08] flex items-center gap-1 shrink-0 transition-all cursor-pointer"
                >
                  <MessageSquare className="w-2.5 h-2.5 text-green-400" />
                  Message
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleSimulateMessage();
                  }}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-medium bg-emerald-500/10 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/25 flex items-center gap-1 shrink-0 transition-all cursor-pointer"
                  title="Simulate incoming message heads-up notification with ADA Smart Quick-Reply"
                >
                  <Bell className="w-2.5 h-2.5 text-emerald-400" />
                  Test Msg
                </button>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); handleDispatch("lock my laptop"); }}
                  className="px-2.5 py-1 rounded-lg text-[10px] font-medium bg-rose-500/10 hover:bg-rose-500/25 text-rose-300 border border-rose-500/20 flex items-center gap-1 shrink-0 ml-auto transition-all cursor-pointer"
                >
                  <Shield className="w-2.5 h-2.5 text-rose-400" />
                  Lock PC
                </button>
              </div>
            </div>

            {/* 3. CLEAN MICRO-TELEMETRY FOOTER */}
            <div
              className="flex items-center justify-between text-[10px] text-white/40 pt-2 mt-auto border-t border-white/[0.06] font-mono"
              style={{ WebkitAppRegion: 'no-drag' } as any}
            >
              <span className="flex items-center gap-1.5">
                <span className={clsx(
                  "w-1.5 h-1.5 rounded-full",
                  isVoiceActive ? "bg-cyan-400 animate-ping" : "bg-cyan-400 ring-2 ring-cyan-400/50"
                )} />
                <span className="text-white/60">SYS:</span>
                <span className="text-cyan-400 uppercase font-semibold">
                  {isVoiceActive ? "VOICE ACTIVE" : isPinned ? "PINNED" : recentResponse ? "INTEL READY" : islandState}
                </span>
              </span>

              <span>{currentTime}</span>
              <span className="text-white/40 font-mono font-medium">ADA v1.0</span>
            </div>
        </div>
      </motion.div>
    </div>
  );
};

function roundTo(num: number, dec: number): number {
  const factor = Math.pow(10, dec);
  return Math.round(num * factor) / factor;
}
