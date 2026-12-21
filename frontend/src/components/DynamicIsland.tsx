import React, { useState, useEffect, useRef, useCallback, useId } from 'react';
import { useNovaStore, type IncomingMessagePayload } from '../store/useNovaStore';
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
  ChevronDown,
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
  BatteryCharging,
  MessageSquare,
  Bell,
  Shield,
  Cpu,
  Wifi,
  Laptop,
  X,
  Move,
  AlignLeft,
  CheckCircle2,
  Trash2,
} from 'lucide-react';
import clsx from 'clsx';

// ============================================================================
// TYPES & CONSTANTS
// ============================================================================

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

interface LyricsPayload {
  found: boolean;
  synced: boolean;
  instrumental: boolean;
  source?: string;
  track_name?: string;
  artist_name?: string;
  has_devanagari?: boolean;
  lines: { time: number; text: string }[];
  plain_lines: string[];
  roman_lines?: { time: number; text: string }[];
  roman_plain_lines?: string[];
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

type IslandTab = 'now-playing' | 'gaming-stats' | 'colors';
type LightingMode = 'single' | 'multi' | 'rgb';
type AutoColorStyle = 'full-rgb' | 'single-cycle';
type RoamStyle = 'orbit' | 'dual' | 'sweep' | 'breathe' | 'comet' | 'aurora' | 'prism' | 'strobe';
type SoundProfile = 'Glass' | 'Pulse' | 'Chime';
type NotifSoundEvent = 'incoming' | 'send' | 'dismiss' | 'clearAll' | 'switch';

interface ThemeColorConfig {
  id: string;
  name: string;
  hex: string;
  secondary: string;
  tertiary: string;
  baseHue: number;
  isChroma?: boolean;
}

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

const SIMULATED_POOL = [
  {
    platform: 'whatsapp',
    pkg: 'com.whatsapp',
    sender: 'Devisri',
    message: 'Are we testing the wireless ADB touchpad tonight?',
    suggested_reply: 'Yes! Give me 5 mins.',
  },
  {
    platform: 'instagram',
    pkg: 'com.instagram.android',
    sender: 'Mohit Gupta',
    message: 'Shared a post: Minimal Apple VisionOS setups',
    suggested_reply: 'That setup looks super clean!',
  },
  {
    platform: 'telegram',
    pkg: 'org.telegram.messenger',
    sender: 'Codexa Build Bot',
    message: 'Nova build passed all 30 checks — ready to test.',
    suggested_reply: 'Awesome, checking it now!',
  },
  {
    platform: 'gmail',
    pkg: 'com.google.android.gm',
    sender: 'GitHub',
    message: '[Codewithjainam7/Nova] CI workflow passed on main',
    suggested_reply: '',
  },
  {
    platform: 'linkedin',
    pkg: 'com.linkedin.android',
    sender: 'Rohan Mehta',
    message: 'Sent you a connection request regarding AI systems',
    suggested_reply: '',
  },
  {
    platform: 'calendar',
    pkg: 'com.google.android.calendar',
    sender: 'Project Expo Dry Run',
    message: 'Starts in 15 minutes • Main Auditorium',
    suggested_reply: '',
  },
];

const REPLYABLE_PLATFORMS = new Set([
  'whatsapp',
  'instagram',
  'telegram',
  'sms',
  'messenger',
  'discord',
  'slack',
  'snapchat',
  'signal',
  'teams',
  'google-chat',
]);

const SVG_WIDTH = 500;
const SVG_HEIGHT = 22;
const MID_Y = SVG_HEIGHT / 2;

function formatSec(secs: number): string {
  const s = Math.max(0, Math.floor(secs));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${rem < 10 ? '0' : ''}${rem}`;
}

function formatRelativeTime(timestampSec: number, nowMs: number): string {
  if (!timestampSec || timestampSec <= 0) return 'now';
  const diffSec = Math.max(0, Math.floor(nowMs / 1000 - timestampSec));
  if (diffSec < 45) return 'now';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h`;
  return `${Math.floor(diffSec / 86400)}d`;
}

function roundTo(num: number, dec: number): number {
  const factor = Math.pow(10, dec);
  return Math.round(num * factor) / factor;
}

// ============================================================================
// SYNTHESIZED APPLE-STYLE NOTIFICATION SOUND ENGINE (Web Audio API, Zero URLs)
// ============================================================================

const SOUND_PROFILES: SoundProfile[] = ['Glass', 'Pulse', 'Chime'];

let sharedAudioCtx: AudioContext | null = null;

function getAudioContext(): AudioContext | null {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return null;
    if (!sharedAudioCtx) {
      sharedAudioCtx = new AudioCtx();
    }
    if (sharedAudioCtx.state === 'suspended') {
      sharedAudioCtx.resume().catch(() => {});
    }
    return sharedAudioCtx;
  } catch {
    return null;
  }
}

interface ToneOptions {
  freq: number;
  startTime: number;
  duration: number;
  volume?: number;
  type?: OscillatorType;
  slideTo?: number | null;
}

function scheduleTone(ctx: AudioContext, { freq, startTime, duration, volume = 0.12, type = 'sine', slideTo = null }: ToneOptions) {
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  const filter = ctx.createBiquadFilter();

  osc.type = type;
  osc.frequency.setValueAtTime(freq, startTime);
  if (slideTo) {
    osc.frequency.exponentialRampToValueAtTime(slideTo, startTime + duration);
  }

  filter.type = 'lowpass';
  filter.frequency.setValueAtTime(4200, startTime);

  gain.gain.setValueAtTime(0.0001, startTime);
  gain.gain.linearRampToValueAtTime(volume, startTime + 0.012);
  gain.gain.exponentialRampToValueAtTime(0.0001, startTime + duration);

  osc.connect(filter);
  filter.connect(gain);
  gain.connect(ctx.destination);

  osc.start(startTime);
  osc.stop(startTime + duration + 0.02);
}

function playNotifSound(eventType: NotifSoundEvent, profile: SoundProfile = 'Glass', enabled = true) {
  if (!enabled) return;
  const ctx = getAudioContext();
  if (!ctx) return;

  const now = ctx.currentTime + 0.01;

  try {
    if (eventType === 'incoming') {
      if (profile === 'Glass') {
        scheduleTone(ctx, { freq: 987.77, startTime: now, duration: 0.24, volume: 0.11, type: 'sine' });
        scheduleTone(ctx, { freq: 1975.53, startTime: now, duration: 0.16, volume: 0.03, type: 'triangle' });
        scheduleTone(ctx, { freq: 1318.51, startTime: now + 0.105, duration: 0.42, volume: 0.13, type: 'sine' });
        scheduleTone(ctx, { freq: 2637.02, startTime: now + 0.105, duration: 0.26, volume: 0.028, type: 'triangle' });
      } else if (profile === 'Pulse') {
        scheduleTone(ctx, { freq: 783.99, startTime: now, duration: 0.22, volume: 0.1, type: 'triangle' });
        scheduleTone(ctx, { freq: 987.77, startTime: now + 0.075, duration: 0.26, volume: 0.1, type: 'sine' });
        scheduleTone(ctx, { freq: 1174.66, startTime: now + 0.15, duration: 0.42, volume: 0.11, type: 'sine' });
      } else {
        scheduleTone(ctx, { freq: 739.99, startTime: now, duration: 0.14, volume: 0.11, type: 'sine', slideTo: 783.99 });
        scheduleTone(ctx, { freq: 1108.73, startTime: now + 0.09, duration: 0.34, volume: 0.12, type: 'sine' });
      }
      return;
    }

    if (eventType === 'send') {
      scheduleTone(ctx, { freq: 520, startTime: now, duration: 0.11, volume: 0.09, type: 'sine', slideTo: 940 });
      scheduleTone(ctx, { freq: 1240, startTime: now + 0.07, duration: 0.18, volume: 0.07, type: 'sine' });
      return;
    }

    if (eventType === 'dismiss') {
      scheduleTone(ctx, { freq: 440, startTime: now, duration: 0.09, volume: 0.06, type: 'sine', slideTo: 240 });
      return;
    }

    if (eventType === 'clearAll') {
      scheduleTone(ctx, { freq: 780, startTime: now, duration: 0.12, volume: 0.065, type: 'sine' });
      scheduleTone(ctx, { freq: 580, startTime: now + 0.06, duration: 0.14, volume: 0.055, type: 'sine' });
      scheduleTone(ctx, { freq: 410, startTime: now + 0.12, duration: 0.2, volume: 0.05, type: 'sine' });
      return;
    }

    if (eventType === 'switch') {
      scheduleTone(ctx, { freq: 620, startTime: now, duration: 0.045, volume: 0.04, type: 'sine', slideTo: 720 });
    }
  } catch {}
}

// ============================================================================
// MODERN iOS 18 DARK-MODE LUMINOUS APP LOGOS (Obsidian Glass + Vibrant Marks)
// ============================================================================

type BrandKey =
  | 'whatsapp'
  | 'instagram'
  | 'gmail'
  | 'outlook'
  | 'telegram'
  | 'calendar'
  | 'discord'
  | 'linkedin'
  | 'youtube'
  | 'x'
  | 'phone'
  | 'sms'
  | 'chat'
  | 'app';

const BRAND_ACCENTS: Record<BrandKey, { glow: string; border: string; tint: string }> = {
  whatsapp: { glow: 'rgba(37, 211, 102, 0.34)', border: 'rgba(37, 211, 102, 0.38)', tint: '#25D366' },
  instagram: { glow: 'rgba(236, 72, 153, 0.34)', border: 'rgba(236, 72, 153, 0.38)', tint: '#F472B6' },
  gmail: { glow: 'rgba(234, 67, 53, 0.32)', border: 'rgba(234, 67, 53, 0.36)', tint: '#EA4335' },
  outlook: { glow: 'rgba(59, 130, 246, 0.34)', border: 'rgba(59, 130, 246, 0.38)', tint: '#60A5FA' },
  telegram: { glow: 'rgba(41, 182, 246, 0.34)', border: 'rgba(41, 182, 246, 0.38)', tint: '#29B6F6' },
  calendar: { glow: 'rgba(251, 113, 133, 0.32)', border: 'rgba(251, 113, 133, 0.36)', tint: '#FB7185' },
  discord: { glow: 'rgba(99, 102, 241, 0.34)', border: 'rgba(99, 102, 241, 0.38)', tint: '#818CF8' },
  linkedin: { glow: 'rgba(56, 189, 248, 0.32)', border: 'rgba(56, 189, 248, 0.36)', tint: '#38BDF8' },
  youtube: { glow: 'rgba(255, 0, 51, 0.34)', border: 'rgba(255, 0, 51, 0.38)', tint: '#FF3358' },
  x: { glow: 'rgba(255, 255, 255, 0.22)', border: 'rgba(255, 255, 255, 0.28)', tint: '#F8FAFC' },
  phone: { glow: 'rgba(52, 211, 153, 0.36)', border: 'rgba(52, 211, 153, 0.42)', tint: '#34D399' },
  sms: { glow: 'rgba(52, 211, 153, 0.32)', border: 'rgba(52, 211, 153, 0.36)', tint: '#34D399' },
  chat: { glow: 'rgba(129, 140, 248, 0.32)', border: 'rgba(129, 140, 248, 0.36)', tint: '#A5B4FC' },
  app: { glow: 'rgba(245, 158, 11, 0.3)', border: 'rgba(245, 158, 11, 0.36)', tint: '#FBBF24' },
};

