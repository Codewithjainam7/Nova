import React, { useState, useEffect, useCallback } from 'react';
import {
  Bot,
  Shield,
  GitBranch,
  CheckCircle2,
  XCircle,
  Pause,
  Play,
  Square,
  PhoneCall,
  Bell,
  Moon,
  RefreshCw,
  FileCheck2,
  AlertTriangle,
  Plus,
} from 'lucide-react';
import clsx from 'clsx';

interface AgentStatusItem {
  agent_id: string;
  name: string;
  role_summary: string;
  permission_level: string;
  tool_scopes: string[];
  status: string;
  cli_version?: string;
}

interface GitStatusInfo {
  ok?: boolean;
  current_branch?: string;
  head_sha?: string;
  has_uncommitted_changes?: boolean;
  uncommitted_count?: number;
}

interface MissionItem {
  mission_id: string;
  objective: string;
  status: string;
  priority: string;
  completion_tier: string;
  assigned_agents: string[];
  evidence: string[];
  error?: string | null;
  checkpoints?: { status: string; actor: string; note: string; created_at: string }[];
  final_report?: {
    summary_text?: string;
    verified_evidence?: string[];
    unverified_items?: string[];
    remaining_risks?: string[];
  };
  updated_at?: string;
}

interface ApprovalItem {
  kind: string;
  approval_id: string;
  mission_id?: string | null;
  mission_objective?: string;
  requested_by?: string;
  permission_level: string;
  description: string;
  expected_impact?: string;
  status: string;
  requested_at?: string;
}

interface AwayModeInfo {
  enabled: boolean;
  note?: string;
  local_pc_notice?: string;
  last_health_check?: {
    checked_at?: string;
    cpu_percent?: number;
    memory_percent?: number;
    tunnel_active?: boolean;
  } | null;
  queued_tasks?: {
    task_id: string;
    description: string;
    reason: string;
    status: string;
  }[];
}

interface StructuredBriefing {
  summary: string;
  salutation: string;
  date_str: string;
  time_str: string;
  device_status: string;
  calendar_connected: boolean;
  calendar_notice?: string;
  completed_work: any[];
  pending_missions: any[];
  blocked_tasks: any[];
  upcoming_deadlines: any[];
  awaiting_decisions: any[];
  important_events: any[];
}

type ControlSubTab = 'missions' | 'approvals' | 'events_calls' | 'briefing';

const API_BASE = 'http://127.0.0.1:8000';

