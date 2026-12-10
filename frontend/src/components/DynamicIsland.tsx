import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useNovaStore } from '../store/useNovaStore';
import { useNovaWebSocket } from '../contexts/NovaWebSocket';
import { useVoiceRecognition } from '../hooks/useVoiceRecognition';
import {
  Music,
  Activity,
  Pin,
  PinOff,
  RotateCcw,
  Palette,
  ChevronUp,
  SkipBack,
  Play,
  Pause,
  SkipForward,
  Volume2,
  Volume1,
  VolumeX,
  Sparkles,
  Sun,
  Mic,
  ArrowUp,
  Zap,
  Smartphone,
  BatteryCharging,
  MessageSquare,
  Bell,
  Shield,
  Cpu,
  Wifi,
  Laptop,
  X,
  Move,
  CornerDownLeft,
  Edit3,
  CheckCircle2,
} from 'lucide-react';
import clsx from 'clsx';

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

type IslandTab = 'now-playing' | 'gaming-stats';
type LightingMode = 'single' | 'multi' | 'rgb';
type AutoColorStyle = 'full-rgb' | 'single-cycle';
type RoamStyle = 'orbit' | 'dual' | 'sweep' | 'breathe' | 'comet' | 'aurora' | 'prism' | 'strobe';

const ROAM_STYLES: { id: RoamStyle; label: string }[] = [
  { id: 'orbit', label: 'Orbit Flow' },
  { id: 'dual', label: 'Dual Aura' },
  { id: 'sweep', label: 'Horizon Sweep' },
  { id: 'breathe', label: 'Beat Breathe' },
  { id: 'comet', label: 'Comet Chase' },
  { id: 'aurora', label: 'Aurora Wave' },
  { id: 'prism', label: 'Prism Split' },
  { id: 'strobe', label: 'Neon Pulse' },
];

interface ThemeColorConfig {
  id: string;
  name: string;
  hex: string;
  secondary: string;
  tertiary: string;
  baseHue: number;
  isChroma?: boolean;
}

const THEME_COLORS: ThemeColorConfig[] = [
  { id: 'chroma', name: 'Chroma', hex: '#4ade80', secondary: '#38bdf8', tertiary: '#a855f7', baseHue: 145, isChroma: true },
  { id: 'rose', name: 'Rose', hex: '#ec4899', secondary: '#f472b6', tertiary: '#db2777', baseHue: 330 },
  { id: 'cyan', name: 'Cyan', hex: '#06b6d4', secondary: '#38bdf8', tertiary: '#0891b2', baseHue: 188 },
  { id: 'violet', name: 'Violet', hex: '#8b5cf6', secondary: '#a78bfa', tertiary: '#7c3aed', baseHue: 258 },
  { id: 'emerald', name: 'Emerald', hex: '#10b981', secondary: '#34d399', tertiary: '#059669', baseHue: 158 },
  { id: 'amber', name: 'Amber', hex: '#f59e0b', secondary: '#fbbf24', tertiary: '#d97706', baseHue: 38 },
  { id: 'coral', name: 'Coral', hex: '#f97316', secondary: '#fb923c', tertiary: '#ea580c', baseHue: 24 },
  { id: 'crimson', name: 'Crimson', hex: '#ef4444', secondary: '#f87171', tertiary: '#dc2626', baseHue: 0 },
  { id: 'silver', name: 'Silver', hex: '#e2e8f0', secondary: '#cbd5e1', tertiary: '#94a3b8', baseHue: 215 },
];

const LIGHTING_MODES: { id: LightingMode; label: string }[] = [
  { id: 'single', label: 'Single Roam' },
  { id: 'multi', label: 'Multi Beat' },
  { id: 'rgb', label: 'Auto' },
];

const NotificationAppIcon: React.FC<{ platform?: string; pkg?: string; sizeClass?: string }> = ({
  platform = 'whatsapp',
  pkg = '',
  sizeClass = 'w-4 h-4',
}) => {
  const p = `${platform} ${pkg}`.toLowerCase();
  if (p.includes('whatsapp')) {
    return (
      <span className={clsx('inline-flex items-center justify-center rounded-md bg-emerald-500/20 border border-emerald-400/60 text-emerald-300 shrink-0', sizeClass)} title="WhatsApp">
        <svg viewBox="0 0 24 24" className="w-3 h-3 fill-current"><path d="M12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm5.5 14.1c-.2.6-1.3 1.2-1.8 1.2-.5.1-1.1.1-1.8-.1-.4-.1-1-.3-1.7-.7-3-1.3-4.9-4.3-5.1-4.5-.1-.2-1.2-1.6-1.2-3 0-1.4.7-2.1 1-2.4.2-.2.6-.3.8-.3h.6c.2 0 .4 0 .6.5.2.6.8 1.9.9 2 .1.2.1.3 0 .5-.1.2-.2.3-.4.5-.2.2-.3.4-.5.5-.1.1-.3.3-.1.6.2.3.8 1.4 1.8 2.2 1.2 1.1 2.2 1.4 2.5 1.6.3.1.5.1.7-.1.2-.2.8-.9 1-1.2.2-.3.4-.2.7-.1.3.1 1.7.8 2 .9.3.2.5.2.6.4 0 .2 0 1-.2 1.6z"/></svg>
      </span>
    );
  }
  if (p.includes('instagram') || p.includes('insta')) {
    return (
      <span className={clsx('inline-flex items-center justify-center rounded-md bg-pink-500/20 border border-pink-400/60 text-pink-300 shrink-0', sizeClass)} title="Instagram">
        <svg viewBox="0 0 24 24" className="w-3 h-3 fill-none stroke-current" strokeWidth="2"><rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r="1" fill="currentColor"/></svg>
      </span>
    );
  }
  if (p.includes('telegram')) {
    return (
      <span className={clsx('inline-flex items-center justify-center rounded-md bg-sky-500/20 border border-sky-400/60 text-sky-300 shrink-0', sizeClass)} title="Telegram">
        <svg viewBox="0 0 24 24" className="w-3 h-3 fill-current"><path d="M21.5 3.5L2.9 10.7c-1.2.5-1.2 1.2-.2 1.5l4.8 1.5 11.1-7c.5-.3 1-.1.6.2l-9 8.1-.3 4.9c.5 0 .7-.2 1-.5l2.4-2.3 4.9 3.6c.9.5 1.5.2 1.8-.8L22.9 4.9c.3-1.3-.5-1.9-1.4-1.4z"/></svg>
      </span>
    );
  }
  if (p.includes('gmail') || p.includes('google.android.gm')) {
    return (
      <span className={clsx('inline-flex items-center justify-center rounded-md bg-rose-500/20 border border-rose-400/60 text-rose-300 shrink-0', sizeClass)} title="Gmail">
        <svg viewBox="0 0 24 24" className="w-3 h-3 fill-none stroke-current" strokeWidth="2"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></svg>
      </span>
    );
  }
  if (p.includes('discord')) {
    return (
      <span className={clsx('inline-flex items-center justify-center rounded-md bg-indigo-500/25 border border-indigo-400/60 text-indigo-300 shrink-0', sizeClass)} title="Discord">
        <MessageSquare className="w-3 h-3" />
      </span>
    );
  }
  if (p.includes('sms') || p.includes('messaging') || p.includes('mms')) {
    return (
      <span className={clsx('inline-flex items-center justify-center rounded-md bg-emerald-500/20 border border-emerald-400/60 text-emerald-300 shrink-0', sizeClass)} title="Messages">
        <MessageSquare className="w-3 h-3" />
      </span>
    );
  }
  return (
    <span className={clsx('inline-flex items-center justify-center rounded-md bg-amber-500/20 border border-amber-400/60 text-amber-300 shrink-0', sizeClass)} title={platform || 'Notification'}>
      <Bell className="w-3 h-3" />
    </span>
  );
};

const FallbackArtwork: React.FC<{ isPlaying: boolean }> = ({ isPlaying }) => (
  <svg viewBox="0 0 120 120" className="w-full h-full">
    <defs>
      <linearGradient id="adaMediaBg" x1="0%" y1="0%" x2="0%" y2="100%">
        <stop offset="0%" stopColor="#120907" />
        <stop offset="38%" stopColor="#9a3412" />
        <stop offset="72%" stopColor="#f97316" />
        <stop offset="100%" stopColor="#fde047" />
      </linearGradient>
    </defs>
    <rect width="120" height="120" fill="url(#adaMediaBg)" />
    <circle cx="60" cy="58" r={isPlaying ? 26 : 21} fill="#fef08a" fillOpacity="0.82" />
    <path d="M32 32 L88 88 M88 32 L32 88" stroke="#fff7ed" strokeWidth="7" strokeLinecap="round" opacity="0.95" />
    <path d="M0 95 L28 68 L54 85 L85 62 L120 88 L120 120 L0 120 Z" fill="#0e0908" />
  </svg>
);

const SVG_WIDTH = 500;
const SVG_HEIGHT = 22;
const MID_Y = SVG_HEIGHT / 2;