function resolvePlatformKey(platform = 'whatsapp', pkg = ''): BrandKey {
  const p = `${platform} ${pkg}`.toLowerCase();
  if (p.includes('whatsapp')) return 'whatsapp';
  if (p.includes('instagram') || p.includes('insta')) return 'instagram';
  if (p.includes('gmail') || p.includes('google.android.gm')) return 'gmail';
  if (p.includes('outlook')) return 'outlook';
  if (p.includes('telegram') || p.includes('challegram')) return 'telegram';
  if (p.includes('calendar')) return 'calendar';
  if (p.includes('discord')) return 'discord';
  if (p.includes('linkedin')) return 'linkedin';
  if (p.includes('youtube')) return 'youtube';
  if (p.includes('twitter') || platform.toLowerCase() === 'x') return 'x';
  if (p.includes('phone') || p.includes('dialer') || p.includes('incallui') || p.includes('truecaller')) return 'phone';
  if (p.includes('sms') || p.includes('messaging') || p.includes('mms')) return 'sms';
  if (p.includes('teams') || p.includes('meet') || p.includes('zoom') || p.includes('slack') || p.includes('snapchat') || p.includes('signal') || p.includes('messenger')) {
    return 'chat';
  }
  return 'app';
}

function isPlatformReplyable(platform = '', pkg = ''): boolean {
  const norm = (platform || '').trim().toLowerCase();
  if (REPLYABLE_PLATFORMS.has(norm)) return true;
  const key = resolvePlatformKey(platform, pkg);
  return key === 'whatsapp' || key === 'instagram' || key === 'telegram' || key === 'sms' || key === 'discord' || key === 'chat';
}

