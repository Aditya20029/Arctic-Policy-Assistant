"use client";

import { useState, useEffect, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Scale, Search, ChevronDown, ChevronRight, RefreshCw } from "lucide-react";
import { fetchTreaties } from "@/lib/api";
import type { TreatyData } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

const STATUS_COLORS: Record<string, string> = {
  ratified: "#22C55E",
  signed: "#3B82F6",
  acceded: "#8B5CF6",
  adopted: "#22D3EE",
  "in force": "#22C55E",
  pending: "#EAB308",
  observer: "#F59E0B",
};

function statusColor(s: string): string {
  const lower = s.toLowerCase();
  for (const [key, color] of Object.entries(STATUS_COLORS)) {
    if (lower.includes(key)) return color;
  }
  return "var(--dim)";
}

export default function TreatyBrowser() {
  const [data, setData] = useState<TreatyData | null>(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [expandedTreaty, setExpandedTreaty] = useState<string | null>(null);

  useEffect(() => {
    fetchTreaties().then((d) => { setData(d); setLoading(false); });
  }, []);

  const filteredTreaties = useMemo(() => {
    if (!data?.treaties) return [];
    const entries = Object.entries(data.treaties);
    if (!search) return entries;
    const q = search.toLowerCase();
    return entries.filter(([name, signatories]) =>
      name.toLowerCase().includes(q) ||
      signatories.some((s) => s.country.toLowerCase().includes(q))
    );
  }, [data, search]);

  if (loading) {
    return (
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="glass-card p-6">
        <div className="flex items-center gap-2 text-[var(--muted)]">
          <RefreshCw size={14} className="animate-spin" />
          <span className="text-xs">Loading treaty data...</span>
        </div>
      </motion.div>
    );
  }

  if (!data || Object.keys(data.treaties).length === 0) return null;

  return (
    <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
      className="glass-card p-6">
      <div className="flex items-center gap-2 mb-4">
        <Scale size={16} className="text-[var(--accent)]" />
        <h3 className="text-sm font-bold text-[var(--text)]">Treaty & Authority Browser</h3>
        <span className="ml-auto text-[11px] text-[var(--dim)]">{data.total_entries} entries</span>
      </div>

      {/* Search */}
      <div className="relative mb-3">
        <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--dim)]" />
        <input
          type="text"
          placeholder="Search treaties or countries..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Search treaties"
          className="w-full rounded-md border border-[var(--border-color)] bg-[var(--surface2)] py-1.5 pl-8 pr-3 text-[11px] text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none"
        />
      </div>

      {/* Treaty list */}
      <div className="space-y-1 max-h-[500px] overflow-y-auto">
        {filteredTreaties.map(([name, signatories]) => {
          const isExpanded = expandedTreaty === name;
          return (
            <div key={name} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] overflow-hidden">
              <button
                aria-expanded={isExpanded}
                onClick={() => setExpandedTreaty(isExpanded ? null : name)}
                className="w-full flex items-center gap-2 px-3 py-2 text-left hover:bg-[var(--surface)] transition-colors"
              >
                {isExpanded ? <ChevronDown size={12} className="text-[var(--dim)]" /> : <ChevronRight size={12} className="text-[var(--dim)]" />}
                <span className="text-[11px] font-semibold text-[var(--text)] flex-1">{name}</span>
                <span className="text-[11px] text-[var(--dim)]">{signatories.length} {signatories.length === 1 ? "party" : "parties"}</span>
              </button>

              <AnimatePresence>
                {isExpanded && (
                  <motion.div
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: "auto", opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                    transition={{ duration: 0.2 }}
                    className="overflow-hidden"
                  >
                    <div className="px-3 pb-2.5 space-y-1 border-t border-[var(--border-color)]">
                      <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 gap-y-0.5 mt-2 text-[13px]">
                        <span className="font-bold text-[var(--dim)] uppercase tracking-wider">Country</span>
                        <span className="font-bold text-[var(--dim)] uppercase tracking-wider">Status</span>
                        <span className="font-bold text-[var(--dim)] uppercase tracking-wider">Date</span>
                        {signatories.map((s, i) => (
                          <div key={i} className="contents">
                            <span className="text-[var(--text)] font-medium py-0.5">{s.country}</span>
                            <span className="rounded-full px-2 py-0.5 text-[11px] font-bold" style={{
                              color: statusColor(s.status),
                              background: `color-mix(in srgb, ${statusColor(s.status)} 12%, transparent)`,
                            }}>
                              {s.status}
                            </span>
                            <span className="text-[var(--dim)] py-0.5">{s.date || "—"}</span>
                          </div>
                        ))}
                      </div>
                      {signatories.some((s) => s.notes) && (
                        <div className="mt-1.5 space-y-0.5">
                          {signatories.filter((s) => s.notes).map((s, i) => (
                            <p key={i} className="text-[11px] text-[var(--dim)] italic">
                              <span className="font-semibold text-[var(--muted)]">{s.country}:</span> {s.notes}
                            </p>
                          ))}
                        </div>
                      )}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          );
        })}

        {filteredTreaties.length === 0 && (
          <p className="text-xs text-[var(--dim)] text-center py-4">No treaties matching &quot;{search}&quot;</p>
        )}
      </div>
    </motion.div>
  );
}
