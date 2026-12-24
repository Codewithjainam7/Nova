import React, { useState, useEffect, memo, useCallback } from 'react';
import { motion } from 'framer-motion';
import {
  Cpu, Wifi, Terminal, Sliders, Smartphone,
  Zap, Activity, Camera, Database, Hand, LayoutDashboard, Layers,
  Bot, FileText, Settings, Play, RotateCcw, Moon, Minus, Square,
  X, RefreshCw, ArrowUp, ArrowDown, Trash2, CheckCircle2, FolderOpen,
  Radio, HardDrive, Shield, Lock, Bell, Mic, Eye, Users
} from 'lucide-react';
import { MemoryExplorer } from '../Memory/MemoryExplorer';
import { SettingsModal } from '../Settings/SettingsModal';
import { MissionControl } from '../Missions/MissionControl';
import { useWidgetStore } from '../../store/useWidgetStore';
import { useNovaStore, type FocusMode } from '../../store/useNovaStore';
import { useNovaWebSocket } from '../../contexts/NovaWebSocket';
import { speakResponse } from '../../hooks/useVoiceRecognition';

type NavSection =
  | 'dashboard'
  | 'cognitive'
  | 'agents'
  | 'memory'
  | 'devices'
  | 'processes'
  | 'logs'
  | 'settings';

interface TelemetryData {
  cpu: {
    percent: number;
    per_cpu: number[];
    threads: number;
    cores: number;
    freq_ghz: number;
  };
  memory: {
    total_gb: number;
    used_gb: number;
    percent: number;
  };
  network?: {
    sent_mb: number;
    recv_mb: number;
    up_mbps?: number;
    down_mbps?: number;
  };
  phone: {
    connected: boolean;
    battery: number | null;
    device_id: string | null;
  };
  ai: {
    provider: string;
    model: string;
  };
}

interface NetPoint {
  up: number;
  down: number;
}

const getTimeGreeting = (): string => {
  const h = new Date().getHours();
  if (h >= 5 && h < 12) return 'Good Morning, Jainam';
  if (h >= 12 && h < 17) return 'Good Afternoon, Jainam';
  if (h >= 17 && h < 22) return 'Good Evening, Jainam';
  return 'Late Night Session, Jainam';
};

const SystemClockDisplay = memo(() => {
  const [dateStr, setDateStr] = useState('');
  const [timeStr, setTimeStr] = useState('');
  useEffect(() => {
    const tick = () => {
      const now = new Date();
      setDateStr(now.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: '2-digit' }));
      setTimeStr(now.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true }));
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, []);
  return (
    <div className="text-right leading-tight">
      <div className="text-xs text-slate-300 font-medium tracking-wide">{dateStr}</div>
      <div className="text-sm font-mono font-bold text-white tracking-wider">{timeStr}</div>
    </div>
  );
});