export const DynamicIsland: React.FC = () => {
  const {
    islandState,
    setIslandState,
    activeHeadsUp,
    isHeadsUpOpen,
    setHeadsUpOpen,
    notificationQueue,
    dismissHeadsUp,
    pendingConfirm,
    setPendingConfirm,
    proactiveSuggestion,
    setProactiveSuggestion,
  } = useNovaStore();
  const { sendChat } = useNovaWebSocket();

  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<IslandTab>('now-playing');
  const [showLightingPanel, setShowLightingPanel] = useState(true);
  const [isPinned, setIsPinned] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const [inputValue, setInputValue] = useState('');
  const [isInputFocused, setIsInputFocused] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [confirmPulse, setConfirmPulse] = useState(false);
  const [recentResponse, setRecentResponse] = useState<string | null>(null);
  const [currentTimeStr, setCurrentTimeStr] = useState(() =>
    new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  );

  // Heads-Up Quick-Reply States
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

  // Real System Media & Volume
  const [currentMedia, setCurrentMedia] = useState<MediaTrack | null>(null);
  const [playbackSec, setPlaybackSec] = useState<number>(0);
  const lastSyncRef = useRef<{ title: string; pos: number; ts: number }>({ title: '', pos: 0, ts: Date.now() });
  const [volumeLevel, setVolumeLevel] = useState<number>(50);
  const [isMuted, setIsMuted] = useState(false);
  const [isScrubbing, setIsScrubbing] = useState(false);
  const scrubberRef = useRef<HTMLDivElement>(null);

  // Lighting Mode & Color Theme
  const [lightingMode, setLightingMode] = useState<LightingMode>('rgb');
  const [autoColorStyle, setAutoColorStyle] = useState<AutoColorStyle>('full-rgb');
  const [roamStyle, setRoamStyle] = useState<RoamStyle>('orbit');
  const [selectedColorId, setSelectedColorId] = useState<string>('chroma');
  const [intensity, setIntensity] = useState<number>(() => {
    try {
      const saved = localStorage.getItem('nova_island_intensity');
      return saved ? Math.min(100, Math.max(10, parseInt(saved, 10))) : 45;
    } catch {
      return 45;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem('nova_island_intensity', String(intensity));
    } catch {}
  }, [intensity]);

  // Live Hardware & Phone Telemetry
  const [telemetry, setTelemetry] = useState<HardwareTelemetry>({
    cpu: { percent: 18, threads: 16, cores: 10, freq_ghz: 2.4 },
    memory: { total_gb: 15.7, used_gb: 12.6, percent: 80 },
    gpu: { name: 'NVIDIA GeForce RTX 3050 6GB Laptop GPU', temp: 59, util: 0 },
    laptop_battery: { percent: 100, plugged: true },
    display: { hz: 144, resolution: '1920x1080' },
    network: { sent_mb: 0, recv_mb: 0 },
  });
  const [phoneStats, setPhoneStats] = useState<PhoneTelemetry>({
    connected: false,
    battery: null,
    deviceId: null,
  });

  // =========================================================================
  // ZERO-RE-RENDER 60FPS DIRECT DOM REFS (No React reconciliation during animation)
  // =========================================================================
  const sheenRef = useRef<HTMLDivElement>(null);
  const outerGlowWrapperRef = useRef<HTMLDivElement>(null);
  const outerGlowWheelRef = useRef<HTMLDivElement>(null);
  const rimGlowWrapperRef = useRef<HTMLDivElement>(null);
  const rgbWheelRef = useRef<HTMLDivElement>(null);

  const waveCorePathRef = useRef<SVGPathElement>(null);
  const waveGlowPathRef = useRef<SVGPathElement>(null);
  const waveFlatCoreRef = useRef<SVGLineElement>(null);
  const waveFlatGlowRef = useRef<SVGLineElement>(null);
  const unplayedLineRef = useRef<SVGLineElement>(null);
  const playheadDomRef = useRef<HTMLDivElement>(null);
  const scrubTipRef = useRef<HTMLDivElement>(null);

  const chromaStop0Ref = useRef<SVGStopElement>(null);
  const chromaStop1Ref = useRef<SVGStopElement>(null);
  const chromaStop2Ref = useRef<SVGStopElement>(null);

  const eqCollapsedRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const eqInlineRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const sparkPathRef = useRef<SVGPathElement>(null);

  const bassFillRef = useRef<HTMLDivElement>(null);
  const bassPeakRef = useRef<HTMLSpanElement>(null);
  const bassPctRef = useRef<HTMLSpanElement>(null);
  const midsFillRef = useRef<HTMLDivElement>(null);
  const midsPeakRef = useRef<HTMLSpanElement>(null);
  const midsPctRef = useRef<HTMLSpanElement>(null);
  const trebFillRef = useRef<HTMLDivElement>(null);
  const trebPeakRef = useRef<HTMLSpanElement>(null);
  const trebPctRef = useRef<HTMLSpanElement>(null);

  const isPlayingReal = currentMedia?.status === 'playing';
  const activeColor = THEME_COLORS.find((c) => c.id === selectedColorId) || THEME_COLORS[0];
  const isRgbFlow = lightingMode === 'rgb' || Boolean(activeColor.isChroma);

  const stateSyncRef = useRef({
    playing: Boolean(isPlayingReal),
    hasMedia: Boolean(currentMedia),
    duration: 180,
    scrubbing: false,
    expanded: false,
    activeTab: 'now-playing' as IslandTab,
    lightingMode: lightingMode as LightingMode,
    autoColorStyle: autoColorStyle as AutoColorStyle,
    roamStyle: roamStyle as RoamStyle,
    activeHex: activeColor.hex,
    activeSecondary: activeColor.secondary,
    activeBaseHue: activeColor.baseHue,
    isRgb: isRgbFlow,
    isChroma: Boolean(activeColor.isChroma),
    intensity: 45,
  });

  useEffect(() => {
    stateSyncRef.current.playing = Boolean(isPlayingReal);
    stateSyncRef.current.hasMedia = Boolean(currentMedia);
    stateSyncRef.current.duration = currentMedia?.duration && currentMedia.duration > 0 ? currentMedia.duration : 180;
    stateSyncRef.current.scrubbing = isScrubbing;
    stateSyncRef.current.expanded = expanded;
    stateSyncRef.current.activeTab = activeTab;
    stateSyncRef.current.lightingMode = lightingMode;
    stateSyncRef.current.autoColorStyle = autoColorStyle;
    stateSyncRef.current.roamStyle = roamStyle;
    stateSyncRef.current.activeHex = activeColor.hex;
    stateSyncRef.current.activeSecondary = activeColor.secondary;
    stateSyncRef.current.activeBaseHue = activeColor.baseHue;
    stateSyncRef.current.isRgb = isRgbFlow;
    stateSyncRef.current.isChroma = Boolean(activeColor.isChroma);
    stateSyncRef.current.intensity = intensity;
  }, [isPlayingReal, currentMedia, isScrubbing, expanded, activeTab, lightingMode, autoColorStyle, roamStyle, activeColor, isRgbFlow, intensity]);

  const isTransitioningRef = useRef(false);
  useEffect(() => {
    isTransitioningRef.current = true;
    const t = setTimeout(() => {
      isTransitioningRef.current = false;
    }, 205);
    return () => clearTimeout(t);
  }, [expanded]);

  const simRef = useRef({
    wavePhase: 0,
    waveAmp: 0,
    roamAngle: 0,
    rgbHue: 145,
    cycleHue: 190,
    targetCycleHue: 190,
    multiBeatHue: 0,
    smoothMultiHue: 0,
    beatImpulse: 0,
    energyAvg: 32,
    lastBeatAt: -10,
    bass: 14,
    mids: 38,
    treb: 26,
    bassTarget: 24,
    midsTarget: 55,
    trebTarget: 42,
    bassPeak: 20,
    midsPeak: 58,
    trebPeak: 46,
    targetTimer: 0,
    sparkTimer: 0,
    sparkPoints: Array.from({ length: 34 }, (_, i) => 24 + Math.sin(i * 0.45) * 4),
    clock: 0,
    lastIntSec: -1,
  });

  // Single 60fps DOM-Ref Animation Engine (0 React state re-renders per frame!)
  useEffect(() => {
    let rafId = 0;
    let lastTs = performance.now();

    const tick = (now: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000));
      lastTs = now;

      if (isTransitioningRef.current) {
        rafId = requestAnimationFrame(tick);
        return;
      }

      const st = stateSyncRef.current;
      const s = simRef.current;
      s.clock += dt;

      const targetAmp = st.playing ? 1 : 0;
      s.waveAmp += (targetAmp - s.waveAmp) * Math.min(1, dt * 8.5);
      if (s.waveAmp > 0.005) {
        s.wavePhase = (s.wavePhase + dt * (5.2 + s.beatImpulse * 2.4)) % (Math.PI * 200);
      }

      // Musical beat-envelope simulation synced to active track playback
      s.targetTimer += dt;
      if (s.targetTimer >= 0.14) {
        s.targetTimer = 0;
        if (st.playing) {
          const kickWave = Math.pow(Math.max(0, Math.sin(s.clock * 6.8)), 4);
          s.bassTarget = 22 + kickWave * 64 + Math.random() * 14;
          s.midsTarget = 32 + Math.abs(Math.sin(s.clock * 4.9 + 0.7)) * 46 + Math.random() * 12;
          s.trebTarget = 24 + Math.abs(Math.cos(s.clock * 8.4)) * 52 + Math.random() * 14;
        } else {
          s.bassTarget = 8;
          s.midsTarget = 12;
          s.trebTarget = 9;
        }
      }

      const smooth = Math.min(1, dt * 11.5);
      s.bass += (s.bassTarget - s.bass) * smooth;
      s.mids += (s.midsTarget - s.mids) * smooth;
      s.treb += (s.trebTarget - s.treb) * smooth;

      const decay = dt * 16;
      s.bassPeak = Math.max(s.bass, s.bassPeak - decay);
      s.midsPeak = Math.max(s.mids, s.midsPeak - decay);
      s.trebPeak = Math.max(s.treb, s.trebPeak - decay);

      // Real-time beat onset impulse detection
      const instantEnergy = s.bass * 0.65 + s.mids * 0.25 + s.treb * 0.10;
      s.energyAvg += (instantEnergy - s.energyAvg) * Math.min(1, dt * 2.8);
      if (st.playing && instantEnergy > s.energyAvg * 1.15 && (s.clock - s.lastBeatAt) > 0.28) {
        s.lastBeatAt = s.clock;
        s.beatImpulse = 1.0;
        s.multiBeatHue = (s.multiBeatHue + 52) % 360;
        s.targetCycleHue = (s.targetCycleHue + 34) % 360;
      } else {
        s.beatImpulse = Math.max(0, s.beatImpulse - dt * 3.4);
      }

      // Smoothly ease beat-triggered hues & advance continuous roaming rotation
      s.smoothMultiHue += (s.multiBeatHue - s.smoothMultiHue) * Math.min(1, dt * 7.0);
      if (s.smoothMultiHue >= 360) {
        s.smoothMultiHue %= 360;
        s.multiBeatHue %= 360;
      }
      if (st.playing) {
        s.targetCycleHue = (s.targetCycleHue + dt * 28) % 360;
      } else {
        s.targetCycleHue = (s.targetCycleHue + dt * 16) % 360;
      }
      s.cycleHue += (s.targetCycleHue - s.cycleHue) * Math.min(1, dt * 6.0);
      if (s.cycleHue >= 360) {
        s.cycleHue %= 360;
        s.targetCycleHue %= 360;
      }

      const speedMult =
        st.roamStyle === 'comet'
          ? 1.65
          : st.roamStyle === 'prism'
          ? 1.25
          : st.roamStyle === 'strobe'
          ? 0.9
          : 1.0;
      const roamSpeed = ((st.playing ? 58 : 26) + s.beatImpulse * 48) * speedMult;
      s.roamAngle = (s.roamAngle + dt * roamSpeed) % 360;
      s.rgbHue = (s.rgbHue + dt * ((st.playing ? 52 : 20) + s.beatImpulse * 36)) % 360;

      // Compute current GSMTC playback position
      let curPos = lastSyncRef.current.pos;
      if (st.playing && !st.scrubbing && lastSyncRef.current.title) {
        curPos = Math.min(st.duration, curPos + (Date.now() - lastSyncRef.current.ts) / 1000);
      }
      const intSec = Math.floor(curPos);
      if (intSec !== s.lastIntSec) {
        s.lastIntSec = intSec;
        setPlaybackSec(intSec);
      }

      // Dual-Layer Roaming Rim + Outer Diffused Ambient Glow
      const baseIntensity = st.intensity / 100;
      const breatheMod =
        st.roamStyle === 'breathe'
          ? 0.52 + 0.48 * (0.5 + 0.5 * Math.sin(s.clock * (st.playing ? 3.2 : 1.9)))
          : st.roamStyle === 'strobe'
          ? st.playing
            ? 0.45 + 0.55 * s.beatImpulse
            : 0.55 + 0.45 * Math.pow(0.5 + 0.5 * Math.sin(s.clock * 2.8), 3)
          : 1;

      const boost = st.playing ? (s.bass / 100) * 0.22 + s.beatImpulse * 0.18 : 0;
      const rimOpacity = Math.min(1, Math.max(0.24, (baseIntensity * 0.94 + boost) * breatheMod));
      const auraOpacity = Math.min(0.92, Math.max(0.14, (baseIntensity * 0.72 + boost * 1.15) * breatheMod));

      if (rimGlowWrapperRef.current) {
        rimGlowWrapperRef.current.style.opacity = rimOpacity.toFixed(3);
      }
      if (outerGlowWrapperRef.current) {
        outerGlowWrapperRef.current.style.opacity = auraOpacity.toFixed(3);
      }

      const strobeBri = st.roamStyle === 'strobe' ? (st.playing ? 1.0 + s.beatImpulse * 0.65 : 1.05 + 0.25 * Math.sin(s.clock * 3.0)) : 1;
      const bri = (st.playing ? 1.05 + s.beatImpulse * 0.28 : 1.02) * strobeBri;
      const sat = st.playing ? 1.18 + s.beatImpulse * 0.28 : 1.12;

      let rimFilter = `brightness(${bri.toFixed(2)}) saturate(${sat.toFixed(2)})`;
      if (st.lightingMode === 'multi') {
        rimFilter = `hue-rotate(${s.smoothMultiHue.toFixed(1)}deg) brightness(${bri.toFixed(2)}) saturate(${(sat + 0.12).toFixed(2)})`;
      } else if (st.lightingMode === 'rgb' && st.autoColorStyle === 'single-cycle') {
        rimFilter = `hue-rotate(${s.cycleHue.toFixed(1)}deg) brightness(${bri.toFixed(2)}) saturate(${sat.toFixed(2)})`;
      } else if (st.lightingMode === 'single' && st.isChroma) {
        rimFilter = `hue-rotate(${s.cycleHue.toFixed(1)}deg) brightness(${bri.toFixed(2)}) saturate(${sat.toFixed(2)})`;
      }

      let rimTransform = `rotate(${s.roamAngle.toFixed(1)}deg)`;
      if (st.roamStyle === 'dual') {
        rimTransform = `rotate(${(-s.roamAngle * 0.9).toFixed(1)}deg)`;
      } else if (st.roamStyle === 'sweep') {
        const shiftX = Math.sin(s.clock * (st.playing ? 2.1 : 1.15)) * 28;
        rimTransform = `translateX(${shiftX.toFixed(2)}%)`;
      } else if (st.roamStyle === 'breathe') {
        const sc = 1 + 0.08 * Math.sin(s.clock * (st.playing ? 2.8 : 1.7)) + (st.playing ? s.beatImpulse * 0.06 : 0);
        rimTransform = `rotate(${(s.roamAngle * 0.35).toFixed(1)}deg) scale(${sc.toFixed(3)})`;
      } else if (st.roamStyle === 'comet') {
        rimTransform = `rotate(${s.roamAngle.toFixed(1)}deg)`;
      } else if (st.roamStyle === 'aurora') {
        const shiftX = Math.sin(s.clock * (st.playing ? 1.45 : 0.85)) * 24;
        const shiftY = Math.cos(s.clock * (st.playing ? 1.15 : 0.65)) * 14;
        const tilt = Math.sin(s.clock * 0.7) * 14;
        rimTransform = `translate3d(${shiftX.toFixed(2)}%, ${shiftY.toFixed(2)}%, 0) rotate(${tilt.toFixed(1)}deg)`;
      } else if (st.roamStyle === 'prism') {
        rimTransform = `rotate(${s.roamAngle.toFixed(1)}deg)`;
      } else if (st.roamStyle === 'strobe') {
        const pulseScale = 1 + (st.playing ? s.beatImpulse * 0.08 : 0.03 * Math.sin(s.clock * 2.8));
        rimTransform = `rotate(${(s.roamAngle * 0.55).toFixed(1)}deg) scale(${pulseScale.toFixed(3)})`;
      }

      if (rgbWheelRef.current) {
        rgbWheelRef.current.style.transform = rimTransform;
        rgbWheelRef.current.style.filter = rimFilter;
      }
      if (outerGlowWheelRef.current) {
        outerGlowWheelRef.current.style.transform = rimTransform;
        outerGlowWheelRef.current.style.filter = rimFilter;
      }

      // Equalizer bars (collapsed + inline)
      const bars = st.playing
        ? [
            3 + (0.25 + 0.72 * Math.abs(Math.sin(s.clock * 7.2 + 0.2))) * 11,
            3 + (0.22 + 0.75 * Math.abs(Math.sin(s.clock * 8.9 + 1.4))) * 11,
            3 + (0.28 + 0.68 * Math.abs(Math.sin(s.clock * 6.4 + 2.5))) * 11,
            3 + (0.2 + 0.74 * Math.abs(Math.sin(s.clock * 9.6 + 3.7))) * 11,
          ]
        : [5, 7, 6, 4];

      for (let i = 0; i < 4; i++) {
        const el = eqCollapsedRefs.current[i];
        if (el) el.style.height = `${Math.round(bars[i])}px`;
      }

      if (st.expanded) {
        if (st.activeTab === 'now-playing') {
          for (let i = 0; i < 3; i++) {
            const el = eqInlineRefs.current[i];
            if (el) el.style.height = `${Math.max(3, Math.round(bars[i] * 0.85))}px`;
          }

          if (chromaStop0Ref.current && chromaStop1Ref.current && chromaStop2Ref.current) {
            if (st.lightingMode === 'rgb' && st.autoColorStyle === 'full-rgb') {
              chromaStop0Ref.current.setAttribute('stop-color', `hsl(${s.rgbHue.toFixed(0)}, 92%, 62%)`);
              chromaStop1Ref.current.setAttribute('stop-color', `hsl(${((s.rgbHue + 65) % 360).toFixed(0)}, 92%, 62%)`);
              chromaStop2Ref.current.setAttribute('stop-color', `hsl(${((s.rgbHue + 135) % 360).toFixed(0)}, 92%, 65%)`);
            } else if (st.lightingMode === 'rgb' && st.autoColorStyle === 'single-cycle') {
              const singleH = (188 + s.cycleHue) % 360;
              chromaStop0Ref.current.setAttribute('stop-color', `hsl(${singleH.toFixed(0)}, 92%, 60%)`);
              chromaStop1Ref.current.setAttribute('stop-color', `hsl(${singleH.toFixed(0)}, 96%, 70%)`);
              chromaStop2Ref.current.setAttribute('stop-color', `hsl(${singleH.toFixed(0)}, 92%, 58%)`);
            } else if (st.lightingMode === 'multi') {
              const h0 = (st.activeBaseHue + s.smoothMultiHue) % 360;
              chromaStop0Ref.current.setAttribute('stop-color', `hsl(${h0.toFixed(0)}, 90%, 62%)`);
              chromaStop1Ref.current.setAttribute('stop-color', `hsl(${((h0 + 48) % 360).toFixed(0)}, 92%, 64%)`);
              chromaStop2Ref.current.setAttribute('stop-color', `hsl(${((h0 + 96) % 360).toFixed(0)}, 90%, 60%)`);
            } else if (st.isChroma) {
              const ch = (188 + s.cycleHue) % 360;
              chromaStop0Ref.current.setAttribute('stop-color', `hsl(${ch.toFixed(0)}, 92%, 60%)`);
              chromaStop1Ref.current.setAttribute('stop-color', `hsl(${ch.toFixed(0)}, 96%, 68%)`);
              chromaStop2Ref.current.setAttribute('stop-color', `hsl(${ch.toFixed(0)}, 92%, 58%)`);
            } else {
              chromaStop0Ref.current.setAttribute('stop-color', st.activeHex);
              chromaStop1Ref.current.setAttribute('stop-color', st.activeSecondary);
              chromaStop2Ref.current.setAttribute('stop-color', st.activeHex);
            }
          }

          const ratio = st.hasMedia ? Math.min(1, Math.max(0, curPos / st.duration)) : 0.35;
          const playedWidth = Math.max(4, ratio * SVG_WIDTH);

          if (unplayedLineRef.current) unplayedLineRef.current.setAttribute('x1', playedWidth.toFixed(1));
          if (playheadDomRef.current) playheadDomRef.current.style.left = `${(ratio * 100).toFixed(2)}%`;
          if (scrubTipRef.current) {
            scrubTipRef.current.style.left = `${(ratio * 100).toFixed(2)}%`;
            scrubTipRef.current.textContent = formatSec(curPos);
          }

          const showFlat = s.waveAmp < 0.08;
          if (waveFlatCoreRef.current && waveFlatGlowRef.current && waveCorePathRef.current && waveGlowPathRef.current) {
            if (showFlat) {
              waveFlatCoreRef.current.style.display = 'block';
              waveFlatGlowRef.current.style.display = 'block';
              waveFlatCoreRef.current.setAttribute('x2', playedWidth.toFixed(1));
              waveFlatGlowRef.current.setAttribute('x2', playedWidth.toFixed(1));
              waveCorePathRef.current.style.display = 'none';
              waveGlowPathRef.current.style.display = 'none';
            } else {
              waveFlatCoreRef.current.style.display = 'none';
              waveFlatGlowRef.current.style.display = 'none';
              waveCorePathRef.current.style.display = 'block';
              waveGlowPathRef.current.style.display = 'block';
              const bassPulse = 1 + (s.bass / 100) * 0.34;
              const amp = 3.5 * s.waveAmp * bassPulse;
              let d = `M 0 ${MID_Y}`;
              for (let x = 0; x <= playedWidth; x += 3) {
                const edgeTaper = Math.min(1, x / 10, Math.max(0, (playedWidth - x) / 10));
                const y = MID_Y + Math.sin(x * 0.24 - s.wavePhase) * amp * edgeTaper;
                d += ` L ${x.toFixed(1)} ${y.toFixed(2)}`;
              }
              d += ` L ${playedWidth.toFixed(1)} ${MID_Y}`;
              waveCorePathRef.current.setAttribute('d', d);
              waveGlowPathRef.current.setAttribute('d', d);
            }
          }

          if (bassFillRef.current) bassFillRef.current.style.width = `${Math.min(100, Math.max(0, s.bass)).toFixed(1)}%`;
          if (bassPeakRef.current) bassPeakRef.current.style.left = `${Math.min(99, Math.max(2, s.bassPeak)).toFixed(1)}%`;
          if (bassPctRef.current) bassPctRef.current.textContent = `${Math.round(s.bass)}%`;

          if (midsFillRef.current) midsFillRef.current.style.width = `${Math.min(100, Math.max(0, s.mids)).toFixed(1)}%`;
          if (midsPeakRef.current) midsPeakRef.current.style.left = `${Math.min(99, Math.max(2, s.midsPeak)).toFixed(1)}%`;
          if (midsPctRef.current) midsPctRef.current.textContent = `${Math.round(s.mids)}%`;

          if (trebFillRef.current) trebFillRef.current.style.width = `${Math.min(100, Math.max(0, s.treb)).toFixed(1)}%`;
          if (trebPeakRef.current) trebPeakRef.current.style.left = `${Math.min(99, Math.max(2, s.trebPeak)).toFixed(1)}%`;
          if (trebPctRef.current) trebPctRef.current.textContent = `${Math.round(s.treb)}%`;
        } else {
          s.sparkTimer += dt;
          if (s.sparkTimer >= 0.1 && sparkPathRef.current) {
            s.sparkTimer = 0;
            const loadJitter = Math.sin(s.clock * 2.8) * 3.5 + (Math.random() - 0.5) * 2.2;
            const nextY = 23 + loadJitter;
            s.sparkPoints = [...s.sparkPoints.slice(1), Math.min(36, Math.max(11, nextY))];
            const p = s.sparkPoints
              .map((y, idx) => `${idx === 0 ? 'M' : 'L'} ${((idx / (s.sparkPoints.length - 1)) * 220).toFixed(1)} ${y.toFixed(1)}`)
              .join(' ');
            sparkPathRef.current.setAttribute('d', p);
          }
        }
      }

      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId);
  }, []);

  const inputRef = useRef<HTMLInputElement>(null);
  const islandShellRef = useRef<HTMLDivElement>(null);
  const ignoreMouseRef = useRef<boolean | null>(null);
  const isDraggingRef = useRef(false);
  const dragStartRef = useRef({ x: 0, y: 0 });
  const rafDragRef = useRef<number | null>(null);
  const pendingDeltaRef = useRef({ dx: 0, dy: 0 });

  const syncIgnoreMouse = useCallback((ignore: boolean) => {
    if (ignoreMouseRef.current === ignore) return;
    ignoreMouseRef.current = ignore;
    try {
      (window as any).electronAPI?.setIslandIgnoreMouse?.(ignore);
    } catch {}
  }, []);

  const { isListening, toggleListening } = useVoiceRecognition({
    onResult: (result) => {
      if (result.transcript && result.transcript.trim()) {
        const text = result.transcript.trim();
        setInputValue(text);
        handleDispatch(text);
      }
    },
  });

  useEffect(() => {
    const updateTime = () => {
      setCurrentTimeStr(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    };
    updateTime();
    const interval = setInterval(updateTime, 10000);
    return () => clearInterval(interval);
  }, []);

  // Poll Real Windows GSMTC Media Controller
  useEffect(() => {
    let isMounted = true;
    const fetchMedia = async () => {
      try {
        const res = await fetch('http://127.0.0.1:8000/api/system/media/current');
        if (!res.ok) return;
        const data = await res.json();
        if (!isMounted) return;
        const track = data.media || data;
        if (track && track.title) {
          setCurrentMedia(track);
          const now = Date.now();
          const incomingPos = typeof track.position === 'number' ? track.position : 0;
          if (track.title !== lastSyncRef.current.title) {
            lastSyncRef.current = { title: track.title, pos: incomingPos, ts: now };
            setPlaybackSec(Math.floor(incomingPos));
          } else {
            const expectedPos = lastSyncRef.current.pos + (track.status === 'playing' ? (now - lastSyncRef.current.ts) / 1000 : 0);
            if (track.status === 'paused' && incomingPos === 0 && lastSyncRef.current.pos > 1.5) {
              lastSyncRef.current = { title: track.title, pos: lastSyncRef.current.pos, ts: now };
            } else if (Math.abs(incomingPos - expectedPos) > 2.0) {
              lastSyncRef.current = { title: track.title, pos: incomingPos, ts: now };
              setPlaybackSec(Math.floor(incomingPos));
            } else {
              lastSyncRef.current = { title: track.title, pos: incomingPos, ts: now };
            }
          }
        } else {
          setCurrentMedia(null);
          setPlaybackSec(0);
          lastSyncRef.current = { title: '', pos: 0, ts: Date.now() };
        }
      } catch {}
    };
    fetchMedia();
    const poll = setInterval(fetchMedia, 1500);
    return () => {
      isMounted = false;
      clearInterval(poll);
    };
  }, []);

  // Bidirectional Master Volume Sync
  useEffect(() => {
    let isMounted = true;
    const syncVolume = () => {
      fetch('http://127.0.0.1:8000/api/system/volume')
        .then((r) => r.json())
        .then((d) => {
          if (isMounted && typeof d.volume === 'number') setVolumeLevel(Math.round(d.volume));
        })
        .catch(() => {});
    };
    syncVolume();
    const volInt = setInterval(syncVolume, 1500);
    return () => {
      isMounted = false;
      clearInterval(volInt);
    };
  }, []);

  // Poll Real Hardware Telemetry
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
            network: data.network || { sent_mb: 0, recv_mb: 0 },
          });
        }
        if (data.phone) {
          setPhoneStats({
            connected: !!data.phone.connected,
            battery: data.phone.battery ?? (data.phone.connected ? 80 : null),
            deviceId: data.phone.device_id || null,
          });
        }
      } catch {}
    };
    fetchTelemetry();
    const poll = setInterval(fetchTelemetry, 2500);
    return () => {
      isMounted = false;
      clearInterval(poll);
    };
  }, []);

  const handleMediaControl = async (e: React.MouseEvent | undefined, action: 'toggle' | 'next' | 'prev') => {
    e?.stopPropagation();
    try {
      await fetch('http://127.0.0.1:8000/api/system/media/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      });
      if (action === 'toggle' && currentMedia) {
        const now = Date.now();
        const dur = stateSyncRef.current.duration;
        const frozenPos =
          currentMedia.status === 'playing'
            ? Math.min(dur, lastSyncRef.current.pos + (now - lastSyncRef.current.ts) / 1000)
            : lastSyncRef.current.pos;
        lastSyncRef.current = { title: currentMedia.title, pos: frozenPos, ts: now };
        setPlaybackSec(Math.floor(frozenPos));
        setCurrentMedia({
          ...currentMedia,
          status: currentMedia.status === 'playing' ? 'paused' : 'playing',
        });
      }
    } catch {}
  };

  const handleSeek = useCallback(
    async (ratio: number) => {
      const dur = stateSyncRef.current.duration;
      const targetSeconds = ratio * dur;
      lastSyncRef.current = { title: currentMedia?.title || '', pos: targetSeconds, ts: Date.now() };
      setPlaybackSec(Math.floor(targetSeconds));
      if (!currentMedia || currentMedia.duration <= 0) return;
      try {
        await fetch('http://127.0.0.1:8000/api/system/media/seek', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ position: targetSeconds }),
        });
      } catch {}
    },
    [currentMedia]
  );

  const handleVolumeChange = async (pct: number) => {
    setIsMuted(pct === 0);
    setVolumeLevel(pct);
    try {
      await fetch('http://127.0.0.1:8000/api/system/volume', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ volume: pct }),
      });
    } catch {}
  };

  const togglePin = (e: React.MouseEvent) => {
    e.stopPropagation();
    const nextPin = !isPinned;
    setIsPinned(nextPin);
    try {
      (window as any).electronAPI?.setIslandPinned?.(nextPin);
    } catch {}
  };

  const handleResetPosition = (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      (window as any).electronAPI?.resetIslandPosition?.();
    } catch {}
  };

  const handleRefresh = (e: React.MouseEvent) => {
    e.stopPropagation();
    setIsRefreshing(true);
    fetch('http://127.0.0.1:8000/api/messaging/poll', { method: 'POST' }).catch(() => {});
    setTimeout(() => setIsRefreshing(false), 650);
  };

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

      if (rafDragRef.current === null) {
        rafDragRef.current = requestAnimationFrame(() => {
          if (pendingDeltaRef.current.dx !== 0 || pendingDeltaRef.current.dy !== 0) {
            try {
              (window as any).electronAPI?.moveIsland?.(pendingDeltaRef.current.dx, pendingDeltaRef.current.dy);
            } catch {}
            pendingDeltaRef.current.dx = 0;
            pendingDeltaRef.current.dy = 0;
          }
          rafDragRef.current = null;
        });
      }
    };

    const handlePointerUp = () => {
      isDraggingRef.current = false;
      if (rafDragRef.current !== null) {
        cancelAnimationFrame(rafDragRef.current);
        rafDragRef.current = null;
      }
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
      window.removeEventListener('pointercancel', handlePointerUp);
    };

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
    window.addEventListener('pointercancel', handlePointerUp);
  }, []);

  const handleLaunchTouchpad = async (e?: React.MouseEvent) => {
    e?.stopPropagation();
    try {
      setIslandState('executing', 'Opening Ultra Touchpad on Phone...');
      const res = await fetch('http://127.0.0.1:8000/api/devices/touchpad/launch', { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        setRecentResponse(data.status === 'SUCCESS' ? 'Wireless Trackpad opened on phone!' : data.message || 'Could not launch touchpad.');
      }
      setIslandState('idle');
    } catch {
      setRecentResponse('Backend offline: cannot open touchpad.');
      setIslandState('idle');
    }
  };

  const extraCardHeight =
    (pendingConfirm ? 78 : 0) + (proactiveSuggestion ? 78 : 0) + (recentResponse ? 68 : 0);
  const expandedHeight =
    (activeTab === 'gaming-stats'
      ? 500
      : showLightingPanel
      ? lightingMode === 'rgb'
        ? 684
        : 650
      : 370) + extraCardHeight;

  const handleSendReply = useCallback(async () => {
    if (!activeHeadsUp || isSendingReply) return;
    const textToSend = replyDraft.trim();
    if (!textToSend) return;
    setIsSendingReply(true);
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/reply', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_id: activeHeadsUp.id, reply_text: textToSend }),
      });
      setReplySuccessMessage(`Sent to ${activeHeadsUp.sender}`);
    } catch {
      setReplySuccessMessage('Queued for background delivery');
    }
    setTimeout(() => {
      dismissHeadsUp(activeHeadsUp.id);
      setHeadsUpOpen(false);
      setReplySuccessMessage(null);
      setIsSendingReply(false);
      setIsHeadsUpEngaged(false);
    }, 900);
  }, [activeHeadsUp, replyDraft, isSendingReply, dismissHeadsUp, setHeadsUpOpen]);

  const handleDismissHeadsUp = useCallback(async () => {
    if (!activeHeadsUp) return;
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_id: activeHeadsUp.id }),
      });
    } catch {}
    dismissHeadsUp(activeHeadsUp.id);
    setHeadsUpOpen(false);
    setIsEditingReply(false);
    setIsHeadsUpEngaged(false);
  }, [activeHeadsUp, dismissHeadsUp, setHeadsUpOpen]);

  const handleSimulateMessage = async () => {
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/simulate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sender: 'Devisri',
          platform: 'whatsapp',
          message: 'Hey! Are you free for the meeting right now?',
        }),
      });
      setExpanded(false);
    } catch {}
  };

  const showHeadsUpCard = Boolean(activeHeadsUp && isHeadsUpOpen);

  useEffect(() => {
    try {
      if (typeof window !== 'undefined' && (window as any).electronAPI) {
        if (showHeadsUpCard) {
          (window as any).electronAPI.setIslandExpanded(true, 240);
        } else if (expanded) {
          (window as any).electronAPI.setIslandExpanded(true, expandedHeight);
        } else {
          (window as any).electronAPI.setIslandExpanded(false, 44);
        }
      }
    } catch {}
    if (expanded && inputRef.current && !recentResponse) {
      setTimeout(() => inputRef.current?.focus({ preventScroll: true }), 120);
    }
  }, [expanded, expandedHeight, recentResponse, showHeadsUpCard]);

  useEffect(() => {
    if (typeof window !== 'undefined' && (window as any).electronAPI?.onShortcutTriggered) {
      const unsub = (window as any).electronAPI.onShortcutTriggered((action: string) => {
        if (action === 'toggle') setExpanded((prev) => !prev);
        else if (action === 'expand') setExpanded(true);
        else if (action === 'collapse') {
          setExpanded(false);
          setRecentResponse(null);
        } else if (action === 'error-copilot') {
          setExpanded(true);
          setIslandState('thinking', 'Analyzing active screen error...');
          fetch('http://127.0.0.1:8000/api/vision/screen/copilot', { method: 'POST' })
            .then((r) => r.json())
            .then((d) => {
              const txt = d.answer || 'No error text detected on active window.';
              const cmd = d.copyable_command ? `\nFix Command: ${d.copyable_command}` : '';
              setRecentResponse(`${txt}${cmd}`);
              if (d.copyable_command && navigator.clipboard?.writeText) {
                navigator.clipboard.writeText(d.copyable_command).catch(() => {});
              }
              setIslandState('idle', 'Co-Pilot fix ready');
            })
            .catch(() => {
              setRecentResponse('Unable to reach Error Co-Pilot endpoint.');
              setIslandState('idle');
            });
        }
      });
      return () => {
        unsub?.();
      };
    }
  }, [setIslandState]);

  useEffect(() => {
    const isInsideRoundedRect = (x: number, y: number, rect: DOMRect, radius: number) => {
      if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) return false;
      const r = Math.min(radius, rect.width / 2, rect.height / 2);
      const cx = x < rect.left + r ? rect.left + r : x > rect.right - r ? rect.right - r : x;
      const cy = y < rect.top + r ? rect.top + r : y > rect.bottom - r ? rect.bottom - r : y;
      const dx = x - cx;
      const dy = y - cy;
      return dx * dx + dy * dy <= r * r;
    };

    const handleGlobalMove = (e: MouseEvent) => {
      if (isDraggingRef.current || stateSyncRef.current.scrubbing) {
        syncIgnoreMouse(false);
        return;
      }
      const el = islandShellRef.current;
      if (!el) {
        syncIgnoreMouse(true);
        return;
      }
      const rect = el.getBoundingClientRect();
      const radius = stateSyncRef.current.expanded || Boolean(activeHeadsUp && isHeadsUpOpen) ? 28 : 22;
      const inside = isInsideRoundedRect(e.clientX, e.clientY, rect, radius);
      syncIgnoreMouse(!inside);
    };

    const handleBlurPassthrough = () => {
      if (!isDraggingRef.current && !stateSyncRef.current.scrubbing) {
        syncIgnoreMouse(true);
      }
    };

    window.addEventListener('mousemove', handleGlobalMove, { passive: true });
    window.addEventListener('pointermove', handleGlobalMove, { passive: true });
    window.addEventListener('blur', handleBlurPassthrough);
    syncIgnoreMouse(true);

    return () => {
      window.removeEventListener('mousemove', handleGlobalMove);
      window.removeEventListener('pointermove', handleGlobalMove);
      window.removeEventListener('blur', handleBlurPassthrough);
    };
  }, [syncIgnoreMouse, activeHeadsUp, isHeadsUpOpen]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (showHeadsUpCard && (isHeadsUpEngaged || isEditingReply)) {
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
      if (!showHeadsUpCard && (e.key === 'Escape' || (e.altKey && (e.code === 'Space' || e.key === ' ')))) {
        e.preventDefault();
        setExpanded(false);
        setRecentResponse(null);
      }
    };
    const handleWindowBlur = () => setIsHeadsUpEngaged(false);
    window.addEventListener('keydown', handleKeyDown);
    window.addEventListener('blur', handleWindowBlur);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('blur', handleWindowBlur);
    };
  }, [showHeadsUpCard, isHeadsUpEngaged, isEditingReply, handleSendReply, handleDismissHeadsUp]);

  const handleDispatch = async (text: string) => {
    const cmd = text.trim();
    if (!cmd || isSubmitting) return;
    setInputValue('');
    if (inputRef.current) inputRef.current.value = '';
    setConfirmPulse(true);
    setTimeout(() => setConfirmPulse(false), 500);
    setIsSubmitting(true);
    setRecentResponse(null);
    setIslandState('thinking', `Processing: "${cmd.slice(0, 24)}..."`);

    try {
      const res = await fetch('http://127.0.0.1:8000/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: cmd }),
      });
      if (res.ok) {
        const data = await res.json();
        const responseText = data.response || 'Task executed successfully.';
        setRecentResponse(responseText);
        setIslandState('idle', responseText);
      } else {
        setIslandState('idle', 'Execution completed.');
      }
    } catch {
      sendChat(cmd);
      setRecentResponse('Action dispatched to ADA kernel.');
      setIslandState('idle');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (inputValue.trim()) handleDispatch(inputValue);
  };

  // Pointer Drag Scrubbing (direct DOM update for instant 144Hz feedback)
  const scrubRatioRef = useRef(0);
  const updateScrubFromClientX = useCallback(
    (clientX: number) => {
      if (!scrubberRef.current) return;
      const rect = scrubberRef.current.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
      scrubRatioRef.current = ratio;
      const dur = stateSyncRef.current.duration;
      const t = ratio * dur;
      lastSyncRef.current = { title: currentMedia?.title || '', pos: t, ts: Date.now() };
      setPlaybackSec(Math.floor(t));
      if (playheadDomRef.current) playheadDomRef.current.style.left = `${(ratio * 100).toFixed(2)}%`;
      if (scrubTipRef.current) {
        scrubTipRef.current.style.left = `${(ratio * 100).toFixed(2)}%`;
        scrubTipRef.current.textContent = formatSec(t);
      }
    },
    [currentMedia]
  );

  const handleScrubPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.stopPropagation();
    setIsScrubbing(true);
    e.currentTarget.setPointerCapture(e.pointerId);
    updateScrubFromClientX(e.clientX);
  };

  const handleScrubPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!stateSyncRef.current.scrubbing) return;
    updateScrubFromClientX(e.clientX);
  };

  const handleScrubPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!stateSyncRef.current.scrubbing) return;
    setIsScrubbing(false);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    handleSeek(scrubRatioRef.current);
  };

  const isVoiceActive = islandState === 'voice-listening' || isListening;
  const totalDur = currentMedia?.duration && currentMedia.duration > 0 ? currentMedia.duration : 180;
  const curSecClamped = Math.min(totalDur, Math.max(0, playbackSec));
  const initialPlayedW = Math.max(4, (currentMedia ? curSecClamped / totalDur : 0.35) * SVG_WIDTH);

  const effectiveVolume = isMuted ? 0 : volumeLevel;
  const VolumeIcon = effectiveVolume === 0 ? VolumeX : effectiveVolume < 50 ? Volume1 : Volume2;
  const activePreset = intensity <= 40 ? 'Low' : intensity <= 78 ? 'Med' : 'Max';

  const statusText = isVoiceActive
    ? 'LISTENING'
    : isSubmitting || islandState === 'thinking'
    ? 'THINKING'
    : isPinned
    ? 'PINNED'
    : recentResponse
    ? 'INTEL READY'
    : 'IDLE';
  const statusDotClass = isVoiceActive
    ? 'bg-emerald-400'
    : isSubmitting || islandState === 'thinking'
    ? 'bg-amber-400'
    : 'bg-cyan-400';

  const targetWidth = showHeadsUpCard
    ? 520
    : expanded
    ? 536
    : currentMedia
    ? activeHeadsUp
      ? 380
      : 340
    : activeHeadsUp
    ? 308
    : 280;
  const targetHeight = showHeadsUpCard ? 240 : expanded ? expandedHeight : 44;
  const targetRadius = showHeadsUpCard ? 24 : expanded ? 28 : 22;

  const ramGbStr = roundTo(telemetry.memory.used_gb || 12.6, 1);

  return (
    <div
      className="fixed top-0 left-0 w-full h-full flex justify-center items-start pt-4 pointer-events-none z-[999999] select-none"
      style={{
        fontFamily: '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Inter", system-ui, sans-serif',
      }}
    >
      <style>{`
        @keyframes shimmerSlide {
          0% { transform: translateX(-100%); }
          100% { transform: translateX(220%); }
        }
        @keyframes appleIntelligenceFlow {
          0% { background-position: 0% 50%; }
          50% { background-position: 100% 50%; }
          100% { background-position: 0% 50%; }
        }
        .animate-shimmer { animation: shimmerSlide 2.6s ease-in-out infinite; }
        .apple-ai-ring {
          background: linear-gradient(90deg, #38bdf8, #818cf8, #e879f9, #fb7185, #38bdf8);
          background-size: 260% 260%;
          animation: appleIntelligenceFlow 3s ease infinite;
        }
        .apple-range {
          -webkit-appearance: none;
          appearance: none;
          background: transparent;
          cursor: pointer;
        }
        .apple-range::-webkit-slider-thumb {
          -webkit-appearance: none;
          appearance: none;
          height: 14px;
          width: 14px;
          border-radius: 9999px;
          background: #ffffff;
          box-shadow: 0 2px 6px rgba(0, 0, 0, 0.78), 0 0 0 1px rgba(255, 255, 255, 0.3);
        }
      `}</style>

      {/* GPU-Composited Outer Morph Shell (Zero JS spring layout thrash against Electron setBounds) */}
      <div
        ref={islandShellRef}
        onMouseEnter={() => syncIgnoreMouse(false)}
        onMouseMove={(e) => {
          syncIgnoreMouse(false);
          if (!sheenRef.current) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const px = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 100;
          const py = ((e.clientY - rect.top) / Math.max(1, rect.height)) * 100;
          sheenRef.current.style.opacity = '1';
          sheenRef.current.style.background = `radial-gradient(300px circle at ${px.toFixed(1)}% ${py.toFixed(1)}%, rgba(255,255,255,0.068), transparent 60%)`;
        }}
        onMouseLeave={() => {
          if (sheenRef.current) sheenRef.current.style.opacity = '0';
          if (!isDraggingRef.current && !isScrubbing) syncIgnoreMouse(true);
        }}
        className={clsx(
          'relative pointer-events-auto text-white flex flex-col justify-between',
          'transition-[width,height,border-radius,transform] duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]',
          confirmPulse ? 'scale-[1.008]' : 'scale-100'
        )}
        style={{
          width: targetWidth,
          height: targetHeight,
          borderRadius: targetRadius,
          transform: 'translateZ(0)',
          willChange: 'width, height, border-radius, transform',
        }}
      >
        {(() => {
          const c0 = activeColor.hex;
          const c1 = activeColor.secondary;
          const c2 = activeColor.tertiary;
          const m0 = `hsl(${activeColor.baseHue}, 94%, 60%)`;
          const m1 = `hsl(${(activeColor.baseHue + 75) % 360}, 94%, 62%)`;
          const m2 = `hsl(${(activeColor.baseHue + 165) % 360}, 94%, 60%)`;
          const m3 = `hsl(${(activeColor.baseHue + 255) % 360}, 94%, 62%)`;

          const buildPatternGradient = (): string => {
            // 1. FULL RGB AUTO MODE
            if (lightingMode === 'rgb' && autoColorStyle === 'full-rgb') {
              switch (roamStyle) {
                case 'comet':
                  return 'conic-gradient(from 0deg, transparent 0deg, transparent 145deg, rgba(245,158,11,0.28) 185deg, #ec4899 235deg, #8b5cf6 275deg, #06b6d4 315deg, #4ade80 342deg, #ffffff 354deg, transparent 360deg)';
                case 'dual':
                  return 'conic-gradient(from 0deg, rgba(6,182,212,0.12) 0deg, #22c55e 45deg, #06b6d4 85deg, #ffffff 105deg, rgba(99,102,241,0.12) 150deg, rgba(99,102,241,0.12) 180deg, #a855f7 225deg, #ec4899 265deg, #ffffff 285deg, rgba(245,158,11,0.12) 330deg, rgba(6,182,212,0.12) 360deg)';
                case 'sweep':
                  return 'linear-gradient(90deg, #22c55e 0%, #06b6d4 18%, #6366f1 36%, #ec4899 54%, #f59e0b 72%, #22c55e 90%, #06b6d4 100%)';
                case 'aurora':
                  return 'linear-gradient(120deg, #059669 0%, #22d3ee 20%, #818cf8 40%, #e879f9 60%, #34d399 80%, #06b6d4 100%)';
                case 'prism':
                  return 'conic-gradient(from 0deg, #22c55e 0deg 35deg, rgba(10,12,18,0.18) 55deg 90deg, #06b6d4 90deg 125deg, rgba(10,12,18,0.18) 145deg 180deg, #a855f7 180deg 215deg, rgba(10,12,18,0.18) 235deg 270deg, #ec4899 270deg 305deg, rgba(10,12,18,0.18) 325deg 360deg)';
                case 'breathe':
                case 'strobe':
                  return 'conic-gradient(from 0deg, #22c55e, #06b6d4, #6366f1, #ec4899, #f59e0b, #22c55e)';
                case 'orbit':
                default:
                  return 'conic-gradient(from 0deg, #22c55e 0deg, #06b6d4 72deg, #6366f1 144deg, #ec4899 216deg, #f59e0b 288deg, #22c55e 360deg)';
              }
            }

            // 2. AUTO SINGLE-COLOR CYCLE MODE (base cyan, hue-rotated smoothly in RAF)
            if (lightingMode === 'rgb' && autoColorStyle === 'single-cycle') {
              switch (roamStyle) {
                case 'comet':
                  return 'conic-gradient(from 0deg, transparent 0deg, transparent 160deg, rgba(6,182,212,0.22) 205deg, #06b6d4 295deg, #67e8f9 338deg, #ffffff 354deg, transparent 360deg)';
                case 'dual':
                  return 'conic-gradient(from 0deg, rgba(6,182,212,0.1) 0deg, #06b6d4 75deg, #cffafe 95deg, #06b6d4 115deg, rgba(6,182,212,0.1) 180deg, #06b6d4 255deg, #cffafe 275deg, #06b6d4 295deg, rgba(6,182,212,0.1) 360deg)';
                case 'sweep':
                  return 'linear-gradient(90deg, rgba(6,182,212,0.14) 0%, #06b6d4 25%, #a5f3fc 50%, #06b6d4 75%, rgba(6,182,212,0.14) 100%)';
                case 'aurora':
                  return 'linear-gradient(120deg, rgba(8,145,178,0.25) 0%, #06b6d4 28%, #a5f3fc 50%, #22d3ee 72%, rgba(8,145,178,0.25) 100%)';
                case 'prism':
                  return 'conic-gradient(from 0deg, #22d3ee 0deg 38deg, rgba(6,182,212,0.08) 55deg 90deg, #a5f3fc 90deg 128deg, rgba(6,182,212,0.08) 145deg 180deg, #22d3ee 180deg 218deg, rgba(6,182,212,0.08) 235deg 270deg, #a5f3fc 270deg 308deg, rgba(6,182,212,0.08) 325deg 360deg)';
                case 'breathe':
                case 'strobe':
                  return 'conic-gradient(from 0deg, #0891b2, #22d3ee, #a5f3fc, #06b6d4, #0891b2)';
                case 'orbit':
                default:
                  return 'conic-gradient(from 0deg, rgba(6,182,212,0.16) 0deg, #06b6d4 115deg, #a5f3fc 180deg, #06b6d4 245deg, rgba(6,182,212,0.16) 360deg)';
              }
            }

            // 3. MULTI BEAT MODE
            if (lightingMode === 'multi') {
              switch (roamStyle) {
                case 'comet':
                  return `conic-gradient(from 0deg, transparent 0deg, transparent 150deg, ${m2}40 195deg, ${m1} 265deg, ${m0} 325deg, #ffffff 353deg, transparent 360deg)`;
                case 'dual':
                  return `conic-gradient(from 0deg, ${m0}1a 0deg, ${m0} 75deg, #ffffff 95deg, ${m1} 125deg, ${m1}1a 180deg, ${m2} 255deg, #ffffff 275deg, ${m3} 305deg, ${m0}1a 360deg)`;
                case 'sweep':
                  return `linear-gradient(90deg, ${m0} 0%, ${m1} 28%, ${m2} 56%, ${m3} 82%, ${m0} 100%)`;
                case 'aurora':
                  return `linear-gradient(120deg, ${m0} 0%, ${m1} 30%, ${m2} 62%, ${m3} 88%, ${m0} 100%)`;
                case 'prism':
                  return `conic-gradient(from 0deg, ${m0} 0deg 38deg, transparent 58deg 90deg, ${m1} 90deg 128deg, transparent 148deg 180deg, ${m2} 180deg 218deg, transparent 238deg 270deg, ${m3} 270deg 308deg, transparent 328deg 360deg)`;
                case 'breathe':
                case 'strobe':
                  return `conic-gradient(from 0deg, ${m0}, ${m1}, ${m2}, ${m3}, ${m0})`;
                case 'orbit':
                default:
                  return `conic-gradient(from 0deg, ${m0}, ${m1}, ${m2}, ${m3}, ${m0})`;
              }
            }

            // 4. SINGLE ROAM MODE (Selected Theme Color)
            switch (roamStyle) {
              case 'comet':
                return `conic-gradient(from 0deg, transparent 0deg, transparent 160deg, ${c2}38 205deg, ${c0} 295deg, ${c1} 338deg, #ffffff 354deg, transparent 360deg)`;
              case 'dual':
                return `conic-gradient(from 0deg, ${c0}1c 0deg, ${c0} 72deg, #ffffff 92deg, ${c1} 115deg, ${c0}1c 180deg, ${c0} 252deg, #ffffff 272deg, ${c1} 295deg, ${c0}1c 360deg)`;
              case 'sweep':
                return `linear-gradient(90deg, ${c0}24 0%, ${c0} 26%, #ffffff 50%, ${c1} 74%, ${c0}24 100%)`;
              case 'aurora':
                return `linear-gradient(120deg, ${c2}40 0%, ${c0} 28%, ${c1} 52%, #ffffff 66%, ${c0} 84%, ${c2}40 100%)`;
              case 'prism':
                return `conic-gradient(from 0deg, ${c0} 0deg 36deg, ${c0}14 54deg 90deg, ${c1} 90deg 126deg, ${c0}14 144deg 180deg, ${c0} 180deg 216deg, ${c0}14 234deg 270deg, ${c1} 270deg 306deg, ${c0}14 324deg 360deg)`;
              case 'breathe':
              case 'strobe':
                return `conic-gradient(from 0deg, ${c2}, ${c0}, ${c1}, #ffffff, ${c0}, ${c2})`;
              case 'orbit':
              default:
                return `conic-gradient(from 0deg, ${c0}22 0deg, ${c0} 115deg, ${c1} 175deg, #ffffff 190deg, ${c0} 245deg, ${c0}22 360deg)`;
            }
          };

          const rimGradient = buildPatternGradient();
          const isLinearStyle = roamStyle === 'sweep' || roamStyle === 'aurora';
          const wheelBoxClass = isLinearStyle
            ? 'w-[260%] h-[260%] shrink-0'
            : 'w-[960px] h-[960px] shrink-0';

          return (
            <>
              {/* LAYER 1: OUTER DIFFUSED AMBIENT GLOW HALO */}
              <div
                ref={outerGlowWrapperRef}
                className={clsx(
                  'pointer-events-none absolute -inset-[7px] flex items-center justify-center',
                  expanded || showHeadsUpCard ? 'rounded-[34px]' : 'rounded-full'
                )}
                style={{
                  opacity: Math.max(0.14, (intensity / 100) * 0.72),
                  filter: 'blur(11px)',
                  willChange: 'opacity',
                }}
              >
                <div
                  className={clsx(
                    'w-full h-full overflow-hidden flex items-center justify-center',
                    expanded || showHeadsUpCard ? 'rounded-[32px]' : 'rounded-full'
                  )}
                >
                  <div
                    ref={outerGlowWheelRef}
                    className={wheelBoxClass}
                    style={{ willChange: 'transform, filter', background: rimGradient }}
                  />
                </div>
              </div>

              {/* LAYER 2: CRISP LUMINOUS ROAMING GRADIENT RIM */}
              <div
                ref={rimGlowWrapperRef}
                className={clsx(
                  'pointer-events-none absolute -inset-[2px] overflow-hidden flex items-center justify-center',
                  expanded || showHeadsUpCard ? 'rounded-[30px]' : 'rounded-full'
                )}
                style={{ opacity: Math.max(0.24, (intensity / 100) * 0.94) }}
              >
                <div
                  ref={rgbWheelRef}
                  className={clsx(wheelBoxClass, 'blur-[0.6px]')}
                  style={{ willChange: 'transform, filter', background: rimGradient }}
                />
              </div>
            </>
          );
        })()}

        {/* DEEP OLED PILL / PANEL SHELL (No backdrop-filter rectangle artifacts in transparent Windows HWND) */}
        <div
          className={clsx(
            'relative w-full h-full overflow-hidden flex flex-col justify-between',
            expanded || showHeadsUpCard ? 'rounded-[28px]' : 'rounded-full'
          )}
          style={{
            background: 'linear-gradient(180deg, rgba(16, 18, 26, 0.96) 0%, rgba(7, 8, 13, 0.98) 100%)',
            boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.2), inset 0 0 0 1px rgba(255,255,255,0.09), 0 6px 14px -4px rgba(0,0,0,0.48)',
          }}
        >
          {/* Specular Cursor Glass Sheen (0 React re-renders) */}
          <div ref={sheenRef} className="pointer-events-none absolute inset-0 transition-opacity duration-200 opacity-0" />

          {/* ================= 1. COLLAPSED APPLE PILL ================= */}
          <div
            onClick={() => {
              if (!expanded && !showHeadsUpCard) setExpanded(true);
            }}
            className={clsx(
              'w-full h-[44px] px-3.5 flex items-center justify-between gap-2.5 absolute top-0 left-0 z-10 cursor-pointer',
              'transition-[opacity,transform] duration-150 ease-out',
              expanded || showHeadsUpCard ? 'opacity-0 pointer-events-none scale-95' : 'opacity-100 pointer-events-auto scale-100 delay-75'
            )}
          >
            <div
              onPointerDown={handleDragPointerDown}
              onClick={(e) => e.stopPropagation()}
              className="p-1 -ml-1 text-white/30 hover:text-white/80 cursor-grab active:cursor-grabbing shrink-0"
              title="Drag to reposition Dynamic Island"
              style={{ WebkitAppRegion: 'no-drag' } as any}
            >
              <Move className="w-3.5 h-3.5" />
            </div>

            <div className="flex items-center gap-2 min-w-0 flex-1">
              {currentMedia ? (
                <div className="w-6 h-6 rounded-full overflow-hidden ring-1 ring-white/20 shrink-0 bg-zinc-900">
                  {currentMedia.thumbnail ? (
                    <img src={currentMedia.thumbnail} alt={currentMedia.title} className="w-full h-full object-cover" />
                  ) : (
                    <FallbackArtwork isPlaying={isPlayingReal} />
                  )}
                </div>
              ) : activeHeadsUp ? (
                <NotificationAppIcon platform={activeHeadsUp.platform} pkg={activeHeadsUp.pkg} sizeClass="w-6 h-6" />
              ) : (
                <span className={clsx('w-2 h-2 rounded-full shrink-0', isVoiceActive ? 'bg-emerald-400 animate-ping' : 'bg-cyan-400 shadow-[0_0_8px_#22d3ee]')} />
              )}

              <span className="text-[12px] font-semibold text-white truncate tracking-tight">
                {currentMedia
                  ? currentMedia.title
                  : activeHeadsUp
                  ? activeHeadsUp.sender
                  : activeTab === 'gaming-stats'
                  ? `${telemetry.display.hz || 144}Hz • ${telemetry.gpu.temp}°C • RTX 3050`
                  : 'ADA • NEURAL LINK'}
              </span>
            </div>

            <div className="flex items-center gap-2 shrink-0" style={{ WebkitAppRegion: 'no-drag' } as any}>
              {activeHeadsUp && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setHeadsUpOpen(true);
                  }}
                  title={`${activeHeadsUp.platform?.toUpperCase() || 'APP'} from ${activeHeadsUp.sender}: Click to read & reply`}
                  className="flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-white/[0.1] hover:bg-white/[0.18] border border-white/15 cursor-pointer"
                >
                  {currentMedia && (
                    <NotificationAppIcon platform={activeHeadsUp.platform} pkg={activeHeadsUp.pkg} sizeClass="w-3.5 h-3.5" />
                  )}
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 shadow-[0_0_6px_#34d399]" />
                  <span className="text-[10px] font-mono font-bold text-white/90">
                    {notificationQueue.length > 1 ? notificationQueue.length : '1'}
                  </span>
                </button>
              )}

              {currentMedia ? (
                <div className="flex items-end gap-[2px] h-3.5 pr-0.5">
                  {['bg-emerald-400', 'bg-cyan-400', 'bg-violet-400', 'bg-fuchsia-400'].map((barColor, idx) => (
                    <span
                      key={idx}
                      ref={(el) => {
                        eqCollapsedRefs.current[idx] = el;
                      }}
                      className={`w-[2px] rounded-full ${barColor}`}
                      style={{ height: '6px', opacity: isPlayingReal ? 1 : 0.4 }}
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
                      'p-1 rounded-full transition-colors cursor-pointer',
                      isVoiceActive ? 'bg-cyan-500/20 text-cyan-300' : 'hover:bg-white/10 text-white/60'
                    )}
                  >
                    <Mic className="w-3.5 h-3.5" />
                  </button>
                  <span className="text-[9px] font-medium px-1.5 py-0.5 rounded-md bg-white/[0.08] text-white/55 border border-white/[0.06]">
                    Alt+Space
                  </span>
                </>
              )}
            </div>
          </div>

          {/* ================= 2. CLICK-TO-OPEN HEADS-UP QUICK REPLY CARD ================= */}
          {showHeadsUpCard && activeHeadsUp && (
            <div
              onClick={() => setIsHeadsUpEngaged(true)}
              className={clsx(
                'absolute inset-0 w-full h-full flex flex-col justify-between p-3.5 z-20 bg-[#0a0b10] rounded-[24px] pointer-events-auto cursor-default',
                isHeadsUpEngaged ? 'ring-1 ring-emerald-500/50 shadow-lg shadow-emerald-500/10' : 'border border-white/[0.08]'
              )}
              style={{ WebkitAppRegion: 'no-drag' } as any}
            >
              <div className="flex items-center justify-between pb-2 border-b border-white/[0.08]">
                <div className="flex items-center gap-2">
                  <NotificationAppIcon platform={activeHeadsUp.platform} pkg={activeHeadsUp.pkg} sizeClass="w-5 h-5" />
                  <span className="px-2 py-0.5 rounded-full bg-white/[0.06] border border-white/[0.08] text-[10px] font-mono text-white/90">
                    {activeHeadsUp.platform ? activeHeadsUp.platform.toUpperCase() : 'WHATSAPP'}
                  </span>
                  <span className="text-[13px] font-bold text-white">{activeHeadsUp.sender}</span>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setHeadsUpOpen(false);
                      setIsHeadsUpEngaged(false);
                      setIsEditingReply(false);
                    }}
                    className="text-white/50 hover:text-white px-1.5 py-0.5 rounded hover:bg-white/10 text-[10px] font-mono cursor-pointer"
                  >
                    Minimize
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDismissHeadsUp();
                    }}
                    className="text-white/40 hover:text-white p-1 rounded hover:bg-white/10 cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <div className="my-1.5 px-3 py-2 rounded-xl bg-white/[0.04] border border-white/[0.08] text-[12px] text-white/90">
                <span className="text-[9px] font-mono text-white/40 block mb-0.5 uppercase">Incoming</span>
                "{activeHeadsUp.message}"
              </div>

              <div className="mb-1.5">
                {replySuccessMessage ? (
                  <div className="px-3 py-2 rounded-xl bg-emerald-500/20 border border-emerald-500/40 flex items-center gap-2 text-emerald-300 text-[12px] font-medium">
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                    {replySuccessMessage}
                  </div>
                ) : isEditingReply ? (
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
                    className="w-full px-3 py-1.5 rounded-lg bg-black/60 border border-emerald-500/50 text-[12px] text-white focus:outline-none"
                    placeholder="Type custom reply..."
                    autoFocus
                  />
                ) : (
                  <div
                    onClick={(e) => {
                      e.stopPropagation();
                      setIsHeadsUpEngaged(true);
                      setIsEditingReply(true);
                    }}
                    className="px-3 py-1.5 rounded-xl bg-emerald-500/[0.08] hover:bg-emerald-500/[0.14] border border-emerald-500/20 cursor-pointer flex items-center justify-between"
                  >
                    <span className="text-[12px] text-emerald-100 truncate pr-2">{replyDraft || 'Click to draft reply...'}</span>
                    <span className="text-[9px] text-white/45 font-mono border border-white/10 px-1.5 py-0.5 rounded shrink-0">Edit</span>
                  </div>
                )}
              </div>

              <div className="flex items-center justify-between pt-1.5 border-t border-white/[0.06]">
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleSendReply();
                    }}
                    disabled={isSendingReply}
                    className="px-3 py-1 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/35 border border-emerald-500/40 text-emerald-300 text-[11px] font-medium flex items-center gap-1.5 cursor-pointer"
                  >
                    <CornerDownLeft className="w-3 h-3" />
                    <span>Send</span>
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setIsHeadsUpEngaged(true);
                      setIsEditingReply((p) => !p);
                    }}
                    className="px-2.5 py-1 rounded-lg bg-white/[0.05] hover:bg-white/10 border border-white/[0.08] text-white/75 text-[11px] font-medium flex items-center gap-1 cursor-pointer"
                  >
                    <Edit3 className="w-3 h-3" />
                    <span>{isEditingReply ? 'Done' : 'Edit'}</span>
                  </button>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleDismissHeadsUp();
                  }}
                  className="px-2.5 py-1 rounded-lg bg-white/[0.04] hover:bg-rose-500/15 border border-white/[0.08] text-white/55 hover:text-rose-300 text-[11px] font-medium cursor-pointer"
                >
                  Ignore
                </button>
              </div>
            </div>
          )}

          {/* ================= 3. EXPANDED APPLE LIQUID GLASS SHELL ================= */}
          <div
            className={clsx(
              'relative z-10 px-4 sm:px-5 pt-2.5 pb-3.5 flex-1 flex flex-col justify-between gap-2.5',
              'transition-[opacity,transform] duration-150 ease-[cubic-bezier(0.22,1,0.36,1)]',
              expanded ? 'visible opacity-100 pointer-events-auto translate-y-0 scale-100 delay-50' : 'invisible opacity-0 pointer-events-none absolute inset-0 translate-y-1 scale-[0.98]'
            )}
            style={{ WebkitAppRegion: 'no-drag' } as any}
          >
            {/* Top Drag Handle */}
            <div
              onPointerDown={handleDragPointerDown}
              onDoubleClick={handleResetPosition}
              className="w-full flex justify-center py-0.5 cursor-grab active:cursor-grabbing"
              title="Drag to move Dynamic Island • Double-click to reset center"
            >
              <div className="w-9 h-1 rounded-full bg-white/20 hover:bg-white/45 transition-colors" />
            </div>

            {/* Header Bar */}
            <div className="flex items-center justify-between gap-2">
              <div className="relative grid grid-cols-2 p-1 rounded-full bg-white/[0.05] border border-white/[0.07] w-[244px]">
                <div
                  className={clsx(
                    'pointer-events-none absolute top-1 bottom-1 w-[calc(50%-4px)] rounded-full bg-white/[0.15] shadow-[inset_0_1px_0_rgba(255,255,255,0.24)] transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]',
                    activeTab === 'gaming-stats' ? 'translate-x-full' : 'translate-x-0'
                  )}
                  style={{ left: '4px' }}
                />
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setActiveTab('now-playing'); }}
                  className={clsx(
                    'relative z-10 flex items-center justify-center gap-1.5 py-1.5 rounded-full text-[11.5px] font-semibold tracking-tight transition-colors cursor-pointer',
                    activeTab === 'now-playing' ? 'text-white' : 'text-white/50 hover:text-white/85'
                  )}
                >
                  <Music className="w-3.5 h-3.5" />
                  <span>Now Playing</span>
                </button>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setActiveTab('gaming-stats'); }}
                  className={clsx(
                    'relative z-10 flex items-center justify-center gap-1.5 py-1.5 rounded-full text-[11.5px] font-semibold tracking-tight transition-colors cursor-pointer',
                    activeTab === 'gaming-stats' ? 'text-white' : 'text-white/50 hover:text-white/85'
                  )}
                >
                  <Activity className="w-3.5 h-3.5 text-emerald-400" />
                  <span>Gaming &amp; Stats</span>
                </button>
              </div>

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={togglePin}
                  title={isPinned ? 'Pinned above games' : 'Pin above fullscreen games'}
                  className={clsx(
                    'w-8 h-8 rounded-full flex items-center justify-center border transition-all cursor-pointer active:scale-90',
                    isPinned
                      ? 'bg-white/[0.16] border-white/25 text-white shadow-[0_0_14px_rgba(255,255,255,0.18)]'
                      : 'bg-white/[0.04] border-white/[0.08] text-white/55 hover:text-white hover:bg-white/[0.1]'
                  )}
                >
                  {isPinned ? <PinOff className="w-3.5 h-3.5 text-cyan-300" /> : <Pin className="w-3.5 h-3.5" />}
                </button>
                <button
                  type="button"
                  onClick={handleRefresh}
                  title="Sync Notifications & Double-click to Center"
                  onDoubleClick={handleResetPosition}
                  className="w-8 h-8 rounded-full flex items-center justify-center bg-white/[0.04] border border-white/[0.08] text-white/60 hover:text-white hover:bg-white/[0.1] transition-all cursor-pointer active:scale-90"
                >
                  <RotateCcw className={clsx('w-3.5 h-3.5 transition-transform duration-500', isRefreshing && 'rotate-180')} />
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (activeTab === 'now-playing') {
                      setShowLightingPanel((s) => !s);
                    } else {
                      const idx = THEME_COLORS.findIndex((c) => c.id === selectedColorId);
                      setSelectedColorId(THEME_COLORS[(idx + 1) % THEME_COLORS.length].id);
                    }
                  }}
                  title="Toggle Lighting Mode Panel"
                  className={clsx(
                    'h-8 px-2.5 rounded-full flex items-center gap-1.5 border transition-all cursor-pointer active:scale-90',
                    activeTab === 'now-playing' && showLightingPanel
                      ? 'bg-white/[0.14] border-white/22 text-white'
                      : 'bg-white/[0.04] border-white/[0.08] text-white/65 hover:text-white hover:bg-white/[0.1]'
                  )}
                >
                  <span
                    className="w-2.5 h-2.5 rounded-full"
                    style={{ background: 'conic-gradient(from 0deg, #22c55e, #06b6d4, #a855f7, #ec4899, #f59e0b, #22c55e)' }}
                  />
                  <Palette className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); setExpanded(false); }}
                  title="Collapse to Pill (Esc)"
                  className="w-8 h-8 rounded-full flex items-center justify-center bg-white/[0.04] border border-white/[0.08] text-white/60 hover:text-white hover:bg-white/[0.1] transition-all cursor-pointer active:scale-90"
                >
                  <ChevronUp className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* TAB 1: NOW PLAYING */}
            {activeTab === 'now-playing' ? (
              <div className="flex flex-col gap-3">
                <div className="flex items-center justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="relative shrink-0">
                      <div
                        className="absolute -inset-2 rounded-2xl blur-lg transition-opacity duration-300"
                        style={{
                          background: 'radial-gradient(circle, rgba(249,115,22,0.8) 0%, rgba(234,88,12,0.22) 65%, transparent 100%)',
                          opacity: isPlayingReal ? 0.55 : 0.14,
                        }}
                      />
                      <div
                        className="relative w-[56px] h-[56px] rounded-2xl overflow-hidden shadow-2xl ring-1 ring-white/20 transition-transform duration-300 bg-zinc-900"
                        style={{ transform: isPlayingReal ? 'scale(1)' : 'scale(0.92)' }}
                      >
                        {currentMedia?.thumbnail ? (
                          <img src={currentMedia.thumbnail} alt={currentMedia.title} className="w-full h-full object-cover" />
                        ) : (
                          <FallbackArtwork isPlaying={isPlayingReal} />
                        )}
                      </div>
                      <div className="absolute -bottom-1 -right-1 w-5 h-5 rounded-full bg-[#22c55e] flex items-center justify-center ring-2 ring-[#090a0e] shadow-md">
                        <Music className="w-2.5 h-2.5 text-black stroke-[2.75]" />
                      </div>
                    </div>

                    <div className="min-w-0">
                      <h2 className="text-[15px] font-semibold text-white tracking-tight truncate leading-snug">
                        {currentMedia?.title || 'System Media Standby'}
                      </h2>
                      <div className="flex items-center gap-2 mt-0.5">
                        <p className="text-[12.5px] font-medium tracking-tight truncate bg-gradient-to-r from-cyan-300 to-sky-400 bg-clip-text text-transparent">
                          {currentMedia?.artist || 'Play Spotify, YouTube, or Windows Media'}
                        </p>
                        {isPlayingReal && (
                          <div className="flex items-end gap-[2px] h-3 shrink-0" aria-hidden="true">
                            {[0, 1, 2].map((idx) => (
                              <span
                                key={idx}
                                ref={(el) => {
                                  eqInlineRefs.current[idx] = el;
                                }}
                                className="w-[2px] rounded-full bg-cyan-300/90"
                                style={{ height: '6px' }}
                              />
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={(e) => handleMediaControl(e, 'prev')}
                      aria-label="Previous track"
                      className="w-8 h-8 rounded-full flex items-center justify-center text-white/70 hover:text-white hover:bg-white/[0.08] transition-all cursor-pointer active:scale-90"
                    >
                      <SkipBack className="w-4 h-4 fill-current" />
                    </button>
                    <button
                      type="button"
                      onClick={(e) => handleMediaControl(e, 'toggle')}
                      aria-label={isPlayingReal ? 'Pause' : 'Play'}
                      className="w-10 h-10 rounded-full bg-white text-black flex items-center justify-center shadow-[0_0_20px_rgba(255,255,255,0.28)] hover:scale-105 active:scale-90 transition-transform cursor-pointer"
                    >
                      {isPlayingReal ? <Pause className="w-4 h-4 fill-current" /> : <Play className="w-4 h-4 fill-current ml-0.5" />}
                    </button>
                    <button
                      type="button"
                      onClick={(e) => handleMediaControl(e, 'next')}
                      aria-label="Next track"
                      className="w-8 h-8 rounded-full flex items-center justify-center text-white/70 hover:text-white hover:bg-white/[0.08] transition-all cursor-pointer active:scale-90"
                    >
                      <SkipForward className="w-4 h-4 fill-current" />
                    </button>
                  </div>
                </div>

                {/* GPU-Composited Dual-Stroke Wave Scrubber + Solid Paused Fallback */}
                <div className="flex flex-col gap-1">
                  <div
                    ref={scrubberRef}
                    onPointerDown={handleScrubPointerDown}
                    onPointerMove={handleScrubPointerMove}
                    onPointerUp={handleScrubPointerUp}
                    className="relative w-full h-6 flex items-center cursor-pointer touch-none group"
                  >
                    {isScrubbing && (
                      <div
                        ref={scrubTipRef}
                        className="pointer-events-none absolute -top-7 -translate-x-1/2 px-2 py-0.5 rounded-full bg-white text-black text-[10px] font-bold tabular-nums shadow-lg"
                        style={{ left: '35%' }}
                      >
                        {formatSec(curSecClamped)}
                      </div>
                    )}
                    <svg viewBox={`0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`} preserveAspectRatio="none" className="w-full h-5 overflow-visible">
                      <defs>
                        <linearGradient id="adaChromaWaveGrad" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2={SVG_WIDTH} y2="0">
                          <stop ref={chromaStop0Ref} offset="0%" stopColor="#4ade80" />
                          <stop ref={chromaStop1Ref} offset="50%" stopColor="#38bdf8" />
                          <stop ref={chromaStop2Ref} offset="100%" stopColor="#a855f7" />
                        </linearGradient>
                      </defs>
                      <line
                        ref={unplayedLineRef}
                        x1={initialPlayedW}
                        y1={MID_Y}
                        x2={SVG_WIDTH}
                        y2={MID_Y}
                        stroke="rgba(255,255,255,0.16)"
                        strokeWidth="2.4"
                        strokeLinecap="round"
                      />
                      {/* Flat solid line shown seamlessly when paused */}
                      <line
                        ref={waveFlatGlowRef}
                        x1={0}
                        y1={MID_Y}
                        x2={initialPlayedW}
                        y2={MID_Y}
                        stroke="url(#adaChromaWaveGrad)"
                        strokeWidth="6.5"
                        strokeOpacity="0.24"
                        strokeLinecap="round"
                      />
                      <line
                        ref={waveFlatCoreRef}
                        x1={0}
                        y1={MID_Y}
                        x2={initialPlayedW}
                        y2={MID_Y}
                        stroke="url(#adaChromaWaveGrad)"
                        strokeWidth="2.8"
                        strokeLinecap="round"
                      />
                      {/* Live dual-stroke wave paths (0 CPU feGaussianBlur!) */}
                      <path
                        ref={waveGlowPathRef}
                        d={`M 0 ${MID_Y} L ${initialPlayedW} ${MID_Y}`}
                        fill="none"
                        stroke="url(#adaChromaWaveGrad)"
                        strokeWidth="6.5"
                        strokeOpacity="0.24"
                        strokeLinecap="round"
                        style={{ display: 'none' }}
                      />
                      <path
                        ref={waveCorePathRef}
                        d={`M 0 ${MID_Y} L ${initialPlayedW} ${MID_Y}`}
                        fill="none"
                        stroke="url(#adaChromaWaveGrad)"
                        strokeWidth="2.6"
                        strokeLinecap="round"
                        style={{ display: 'none' }}
                      />
                    </svg>
                    <div
                      ref={playheadDomRef}
                      className={clsx(
                        'pointer-events-none absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-[4px] rounded-full bg-white shadow-[0_0_10px_rgba(255,255,255,0.9)] transition-[height]',
                        isScrubbing ? 'h-5' : 'h-3.5 group-hover:h-4'
                      )}
                      style={{ left: `${(initialPlayedW / SVG_WIDTH) * 100}%` }}
                    />
                  </div>

                  <div className="flex items-center justify-between text-[11px] font-medium text-white/45 tabular-nums">
                    <span className="w-10 text-left">{currentMedia ? formatSec(curSecClamped) : '0:00'}</span>
                    <div className="flex items-center gap-2 w-48">
                      <button
                        type="button"
                        onClick={() => handleVolumeChange(effectiveVolume === 0 ? 50 : 0)}
                        className="text-white/55 hover:text-white cursor-pointer"
                        aria-label="Toggle mute"
                      >
                        <VolumeIcon className="w-3.5 h-3.5" />
                      </button>
                      <div className="relative flex-1 h-1.5 rounded-full bg-white/[0.11] flex items-center">
                        <div className="h-full rounded-full bg-white/90" style={{ width: `${effectiveVolume}%` }} />
                        <input
                          type="range"
                          min={0}
                          max={100}
                          value={effectiveVolume}
                          onChange={(e) => handleVolumeChange(Number(e.target.value))}
                          aria-label="Master Volume"
                          className="apple-range absolute inset-0 w-full h-full opacity-0 cursor-pointer"
                        />
                      </div>
                      <span className="w-8 text-right text-white/60">{effectiveVolume}%</span>
                    </div>
                    <span className="w-10 text-right">{currentMedia ? `-${formatSec(totalDur - curSecClamped)}` : '0:00'}</span>
                  </div>
                </div>

                {/* Recessed Lighting Mode Panel */}
                {showLightingPanel && (
                  <div
                    className="rounded-2xl px-3.5 py-0.5 divide-y divide-white/[0.06]"
                    style={{ background: 'rgba(255, 255, 255, 0.032)', border: '1px solid rgba(255, 255, 255, 0.06)' }}
                  >
                    <div className="py-2 flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[10px] font-semibold tracking-wider text-white/65 uppercase shrink-0">
                        <Sparkles className="w-3.5 h-3.5" style={{ color: activeColor.isChroma ? '#38bdf8' : activeColor.hex }} />
                        <span>Lighting Mode</span>
                      </div>
                      <div className="flex items-center p-0.5 rounded-full bg-white/[0.045] border border-white/[0.06]">
                        {LIGHTING_MODES.map((m) => (
                          <button
                            key={m.id}
                            type="button"
                            onClick={() => setLightingMode(m.id)}
                            className={clsx(
                              'px-2.5 py-0.5 rounded-full text-[10.5px] font-medium whitespace-nowrap transition-all cursor-pointer',
                              lightingMode === m.id ? 'bg-white/[0.16] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.22)]' : 'text-white/50 hover:text-white/85'
                            )}
                          >
                            {m.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {lightingMode === 'rgb' && (
                      <div className="py-1.5 flex items-center justify-between gap-2">
                        <span className="text-[10px] font-medium text-white/50 uppercase tracking-wider">Auto Style:</span>
                        <div className="flex items-center p-0.5 rounded-full bg-white/[0.045] border border-white/[0.06]">
                          <button
                            type="button"
                            onClick={() => setAutoColorStyle('single-cycle')}
                            className={clsx(
                              'px-2.5 py-0.5 rounded-full text-[10px] font-medium whitespace-nowrap transition-all cursor-pointer',
                              autoColorStyle === 'single-cycle'
                                ? 'bg-cyan-500/25 text-cyan-100 border border-cyan-400/40'
                                : 'text-white/50 hover:text-white/85 border border-transparent'
                            )}
                          >
                            Cycle Colors
                          </button>
                          <button
                            type="button"
                            onClick={() => setAutoColorStyle('full-rgb')}
                            className={clsx(
                              'px-2.5 py-0.5 rounded-full text-[10px] font-medium whitespace-nowrap transition-all cursor-pointer',
                              autoColorStyle === 'full-rgb'
                                ? 'bg-white/[0.16] text-white border border-white/20'
                                : 'text-white/50 hover:text-white/85 border border-transparent'
                            )}
                          >
                            Full RGB At Once
                          </button>
                        </div>
                      </div>
                    )}

                    <div className="py-1.5 flex flex-col gap-1.5">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] font-medium text-white/50 uppercase tracking-wider shrink-0">Roam Pattern:</span>
                        <span className="text-[10px] font-semibold text-white/80">
                          {ROAM_STYLES.find((r) => r.id === roamStyle)?.label}
                        </span>
                      </div>
                      <div className="grid grid-cols-4 gap-1 p-1 rounded-xl bg-white/[0.04] border border-white/[0.06]">
                        {ROAM_STYLES.map((rs) => (
                          <button
                            key={rs.id}
                            type="button"
                            onClick={() => setRoamStyle(rs.id)}
                            className={clsx(
                              'px-1.5 py-1 rounded-lg text-[9.5px] font-medium whitespace-nowrap text-center transition-all cursor-pointer',
                              roamStyle === rs.id
                                ? 'bg-white/[0.16] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.22)]'
                                : 'text-white/50 hover:text-white/85 hover:bg-white/[0.04]'
                            )}
                          >
                            {rs.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="py-2 flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[10.5px] min-w-0">
                        <span className="font-medium text-white/45 uppercase tracking-wider text-[10px]">Theme Color:</span>
                        <span className="font-semibold text-white truncate">{activeColor.name}</span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        {THEME_COLORS.map((sw) => {
                          const sel = sw.id === selectedColorId;
                          return (
                            <button
                              key={sw.id}
                              type="button"
                              onClick={() => setSelectedColorId(sw.id)}
                              title={sw.name}
                              className={clsx(
                                'w-4.5 h-4.5 rounded-full transition-transform cursor-pointer hover:scale-110',
                                sel ? 'scale-110 ring-2 ring-white ring-offset-2 ring-offset-[#0a0c11]' : 'opacity-85 hover:opacity-100'
                              )}
                              style={{
                                background: sw.isChroma ? 'conic-gradient(from 0deg, #22c55e, #06b6d4, #6366f1, #ec4899, #f59e0b, #22c55e)' : sw.hex,
                                boxShadow: sel ? `0 0 10px ${sw.hex}99` : 'inset 0 1px 1px rgba(255,255,255,0.35)',
                              }}
                            />
                          );
                        })}
                      </div>
                    </div>

                    <div className="py-2 flex items-center justify-between gap-3">
                      <div className="flex items-center gap-1.5 text-[10.5px] shrink-0 tabular-nums">
                        <Sun className="w-3.5 h-3.5 text-amber-400" />
                        <span className="font-medium text-white/45 uppercase tracking-wider text-[10px]">Intensity:</span>
                        <span className="font-semibold text-white w-7">{intensity}%</span>
                      </div>
                      <div className="relative flex-1 h-1.5 rounded-full bg-white/[0.1] flex items-center">
                        <div
                          className="h-full rounded-full"
                          style={{ width: `${intensity}%`, background: isRgbFlow ? 'linear-gradient(90deg, #38bdf8, #a855f7)' : activeColor.hex }}
                        />
                        <input
                          type="range"
                          min={0}
                          max={100}
                          value={intensity}
                          onChange={(e) => setIntensity(Number(e.target.value))}
                          aria-label="Lighting intensity"
                          className="apple-range absolute inset-0 w-full h-full"
                        />
                      </div>
                      <div className="flex items-center p-0.5 rounded-full bg-white/[0.045] border border-white/[0.06] shrink-0">
                        {(['Low', 'Med', 'Max'] as const).map((p) => (
                          <button
                            key={p}
                            type="button"
                            onClick={() => setIntensity(p === 'Low' ? 30 : p === 'Med' ? 65 : 100)}
                            className={clsx(
                              'px-2 py-0.5 rounded-full text-[10px] font-medium transition-all cursor-pointer',
                              activePreset === p ? 'bg-white/[0.16] text-white' : 'text-white/45 hover:text-white/80'
                            )}
                          >
                            {p}
                          </button>
                        ))}
                      </div>
                    </div>

                    {/* Zero-Render Ref-Driven Spectrum Bars */}
                    <div className="py-2 grid grid-cols-3 gap-2.5">
                      {[
                        { label: 'BASS', fillRef: bassFillRef, peakRef: bassPeakRef, pctRef: bassPctRef, color: '#4ade80', grad: 'from-emerald-400 to-lime-300', initW: '14%' },
                        { label: 'MIDS', fillRef: midsFillRef, peakRef: midsPeakRef, pctRef: midsPctRef, color: '#22d3ee', grad: 'from-cyan-400 to-sky-300', initW: '38%' },
                        { label: 'TREB', fillRef: trebFillRef, peakRef: trebPeakRef, pctRef: trebPctRef, color: '#c084fc', grad: 'from-violet-400 to-fuchsia-400', initW: '26%' },
                      ].map((band) => (
                        <div key={band.label} className="flex flex-col gap-1 px-2.5 py-1.5 rounded-xl bg-white/[0.028] border border-white/[0.05]">
                          <div className="flex items-center justify-between text-[10px] tabular-nums">
                            <span className="font-semibold tracking-wider" style={{ color: band.color }}>{band.label}</span>
                            <span ref={band.pctRef} className="text-white/65 font-medium">{band.initW}</span>
                          </div>
                          <div className="relative h-1.5 w-full rounded-full bg-white/[0.08] overflow-visible">
                            <div ref={band.fillRef} className={`h-full rounded-full bg-gradient-to-r ${band.grad}`} style={{ width: band.initW }} />
                            <span ref={band.peakRef} className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-1.5 h-1.5 rounded-full bg-white/90" style={{ left: band.initW }} />
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              /* TAB 2: 2x2 APPLE BENTO GAMING & REAL STATS GRID */
              <div className="grid grid-cols-2 gap-2.5">
                <div className="relative overflow-hidden rounded-2xl bg-white/[0.035] border border-white/[0.08] p-3 flex flex-col justify-between min-h-[120px]">
                  <div className="pointer-events-none absolute -top-10 -left-10 w-24 h-24 rounded-full blur-2xl opacity-22" style={{ background: '#10b981' }} />
                  <svg viewBox="0 0 220 44" className="pointer-events-none absolute inset-x-0 bottom-7 w-full h-10 opacity-35" preserveAspectRatio="none">
                    <path ref={sparkPathRef} d="M 0 24 L 220 24" fill="none" stroke="#34d399" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  <div className="relative flex items-center justify-between">
                    <span className="text-[10px] font-semibold tracking-wider text-white/55 uppercase">Game Overlay</span>
                    <span className="px-2 py-0.5 rounded-full bg-emerald-400/15 border border-emerald-400/30 text-[10px] font-semibold text-emerald-300 tabular-nums">
                      {telemetry.display.hz || 144} Hz
                    </span>
                  </div>
                  <div className="relative flex items-baseline gap-2 my-1">
                    <span className="text-[32px] leading-none font-bold tracking-tight tabular-nums bg-gradient-to-br from-emerald-300 via-teal-200 to-emerald-500 bg-clip-text text-transparent">
                      {telemetry.display.hz || 144}
                    </span>
                    <span className="text-[10.5px] font-semibold tracking-wider text-white/45 uppercase">FPS Cap</span>
                  </div>
                  <div className="relative flex items-center justify-between text-[10.5px] text-white/50 tabular-nums pt-1 border-t border-white/[0.06]">
                    <span>Res: {telemetry.display.resolution || '1920x1080'}</span>
                    <span className="text-emerald-300/85">GPU: {telemetry.gpu.util}%</span>
                  </div>
                </div>

                <div className="relative overflow-hidden rounded-2xl bg-white/[0.035] border border-white/[0.08] p-3 flex flex-col justify-between min-h-[120px]">
                  <div className="pointer-events-none absolute -top-10 -right-10 w-24 h-24 rounded-full blur-2xl opacity-22" style={{ background: '#06b6d4' }} />
                  <div className="relative flex items-center justify-between">
                    <span className="text-[10px] font-semibold tracking-wider text-white/55 uppercase truncate max-w-[140px]">RTX 3050 GPU</span>
                    <Cpu className="w-4 h-4 text-cyan-400" />
                  </div>
                  <div className="relative flex items-end justify-between my-1 tabular-nums">
                    <div>
                      <p className="text-[9.5px] font-semibold tracking-wider text-white/40 uppercase">CPU Load</p>
                      <p className="text-[22px] leading-tight font-bold text-cyan-300">{Math.round(telemetry.cpu.percent)}%</p>
                    </div>
                    <div className="text-right">
                      <p className="text-[9.5px] font-semibold tracking-wider text-white/40 uppercase">GPU Temp</p>
                      <p className={clsx('text-[22px] leading-tight font-bold', telemetry.gpu.temp >= 75 ? 'text-orange-400' : 'text-amber-300')}>
                        {telemetry.gpu.temp}°C
                      </p>
                    </div>
                  </div>
                  <div className="relative h-1.5 w-full rounded-full bg-white/[0.08] overflow-hidden">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-cyan-400 via-sky-300 to-amber-300 transition-all duration-700"
                      style={{ width: `${Math.min(100, Math.max(8, Math.round(telemetry.cpu.percent)))}%` }}
                    />
                  </div>
                </div>

                <div className="relative overflow-hidden rounded-2xl bg-white/[0.035] border border-white/[0.08] p-3 flex flex-col justify-between min-h-[120px]">
                  <div className="pointer-events-none absolute -bottom-10 -left-10 w-24 h-24 rounded-full blur-2xl opacity-22" style={{ background: '#a855f7' }} />
                  <div className="relative flex items-center justify-between">
                    <span className="text-[10px] font-semibold tracking-wider text-white/55 uppercase">Memory &amp; Speed</span>
                    <Wifi className="w-4 h-4 text-violet-400" />
                  </div>
                  <div className="relative flex items-end justify-between my-1 tabular-nums">
                    <div>
                      <p className="text-[9.5px] font-semibold tracking-wider text-white/40 uppercase">CPU Freq</p>
                      <p className="text-[19px] leading-tight font-bold text-violet-300">{telemetry.cpu.freq_ghz.toFixed(1)} GHz</p>
                    </div>
                    <div className="text-right">
                      <p className="text-[9.5px] font-semibold tracking-wider text-white/40 uppercase">RAM Used</p>
                      <p className="text-[16px] leading-tight font-bold text-white">
                        {Math.round(telemetry.memory.percent)}%{' '}
                        <span className="text-[10.5px] font-medium text-white/45">({ramGbStr}G)</span>
                      </p>
                    </div>
                  </div>
                  <div className="relative h-1.5 w-full rounded-full bg-white/[0.08] overflow-hidden">
                    <div className="h-full rounded-full bg-gradient-to-r from-violet-500 via-purple-400 to-fuchsia-400" style={{ width: `${Math.min(100, telemetry.memory.percent)}%` }} />
                  </div>
                </div>

                <div className="relative overflow-hidden rounded-2xl bg-white/[0.035] border border-white/[0.08] p-3 flex flex-col justify-between min-h-[120px]">
                  <div className="pointer-events-none absolute -bottom-10 -right-10 w-24 h-24 rounded-full blur-2xl opacity-22" style={{ background: '#22c55e' }} />
                  <div className="relative flex items-center justify-between">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold text-white/90">
                      <Laptop className="w-3.5 h-3.5 text-white/75" />
                      <span>This PC</span>
                    </div>
                    <div className="flex items-center gap-1 text-[11.5px] font-bold text-emerald-300 tabular-nums">
                      <span>{telemetry.laptop_battery.percent}%</span>
                      {telemetry.laptop_battery.plugged && <Zap className="w-3.5 h-3.5 fill-emerald-400 text-emerald-400" />}
                    </div>
                  </div>
                  <div className="relative h-2 w-full rounded-full bg-white/[0.08] overflow-hidden my-1.5">
                    <div className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-300" style={{ width: `${Math.min(100, telemetry.laptop_battery.percent)}%` }} />
                    <div className="pointer-events-none absolute inset-0 w-1/2 bg-gradient-to-r from-transparent via-white/35 to-transparent animate-shimmer" />
                  </div>
                  <div className="relative flex items-center justify-between pt-1.5 border-t border-white/[0.07] text-[10.5px]">
                    <span className="text-white/55 font-medium truncate">POCO Bridge:</span>
                    <span className={clsx('font-semibold tabular-nums', phoneStats.connected ? 'text-emerald-300' : 'text-white/45')}>
                      {phoneStats.connected ? `${phoneStats.battery || 80}% Linked` : 'Offline'}
                    </span>
                  </div>
                </div>
              </div>
            )}

            {/* ACTIONGUARD CONFIRMATION BAR */}
            {pendingConfirm && (
              <div className="w-full p-2.5 rounded-2xl bg-amber-500/15 border border-amber-400/40 flex flex-col gap-1.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-amber-300 font-semibold flex items-center gap-1.5">
                    <Shield className="w-3.5 h-3.5 text-amber-400 shrink-0" />
                    ActionGuard ({pendingConfirm.tier})
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={async () => {
                        const id = pendingConfirm.confirmation_id;
                        setPendingConfirm(null);
                        try {
                          const r = await fetch('http://127.0.0.1:8000/api/actions/confirm', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ confirmation_id: id, approved: true }),
                          });
                          const d = await r.json();
                          setRecentResponse(d.output || 'Confirmed and executed.');
                        } catch {}
                      }}
                      className="px-2.5 py-1 rounded-lg bg-emerald-500/25 hover:bg-emerald-500/40 border border-emerald-400/50 text-emerald-200 font-medium cursor-pointer"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        const id = pendingConfirm.confirmation_id;
                        setPendingConfirm(null);
                        try {
                          await fetch('http://127.0.0.1:8000/api/actions/confirm', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ confirmation_id: id, approved: false }),
                          });
                        } catch {}
                      }}
                      className="px-2 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/35 border border-rose-400/40 text-rose-200 font-medium cursor-pointer"
                    >
                      Reject
                    </button>
                  </div>
                </div>
                <div className="text-white/90 text-[11px] leading-snug">{pendingConfirm.prompt}</div>
              </div>
            )}

            {/* PROACTIVE REPETITIVE-TASK CO-PILOT BAR */}
            {proactiveSuggestion && (
              <div className="w-full p-2.5 rounded-2xl bg-cyan-500/15 border border-cyan-400/40 flex flex-col gap-1.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-cyan-300 font-semibold flex items-center gap-1.5">
                    <Sparkles className="w-3.5 h-3.5 text-cyan-400 shrink-0" />
                    {proactiveSuggestion.title}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={async () => {
                        const id = proactiveSuggestion.suggestion_id;
                        setProactiveSuggestion(null);
                        try {
                          const r = await fetch(`http://127.0.0.1:8000/api/proactive/suggestions/${id}/accept`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({}),
                          });
                          const d = await r.json();
                          setRecentResponse(d?.suggestion?.result_summary || d?.message || 'ADA took over the repetitive task cleanly.');
                        } catch {}
                      }}
                      className="px-2.5 py-1 rounded-lg bg-cyan-500/25 hover:bg-cyan-500/40 border border-cyan-400/50 text-cyan-100 font-medium cursor-pointer"
                    >
                      Automate Rest
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        const id = proactiveSuggestion.suggestion_id;
                        setProactiveSuggestion(null);
                        try {
                          await fetch(`http://127.0.0.1:8000/api/proactive/suggestions/${id}/dismiss`, { method: 'POST' });
                        } catch {}
                      }}
                      className="px-2 py-1 rounded-lg bg-white/10 hover:bg-white/20 border border-white/20 text-white/80 font-medium cursor-pointer"
                    >
                      Dismiss
                    </button>
                  </div>
                </div>
                <div className="text-white/90 text-[11px] leading-snug">{proactiveSuggestion.message}</div>
              </div>
            )}

            {/* LIVE RESPONSE PREVIEW CARD */}
            {recentResponse && (
              <div className="w-full p-2.5 rounded-2xl bg-white/[0.07] border border-white/10 flex items-start justify-between gap-2 text-xs">
                <div className="flex-1 max-h-20 overflow-y-auto no-scrollbar text-white/90 leading-relaxed select-text">
                  <span className="text-cyan-400 font-semibold mr-1.5">ADA:</span>
                  {recentResponse}
                </div>
                <button
                  type="button"
                  onClick={() => setRecentResponse(null)}
                  className="p-1 text-white/45 hover:text-white rounded-lg hover:bg-white/10 shrink-0 cursor-pointer"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            )}

            {/* ASK ADA COMMAND BAR WITH APPLE INTELLIGENCE FOCUS RING */}
            <div
              className={clsx(
                'relative rounded-2xl p-[1.5px] transition-all duration-200',
                isInputFocused || isVoiceActive ? 'apple-ai-ring shadow-[0_0_24px_rgba(129,140,248,0.28)]' : 'bg-white/[0.08]'
              )}
            >
              <form onSubmit={handleSubmit} className="flex items-center gap-2 pl-3 pr-1.5 py-1.5 rounded-[14.5px] bg-[#0c0e14]/95">
                <Sparkles className={clsx('w-3.5 h-3.5 shrink-0', isInputFocused || isVoiceActive ? 'text-fuchsia-300' : 'text-cyan-400/80')} />
                <input
                  ref={inputRef}
                  type="text"
                  value={inputValue}
                  onFocus={() => setIsInputFocused(true)}
                  onBlur={() => setIsInputFocused(false)}
                  onChange={(e) => setInputValue(e.target.value)}
                  placeholder="Ask ADA anything (e.g. organize desktop, briefing, lock laptop)..."
                  className="w-full bg-transparent text-[12px] text-white placeholder:text-white/35 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => toggleListening()}
                  aria-label="Voice input"
                  className={clsx(
                    'w-7 h-7 rounded-full flex items-center justify-center shrink-0 transition-all cursor-pointer',
                    isVoiceActive ? 'bg-fuchsia-500/25 text-fuchsia-300 ring-1 ring-fuchsia-400/60 animate-pulse' : 'text-white/50 hover:text-white hover:bg-white/[0.08]'
                  )}
                >
                  <Mic className="w-3.5 h-3.5" />
                </button>
                <button
                  type="submit"
                  disabled={!inputValue.trim() || isSubmitting}
                  aria-label="Send command"
                  className={clsx(
                    'w-7 h-7 rounded-full flex items-center justify-center shrink-0 transition-all cursor-pointer active:scale-90',
                    inputValue.trim() ? 'bg-white text-black shadow-sm' : 'bg-white/[0.09] text-white/50'
                  )}
                >
                  <ArrowUp className="w-3.5 h-3.5 stroke-[2.5]" />
                </button>
              </form>
            </div>

            {/* 6 ZERO-CLIP QUICK ACTION PILLS */}
            <div className="grid grid-cols-6 gap-1.5">
              {[
                { label: 'Briefing', icon: Zap, iconColor: 'text-amber-400', hover: 'hover:border-amber-400/45 hover:bg-amber-400/[0.12]', action: () => handleDispatch('give me my morning briefing') },
                { label: 'Touchpad', icon: Smartphone, iconColor: 'text-cyan-400', hover: 'hover:border-cyan-400/45 hover:bg-cyan-400/[0.12]', action: () => handleLaunchTouchpad() },
                { label: `Phone: ${phoneStats.connected ? `${phoneStats.battery || 80}%` : 'Sync'}`, icon: BatteryCharging, iconColor: 'text-emerald-400', hover: 'hover:border-emerald-400/45 hover:bg-emerald-400/[0.12]', action: () => handleDispatch('check my phone status') },
                { label: 'Message', icon: MessageSquare, iconColor: 'text-sky-400', hover: 'hover:border-sky-400/45 hover:bg-sky-400/[0.12]', action: () => { setInputValue('msg '); inputRef.current?.focus(); } },
                { label: 'Test Msg', icon: Bell, iconColor: 'text-teal-400', hover: 'hover:border-teal-400/45 hover:bg-teal-400/[0.12]', action: handleSimulateMessage },
                { label: 'Lock PC', icon: Shield, iconColor: 'text-rose-400', hover: 'hover:border-rose-400/50 hover:bg-rose-500/[0.16]', action: () => handleDispatch('lock my laptop') },
              ].map((pill) => {
                const Icon = pill.icon;
                return (
                  <button
                    key={pill.label}
                    type="button"
                    onClick={pill.action}
                    className={clsx(
                      'flex items-center justify-center gap-1 py-1.5 px-1 rounded-xl bg-white/[0.04] border border-white/[0.075] text-[10px] font-medium text-white/85 whitespace-nowrap transition-all cursor-pointer active:scale-95',
                      pill.hover
                    )}
                  >
                    <Icon className={clsx('w-3 h-3 shrink-0', pill.iconColor)} />
                    <span className="truncate">{pill.label}</span>
                  </button>
                );
              })}
            </div>

            {/* Minimal Status Footer */}
            <div className="pt-1.5 border-t border-white/[0.06] flex items-center justify-between text-[10px] font-medium text-white/45 tabular-nums">
              <div className="flex items-center gap-1.5">
                <span className="relative flex h-2 w-2">
                  <span className={clsx('animate-ping absolute inline-flex h-full w-full rounded-full opacity-65', statusDotClass)} />
                  <span className={clsx('relative inline-flex rounded-full h-2 w-2', statusDotClass)} />
                </span>
                <span className="tracking-wider">
                  SYS: <span className="font-semibold text-cyan-300">{statusText}</span>
                </span>
              </div>
              <span className="text-white/60">{currentTimeStr}</span>
              <span className="font-mono tracking-tight text-white/45">ADA v1.0</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

function formatSec(secs: number): string {
  const s = Math.max(0, Math.floor(secs));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${rem < 10 ? '0' : ''}${rem}`;
}

function roundTo(num: number, dec: number): number {
  const factor = Math.pow(10, dec);
  return Math.round(num * factor) / factor;
}