const NotificationAppIcon: React.FC<{ platform?: string; pkg?: string; size?: 'xs' | 'md' }> = ({
  platform = 'whatsapp',
  pkg = '',
  size = 'md',
}) => {
  const uid = useId().replace(/:/g, '');
  const key = resolvePlatformKey(platform, pkg);
  const accent = BRAND_ACCENTS[key] || BRAND_ACCENTS.app;
  const isMini = size === 'xs';

  const boxClass = isMini ? 'w-[18px] h-[18px] rounded-[6px]' : 'w-9 h-9 rounded-[11px]';
  const glyphSize = isMini ? 'w-3 h-3' : 'w-[21px] h-[21px]';

  const nowDate = new Date();
  const monthLabel = nowDate.toLocaleDateString('en-US', { month: 'short' }).toUpperCase();
  const dayNum = String(nowDate.getDate());
  const cleanLabel = (platform || pkg.split('.').pop() || 'App').trim();
  const appInitial = cleanLabel ? cleanLabel[0].toUpperCase() : 'N';
  const labelTitle = key === 'app' || key === 'chat' ? cleanLabel.charAt(0).toUpperCase() + cleanLabel.slice(1) : key.charAt(0).toUpperCase() + key.slice(1);

  return (
    <div
      className={`relative inline-flex items-center justify-center shrink-0 overflow-hidden ${boxClass}`}
      style={{
        background: `radial-gradient(circle at 30% 20%, ${accent.glow} 0%, rgba(16, 19, 28, 0.96) 68%, rgba(9, 11, 16, 1) 100%)`,
        boxShadow: isMini
          ? `inset 0 1px 0 rgba(255,255,255,0.22), 0 0 0 1px rgba(255,255,255,0.14), 0 2px 6px rgba(0,0,0,0.7)`
          : `inset 0 1px 0 rgba(255,255,255,0.18), 0 0 0 1px rgba(255,255,255,0.1), 0 6px 14px -4px rgba(0,0,0,0.75), 0 0 16px -4px ${accent.glow}`,
      }}
      title={labelTitle}
    >
      <span
        className="pointer-events-none absolute inset-x-0 top-0 h-[45%] opacity-50"
        style={{ background: 'linear-gradient(180deg, rgba(255,255,255,0.16) 0%, transparent 100%)' }}
      />

      {key === 'whatsapp' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="none">
          <defs>
            <linearGradient id={`waDarkGrad-${uid}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#4ADE80" />
              <stop offset="100%" stopColor="#16A34A" />
            </linearGradient>
          </defs>
          <path
            d="M12.03 2.2c-5.4 0-9.78 4.34-9.78 9.7 0 1.72.45 3.4 1.32 4.88L2.2 21.8l5.16-1.35a9.8 9.8 0 0 0 4.67 1.18h.01c5.39 0 9.76-4.35 9.76-9.72 0-2.6-1.02-5.04-2.86-6.87A9.72 9.72 0 0 0 12.03 2.2Z"
            fill={`url(#waDarkGrad-${uid})`}
            fillOpacity="0.22"
            stroke={`url(#waDarkGrad-${uid})`}
            strokeWidth="1.85"
            strokeLinejoin="round"
          />
          <path
            d="M9.45 7.9c-.22-.48-.44-.49-.65-.5h-.56c-.2 0-.51.07-.78.37-.27.29-1.02 1-1.02 2.43s1.05 2.82 1.19 3.01c.15.2 2.02 3.24 4.99 4.41 2.47.97 2.97.78 3.5.73.54-.05 1.73-.7 1.97-1.39.24-.68.24-1.26.17-1.38-.07-.12-.27-.2-.56-.34-.29-.15-1.73-.85-2-.95-.27-.1-.46-.14-.66.15-.19.29-.75.95-.92 1.14-.17.2-.34.22-.63.07-.29-.14-1.23-.45-2.35-1.45-.87-.77-1.46-1.73-1.63-2.02-.17-.29-.02-.45.13-.59.13-.13.29-.34.44-.51.15-.17.2-.29.29-.49.1-.2.05-.37-.02-.51-.08-.15-.64-1.58-.9-2.16Z"
            fill="#4ADE80"
          />
        </svg>
      )}

      {key === 'instagram' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="none">
          <defs>
            <linearGradient id={`igDarkGrad-${uid}`} x1="15%" y1="95%" x2="85%" y2="5%">
              <stop offset="0%" stopColor="#FACC15" />
              <stop offset="45%" stopColor="#F43F5E" />
              <stop offset="100%" stopColor="#A855F7" />
            </linearGradient>
          </defs>
          <rect x="3" y="3" width="18" height="18" rx="5.4" stroke={`url(#igDarkGrad-${uid})`} strokeWidth="2.1" />
          <circle cx="12" cy="12" r="4.1" stroke={`url(#igDarkGrad-${uid})`} strokeWidth="2.1" />
          <circle cx="17.3" cy="6.7" r="1.25" fill="#F472B6" />
        </svg>
      )}

      {key === 'gmail' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="none">
          <path d="M4.2 18.8V8.8l2.8 2.1v7.9H5.6a1.4 1.4 0 0 1-1.4-1.4Z" fill="#4285F4" />
          <path d="M19.8 18.8V8.8L17 10.9v7.9h1.4a1.4 1.4 0 0 0 1.4-1.4Z" fill="#34A853" />
          <path d="M17 10.9V6.5l2.1-1.55A1.35 1.35 0 0 1 21.2 6.05v2.75l-4.2 2.1Z" fill="#FBBC05" />
          <path d="M7 10.9V6.5L4.9 4.95A1.35 1.35 0 0 0 2.8 6.05v2.75l4.2 2.1Z" fill="#C5221F" />
          <path d="M7 6.5 12 10.25 17 6.5v4.4L12 14.65 7 10.9V6.5Z" fill="#EA4335" />
        </svg>
      )}

      {key === 'outlook' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="none">
          <rect x="3" y="5" width="18" height="14" rx="2.4" stroke="#60A5FA" strokeWidth="1.9" fill="#3B82F6" fillOpacity="0.2" />
          <path d="M4 7.5 12 13l8-5.5" stroke="#93C5FD" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      )}

      {key === 'telegram' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="none">
          <defs>
            <linearGradient id={`tgDarkGrad-${uid}`} x1="20%" y1="10%" x2="85%" y2="90%">
              <stop offset="0%" stopColor="#7DD3FC" />
              <stop offset="100%" stopColor="#0284C7" />
            </linearGradient>
          </defs>
          <path
            d="M21.2 4.3 2.9 11.4c-1.15.46-1.14 1.13-.21 1.42l4.68 1.46 10.85-6.85c.51-.31.98-.14.6.2l-8.79 7.93-.34 4.8c.49 0 .7-.22.97-.49l2.33-2.26 4.85 3.58c.89.49 1.53.24 1.75-.82l3.18-14.98c.32-1.3-.49-1.89-1.57-1.09Z"
            fill={`url(#tgDarkGrad-${uid})`}
          />
        </svg>
      )}

      {key === 'calendar' && (
        <div className="relative z-10 w-full h-full flex flex-col items-center justify-center">
          {isMini ? (
            <span className="text-[9px] font-extrabold text-rose-300 leading-none tabular-nums">{dayNum}</span>
          ) : (
            <div className="w-[23px] h-[23px] rounded-[6px] overflow-hidden border border-white/15 bg-[#121520] flex flex-col">
              <div className="h-[7px] w-full bg-gradient-to-r from-rose-500 to-red-500 flex items-center justify-center">
                <span className="text-[5px] font-bold tracking-wider text-white/95 uppercase leading-none">{monthLabel}</span>
              </div>
              <div className="flex-1 flex items-center justify-center">
                <span className="text-[11px] font-extrabold text-white leading-none tabular-nums">{dayNum}</span>
              </div>
            </div>
          )}
        </div>
      )}

      {key === 'discord' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="#818CF8">
          <path d="M19.27 5.33A16.2 16.2 0 0 0 15.2 4c-.18.32-.39.75-.53 1.09a15 15 0 0 0-5.34 0C9.19 4.75 8.98 4.32 8.8 4a16.2 16.2 0 0 0-4.08 1.33C2.14 9.2 1.44 12.97 1.79 16.69a16.4 16.4 0 0 0 4.99 2.53c.4-.55.76-1.14 1.07-1.76-.59-.22-1.15-.5-1.69-.82.14-.1.28-.21.41-.32 3.25 1.51 6.78 1.51 9.99 0 .14.11.27.22.41.32-.54.32-1.1.6-1.69.82.31.62.67 1.21 1.07 1.76a16.3 16.3 0 0 0 5-2.53c.41-4.32-.7-8.06-2.08-11.36ZM8.68 14.4c-.98 0-1.78-.9-1.78-2.01 0-1.1.78-2.01 1.78-2.01 1 0 1.8.91 1.78 2.01 0 1.11-.78 2.01-1.78 2.01Zm6.64 0c-.98 0-1.78-.9-1.78-2.01 0-1.1.78-2.01 1.78-2.01 1 0 1.8.91 1.78 2.01 0 1.11-.78 2.01-1.78 2.01Z" />
        </svg>
      )}

      {key === 'youtube' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="none">
          <rect x="2.5" y="5.5" width="19" height="13" rx="4" fill="#FF0033" fillOpacity="0.22" stroke="#FF3358" strokeWidth="1.8" />
          <path d="M10 9.2 15.5 12 10 14.8V9.2Z" fill="#FF3358" />
        </svg>
      )}

      {key === 'x' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${glyphSize}`} fill="#F8FAFC">
          <path d="M17.5 3.5h2.9l-6.3 7.2 7.4 9.8h-5.8l-4.5-5.9-5.2 5.9H3.1l6.7-7.7L2.7 3.5h5.9l4.1 5.4 4.8-5.4Zm-1 15.3h1.6L7.8 5.1H6.1l10.4 13.7Z" />
        </svg>
      )}

      {key === 'linkedin' && (
        <span className={`relative z-10 font-extrabold tracking-tight text-sky-400 leading-none ${isMini ? 'text-[9px]' : 'text-[14px]'}`}>
          in
        </span>
      )}

      {key === 'phone' && (
        <svg viewBox="0 0 24 24" className={`relative z-10 ${isMini ? 'w-2.5 h-2.5' : 'w-4 h-4'} fill-none stroke-emerald-400`} strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
          <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.8 19.8 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.58 2.81.7A2 2 0 0 1 22 16.92z" />
        </svg>
      )}

      {key === 'sms' && <MessageSquare className={`relative z-10 ${isMini ? 'w-2.5 h-2.5' : 'w-4 h-4'} text-emerald-400`} />}

      {key === 'chat' && <MessageSquare className={`relative z-10 ${isMini ? 'w-2.5 h-2.5' : 'w-4 h-4'} text-indigo-300`} />}

      {key === 'app' && (
        <span className={`relative z-10 font-extrabold text-amber-300 leading-none ${isMini ? 'text-[9px]' : 'text-[14px]'}`}>
          {appInitial}
        </span>
      )}
    </div>
  );
};

// ============================================================================
// FALLBACK ALBUM ARTWORK SVG
// ============================================================================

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

// ============================================================================
// macOS SEQUOIA / iOS 18 LIQUID GLASS NOTIFICATION CARD
// ============================================================================

interface NotificationCardProps {
  item: IncomingMessagePayload;
  timeLabel: string;
  index: number;
  isExpanded: boolean;
  hasAnyExpanded: boolean;
  isNewlyAdded: boolean;
  isClearingAll: boolean;
  onToggleExpand: (id: string) => void;
  onClear: (id: string, silent?: boolean) => void;
  onSendReply: (item: IncomingMessagePayload, replyText: string) => void;
  onAskSummarize: (item: IncomingMessagePayload) => void;
}

const NotificationCard: React.FC<NotificationCardProps> = ({
  item,
  timeLabel,
  index,
  isExpanded,
  hasAnyExpanded,
  isNewlyAdded,
  isClearingAll,
  onToggleExpand,
  onClear,
  onSendReply,
  onAskSummarize,
}) => {
  const [dragX, setDragX] = useState(0);
  const [isDragging, setIsDragging] = useState(false);
  const [isDismissing, setIsDismissing] = useState(false);
  const [replyText, setReplyText] = useState('');
  const [sentNotice, setSentNotice] = useState<string | null>(null);

  const cardRootRef = useRef<HTMLDivElement>(null);
  const startXRef = useRef(0);
  const movedRef = useRef(false);
  const didMountRef = useRef(false);

  const platformKey = resolvePlatformKey(item.platform, item.pkg || '');
  const brandAccent = BRAND_ACCENTS[platformKey] || BRAND_ACCENTS.app;
  const replyable = isPlatformReplyable(item.platform, item.pkg || '');
  const msgLines =
    Array.isArray(item.messages) && item.messages.length > 0
      ? item.messages.filter((s) => Boolean(s && s.trim()))
      : (item.message || '')
          .split('\n')
          .map((s) => s.trim())
          .filter(Boolean);
  const hasMultipleMsgs = msgLines.length > 1;

  useEffect(() => {
    if (!didMountRef.current) {
      didMountRef.current = true;
      return;
    }
    if (isExpanded && cardRootRef.current) {
      cardRootRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [isExpanded]);

  const triggerSmoothClear = useCallback(
    (direction = 1, silent = false) => {
      if (isDismissing) return;
      setIsDismissing(true);
      setDragX(direction * 360);
      setTimeout(() => {
        onClear(item.id, silent);
      }, 280);
    },
    [isDismissing, item.id, onClear]
  );

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    if (target.closest('button') || target.closest('input')) return;
    startXRef.current = e.clientX;
    movedRef.current = false;
    setIsDragging(true);
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDragging) return;
    const dx = e.clientX - startXRef.current;
    if (Math.abs(dx) > 6) movedRef.current = true;
    setDragX(dx);
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDragging) return;
    setIsDragging(false);
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    if (Math.abs(dragX) > 75) {
      triggerSmoothClear(dragX >= 0 ? 1 : -1);
    } else {
      setDragX(0);
      if (!movedRef.current) {
        onToggleExpand(item.id);
      }
    }
  };

  const dispatchReply = (text: string) => {
    const cleaned = text.trim();
    if (!cleaned) return;
    setSentNotice(`Sent to ${item.sender}`);
    onSendReply(item, cleaned);
    setTimeout(() => {
      triggerSmoothClear(1, true);
    }, 850);
  };

  const handleReplySubmit = (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dispatchReply(replyText);
  };

  const swipeProgress = Math.min(1, Math.abs(dragX) / 110);
  const clearAllDelay = isClearingAll ? `${index * 35}ms` : '0ms';
  const dimmedSibling = hasAnyExpanded && !isExpanded && !isDragging;

  return (
    <div
      ref={cardRootRef}
      className={clsx(
        'grid transition-[grid-template-rows,opacity,transform,margin] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]',
        isDismissing ? 'grid-rows-[0fr] opacity-0 !mb-0 pointer-events-none' : 'grid-rows-[1fr] mb-2 last:mb-0',
        isNewlyAdded ? 'animate-notif-arrive' : 'animate-notif-cascade'
      )}
      style={{
        animationDelay: isNewlyAdded ? '0ms' : `${Math.min(index, 6) * 42}ms`,
        transitionDelay: isClearingAll ? clearAllDelay : '0ms',
        transform: isClearingAll ? 'translateX(48px)' : undefined,
        opacity: isClearingAll ? 0 : undefined,
      }}
    >
      <div className="overflow-hidden">
        <div className="relative w-full rounded-[18px] overflow-hidden">
          {Math.abs(dragX) > 10 && (
            <div
              className={clsx(
                'pointer-events-none absolute inset-0 rounded-[18px] bg-rose-500/20 border border-rose-400/35 flex items-center px-4',
                dragX < 0 ? 'justify-end' : 'justify-start'
              )}
              style={{ opacity: Math.min(1, swipeProgress * 1.1) }}
            >
              <span className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-rose-200">
                <Trash2 className="w-3.5 h-3.5" />
                Clear
              </span>
            </div>
          )}

          <div
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            className={clsx(
              'group relative w-full overflow-hidden rounded-[18px] px-3.5 py-3 border cursor-pointer touch-pan-y select-none',
              isExpanded
                ? 'bg-white/[0.085]'
                : dimmedSibling
                ? 'bg-white/[0.036] hover:bg-white/[0.068]'
                : 'bg-white/[0.05] hover:bg-white/[0.078]'
            )}
            style={{
              borderColor: isExpanded ? brandAccent.border : 'rgba(255, 255, 255, 0.085)',
              boxShadow: isExpanded
                ? 'inset 0 1px 0 rgba(255, 255, 255, 0.16)'
                : 'inset 0 1px 0 rgba(255, 255, 255, 0.08)',
              transform: dragX !== 0 ? `translateX(${dragX}px)` : 'translateX(0px)',
              opacity: isDismissing ? 0 : Math.max(0.2, (dimmedSibling ? 0.78 : 1) - swipeProgress * 0.72),
              transition: isDragging
                ? 'none'
                : 'transform 300ms cubic-bezier(0.22,1,0.36,1), opacity 240ms ease, background-color 220ms ease, border-color 240ms ease',
            }}
          >
            <div
              className="pointer-events-none absolute -top-12 -left-10 w-44 h-28 rounded-full blur-2xl transition-opacity duration-300"
              style={{
                background: brandAccent.glow,
                opacity: isExpanded ? 0.55 : 0,
              }}
            />

            {sentNotice ? (
              <div className="relative z-10 py-1.5 flex items-center justify-center gap-2">
                <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-emerald-500/20 border border-emerald-400/40 text-emerald-200 text-[12px] font-semibold">
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                  {sentNotice}
                </span>
              </div>
            ) : (
              <div className="relative z-10">
                <div className="flex items-center gap-3">
                  <div className="shrink-0">
                    <NotificationAppIcon platform={item.platform} pkg={item.pkg} size="md" />
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2 h-5">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="text-[13.5px] font-semibold text-white tracking-tight truncate leading-none">
                          {item.sender}
                        </span>
                        {hasMultipleMsgs && (
                          <span className="px-1.5 py-0.5 rounded-full bg-white/[0.11] border border-white/[0.09] text-[10px] font-semibold text-white/80 tabular-nums leading-none shrink-0">
                            {msgLines.length} msgs
                          </span>
                        )}
                      </div>

                      <div className="relative h-5 min-w-[24px] flex items-center justify-end shrink-0">
                        <span
                          className={clsx(
                            'text-[11px] text-white/45 tabular-nums leading-none transition-opacity duration-150',
                            isExpanded ? 'opacity-0' : 'group-hover:opacity-0'
                          )}
                        >
                          {timeLabel}
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            triggerSmoothClear(1);
                          }}
                          aria-label={`Dismiss notification from ${item.sender}`}
                          className={clsx(
                            'absolute right-0 w-5 h-5 rounded-full bg-white/[0.1] hover:bg-rose-500/30 text-white/80 hover:text-white flex items-center justify-center transition-all duration-150 cursor-pointer',
                            isExpanded ? 'opacity-100 scale-100' : 'opacity-0 group-hover:opacity-100 scale-90 group-hover:scale-100'
                          )}
                        >
                          <X className="w-3 h-3 stroke-[2.25]" />
                        </button>
                      </div>
                    </div>

                    {hasMultipleMsgs ? (
                      <div
                        className="mt-1.5 pl-2.5 border-l-2 flex flex-col gap-1 max-h-[156px] overflow-y-auto ada-thin-scroll pr-1"
                        style={{ borderColor: brandAccent.border }}
                      >
                        {msgLines.map((lineText, lineIdx) => {
                          const isLatestLine = lineIdx === msgLines.length - 1;
                          return (
                            <p
                              key={`${item.id}-line-${lineIdx}`}
                              className={clsx(
                                'text-[12.5px] leading-snug break-words',
                                isLatestLine ? 'text-white/95 font-medium' : 'text-white/75'
                              )}
                            >
                              {lineText}
                            </p>
                          );
                        })}
                      </div>
                    ) : (
                      <p
                        className={clsx(
                          'mt-1 text-[12.5px] leading-snug transition-colors duration-200',
                          isExpanded ? 'text-white/90' : 'text-white/70 truncate'
                        )}
                      >
                        {msgLines[0] || item.message}
                      </p>
                    )}
                  </div>
                </div>

                <div
                  onClick={(e) => e.stopPropagation()}
                  className={clsx(
                    'grid transition-[grid-template-rows,opacity] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]',
                    isExpanded ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0 pointer-events-none'
                  )}
                >
                  <div className="overflow-hidden">
                    <div
                      className="mt-3 pt-2.5 border-t border-white/[0.08] flex flex-col gap-2.5 transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]"
                      style={{ transform: isExpanded ? 'translateY(0)' : 'translateY(-6px)' }}
                    >
                      {replyable ? (
                        <>
                          {item.suggested_reply && (
                            <div className="flex items-center">
                              <button
                                type="button"
                                onClick={() => dispatchReply(item.suggested_reply)}
                                className="relative rounded-full p-[1.5px] apple-ai-ring cursor-pointer transition-transform active:scale-95"
                              >
                                <span className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#10121a]/95 hover:bg-[#171a26] text-[11.5px] font-medium text-white/95 transition-colors">
                                  <Sparkles className="w-3 h-3 text-fuchsia-300 shrink-0" />
                                  <span className="truncate max-w-[360px]">{item.suggested_reply}</span>
                                </span>
                              </button>
                            </div>
                          )}

                          <form onSubmit={handleReplySubmit} className="flex items-center gap-2">
                            <input
                              type="text"
                              value={replyText}
                              onChange={(e) => setReplyText(e.target.value)}
                              placeholder={`Reply to ${item.sender}...`}
                              className="flex-1 min-w-0 bg-black/50 border border-white/[0.12] focus:border-white/[0.28] rounded-full px-3.5 py-1.5 text-[12px] text-white placeholder:text-white/40 focus:outline-none transition-colors"
                            />
                            <button
                              type="submit"
                              disabled={!replyText.trim()}
                              aria-label="Send reply"
                              className={clsx(
                                'w-7 h-7 rounded-full flex items-center justify-center shrink-0 transition-all cursor-pointer active:scale-90',
                                replyText.trim()
                                  ? 'bg-white text-black shadow-[0_0_12px_rgba(255,255,255,0.35)] hover:scale-105'
                                  : 'bg-white/[0.12] text-white/40 cursor-not-allowed'
                              )}
                            >
                              <ArrowUp className="w-3.5 h-3.5 stroke-[2.5]" />
                            </button>
                          </form>
                        </>
                      ) : (
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => onAskSummarize(item)}
                            className="px-3 py-1.5 rounded-full bg-white/[0.08] hover:bg-white/[0.15] border border-white/[0.1] text-[11.5px] font-medium text-white/90 flex items-center gap-1.5 transition-all cursor-pointer active:scale-95"
                          >
                            <Sparkles className="w-3 h-3 text-cyan-300" />
                            <span>Summarize with ADA</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => triggerSmoothClear(1)}
                            className="px-3 py-1.5 rounded-full bg-white/[0.05] hover:bg-white/[0.12] border border-white/[0.08] text-[11.5px] font-medium text-white/65 hover:text-white transition-all cursor-pointer active:scale-95"
                          >
                            Dismiss
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

// ============================================================================
// MAIN DYNAMIC ISLAND COMPONENT
// ============================================================================

export const DynamicIsland: React.FC = () => {
  const {
    islandState,
    setIslandState,
    notificationQueue,
    isHeadsUpOpen,
    setHeadsUpOpen,
    dismissHeadsUp,
    clearNotifications,
    pendingConfirm,
    setPendingConfirm,
    proactiveSuggestion,
    setProactiveSuggestion,
    skydiveStatus,
    setSkydiveStatus,
  } = useNovaStore();
  const { sendChat } = useNovaWebSocket();

  const [expanded, setExpanded] = useState(false);
  const [activeTab, setActiveTab] = useState<IslandTab>('now-playing');
  const [showNotifications, setShowNotifications] = useState(false);
  const [expandedNotifId, setExpandedNotifId] = useState<string | null>(null);
  const [lastAddedNotifId, setLastAddedNotifId] = useState<string | null>(null);
  const [isClearingAll, setIsClearingAll] = useState(false);

  const [notifSoundEnabled, setNotifSoundEnabled] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('nova_island_sound_enabled');
      return saved === null ? true : saved !== 'false';
    } catch {
      return true;
    }
  });
  const [soundProfileIdx, setSoundProfileIdx] = useState<number>(() => {
    try {
      const saved = localStorage.getItem('nova_island_sound_profile');
      const idx = saved ? parseInt(saved, 10) : 0;
      return idx >= 0 && idx < SOUND_PROFILES.length ? idx : 0;
    } catch {
      return 0;
    }
  });
  const soundProfile = SOUND_PROFILES[soundProfileIdx] || 'Glass';
  const simCounterRef = useRef(0);

  useEffect(() => {
    try {
      localStorage.setItem('nova_island_sound_enabled', String(notifSoundEnabled));
    } catch {}
  }, [notifSoundEnabled]);

  useEffect(() => {
    try {
      localStorage.setItem('nova_island_sound_profile', String(soundProfileIdx));
    } catch {}
  }, [soundProfileIdx]);

  const [showLyrics, setShowLyrics] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('nova_island_show_lyrics');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [useRomanLyrics, setUseRomanLyrics] = useState<boolean>(() => {
    try {
      return localStorage.getItem('nova_island_roman_lyrics') === 'true';
    } catch {
      return false;
    }
  });
  const [albumGlowEnabled, setAlbumGlowEnabled] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem('nova_island_album_glow');
      return saved === null ? true : saved === 'true';
    } catch {
      return true;
    }
  });
  const [albumPalette, setAlbumPalette] = useState<[string, string, string] | null>(null);
  const [awayArmed, setAwayArmed] = useState<boolean>(false);
  const [awayEtaIso, setAwayEtaIso] = useState<string | null>(null);
  const [focusEndsAt, setFocusEndsAt] = useState<number | null>(null);
  const [lyricsData, setLyricsData] = useState<LyricsPayload | null>(null);
  const [lyricsLoading, setLyricsLoading] = useState(false);
  const activeLyricRef = useRef<HTMLButtonElement | null>(null);
  const lastLyricsKeyRef = useRef<string>('');
  const [isPinned, setIsPinned] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const [inputValue, setInputValue] = useState('');
  const [isInputFocused, setIsInputFocused] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [confirmPulse, setConfirmPulse] = useState(false);
  const [recentResponse, setRecentResponse] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [currentTimeStr, setCurrentTimeStr] = useState(() =>
    new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  );

  // Sync incoming notifications (new item or appended message line) -> Web Audio chime + focus
  const seenQueueSigsRef = useRef<Map<string, string>>(
    new Map(notificationQueue.map((n) => [n.id, `${n.messages?.length ?? 1}:${n.message}`]))
  );
  useEffect(() => {
    if (notificationQueue.length === 0) {
      seenQueueSigsRef.current.clear();
      setExpandedNotifId(null);
      return;
    }
    const activeIds = new Set(notificationQueue.map((n) => n.id));
    for (const id of Array.from(seenQueueSigsRef.current.keys())) {
      if (!activeIds.has(id)) seenQueueSigsRef.current.delete(id);
    }
    const newest = notificationQueue[0];
    const newestSig = newest ? `${newest.messages?.length ?? 1}:${newest.message}` : '';
    if (newest && seenQueueSigsRef.current.get(newest.id) !== newestSig) {
      seenQueueSigsRef.current.set(newest.id, newestSig);
      setLastAddedNotifId(newest.id);
      setExpandedNotifId(newest.id);
      playNotifSound('incoming', soundProfile, notifSoundEnabled);
    } else if (!expandedNotifId || !notificationQueue.some((n) => n.id === expandedNotifId)) {
      setExpandedNotifId(newest?.id || null);
    }
  }, [notificationQueue, expandedNotifId, soundProfile, notifSoundEnabled]);

  useEffect(() => {
    if (isHeadsUpOpen) {
      setExpanded(true);
      setShowNotifications(true);
      setHeadsUpOpen(false);
    }
  }, [isHeadsUpOpen, setHeadsUpOpen]);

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

  // Zero-Re-Render 60fps Direct DOM Refs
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
    showNotifications: false,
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
    stateSyncRef.current.showNotifications = showNotifications;
    stateSyncRef.current.lightingMode = lightingMode;
    stateSyncRef.current.autoColorStyle = autoColorStyle;
    stateSyncRef.current.roamStyle = roamStyle;
    stateSyncRef.current.activeHex = activeColor.hex;
    stateSyncRef.current.activeSecondary = activeColor.secondary;
    stateSyncRef.current.activeBaseHue = activeColor.baseHue;
    stateSyncRef.current.isRgb = isRgbFlow;
    stateSyncRef.current.isChroma = Boolean(activeColor.isChroma);
    stateSyncRef.current.intensity = intensity;
  }, [
    isPlayingReal,
    currentMedia,
    isScrubbing,
    expanded,
    activeTab,
    showNotifications,
    lightingMode,
    autoColorStyle,
    roamStyle,
    activeColor,
    isRgbFlow,
    intensity,
  ]);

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

  // Single 60fps DOM-Ref Animation Engine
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

      const instantEnergy = s.bass * 0.65 + s.mids * 0.25 + s.treb * 0.1;
      s.energyAvg += (instantEnergy - s.energyAvg) * Math.min(1, dt * 2.8);
      if (st.playing && instantEnergy > s.energyAvg * 1.15 && s.clock - s.lastBeatAt > 0.28) {
        s.lastBeatAt = s.clock;
        s.beatImpulse = 1.0;
        s.multiBeatHue = (s.multiBeatHue + 52) % 360;
        s.targetCycleHue = (s.targetCycleHue + 34) % 360;
      } else {
        s.beatImpulse = Math.max(0, s.beatImpulse - dt * 3.4);
      }

      s.smoothMultiHue += (s.multiBeatHue - s.smoothMultiHue) * Math.min(1, dt * 7.0);
      if (s.smoothMultiHue >= 360) {
        s.smoothMultiHue %= 360;
        s.multiBeatHue %= 360;
      }
      s.targetCycleHue = (s.targetCycleHue + dt * (st.playing ? 28 : 16)) % 360;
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

      let curPos = lastSyncRef.current.pos;
      if (st.playing && !st.scrubbing && lastSyncRef.current.title) {
        curPos = Math.min(st.duration, curPos + (Date.now() - lastSyncRef.current.ts) / 1000);
      }
      const intSec = Math.floor(curPos);
      if (intSec !== s.lastIntSec) {
        s.lastIntSec = intSec;
        setPlaybackSec(intSec);
      }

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

      if (rimGlowWrapperRef.current) rimGlowWrapperRef.current.style.opacity = rimOpacity.toFixed(3);
      if (outerGlowWrapperRef.current) outerGlowWrapperRef.current.style.opacity = auraOpacity.toFixed(3);

      const strobeBri =
        st.roamStyle === 'strobe'
          ? st.playing
            ? 1.0 + s.beatImpulse * 0.65
            : 1.05 + 0.25 * Math.sin(s.clock * 3.0)
          : 1;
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
      } else if (st.roamStyle === 'aurora') {
        const shiftX = Math.sin(s.clock * (st.playing ? 1.45 : 0.85)) * 24;
        const shiftY = Math.cos(s.clock * (st.playing ? 1.15 : 0.65)) * 14;
        const tilt = Math.sin(s.clock * 0.7) * 14;
        rimTransform = `translate3d(${shiftX.toFixed(2)}%, ${shiftY.toFixed(2)}%, 0) rotate(${tilt.toFixed(1)}deg)`;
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

      if (st.expanded && !st.showNotifications) {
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
          if (s.sparkTimer >= 0.095 && sparkPathRef.current) {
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
  const lastReportedHeightRef = useRef<number>(44);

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
      setNowMs(Date.now());
      setCurrentTimeStr(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }));
    };
    updateTime();
    const interval = setInterval(updateTime, 10000);
    return () => clearInterval(interval);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem('nova_island_show_lyrics', String(showLyrics));
    } catch {}
  }, [showLyrics]);

  useEffect(() => {
    try {
      localStorage.setItem('nova_island_roman_lyrics', String(useRomanLyrics));
    } catch {}
  }, [useRomanLyrics]);

  useEffect(() => {
    try {
      localStorage.setItem('nova_island_album_glow', String(albumGlowEnabled));
    } catch {}
  }, [albumGlowEnabled]);

  // Poll Away Guard status lightly for the 1-tap island pill
  useEffect(() => {
    let cancelled = false;
    const pollAway = async () => {
      try {
        const r = await fetch('http://127.0.0.1:8000/api/away-mode');
        if (!r.ok) return;
        const d = await r.json();
        if (cancelled) return;
        const st = d?.away_mode || d?.state || d;
        setAwayArmed(Boolean(st?.enabled));
        setAwayEtaIso(st?.eta_at || null);
      } catch {}
    };
    pollAway();
    const id = window.setInterval(pollAway, 15000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, []);

  // Extract 3 vibrant dominant colors from current album art thumbnail
  useEffect(() => {
    const thumb = currentMedia?.thumbnail;
    if (!thumb || !albumGlowEnabled) {
      setAlbumPalette(null);
      return;
    }
    let cancelled = false;
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      if (cancelled) return;
      try {
        const canvas = document.createElement('canvas');
        canvas.width = 16;
        canvas.height = 16;
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        ctx.drawImage(img, 0, 0, 16, 16);
        const data = ctx.getImageData(0, 0, 16, 16).data;
        const buckets: Record<number, { r: number; g: number; b: number; w: number }> = {};
        for (let i = 0; i < data.length; i += 4) {
          const r = data[i];
          const g = data[i + 1];
          const b = data[i + 2];
          const mx = Math.max(r, g, b);
          const mn = Math.min(r, g, b);
          const sat = mx === 0 ? 0 : (mx - mn) / mx;
          const lum = (mx + mn) / 2;
          if (lum < 28 || lum > 235) continue;
          const key = ((r >> 5) << 6) | ((g >> 5) << 3) | (b >> 5);
          const weight = 0.25 + sat * 2.5;
          if (!buckets[key]) buckets[key] = { r: 0, g: 0, b: 0, w: 0 };
          buckets[key].r += r * weight;
          buckets[key].g += g * weight;
          buckets[key].b += b * weight;
          buckets[key].w += weight;
        }
        const sorted = Object.values(buckets)
          .sort((a, b) => b.w - a.w)
          .slice(0, 3)
          .map((bk) => {
            const rr = Math.round(bk.r / bk.w);
            const gg = Math.round(bk.g / bk.w);
            const bb = Math.round(bk.b / bk.w);
            return `rgb(${rr}, ${gg}, ${bb})`;
          });
        if (sorted.length >= 1) {
          setAlbumPalette([sorted[0], sorted[1] || sorted[0], sorted[2] || sorted[1] || sorted[0]]);
        } else {
          setAlbumPalette(null);
        }
      } catch {
        setAlbumPalette(null);
      }
    };
    img.onerror = () => {
      if (!cancelled) setAlbumPalette(null);
    };
    img.src = thumb;
    return () => {
      cancelled = true;
    };
  }, [currentMedia?.thumbnail, albumGlowEnabled]);

  const handleToggleAwayGuard = async () => {
    try {
      if (awayArmed) {
        const r = await fetch('http://127.0.0.1:8000/api/away-mode/return', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        if (r.ok) {
          setAwayArmed(false);
          setAwayEtaIso(null);
          setRecentResponse('Away Guard disarmed — welcome back, Boss.');
        }
      } else {
        const r = await fetch('http://127.0.0.1:8000/api/away-mode/enable', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ note: 'Quick-armed from Dynamic Island', eta_minutes: 30, armed_guard: true }),
        });
        if (r.ok) {
          const d = await r.json().catch(() => ({}));
          const st = d?.away_mode || d?.state || d;
          setAwayArmed(true);
          setAwayEtaIso(st?.eta_at || new Date(Date.now() + 30 * 60000).toISOString());
          setRecentResponse('Away Guard armed for 30 min.');
        }
      }
    } catch {}
  };

  const handleToggleFocusTimer = () => {
    if (focusEndsAt && focusEndsAt > Date.now()) {
      setFocusEndsAt(null);
      setRecentResponse('Focus timer cleared.');
    } else {
      setFocusEndsAt(Date.now() + 25 * 60 * 1000);
      setRecentResponse('25m Focus timer started.');
    }
  };

  const timerLabel = (() => {
    if (focusEndsAt && focusEndsAt > nowMs) {
      const s = Math.max(0, Math.floor((focusEndsAt - nowMs) / 1000));
      const mm = String(Math.floor(s / 60)).padStart(2, '0');
      const ss = String(s % 60).padStart(2, '0');
      return `${mm}:${ss}`;
    }
    if (awayArmed && awayEtaIso) {
      const remMin = Math.max(0, Math.ceil((new Date(awayEtaIso).getTime() - nowMs) / 60000));
      return remMin > 0 ? `${remMin}m` : 'ARMED';
    }
    return awayArmed ? 'ARMED' : '';
  })();

  // Fetch synced/plain lyrics whenever the playing track changes
  useEffect(() => {
    if (!currentMedia?.title) {
      lastLyricsKeyRef.current = '';
      setLyricsData(null);
      setLyricsLoading(false);
      return;
    }
    const key = `${currentMedia.title}::${currentMedia.artist || ''}`;
    if (key === lastLyricsKeyRef.current) return;
    lastLyricsKeyRef.current = key;

    const controller = new AbortController();
    setLyricsLoading(true);
    setLyricsData(null);

    const params = new URLSearchParams({
      title: currentMedia.title,
      artist: currentMedia.artist || '',
      duration: String(Math.round(currentMedia.duration || 0)),
    });
    fetch(`http://127.0.0.1:8000/api/system/media/lyrics?${params.toString()}`, {
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (controller.signal.aborted) return;
        setLyricsData(d?.lyrics || null);
      })
      .catch(() => {
        if (!controller.signal.aborted) setLyricsData(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLyricsLoading(false);
      });

    return () => controller.abort();
  }, [currentMedia?.title, currentMedia?.artist, currentMedia?.duration]);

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
    setIslandState('idle', 'SYNCING');
    fetch('http://127.0.0.1:8000/api/messaging/poll?include_existing=true', { method: 'POST' }).catch(() => {});
    setTimeout(() => {
      setIsRefreshing(false);
      setIslandState('idle');
    }, 650);
  };

  // Notification Center Actions
  const handleClearOne = useCallback(
    (id: string, silent = false) => {
      if (!silent) {
        playNotifSound('dismiss', soundProfile, notifSoundEnabled);
      }
      fetch('http://127.0.0.1:8000/api/messaging/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message_id: id }),
      }).catch(() => {});
      dismissHeadsUp(id);
      setExpandedNotifId((prev) => (prev === id ? null : prev));
    },
    [soundProfile, notifSoundEnabled, dismissHeadsUp]
  );

  const handleClearAll = () => {
    if (notificationQueue.length === 0) return;
    playNotifSound('clearAll', soundProfile, notifSoundEnabled);
    setIsClearingAll(true);
    const total = notificationQueue.length;
    setTimeout(() => {
      fetch('http://127.0.0.1:8000/api/messaging/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clear_all: true }),
      }).catch(() => {});
      clearNotifications();
      setExpandedNotifId(null);
      setIsClearingAll(false);
    }, 260 + total * 30);
  };

  const handleSendNotifReply = (item: IncomingMessagePayload, replyText: string) => {
    playNotifSound('send', soundProfile, notifSoundEnabled);
    fetch('http://127.0.0.1:8000/api/messaging/reply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message_id: item.id, reply_text: replyText }),
    }).catch(() => {});
    setRecentResponse(`Replied to ${item.sender}: "${replyText}"`);
  };

  const cycleActiveNotification = (delta: number) => {
    if (notificationQueue.length === 0) return;
    playNotifSound('switch', soundProfile, notifSoundEnabled);
    const curIdx = notificationQueue.findIndex((n) => n.id === expandedNotifId);
    const nextIdx =
      curIdx === -1
        ? delta > 0
          ? 0
          : notificationQueue.length - 1
        : (curIdx + delta + notificationQueue.length) % notificationQueue.length;
    setExpandedNotifId(notificationQueue[nextIdx].id);
  };

  const handleCycleSoundProfile = () => {
    const nextIdx = (soundProfileIdx + 1) % SOUND_PROFILES.length;
    const nextProfile = SOUND_PROFILES[nextIdx];
    setSoundProfileIdx(nextIdx);
    setNotifSoundEnabled(true);
    playNotifSound('incoming', nextProfile, true);
  };

  const handleToggleNotifSound = () => {
    const nextEnabled = !notifSoundEnabled;
    setNotifSoundEnabled(nextEnabled);
    if (nextEnabled) {
      playNotifSound('incoming', soundProfile, true);
    }
  };

  const handleSimulateMessage = async () => {
    const template = SIMULATED_POOL[simCounterRef.current % SIMULATED_POOL.length];
    simCounterRef.current += 1;
    try {
      await fetch('http://127.0.0.1:8000/api/messaging/simulate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(template),
      });
    } catch {}
  };

  const handleAskSummarize = (item: IncomingMessagePayload) => {
    handleDispatch(`Summarize this ${item.platform} alert from ${item.sender}: "${item.message}"`);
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

  const handleCheckPhoneStatus = async (e?: React.MouseEvent) => {
    e?.stopPropagation();
    setIslandState('thinking', 'Checking phone battery & ADB bridge...');
    try {
      const telRes = await fetch('http://127.0.0.1:8000/api/telemetry');
      if (telRes.ok) {
        const tel = await telRes.json();
        if (tel?.phone) {
          setPhoneStats({
            connected: !!tel.phone.connected,
            battery: tel.phone.battery ?? null,
            deviceId: tel.phone.device_id || null,
          });
          if (tel.phone.connected && typeof tel.phone.battery === 'number') {
            setRecentResponse(
              `POCO Connected — Battery: ${tel.phone.battery}% (${tel.phone.device_id || 'ADB Link'})`
            );
          }
        }
      }
    } catch {}
    handleDispatch('what is my phone battery percentage');
  };

  const extraCardHeight =
    (pendingConfirm ? 78 : 0) +
    (proactiveSuggestion ? 78 : 0) +
    (skydiveStatus?.active ? 72 : 0) +
    (recentResponse ? 68 : 0);

  const topExtraLines = notificationQueue
    .slice(0, 3)
    .reduce((sum, n) => {
      const count =
        Array.isArray(n.messages) && n.messages.length > 0
          ? n.messages.length
          : (n.message || '').split('\n').filter((s) => s.trim()).length;
      return sum + Math.max(0, Math.min(count, 6) - 1);
    }, 0);

  const notifBodyEst =
    notificationQueue.length === 0
      ? 425
      : Math.min(
          680,
          298 +
            Math.min(notificationQueue.length, 3) * 78 +
            topExtraLines * 20 +
            (expandedNotifId ? 92 : 0)
        );

  const lyricsExtraHeight =
    !showNotifications && activeTab === 'now-playing' && showLyrics && currentMedia ? 166 : 0;

  const expandedHeight =
    (showNotifications
      ? notifBodyEst
      : activeTab === 'gaming-stats'
      ? 500
      : activeTab === 'colors'
      ? lightingMode === 'rgb'
        ? 545
        : 510
      : 360) + extraCardHeight + lyricsExtraHeight;

  useEffect(() => {
    try {
      if (typeof window !== 'undefined' && (window as any).electronAPI) {
        if (expanded) {
          lastReportedHeightRef.current = expandedHeight;
          (window as any).electronAPI.setIslandExpanded(true, expandedHeight);
        } else {
          lastReportedHeightRef.current = 44;
          (window as any).electronAPI.setIslandExpanded(false, 44);
        }
      }
    } catch {}
    if (expanded && inputRef.current && !recentResponse && !showNotifications) {
      setTimeout(() => inputRef.current?.focus({ preventScroll: true }), 120);
    }
  }, [expanded, expandedHeight, recentResponse, showNotifications]);

  // Measure live Notification Center DOM height so Electron transparent window never clips
  useEffect(() => {
    if (!expanded || !islandShellRef.current) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const measured = Math.ceil(entry.contentRect.height);
        if (measured > 120 && Math.abs(measured - lastReportedHeightRef.current) > 8) {
          lastReportedHeightRef.current = measured;
          try {
            (window as any).electronAPI?.setIslandExpanded?.(true, measured);
          } catch {}
        }
      }
    });
    ro.observe(islandShellRef.current);
    return () => ro.disconnect();
  }, [expanded]);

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
          setShowNotifications(false);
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
      const radius = stateSyncRef.current.expanded ? 28 : 22;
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
  }, [syncIgnoreMouse]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' || (e.altKey && (e.code === 'Space' || e.key === ' '))) {
        e.preventDefault();
        setExpanded(false);
        setRecentResponse(null);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, []);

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

  let activeLyricIdx = -1;
  if (lyricsData?.synced && lyricsData.lines.length > 0) {
    const syncTime = curSecClamped + 0.35;
    for (let i = 0; i < lyricsData.lines.length; i++) {
      if (lyricsData.lines[i].time <= syncTime) {
        activeLyricIdx = i;
      } else {
        break;
      }
    }
  }
  useEffect(() => {
    if (expanded && showLyrics && activeTab === 'now-playing' && !showNotifications && activeLyricRef.current) {
      try {
        activeLyricRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
      } catch {}
    }
  }, [activeLyricIdx, expanded, showLyrics, activeTab, showNotifications]);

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

  const hasNotifs = notificationQueue.length > 0;
  const topNotif = notificationQueue[0] || null;
  const targetWidth = expanded
    ? 536
    : currentMedia
    ? hasNotifs
      ? 408
      : 356
    : hasNotifs
    ? 356
    : 288;

  const ramGbStr = roundTo(telemetry.memory.used_gb || 12.6, 1);

  const buildPatternGradient = (): string => {
    if (albumGlowEnabled && albumPalette && currentMedia) {
      const [a0, a1, a2] = albumPalette;
      return `conic-gradient(from 0deg, ${a0} 0deg, ${a1} 120deg, ${a2} 240deg, ${a0} 360deg)`;
    }
    const c0 = activeColor.hex;
    const c1 = activeColor.secondary;
    const c2 = activeColor.tertiary;
    const m0 = `hsl(${activeColor.baseHue}, 94%, 60%)`;
    const m1 = `hsl(${(activeColor.baseHue + 75) % 360}, 94%, 62%)`;
    const m2 = `hsl(${(activeColor.baseHue + 165) % 360}, 94%, 60%)`;
    const m3 = `hsl(${(activeColor.baseHue + 255) % 360}, 94%, 62%)`;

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
        case 'orbit':
        default:
          return `conic-gradient(from 0deg, ${m0}, ${m1}, ${m2}, ${m3}, ${m0})`;
      }
    }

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
  const wheelBoxClass = isLinearStyle ? 'w-[260%] h-[260%] shrink-0' : 'w-[960px] h-[960px] shrink-0';

  return (
    <div
      className="fixed top-0 left-0 w-full h-full flex justify-center items-start pt-8 pointer-events-none z-[999999] select-none"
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
        @keyframes panelSpringIn {
          0% {
            opacity: 0;
            transform: translateY(8px) scale(0.975);
            filter: blur(5px);
          }
          100% {
            opacity: 1;
            transform: translateY(0) scale(1);
            filter: blur(0px);
          }
        }
        @keyframes notifCardCascade {
          0% {
            opacity: 0;
            transform: translateY(10px) scale(0.97);
          }
          100% {
            opacity: 1;
            transform: translateY(0) scale(1);
          }
        }
        @keyframes notifArriveSpring {
          0% {
            opacity: 0;
            transform: translateY(-16px) scale(0.92);
            filter: blur(4px);
          }
          65% {
            opacity: 1;
            transform: translateY(2px) scale(1.012);
            filter: blur(0px);
          }
          100% {
            opacity: 1;
            transform: translateY(0) scale(1);
            filter: blur(0px);
          }
        }
        .animate-shimmer { animation: shimmerSlide 2.6s ease-in-out infinite; }
        .animate-panel-spring { animation: panelSpringIn 320ms cubic-bezier(0.22, 1, 0.36, 1) both; }
        .animate-notif-cascade { animation: notifCardCascade 360ms cubic-bezier(0.22, 1, 0.36, 1) both; }
        .animate-notif-arrive { animation: notifArriveSpring 420ms cubic-bezier(0.22, 1, 0.36, 1) both; }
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
        .no-scrollbar::-webkit-scrollbar {
          display: none;
        }
        .no-scrollbar {
          -ms-overflow-style: none;
          scrollbar-width: none;
        }
        .ada-thin-scroll::-webkit-scrollbar {
          width: 3px;
        }
        .ada-thin-scroll::-webkit-scrollbar-track {
          background: transparent;
        }
        .ada-thin-scroll::-webkit-scrollbar-thumb {
          background: rgba(255, 255, 255, 0.18);
          border-radius: 9999px;
        }
        .ada-thin-scroll::-webkit-scrollbar-thumb:hover {
          background: rgba(255, 255, 255, 0.34);
        }
      `}</style>

      {/* GPU-Composited Outer Morph Shell */}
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
          'transition-[width,border-radius,transform] duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]',
          confirmPulse ? 'scale-[1.008]' : 'scale-100'
        )}
        style={{
          width: targetWidth,
          minHeight: expanded ? undefined : 44,
          borderRadius: expanded ? 28 : 22,
          transform: 'translateZ(0)',
          willChange: 'width, border-radius, transform',
        }}
      >
        {/* LAYER 1: OUTER DIFFUSED AMBIENT GLOW HALO */}
        <div
          ref={outerGlowWrapperRef}
          className={clsx(
            'pointer-events-none absolute -inset-[7px] flex items-center justify-center transition-all duration-300',
            expanded ? 'rounded-[34px]' : 'rounded-full'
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
              expanded ? 'rounded-[32px]' : 'rounded-full'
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
            'pointer-events-none absolute -inset-[2px] overflow-hidden flex items-center justify-center transition-all duration-300',
            expanded ? 'rounded-[30px]' : 'rounded-full'
          )}
          style={{ opacity: Math.max(0.24, (intensity / 100) * 0.94) }}
        >
          <div
            ref={rgbWheelRef}
            className={clsx(wheelBoxClass, 'blur-[0.6px]')}
            style={{ willChange: 'transform, filter', background: rimGradient }}
          />
        </div>

        {/* DEEP OLED PILL / PANEL SHELL */}
        <div
          className={clsx(
            'relative w-full overflow-hidden flex flex-col justify-between',
            expanded ? 'rounded-[28px]' : 'rounded-full h-[44px]'
          )}
          style={{
            background: 'linear-gradient(180deg, rgba(16, 18, 26, 0.96) 0%, rgba(7, 8, 13, 0.98) 100%)',
            boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.2), inset 0 0 0 1px rgba(255,255,255,0.09), 0 6px 14px -4px rgba(0,0,0,0.48)',
          }}
        >
          {/* Specular Cursor Glass Sheen */}
          <div ref={sheenRef} className="pointer-events-none absolute inset-0 transition-opacity duration-200 opacity-0" />

          {/* ================= 1. COLLAPSED APPLE PILL ================= */}
          {!expanded ? (
            <div
              onClick={() => {
                setShowNotifications(false);
                setExpanded(true);
              }}
              className="w-full h-[44px] px-3.5 flex items-center justify-between gap-2.5 relative z-10 cursor-pointer"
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
                ) : topNotif ? (
                  <NotificationAppIcon platform={topNotif.platform} pkg={topNotif.pkg} size="xs" />
                ) : skydiveStatus?.active ? (
                  <img
                    src="./agents/dimitrescu.jpg"
                    alt="DIMITRESCU"
                    draggable={false}
                    className="w-6 h-6 rounded-full object-cover object-top ring-1 ring-amber-400/70 shrink-0"
                  />
                ) : (
                  <img
                    src="./agents/ada.jpg"
                    alt="ADA"
                    draggable={false}
                    className={clsx(
                      'w-6 h-6 rounded-full object-cover object-top shrink-0 ring-1',
                      isVoiceActive ? 'ring-emerald-400 shadow-[0_0_8px_#34d399]' : 'ring-rose-400/70'
                    )}
                  />
                )}

                <span className="text-[12px] font-semibold text-white truncate tracking-tight">
                  {currentMedia
                    ? currentMedia.title
                    : topNotif
                    ? topNotif.sender
                    : skydiveStatus?.active
                    ? `DIMITRESCU • ${skydiveStatus.target_app || skydiveStatus.mode}`
                    : activeTab === 'gaming-stats'
                    ? `${telemetry.display.hz || 144}Hz • ${telemetry.gpu.temp}°C • RTX 3050`
                    : 'ADA • NEURAL LINK'}
                </span>
              </div>

              <div className="flex items-center gap-2 shrink-0" style={{ WebkitAppRegion: 'no-drag' } as any}>
                {skydiveStatus?.active && (
                  <button
                    type="button"
                    onClick={async (e) => {
                      e.stopPropagation();
                      try {
                        await fetch('http://127.0.0.1:8000/api/skydive/stop', { method: 'POST' });
                      } catch {}
                      setSkydiveStatus(null);
                    }}
                    title="Emergency Stop Skydive (Esc×2)"
                    className="px-2 py-0.5 rounded-full bg-rose-500/25 hover:bg-rose-500/45 border border-rose-400/50 text-[10px] font-semibold text-rose-100 cursor-pointer transition-colors"
                  >
                    Stop
                  </button>
                )}
                {hasNotifs && (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setExpanded(true);
                      setShowNotifications(true);
                    }}
                    title="Open Notification Center"
                    className="flex items-center gap-1.5 pl-1.5 pr-2 py-0.5 rounded-full bg-white/[0.09] hover:bg-white/[0.16] border border-white/[0.12] transition-colors cursor-pointer"
                  >
                    <div className="flex items-center -space-x-1">
                      {notificationQueue.slice(0, 3).map((n) => (
                        <NotificationAppIcon key={n.id} platform={n.platform} pkg={n.pkg} size="xs" />
                      ))}
                    </div>
                    <span className="text-[10.5px] font-semibold text-white/90 tabular-nums">
                      {notificationQueue.reduce((sum, n) => {
                        const cnt =
                          Array.isArray(n.messages) && n.messages.length > 0
                            ? n.messages.length
                            : (n.message || '').split('\n').filter((s) => s.trim()).length;
                        return sum + Math.max(1, cnt);
                      }, 0)}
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
                    {!hasNotifs && (
                      <span className="text-[9px] font-medium px-1.5 py-0.5 rounded-md bg-white/[0.08] text-white/55 border border-white/[0.06]">
                        Alt+Space
                      </span>
                    )}
                  </>
                )}
              </div>
            </div>
          ) : (
            /* ================= 2. EXPANDED LIQUID GLASS PANEL ================= */
            <div className="relative z-10 px-4 sm:px-5 pt-2.5 pb-3.5 flex flex-col gap-3" style={{ WebkitAppRegion: 'no-drag' } as any}>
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
                <div className="relative grid grid-cols-3 p-1 rounded-full bg-white/[0.05] border border-white/[0.07] w-[264px] shrink-0">
                  {!showNotifications && (
                    <div
                      className={clsx(
                        'pointer-events-none absolute top-1 bottom-1 w-[calc(33.333%-3px)] rounded-full bg-white/[0.15] shadow-[inset_0_1px_0_rgba(255,255,255,0.24)] transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]',
                        activeTab === 'gaming-stats'
                          ? 'translate-x-full'
                          : activeTab === 'colors'
                          ? 'translate-x-[200%]'
                          : 'translate-x-0'
                      )}
                      style={{ left: '4px' }}
                    />
                  )}
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setShowNotifications(false);
                      setActiveTab('now-playing');
                    }}
                    className={clsx(
                      'relative z-10 flex items-center justify-center gap-1 py-1.5 rounded-full text-[11px] font-semibold tracking-tight transition-colors cursor-pointer whitespace-nowrap',
                      !showNotifications && activeTab === 'now-playing' ? 'text-white' : 'text-white/50 hover:text-white/85'
                    )}
                  >
                    <Music className="w-3.5 h-3.5 shrink-0" />
                    <span>Playing</span>
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setShowNotifications(false);
                      setActiveTab('gaming-stats');
                    }}
                    className={clsx(
                      'relative z-10 flex items-center justify-center gap-1 py-1.5 rounded-full text-[11px] font-semibold tracking-tight transition-colors cursor-pointer whitespace-nowrap',
                      !showNotifications && activeTab === 'gaming-stats' ? 'text-white' : 'text-white/50 hover:text-white/85'
                    )}
                  >
                    <Activity className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                    <span>Stats</span>
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setShowNotifications(false);
                      setActiveTab('colors');
                    }}
                    className={clsx(
                      'relative z-10 flex items-center justify-center gap-1 py-1.5 rounded-full text-[11px] font-semibold tracking-tight transition-colors cursor-pointer whitespace-nowrap',
                      !showNotifications && activeTab === 'colors' ? 'text-white' : 'text-white/50 hover:text-white/85'
                    )}
                  >
                    <Palette className="w-3.5 h-3.5 text-cyan-300 shrink-0" />
                    <span>Colors</span>
                  </button>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setShowNotifications((prev) => !prev);
                    }}
                    title="Notification Center"
                    className={clsx(
                      'relative w-8 h-8 rounded-full flex items-center justify-center border transition-all cursor-pointer active:scale-90',
                      showNotifications
                        ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200 shadow-[0_0_14px_rgba(52,211,153,0.28)]'
                        : 'bg-white/[0.04] border-white/[0.08] text-white/65 hover:text-white hover:bg-white/[0.1]'
                    )}
                  >
                    <Bell className="w-3.5 h-3.5" />
                    {notificationQueue.length > 0 && (
                      <span className="absolute -top-1 -right-1 min-w-[16px] h-[16px] px-1 rounded-full bg-emerald-400 text-[#05080f] text-[9.5px] font-extrabold leading-none flex items-center justify-center ring-2 ring-[#0b0d14] shadow-[0_0_8px_#34d399] tabular-nums">
                        {notificationQueue.length > 9 ? '9+' : notificationQueue.length}
                      </span>
                    )}
                  </button>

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
                      setShowLyrics((s) => !s);
                    }}
                    title="Toggle Live Lyrics"
                    className={clsx(
                      'w-8 h-8 rounded-full flex items-center justify-center border transition-all cursor-pointer active:scale-90',
                      showLyrics
                        ? 'bg-cyan-500/20 border-cyan-400/45 text-cyan-200'
                        : 'bg-white/[0.04] border-white/[0.08] text-white/60 hover:text-white hover:bg-white/[0.1]'
                    )}
                  >
                    <AlignLeft className="w-3.5 h-3.5" />
                  </button>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setExpanded(false);
                    }}
                    title="Collapse to Pill (Esc)"
                    className="w-8 h-8 rounded-full flex items-center justify-center bg-white/[0.04] border border-white/[0.08] text-white/60 hover:text-white hover:bg-white/[0.1] transition-all cursor-pointer active:scale-90"
                  >
                    <ChevronUp className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {/* MAIN BODY: NOTIFICATION CENTER | NOW PLAYING | GAMING & STATS */}
              <div
                key={showNotifications ? 'panel-notifications' : `panel-${activeTab}`}
                className="animate-panel-spring"
              >
                {showNotifications ? (
                  /* ================= APPLE iOS 18 / macOS SEQUOIA NOTIFICATION CENTER ================= */
                  <div className="flex flex-col gap-2.5">
                    <div className="flex items-center justify-between gap-2 px-0.5">
                      <div className="flex items-center gap-2 min-w-0">
                        <h2 className="text-[13px] font-semibold text-white/90 tracking-tight">
                          Notifications
                        </h2>
                        <span className="px-1.5 py-0.5 rounded-full bg-white/[0.09] text-[10.5px] font-semibold text-white/80 tabular-nums leading-none">
                          {notificationQueue.length}
                        </span>
                        <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-white/45 truncate">
                          <span
                            className={clsx(
                              'w-1.5 h-1.5 rounded-full shrink-0',
                              phoneStats.connected ? 'bg-emerald-400 shadow-[0_0_6px_#34d399]' : 'bg-amber-400/70'
                            )}
                          />
                          {phoneStats.connected ? 'POCO X6 Neo' : 'POCO Offline'}
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        {/* Notification Sound Toggle + Tone Switcher Pill */}
                        <div className="flex items-center p-0.5 rounded-full bg-white/[0.06] border border-white/[0.08]">
                          <button
                            type="button"
                            onClick={handleToggleNotifSound}
                            title={notifSoundEnabled ? 'Mute notification sounds' : 'Unmute notification sounds'}
                            aria-label={notifSoundEnabled ? 'Mute notification sounds' : 'Unmute notification sounds'}
                            className={clsx(
                              'w-5 h-5 rounded-full flex items-center justify-center transition-all cursor-pointer active:scale-90',
                              notifSoundEnabled
                                ? 'text-emerald-300 hover:bg-white/[0.12]'
                                : 'text-white/35 hover:text-white/70 hover:bg-white/[0.1]'
                            )}
                          >
                            {notifSoundEnabled ? <Volume2 className="w-3 h-3" /> : <VolumeX className="w-3 h-3" />}
                          </button>
                          <button
                            type="button"
                            onClick={handleCycleSoundProfile}
                            title="Click to switch & preview notification chime"
                            className={clsx(
                              'px-1.5 py-0.5 rounded-full text-[10px] font-medium transition-all cursor-pointer active:scale-95',
                              notifSoundEnabled
                                ? 'text-white/80 hover:text-white hover:bg-white/[0.12]'
                                : 'text-white/35 hover:text-white/70'
                            )}
                          >
                            {soundProfile}
                          </button>
                        </div>

                        {notificationQueue.length > 1 && (
                          <div className="flex items-center p-0.5 rounded-full bg-white/[0.06] border border-white/[0.08]">
                            <button
                              type="button"
                              onClick={() => cycleActiveNotification(-1)}
                              title="Previous notification"
                              aria-label="Previous notification"
                              className="w-5 h-5 rounded-full flex items-center justify-center text-white/60 hover:text-white hover:bg-white/[0.12] transition-all cursor-pointer active:scale-90"
                            >
                              <ChevronUp className="w-3 h-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => cycleActiveNotification(1)}
                              title="Next notification"
                              aria-label="Next notification"
                              className="w-5 h-5 rounded-full flex items-center justify-center text-white/60 hover:text-white hover:bg-white/[0.12] transition-all cursor-pointer active:scale-90"
                            >
                              <ChevronDown className="w-3 h-3" />
                            </button>
                          </div>
                        )}

                        <button
                          type="button"
                          onClick={handleClearAll}
                          disabled={notificationQueue.length === 0}
                          className={clsx(
                            'px-2.5 py-1 rounded-full text-[11px] font-medium border transition-all cursor-pointer shrink-0',
                            notificationQueue.length === 0
                              ? 'bg-white/[0.03] border-white/[0.05] text-white/25 cursor-not-allowed'
                              : 'bg-white/[0.08] hover:bg-white/[0.16] border-white/[0.08] text-white/75 hover:text-white active:scale-95'
                          )}
                        >
                          Clear All
                        </button>
                      </div>
                    </div>

                    {notificationQueue.length > 0 ? (
                      <div className="ada-thin-scroll max-h-[390px] overflow-y-auto -mr-2.5 pr-2.5">
                        {notificationQueue.map((item, idx) => (
                          <NotificationCard
                            key={item.id}
                            item={item}
                            timeLabel={formatRelativeTime(item.timestamp, nowMs)}
                            index={idx}
                            isExpanded={expandedNotifId === item.id}
                            hasAnyExpanded={Boolean(expandedNotifId)}
                            isNewlyAdded={item.id === lastAddedNotifId}
                            isClearingAll={isClearingAll}
                            onToggleExpand={(id) => {
                              playNotifSound('switch', soundProfile, notifSoundEnabled);
                              setExpandedNotifId((prev) => (prev === id ? null : id));
                            }}
                            onClear={handleClearOne}
                            onSendReply={handleSendNotifReply}
                            onAskSummarize={handleAskSummarize}
                          />
                        ))}
                      </div>
                    ) : (
                      <div className="py-8 px-4 flex flex-col items-center justify-center text-center gap-2.5">
                        <div
                          className="w-11 h-11 rounded-full bg-white/[0.07] border border-white/[0.1] flex items-center justify-center"
                          style={{ boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.14)' }}
                        >
                          <Bell className="w-5 h-5 text-white/55" />
                        </div>
                        <div>
                          <p className="text-[13.5px] font-semibold text-white/90 tracking-tight">
                            All caught up
                          </p>
                          <p className="text-[11.5px] text-white/45 mt-0.5">
                            {phoneStats.connected
                              ? 'No unread notifications from POCO X6 Neo'
                              : 'Turn on Wireless Debugging to mirror phone notifications'}
                          </p>
                        </div>
                        <div className="mt-1 flex items-center gap-2">
                          <button
                            type="button"
                            onClick={handleSimulateMessage}
                            className="px-3 py-1 rounded-full bg-white/[0.08] hover:bg-white/[0.16] border border-white/[0.1] text-[11px] font-medium text-white/80 hover:text-white transition-all cursor-pointer active:scale-95"
                          >
                            Simulate Test Alert
                          </button>
                          <button
                            type="button"
                            onClick={handleRefresh}
                            className="px-3 py-1 rounded-full bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-400/30 text-[11px] font-medium text-emerald-200 transition-all cursor-pointer active:scale-95"
                          >
                            Sync Phone
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                ) : activeTab === 'now-playing' ? (
                  /* ================= TAB 1: NOW PLAYING ================= */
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

                    {/* Live Synced Lyrics Card */}
                    {showLyrics && currentMedia && (
                      <div
                        className="rounded-2xl px-3.5 py-2.5 flex flex-col gap-1.5"
                        style={{
                          background: 'rgba(255, 255, 255, 0.035)',
                          border: '1px solid rgba(255, 255, 255, 0.07)',
                        }}
                      >
                        <div className="flex items-center justify-between text-[10px] font-semibold tracking-wider text-white/50 uppercase">
                          <span className="flex items-center gap-1.5">
                            <AlignLeft className="w-3 h-3 text-cyan-300" />
                            <span>
                              {lyricsData?.synced
                                ? 'Live Lyrics'
                                : lyricsData?.found && !lyricsData?.instrumental
                                ? 'Lyrics (Unsynced)'
                                : 'Lyrics'}
                            </span>
                          </span>
                          <div className="flex items-center gap-1.5">
                            {lyricsData?.has_devanagari && (
                              <button
                                type="button"
                                onClick={() => setUseRomanLyrics((v) => !v)}
                                title="Toggle Hinglish (Romanized) / Devanagari lyrics"
                                className={clsx(
                                  'px-1.5 py-0.5 rounded-md text-[9.5px] font-semibold border cursor-pointer transition-all normal-case',
                                  useRomanLyrics
                                    ? 'bg-cyan-500/25 border-cyan-400/50 text-cyan-100'
                                    : 'bg-white/[0.06] border-white/10 text-white/65 hover:text-white'
                                )}
                              >
                                {useRomanLyrics ? 'हिं' : 'EN'}
                              </button>
                            )}
                            {lyricsData?.synced && (
                              <span className="text-[9.5px] normal-case font-normal text-white/35">
                                Click any line to seek
                              </span>
                            )}
                          </div>
                        </div>

                        {lyricsLoading ? (
                          <div className="py-3 text-center text-[12px] text-white/45">
                            Finding lyrics for {currentMedia.title}...
                          </div>
                        ) : lyricsData?.instrumental ? (
                          <div className="py-3 text-center text-[12px] text-white/55">
                            ♪ Instrumental track
                          </div>
                        ) : lyricsData?.synced && lyricsData.lines.length > 0 ? (
                          <div className="max-h-[140px] overflow-y-auto cyber-scrollbar flex flex-col gap-1.5 pr-1 scroll-smooth">
                            {(useRomanLyrics && lyricsData.has_devanagari && lyricsData.roman_lines?.length
                              ? lyricsData.roman_lines
                              : lyricsData.lines
                            ).map((line, idx) => {
                              const isActive = idx === activeLyricIdx;
                              const isPast = activeLyricIdx >= 0 && idx < activeLyricIdx;
                              const isNext = activeLyricIdx >= 0 && idx === activeLyricIdx + 1;
                              return (
                                <button
                                  key={`${line.time}-${idx}`}
                                  type="button"
                                  ref={isActive ? activeLyricRef : undefined}
                                  onClick={() => handleSeek(line.time / Math.max(1, totalDur))}
                                  className={clsx(
                                    'text-left leading-snug rounded-lg px-2.5 py-1 transition-all duration-200 cursor-pointer',
                                    isActive
                                      ? 'text-[14.5px] font-semibold text-white bg-white/[0.08]'
                                      : isNext
                                      ? 'text-[12.5px] font-medium text-white/55 hover:text-white/85'
                                      : isPast
                                      ? 'text-[12px] text-white/30 hover:text-white/65'
                                      : 'text-[12px] text-white/35 hover:text-white/70'
                                  )}
                                  style={
                                    isActive
                                      ? { textShadow: '0 0 14px rgba(56,189,248,0.45)' }
                                      : undefined
                                  }
                                >
                                  {line.text}
                                </button>
                              );
                            })}
                          </div>
                        ) : lyricsData?.plain_lines && lyricsData.plain_lines.length > 0 ? (
                          <div className="max-h-[140px] overflow-y-auto cyber-scrollbar flex flex-col gap-1.5 pr-1">
                            {(useRomanLyrics && lyricsData.has_devanagari && lyricsData.roman_plain_lines?.length
                              ? lyricsData.roman_plain_lines
                              : lyricsData.plain_lines
                            ).map((ln, idx) => (
                              <div key={idx} className="text-[12.5px] leading-snug text-white/70 px-1.5">
                                {ln}
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div className="py-3 text-center text-[12px] text-white/40">
                            No lyrics found for this track
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ) : activeTab === 'colors' ? (
                  /* ================= TAB 3: COLOR & LIGHTING SETTINGS ================= */
                  <div className="flex flex-col gap-3">
                    <div
                      className="rounded-2xl px-3.5 py-1 divide-y divide-white/[0.06]"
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

                        <div className="py-1.5 flex items-center justify-between gap-2">
                          <span className="text-[10px] font-medium text-white/50 uppercase tracking-wider">Album-Art Glow</span>
                          <button
                            type="button"
                            onClick={() => setAlbumGlowEnabled((v) => !v)}
                            className={clsx(
                              'px-2.5 py-0.5 rounded-full text-[10px] font-semibold border cursor-pointer transition-all',
                              albumGlowEnabled
                                ? 'bg-emerald-500/20 border-emerald-400/45 text-emerald-100'
                                : 'bg-white/[0.05] border-white/10 text-white/50 hover:text-white/80'
                            )}
                          >
                            {albumGlowEnabled ? (albumPalette ? 'Matched Art' : 'On (Waiting Art)') : 'Off'}
                          </button>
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
                                    'w-4 h-4 rounded-full transition-transform cursor-pointer hover:scale-110',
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
                  </div>
                ) : (
                  /* ================= TAB 2: 2x2 APPLE BENTO GAMING & REAL STATS GRID ================= */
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
              </div>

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

              {/* SKYDIVE ACTIVE LIVE CONTROL BAR */}
              {skydiveStatus?.active && (
                <div className="w-full p-2.5 rounded-2xl bg-rose-500/15 border border-rose-400/40 flex flex-col gap-1.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-rose-200 font-semibold flex items-center gap-1.5">
                      <Activity className="w-3.5 h-3.5 text-rose-400 animate-pulse shrink-0" />
                      DIMITRESCU • Skydive ({skydiveStatus.target_app || skydiveStatus.mode})
                    </span>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await fetch('http://127.0.0.1:8000/api/skydive/stop', { method: 'POST' });
                        } catch {}
                        setSkydiveStatus(null);
                      }}
                      className="px-2.5 py-1 rounded-lg bg-rose-500/30 hover:bg-rose-500/50 border border-rose-400/60 text-rose-100 font-medium cursor-pointer"
                    >
                      Stop (Esc×2)
                    </button>
                  </div>
                  {skydiveStatus.last_action && (
                    <div className="text-white/85 text-[11px] leading-snug truncate">{skydiveStatus.last_action}</div>
                  )}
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
                  {
                    label: awayArmed ? (timerLabel ? `Away ${timerLabel}` : 'Away ON') : 'Away',
                    icon: Shield,
                    iconColor: awayArmed ? 'text-emerald-300' : 'text-amber-300',
                    hover: awayArmed ? 'border-emerald-400/50 bg-emerald-500/[0.16]' : 'hover:border-amber-400/45 hover:bg-amber-400/[0.12]',
                    action: () => handleToggleAwayGuard(),
                  },
                  {
                    label: focusEndsAt && focusEndsAt > nowMs ? timerLabel : 'Focus 25m',
                    icon: Sparkles,
                    iconColor: focusEndsAt && focusEndsAt > nowMs ? 'text-fuchsia-300' : 'text-indigo-300',
                    hover: focusEndsAt && focusEndsAt > nowMs ? 'border-fuchsia-400/50 bg-fuchsia-500/[0.16]' : 'hover:border-indigo-400/45 hover:bg-indigo-400/[0.12]',
                    action: () => handleToggleFocusTimer(),
                  },
                  {
                    label: phoneStats.connected ? `Phone ${phoneStats.battery ?? 80}%` : 'Phone',
                    icon: BatteryCharging,
                    iconColor: 'text-emerald-400',
                    hover: 'hover:border-emerald-400/45 hover:bg-emerald-400/[0.12]',
                    action: () => handleCheckPhoneStatus(),
                  },
                  { label: 'Message', icon: MessageSquare, iconColor: 'text-sky-400', hover: 'hover:border-sky-400/45 hover:bg-sky-400/[0.12]', action: () => { setInputValue('msg '); inputRef.current?.focus(); } },
                  { label: 'Lock', icon: Shield, iconColor: 'text-rose-400', hover: 'hover:border-rose-400/50 hover:bg-rose-500/[0.16]', action: () => handleDispatch('lock my laptop') },
                ].map((pill) => {
                  const Icon = pill.icon;
                  return (
                    <button
                      key={pill.label}
                      type="button"
                      onClick={pill.action}
                      className={clsx(
                        'flex items-center justify-center gap-1 py-1.5 px-1 rounded-xl bg-white/[0.04] border border-white/[0.075] text-[9.5px] font-medium text-white/85 whitespace-nowrap transition-all cursor-pointer active:scale-95',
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
          )}
        </div>
      </div>
    </div>
  );
};
