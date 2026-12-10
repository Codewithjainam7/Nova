import React, { useState } from 'react';
import { motion } from 'framer-motion';
import { useWidgetStore, AVAILABLE_WIDGETS } from '../../store/useWidgetStore';
import {
  X, Plus, Trash2, Sliders, Layers, Sparkles, RotateCcw,
  Cpu, HardDrive, Shield, Terminal, Smartphone, Calendar, FileText,
  FolderSync, Keyboard, Volume2
} from 'lucide-react';
import clsx from 'clsx';

export const WidgetCustomizerModal: React.FC = () => {
  const {
    isCustomizerOpen,
    setCustomizerOpen,
    enabledWidgets,
    toggleWidget,
    resetToDefaults,
    customDirectives,
    addCustomDirective,
    removeCustomDirective
  } = useWidgetStore();

  const [activeTab, setActiveTab] = useState<'widgets' | 'directives'>('widgets');
  const [newLabel, setNewLabel] = useState('');
  const [newCmd, setNewCmd] = useState('');
  const [newColor, setNewColor] = useState('cyan');

  if (!isCustomizerOpen) return null;

  const getWidgetIcon = (id: string) => {
    switch (id) {
      case 'cpu': return <Cpu className="w-4 h-4 text-cyan-300" />;
      case 'memory': return <HardDrive className="w-4 h-4 text-teal-300" />;
      case 'subsystems': return <Shield className="w-4 h-4 text-emerald-300" />;
      case 'organizer': return <FolderSync className="w-4 h-4 text-sky-300" />;
      case 'missions': return <FileText className="w-4 h-4 text-amber-300" />;
      case 'terminal': return <Terminal className="w-4 h-4 text-violet-300" />;
      case 'phone': return <Smartphone className="w-4 h-4 text-indigo-300" />;
      case 'agenda': return <Calendar className="w-4 h-4 text-blue-300" />;
      case 'scratchpad': return <Sparkles className="w-4 h-4 text-amber-300" />;
      case 'shortcuts': return <Keyboard className="w-4 h-4 text-slate-300" />;
      default: return <Layers className="w-4 h-4 text-cyan-300" />;
    }
  };

  const handleCreateDirective = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newLabel.trim() || !newCmd.trim()) return;

    const colorMap: Record<string, string> = {
      cyan: 'text-cyan-300 border-cyan-400/40 bg-cyan-500/15',
      emerald: 'text-emerald-300 border-emerald-400/40 bg-emerald-500/15',
      amber: 'text-amber-300 border-amber-400/40 bg-amber-500/15',
      purple: 'text-violet-300 border-violet-400/40 bg-violet-500/15',
      indigo: 'text-indigo-300 border-indigo-400/40 bg-indigo-500/15',
    };

    addCustomDirective({
      label: newLabel.trim(),
      cmd: newCmd.trim(),
      color: colorMap[newColor] || colorMap.cyan,
    });

    setNewLabel('');
    setNewCmd('');
  };

  return (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center p-4 bg-black/75 backdrop-blur-xl pointer-events-auto"
      onClick={() => setCustomizerOpen(false)}
    >
      <motion.div
        initial={{ opacity: 0, scale: 0.96, y: 14 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        exit={{ opacity: 0, scale: 0.96, y: 14 }}
        transition={{ type: 'spring', stiffness: 400, damping: 32 }}
        onClick={(e) => e.stopPropagation()}
        className="relative w-full max-w-2xl rounded-[28px] p-5 sm:p-6 flex flex-col max-h-[84vh] overflow-hidden text-white"
        style={{
          background: 'rgba(8, 12, 20, 0.92)',
          backdropFilter: 'blur(44px) saturate(180%)',
          boxShadow:
            'inset 0 1px 0 rgba(255,255,255,0.18), inset 0 0 0 1px rgba(255,255,255,0.08), 0 32px 80px -16px rgba(0,0,0,0.88)',
        }}
      >
        {/* Subtle top radial ambience */}
        <div
          className="pointer-events-none absolute -top-24 left-1/2 -translate-x-1/2 w-[380px] h-44 rounded-full blur-3xl opacity-25"
          style={{ background: 'radial-gradient(circle, #22d3ee, #6366f1, transparent)' }}
        />

        {/* Header */}
        <div className="relative flex items-center justify-between pb-4 border-b border-white/[0.08]">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-2xl bg-white/[0.06] border border-white/12 flex items-center justify-center shadow-inner">
              <Sliders className="w-4.5 h-4.5 text-cyan-300" />
            </div>
            <div>
              <h2 className="text-lg font-semibold tracking-tight text-white">Control Center</h2>
              <p className="text-sm text-white/70 mt-0.5">
                Customize active HUD telemetry modules and quick command pills
              </p>
            </div>
          </div>

          <button
            onClick={() => setCustomizerOpen(false)}
            className="w-8 h-8 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/10 text-white/65 hover:text-white flex items-center justify-center transition-colors cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Controls Bar: Apple Sliding Segmented Control + Secondary Actions */}
        <div className="relative flex flex-wrap items-center justify-between gap-2.5 pt-4 pb-3">
          <div className="relative grid grid-cols-2 p-1 rounded-full bg-white/[0.05] border border-white/[0.08] w-[280px]">
            <div
              className={clsx(
                'pointer-events-none absolute top-1 bottom-1 w-[calc(50%-4px)] rounded-full bg-white/[0.14] shadow-[inset_0_1px_0_rgba(255,255,255,0.22)] transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]',
                activeTab === 'directives' ? 'translate-x-full' : 'translate-x-0'
              )}
              style={{ left: '4px' }}
            />
            <button
              onClick={() => setActiveTab('widgets')}
              className={clsx(
                'relative z-10 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer',
                activeTab === 'widgets' ? 'text-white' : 'text-white/50 hover:text-white/85'
              )}
            >
              Widgets ({Object.values(enabledWidgets).filter(Boolean).length})
            </button>
            <button
              onClick={() => setActiveTab('directives')}
              className={clsx(
                'relative z-10 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer',
                activeTab === 'directives' ? 'text-white' : 'text-white/50 hover:text-white/85'
              )}
            >
              Directives ({customDirectives.length})
            </button>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                try {
                  const audio = new Audio('/sounds/startup.wav');
                  audio.volume = 0.85;
                  audio.play();
                } catch {}
              }}
              className="text-xs font-medium text-white/80 hover:text-white flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-white/10 transition-all cursor-pointer"
            >
              <Volume2 className="w-3.5 h-3.5 text-cyan-300" />
              <span>Startup Audio</span>
            </button>

            <button
              onClick={resetToDefaults}
              className="text-xs font-medium text-white/65 hover:text-white flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-white/[0.04] hover:bg-white/[0.1] border border-white/10 transition-all cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>Reset</span>
            </button>
          </div>
        </div>

        {/* Content */}
        <div className="relative flex-1 overflow-y-auto pr-1 space-y-3 my-1 no-scrollbar">
          {activeTab === 'widgets' ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {AVAILABLE_WIDGETS.map((widget) => {
                const isEnabled = !!enabledWidgets[widget.id];
                return (
                  <div
                    key={widget.id}
                    onClick={() => toggleWidget(widget.id)}
                    className={clsx(
                      'p-3.5 rounded-2xl cursor-pointer transition-all flex items-start gap-3 select-none border',
                      isEnabled
                        ? 'bg-white/[0.075] border-cyan-400/40 shadow-[0_8px_24px_-8px_rgba(34,211,238,0.2)]'
                        : 'bg-white/[0.025] border-white/[0.07] hover:bg-white/[0.05] hover:border-white/15'
                    )}
                  >
                    <div className="w-9 h-9 rounded-xl bg-white/[0.06] border border-white/10 flex items-center justify-center shrink-0">
                      {getWidgetIcon(widget.id)}
                    </div>

                    <div className="flex-1 min-w-0">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-sm font-semibold text-white tracking-tight truncate">
                          {widget.name}
                        </span>
                        {/* Apple-style toggle switch */}
                        <span
                          className={clsx(
                            'w-8 h-4.5 rounded-full p-0.5 flex items-center transition-colors shrink-0',
                            isEnabled ? 'bg-cyan-400 justify-end' : 'bg-white/15 justify-start'
                          )}
                        >
                          <span className="w-3.5 h-3.5 rounded-full bg-white shadow-sm" />
                        </span>
                      </div>

                      <p className="text-xs text-white/75 leading-snug mt-1">
                        {widget.description}
                      </p>

                      <div className="flex items-center gap-1.5 mt-2">
                        <span className="text-xs font-medium px-2.5 py-0.5 rounded-full bg-white/[0.07] text-cyan-200 border border-white/10">
                          {widget.category}
                        </span>
                        <span className="text-xs font-medium px-2.5 py-0.5 rounded-full bg-white/[0.05] text-white/70 border border-white/[0.08]">
                          {widget.column === 'left' ? 'Left Rail' : 'Right Rail'}
                        </span>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="space-y-4">
              <div className="space-y-2">
                <p className="text-xs font-medium text-white/60">Active Command Deck Pills:</p>
                <div className="flex flex-wrap gap-2">
                  {customDirectives.map((d) => (
                    <div
                      key={d.id}
                      className={clsx(
                        'px-3 py-1.5 rounded-full text-xs font-medium border flex items-center gap-2',
                        d.color
                      )}
                    >
                      <span>{d.label}</span>
                      <button
                        onClick={() => removeCustomDirective(d.id)}
                        className="text-white/55 hover:text-rose-300 transition-colors cursor-pointer"
                      >
                        <Trash2 className="w-3 h-3" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              <form onSubmit={handleCreateDirective} className="p-4 rounded-2xl bg-white/[0.035] border border-white/[0.08] space-y-3">
                <p className="text-xs text-white font-semibold flex items-center gap-1.5">
                  <Plus className="w-3.5 h-3.5 text-cyan-300" />
                  <span>Add Custom Directive</span>
                </p>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div>
                    <label className="text-[11px] text-white/55 block mb-1">Label</label>
                    <input
                      value={newLabel}
                      onChange={(e) => setNewLabel(e.target.value)}
                      placeholder="e.g. Clean Temp Files"
                      className="w-full h-9 px-3 rounded-xl bg-black/45 border border-white/12 text-xs text-white placeholder:text-white/30 outline-none focus:border-cyan-400/70"
                    />
                  </div>
                  <div>
                    <label className="text-[11px] text-white/55 block mb-1">ADA Directive</label>
                    <input
                      value={newCmd}
                      onChange={(e) => setNewCmd(e.target.value)}
                      placeholder="e.g. organize downloads"
                      className="w-full h-9 px-3 rounded-xl bg-black/45 border border-white/12 text-xs text-white placeholder:text-white/30 outline-none focus:border-cyan-400/70"
                    />
                  </div>
                </div>

                <div className="flex items-center justify-between pt-1">
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-white/55">Accent:</span>
                    {['cyan', 'emerald', 'amber', 'purple', 'indigo'].map((color) => (
                      <button
                        key={color}
                        type="button"
                        onClick={() => setNewColor(color)}
                        className={clsx(
                          'w-5 h-5 rounded-full transition-all cursor-pointer',
                          color === 'cyan' && 'bg-cyan-400',
                          color === 'emerald' && 'bg-emerald-400',
                          color === 'amber' && 'bg-amber-400',
                          color === 'purple' && 'bg-violet-400',
                          color === 'indigo' && 'bg-indigo-400',
                          newColor === color ? 'ring-2 ring-white ring-offset-2 ring-offset-[#080c14] scale-110' : 'opacity-65 hover:opacity-100'
                        )}
                      />
                    ))}
                  </div>

                  <button
                    type="submit"
                    disabled={!newLabel.trim() || !newCmd.trim()}
                    className="px-4 py-1.5 rounded-full text-xs font-semibold bg-white text-black hover:brightness-95 transition-all disabled:opacity-35 cursor-pointer"
                  >
                    + Add Pill
                  </button>
                </div>
              </form>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="relative pt-3.5 border-t border-white/[0.08] flex items-center justify-between">
          <span className="text-[11px] text-white/40">Changes persist locally</span>
          <button
            onClick={() => setCustomizerOpen(false)}
            className="px-5 py-2 rounded-full bg-gradient-to-r from-cyan-400 to-sky-500 text-black text-xs font-semibold shadow-[0_6px_24px_rgba(34,211,238,0.35)] hover:brightness-110 transition-all cursor-pointer"
          >
            Done
          </button>
        </div>
      </motion.div>
    </div>
  );
};
