import React, { useState, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  X, Settings2, Cpu, Shield, Blocks, Eye, Radio,
  CheckCircle2, Sliders, Lock, Bell, Mic, RefreshCw
} from 'lucide-react';
import clsx from 'clsx';
import { useNovaStore, type FocusMode } from '../../store/useNovaStore';
import { useWidgetStore } from '../../store/useWidgetStore';

interface SettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

const API_BASE = 'http://127.0.0.1:8000';

export const SettingsModal: React.FC<SettingsModalProps> = ({ isOpen, onClose }) => {
  const [activeTab, setActiveTab] = useState<'general' | 'providers' | 'security' | 'skills' | 'appearance'>('general');
  const { focusMode, setFocusMode } = useNovaStore();
  const {
    isHandGesturesEnabled,
    toggleHandGestures,
    setHandGesturesEnabled,
    isLiveVisionOpen,
    toggleLiveVision,
    setCustomizerOpen,
  } = useWidgetStore();

  const [wakeStatus, setWakeStatus] = useState<{ running?: boolean; engine?: string }>({});
  const [watcherStatus, setWatcherStatus] = useState<{ enabled?: boolean; running?: boolean }>({});
  const [recallPaused, setRecallPaused] = useState(false);
  const [healthProviders, setHealthProviders] = useState<string[]>([]);
  const [ollamaInfo, setOllamaInfo] = useState<{ available?: boolean; default_model?: string; installed_models?: string[] }>({});
  const [integrations, setIntegrations] = useState<any[]>([]);
  const [tunnelStatus, setTunnelStatus] = useState<{ active?: boolean; public_url?: string; binary_installed?: boolean }>({});
  const [skills, setSkills] = useState<any[]>([]);
  const [statusBanner, setStatusBanner] = useState<string>('');
  const [loading, setLoading] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [hRes, wRes, mRes, rRes, oRes, iRes, tRes, sRes] = await Promise.allSettled([
        fetch(`${API_BASE}/health`),
        fetch(`${API_BASE}/api/voice/wake/status`),
        fetch(`${API_BASE}/api/messaging/watcher/status`),
        fetch(`${API_BASE}/api/context/recall?limit=1`),
        fetch(`${API_BASE}/api/providers/ollama/status`),
        fetch(`${API_BASE}/integrations`),
        fetch(`${API_BASE}/api/cloud/tunnel/status`),
        fetch(`${API_BASE}/api/skills`),
      ]);

      if (hRes.status === 'fulfilled' && hRes.value.ok) {
        const d = await hRes.value.json();
        setHealthProviders(Array.isArray(d.providers) ? d.providers : []);
      }
      if (wRes.status === 'fulfilled' && wRes.value.ok) setWakeStatus(await wRes.value.json());
      if (mRes.status === 'fulfilled' && mRes.value.ok) setWatcherStatus(await mRes.value.json());
      if (rRes.status === 'fulfilled' && rRes.value.ok) {
        const d = await rRes.value.json();
        setRecallPaused(Boolean(d?.meta?.paused));
      }
      if (oRes.status === 'fulfilled' && oRes.value.ok) setOllamaInfo(await oRes.value.json());
      if (iRes.status === 'fulfilled' && iRes.value.ok) setIntegrations(await iRes.value.json());
      if (tRes.status === 'fulfilled' && tRes.value.ok) setTunnelStatus(await tRes.value.json());
      if (sRes.status === 'fulfilled' && sRes.value.ok) {
        const d = await sRes.value.json();
        setSkills(Array.isArray(d.skills) ? d.skills : []);
      }
    } catch {
      setStatusBanner('Backend unreachable on :8000.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isOpen) loadAll();
  }, [isOpen, loadAll]);

  const changeFocusMode = async (mode: FocusMode) => {
    setFocusMode(mode);
    if (mode === 'gaming') setHandGesturesEnabled(false);
    try {
      const r = await fetch(`${API_BASE}/api/focus/mode`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
      setStatusBanner(r.ok ? `Focus Shield switched to ${mode.replace('_', ' ').toUpperCase()}.` : `HTTP ${r.status}`);
    } catch {
      setStatusBanner('Could not reach Focus Shield endpoint.');
    }
  };

  const tabs: { id: 'general' | 'providers' | 'security' | 'skills' | 'appearance'; label: string; icon: React.ReactNode }[] = [
    { id: 'general', label: 'General & Privacy', icon: <Settings2 className="w-4 h-4" /> },
    { id: 'providers', label: 'AI & Integrations', icon: <Cpu className="w-4 h-4" /> },
    { id: 'security', label: 'Security & Remote', icon: <Shield className="w-4 h-4" /> },
    { id: 'skills', label: 'Skills Sandbox', icon: <Blocks className="w-4 h-4" /> },
    { id: 'appearance', label: 'HUD & Display', icon: <Sliders className="w-4 h-4" /> },
  ];

  return (
    <AnimatePresence>
      {isOpen && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center p-4 sm:p-6 bg-black/75 backdrop-blur-xl pointer-events-auto"
          onClick={onClose}
        >
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: 16 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 16 }}
            onClick={(e) => e.stopPropagation()}
            className="relative w-full max-w-4xl h-[700px] max-h-[88vh] rounded-[28px] flex overflow-hidden text-white"
            style={{
              background: 'rgba(8, 12, 20, 0.95)',
              backdropFilter: 'blur(44px) saturate(180%)',
              boxShadow:
                'inset 0 1px 0 rgba(255,255,255,0.18), inset 0 0 0 1px rgba(255,255,255,0.08), 0 32px 80px -16px rgba(0,0,0,0.88)',
            }}
          >
            {/* Sidebar */}
            <div className="w-64 bg-black/35 border-r border-white/[0.08] flex flex-col p-5">
              <div className="px-2 pb-5">
                <h2 className="text-lg font-semibold text-white tracking-tight">System Preferences</h2>
                <p className="text-xs text-slate-300 mt-0.5">ADA Mark VII • Live Control</p>
              </div>
              <div className="flex flex-col gap-1.5 flex-1">
                {tabs.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={clsx(
                      'flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all cursor-pointer text-left',
                      activeTab === tab.id
                        ? 'bg-white/[0.14] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.2)]'
                        : 'text-slate-300 hover:bg-white/[0.06] hover:text-white'
                    )}
                  >
                    <span className={activeTab === tab.id ? 'text-cyan-300' : 'text-slate-400'}>{tab.icon}</span>
                    <span>{tab.label}</span>
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={loadAll}
                className="flex items-center justify-center gap-2 px-3.5 py-2.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.12] border border-white/10 text-sm font-medium text-slate-200 cursor-pointer"
              >
                <RefreshCw className={clsx('w-4 h-4 text-cyan-300', loading && 'animate-spin')} />
                <span>Refresh Status</span>
              </button>
            </div>

            {/* Content */}
            <div className="flex-1 flex flex-col relative min-w-0">
              <button
                type="button"
                onClick={onClose}
                aria-label="Close Settings"
                className="absolute top-4 right-4 w-9 h-9 rounded-full bg-white/[0.08] hover:bg-white/[0.16] border border-white/12 text-white/80 hover:text-white flex items-center justify-center transition-colors z-10 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>

              <div className="flex-1 overflow-y-auto p-7 space-y-5 cyber-scrollbar">
                {statusBanner && (
                  <div className="p-3.5 rounded-xl bg-cyan-500/15 border border-cyan-400/40 text-sm text-cyan-100 flex items-center justify-between gap-2">
                    <span>{statusBanner}</span>
                    <button
                      type="button"
                      onClick={() => setStatusBanner('')}
                      className="text-xs px-2 py-0.5 rounded bg-white/10 text-white cursor-pointer"
                    >
                      Dismiss
                    </button>
                  </div>
                )}

                {activeTab === 'general' && (
                  <div className="space-y-4">
                    <h3 className="text-lg font-semibold text-white border-b border-white/[0.08] pb-2.5">
                      General &amp; Privacy Toggles
                    </h3>

                    <div className="space-y-3">
                      <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-4">
                        <div>
                          <div className="text-sm font-semibold text-white flex items-center gap-2">
                            <Mic className="w-4 h-4 text-cyan-300" />
                            Voice Wake Word Listener
                          </div>
                          <div className="text-xs text-slate-300 mt-0.5">
                            Engine: {wakeStatus.engine || 'rms+whisper'} • Continuous background "Hey ADA" detection
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={async () => {
                            const r = await fetch(`${API_BASE}/api/voice/wake/toggle`, { method: 'POST' });
                            if (r.ok) {
                              const d = await r.json();
                              setWakeStatus(d);
                              setStatusBanner(d.running ? 'Wake word listener started.' : 'Wake word listener paused.');
                            }
                          }}
                          className={clsx(
                            'px-4 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0',
                            wakeStatus.running
                              ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                              : 'bg-white/10 border-white/15 text-slate-200'
                          )}
                        >
                          {wakeStatus.running ? 'Active (Click to Stop)' : 'Paused (Click to Start)'}
                        </button>
                      </div>

                      <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-4">
                        <div>
                          <div className="text-sm font-semibold text-white flex items-center gap-2">
                            <Bell className="w-4 h-4 text-emerald-300" />
                            Phone Notification Watcher
                          </div>
                          <div className="text-xs text-slate-300 mt-0.5">
                            Mirrors WhatsApp, Telegram, Instagram, Gmail alerts cleanly into Dynamic Island pill
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={async () => {
                            const r = await fetch(`${API_BASE}/api/messaging/watcher/toggle`, {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ enabled: !watcherStatus.enabled }),
                            });
                            if (r.ok) {
                              const d = await r.json();
                              setWatcherStatus(d);
                              setStatusBanner(d.enabled ? 'Notification watcher enabled.' : 'Notification watcher paused.');
                            }
                          }}
                          className={clsx(
                            'px-4 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0',
                            watcherStatus.enabled
                              ? 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                              : 'bg-white/10 border-white/15 text-slate-200'
                          )}
                        >
                          {watcherStatus.enabled ? 'Enabled' : 'Disabled'}
                        </button>
                      </div>

                      <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-4">
                        <div>
                          <div className="text-sm font-semibold text-white flex items-center gap-2">
                            <Eye className="w-4 h-4 text-purple-300" />
                            Encrypted Window-Change Recall
                          </div>
                          <div className="text-xs text-slate-300 mt-0.5">
                            Excludes banking, password managers, incognito &amp; .env automatically
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={async () => {
                            const r = await fetch(`${API_BASE}/api/context/recall/toggle`, {
                              method: 'POST',
                              headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ paused: !recallPaused }),
                            });
                            if (r.ok) {
                              const d = await r.json();
                              setRecallPaused(Boolean(d.paused));
                              setStatusBanner(d.paused ? 'Window Recall paused.' : 'Window Recall resumed.');
                            }
                          }}
                          className={clsx(
                            'px-4 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0',
                            !recallPaused
                              ? 'bg-cyan-500/20 border-cyan-400/50 text-cyan-200'
                              : 'bg-amber-500/20 border-amber-400/50 text-amber-200'
                          )}
                        >
                          {recallPaused ? 'Paused' : 'Recording Safe Windows'}
                        </button>
                      </div>

                      <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 space-y-2.5">
                        <div className="text-sm font-semibold text-white">Focus Shield Operating Mode</div>
                        <div className="flex flex-wrap gap-2">
                          {(['normal', 'deep_work', 'gaming'] as FocusMode[]).map((m) => (
                            <button
                              key={m}
                              type="button"
                              onClick={() => changeFocusMode(m)}
                              className={clsx(
                                'px-4 py-2 rounded-xl text-sm font-medium border cursor-pointer',
                                focusMode === m
                                  ? 'bg-cyan-500/25 border-cyan-400/70 text-white'
                                  : 'bg-white/[0.05] border-white/10 text-slate-300 hover:text-white'
                              )}
                            >
                              {m === 'normal' ? 'Normal' : m === 'deep_work' ? 'Deep Work' : 'Gaming • 3D Eco'}
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>
                  </div>
                )}

                {activeTab === 'providers' && (
                  <div className="space-y-4">
                    <h3 className="text-lg font-semibold text-white border-b border-white/[0.08] pb-2.5">
                      AI Providers &amp; Connected Integrations
                    </h3>

                    <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 space-y-2.5">
                      <div className="text-sm font-semibold text-white flex items-center gap-2">
                        <Radio className="w-4 h-4 text-cyan-300" />
                        Active LLM Router Providers
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {(healthProviders.length ? healthProviders : ['groq', 'gemini', 'openrouter', 'ollama']).map((p) => (
                          <span key={p} className="px-3 py-1.5 rounded-full bg-emerald-500/15 border border-emerald-400/40 text-sm text-emerald-200 font-medium uppercase">
                            {p}
                          </span>
                        ))}
                      </div>
                      <p className="text-xs text-slate-300">
                        Cloud API keys are stored strictly server-side in <code className="text-cyan-300">.env</code> (never exposed in Electron UI bundles).
                        Local Ollama: {ollamaInfo.available ? `Connected (${ollamaInfo.default_model || 'qwen2.5:3b'})` : 'Standby / Offline'}.
                      </p>
                    </div>

                    <div className="space-y-2.5">
                      <div className="text-sm font-semibold text-white">Desktop &amp; App Integrations</div>
                      {integrations.map((item) => (
                        <div key={item.id} className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                          <div>
                            <div className="text-sm font-semibold text-white">{item.name}</div>
                            <div className="text-xs text-slate-300">Mode: {item.type} • {item.connected ? 'Ready' : 'Disconnected'}</div>
                          </div>
                          <button
                            type="button"
                            onClick={async () => {
                              const r = await fetch(`${API_BASE}/integrations/${item.id}/test`, { method: 'POST' });
                              const d = await r.json();
                              setStatusBanner(`${item.name}: ${d.message || d.status}`);
                            }}
                            className="px-4 py-2 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/40 text-sm text-cyan-100 font-medium cursor-pointer"
                          >
                            Verify
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {activeTab === 'security' && (
                  <div className="space-y-4">
                    <h3 className="text-lg font-semibold text-white border-b border-white/[0.08] pb-2.5">
                      Perimeter Security &amp; Cloudflare Tunnel
                    </h3>
                    <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 space-y-3">
                      <div className="flex items-center justify-between gap-3">
                        <div>
                          <div className="text-sm font-semibold text-white flex items-center gap-2">
                            <Lock className="w-4 h-4 text-amber-300" />
                            Remote Mobile Tunnel (/mobile &amp; /touchpad)
                          </div>
                          <div className="text-xs text-slate-300 mt-1">
                            {tunnelStatus.active
                              ? `Online: ${tunnelStatus.public_url}`
                              : 'Offline (local-only mode active; protected by 6-digit PIN + HMAC session token).'}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={async () => {
                            const url = tunnelStatus.active ? `${API_BASE}/api/cloud/tunnel/stop` : `${API_BASE}/api/cloud/tunnel/start`;
                            const r = await fetch(url, { method: 'POST' });
                            const d = await r.json().catch(() => ({}));
                            setStatusBanner(d.message || d.public_url || (r.ok ? 'Tunnel updated.' : 'Failed to toggle tunnel.'));
                            loadAll();
                          }}
                          className={clsx(
                            'px-4 py-2 rounded-xl text-sm font-semibold border cursor-pointer shrink-0',
                            tunnelStatus.active
                              ? 'bg-rose-500/20 border-rose-400/50 text-rose-200'
                              : 'bg-emerald-500/20 border-emerald-400/50 text-emerald-200'
                          )}
                        >
                          {tunnelStatus.active ? 'Kill Remote Tunnel' : 'Start Tunnel'}
                        </button>
                      </div>
                      <p className="text-xs text-slate-300">
                        Allowlisted read-only terminal commands, ActionGuard risk tiers (AUTO / CONFIRM / DRY_RUN), and biometrics boundary are enforced.
                      </p>
                    </div>
                  </div>
                )}

                {activeTab === 'skills' && (
                  <div className="space-y-4">
                    <h3 className="text-lg font-semibold text-white border-b border-white/[0.08] pb-2.5">
                      AST-Sandboxed Skills ({skills.length})
                    </h3>
                    <div className="space-y-2.5">
                      {skills.length === 0 ? (
                        <p className="text-sm text-slate-300">No skills loaded yet.</p>
                      ) : skills.map((sk) => (
                        <div key={sk.name} className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                          <div className="min-w-0">
                            <div className="text-sm font-semibold text-white flex items-center gap-2">
                              <span>{sk.name}</span>
                              <span className={clsx(
                                'px-2 py-0.5 rounded-full text-xs font-mono',
                                sk.status === 'approved' ? 'bg-emerald-500/20 text-emerald-300' : 'bg-amber-500/20 text-amber-300'
                              )}>
                                {sk.status}
                              </span>
                            </div>
                            <div className="text-xs text-slate-300 mt-1">{sk.description}</div>
                          </div>
                          {sk.status === 'pending' && (
                            <div className="flex items-center gap-2 shrink-0">
                              <button
                                type="button"
                                onClick={async () => {
                                  await fetch(`${API_BASE}/api/skills/${sk.name}/approve`, { method: 'POST' });
                                  setStatusBanner(`Approved skill '${sk.name}'.`);
                                  loadAll();
                                }}
                                className="px-3 py-1.5 rounded-xl bg-emerald-500/25 border border-emerald-400/50 text-sm text-emerald-100 cursor-pointer"
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                onClick={async () => {
                                  await fetch(`${API_BASE}/api/skills/${sk.name}/reject`, { method: 'POST' });
                                  setStatusBanner(`Rejected skill '${sk.name}'.`);
                                  loadAll();
                                }}
                                className="px-3 py-1.5 rounded-xl bg-rose-500/20 border border-rose-400/50 text-sm text-rose-200 cursor-pointer"
                              >
                                Reject
                              </button>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {activeTab === 'appearance' && (
                  <div className="space-y-4">
                    <h3 className="text-lg font-semibold text-white border-b border-white/[0.08] pb-2.5">
                      HUD, Camera &amp; Appearance Controls
                    </h3>
                    <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                      <div>
                        <div className="text-sm font-semibold text-white">Webcam Hand Gestures</div>
                        <div className="text-xs text-slate-300">Defaults to OFF on startup to save CPU/GPU</div>
                      </div>
                      <button
                        type="button"
                        onClick={toggleHandGestures}
                        className={clsx(
                          'px-4 py-2 rounded-xl text-sm font-semibold border cursor-pointer',
                          isHandGesturesEnabled ? 'bg-amber-500/25 border-amber-400 text-amber-100' : 'bg-white/10 border-white/15 text-slate-200'
                        )}
                      >
                        {isHandGesturesEnabled ? 'Enabled' : 'Disabled'}
                      </button>
                    </div>
                    <div className="p-4 rounded-2xl bg-white/[0.04] border border-white/10 flex items-center justify-between gap-3">
                      <div>
                        <div className="text-sm font-semibold text-white">Live Vision HUD Overlay</div>
                        <div className="text-xs text-slate-300">Real-time webcam face identity &amp; vision stream</div>
                      </div>
                      <button
                        type="button"
                        onClick={toggleLiveVision}
                        className={clsx(
                          'px-4 py-2 rounded-xl text-sm font-semibold border cursor-pointer',
                          isLiveVisionOpen ? 'bg-emerald-500/25 border-emerald-400 text-emerald-100' : 'bg-white/10 border-white/15 text-slate-200'
                        )}
                      >
                        {isLiveVisionOpen ? 'Open' : 'Closed'}
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        onClose();
                        setCustomizerOpen(true);
                      }}
                      className="w-full py-3 rounded-2xl bg-cyan-500/20 hover:bg-cyan-500/30 border border-cyan-400/50 text-sm font-semibold text-cyan-100 flex items-center justify-center gap-2 cursor-pointer"
                    >
                      <CheckCircle2 className="w-4 h-4" />
                      Open HUD Control Center &amp; Widget Toggle
                    </button>
                  </div>
                )}
              </div>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
};
