import React, { useState, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Database, Search, Trash2, Plus, Sparkles, X } from 'lucide-react';

interface MemoryExplorerProps {
  isOpen: boolean;
  onClose: () => void;
}

interface MemoryRecord {
  id: string;
  type: string;
  content: string;
  importance?: number;
  created_at?: string;
}

const API_BASE = 'http://127.0.0.1:8000';

export const MemoryExplorer: React.FC<MemoryExplorerProps> = ({ isOpen, onClose }) => {
  const [search, setSearch] = useState('');
  const [memories, setMemories] = useState<MemoryRecord[]>([]);
  const [mode, setMode] = useState<string>('recent');
  const [loading, setLoading] = useState(false);
  const [newFact, setNewFact] = useState('');
  const [statusNote, setStatusNote] = useState('');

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

  useEffect(() => {
    if (!isOpen) return;
    const timer = setTimeout(() => {
      fetchMemories(search);
    }, search ? 220 : 0);
    return () => clearTimeout(timer);
  }, [isOpen, search, fetchMemories]);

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
      if (res.ok) {
        setMemories((prev) => prev.filter((m) => m.id !== id));
      }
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
        setStatusNote(
          `Consolidated ${data.consolidated_groups || 0} batch(es), removed ${data.duplicates_removed || 0} duplicate(s).`
        );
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

  return (
    <AnimatePresence>
      {isOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 pointer-events-auto">
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="absolute inset-0 bg-black/70 backdrop-blur-sm"
          />

          <motion.div
            initial={{ opacity: 0, scale: 0.95, y: 20 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.95, y: 20 }}
            className="relative w-full max-w-4xl h-[760px] max-h-[88vh] bg-[#090d16]/95 backdrop-blur-2xl border border-cyan-500/30 rounded-2xl shadow-2xl flex flex-col overflow-hidden"
          >
            <div className="p-5 border-b border-white/10 flex items-center justify-between bg-black/30">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-blue-500/20 border border-blue-400/30 flex items-center justify-center">
                  <Database className="w-5 h-5 text-blue-400" />
                </div>
                <div>
                  <h2 className="text-lg font-bold text-white tracking-wide">Semantic Memory Explorer</h2>
                  <p className="text-xs text-white/55">
                    {mode === 'semantic_search' ? 'Semantic vector recall active' : 'Recent SQLite + ChromaDB memories'}
                    {statusNote ? ` • ${statusNote}` : ''}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleConsolidate}
                  className="px-3 py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/35 border border-cyan-400/40 text-cyan-200 text-xs font-semibold flex items-center gap-1.5 cursor-pointer"
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  Consolidate
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="p-2 text-white/50 hover:text-white bg-black/20 hover:bg-black/40 rounded-full transition-colors cursor-pointer"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>
            </div>

            <div className="p-5 flex-1 flex flex-col overflow-hidden">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-4">
                <div className="relative">
                  <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-white/40" />
                  <input
                    type="text"
                    placeholder="Semantic search across ADA memory..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    className="w-full bg-black/45 border border-white/15 rounded-xl pl-10 pr-4 py-2.5 text-sm text-white placeholder-white/35 focus:outline-none focus:border-cyan-400 transition-colors"
                  />
                </div>
                <form onSubmit={handleAddMemory} className="flex gap-2">
                  <input
                    type="text"
                    placeholder="Teach ADA a permanent fact..."
                    value={newFact}
                    onChange={(e) => setNewFact(e.target.value)}
                    className="flex-1 bg-black/45 border border-white/15 rounded-xl px-3.5 py-2.5 text-sm text-white placeholder-white/35 focus:outline-none focus:border-emerald-400 transition-colors"
                  />
                  <button
                    type="submit"
                    className="px-3.5 py-2 rounded-xl bg-emerald-500/25 hover:bg-emerald-500/40 border border-emerald-400/50 text-emerald-100 text-xs font-semibold flex items-center gap-1 cursor-pointer"
                  >
                    <Plus className="w-4 h-4" />
                    Save
                  </button>
                </form>
              </div>

              <div className="space-y-2.5 overflow-y-auto flex-1 pr-1 cyber-scrollbar">
                {loading && memories.length === 0 ? (
                  <div className="text-center text-white/45 py-12 text-sm">Querying vector memory...</div>
                ) : memories.length === 0 ? (
                  <div className="text-center text-white/45 py-12 text-sm">No matching memories recorded yet.</div>
                ) : (
                  memories.map((mem) => (
                    <div
                      key={mem.id}
                      className="p-3.5 bg-white/[0.04] border border-white/10 hover:border-cyan-400/35 rounded-xl transition-all group flex items-start justify-between gap-3"
                    >
                      <div className="min-w-0 flex-1">
                        <span className="text-[10px] uppercase font-bold tracking-wider text-cyan-400 mb-1 block">
                          {mem.type} {typeof mem.importance === 'number' ? `• imp ${mem.importance}` : ''}
                        </span>
                        <p className="text-white/90 text-sm leading-relaxed break-words">{mem.content}</p>
                        <span className="text-[11px] text-white/35 mt-1.5 block">{formatTimestamp(mem.created_at)}</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleDelete(mem.id)}
                        title="Forget memory"
                        className="p-2 text-white/35 hover:text-rose-400 bg-black/40 rounded-lg opacity-80 group-hover:opacity-100 cursor-pointer shrink-0"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
};
