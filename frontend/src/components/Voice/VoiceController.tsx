import React, { useState, useCallback } from 'react';
import { Mic, MicOff, ArrowUp, Sliders, Zap, FolderSync, MessageSquare, Smartphone, Globe, Sparkles, Camera, AudioLines } from 'lucide-react';
import { useWidgetStore } from '../../store/useWidgetStore';
import clsx from 'clsx';
import { motion } from 'framer-motion';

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
  const { customDirectives, setCustomizerOpen, isCustomizerOpen } = useWidgetStore();

  const handleSend = useCallback((text?: string) => {
    const query = (text !== undefined ? text : textInput).trim();
    if (query) {
      onSendText(query);
      setTextInput('');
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
    <div className="absolute bottom-3 left-1/2 lg:left-[calc(50%+86px)] -translate-x-1/2 z-30 flex flex-col items-center gap-2 w-[92vw] sm:w-[76vw] max-w-[540px] px-2 pointer-events-none select-none">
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
