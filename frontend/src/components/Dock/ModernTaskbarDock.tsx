import React, { useEffect, useState, useCallback, useRef } from 'react';
import {
  Search,
  Bell,
  ChevronUp,
  Wifi,
  Volume2,
  VolumeX,
  BatteryCharging,
  Battery,
  X,
  MoreHorizontal,
} from 'lucide-react';

const API_BASE = 'http://127.0.0.1:8000';
const WS_EVENTS_URL = 'ws://127.0.0.1:8000/ws/events';

interface DockTheme {
  id: string;
  name: string;
  layout: 'floating_single' | 'segmented' | 'dual_island';
  mode: 'dark' | 'light';
  bar_bg: string;
  bar_border: string;
  pill_bg: string;
  text: string;
  subtext: string;
  accent: string;
  icon_tile_bg: string;
  radius: number;
  magnify: boolean;
}

interface DockApp {
  id: string;
  label: string;
  title: string;
  icon: string;
  running: boolean;
  active: boolean;
  pinned: boolean;
}

interface DockState {
  config: {
    enabled: boolean;
    theme_id: string;
    hide_native_taskbar: boolean;
    show_notifications: boolean;
    bottom_offset: number;
    scale: number;
  };
  active_theme: DockTheme;
  apps: DockApp[];
  tray: {
    battery_percent: number | null;
    charging: boolean;
    volume_percent: number | null;
    muted: boolean;
    online: boolean;
  };
}

interface LiveNotif {
  id: string;
  sender: string;
  platform: string;
  message: string;
}

const Win11StartIcon: React.FC = () => (
  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="win11g" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#4CC2FF" />
        <stop offset="100%" stopColor="#0078D4" />
      </linearGradient>
    </defs>
    <rect x="2" y="2" width="9.2" height="9.2" rx="1.6" fill="url(#win11g)" />
    <rect x="12.8" y="2" width="9.2" height="9.2" rx="1.6" fill="url(#win11g)" />
    <rect x="2" y="12.8" width="9.2" height="9.2" rx="1.6" fill="url(#win11g)" />
    <rect x="12.8" y="12.8" width="9.2" height="9.2" rx="1.6" fill="url(#win11g)" />
  </svg>
);

const TaskViewIcon: React.FC<{ color: string }> = ({ color }) => (
  <svg width="16" height="16" viewBox="0 0 18 18" fill="none" aria-hidden="true">
    <rect x="2" y="4" width="9" height="9" rx="1.6" stroke={color} strokeWidth="1.4" />
    <rect x="7" y="6" width="9" height="9" rx="1.6" fill="transparent" stroke={color} strokeWidth="1.4" />
  </svg>
);

const FALLBACK_COLORS = ['#3b82f6', '#10b981', '#f59e0b', '#6366f1', '#ec4899'];

