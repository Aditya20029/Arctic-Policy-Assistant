"use client";

import { motion, AnimatePresence } from "framer-motion";
import { X, Trash2, Clock, AlertTriangle } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { riskHex } from "@/lib/utils";

export default function HistoryPanel() {
  const {
    historyOpen,
    setHistoryOpen,
    history,
    deleteHistoryEntry,
    clearHistory,
    restoreHistoryEntry,
  } = useAppStore();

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
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ type: "spring", stiffness: 300, damping: 30 }}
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
                {history.length > 0 && (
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
                  {history.map((entry, i) => (
                    <motion.div
                      key={entry.id}
                      initial={{ opacity: 0, y: 10 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ delay: i * 0.03 }}
                      className="glass-card cursor-pointer p-3 transition-all hover:border-[var(--accent)]"
                      onClick={() => restoreHistoryEntry(entry.id)}
                    >
                      <div className="mb-1.5 flex items-start justify-between">
                        <p className="line-clamp-2 text-xs font-semibold text-[var(--text)]">
                          {entry.scenario_summary}
                        </p>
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
                  ))}
                </div>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
