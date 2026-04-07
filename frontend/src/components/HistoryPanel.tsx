"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { X, Trash2, Clock, AlertTriangle, GitCompare } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";
import { riskHex } from "@/lib/utils";
import { fetchHistoryDetail } from "@/lib/api";
import { useFocusTrap } from "@/lib/useFocusTrap";

export default function HistoryPanel() {
  const {
    historyOpen, setHistoryOpen,
    history, deleteHistoryEntry, clearHistory, restoreHistoryEntry,
    setCompareIds, setCompareData, setCompareOpen,
  } = useAppStore(useShallow((s) => ({
    historyOpen: s.historyOpen, setHistoryOpen: s.setHistoryOpen,
    history: s.history, deleteHistoryEntry: s.deleteHistoryEntry,
    clearHistory: s.clearHistory, restoreHistoryEntry: s.restoreHistoryEntry,
    setCompareIds: s.setCompareIds, setCompareData: s.setCompareData, setCompareOpen: s.setCompareOpen,
  })));

  const trapRef = useFocusTrap(historyOpen);
  const [compareMode, setCompareMode] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);

  const toggleSelect = (id: string) => {
    setSelected((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      if (prev.length >= 2) return [prev[1], id]; // keep last 2
      return [...prev, id];
    });
  };

  const startCompare = async () => {
    if (selected.length !== 2) return;
    const [idA, idB] = selected;

    // Try in-memory first, fallback to server
    const load = async (id: string) => {
      const inMem = history.find((e) => e.id === id);
      if (inMem?.data) return inMem.data;
      return fetchHistoryDetail(id);
    };

    let a, b;
    try {
      [a, b] = await Promise.all([load(idA), load(idB)]);
    } catch (err) {
      console.warn("Failed to load comparison entries:", err);
      alert("Failed to load one or both analyses for comparison.");
      return;
    }
    if (!a || !b) {
      alert("One or both analyses are no longer available on the server.");
      return;
    }
    setCompareIds([idA, idB]);
    setCompareData([a, b]);
    setCompareOpen(true);
    setHistoryOpen(false);
    setCompareMode(false);
    setSelected([]);
  };

  return (
    <AnimatePresence>
      {historyOpen && (
        <>
          {/* Overlay */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 bg-black/40 backdrop-blur-sm"
            onClick={() => setHistoryOpen(false)}
          />

          {/* Panel */}
          <motion.aside
            ref={trapRef as unknown as React.Ref<HTMLElement>}
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ type: "spring", stiffness: 300, damping: 30 }}
            role="dialog"
            aria-modal="true"
            aria-label="Analysis history"
            onKeyDown={(e) => { if (e.key === "Escape") setHistoryOpen(false); }}
            className="fixed right-0 top-0 z-50 flex h-full w-full max-w-md flex-col border-l border-[var(--border-color)] bg-[var(--surface)]"
          >
            {/* Header */}
            <div className="flex items-center justify-between border-b border-[var(--border-color)] px-5 py-4">
              <div className="flex items-center gap-2">
                <Clock size={16} className="text-[var(--accent)]" />
                <h2 className="text-sm font-bold text-[var(--text)]">
                  Session History
                </h2>
                <span className="rounded-full bg-[var(--accent-glow)] px-2 py-0.5 text-[10px] font-bold text-[var(--accent)]">
                  {history.length}
                </span>
              </div>
              <div className="flex items-center gap-2">
                {history.length >= 2 && (
                  <button
                    onClick={() => { setCompareMode(!compareMode); setSelected([]); }}
                    className={`flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium transition-colors ${
                      compareMode
                        ? "bg-[var(--accent-glow)] text-[var(--accent)]"
                        : "text-[var(--muted)] hover:bg-[var(--surface2)]"
                    }`}
                  >
                    <GitCompare size={12} />
                    Compare
                  </button>
                )}
                {history.length > 0 && !compareMode && (
                  <button
                    onClick={() => {
                      if (confirm("Clear all session history? This cannot be undone.")) {
                        clearHistory();
                      }
                    }}
                    className="flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium text-[var(--red)] transition-colors hover:bg-[rgba(239,68,68,0.1)]"
                  >
                    <Trash2 size={12} />
                    Clear
                  </button>
                )}
                <button
                  onClick={() => setHistoryOpen(false)}
                  className="flex h-7 w-7 items-center justify-center rounded-lg transition-colors hover:bg-[var(--surface2)]"
                  aria-label="Close history"
                >
                  <X size={16} className="text-[var(--muted)]" />
                </button>
              </div>
            </div>

            {/* Compare action bar */}
            <AnimatePresence>
              {compareMode && (
                <motion.div
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: "auto", opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  className="overflow-hidden border-b border-[var(--border-color)] bg-[var(--surface2)]"
                >
                  <div className="flex items-center justify-between px-5 py-2">
                    <span className="text-[10px] text-[var(--muted)]">
                      Select 2 analyses to compare ({selected.length}/2)
                    </span>
                    <button
                      onClick={startCompare}
                      disabled={selected.length !== 2}
                      className="rounded-md bg-[var(--accent)] px-3 py-1 text-[10px] font-bold text-white transition-opacity disabled:opacity-30"
                    >
                      Compare Selected
                    </button>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            {/* List */}
            <div className="flex-1 overflow-y-auto px-4 py-3">
              {history.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-16 text-center">
                  <Clock size={32} className="mb-3 text-[var(--dim)]" />
                  <p className="text-sm text-[var(--muted)]">No analyses yet</p>
                  <p className="text-xs text-[var(--dim)]">
                    Completed scenario analyses will appear here
                  </p>
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  {history.map((entry, i) => {
                    const isSelected = selected.includes(entry.id);
                    return (
                      <motion.div
                        key={entry.id}
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: i * 0.03 }}
                        className={`glass-card cursor-pointer p-3 transition-all hover:border-[var(--accent)] ${
                          isSelected ? "border-[var(--accent)] ring-1 ring-[var(--accent)]/30" : ""
                        }`}
                        onClick={() => compareMode ? toggleSelect(entry.id) : restoreHistoryEntry(entry.id)}
                      >
                        <div className="mb-1.5 flex items-start justify-between">
                          {compareMode && (
                            <div className={`mr-2 mt-0.5 flex h-4 w-4 flex-shrink-0 items-center justify-center rounded border-2 transition-colors ${
                              isSelected ? "border-[var(--accent)] bg-[var(--accent)]" : "border-[var(--border-color)]"
                            }`}>
                              {isSelected && <span className="text-[9px] font-bold text-white">✓</span>}
                            </div>
                          )}
                          <p className="line-clamp-2 flex-1 text-xs font-semibold text-[var(--text)]">
                            {entry.scenario_summary}
                          </p>
                          {!compareMode && (
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                deleteHistoryEntry(entry.id);
                              }}
                              className="ml-2 flex-shrink-0 rounded p-0.5 text-[var(--dim)] transition-colors hover:text-[var(--red)]"
                              aria-label="Delete entry"
                            >
                              <X size={12} />
                            </button>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-2 text-[10px]">
                          <span
                            className="rounded-full px-2 py-0.5 font-bold uppercase"
                            style={{
                              background: `${riskHex(entry.risk_score)}15`,
                              color: riskHex(entry.risk_score),
                            }}
                          >
                            {entry.risk_level} {(entry.risk_score * 100).toFixed(0)}%
                          </span>
                          {entry.violations_count > 0 && (
                            <span className="flex items-center gap-0.5 text-[var(--red)]">
                              <AlertTriangle size={10} />
                              {entry.violations_count} violations
                            </span>
                          )}
                          <span className="text-[var(--dim)]">
                            {entry.countries.slice(0, 3).join(", ")}
                            {entry.countries.length > 3 && ` +${entry.countries.length - 3}`}
                          </span>
                        </div>

                        <p className="mt-1.5 text-[9px] text-[var(--dim)]">
                          {new Date(entry.timestamp).toLocaleString()}
                        </p>
                      </motion.div>
                    );
                  })}
                </div>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