export const ModernTaskbarDock: React.FC = () => {
  const [dockState, setDockState] = useState<DockState | null>(null);
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [notif, setNotif] = useState<LiveNotif | null>(null);
  const [now, setNow] = useState<Date>(new Date());
  const wsRef = useRef<WebSocket | null>(null);

  const fetchState = useCallback(async () => {
    try {
      const r = await fetch(`${API_BASE}/api/dock/state`);
      if (!r.ok) return;
      const d: DockState = await r.json();
      setDockState(d);
      try {
        (window as any).electronAPI?.setDockVisible?.(Boolean(d.config?.enabled));
      } catch {}
    } catch {}
  }, []);

  useEffect(() => {
    fetchState();
    const stateTimer = setInterval(fetchState, 2500);
    const clockTimer = setInterval(() => setNow(new Date()), 1000);
    const unsub = (window as any).electronAPI?.onDockConfigChanged?.(() => fetchState());
    return () => {
      clearInterval(stateTimer);
      clearInterval(clockTimer);
      if (typeof unsub === 'function') unsub();
    };
  }, [fetchState]);

  useEffect(() => {
    let retryTimer: ReturnType<typeof setTimeout>;
    let closed = false;
    const connect = () => {
      if (closed) return;
      try {
        const ws = new WebSocket(WS_EVENTS_URL);
        wsRef.current = ws;
        ws.onmessage = (evt) => {
          try {
            const msg = JSON.parse(evt.data);
            if (msg.type === 'INCOMING_MESSAGE' && msg.payload) {
              const p = msg.payload;
              const line = Array.isArray(p.messages) && p.messages.length > 0
                ? String(p.messages[p.messages.length - 1])
                : String(p.message || '');
              setNotif({
                id: String(p.id || Date.now()),
                sender: String(p.sender || p.platform || 'Notification'),
                platform: String(p.platform || ''),
                message: line,
              });
            } else if (msg.type === 'MESSAGE_DISMISSED' && msg.payload?.clear_all) {
              setNotif(null);
            }
          } catch {}
        };
        ws.onclose = () => {
          if (!closed) retryTimer = setTimeout(connect, 2500);
        };
      } catch {
        if (!closed) retryTimer = setTimeout(connect, 3000);
      }
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retryTimer);
      try {
        wsRef.current?.close();
      } catch {}
    };
  }, []);

  const setInteractive = (interactive: boolean) => {
    try {
      (window as any).electronAPI?.setDockIgnoreMouse?.(!interactive);
    } catch {}
  };

  const runAction = async (action: string, target = '') => {
    try {
      await fetch(`${API_BASE}/api/dock/action`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, target }),
      });
      setTimeout(fetchState, 350);
    } catch {}
  };

  if (!dockState || !dockState.config?.enabled) {
    return null;
  }

  const theme = dockState.active_theme;
  const isLight = theme.mode === 'light';
  const showNotif = Boolean(dockState.config.show_notifications);
  const bottomOffset = dockState.config.bottom_offset ?? 7;
  const scale = dockState.config.scale ?? 1.0;

  const hoverBg = isLight ? 'rgba(0, 0, 0, 0.065)' : 'rgba(255, 255, 255, 0.10)';
  const activeBg = isLight ? 'rgba(0, 0, 0, 0.085)' : 'rgba(255, 255, 255, 0.12)';
  const dividerColor = isLight ? 'rgba(24, 24, 27, 0.16)' : 'rgba(255, 255, 255, 0.14)';

  const surfaceStyle = (bg?: string): React.CSSProperties => ({
    background: bg || theme.bar_bg,
    border: `1px solid ${theme.bar_border}`,
    borderRadius: `${theme.radius}px`,
    backdropFilter: 'blur(34px) saturate(165%)',
    WebkitBackdropFilter: 'blur(34px) saturate(165%)',
    boxShadow: isLight
      ? '0 8px 26px -6px rgba(15, 23, 42, 0.20), inset 0 1px 0 rgba(255, 255, 255, 0.85)'
      : '0 10px 30px -8px rgba(0, 0, 0, 0.58), inset 0 1px 0 rgba(255, 255, 255, 0.14)',
    color: theme.text,
    fontFamily: "'Segoe UI Variable Text', 'Segoe UI', system-ui, -apple-system, sans-serif",
  });

  const timeStr = now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const dateStr = now.toLocaleDateString([], { day: '2-digit', month: '2-digit', year: 'numeric' });
  const batPct = dockState.tray.battery_percent;
  const volMuted = dockState.tray.muted;

  const appButtons = dockState.apps.map((app, idx) => {
    const isHov = hoveredIdx === idx;
    const dist = hoveredIdx === null ? 99 : Math.abs(hoveredIdx - idx);
    let transform = 'none';
    if (theme.magnify) {
      if (dist === 0) transform = 'translateY(-7px) scale(1.24)';
      else if (dist === 1) transform = 'translateY(-3px) scale(1.10)';
    }

    const tipText = app.title && app.title !== app.label ? `${app.label} — ${app.title}` : app.label;
    return (
      <button
        key={app.id}
        type="button"
        onMouseEnter={() => setHoveredIdx(idx)}
        onMouseLeave={() => setHoveredIdx(null)}
        onClick={() => runAction('launch_app', app.id)}
        className="relative flex items-center justify-center w-10 h-10 rounded-[8px] transition-all duration-150 cursor-pointer shrink-0"
        style={{
          transform,
          background: isHov ? hoverBg : app.active ? activeBg : 'transparent',
        }}
      >
        {isHov && (
          <div
            className="absolute -top-9 left-1/2 -translate-x-1/2 px-2.5 py-1 rounded-md text-[11px] font-normal whitespace-nowrap max-w-[240px] truncate pointer-events-none"
            style={{
              background: isLight ? 'rgba(255,255,255,0.92)' : 'rgba(28,32,40,0.92)',
              color: isLight ? '#18181b' : '#f8fafc',
              border: `1px solid ${dividerColor}`,
              boxShadow: '0 4px 12px rgba(0,0,0,0.28)',
            }}
          >
            {tipText}
          </div>
        )}
        {app.icon ? (
          <img
            src={app.icon}
            alt={app.label}
            draggable={false}
            className="w-[24px] h-[24px] object-contain pointer-events-none"
          />
        ) : (
          <div
            className="w-[22px] h-[22px] rounded-md flex items-center justify-center text-[11px] font-semibold text-white"
            style={{ background: FALLBACK_COLORS[idx % FALLBACK_COLORS.length] }}
          >
            {(app.label || '?')[0].toUpperCase()}
          </div>
        )}
        {app.running && (
          <span
            className="absolute bottom-[3px] h-[3px] rounded-full transition-all duration-150"
            style={{
              width: app.active ? '16px' : '6px',
              background: app.active
                ? theme.accent
                : isLight
                  ? 'rgba(24,24,27,0.45)'
                  : 'rgba(255,255,255,0.52)',
            }}
          />
        )}
      </button>
    );
  });

  const startBtn = (
    <button
      type="button"
      title="Start"
      onClick={() => runAction('start_menu')}
      className="flex items-center justify-center w-10 h-10 rounded-[8px] transition-colors cursor-pointer shrink-0"
      style={{ background: 'transparent' }}
      onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
    >
      <Win11StartIcon />
    </button>
  );

  const searchBtn = (
    <button
      type="button"
      title="Search"
      onClick={() => runAction('search')}
      className="flex items-center justify-center w-9 h-9 rounded-[8px] transition-colors cursor-pointer shrink-0"
      style={{ color: theme.text }}
      onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
    >
      <Search className="w-[15px] h-[15px]" strokeWidth={1.75} />
    </button>
  );

  const taskViewBtn = (
    <button
      type="button"
      title="Task View"
      onClick={() => runAction('task_view')}
      className="flex items-center justify-center w-9 h-9 rounded-[8px] transition-colors cursor-pointer shrink-0"
      onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
    >
      <TaskViewIcon color={theme.text} />
    </button>
  );

  const bellBtn = (
    <button
      type="button"
      title="Notifications / Dynamic Island"
      onClick={() => (window as any).electronAPI?.toggleIsland?.()}
      className="relative flex items-center justify-center w-9 h-9 rounded-[8px] transition-colors cursor-pointer shrink-0"
      style={{ color: theme.text }}
      onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
      onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
    >
      <Bell className="w-[15px] h-[15px]" strokeWidth={1.7} />
      {notif && <span className="absolute top-2 right-2 w-1.5 h-1.5 rounded-full bg-sky-400" />}
    </button>
  );

  const notifChip = showNotif && notif ? (
    <div
      className="flex items-center gap-2 pl-2 pr-1.5 h-8 rounded-[8px] max-w-[215px]"
      style={{
        background: isLight ? 'rgba(255,255,255,0.58)' : 'rgba(255,255,255,0.08)',
        border: `1px solid ${dividerColor}`,
      }}
    >
      <span className="w-2 h-2 rounded-full bg-emerald-500 shrink-0" />
      <button
        type="button"
        onClick={() => (window as any).electronAPI?.toggleIsland?.()}
        className="text-left min-w-0 cursor-pointer leading-tight"
      >
        <div className="text-[11px] font-semibold truncate" style={{ color: theme.text }}>
          {notif.sender}
        </div>
        <div className="text-[10px] truncate" style={{ color: theme.subtext }}>
          {notif.message}
        </div>
      </button>
      <button
        type="button"
        aria-label="Dismiss notification"
        onClick={() => setNotif(null)}
        className="p-0.5 rounded opacity-70 hover:opacity-100 cursor-pointer shrink-0"
        style={{ color: theme.text }}
      >
        <X className="w-3 h-3" />
      </button>
    </div>
  ) : null;

  const trayContent = (showEng: boolean) => (
    <div className="flex items-center gap-0.5">
      {showEng ? (
        <>
          <button
            type="button"
            title="Battery"
            onClick={() => runAction('open_settings', 'battery')}
            className="flex items-center gap-1 px-1.5 h-8 rounded-[7px] cursor-pointer text-[11px]"
            style={{ color: theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            {dockState.tray.charging ? <BatteryCharging className="w-[15px] h-[15px]" strokeWidth={1.7} /> : <Battery className="w-[15px] h-[15px]" strokeWidth={1.7} />}
            {batPct !== null && <span className="tabular-nums">{batPct}%</span>}
          </button>
          <button
            type="button"
            title="Volume (click to mute)"
            onClick={() => runAction('mute_toggle')}
            className="w-7 h-8 rounded-[7px] flex items-center justify-center cursor-pointer"
            style={{ color: volMuted ? '#ef4444' : theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            {volMuted ? <VolumeX className="w-[14px] h-[14px]" strokeWidth={1.7} /> : <Volume2 className="w-[14px] h-[14px]" strokeWidth={1.7} />}
          </button>
          <button
            type="button"
            title="Wi-Fi"
            onClick={() => runAction('open_settings', 'wifi')}
            className="w-7 h-8 rounded-[7px] flex items-center justify-center cursor-pointer"
            style={{ color: theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            <Wifi className="w-[14px] h-[14px]" strokeWidth={1.7} />
          </button>
          <button
            type="button"
            title="Open NOVA"
            onClick={() => (window as any).electronAPI?.showMainWindow?.()}
            className="w-6 h-8 rounded-[7px] flex items-center justify-center cursor-pointer opacity-75 hover:opacity-100"
            style={{ color: theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            <MoreHorizontal className="w-[14px] h-[14px]" />
          </button>
          <div className="w-px h-4 mx-1" style={{ background: dividerColor }} />
          <div className="text-[11px] font-medium px-1" style={{ color: theme.text }}>ENG</div>
        </>
      ) : (
        <>
          <button
            type="button"
            title="Open NOVA"
            onClick={() => (window as any).electronAPI?.showMainWindow?.()}
            className="w-7 h-8 rounded-[7px] flex items-center justify-center cursor-pointer"
            style={{ color: theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            <ChevronUp className="w-[14px] h-[14px]" strokeWidth={1.8} />
          </button>
          <button
            type="button"
            title="Wi-Fi"
            onClick={() => runAction('open_settings', 'wifi')}
            className="w-7 h-8 rounded-[7px] flex items-center justify-center cursor-pointer"
            style={{ color: theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            <Wifi className="w-[14px] h-[14px]" strokeWidth={1.7} />
          </button>
          <button
            type="button"
            title="Volume (click to mute)"
            onClick={() => runAction('mute_toggle')}
            className="w-7 h-8 rounded-[7px] flex items-center justify-center cursor-pointer"
            style={{ color: volMuted ? '#ef4444' : theme.text }}
            onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
          >
            {volMuted ? <VolumeX className="w-[14px] h-[14px]" strokeWidth={1.7} /> : <Volume2 className="w-[14px] h-[14px]" strokeWidth={1.7} />}
          </button>
          {batPct !== null && (
            <button
              type="button"
              title={`Battery ${batPct}%`}
              onClick={() => runAction('open_settings', 'battery')}
              className="flex items-center gap-1 px-1 h-8 rounded-[7px] cursor-pointer text-[11px]"
              style={{ color: theme.text }}
              onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
              onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
            >
              {dockState.tray.charging ? <BatteryCharging className="w-[14px] h-[14px]" strokeWidth={1.7} /> : <Battery className="w-[14px] h-[14px]" strokeWidth={1.7} />}
            </button>
          )}
        </>
      )}
      <button
        type="button"
        title="Date & Time"
        onClick={() => runAction('open_settings', 'clock')}
        className="text-right leading-[1.22] px-2 py-1 rounded-[7px] cursor-pointer"
        onMouseEnter={(e) => (e.currentTarget.style.background = hoverBg)}
        onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
      >
        <div className="text-[12px] font-normal tabular-nums" style={{ color: theme.text }}>{timeStr}</div>
        <div className="text-[11px] font-normal tabular-nums" style={{ color: theme.subtext }}>{dateStr}</div>
      </button>
    </div>
  );

  return (
    <div
      className="fixed inset-x-0 flex items-end justify-center pointer-events-none select-none px-3"
      style={{
        bottom: `${bottomOffset}px`,
        transform: `scale(${scale})`,
        transformOrigin: 'bottom center',
      }}
    >
      {/* 1. Windhawk Liquid Glass Dock */}
      {theme.layout === 'floating_single' && (
        <div className="flex items-center gap-2 pointer-events-none">
          <div
            className="flex items-center gap-0.5 px-2.5 h-[50px] pointer-events-auto"
            style={surfaceStyle(theme.bar_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => {
              setHoveredIdx(null);
              setInteractive(false);
            }}
          >
            {startBtn}
            {searchBtn}
            {taskViewBtn}
            <div className="w-px h-5 mx-1.5" style={{ background: dividerColor }} />
            <div className="flex items-center gap-0.5">{appButtons}</div>
            <div className="w-px h-5 mx-1.5" style={{ background: dividerColor }} />
            {trayContent(false)}
          </div>
        </div>
      )}

      {/* 2. Segmented Glass (Dark / Light) */}
      {theme.layout === 'segmented' && (
        <div className="flex items-center gap-1.5 pointer-events-none">
          <div
            className="flex items-center px-1.5 h-[46px] pointer-events-auto"
            style={surfaceStyle(theme.bar_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => setInteractive(false)}
          >
            {startBtn}
          </div>
          <div
            className="flex items-center gap-0.5 px-2 h-[46px] pointer-events-auto"
            style={surfaceStyle(theme.bar_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => {
              setHoveredIdx(null);
              setInteractive(false);
            }}
          >
            {appButtons}
          </div>
          <div
            className="flex items-center gap-0.5 px-2 h-[46px] pointer-events-auto"
            style={surfaceStyle(theme.bar_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => setInteractive(false)}
          >
            {searchBtn}
            {taskViewBtn}
            {bellBtn}
            {notifChip}
          </div>
          <div
            className="flex items-center px-2 h-[46px] pointer-events-auto"
            style={surfaceStyle(theme.pill_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => setInteractive(false)}
          >
            {trayContent(true)}
          </div>
        </div>
      )}

      {/* 3. Dual Island (Obsidian / Lavender) */}
      {theme.layout === 'dual_island' && (
        <div className="w-full max-w-[1900px] flex items-center gap-2 pointer-events-none">
          <div
            className="flex-1 flex items-center justify-between px-2.5 h-[46px] pointer-events-auto"
            style={surfaceStyle(theme.bar_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => {
              setHoveredIdx(null);
              setInteractive(false);
            }}
          >
            <div className="flex items-center gap-0.5">
              {startBtn}
              <div className="w-px h-5 mx-1.5" style={{ background: dividerColor }} />
              {appButtons}
            </div>
            <div className="flex items-center gap-1">
              <div className="w-px h-5 mr-1" style={{ background: dividerColor }} />
              {searchBtn}
              {taskViewBtn}
              {bellBtn}
              {notifChip}
            </div>
          </div>
          <div
            className="flex items-center px-2 h-[46px] pointer-events-auto shrink-0"
            style={surfaceStyle(theme.pill_bg)}
            onMouseEnter={() => setInteractive(true)}
            onMouseLeave={() => setInteractive(false)}
          >
            {trayContent(true)}
          </div>
        </div>
      )}
    </div>
  );
};