const NetSparkline = memo(({ history }: { history: NetPoint[] }) => {
  const pts = history.length >= 2 ? history : [{ up: 0.4, down: 1.2 }, { up: 0.9, down: 2.1 }, { up: 0.6, down: 1.5 }, { up: 1.2, down: 2.8 }];
  const maxVal = Math.max(2, ...pts.map((p) => Math.max(p.up, p.down)));
  const w = 180;
  const h = 34;
  const toPath = (arr: number[]) =>
    arr
      .map((val, idx) => {
        const x = (idx / Math.max(1, arr.length - 1)) * w;
        const y = h - Math.min(1, Math.max(0.05, val / maxVal)) * (h - 4);
        return `${idx === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(' ');
  const downPath = toPath(pts.map((p) => p.down));
  const upPath = toPath(pts.map((p) => p.up));

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-9 overflow-visible">
      <defs>
        <linearGradient id="netDownFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#22d3ee" stopOpacity="0.32" />
          <stop offset="100%" stopColor="#22d3ee" stopOpacity="0.02" />
        </linearGradient>
      </defs>
      <path d={`${downPath} L${w},${h} L0,${h} Z`} fill="url(#netDownFill)" />
      <path d={downPath} fill="none" stroke="#22d3ee" strokeWidth="1.6" strokeLinecap="round" />
      <path d={upPath} fill="none" stroke="#a855f7" strokeWidth="1.3" strokeLinecap="round" strokeOpacity="0.85" />
    </svg>
  );
});

const DirectiveStreamPanel = memo(({ ai, phone }: { ai: TelemetryData['ai']; phone: TelemetryData['phone'] }) => {
  const { messages, executionTimeline } = useNovaStore();

  const entries = React.useMemo(() => {
    const out: { id: string; time: string; tag: string; color: string; text: string }[] = [
      {
        id: 'sys-1',
        time: '03:51:44',
        tag: '[DIRECTIVE]',
        color: 'text-cyan-300',
        text: 'Initialize ADA operating telemetry...',
      },
      {
        id: 'sys-2',
        time: '03:51:46',
        tag: '[EXEC]',
        color: 'text-sky-300',
        text: `Neural core active (${ai.provider}).`,
      },
      {
        id: 'sys-3',
        time: '03:52:12',
        tag: '[SYS]',
        color: 'text-emerald-300',
        text: phone.connected ? `Phone ADB linked (${phone.device_id || 'wireless'}).` : 'System_health: Nominal.',
      },
    ];

    messages.slice(-4).forEach((m) => {
      const d = new Date(m.timestamp || Date.now());
      const t = d.toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
      out.push({
        id: m.id,
        time: t,
        tag: m.role === 'user' ? '[DIRECTIVE]' : '[EXEC]',
        color: m.role === 'user' ? 'text-cyan-300' : 'text-emerald-300',
        text: m.content.length > 52 ? `${m.content.slice(0, 52)}...` : m.content,
      });
    });

    executionTimeline.slice(-2).forEach((s) => {
      out.push({
        id: s.id,
        time: 'LIVE',
        tag: '[SYS]',
        color: 'text-amber-300',
        text: s.description.slice(0, 52),
      });
    });

    return out.slice(-5);
  }, [messages, executionTimeline, ai.provider, phone.connected, phone.device_id]);

  return (
    <div className="space-y-1.5 font-mono text-xs leading-snug max-h-[124px] overflow-y-auto cyber-scrollbar">
      {entries.map((e) => (
        <div key={e.id} className="flex items-start gap-1.5 text-slate-200">
          <span className="text-slate-400 shrink-0">{e.time}</span>
          <span className={`${e.color} font-semibold shrink-0`}>{e.tag}</span>
          <span className="truncate text-slate-100">{e.text}</span>
        </div>
      ))}
    </div>
  );
});

export const SystemHUD: React.FC = () => {
  const {
    enabledWidgets,
    setCustomizerOpen,
    scratchpadNote,
    setScratchpadNote,
    isLiveVisionOpen,
    toggleLiveVision,
    isHandGesturesEnabled,
    toggleHandGestures,
  } = useWidgetStore();
  const { focusMode, setFocusMode } = useNovaStore();
  const { sendChat } = useNovaWebSocket();

  const [activeNav, setActiveNav] = useState<NavSection>('dashboard');
  const [isMemoryOpen, setIsMemoryOpen] = useState(false);
  const [isSettingsModalOpen, setIsSettingsModalOpen] = useState(false);

  const [telemetry, setTelemetry] = useState<TelemetryData>({
    cpu: { percent: 18, per_cpu: Array(16).fill(18), threads: 16, cores: 10, freq_ghz: 2.4 },
    memory: { total_gb: 15.7, used_gb: 10.8, percent: 69 },
    network: { sent_mb: 0, recv_mb: 0, up_mbps: 0.4, down_mbps: 1.8 },
    phone: { connected: false, battery: null, device_id: null },
    ai: { provider: 'GROQ', model: 'LLAMA 3.3 70B' },
  });
  const [netHistory, setNetHistory] = useState<NetPoint[]>([]);

  // Phase 5 live subsystem states
  const [scribeStatus, setScribeStatus] = useState<{ active: boolean; buffered_seconds: number }>({
    active: false,
    buffered_seconds: 0,
  });
  const [scribeSummary, setScribeSummary] = useState<string>('');
  const [ollamaStatus, setOllamaStatus] = useState<{ available: boolean; default_model?: string; installed_models?: string[] }>({
    available: false,
  });
  const [processes, setProcesses] = useState<any[]>([]);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);
  const [workflows, setWorkflows] = useState<any[]>([]);
  const [suggestions, setSuggestions] = useState<any[]>([]);
  const [workspaces, setWorkspaces] = useState<any[]>([]);
  const [clipboardHistory, setClipboardHistory] = useState<any[]>([]);
  const [deviceClipText, setDeviceClipText] = useState<string>('');
  const [deviceFeedback, setDeviceFeedback] = useState<{ status: string; message: string; ocrText?: string } | null>(null);
  const [wakeStatus, setWakeStatus] = useState<{ running?: boolean; engine?: string }>({});
  const [watcherStatus, setWatcherStatus] = useState<{ enabled?: boolean; running?: boolean; total_forwarded?: number }>({});
  const [recallPaused, setRecallPaused] = useState<boolean>(false);
  const [healthProviders, setHealthProviders] = useState<string[]>([]);
  const [integrations, setIntegrations] = useState<any[]>([]);
  const [tunnelStatus, setTunnelStatus] = useState<{ active?: boolean; public_url?: string }>({});
  const [skillsList, setSkillsList] = useState<any[]>([]);
  const [pendingActions, setPendingActions] = useState<any[]>([]);
  const [settingsFeedback, setSettingsFeedback] = useState<{ status: string; message: string } | null>(null);
  const [tempNote, setTempNote] = useState(scratchpadNote);
  const [savedBadge, setSavedBadge] = useState(false);
  const [statusToast, setStatusToast] = useState<string>('');

  const showToast = (msg: string) => {
    setStatusToast(msg);
    setTimeout(() => setStatusToast(''), 3500);
  };

  useEffect(() => {
    const fetchTelemetry = async () => {
      try {
        const res = await fetch('http://127.0.0.1:8000/api/telemetry');
        if (res.ok) {
          const data = await res.json();
          if (data.status === 'ok') {
            setTelemetry(data);
            const up = Number(data?.network?.up_mbps ?? 0);
            const down = Number(data?.network?.down_mbps ?? 0);
            setNetHistory((prev) => [...prev.slice(-23), { up, down }]);
          }
        }
      } catch {}
    };
    fetchTelemetry();
    const timer = setInterval(fetchTelemetry, 1500);
    return () => clearInterval(timer);
  }, []);

  const refreshScribeAndOllama = useCallback(async () => {
    try {
      const [sRes, oRes] = await Promise.all([
        fetch('http://127.0.0.1:8000/api/voice/scribe/status'),
        fetch('http://127.0.0.1:8000/api/providers/ollama/status'),
      ]);
      if (sRes.ok) setScribeStatus(await sRes.json());
      if (oRes.ok) setOllamaStatus(await oRes.json());
    } catch {}
  }, []);

  const refreshSectionData = useCallback(async (sec: NavSection) => {
    try {
      if (sec === 'processes') {
        const r = await fetch('http://127.0.0.1:8000/api/processes?limit=25');
        if (r.ok) {
          const d = await r.json();
          setProcesses(d.processes || []);
        }
      } else if (sec === 'logs') {
        const r = await fetch('http://127.0.0.1:8000/api/actions/log?limit=30');
        if (r.ok) {
          const d = await r.json();
          setAuditLogs(d.items || []);
        }
      } else if (sec === 'agents') {
        const [wfR, sgR] = await Promise.all([
          fetch('http://127.0.0.1:8000/api/workflows?limit=15'),
          fetch('http://127.0.0.1:8000/api/proactive/suggestions'),
        ]);
        if (wfR.ok) setWorkflows((await wfR.json()).workflows || []);
        if (sgR.ok) setSuggestions((await sgR.json()).suggestions || []);
      } else if (sec === 'devices') {
        const r = await fetch('http://127.0.0.1:8000/api/devices/clipboard/history');
        if (r.ok) {
          const d = await r.json();
          setClipboardHistory(d.items || d.history || []);
        }
      } else if (sec === 'settings') {
        const [wpR, hR, wR, mR, recR, tR, skR, pR, iR] = await Promise.allSettled([
          fetch('http://127.0.0.1:8000/api/workspace/profiles'),
          fetch('http://127.0.0.1:8000/health'),
          fetch('http://127.0.0.1:8000/api/voice/wake/status'),
          fetch('http://127.0.0.1:8000/api/messaging/watcher/status'),
          fetch('http://127.0.0.1:8000/api/context/recall?limit=1'),
          fetch('http://127.0.0.1:8000/api/cloud/tunnel/status'),
          fetch('http://127.0.0.1:8000/api/skills'),
          fetch('http://127.0.0.1:8000/api/actions/pending'),
          fetch('http://127.0.0.1:8000/integrations'),
        ]);
        if (wpR.status === 'fulfilled' && wpR.value.ok) setWorkspaces((await wpR.value.json()).profiles || []);
        if (hR.status === 'fulfilled' && hR.value.ok) setHealthProviders((await hR.value.json()).providers || []);
        if (wR.status === 'fulfilled' && wR.value.ok) setWakeStatus(await wR.value.json());
        if (mR.status === 'fulfilled' && mR.value.ok) setWatcherStatus(await mR.value.json());
        if (recR.status === 'fulfilled' && recR.value.ok) setRecallPaused(Boolean((await recR.value.json())?.meta?.paused));
        if (tR.status === 'fulfilled' && tR.value.ok) setTunnelStatus(await tR.value.json());
        if (skR.status === 'fulfilled' && skR.value.ok) setSkillsList((await skR.value.json()).skills || []);
        if (pR.status === 'fulfilled' && pR.value.ok) setPendingActions((await pR.value.json()).pending || []);
        if (iR.status === 'fulfilled' && iR.value.ok) setIntegrations(await iR.value.json());
        await refreshScribeAndOllama();
      } else if (sec === 'cognitive') {
        await refreshScribeAndOllama();
      }
    } catch {}
  }, [refreshScribeAndOllama]);

  useEffect(() => {
    refreshScribeAndOllama();
  }, [refreshScribeAndOllama]);

  useEffect(() => {
    if (activeNav !== 'dashboard' && activeNav !== 'memory') {
      refreshSectionData(activeNav);
    }
  }, [activeNav, refreshSectionData]);

  // Global shortcut listener inside main window
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.altKey && (e.code === 'Space' || e.key === ' ')) || (e.ctrlKey && (e.code === 'Space' || e.key === ' ')) || e.key === 'F2') {
        e.preventDefault();
        try { (window as any).electronAPI?.toggleIsland?.(); } catch {}
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const dispatchQuickAction = (cmd: string) => {
    try {
      sendChat(cmd);
    } catch {
      fetch('http://127.0.0.1:8000/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: cmd }),
      }).catch(console.error);
    }
  };

  const triggerExecutiveBriefing = async () => {
    try {
      const res = await fetch('http://127.0.0.1:8000/api/briefing');
      if (res.ok) {
        const data = await res.json();
        const text = data.briefing || 'All systems nominal.';
        speakResponse(text);
        showToast('Briefing synthesized from live system logs.');
      }
    } catch {}
    dispatchQuickAction('give me my morning briefing');
  };

  const cycleFocusMode = async () => {
    const order: FocusMode[] = ['normal', 'deep_work', 'gaming'];
    const next = order[(order.indexOf(focusMode) + 1) % order.length];
    setFocusMode(next);
    if (next === 'gaming') {
      useWidgetStore.getState().setHandGesturesEnabled(false);
    }
    try {
      await fetch('http://127.0.0.1:8000/api/focus/mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: next }),
      });
      showToast(`Focus Shield: ${next.toUpperCase()}`);
    } catch {}
  };

  const toggleScribe = async () => {
    try {
      const r = await fetch('http://127.0.0.1:8000/api/voice/scribe/toggle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active: !scribeStatus.active }),
      });
      if (r.ok) {
        const st = await r.json();
        setScribeStatus(st);
        showToast(st.active ? 'Ghost Scribe RAM buffer ARMED' : 'Ghost Scribe stopped');
      }
    } catch {}
  };

  const summarizeScribe = async () => {
    try {
      const r = await fetch('http://127.0.0.1:8000/api/voice/scribe/summarize', { method: 'POST' });
      if (r.ok) {
        const d = await r.json();
        setScribeSummary(d.summary || d.message || 'No speech in buffer.');
      }
    } catch {}
  };

  const handleSaveScratchpad = () => {
    setScratchpadNote(tempNote);
    setSavedBadge(true);
    setTimeout(() => setSavedBadge(false), 2000);
  };

  const upMbps = telemetry.network?.up_mbps ?? 0;
  const downMbps = telemetry.network?.down_mbps ?? 0;
  const netActivityPct = Math.min(99, Math.max(8, Math.round((upMbps + downMbps) * 10 + 18)));
  const cpuBars = (telemetry.cpu.per_cpu?.length ? telemetry.cpu.per_cpu : Array(16).fill(telemetry.cpu.percent)).slice(0, 16);
  const memBlocks = 20;
  const activeMemBlocks = Math.round((telemetry.memory.percent / 100) * memBlocks);

  const navItems: { id: NavSection; label: string; icon: React.ReactNode }[] = [
    { id: 'dashboard', label: 'Dashboard', icon: <LayoutDashboard className="w-4 h-4" /> },
    { id: 'cognitive', label: 'Cognitive Core', icon: <Cpu className="w-4 h-4" /> },
    { id: 'agents', label: 'Mission Control', icon: <Bot className="w-4 h-4" /> },
    { id: 'memory', label: 'Memory Matrix', icon: <Layers className="w-4 h-4" /> },
    { id: 'devices', label: 'Devices', icon: <Smartphone className="w-4 h-4" /> },
    { id: 'processes', label: 'Processes', icon: <Activity className="w-4 h-4" /> },
    { id: 'logs', label: 'Logs', icon: <FileText className="w-4 h-4" /> },
    { id: 'settings', label: 'Settings', icon: <Settings className="w-4 h-4" /> },
  ];

  const topTabs: { id: NavSection; label: string; icon: React.ReactNode }[] = [
    { id: 'dashboard', label: 'Neural Core', icon: <Cpu className="w-4 h-4" /> },
    { id: 'agents', label: 'Mission Control', icon: <Bot className="w-4 h-4" /> },
    { id: 'settings', label: 'Settings', icon: <Settings className="w-4 h-4" /> },
    { id: 'memory', label: 'Memory', icon: <Database className="w-4 h-4" /> },
    { id: 'devices', label: 'Network', icon: <Wifi className="w-4 h-4" /> },
  ];

  return (
    <div className="absolute inset-0 pointer-events-none z-10 overflow-hidden select-none text-slate-100">
      {/* ================= TOP COMMAND HEADER (v7.4 Frameless Bar) ================= */}
      <header
        style={{ WebkitAppRegion: 'drag' } as any}
        className="absolute top-0 inset-x-0 h-14 z-30 flex items-center justify-between px-4 bg-[#030a17]/90 border-b border-cyan-500/20 backdrop-blur-2xl pointer-events-auto"
      >
        {/* Left: ADA Crest + Title + v7.4 Badge */}
        <div className="flex items-center gap-3 min-w-0" style={{ WebkitAppRegion: 'no-drag' } as any}>
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-cyan-500/20 to-blue-600/20 border border-cyan-400/60 flex items-center justify-center shadow-[0_0_18px_rgba(34,211,238,0.35)] shrink-0">
            <svg viewBox="0 0 24 24" className="w-4 h-4 text-cyan-300" fill="none" stroke="currentColor" strokeWidth="2.4">
              <path d="M12 3L4 20h3.6l1.7-3.8h5.4L16.4 20H20L12 3z" />
              <path d="M9.6 13.5L12 8.2l2.4 5.3" />
            </svg>
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-base font-hud font-bold tracking-[0.14em] text-white">ADA MARK VII</span>
              <span className="px-2 py-0.5 rounded-full text-[11px] font-mono font-bold bg-cyan-500/15 text-cyan-300 border border-cyan-400/40">
                v7.4
              </span>
            </div>
            <div className="text-xs text-slate-300 tracking-wide truncate">Autonomous AI Operating System</div>
          </div>
        </div>

        {/* Center Top Nav Tabs */}
        <nav
          className="hidden md:flex items-center gap-1 bg-[#051022]/80 border border-white/10 rounded-full p-1"
          style={{ WebkitAppRegion: 'no-drag' } as any}
        >
          {topTabs.map((t) => {
            const active = activeNav === t.id;
            return (
              <button
                key={t.id}
                onClick={() => setActiveNav(t.id)}
                className={`px-3.5 py-1.5 rounded-full text-[13px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ${
                  active
                    ? 'bg-cyan-500/20 text-cyan-200 border border-cyan-400/60 shadow-[0_0_16px_rgba(34,211,238,0.22)]'
                    : 'text-slate-300 hover:text-white border border-transparent'
                }`}
              >
                {t.icon}
                <span>{t.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Right: Focus Shield + Clock + Window Controls */}
        <div className="flex items-center gap-3 shrink-0" style={{ WebkitAppRegion: 'no-drag' } as any}>
          <button
            onClick={cycleFocusMode}
            title={`Focus Shield: ${focusMode === 'gaming' ? 'GAMING (3D GPU Paused to save RTX 3050 FPS)' : focusMode.toUpperCase()} (click to cycle)`}
            className={`px-3 h-8 rounded-full border flex items-center gap-1.5 text-xs font-medium transition-all cursor-pointer ${
              focusMode === 'gaming'
                ? 'bg-amber-500/25 border-amber-400/70 text-amber-200'
                : focusMode === 'deep_work'
                ? 'bg-purple-500/25 border-purple-400/70 text-purple-200'
                : 'bg-[#081529] border-cyan-500/30 text-cyan-300 hover:border-cyan-400'
            }`}
          >
            <Moon className="w-3.5 h-3.5" />
            {focusMode !== 'normal' && (
              <span className="hidden sm:inline">
                {focusMode === 'gaming' ? 'Gaming • 3D Eco' : 'Deep Work'}
              </span>
            )}
          </button>

          <SystemClockDisplay />

          {/* Frameless Window Controls */}
          <div className="flex items-center gap-1 border-l border-white/15 pl-2.5">
            <button
              onClick={() => (window as any).electronAPI?.minimizeWindow?.()}
              className="w-7 h-7 rounded hover:bg-white/10 text-slate-300 hover:text-white flex items-center justify-center cursor-pointer"
              title="Minimize"
            >
              <Minus className="w-4 h-4" />
            </button>
            <button
              onClick={() => (window as any).electronAPI?.maximizeWindow?.()}
              className="w-7 h-7 rounded hover:bg-white/10 text-slate-300 hover:text-white flex items-center justify-center cursor-pointer"
              title="Maximize"
            >
              <Square className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => (window as any).electronAPI?.closeWindow?.()}
              className="w-7 h-7 rounded hover:bg-rose-500/30 text-slate-300 hover:text-rose-200 flex items-center justify-center cursor-pointer"
              title="Close Window"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      </header>

      {/* ================= LEFT VERTICAL NAVIGATION RAIL ================= */}
      <aside className="hidden lg:flex flex-col justify-between fixed top-14 left-0 bottom-0 w-[202px] z-20 bg-[#030b19]/88 border-r border-cyan-500/15 backdrop-blur-2xl py-4 px-3 pointer-events-auto">
        <div className="space-y-1.5">
          {navItems.map((item) => {
            const active = activeNav === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setActiveNav(item.id)}
                className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all cursor-pointer relative ${
                  active
                    ? 'bg-gradient-to-r from-cyan-500/20 to-blue-600/10 text-cyan-200 border border-cyan-400/50 shadow-[0_0_18px_rgba(34,211,238,0.18)]'
                    : 'text-slate-300 hover:text-white hover:bg-white/[0.05] border border-transparent'
                }`}
              >
                {active && <span className="absolute left-0 top-1.5 bottom-1.5 w-1 rounded-r bg-cyan-400 shadow-[0_0_10px_#22d3ee]" />}
                <span className={active ? 'text-cyan-300' : 'text-slate-400'}>{item.icon}</span>
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </div>

        {/* Bottom-left Online Indicator */}
        <div className="px-3 py-3 rounded-xl bg-black/35 border border-white/10">
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-400 shadow-[0_0_10px_#34d399]" />
            <span className="text-sm font-semibold text-white">
              ADA <span className="text-emerald-400">Online</span>
            </span>
          </div>
          <div className="text-xs text-slate-300 mt-1 pl-4">
            {focusMode === 'gaming'
              ? 'Gaming Shield Active'
              : focusMode === 'deep_work'
              ? 'Deep Work Shield'
              : 'Systems Stable'}
          </div>
        </div>
      </aside>

      {/* ================= HERO HEADER & RIGHT QUICK PILLS ================= */}
      <div className="absolute top-16 left-3 lg:left-[220px] right-3 sm:right-5 z-20 flex items-start justify-between pointer-events-none">
        <div>
          <div className="text-sm text-slate-200 font-medium">{getTimeGreeting()}</div>
          <div className="flex items-center gap-2 mt-0.5">
            <h1 className="text-2xl sm:text-3xl font-hud font-bold tracking-[0.06em] text-white">JARVIS</h1>
            <span className="w-0.5 h-6 bg-cyan-400 shadow-[0_0_10px_#22d3ee]" />
          </div>
          <div className="text-xs text-slate-300">Neural Operating Core</div>
        </div>

        {/* Top-Right Action Pill Cluster */}
        <div className="flex flex-wrap items-center justify-end gap-2 pointer-events-auto">
          <button
            onClick={toggleScribe}
            title="Opt-In Ghost Scribe (60s RAM-only loop; never writes to disk)"
            className={`px-3.5 py-1.5 rounded-full border text-[13px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ${
              scribeStatus.active
                ? 'bg-rose-500/25 border-rose-400/80 text-rose-100 shadow-[0_0_18px_rgba(244,63,94,0.35)]'
                : 'bg-[#071529]/85 border-white/15 text-slate-200 hover:border-cyan-400/50 hover:text-white'
            }`}
          >
            <span className={`w-2 h-2 rounded-full ${scribeStatus.active ? 'bg-rose-400 animate-ping' : 'bg-slate-400'}`} />
            <span>{scribeStatus.active ? 'Scribe Recording' : 'Ghost Scribe'}</span>
          </button>

          <button
            onClick={toggleHandGestures}
            title="Hand Gesture Webcam Control (default OFF)"
            className={`px-3 py-1.5 rounded-full border text-[13px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ${
              isHandGesturesEnabled
                ? 'bg-amber-500/25 border-amber-400 text-amber-100'
                : 'bg-[#071529]/85 border-white/15 text-slate-200 hover:text-white'
            }`}
          >
            <Hand className="w-4 h-4" />
            <span className="hidden sm:inline">{isHandGesturesEnabled ? 'Cam ON' : 'Cam OFF'}</span>
          </button>

          <button
            onClick={toggleLiveVision}
            className={`px-3.5 py-1.5 rounded-full border text-[13px] font-medium flex items-center gap-1.5 transition-all cursor-pointer ${
              isLiveVisionOpen
                ? 'bg-emerald-500/25 border-emerald-400 text-emerald-100 shadow-[0_0_18px_rgba(52,211,153,0.35)]'
                : 'bg-[#081a30]/90 border-cyan-400/60 text-cyan-200 hover:brightness-125'
            }`}
          >
            <Camera className="w-4 h-4 text-cyan-300" />
            <span>Live Vision</span>
          </button>

          <button
            onClick={() => setCustomizerOpen(true)}
            className="px-3.5 py-1.5 rounded-full bg-[#071529]/85 hover:bg-white/10 border border-white/15 text-slate-100 text-[13px] font-medium flex items-center gap-1.5 cursor-pointer"
          >
            <Sliders className="w-4 h-4 text-cyan-300" />
            <span>Control</span>
          </button>

          <button
            onClick={() => setActiveNav(activeNav === 'memory' ? 'dashboard' : 'memory')}
            className={`px-3.5 py-1.5 rounded-full border text-[13px] font-medium flex items-center gap-1.5 cursor-pointer transition-all ${
              activeNav === 'memory'
                ? 'bg-cyan-500/25 border-cyan-400 text-cyan-100'
                : 'bg-[#071529]/85 hover:bg-white/10 border-white/15 text-slate-100'
            }`}
          >
            <Database className="w-4 h-4 text-cyan-300" />
            <span>Memory</span>
          </button>
        </div>
      </div>

      {/* Status Toast Banner */}
      {statusToast && (
        <div className="fixed top-16 left-1/2 lg:left-[calc(50%+100px)] -translate-x-1/2 z-40 px-4 py-2 rounded-full bg-cyan-950/95 border border-cyan-400/60 text-cyan-100 text-sm font-medium shadow-lg">
          {statusToast}
        </div>
      )}

      {/* ================= MAIN DASHBOARD (3-COLUMN AROUND 3D ORB) ================= */}
      {activeNav === 'dashboard' ? (
        <>
          {/* Orbital Reticle Arc Text around Center Core */}
          <div className="absolute inset-0 lg:left-[202px] flex items-center justify-center pointer-events-none opacity-35">
            <div className="relative w-[400px] h-[400px] sm:w-[460px] sm:h-[460px] rounded-full border border-dashed border-cyan-400/35 animate-[spin_90s_linear_infinite]">
              <span className="absolute -top-4 left-1/2 -translate-x-1/2 text-[11px] font-mono tracking-[0.22em] text-cyan-300/85 whitespace-nowrap">
                NEURAL SPIN // ORBITAL FREQUENCY: 4.8 GHz
              </span>
            </div>
          </div>

          {/* LEFT TELEMETRY COLUMN */}
          <div className="hidden md:flex flex-col gap-2.5 absolute top-[152px] left-3 lg:left-[220px] w-[268px] max-h-[calc(100vh-235px)] overflow-y-auto cyber-scrollbar pr-1 pointer-events-auto z-20">
            {/* 1. Core Load */}
            {enabledWidgets['cpu'] && (
              <div className="rounded-2xl bg-[#041022]/80 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="flex items-center gap-1.5 text-sm font-semibold text-white">
                    <Cpu className="w-4 h-4 text-cyan-400" />
                    Core Load
                  </span>
                  <span className="text-xl font-mono font-bold text-cyan-300">{Math.round(telemetry.cpu.percent)}%</span>
                </div>
                <div className="flex items-end gap-1 h-7 mb-1.5">
                  {cpuBars.map((val, i) => (
                    <motion.div
                      key={i}
                      className="flex-1 rounded-sm bg-gradient-to-t from-cyan-600 via-cyan-400 to-sky-200"
                      animate={{ height: `${Math.max(12, Math.min(100, Math.round(val)))}%` }}
                      transition={{ duration: 0.35 }}
                    />
                  ))}
                </div>
                <div className="text-xs font-mono text-slate-300">
                  {telemetry.cpu.freq_ghz.toFixed(2)} GHz / {telemetry.cpu.threads} Threads
                </div>
              </div>
            )}

            {/* 2. System Memory */}
            {enabledWidgets['memory'] && (
              <div className="rounded-2xl bg-[#041022]/80 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
                <div className="flex items-center justify-between mb-2">
                  <span className="flex items-center gap-1.5 text-sm font-semibold text-white">
                    <HardDrive className="w-4 h-4 text-cyan-400" />
                    System Memory
                  </span>
                  <span className="text-xl font-mono font-bold text-cyan-300">{Math.round(telemetry.memory.percent)}%</span>
                </div>
                <div className="flex items-center gap-0.5 mb-2">
                  {Array.from({ length: memBlocks }).map((_, idx) => (
                    <div
                      key={idx}
                      className={`flex-1 h-2 rounded-[2px] ${
                        idx < activeMemBlocks
                          ? 'bg-gradient-to-t from-cyan-500 to-teal-300 shadow-[0_0_6px_rgba(34,211,238,0.45)]'
                          : 'bg-slate-800/80'
                      }`}
                    />
                  ))}
                </div>
                <div className="text-xs font-mono text-slate-300">
                  {telemetry.memory.used_gb} GB / {telemetry.memory.total_gb} GB
                </div>
              </div>
            )}

            {/* 3. Network Bridge (Real Delta MB/s + Animated Sparkline) */}
            <div className="rounded-2xl bg-[#041022]/80 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
              <div className="flex items-center justify-between mb-1">
                <span className="flex items-center gap-1.5 text-sm font-semibold text-white">
                  <Wifi className="w-4 h-4 text-cyan-400" />
                  Network Bridge
                </span>
                <span className="text-xl font-mono font-bold text-cyan-300">{netActivityPct}%</span>
              </div>
              <div className="flex items-center gap-2">
                <div className="flex-1">
                  <NetSparkline history={netHistory} />
                </div>
                <div className="text-xs font-mono space-y-0.5 shrink-0 text-right">
                  <div className="text-cyan-300 flex items-center justify-end gap-0.5">
                    <ArrowUp className="w-3 h-3" />
                    {upMbps.toFixed(1)} MB/s
                  </div>
                  <div className="text-sky-300 flex items-center justify-end gap-0.5">
                    <ArrowDown className="w-3 h-3" />
                    {downMbps.toFixed(1)} MB/s
                  </div>
                </div>
              </div>
            </div>

            {/* 4. Subsystem Matrix */}
            {enabledWidgets['subsystems'] && (
              <div className="rounded-2xl bg-[#041022]/80 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
                <div className="flex items-center gap-1.5 text-sm font-semibold text-white mb-2 pb-1.5 border-b border-white/10">
                  <Layers className="w-4 h-4 text-cyan-400" />
                  <span>Subsystem Matrix</span>
                </div>
                <div className="space-y-1.5 text-xs">
                  {[
                    { name: 'Cognitive Core', status: ollamaStatus.available ? 'LOCAL+CLOUD' : 'ONLINE', ok: true },
                    { name: 'Desktop Controller', status: 'ARMED', ok: true },
                    { name: 'Phone Bridge', status: telemetry.phone.connected ? 'LINKED' : 'OFFLINE', ok: telemetry.phone.connected },
                    { name: 'Voice Engine', status: 'ARMED', ok: true },
                    { name: 'Vision Engine', status: isLiveVisionOpen ? 'ACTIVE' : 'STANDBY', ok: isLiveVisionOpen },
                  ].map((row) => (
                    <div key={row.name} className="flex items-center justify-between">
                      <span className="flex items-center gap-2 text-slate-200">
                        <span className={`w-1.5 h-1.5 rounded-full ${row.ok ? 'bg-emerald-400 shadow-[0_0_6px_#34d399]' : 'bg-slate-500'}`} />
                        {row.name}
                      </span>
                      <span className={`font-mono text-[11px] font-bold ${row.ok ? 'text-emerald-400' : 'text-slate-300'}`}>
                        {row.status}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* RIGHT INTEL & DEVICE COLUMN */}
          <div className="hidden md:flex flex-col gap-2.5 absolute top-[152px] right-3 sm:right-5 w-[282px] max-h-[calc(100vh-235px)] overflow-y-auto cyber-scrollbar pl-1 pointer-events-auto z-20">
            {/* 1. >_ Directive Stream */}
            {enabledWidgets['terminal'] && (
              <div className="rounded-2xl bg-[#041022]/85 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
                <div className="flex items-center gap-1.5 text-sm font-semibold text-white mb-2 pb-1.5 border-b border-white/10">
                  <Terminal className="w-4 h-4 text-cyan-400" />
                  <span>Directive Stream</span>
                </div>
                <DirectiveStreamPanel ai={telemetry.ai} phone={telemetry.phone} />
              </div>
            )}

            {/* 2. Phone Bridge (ADB) */}
            {enabledWidgets['phone'] && (
              <div className="rounded-2xl bg-[#041022]/85 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="flex items-center gap-1.5 text-sm font-semibold text-white">
                    <Smartphone className="w-4 h-4 text-cyan-400" />
                    Phone Bridge (ADB)
                  </span>
                  <span className={`px-2 py-0.5 rounded text-[11px] font-mono font-bold border ${
                    telemetry.phone.connected
                      ? 'bg-emerald-500/15 border-emerald-400/50 text-emerald-300'
                      : 'bg-slate-800/80 border-slate-600/50 text-slate-300'
                  }`}>
                    {telemetry.phone.connected ? 'LINKED' : 'OFFLINE'}
                  </span>
                </div>
                <div className="flex items-center justify-between text-xs font-mono mb-1.5">
                  <span className="text-slate-200 truncate max-w-[175px]">{telemetry.phone.device_id || 'No device attached'}</span>
                  <span className="text-cyan-300 font-bold">{telemetry.phone.battery !== null ? `${telemetry.phone.battery}%` : '--'}</span>
                </div>
                <div className="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden mb-2.5">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-cyan-400 to-blue-500 transition-all duration-500"
                    style={{ width: `${Math.min(100, Math.max(4, telemetry.phone.battery || 0))}%` }}
                  />
                </div>
                <div className="grid grid-cols-2 gap-1.5">
                  <button
                    onClick={() => dispatchQuickAction('check my phone battery and status')}
                    className="py-2 rounded-lg text-xs font-medium bg-white/[0.07] hover:bg-cyan-500/20 border border-white/10 hover:border-cyan-400/50 text-slate-100 flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <Activity className="w-3.5 h-3.5 text-cyan-300" />
                    Vitals Check
                  </button>
                  <button
                    onClick={() => dispatchQuickAction('unlock my phone')}
                    className="py-2 rounded-lg text-xs font-medium bg-white/[0.07] hover:bg-cyan-500/20 border border-white/10 hover:border-cyan-400/50 text-slate-100 flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <Zap className="w-3.5 h-3.5 text-cyan-300" />
                    Wake Screen
                  </button>
                </div>
              </div>
            )}

            {/* 3. Executive Intel */}
            {enabledWidgets['agenda'] && (
              <div className="rounded-2xl bg-[#041022]/85 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="flex items-center gap-1.5 text-sm font-semibold text-white">
                    <Layers className="w-4 h-4 text-cyan-400" />
                    Executive Intel
                  </span>
                  <span className="px-2 py-0.5 rounded text-[11px] font-mono font-bold bg-emerald-500/15 border border-emerald-400/40 text-emerald-300">
                    ● READY
                  </span>
                </div>
                <p className="text-xs text-slate-200 leading-snug mb-2.5">
                  ADA oral briefing with live schedule perception is prepared.
                </p>
                <button
                  onClick={triggerExecutiveBriefing}
                  className="w-full py-2.5 rounded-xl text-sm font-semibold text-white bg-gradient-to-r from-cyan-500 to-blue-600 hover:brightness-110 shadow-[0_4px_20px_rgba(6,182,212,0.4)] flex items-center justify-center gap-1.5 cursor-pointer active:scale-95 transition-all"
                >
                  <Play className="w-4 h-4 fill-current" />
                  <span>Start Briefing</span>
                </button>
              </div>
            )}

            {/* 4. Agent Squad Portraits (click to open Mission Control) */}
            <div className="rounded-2xl bg-[#041022]/85 border border-cyan-500/25 backdrop-blur-xl p-3.5 shadow-[0_8px_28px_rgba(0,0,0,0.45)]">
              <div className="flex items-center justify-between mb-2.5">
                <span className="flex items-center gap-1.5 text-sm font-semibold text-white">
                  <Users className="w-4 h-4 text-cyan-400" />
                  Agent Squad
                </span>
                <button
                  type="button"
                  onClick={() => setActiveNav('agents')}
                  className="text-[11px] font-mono text-cyan-300 hover:text-cyan-200 cursor-pointer"
                >
                  Open Matrix →
                </button>
              </div>
              <div className="grid grid-cols-2 gap-2">
                {[
                  { id: 'ada', name: 'ADA', role: 'Orchestrator', src: './agents/ada.jpg', ring: 'ring-rose-500/60', dot: 'bg-rose-400' },
                  { id: 'leon', name: 'LEON', role: 'Research & Ops', src: './agents/leon.jpg', ring: 'ring-sky-400/60', dot: 'bg-sky-400' },
                  { id: 'wesker', name: 'WESKER', role: 'Security & Sys', src: './agents/wesker.jpg', ring: 'ring-emerald-400/60', dot: 'bg-emerald-400' },
                  { id: 'dimitrescu', name: 'DIMITRESCU', role: 'GUI & 3D', src: './agents/dimitrescu.jpg', ring: 'ring-amber-400/60', dot: 'bg-amber-400' },
                  { id: 'doom', name: 'DOOM', role: 'Strategy & Arch', src: './agents/doom.jpg', ring: 'ring-lime-400/60', dot: 'bg-lime-400' },
                  { id: 'jarvis', name: 'J.A.R.V.I.S.', role: 'Diagnostics', src: './agents/jarvis.jpg', ring: 'ring-cyan-400/60', dot: 'bg-cyan-400' },
                  { id: 'arya', name: 'ARYA', role: 'Hindi / Hinglish', src: './agents/arya.jpg', ring: 'ring-violet-400/60', dot: 'bg-violet-400' },
                ].map((ag) => (
                  <button
                    key={ag.id}
                    type="button"
                    onClick={() => setActiveNav('agents')}
                    className="flex items-center gap-2 p-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.07] transition-all cursor-pointer text-left"
                  >
                    <img
                      src={ag.src}
                      alt={ag.name}
                      draggable={false}
                      className={`w-9 h-9 rounded-lg object-cover object-top shrink-0 ring-1 ${ag.ring}`}
                    />
                    <div className="min-w-0">
                      <div className="flex items-center gap-1 text-[10.5px] font-bold text-white truncate">
                        <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${ag.dot}`} />
                        <span className="truncate">{ag.name}</span>
                      </div>
                      <div className="flex items-center gap-1 text-[9.5px] text-slate-300 truncate">
                        <span className="truncate">{ag.role}</span>
                        {ag.id === 'dimitrescu' && (
                          <span className="px-1 py-0 rounded bg-amber-500/20 border border-amber-400/40 text-[8px] font-bold text-amber-200 uppercase shrink-0">
                            Skydive
                          </span>
                        )}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            </div>

            {/* Optional Scratchpad Widget when enabled in Customizer */}
            {enabledWidgets['scratchpad'] && (
              <div className="rounded-2xl bg-[#041022]/85 border border-amber-500/30 backdrop-blur-xl p-3.5">
                <div className="flex items-center justify-between mb-1.5 text-sm font-semibold text-amber-300">
                  <span>Scratchpad</span>
                  <button
                    onClick={handleSaveScratchpad}
                    className="text-xs px-2.5 py-0.5 rounded bg-amber-500/20 border border-amber-400/40 text-amber-200 cursor-pointer"
                  >
                    {savedBadge ? 'Saved' : 'Save'}
                  </button>
                </div>
                <textarea
                  value={tempNote}
                  onChange={(e) => setTempNote(e.target.value)}
                  rows={2}
                  className="w-full bg-black/50 border border-white/15 rounded-lg p-2 text-xs text-white outline-none resize-none"
                />
              </div>
            )}
          </div>
        </>
      ) : (
        /* ================= SUB-VIEW CONSOLE PANEL FOR NON-DASHBOARD TABS ================= */
        <div
          className="absolute top-[132px] left-3 lg:left-[220px] right-3 sm:right-5 bottom-[115px] z-25 rounded-[26px] p-6 overflow-y-auto cyber-scrollbar pointer-events-auto"
          style={{
            background: 'rgba(8, 12, 20, 0.93)',
            backdropFilter: 'blur(42px) saturate(180%)',
            boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.16), inset 0 0 0 1px rgba(255,255,255,0.08), 0 24px 64px -16px rgba(0,0,0,0.88)',
          }}
        >
          <div className="flex items-center justify-between mb-5 pb-3.5 border-b border-white/[0.1]">
            <h2 className="text-xl font-semibold tracking-tight text-white">
              {activeNav === 'cognitive' && 'Cognitive Core & Ghost Scribe'}
              {activeNav === 'agents' && 'Three-Agent Mission Control, Approvals & Away Mode'}
              {activeNav === 'memory' && 'Semantic Memory Matrix & Encrypted Recall'}
              {activeNav === 'devices' && 'Phone Bridge & Universal Clipboard'}
              {activeNav === 'processes' && 'Live Windows Process Monitor'}
              {activeNav === 'logs' && 'Verified Action Audit & Undo Log'}
              {activeNav === 'settings' && 'System Settings, Privacy & Workspace Control'}
            </h2>
            <div className="flex items-center gap-2.5">
              {activeNav !== 'memory' && (
                <button
                  onClick={() => refreshSectionData(activeNav)}
                  className="px-4 py-2 rounded-full bg-white/[0.08] hover:bg-white/[0.15] border border-white/15 text-sm font-medium text-white flex items-center gap-1.5 cursor-pointer"
                >
                  <RefreshCw className="w-4 h-4 text-cyan-300" />
                  Refresh
                </button>
              )}
              <button
                onClick={() => setActiveNav('dashboard')}
                className="px-4 py-2 rounded-full bg-white/12 hover:bg-white/22 text-sm font-medium text-white cursor-pointer"
              >
                Back to Core
              </button>
            </div>
          </div>

          {/* COGNITIVE CORE VIEW */}
          {activeNav === 'cognitive' && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="p-5 rounded-2xl bg-black/40 border border-cyan-500/25 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-base font-semibold text-white flex items-center gap-2"><Radio className="w-4 h-4 text-cyan-400" />Offline Local Ollama Fallback</span>
                  <span className={`px-2.5 py-0.5 rounded-full text-xs font-mono ${ollamaStatus.available ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-300'}`}>
                    {ollamaStatus.available ? 'CONNECTED' : 'STANDBY / OFFLINE'}
                  </span>
                </div>
                <p className="text-sm text-slate-200 leading-relaxed">
                  Configured nano-model: <code className="text-cyan-300">{ollamaStatus.default_model || 'qwen2.5:3b'}</code>. Automatically yields VRAM when Gaming Shield is active.
                </p>
                {ollamaStatus.installed_models && ollamaStatus.installed_models.length > 0 && (
                  <div className="text-sm text-slate-300">Installed: {ollamaStatus.installed_models.join(', ')}</div>
                )}
              </div>

              <div className="p-5 rounded-2xl bg-black/40 border border-rose-500/25 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-base font-semibold text-white">Ghost Scribe (60s RAM Ring Buffer)</span>
                  <span className={`px-2.5 py-0.5 rounded-full text-xs font-mono ${scribeStatus.active ? 'bg-rose-500/25 text-rose-200' : 'bg-slate-800 text-slate-300'}`}>
                    {scribeStatus.active ? `ARMED (${scribeStatus.buffered_seconds}s)` : 'OFF (DEFAULT)'}
                  </span>
                </div>
                <p className="text-sm text-slate-200 leading-relaxed">Strictly opt-in. Never writes audio to disk; wiped immediately when cleared.</p>
                <div className="flex flex-wrap gap-2">
                  <button onClick={toggleScribe} className="px-4 py-2 rounded-xl text-sm font-medium bg-cyan-500/20 border border-cyan-400/50 text-cyan-100 cursor-pointer">
                    {scribeStatus.active ? 'Stop Buffer' : 'Arm Ghost Scribe'}
                  </button>
                  <button onClick={summarizeScribe} className="px-4 py-2 rounded-xl text-sm font-medium bg-emerald-500/20 border border-emerald-400/50 text-emerald-100 cursor-pointer">
                    Summarize Last 60s
                  </button>
                  <button
                    onClick={async () => {
                      await fetch('http://127.0.0.1:8000/api/voice/scribe/clear', { method: 'POST' });
                      setScribeSummary('');
                      await refreshScribeAndOllama();
                      showToast('Ghost Scribe RAM buffer wiped.');
                    }}
                    className="px-4 py-2 rounded-xl text-sm font-medium bg-rose-500/20 border border-rose-400/50 text-rose-100 cursor-pointer"
                  >
                    Wipe RAM Buffer
                  </button>
                </div>
                {scribeSummary && <div className="p-3 rounded-xl bg-white/5 text-sm text-slate-100">{scribeSummary}</div>}
              </div>
            </div>
          )}

          {/* AGENTS, THREE-AGENT MISSION CONTROL & WORKFLOWS VIEW */}
          {activeNav === 'agents' && (
            <div className="space-y-6">
              <MissionControl onToast={showToast} />
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="p-5 rounded-2xl bg-black/40 border border-cyan-500/25 space-y-3">
                <h3 className="text-sm font-bold uppercase text-cyan-300 tracking-wide">Checkpointed Workflows ({workflows.length})</h3>
                <div className="space-y-2.5 max-h-72 overflow-y-auto cyber-scrollbar">
                  {workflows.length === 0 ? (
                    <p className="text-sm text-slate-300">No workflow checkpoints recorded yet.</p>
                  ) : workflows.map((wf) => (
                    <div key={wf.workflow_id} className="p-3 rounded-xl bg-white/[0.05] border border-white/10 text-sm flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="font-semibold text-white truncate">{wf.query}</div>
                        <div className="text-xs text-slate-300 font-mono mt-0.5">{wf.workflow_id} • {wf.state} • {wf.completed_steps?.length || 0}/{wf.steps?.length || 0}</div>
                      </div>
                      {wf.state === 'RUNNING' && (
                        <button
                          onClick={async () => {
                            await fetch(`http://127.0.0.1:8000/api/workflows/${wf.workflow_id}/cancel`, { method: 'POST' });
                            refreshSectionData('agents');
                          }}
                          className="px-3 py-1 rounded-lg bg-rose-500/20 text-rose-100 border border-rose-400/40 text-xs cursor-pointer"
                        >
                          Stop
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="p-5 rounded-2xl bg-black/40 border border-purple-500/25 space-y-3">
                <h3 className="text-sm font-bold uppercase text-purple-300 tracking-wide">Repetitive-Task Co-Pilot Suggestions ({suggestions.length})</h3>
                <div className="space-y-2.5 max-h-72 overflow-y-auto cyber-scrollbar">
                  {suggestions.length === 0 ? (
                    <p className="text-sm text-slate-300">No repetitive patterns flagged right now. ADA asks only after 3+ repeated form/research cycles.</p>
                  ) : suggestions.map((s) => (
                    <div key={s.suggestion_id} className="p-3 rounded-xl bg-white/[0.05] border border-white/10 text-sm space-y-1">
                      <div className="font-semibold text-white">{s.title} ({s.status})</div>
                      <div className="text-slate-200">{s.message}</div>
                    </div>
                  ))}
                </div>
              </div>
              </div>
            </div>
          )}

          {/* INLINE MEMORY MATRIX VIEW (No popup redirect loop) */}
          {activeNav === 'memory' && (
            <div className="h-[calc(100%-56px)]">
              <MemoryExplorer embedded isOpen onClose={() => setActiveNav('dashboard')} />
            </div>
          )}

          {/* DEVICES & CLIPBOARD VIEW */}
          {activeNav === 'devices' && (
            <div className="space-y-4">
              {/* Live ADB Connection Bar */}
              <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/12 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3.5">
                  <div className="w-10 h-10 rounded-xl bg-white/[0.07] border border-white/10 flex items-center justify-center">
                    <Smartphone className={`w-5 h-5 ${telemetry.phone.connected ? 'text-emerald-300' : 'text-slate-300'}`} />
                  </div>
                  <div>
                    <div className="text-base font-semibold text-white flex items-center gap-2">
                      <span>{telemetry.phone.connected ? `Connected: ${telemetry.phone.device_id}` : 'No ADB Phone Detected'}</span>
                      <span className={`px-2.5 py-0.5 rounded-full text-xs font-mono ${
                        telemetry.phone.connected ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-300'
                      }`}>
                        {telemetry.phone.connected ? `${telemetry.phone.battery ?? '--'}%` : 'OFFLINE'}
                      </span>
                    </div>
                    <div className="text-xs text-slate-300">Wireless ADB + Mobile WebSocket Bridge</div>
                  </div>
                </div>
                <button
                  onClick={async () => {
                    setDeviceFeedback({ status: 'INFO', message: 'Scanning mDNS / Wi-Fi ADB...' });
                    try {
                      const r = await fetch('http://127.0.0.1:8000/api/devices/arm-wireless', { method: 'POST' });
                      const d = await r.json();
                      setDeviceFeedback({ status: r.ok ? 'OK' : 'ERROR', message: d.message || (r.ok ? 'Wireless ADB refreshed.' : `HTTP ${r.status}`) });
                    } catch {
                      setDeviceFeedback({ status: 'ERROR', message: 'Backend unreachable on :8000.' });
                    }
                  }}
                  className="px-4 py-2 rounded-full bg-white/[0.09] hover:bg-white/[0.16] border border-white/15 text-sm font-medium text-white cursor-pointer"
                >
                  Reconnect Phone
                </button>
              </div>

              {/* Clipboard Sync Input + Action Buttons */}
              <div className="flex flex-wrap items-center gap-2.5">
                <input
                  type="text"
                  value={deviceClipText}
                  onChange={(e) => setDeviceClipText(e.target.value)}
                  placeholder="Optional text to send (leave blank to sync current PC clipboard)..."
                  className="flex-1 min-w-[240px] px-4 py-2.5 rounded-xl bg-white/[0.05] border border-white/15 text-sm text-white placeholder:text-white/45 focus:outline-none focus:border-cyan-400/60"
                />
                <button
                  onClick={async () => {
                    try {
                      const r = await fetch('http://127.0.0.1:8000/api/devices/clipboard/sync', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(deviceClipText.trim() ? { text: deviceClipText.trim() } : {}),
                      });
                      if (!r.ok) {
                        setDeviceFeedback({ status: 'ERROR', message: `Backend returned HTTP ${r.status}.` });
                        return;
                      }
                      const d = await r.json();
                      setDeviceFeedback({ status: d.status, message: d.message || 'Clipboard synced.' });
                      setDeviceClipText('');
                      refreshSectionData('devices');
                    } catch (e) {
                      setDeviceFeedback({ status: 'ERROR', message: `Request failed: ${e}` });
                    }
                  }}
                  className="px-4 py-2.5 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/40 text-sm text-cyan-100 font-medium cursor-pointer"
                >
                  Sync PC → Phone Clipboard
                </button>
                <button
                  onClick={async () => {
                    setDeviceFeedback({ status: 'INFO', message: 'Pulling latest photo from phone & running OCR...' });
                    try {
                      const r = await fetch('http://127.0.0.1:8000/api/devices/snap', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ kind: 'photo', extract_ocr: true }),
                      });
                      if (!r.ok) {
                        setDeviceFeedback({ status: 'ERROR', message: `Backend returned HTTP ${r.status}.` });
                        return;
                      }
                      const d = await r.json();
                      setDeviceFeedback({ status: d.status, message: d.message || 'Snap-to-PC finished.', ocrText: d.ocr_text });
                      refreshSectionData('devices');
                    } catch (e) {
                      setDeviceFeedback({ status: 'ERROR', message: `Snap-to-PC failed: ${e}` });
                    }
                  }}
                  className="px-4 py-2.5 rounded-xl bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-400/40 text-sm text-emerald-100 font-medium cursor-pointer"
                >
                  Grab Last Photo (OCR)
                </button>
                <button
                  onClick={async () => {
                    setDeviceFeedback({ status: 'INFO', message: 'Pulling latest screenshot & running OCR...' });
                    try {
                      const r = await fetch('http://127.0.0.1:8000/api/devices/snap', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ kind: 'screenshot', extract_ocr: true }),
                      });
                      if (!r.ok) {
                        setDeviceFeedback({ status: 'ERROR', message: `Backend returned HTTP ${r.status}.` });
                        return;
                      }
                      const d = await r.json();
                      setDeviceFeedback({ status: d.status, message: d.message || 'Screenshot pulled.', ocrText: d.ocr_text });
                      refreshSectionData('devices');
                    } catch (e) {
                      setDeviceFeedback({ status: 'ERROR', message: `Failed: ${e}` });
                    }
                  }}
                  className="px-4 py-2.5 rounded-xl bg-sky-500/20 hover:bg-sky-500/30 border border-sky-400/40 text-sm text-sky-100 font-medium cursor-pointer"
                >
                  Grab Screenshot (OCR)
                </button>
                <button
                  onClick={async () => {
                    setDeviceFeedback({ status: 'INFO', message: 'Sending ringtone + vibration alert to phone...' });
                    try {
                      const r = await fetch('http://127.0.0.1:8000/api/devices/find-phone', { method: 'POST' });
                      if (!r.ok) {
                        setDeviceFeedback({ status: 'ERROR', message: `Backend returned HTTP ${r.status}.` });
                        return;
                      }
                      const d = await r.json();
                      setDeviceFeedback({ status: d.status, message: d.message || 'Ringing phone...' });
                    } catch (e) {
                      setDeviceFeedback({ status: 'ERROR', message: `Find My Phone failed: ${e}` });
                    }
                  }}
                  className="px-4 py-2.5 rounded-xl bg-amber-500/20 hover:bg-amber-500/30 border border-amber-400/40 text-sm text-amber-100 font-medium cursor-pointer"
                >
                  Find My Phone
                </button>
              </div>

              {/* Action Result / Extracted OCR Output Card */}
              {deviceFeedback && (
                <div className={`p-4 rounded-2xl border text-sm space-y-2 ${
                  deviceFeedback.status === 'ERROR'
                    ? 'bg-rose-500/15 border-rose-400/40 text-rose-100'
                    : deviceFeedback.status === 'INFO'
                    ? 'bg-white/[0.06] border-white/15 text-slate-100'
                    : 'bg-emerald-500/15 border-emerald-400/40 text-emerald-100'
                }`}>
                  <div className="font-semibold">{deviceFeedback.message}</div>
                  {deviceFeedback.ocrText && (
                    <div className="p-3 rounded-xl bg-black/40 border border-white/10 text-white font-mono text-xs max-h-32 overflow-y-auto select-text">
                      {deviceFeedback.ocrText}
                    </div>
                  )}
                </div>
              )}

              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-white/85">Recent Clipboard Bridge History</h3>
                {clipboardHistory.length === 0 ? (
                  <p className="text-sm text-slate-300">No shared clipboard snippets recorded yet (API keys &amp; passwords are auto-blocked).</p>
                ) : clipboardHistory.map((c, idx) => (
                  <div key={c.id || idx} className="p-3 rounded-xl bg-white/[0.045] border border-white/10 text-sm text-slate-100 flex items-center justify-between gap-2">
                    <span className="truncate select-text">{c.text || c.preview}</span>
                    <div className="flex items-center gap-2.5 shrink-0">
                      <span className="text-xs font-mono text-cyan-300">{c.source}</span>
                      <button
                        type="button"
                        onClick={() => navigator.clipboard?.writeText(c.text || '').then(() => showToast('Copied to clipboard.'))}
                        className="px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs text-white cursor-pointer"
                      >
                        Copy
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* PROCESSES VIEW */}
          {activeNav === 'processes' && (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm border-collapse">
                <thead>
                  <tr className="border-b border-white/15 text-slate-300 font-mono text-xs uppercase">
                    <th className="py-2.5 pr-4">PID</th>
                    <th className="py-2.5 pr-4">Process Name</th>
                    <th className="py-2.5 pr-4">RAM (MB)</th>
                    <th className="py-2.5 pr-4">CPU %</th>
                    <th className="py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {processes.map((p) => (
                    <tr key={p.pid} className="border-b border-white/5 hover:bg-white/[0.04]">
                      <td className="py-2 pr-4 font-mono text-cyan-300">{p.pid}</td>
                      <td className="py-2 pr-4 text-white font-medium">{p.name}</td>
                      <td className="py-2 pr-4 font-mono text-slate-200">{p.memory_mb} MB</td>
                      <td className="py-2 pr-4 font-mono text-amber-300">{p.cpu_percent}%</td>
                      <td className="py-2 text-emerald-300 font-mono text-xs uppercase">{p.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* AUDIT LOGS + UNDO VIEW */}
          {activeNav === 'logs' && (
            <div className="space-y-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm text-slate-200">Every routed capability execution with ActionGuard tier &amp; verification status.</span>
                <button
                  onClick={async () => {
                    const r = await fetch('http://127.0.0.1:8000/api/actions/undo', { method: 'POST' });
                    const d = await r.json();
                    showToast(d.message || 'Undo finished.');
                    refreshSectionData('logs');
                  }}
                  className="px-4 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/35 border border-amber-400/50 text-amber-100 text-sm font-medium flex items-center gap-1.5 cursor-pointer"
                >
                  <RotateCcw className="w-4 h-4" />
                  Undo Last Reversible Action
                </button>
              </div>
              <div className="space-y-2">
                {auditLogs.length === 0 ? (
                  <p className="text-sm text-slate-300">No audited actions logged yet.</p>
                ) : auditLogs.map((row) => (
                  <div key={row.id} className="p-3.5 rounded-xl bg-black/45 border border-white/10 text-sm flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="text-white font-medium truncate">[{row.risk_tier}] {row.intent || row.app} — {row.entity}</div>
                      <div className="text-xs text-slate-300 truncate mt-0.5">{row.output_summary || row.status}</div>
                    </div>
                    <span className={`px-2.5 py-1 rounded-full font-mono text-xs shrink-0 ${
                      row.status === 'verified' ? 'bg-emerald-500/20 text-emerald-300' :
                      row.status === 'undone' ? 'bg-amber-500/20 text-amber-300' : 'bg-slate-800 text-slate-200'
                    }`}>
                      {row.status}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* FULL WORKING SYSTEM SETTINGS & WORKSPACE RESTORATION VIEW */}
          {activeNav === 'settings' && (
            <div className="space-y-5">
              {settingsFeedback && (
                <div className={`p-3.5 rounded-2xl border text-sm flex items-center justify-between gap-3 ${
                  settingsFeedback.status === 'ERROR'
                    ? 'bg-rose-500/15 border-rose-400/45 text-rose-100'
                    : 'bg-emerald-500/15 border-emerald-400/45 text-emerald-100'
                }`}>
                  <span className="font-medium">{settingsFeedback.message}</span>
                  <button
                    type="button"
                    onClick={() => setSettingsFeedback(null)}
                    className="px-2.5 py-1 rounded-lg bg-white/10 text-xs text-white cursor-pointer"
                  >
                    Dismiss
                  </button>
                </div>
              )}

              {/* 1. System Services & Privacy Switches */}
              <div className="p-5 rounded-2xl bg-black/40 border border-white/12 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3">
                  <div>
                    <h3 className="text-base font-semibold text-white">Core Services &amp; Privacy Controls</h3>
                    <p className="text-xs text-slate-300 mt-0.5">Live toggles connected directly to ADA Mark VII backend services.</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setCustomizerOpen(true)}
                      className="px-3.5 py-2 rounded-xl bg-white/[0.08] hover:bg-white/[0.14] border border-white/15 text-sm text-white flex items-center gap-1.5 cursor-pointer"
                    >
                      <Sliders className="w-4 h-4 text-cyan-300" />
                      HUD Widgets
                    </button>
                    <button
                      type="button"
                      onClick={() => setIsSettingsModalOpen(true)}
                      className="px-3.5 py-2 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/50 text-sm text-cyan-100 flex items-center gap-1.5 cursor-pointer"
                    >
                      <Settings className="w-4 h-4" />
                      Preferences Modal
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                  {/* Wake Word */}
                  <div className="p-4 rounded-xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-white flex items-center gap-2">
                        <Mic className="w-4 h-4 text-cyan-300" />
                        Hey ADA Wake Word
                      </div>
                      <div className="text-xs text-slate-300 mt-0.5">Engine: {wakeStatus.engine || 'rms+whisper'}</div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const r = await fetch('http://127.0.0.1:8000/api/voice/wake/toggle', { method: 'POST' });
                          const d = await r.json();
                          setWakeStatus(d);
                          setSettingsFeedback({ status: 'OK', message: d.running ? 'Voice wake word activated.' : 'Voice wake word paused.' });
                        } catch {
                          setSettingsFeedback({ status: 'ERROR', message: 'Could not toggle wake word engine.' });
                        }
                      }}
                      className={`px-3.5 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0 ${
                        wakeStatus.running ? 'bg-emerald-500/25 border-emerald-400/60 text-emerald-100' : 'bg-white/10 border-white/15 text-slate-200'
                      }`}
                    >
                      {wakeStatus.running ? 'ON' : 'OFF'}
                    </button>
                  </div>

                  {/* Notification Watcher */}
                  <div className="p-4 rounded-xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-white flex items-center gap-2">
                        <Bell className="w-4 h-4 text-emerald-300" />
                        Phone Notification Sync
                      </div>
                      <div className="text-xs text-slate-300 mt-0.5">Forwarded: {watcherStatus.total_forwarded ?? 0} alert(s)</div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const r = await fetch('http://127.0.0.1:8000/api/messaging/watcher/toggle', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ enabled: !watcherStatus.enabled }),
                          });
                          const d = await r.json();
                          setWatcherStatus(d);
                          setSettingsFeedback({ status: 'OK', message: d.enabled ? 'Phone notification watcher enabled.' : 'Phone notification watcher disabled.' });
                        } catch {
                          setSettingsFeedback({ status: 'ERROR', message: 'Could not toggle phone watcher.' });
                        }
                      }}
                      className={`px-3.5 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0 ${
                        watcherStatus.enabled ? 'bg-emerald-500/25 border-emerald-400/60 text-emerald-100' : 'bg-white/10 border-white/15 text-slate-200'
                      }`}
                    >
                      {watcherStatus.enabled ? 'ENABLED' : 'PAUSED'}
                    </button>
                  </div>

                  {/* Encrypted Recall */}
                  <div className="p-4 rounded-xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-white flex items-center gap-2">
                        <Eye className="w-4 h-4 text-purple-300" />
                        Encrypted Window Recall
                      </div>
                      <div className="text-xs text-slate-300 mt-0.5">Excludes banking, passwords &amp; incognito</div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const r = await fetch('http://127.0.0.1:8000/api/context/recall/toggle', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ paused: !recallPaused }),
                          });
                          const d = await r.json();
                          setRecallPaused(Boolean(d.paused));
                          setSettingsFeedback({ status: 'OK', message: d.paused ? 'Window Recall paused.' : 'Window Recall active.' });
                        } catch {
                          setSettingsFeedback({ status: 'ERROR', message: 'Could not toggle Window Recall.' });
                        }
                      }}
                      className={`px-3.5 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0 ${
                        !recallPaused ? 'bg-cyan-500/25 border-cyan-400/60 text-cyan-100' : 'bg-amber-500/20 border-amber-400/50 text-amber-100'
                      }`}
                    >
                      {recallPaused ? 'PAUSED' : 'ACTIVE'}
                    </button>
                  </div>

                  {/* Webcam Hand Gestures */}
                  <div className="p-4 rounded-xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-white flex items-center gap-2">
                        <Hand className="w-4 h-4 text-amber-300" />
                        Webcam Hand Gestures
                      </div>
                      <div className="text-xs text-slate-300 mt-0.5">Defaults to OFF at startup</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        toggleHandGestures();
                        setSettingsFeedback({ status: 'OK', message: `Hand gestures ${!isHandGesturesEnabled ? 'enabled' : 'disabled'}.` });
                      }}
                      className={`px-3.5 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0 ${
                        isHandGesturesEnabled ? 'bg-amber-500/25 border-amber-400/60 text-amber-100' : 'bg-white/10 border-white/15 text-slate-200'
                      }`}
                    >
                      {isHandGesturesEnabled ? 'ON' : 'OFF'}
                    </button>
                  </div>
                </div>

                {/* Focus Shield Mode Selector */}
                <div className="p-4 rounded-xl bg-white/[0.04] border border-white/10 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-sm font-semibold text-white flex items-center gap-2">
                      <Moon className="w-4 h-4 text-cyan-300" />
                      Focus Shield Mode (3D GPU &amp; Notification Filter)
                    </div>
                    <div className="text-xs text-slate-300 mt-0.5">Gaming mode pauses background 3D orb frames to protect RTX 3050 FPS.</div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {(['normal', 'deep_work', 'gaming'] as FocusMode[]).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        onClick={async () => {
                          setFocusMode(mode);
                          if (mode === 'gaming') useWidgetStore.getState().setHandGesturesEnabled(false);
                          try {
                            await fetch('http://127.0.0.1:8000/api/focus/mode', {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ mode }),
                            });
                            setSettingsFeedback({ status: 'OK', message: `Focus Shield switched to ${mode.replace('_', ' ').toUpperCase()}.` });
                          } catch {
                            setSettingsFeedback({ status: 'ERROR', message: 'Failed to update Focus Shield mode.' });
                          }
                        }}
                        className={`px-3.5 py-2 rounded-xl text-sm font-medium border cursor-pointer ${
                          focusMode === mode ? 'bg-cyan-500/25 border-cyan-400/70 text-white' : 'bg-white/[0.06] border-white/15 text-slate-300 hover:text-white'
                        }`}
                      >
                        {mode === 'normal' ? 'Normal' : mode === 'deep_work' ? 'Deep Work' : 'Gaming • 3D Eco'}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* 2. AI Providers, Security Tunnel & Skills */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="p-5 rounded-2xl bg-black/40 border border-white/12 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-base font-semibold text-white flex items-center gap-2">
                      <Lock className="w-4 h-4 text-amber-300" />
                      Perimeter Security &amp; Remote Tunnel
                    </h3>
                    <button
                      type="button"
                      onClick={async () => {
                        const endpoint = tunnelStatus.active
                          ? 'http://127.0.0.1:8000/api/cloud/tunnel/stop'
                          : 'http://127.0.0.1:8000/api/cloud/tunnel/start';
                        try {
                          const r = await fetch(endpoint, { method: 'POST' });
                          const d = await r.json().catch(() => ({}));
                          setSettingsFeedback({ status: r.ok ? 'OK' : 'ERROR', message: d.message || d.public_url || (r.ok ? 'Tunnel state updated.' : `HTTP ${r.status}`) });
                          refreshSectionData('settings');
                        } catch {
                          setSettingsFeedback({ status: 'ERROR', message: 'Could not reach Cloudflare tunnel endpoint.' });
                        }
                      }}
                      className={`px-3.5 py-1.5 rounded-xl text-sm font-medium border cursor-pointer ${
                        tunnelStatus.active ? 'bg-rose-500/20 border-rose-400/50 text-rose-100' : 'bg-emerald-500/20 border-emerald-400/50 text-emerald-100'
                      }`}
                    >
                      {tunnelStatus.active ? 'Kill Tunnel' : 'Start Remote Tunnel'}
                    </button>
                  </div>
                  <p className="text-sm text-slate-200">
                    {tunnelStatus.active ? `Active URL: ${tunnelStatus.public_url}` : 'Local-only mode active (6-digit PIN + rate limiting guard /mobile & /ws/worker).'}
                  </p>
                  {pendingActions.length > 0 && (
                    <div className="space-y-2 pt-2 border-t border-white/10">
                      <div className="text-xs font-semibold uppercase text-amber-300">Pending ActionGuard Approvals ({pendingActions.length})</div>
                      {pendingActions.map((act) => (
                        <div key={act.confirmation_id} className="p-3 rounded-xl bg-amber-500/10 border border-amber-400/35 flex items-center justify-between gap-2 text-sm">
                          <span className="text-white truncate">{act.prompt || act.confirmation_id}</span>
                          <button
                            type="button"
                            onClick={async () => {
                              await fetch('http://127.0.0.1:8000/api/actions/confirm', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ confirmation_id: act.confirmation_id, approved: true }),
                              });
                              refreshSectionData('settings');
                            }}
                            className="px-3 py-1 rounded-lg bg-emerald-500/25 text-emerald-100 text-xs font-semibold cursor-pointer shrink-0"
                          >
                            Approve
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="p-5 rounded-2xl bg-black/40 border border-white/12 space-y-3">
                  <div className="flex items-center justify-between">
                    <h3 className="text-base font-semibold text-white flex items-center gap-2">
                      <Shield className="w-4 h-4 text-cyan-300" />
                      AI Providers &amp; Sandboxed Skills ({skillsList.length})
                    </h3>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const r = await fetch('http://127.0.0.1:8000/integrations/test_all', { method: 'POST' });
                          const d = await r.json();
                          setSettingsFeedback({ status: 'OK', message: `Verified ${Object.keys(d.results || {}).length} integration(s).` });
                        } catch {
                          setSettingsFeedback({ status: 'ERROR', message: 'Integration verification failed.' });
                        }
                      }}
                      className="px-3.5 py-1.5 rounded-xl bg-cyan-500/20 border border-cyan-400/45 text-sm text-cyan-100 cursor-pointer"
                    >
                      Verify Integrations
                    </button>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {(healthProviders.length ? healthProviders : ['groq', 'gemini', 'openrouter', 'ollama']).map((p) => (
                      <span key={p} className="px-3 py-1 rounded-full bg-white/[0.07] border border-white/15 text-xs font-mono uppercase text-cyan-200">
                        {p}
                      </span>
                    ))}
                    {integrations.map((intg) => (
                      <span key={intg.id} className="px-3 py-1 rounded-full bg-emerald-500/15 border border-emerald-400/35 text-xs text-emerald-200">
                        {intg.name}: {intg.connected ? 'Ready' : 'Off'}
                      </span>
                    ))}
                  </div>
                  <div className="space-y-1.5 max-h-32 overflow-y-auto cyber-scrollbar">
                    {skillsList.map((sk) => (
                      <div key={sk.name} className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-white/[0.04] border border-white/10 text-sm">
                        <span className="text-white font-medium truncate">{sk.name} <span className="text-xs text-slate-300">({sk.status})</span></span>
                        {sk.status === 'pending' ? (
                          <button
                            type="button"
                            onClick={async () => {
                              await fetch(`http://127.0.0.1:8000/api/skills/${sk.name}/approve`, { method: 'POST' });
                              setSettingsFeedback({ status: 'OK', message: `Approved AST skill '${sk.name}'.` });
                              refreshSectionData('settings');
                            }}
                            className="px-2.5 py-1 rounded-lg bg-emerald-500/25 text-emerald-100 text-xs cursor-pointer"
                          >
                            Approve
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={async () => {
                              const r = await fetch(`http://127.0.0.1:8000/api/skills/${sk.name}/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
                              const d = await r.json();
                              setSettingsFeedback({ status: d.status === 'SUCCESS' ? 'OK' : 'ERROR', message: `Skill '${sk.name}': ${d.status} (${d.duration_ms ?? 0}ms)` });
                            }}
                            className="px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs text-cyan-200 cursor-pointer"
                          >
                            Run
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* 3. Digital Workspace Snapshots */}
              <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-2xl bg-black/40 border border-cyan-500/25">
                <div>
                  <div className="text-base font-semibold text-white">Digital Workspace Snapshots</div>
                  <div className="text-sm text-slate-300">Saves non-sensitive IDE folders &amp; public browser URLs (zero passwords or incognito tabs).</div>
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const r = await fetch('http://127.0.0.1:8000/api/workspace/save', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ name: 'coding', capture_live: true }),
                      });
                      if (!r.ok) {
                        setSettingsFeedback({ status: 'ERROR', message: `Snapshot failed: HTTP ${r.status}` });
                        return;
                      }
                      setSettingsFeedback({ status: 'OK', message: 'Saved coding workspace snapshot cleanly.' });
                      showToast('Saved coding workspace profile.');
                      refreshSectionData('settings');
                    } catch {
                      setSettingsFeedback({ status: 'ERROR', message: 'Could not reach workspace snapshot endpoint.' });
                    }
                  }}
                  className="px-4 py-2 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/50 text-sm font-medium text-cyan-100 flex items-center gap-2 cursor-pointer"
                >
                  <CheckCircle2 className="w-4 h-4" />
                  Snapshot Current Coding Setup
                </button>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                {workspaces.length === 0 ? (
                  <p className="text-sm text-slate-300">No saved workspace profiles yet. Click Snapshot above or say "ADA, save my workspace".</p>
                ) : workspaces.map((wp) => (
                  <div key={wp.name} className="p-4 rounded-2xl bg-black/45 border border-white/12 space-y-2 text-sm">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-white flex items-center gap-2"><FolderOpen className="w-4 h-4 text-cyan-400" />{wp.name}</span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            const r = await fetch('http://127.0.0.1:8000/api/workspace/restore', {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ name: wp.name }),
                            });
                            const d = await r.json();
                            setSettingsFeedback({ status: 'OK', message: d.message || 'Workspace restored.' });
                            showToast(d.message || 'Workspace restored.');
                          }}
                          className="px-3 py-1 rounded-lg bg-emerald-500/20 border border-emerald-400/50 text-sm text-emerald-100 cursor-pointer"
                        >
                          Restore
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await fetch(`http://127.0.0.1:8000/api/workspace/${wp.name}`, { method: 'DELETE' });
                            setSettingsFeedback({ status: 'OK', message: `Deleted snapshot '${wp.name}'.` });
                            refreshSectionData('settings');
                          }}
                          className="p-1.5 rounded-lg bg-rose-500/20 text-rose-200 cursor-pointer"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </div>
                    </div>
                    <div className="text-xs text-slate-300 truncate">IDEs: {(wp.ide_paths || []).join(', ') || 'None'}</div>
                    <div className="text-xs text-slate-300 truncate">URLs: {(wp.urls || []).length} safe tab(s)</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Corner Accent Reticles */}
      <div className="fixed top-14 left-2 w-4 h-4 border-t border-l border-cyan-400/40 pointer-events-none" />
      <div className="fixed top-14 right-2 w-4 h-4 border-t border-r border-cyan-400/40 pointer-events-none" />
      <div className="fixed bottom-2 left-2 w-4 h-4 border-b border-l border-cyan-400/40 pointer-events-none" />
      <div className="fixed bottom-2 right-2 w-4 h-4 border-b border-r border-cyan-400/40 pointer-events-none" />

      <MemoryExplorer
        isOpen={isMemoryOpen}
        onClose={() => {
          setIsMemoryOpen(false);
        }}
      />
      <SettingsModal
        isOpen={isSettingsModalOpen}
        onClose={() => {
          setIsSettingsModalOpen(false);
          refreshSectionData('settings');
        }}
      />
    </div>
  );
};
