import React, { useState, useCallback, useRef } from 'react';
import { Mic, MicOff, ArrowUp, Sliders, Zap, FolderSync, MessageSquare, Smartphone, Globe, Sparkles, Camera, AudioLines, Eye, Square, Box, FileText, X } from 'lucide-react';
import { useWidgetStore } from '../../store/useWidgetStore';
import { useNovaStore } from '../../store/useNovaStore';
import clsx from 'clsx';
import { motion, AnimatePresence } from 'framer-motion';

interface VoiceControllerProps {
  isListening: boolean;
  onToggleListening: () => void;
  onSendText: (text: string) => void;
  isProcessing: boolean;
  isLiveVisionOpen?: boolean;
  onToggleLiveVision?: () => void;
}

export const VoiceController: React.FC<VoiceControllerProps> = ({
  isListening,
  onToggleListening,
  onSendText,
  isProcessing,
  isLiveVisionOpen = false,
  onToggleLiveVision
}) => {
  const [textInput, setTextInput] = useState('');
  const [skydiveOpen, setSkydiveOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const { customDirectives, setCustomizerOpen, isCustomizerOpen } = useWidgetStore();
  const skydiveStatus = useNovaStore((s) => s.skydiveStatus);
  const skydiveActive = Boolean(skydiveStatus?.active);

  const handleStopSkydive = useCallback(async () => {
    try {
      await fetch('http://127.0.0.1:8000/api/skydive/stop', { method: 'POST' });
    } catch {}
    setSkydiveOpen(false);
  }, []);

  const handleSkydivePrefill = useCallback((cmd: string) => {
    setTextInput(cmd);
    setSkydiveOpen(false);
    setTimeout(() => inputRef.current?.focus(), 0);
  }, []);

  const handleSend = useCallback((text?: string) => {
    const query = (text !== undefined ? text : textInput).trim();
    if (query) {
      onSendText(query);
      setTextInput('');
      setSkydiveOpen(false);
    }
  }, [textInput, onSendText]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const getDirectiveIcon = (label: string) => {
    const l = label.toLowerCase();
    if (l.includes('brief') || l.includes('morning')) return <Zap className="w-3.5 h-3.5 text-amber-400 shrink-0" />;
    if (l.includes('organize') || l.includes('file') || l.includes('desktop')) return <FolderSync className="w-3.5 h-3.5 text-cyan-400 shrink-0" />;
    if (l.includes('msg') || l.includes('message') || l.includes('whatsapp')) return <MessageSquare className="w-3.5 h-3.5 text-emerald-400 shrink-0" />;
    if (l.includes('phone') || l.includes('battery')) return <Smartphone className="w-3.5 h-3.5 text-indigo-400 shrink-0" />;
    if (l.includes('research') || l.includes('web') || l.includes('search')) return <Globe className="w-3.5 h-3.5 text-purple-400 shrink-0" />;
    return <Sparkles className="w-3.5 h-3.5 text-cyan-400 shrink-0" />;
  };

  if (isCustomizerOpen) return null;

  return (
    <div className="absolute bottom-3 left-1/2 lg:left-[calc(50%+86px)] -translate-x-1/2 z-30 flex flex-col items-center gap-2 w-[92vw] sm:w-[76vw] max-w-[640px] px-2 pointer-events-none select-none">
      {/* Skydive Quick-Launch CTA Drawer */}
      <AnimatePresence>
        {skydiveOpen && (
          <motion.div
            initial={{ opacity: 0, y: 10, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.97 }}
            transition={{ duration: 0.16 }}
            className="pointer-events-auto w-full rounded-2xl border border-amber-400/45 bg-[#070b14]/95 backdrop-blur-2xl p-3 shadow-[0_12px_40px_rgba(0,0,0,0.72),0_0_24px_rgba(245,158,11,0.18)]"
          >
            <div className="flex items-center justify-between gap-2 mb-2.5">
              <div className="flex items-center gap-2 min-w-0">
                <img
                  src="./agents/dimitrescu.jpg"
                  alt="DIMITRESCU"
                  draggable={false}
                  className="w-7 h-7 rounded-lg object-cover object-top ring-1 ring-amber-400/70 shrink-0"
                />
                <div className="min-w-0">
                  <div className="text-[11px] font-bold uppercase tracking-wider text-amber-200 flex items-center gap-1.5">
                    <span>Skydive • Dimitrescu</span>
                    <span className="px-1.5 py-0.5 rounded bg-rose-500/25 border border-rose-400/50 text-[8.5px] font-mono text-rose-200">
                      FLAGGED
                    </span>
                    {skydiveActive && <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />}
                  </div>
                  <div className="text-[10px] text-slate-300 truncate">
                    {skydiveActive
                      ? `${skydiveStatus?.mode || 'active'}${skydiveStatus?.target_app ? ` • ${skydiveStatus.target_app}` : ''}`
                      : 'Fast desktop control, Brave downloads & Blender 3D • Double-Esc stops anytime'}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSkydiveOpen(false)}
                className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-white/10 cursor-pointer shrink-0"
                title="Close Skydive Menu"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
              <button
                type="button"
                onClick={() => handleSend('skydive observe')}
                className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-white/[0.05] hover:bg-amber-500/20 border border-white/10 hover:border-amber-400/50 text-[11px] font-medium text-white cursor-pointer transition-all"
              >
                <Eye className="w-3.5 h-3.5 text-amber-300 shrink-0" />
                <span className="truncate">Observe Screen</span>
              </button>
              <button
                type="button"
                onClick={() => handleSend('skydive: open brave')}
                className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-white/[0.05] hover:bg-amber-500/20 border border-white/10 hover:border-amber-400/50 text-[11px] font-medium text-white cursor-pointer transition-all"
              >
                <Globe className="w-3.5 h-3.5 text-orange-300 shrink-0" />
                <span className="truncate">Open Brave</span>
              </button>
              <button
                type="button"
                onClick={() => handleSend('skydive: open notepad and write "Hello from Skydive"')}
                className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-white/[0.05] hover:bg-amber-500/20 border border-white/10 hover:border-amber-400/50 text-[11px] font-medium text-white cursor-pointer transition-all"
              >
                <FileText className="w-3.5 h-3.5 text-cyan-300 shrink-0" />
                <span className="truncate">Notepad Demo</span>
              </button>
              <button
                type="button"
                onClick={() => handleSend('dimitrescu: build a 3d car in blender')}
                className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-white/[0.05] hover:bg-amber-500/20 border border-white/10 hover:border-amber-400/50 text-[11px] font-medium text-white cursor-pointer transition-all"
              >
                <Box className="w-3.5 h-3.5 text-purple-300 shrink-0" />
                <span className="truncate">Build 3D Car</span>
              </button>
              <button
                type="button"
                onClick={() => handleSkydivePrefill('skydive: download ')}
                className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-white/[0.05] hover:bg-amber-500/20 border border-white/10 hover:border-amber-400/50 text-[11px] font-medium text-white cursor-pointer transition-all"
              >
                <Sparkles className="w-3.5 h-3.5 text-emerald-300 shrink-0" />
                <span className="truncate">Download App…</span>
              </button>
              <button
                type="button"
                onClick={handleStopSkydive}
                className="flex items-center gap-1.5 px-2.5 py-2 rounded-xl bg-rose-500/15 hover:bg-rose-500/30 border border-rose-400/45 text-[11px] font-semibold text-rose-200 cursor-pointer transition-all"
              >
                <Square className="w-3 h-3 fill-current text-rose-300 shrink-0" />
                <span className="truncate">Stop Skydive</span>
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Quick Action Directives (v7.4 Pill Strip) */}
      <div className="flex flex-wrap items-center justify-center gap-1.5 pointer-events-auto w-full px-1">
        {customDirectives.slice(0, 4).map((d) => {
          const isBrief = d.label.toLowerCase().includes('brief');
          return (
            <button
              key={d.id}
              onClick={() => {
                if (d.cmd.endsWith(' ')) setTextInput(d.cmd);
                else handleSend(d.cmd);
              }}
              className={clsx(
                "px-3 py-1.5 rounded-xl text-[11px] font-medium border transition-all flex items-center gap-1.5 shrink-0 backdrop-blur-xl shadow-md cursor-pointer hover:brightness-125 active:scale-95",
                isBrief
                  ? "bg-amber-950/50 border-amber-400/70 text-amber-200 shadow-[0_0_16px_rgba(245,158,11,0.28)]"
                  : "bg-[#061325]/85 border-cyan-500/30 text-slate-200 hover:border-cyan-400/70"
              )}
            >
              {getDirectiveIcon(d.label)}
              <span>{d.label}</span>
            </button>
          );
        })}

        {/* Primary Skydive Call-to-Action */}
        <button
          type="button"
          onClick={() => setSkydiveOpen((v) => !v)}
          title="Launch Skydive GUI & Browser Automation (Dimitrescu)"
          className={clsx(
            "px-3 py-1.5 rounded-xl text-[11px] font-semibold border transition-all flex items-center gap-1.5 shrink-0 backdrop-blur-xl shadow-md cursor-pointer hover:brightness-125 active:scale-95",
            skydiveOpen || skydiveActive
              ? "bg-amber-500/25 border-amber-300 text-amber-100 shadow-[0_0_18px_rgba(245,158,11,0.4)]"
              : "bg-gradient-to-r from-rose-950/75 to-amber-950/75 border-amber-400/60 text-amber-200 shadow-[0_0_14px_rgba(245,158,11,0.22)]"
          )}
        >
          <img
            src="./agents/dimitrescu.jpg"
            alt="Skydive"
            draggable={false}
            className="w-4 h-4 rounded-full object-cover object-top ring-1 ring-amber-300/70 shrink-0"
          />
          <span>{skydiveActive ? 'Skydive Live' : 'Skydive'}</span>
          {skydiveActive && <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />}
        </button>

        <button
          onClick={() => setCustomizerOpen(true)}
          title="Customize Directives & Widgets"
          className="px-2.5 py-1.5 rounded-xl text-[11px] font-medium text-cyan-200 hover:text-white border border-cyan-500/30 hover:border-cyan-400/70 bg-[#061325]/85 transition-all flex items-center gap-1 shrink-0 cursor-pointer active:scale-95"
        >
          <Sliders className="w-3.5 h-3.5 text-cyan-300" />
        </button>
      </div>

      {/* Main Rounded Command Capsule (v7.4) */}
      <div className="w-full flex items-center gap-2.5 bg-[#040b18]/90 border border-cyan-400/45 backdrop-blur-2xl rounded-full px-2.5 py-1.5 shadow-[0_8px_36px_rgba(0,0,0,0.65),0_0_24px_rgba(6,182,212,0.2)] pointer-events-auto">
        <button
          onClick={onToggleListening}
          disabled={isProcessing}
          title={isListening ? "Stop Listening" : "Start Voice Input"}
          className={clsx(
            "relative w-9 h-9 rounded-full transition-all duration-300 shrink-0 cursor-pointer flex items-center justify-center border",
            isListening
              ? "bg-gradient-to-br from-cyan-400 to-blue-500 text-black border-cyan-200 shadow-[0_0_24px_#06b6d4]"
              : "bg-cyan-500/20 text-cyan-200 hover:bg-cyan-500/35 border-cyan-400/60 shadow-[0_0_14px_rgba(34,211,238,0.25)]"
          )}
        >
          {isListening ? (
            <>
              <motion.span
                animate={{ scale: [1, 1.7], opacity: [0.8, 0] }}
                transition={{ repeat: Infinity, duration: 1.2, ease: "easeOut" }}
                className="absolute inset-0 rounded-full border-2 border-cyan-300 pointer-events-none"
              />
              <MicOff className="w-4 h-4 relative z-10" />
            </>
          ) : (
            <Mic className="w-4 h-4 text-cyan-200" />
          )}
        </button>

        {onToggleLiveVision && (
          <button
            onClick={onToggleLiveVision}
            title={isLiveVisionOpen ? "Stop Live Face Recognition" : "Start Live Face Recognition"}
            className={clsx(
              "w-8 h-8 rounded-full transition-all shrink-0 cursor-pointer flex items-center justify-center border",
              isLiveVisionOpen
                ? "bg-emerald-500/30 border-emerald-400 text-emerald-200"
                : "bg-white/[0.04] hover:bg-white/10 border-white/15 text-slate-300"
            )}
          >
            <Camera className={clsx("w-3.5 h-3.5", isLiveVisionOpen ? "text-emerald-300 animate-pulse" : "text-slate-300")} />
          </button>
        )}

        <input
          ref={inputRef}
          value={textInput}
          onChange={(e) => setTextInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={isListening ? "Listening to your voice directive..." : "Type a directive or press Mic for Voice..."}
          className={clsx(
            "flex-1 bg-transparent text-white placeholder-slate-400 outline-none px-1.5 text-sm font-sans",
            isListening && "text-cyan-200 placeholder-cyan-300/70"
          )}
        />

        {textInput.trim() ? (
          <button
            onClick={() => handleSend()}
            disabled={isProcessing}
            className="w-8 h-8 rounded-full bg-gradient-to-r from-cyan-400 to-blue-500 text-black hover:brightness-110 shadow-[0_0_18px_rgba(34,211,238,0.45)] shrink-0 flex items-center justify-center cursor-pointer active:scale-95"
          >
            <ArrowUp className="w-4 h-4 stroke-[2.5]" />
          </button>
        ) : (
          <button
            onClick={onToggleListening}
            title="Voice Waveform Trigger"
            className="w-9 h-9 rounded-full flex items-center justify-center text-cyan-400/80 hover:text-cyan-300 hover:bg-cyan-500/10 shrink-0 cursor-pointer"
          >
            <AudioLines className={clsx("w-4 h-4", isListening && "animate-pulse text-cyan-300")} />
          </button>
        )}
      </div>
    </div>
  );
};
