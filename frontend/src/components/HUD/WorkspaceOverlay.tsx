import React from 'react';
import { X } from 'lucide-react';
import { useNovaStore } from '../../store/useNovaStore';

export const WorkspaceOverlay: React.FC = () => {
  const { workspaceData, setWorkspaceData } = useNovaStore();

  if (!workspaceData) return null;

  return (
    <div className="absolute inset-0 bottom-24 pointer-events-none z-40 flex items-center justify-center p-6 sm:p-8">
      <div
        className="pointer-events-auto w-full max-w-5xl h-full max-h-[70vh] rounded-[28px] p-6 flex flex-col gap-5 relative text-white"
        style={{
          background: 'rgba(8, 12, 20, 0.90)',
          backdropFilter: 'blur(40px) saturate(180%)',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.18), inset 0 0 0 1px rgba(255,255,255,0.08), 0 32px 80px -16px rgba(0,0,0,0.88)',
        }}
      >
        <button
          onClick={() => setWorkspaceData(null)}
          className="absolute top-4 right-4 w-8 h-8 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/10 text-white/65 hover:text-white flex items-center justify-center transition-colors cursor-pointer z-50"
        >
          <X className="w-4 h-4" />
        </button>

        <div className="flex justify-between items-center border-b border-white/[0.08] pb-3.5 pr-10">
          <h2 className="text-sm font-semibold text-white tracking-tight">
            Intel Overlay • {workspaceData.query}
          </h2>
          <span className="text-[10px] font-mono px-2.5 py-0.5 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-400/30">
            LIVE FEED
          </span>
        </div>

        <div className="flex-1 grid grid-cols-12 gap-4 min-h-0">
          <div className="col-span-8 bg-white/[0.03] border border-white/[0.08] rounded-2xl relative overflow-hidden flex items-center justify-center">
            {workspaceData.maps?.map((map: any, i: number) => (
              <div key={i} className="text-center z-20 p-4">
                <div className="w-20 h-20 mx-auto rounded-full border-2 border-cyan-400/60 border-t-transparent animate-spin mb-3" />
                <p className="text-cyan-200 font-medium text-sm">{map.title}</p>
              </div>
            ))}
          </div>

          <div className="col-span-4 flex flex-col gap-3 overflow-y-auto cyber-scrollbar">
            {workspaceData.news?.map((news: any, i: number) => (
              <div key={i} className="bg-white/[0.035] border border-white/[0.08] rounded-2xl p-4">
                <h3 className="text-cyan-300 text-[10px] font-semibold uppercase tracking-wider mb-1">{news.source}</h3>
                <p className="text-white/90 text-xs leading-relaxed">{news.title}</p>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