export const MissionControl: React.FC<{ onToast?: (msg: string) => void }> = ({ onToast }) => {
  const [subTab, setSubTab] = useState<ControlSubTab>('missions');
  const [agents, setAgents] = useState<AgentStatusItem[]>([]);
  const [gitInfo, setGitInfo] = useState<GitStatusInfo>({});
  const [missions, setMissions] = useState<MissionItem[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [calls, setCalls] = useState<any[]>([]);
  const [events, setEvents] = useState<any[]>([]);
  const [awayMode, setAwayMode] = useState<AwayModeInfo>({ enabled: false });
  const [briefing, setBriefing] = useState<StructuredBriefing | null>(null);
  const [selectedMissionId, setSelectedMissionId] = useState<string | null>(null);
  const [newObjective, setNewObjective] = useState('');
  const [loading, setLoading] = useState(false);

  const notify = (msg: string) => {
    if (onToast) onToast(msg);
  };

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const [agR, mR, apR, cR, awR, bR] = await Promise.allSettled([
        fetch(`${API_BASE}/api/agents`),
        fetch(`${API_BASE}/api/missions`),
        fetch(`${API_BASE}/api/approvals`),
        fetch(`${API_BASE}/api/calls`),
        fetch(`${API_BASE}/api/away-mode`),
        fetch(`${API_BASE}/api/briefing/structured`),
      ]);

      if (agR.status === 'fulfilled' && agR.value.ok) {
        const d = await agR.value.json();
        setAgents(d.agents || []);
        setGitInfo(d.git || {});
        if (d.away_mode) setAwayMode(d.away_mode);
      }
      if (mR.status === 'fulfilled' && mR.value.ok) {
        const d = await mR.value.json();
        setMissions(d.missions || []);
      }
      if (apR.status === 'fulfilled' && apR.value.ok) {
        const d = await apR.value.json();
        setApprovals(d.pending || []);
      }
      if (cR.status === 'fulfilled' && cR.value.ok) {
        const d = await cR.value.json();
        setCalls(d.calls || []);
        setEvents(d.events || []);
      }
      if (awR.status === 'fulfilled' && awR.value.ok) {
        const d = await awR.value.json();
        if (d.away_mode) setAwayMode(d.away_mode);
      }
      if (bR.status === 'fulfilled' && bR.value.ok) {
        const d = await bR.value.json();
        setBriefing(d.briefing || null);
      }
    } catch {
      // Backend unreachable silently ignored
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  const toggleAwayMode = async () => {
    const endpoint = awayMode.enabled ? '/api/away-mode/disable' : '/api/away-mode/enable';
    try {
      const res = await fetch(`${API_BASE}${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ note: 'Toggled from Mission Control' }),
      });
      if (res.ok) {
        const d = await res.json();
        setAwayMode(d.away_mode);
        notify(d.away_mode?.enabled ? 'Away Mode enabled (PC must stay powered on).' : 'Away Mode disabled.');
      }
    } catch {}
  };

  const handleCreateMission = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newObjective.trim()) return;
    try {
      const res = await fetch(`${API_BASE}/api/missions/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ objective: newObjective.trim(), priority: 'normal' }),
      });
      if (res.ok) {
        setNewObjective('');
        notify('Mission assigned to ADA.');
        refreshAll();
      }
    } catch {}
  };

  const handleMissionControl = async (missionId: string, action: 'pause' | 'resume' | 'cancel') => {
    try {
      const res = await fetch(`${API_BASE}/api/missions/${missionId}/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: `User clicked ${action} in Mission Control` }),
      });
      if (res.ok) {
        notify(`Mission ${action}d.`);
        refreshAll();
      }
    } catch {}
  };

  const handleResolveApproval = async (item: ApprovalItem, approved: boolean) => {
    try {
      const res = await fetch(`${API_BASE}/api/approvals/${item.approval_id}/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          approved,
          mission_id: item.mission_id || undefined,
          kind: item.kind,
          resolved_by: 'user_ui',
        }),
      });
      if (res.ok) {
        notify(approved ? 'Approval granted.' : 'Request rejected.');
        refreshAll();
      }
    } catch {}
  };

  const selectedMission = missions.find((m) => m.mission_id === selectedMissionId) || null;
  const queuedAwayCount = (awayMode.queued_tasks || []).filter((q) => q.status === 'queued').length;

  return (
    <div className="space-y-4 text-slate-100">
      {/* AWAY MODE & SYSTEM SUPERVISOR BAR */}
      <div
        className={clsx(
          'p-4 rounded-2xl border flex flex-wrap items-center justify-between gap-3 transition-colors',
          awayMode.enabled
            ? 'bg-amber-950/35 border-amber-400/50'
            : 'bg-white/[0.04] border-white/12',
        )}
      >
        <div className="space-y-1 max-w-2xl">
          <div className="flex items-center gap-2">
            <Moon className={clsx('w-4 h-4', awayMode.enabled ? 'text-amber-300' : 'text-cyan-300')} />
            <span className="text-sm font-bold tracking-wide text-white">
              Away Mode: {awayMode.enabled ? 'ACTIVE' : 'STANDBY'}
            </span>
            {awayMode.last_health_check && (
              <span className="text-xs font-mono px-2 py-0.5 rounded-full bg-white/10 text-slate-200">
                CPU {awayMode.last_health_check.cpu_percent ?? '--'}% • RAM {awayMode.last_health_check.memory_percent ?? '--'}%
              </span>
            )}
            {queuedAwayCount > 0 && (
              <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-200 border border-amber-400/40">
                {queuedAwayCount} queued
              </span>
            )}
          </div>
          <p className="text-xs text-slate-300">
            {awayMode.local_pc_notice ||
              'Local-PC constraint: Windows PC must stay powered on and connected for unattended missions.'}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={toggleAwayMode}
            className={clsx(
              'px-4 py-2 rounded-xl text-xs font-semibold border cursor-pointer transition-colors',
              awayMode.enabled
                ? 'bg-amber-500/25 border-amber-400/60 text-amber-100 hover:bg-amber-500/35'
                : 'bg-cyan-500/20 border-cyan-400/50 text-cyan-100 hover:bg-cyan-500/30',
            )}
          >
            {awayMode.enabled ? 'Disable Away Mode' : 'Enable Away Mode'}
          </button>
          <button
            onClick={refreshAll}
            disabled={loading}
            className="px-3 py-2 rounded-xl text-xs bg-white/10 border border-white/15 text-slate-100 hover:bg-white/15 flex items-center gap-1.5 cursor-pointer"
          >
            <RefreshCw className={clsx('w-3.5 h-3.5', loading && 'animate-spin')} />
            Sync
          </button>
        </div>
      </div>

      {/* AGENT ROSTER + GIT STATUS STRIP */}
      <div className="grid grid-cols-1 md:grid-cols-5 gap-3">
        {agents.map((ag) => (
          <div key={ag.agent_id} className="p-3.5 rounded-xl bg-black/40 border border-white/12 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-bold text-xs uppercase tracking-wider text-white">
                <Bot className="w-3.5 h-3.5 text-cyan-300" />
                {ag.agent_id}
              </div>
              <span
                className={clsx(
                  'text-[10px] font-mono px-2 py-0.5 rounded-full',
                  ag.status === 'available'
                    ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-400/35'
                    : ag.status === 'busy'
                    ? 'bg-amber-500/20 text-amber-200 border border-amber-400/35'
                    : 'bg-rose-500/20 text-rose-200 border border-rose-400/35',
                )}
              >
                {ag.status}
              </span>
            </div>
            <div className="text-xs text-slate-300 truncate">{ag.name}</div>
            <div className="text-[11px] font-mono text-slate-400 truncate">
              {ag.cli_version ? `CLI ${ag.cli_version}` : ag.permission_level}
            </div>
          </div>
        ))}

        <div className="p-3.5 rounded-xl bg-black/40 border border-emerald-500/25 space-y-1.5">
          <div className="flex items-center gap-1.5 font-bold text-xs uppercase tracking-wider text-emerald-300">
            <GitBranch className="w-3.5 h-3.5" />
            Git Workspace
          </div>
          <div className="text-xs font-mono text-white">
            {gitInfo.current_branch || 'main'} @ {gitInfo.head_sha || '---'}
          </div>
          <div className="text-[11px] text-slate-300">
            {gitInfo.has_uncommitted_changes
              ? `${gitInfo.uncommitted_count} uncommitted file(s) preserved`
              : 'Clean working tree'}
          </div>
        </div>
      </div>

      {/* SUB-TABS */}
      <div className="flex flex-wrap gap-2 border-b border-white/10 pb-3">
        {(
          [
            { id: 'missions', label: `Missions (${missions.length})` },
            { id: 'approvals', label: `Approvals (${approvals.length})` },
            { id: 'events_calls', label: `Events (${events.length}) & Calls (${calls.length})` },
            { id: 'briefing', label: 'Daily Briefing' },
          ] as { id: ControlSubTab; label: string }[]
        ).map((tab) => (
          <button
            key={tab.id}
            onClick={() => setSubTab(tab.id)}
            className={clsx(
              'px-4 py-1.5 rounded-full text-xs font-semibold border cursor-pointer transition-colors',
              subTab === tab.id
                ? 'bg-cyan-500/25 border-cyan-400/60 text-white'
                : 'bg-white/[0.04] border-white/10 text-slate-300 hover:bg-white/[0.09]',
            )}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* TAB 1: MISSIONS BOARD */}
      {subTab === 'missions' && (
        <div className="space-y-3">
          <form onSubmit={handleCreateMission} className="flex gap-2">
            <input
              type="text"
              value={newObjective}
              onChange={(e) => setNewObjective(e.target.value)}
              placeholder="Assign a new persistent mission to ADA (e.g., Audit backend health or research React 19 docs)..."
              className="flex-1 px-3.5 py-2 rounded-xl bg-black/50 border border-white/15 text-sm text-white placeholder-slate-400 outline-none focus:border-cyan-400/60"
            />
            <button
              type="submit"
              className="px-4 py-2 rounded-xl bg-cyan-500/25 border border-cyan-400/60 text-cyan-100 text-xs font-semibold flex items-center gap-1.5 cursor-pointer hover:bg-cyan-500/35"
            >
              <Plus className="w-4 h-4" />
              Assign
            </button>
          </form>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            <div className="space-y-2.5 max-h-80 overflow-y-auto cyber-scrollbar pr-1">
              {missions.length === 0 ? (
                <div className="p-4 rounded-xl bg-black/35 border border-white/10 text-sm text-slate-300">
                  No Three-Agent missions persisted yet. Create one above to track checkpoints, verification, and approvals.
                </div>
              ) : (
                missions.map((m) => (
                  <div
                    key={m.mission_id}
                    onClick={() => setSelectedMissionId(m.mission_id)}
                    className={clsx(
                      'p-3.5 rounded-xl border text-sm space-y-2 cursor-pointer transition-colors',
                      selectedMissionId === m.mission_id
                        ? 'bg-cyan-950/35 border-cyan-400/50'
                        : 'bg-black/40 border-white/10 hover:border-white/25',
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="font-semibold text-white">{m.objective}</div>
                        <div className="text-[11px] font-mono text-slate-300 mt-0.5">
                          {m.mission_id} • {m.status.toUpperCase()} • Tier: {m.completion_tier}
                        </div>
                      </div>
                      <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-white/10 text-cyan-200">
                        {(m.assigned_agents || []).join(', ') || 'ada'}
                      </span>
                    </div>

                    {m.error && (
                      <div className="text-xs text-rose-300 flex items-center gap-1.5">
                        <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                        <span className="truncate">{m.error}</span>
                      </div>
                    )}

                    <div className="flex items-center gap-2 pt-1" onClick={(e) => e.stopPropagation()}>
                      {['running', 'planning', 'assigned'].includes(m.status) && (
                        <button
                          onClick={() => handleMissionControl(m.mission_id, 'pause')}
                          className="px-2.5 py-1 rounded-lg bg-amber-500/20 border border-amber-400/45 text-amber-200 text-xs flex items-center gap-1 cursor-pointer"
                        >
                          <Pause className="w-3 h-3" /> Pause
                        </button>
                      )}
                      {['paused', 'blocked'].includes(m.status) && (
                        <button
                          onClick={() => handleMissionControl(m.mission_id, 'resume')}
                          className="px-2.5 py-1 rounded-lg bg-emerald-500/20 border border-emerald-400/45 text-emerald-200 text-xs flex items-center gap-1 cursor-pointer"
                        >
                          <Play className="w-3 h-3" /> Resume
                        </button>
                      )}
                      {!['completed', 'cancelled'].includes(m.status) && (
                        <button
                          onClick={() => handleMissionControl(m.mission_id, 'cancel')}
                          className="px-2.5 py-1 rounded-lg bg-rose-500/20 border border-rose-400/45 text-rose-200 text-xs flex items-center gap-1 cursor-pointer"
                        >
                          <Square className="w-3 h-3" /> Cancel
                        </button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>

            {/* Mission Evidence & Report Inspector */}
            <div className="p-4 rounded-xl bg-black/40 border border-white/12 space-y-3 max-h-80 overflow-y-auto cyber-scrollbar">
              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-cyan-300">
                <FileCheck2 className="w-4 h-4" />
                Verification Evidence & Report
              </div>
              {!selectedMission ? (
                <p className="text-xs text-slate-400">Select a mission on the left to inspect checkpoints, verification evidence, and failure details.</p>
              ) : (
                <div className="space-y-2.5 text-xs">
                  <div className="font-semibold text-white">{selectedMission.objective}</div>
                  {selectedMission.evidence?.length > 0 && (
                    <div className="space-y-1">
                      <div className="text-emerald-300 font-semibold">Verified Evidence:</div>
                      {selectedMission.evidence.slice(0, 6).map((ev, idx) => (
                        <div key={idx} className="p-2 rounded bg-emerald-950/30 border border-emerald-500/25 font-mono text-[11px] text-emerald-100">
                          {ev}
                        </div>
                      ))}
                    </div>
                  )}
                  {(selectedMission.checkpoints || []).length > 0 && (
                    <div className="space-y-1">
                      <div className="text-slate-300 font-semibold">Checkpoints:</div>
                      {selectedMission.checkpoints!.slice(-5).map((cp, idx) => (
                        <div key={idx} className="text-[11px] text-slate-300">
                          <span className="font-mono text-cyan-300">[{cp.status}]</span> {cp.actor}: {cp.note}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: UNIFIED APPROVAL QUEUE */}
      {subTab === 'approvals' && (
        <div className="space-y-2.5 max-h-80 overflow-y-auto cyber-scrollbar">
          {approvals.length === 0 ? (
            <div className="p-4 rounded-xl bg-black/40 border border-white/10 text-sm text-slate-300">
              No pending elevated commands, Away Mode queued hardware actions, or mission approvals waiting right now.
            </div>
          ) : (
            approvals.map((ap) => (
              <div
                key={ap.approval_id}
                className="p-4 rounded-xl bg-amber-950/25 border border-amber-400/40 flex flex-wrap items-center justify-between gap-3"
              >
                <div className="space-y-1 max-w-2xl">
                  <div className="flex items-center gap-2 text-xs font-mono text-amber-200">
                    <Shield className="w-3.5 h-3.5" />
                    <span>{ap.kind.toUpperCase()}</span>
                    <span>• {ap.permission_level}</span>
                    {ap.mission_id && <span>• {ap.mission_id}</span>}
                  </div>
                  <div className="text-sm font-semibold text-white">{ap.description}</div>
                  {ap.expected_impact && <div className="text-xs text-slate-300">{ap.expected_impact}</div>}
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => handleResolveApproval(ap, true)}
                    className="px-3.5 py-1.5 rounded-lg bg-emerald-500/25 border border-emerald-400/50 text-emerald-100 text-xs font-semibold flex items-center gap-1 cursor-pointer"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" /> Approve
                  </button>
                  <button
                    onClick={() => handleResolveApproval(ap, false)}
                    className="px-3.5 py-1.5 rounded-lg bg-rose-500/25 border border-rose-400/50 text-rose-100 text-xs font-semibold flex items-center gap-1 cursor-pointer"
                  >
                    <XCircle className="w-3.5 h-3.5" /> Reject
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* TAB 3: EVENTS & CALL HISTORY */}
      {subTab === 'events_calls' && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="p-4 rounded-xl bg-black/40 border border-white/12 space-y-2.5 max-h-80 overflow-y-auto cyber-scrollbar">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-cyan-300">
              <Bell className="w-3.5 h-3.5" /> Classified Event Stream ({events.length})
            </div>
            {events.length === 0 ? (
              <p className="text-xs text-slate-400">No classified intelligence events logged yet.</p>
            ) : (
              events.slice(0, 15).map((rec, i) => {
                const ev = rec.event || {};
                const dec = rec.decision || {};
                return (
                  <div key={ev.event_id || i} className="p-2.5 rounded-lg bg-white/[0.04] border border-white/10 text-xs space-y-1">
                    <div className="flex justify-between font-mono text-[11px]">
                      <span className="text-cyan-300">{String(ev.recommended_priority || 'normal').toUpperCase()} • {ev.source}</span>
                      <span className="text-slate-300">action={dec.action || 'log'}</span>
                    </div>
                    <div className="text-white font-medium">{ev.title}</div>
                  </div>
                );
              })
            )}
          </div>

          <div className="p-4 rounded-xl bg-black/40 border border-white/12 space-y-2.5 max-h-80 overflow-y-auto cyber-scrollbar">
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-emerald-300">
              <PhoneCall className="w-3.5 h-3.5" /> ADA Priority Call History ({calls.length})
            </div>
            {calls.length === 0 ? (
              <p className="text-xs text-slate-400">No ADA internet calls placed yet.</p>
            ) : (
              calls.slice(0, 15).map((c) => (
                <div key={c.call_id} className="p-2.5 rounded-lg bg-white/[0.04] border border-white/10 text-xs space-y-1">
                  <div className="flex justify-between font-mono text-[11px]">
                    <span className="text-emerald-300">{String(c.priority).toUpperCase()}</span>
                    <span className="text-slate-300">{String(c.status).toUpperCase()}</span>
                  </div>
                  <div className="text-white font-medium">{c.reason}</div>
                  {c.outcome_summary && <div className="text-slate-300">{c.outcome_summary}</div>}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* TAB 4: GROUNDED DAILY BRIEFING */}
      {subTab === 'briefing' && (
        <div className="p-4 rounded-xl bg-black/40 border border-cyan-500/25 space-y-3">
          {!briefing ? (
            <p className="text-sm text-slate-300">Loading grounded executive briefing...</p>
          ) : (
            <>
              <div className="flex items-center justify-between">
                <div className="text-sm font-bold text-white">{briefing.salutation}</div>
                <div className="text-xs font-mono text-slate-300">
                  {briefing.date_str} • {briefing.time_str}
                </div>
              </div>
              <p className="text-sm text-slate-100 leading-relaxed bg-white/[0.04] p-3 rounded-lg border border-white/10">
                {briefing.summary}
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                <div className="p-2.5 rounded-lg bg-white/[0.04] border border-white/10">
                  <div className="text-slate-400">Completed</div>
                  <div className="text-lg font-bold text-emerald-300">{briefing.completed_work.length}</div>
                </div>
                <div className="p-2.5 rounded-lg bg-white/[0.04] border border-white/10">
                  <div className="text-slate-400">Pending Missions</div>
                  <div className="text-lg font-bold text-cyan-300">{briefing.pending_missions.length}</div>
                </div>
                <div className="p-2.5 rounded-lg bg-white/[0.04] border border-white/10">
                  <div className="text-slate-400">Blocked Tasks</div>
                  <div className="text-lg font-bold text-rose-300">{briefing.blocked_tasks.length}</div>
                </div>
                <div className="p-2.5 rounded-lg bg-white/[0.04] border border-white/10">
                  <div className="text-slate-400">Awaiting User</div>
                  <div className="text-lg font-bold text-amber-300">{briefing.awaiting_decisions.length}</div>
                </div>
              </div>
              {!briefing.calendar_connected && briefing.calendar_notice && (
                <div className="text-xs text-slate-400">{briefing.calendar_notice}</div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
};
