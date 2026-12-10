import React, { useState, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Database, Search, Trash2, Plus, Sparkles, X, Eye, Pause, Play } from 'lucide-react';
import clsx from 'clsx';

interface MemoryExplorerProps {
  isOpen: boolean;
  onClose: () => void;
  embedded?: boolean;
}

interface MemoryRecord {
  id: string;
  type: string;
  content: string;
  importance?: number;
  created_at?: string;
}

const API_BASE = 'http://127.0.0.1:8000';

export const MemoryExplorer: React.FC<MemoryExplorerProps> = ({ isOpen, onClose, embedded = false }) => {
  const [search, setSearch] = useState('');
  const [memories, setMemories] = useState<MemoryRecord[]>([]);
  const [mode, setMode] = useState<string>('recent');
  const [loading, setLoading] = useState(false);
  const [newFact, setNewFact] = useState('');
  const [statusNote, setStatusNote] = useState('');
  const [activeView, setActiveView] = useState<'semantic' | 'recall'>('semantic');
  const [recallItems, setRecallItems] = useState<any[]>([]);
  const [recallPaused, setRecallPaused] = useState(false);

  const fetchMemories = useCallback(async (queryText: string) => {
    setLoading(true);
    try {
      const qs = queryText.trim() ? `?q=${encodeURIComponent(queryText.trim())}&limit=30` : '?limit=30';
      const res = await fetch(`${API_BASE}/api/memory/items${qs}`);
      if (res.ok) {
        const data = await res.json();
        setMemories(Array.isArray(data.items) ? data.items : []);
        setMode(data.mode || 'recent');
      }
    } catch {
      setStatusNote('Memory service unreachable.');
    } finally {
      setLoading(false);
    }
  }, []);

  const fetchRecall = useCallback(async (queryText: string) => {
    setLoading(true);
    try {
      const qs = queryText.trim() ? `?q=${encodeURIComponent(queryText.trim())}&limit=25` : '?limit=25';
      const res = await fetch(`${API_BASE}/api/context/recall${qs}`);
      if (res.ok) {
        const data = await res.json();
        setRecallItems(Array.isArray(data.items) ? data.items : []);
        setRecallPaused(Boolean(data.meta?.paused));
      }
    } catch {
      setStatusNote('Recall service unreachable.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen && !embedded) return;
    const timer = setTimeout(() => {
      if (activeView === 'recall') {
        fetchRecall(search);
      } else {
        fetchMemories(search);
      }
    }, search ? 220 : 0);
    return () => clearTimeout(timer);
  }, [isOpen, embedded, search, activeView, fetchMemories, fetchRecall]);

  const handleToggleRecall = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/context/recall/toggle`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paused: !recallPaused }),
      });
      if (res.ok) {
        const data = await res.json();
        setRecallPaused(Boolean(data.paused));
      }
    } catch {}
  };

  const handleDeleteRecall = async (id: string | number) => {
    try {
      const res = await fetch(`${API_BASE}/api/context/recall/${id}`, { method: 'DELETE' });
      if (res.ok) {
        if (id === 'all') setRecallItems([]);
        else setRecallItems((prev) => prev.filter((item) => item.id !== id));
      }
    } catch {}
  };

  const handleAddMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    const content = newFact.trim();
    if (!content) return;
    try {
      const res = await fetch(`${API_BASE}/api/memory/items`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content, memory_type: 'SEMANTIC_MEMORY', importance: 0.9 }),
      });
      if (res.ok) {
        setNewFact('');
        setStatusNote('Saved semantic memory.');
        await fetchMemories(search);
      }
    } catch {
      setStatusNote('Failed to save memory.');
    }
  };

  const handleDelete = async (id: string) => {
    try {
      const res = await fetch(`${API_BASE}/api/memory/items/${encodeURIComponent(id)}`, { method: 'DELETE' });
      if (res.ok) setMemories((prev) => prev.filter((m) => m.id !== id));
    } catch {
      setStatusNote('Failed to delete memory.');
    }
  };

  const handleConsolidate = async () => {
    setStatusNote('Consolidating memories...');
    try {
      const res = await fetch(`${API_BASE}/api/memory/consolidate`, { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        setStatusNote(`Consolidated ${data.consolidated_groups || 0} batch(es), removed ${data.duplicates_removed || 0} duplicate(s).`);
        await fetchMemories(search);
      }
    } catch {
      setStatusNote('Consolidation failed.');
    }
  };

  const formatTimestamp = (iso?: string) => {
    if (!iso) return 'Recorded';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
  };

  const innerContent = (
    <div
      className={clsx(
        'w-full flex flex-col overflow-hidden text-white',
        embedded ? 'h-full' : 'max-w-4xl h-[740px] max-h-[86vh] rounded-[28px]'
      )}
      style={
        embedded
          ? undefined
          : {
              background: 'rgba(8, 12, 20, 0.93)',
              backdropFilter: 'blur(44px) saturate(180%)',
              boxShadow:
                'inset 0 1px 0 rgba(255,255,255,0.18), inset 0 0 0 1px rgba(255,255,255,0.08), 0 32px 80px -16px rgba(0,0,0,0.9)',
            }
      }
    >
      {/* Header */}
      <div className={clsx('flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08]', embedded ? 'pb-3.5' : 'p-5')}>
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-2xl bg-white/[0.06] border border-white/12 flex items-center justify-center">
            <Database className="w-4 h-4 text-cyan-300" />
          </div>
          <div>
            <h2 className="text-lg font-semibold text-white tracking-tight">Memory Matrix</h2>
            <p className="text-xs sm:text-sm text-white/65">
              {mode === 'semantic_search' ? 'Semantic vector recall active' : 'SQLite FTS + ChromaDB + Encrypted Recall'}
              {statusNote ? ` • ${statusNote}` : ''}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative grid grid-cols-2 p-1 rounded-full bg-white/[0.05] border border-white/[0.08] w-[260px]">
            <div
              className={clsx(
                'pointer-events-none absolute top-1 bottom-1 w-[calc(50%-4px)] rounded-full bg-white/[0.15] transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]',
                activeView === 'recall' ? 'translate-x-full' : 'translate-x-0'
              )}
              style={{ left: '4px' }}
            />
            <button
              type="button"
              onClick={() => setActiveView('semantic')}
              className={clsx(
                'relative z-10 py-1.5 rounded-full text-sm font-medium cursor-pointer',
                activeView === 'semantic' ? 'text-white' : 'text-white/60 hover:text-white/90'
              )}
            >
              Semantic
            </button>
            <button
              type="button"
              onClick={() => setActiveView('recall')}
              className={clsx(
                'relative z-10 py-1.5 rounded-full text-sm font-medium flex items-center justify-center gap-1.5 cursor-pointer',
                activeView === 'recall' ? 'text-white' : 'text-white/60 hover:text-white/90'
              )}
            >
              <Eye className="w-3.5 h-3.5" />
              Recall
            </button>
          </div>

          {activeView === 'semantic' ? (
            <button
              type="button"
              onClick={handleConsolidate}
              className="px-3.5 py-2 rounded-full bg-white/[0.07] hover:bg-white/[0.13] border border-white/10 text-cyan-200 text-sm font-medium flex items-center gap-1.5 cursor-pointer"
            >
              <Sparkles className="w-4 h-4" />
              Consolidate
            </button>
          ) : (
            <>
              <button
                type="button"
                onClick={handleToggleRecall}
                className="px-3.5 py-2 rounded-full bg-amber-500/15 hover:bg-amber-500/25 border border-amber-400/35 text-amber-200 text-sm font-medium flex items-center gap-1.5 cursor-pointer"
              >
                {recallPaused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
                {recallPaused ? 'Resume' : 'Pause'}
              </button>
              <button
                type="button"
                onClick={() => handleDeleteRecall('all')}
                className="px-3.5 py-2 rounded-full bg-rose-500/15 hover:bg-rose-500/25 border border-rose-400/35 text-rose-200 text-sm font-medium cursor-pointer"
              >
                Wipe All
              </button>
            </>
          )}

          {!embedded && (
            <button
              type="button"
              onClick={onClose}
              className="w-8 h-8 rounded-full bg-white/[0.06] hover:bg-white/[0.14] border border-white/10 text-white/60 hover:text-white flex items-center justify-center cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>

      {/* Body */}
      <div className={clsx('flex-1 flex flex-col overflow-hidden', embedded ? 'pt-3.5' : 'p-5')}>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3.5">
          <div className="relative">
            <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-white/40" />
            <input
              type="text"
              placeholder={activeView === 'recall' ? 'Search encrypted Recall captures...' : 'Semantic search across ADA memory...'}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full bg-white/[0.05] border border-white/15 rounded-full pl-10 pr-4 py-2.5 text-sm text-white placeholder-white/45 focus:outline-none focus:border-cyan-400/60"
            />
          </div>
          <form onSubmit={handleAddMemory} className="flex gap-2">
            <input
              type="text"
              placeholder="Teach ADA a permanent fact..."
              value={newFact}
              onChange={(e) => setNewFact(e.target.value)}
              className="flex-1 bg-white/[0.05] border border-white/15 rounded-full px-4 py-2.5 text-sm text-white placeholder-white/45 focus:outline-none focus:border-emerald-400/60"
            />
            <button
              type="submit"
              className="px-4 py-2.5 rounded-full bg-white text-black hover:brightness-95 text-sm font-semibold flex items-center gap-1.5 cursor-pointer shrink-0"
            >
              <Plus className="w-4 h-4" />
              Save
            </button>
          </form>
        </div>

        <div className="space-y-2.5 overflow-y-auto flex-1 pr-1 cyber-scrollbar">
          {activeView === 'recall' ? (
            recallItems.length === 0 ? (
              <div className="text-center text-white/60 py-12 text-sm">No encrypted window-change Recall captures found.</div>
            ) : (
              recallItems.map((rec) => (
                <div key={rec.id} className="p-3.5 bg-white/[0.045] border border-white/[0.09] hover:border-emerald-400/35 rounded-2xl flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <span className="text-xs font-semibold tracking-wider text-emerald-300 mb-1 block">
                      {rec.process_name || 'app'} • {rec.window_title}
                    </span>
                    <p className="text-white/95 text-sm leading-relaxed break-words">{rec.snippet}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleDeleteRecall(rec.id)}
                    className="p-2 text-white/50 hover:text-rose-300 bg-white/[0.05] rounded-xl cursor-pointer shrink-0"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))
            )
          ) : loading && memories.length === 0 ? (
            <div className="text-center text-white/60 py-12 text-sm">Querying vector memory...</div>
          ) : memories.length === 0 ? (
            <div className="text-center text-white/60 py-12 text-sm">No matching memories recorded yet.</div>
          ) : (
            memories.map((mem) => (
              <div
                key={mem.id}
                className="p-3.5 bg-white/[0.045] border border-white/[0.09] hover:border-cyan-400/30 rounded-2xl transition-all group flex items-start justify-between gap-3"
              >
                <div className="min-w-0 flex-1">
                  <span className="text-xs uppercase font-semibold tracking-wider text-cyan-300 mb-1 block">
                    {mem.type} {typeof mem.importance === 'number' ? `• imp ${mem.importance}` : ''}
                  </span>
                  <p className="text-white/95 text-sm leading-relaxed break-words">{mem.content}</p>
                  <span className="text-xs text-white/50 mt-1.5 block">{formatTimestamp(mem.created_at)}</span>
                </div>
                <button
                  type="button"
                  onClick={() => handleDelete(mem.id)}
                  className="p-2 text-white/50 hover:text-rose-300 bg-white/[0.05] rounded-xl cursor-pointer shrink-0"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );

  if (embedded) return innerContent;

  return (
    <AnimatePresence>
      {isOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 pointer-events-auto bg-black/70 backdrop-blur-xl"
          onClick={onClose}
        >
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: 16 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 16 }}
            transition={{ type: 'spring', stiffness: 380, damping: 30 }}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-4xl"
          >
            {innerContent}
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
};
