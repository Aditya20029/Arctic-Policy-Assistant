"use client";

import { useState, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  ChevronDown,
  ChevronRight,
  Search,
  ArrowUpDown,
  ArrowRight,
  Shield,
  AlertTriangle,
  Scale,
  Zap,
  Copy,
  Check,
  LayoutGrid,
  List,
  Filter,
} from "lucide-react";
import { useTheme } from "next-themes";
import type { DecisionRow } from "@/lib/api";

/* ─── Risk severity heuristic ─── */
function inferRiskSeverity(risk: string): "critical" | "high" | "medium" | "low" {
  const lower = risk.toLowerCase();
  if (/criminal|detention|seizure|armed conflict|war crime|lethal|sovereignty violation|international incident/i.test(lower)) return "critical";
  if (/sanctions?|diplomatic|protest|escalat|violat|penalt|prosecution|liability|arrest/i.test(lower)) return "high";
  if (/fine|reputat|delay|challenge|disput|tension|complaint/i.test(lower)) return "medium";
  return "low";
}

const SEVERITY_CONFIG = {
  critical: { color: "#EF4444", bg: "rgba(239,68,68,0.08)", border: "rgba(239,68,68,0.30)", label: "CRITICAL", icon: AlertTriangle },
  high:     { color: "#F59E0B", bg: "rgba(245,158,11,0.08)", border: "rgba(245,158,11,0.25)", label: "HIGH",     icon: AlertTriangle },
  medium:   { color: "#3B82F6", bg: "rgba(59,130,246,0.08)", border: "rgba(59,130,246,0.20)", label: "MEDIUM",   icon: Shield },
  low:      { color: "#22C55E", bg: "rgba(34,197,94,0.08)",  border: "rgba(34,197,94,0.20)",  label: "LOW",      icon: Shield },
};

const SORT_OPTIONS = [
  { value: "risk-desc", label: "Risk: High → Low" },
  { value: "risk-asc",  label: "Risk: Low → High" },
  { value: "original",  label: "Original Order" },
] as const;

type SortKey = (typeof SORT_OPTIONS)[number]["value"];

const SEVERITY_ORDER: Record<string, number> = { critical: 4, high: 3, medium: 2, low: 1 };

function copyToClipboard(text: string) {
  return navigator.clipboard.writeText(text);
}

/* ─── Main Component ─── */
export default function DecisionMatrix({ rows }: { rows: DecisionRow[] }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortKey>("original");
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set());
  const [viewMode, setViewMode] = useState<"cards" | "table">("cards");
  const [severityFilter, setSeverityFilter] = useState<Set<string>>(new Set());
  const [copiedId, setCopiedId] = useState<number | null>(null);

  // Enrich rows with inferred severity
  const enriched = useMemo(() =>
    rows.map((row, i) => ({
      ...row,
      idx: i,
      severity: inferRiskSeverity(row.risk_if_violated),
    })),
    [rows]
  );

  // Filter
  const filtered = useMemo(() => {
    let list = enriched;
    const q = search.toLowerCase();
    if (q.length >= 2) {
      list = list.filter(r =>
        r.condition.toLowerCase().includes(q) ||
        r.legal_regime.toLowerCase().includes(q) ||
        r.action_required.toLowerCase().includes(q) ||
        r.risk_if_violated.toLowerCase().includes(q)
      );
    }
    if (severityFilter.size > 0) {
      list = list.filter(r => severityFilter.has(r.severity));
    }
    return list;
  }, [enriched, search, severityFilter]);

  // Sort
  const sorted = useMemo(() => {
    const arr = [...filtered];
    if (sort === "risk-desc") arr.sort((a, b) => (SEVERITY_ORDER[b.severity] || 0) - (SEVERITY_ORDER[a.severity] || 0));
    else if (sort === "risk-asc") arr.sort((a, b) => (SEVERITY_ORDER[a.severity] || 0) - (SEVERITY_ORDER[b.severity] || 0));
    return arr;
  }, [filtered, sort]);

  // Summary counts
  const counts = useMemo(() => {
    const c = { critical: 0, high: 0, medium: 0, low: 0 };
    enriched.forEach(r => c[r.severity]++);
    return c;
  }, [enriched]);

  const toggle = (idx: number) => {
    setExpandedIds(prev => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx); else next.add(idx);
      return next;
    });
  };

  const expandAll = () => setExpandedIds(new Set(sorted.map(r => r.idx)));
  const collapseAll = () => setExpandedIds(new Set());

  const toggleSeverityFilter = (sev: string) => {
    setSeverityFilter(prev => {
      const next = new Set(prev);
      if (next.has(sev)) next.delete(sev); else next.add(sev);
      return next;
    });
  };

  const handleCopy = (row: typeof enriched[0]) => {
    const text = `IF: ${row.condition}\nLAW: ${row.legal_regime}\nACTION: ${row.action_required}\nRISK: ${row.risk_if_violated}`;
    copyToClipboard(text).then(() => {
      setCopiedId(row.idx);
      setTimeout(() => setCopiedId(null), 2000);
    });
  };

  return (
    <div className="space-y-4">
      {/* ── Summary Bar ── */}
      <div className="flex flex-wrap items-center gap-2">
        {(["critical", "high", "medium", "low"] as const).map(sev => {
          const cfg = SEVERITY_CONFIG[sev];
          const count = counts[sev];
          const active = severityFilter.size === 0 || severityFilter.has(sev);
          return (
            <motion.button
              key={sev}
              whileTap={{ scale: 0.95 }}
              onClick={() => toggleSeverityFilter(sev)}
              className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[11px] font-bold uppercase tracking-wider transition-all"
              style={{
                background: active ? cfg.bg : "transparent",
                color: active ? cfg.color : "var(--dim)",
                border: `1px solid ${active ? cfg.border : "var(--border-color)"}`,
                opacity: count === 0 ? 0.4 : 1,
              }}
            >
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: cfg.color, opacity: active ? 1 : 0.3 }} />
              {cfg.label}
              <span className="ml-0.5 rounded-full px-1.5 py-0.5 text-[9px] font-bold" style={{ background: active ? `${cfg.color}20` : "var(--surface2)", color: active ? cfg.color : "var(--dim)" }}>
                {count}
              </span>
            </motion.button>
          );
        })}
      </div>

      {/* ── Controls Row ── */}
      <div className="flex flex-wrap items-center gap-2">
        {/* Search */}
        <div className="relative flex-1 min-w-[200px]">
          <Search size={12} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--dim)]" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search conditions, laws, actions..."
            aria-label="Search decision matrix"
            className="w-full rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] py-1.5 pl-8 pr-3 text-[11px] text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]/30 transition-colors"
          />
        </div>

        {/* Sort */}
        <div className="flex items-center gap-1.5">
          <ArrowUpDown size={11} className="text-[var(--dim)]" />
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value as SortKey)}
            aria-label="Sort decision matrix"
            className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-1.5 text-[11px] text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
          >
            {SORT_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </div>

        {/* View toggle */}
        <div className="flex items-center rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-0.5">
          <button
            onClick={() => setViewMode("cards")}
            className={`rounded-md p-1.5 transition-colors ${viewMode === "cards" ? "bg-[var(--accent-glow)] text-[var(--accent)]" : "text-[var(--dim)] hover:text-[var(--text)]"}`}
            aria-label="Card view"
          >
            <LayoutGrid size={12} />
          </button>
          <button
            onClick={() => setViewMode("table")}
            className={`rounded-md p-1.5 transition-colors ${viewMode === "table" ? "bg-[var(--accent-glow)] text-[var(--accent)]" : "text-[var(--dim)] hover:text-[var(--text)]"}`}
            aria-label="Table view"
          >
            <List size={12} />
          </button>
        </div>

        {/* Expand / Collapse */}
        {viewMode === "cards" && (
          <div className="flex gap-1 text-[11px]">
            <button onClick={expandAll} className="rounded-md border border-[var(--border-color)] px-2 py-1 text-[var(--dim)] hover:text-[var(--text)] transition-colors">
              Expand All
            </button>
            <button onClick={collapseAll} className="rounded-md border border-[var(--border-color)] px-2 py-1 text-[var(--dim)] hover:text-[var(--text)] transition-colors">
              Collapse All
            </button>
          </div>
        )}
      </div>

      {/* ── Results info ── */}
      {(search || severityFilter.size > 0) && (
        <p className="text-[11px] text-[var(--dim)]">
          Showing {sorted.length} of {enriched.length} decisions
          {severityFilter.size > 0 && (
            <button onClick={() => setSeverityFilter(new Set())} className="ml-2 text-[var(--accent)] hover:underline">
              Clear filters
            </button>
          )}
        </p>
      )}

      {/* ── Card View ── */}
      {viewMode === "cards" && (
        <div className="space-y-3">
          <AnimatePresence mode="popLayout">
            {sorted.map((row, i) => {
              const cfg = SEVERITY_CONFIG[row.severity];
              const SevIcon = cfg.icon;
              const expanded = expandedIds.has(row.idx);
              return (
                <motion.div
                  key={row.idx}
                  layout
                  initial={{ opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -8, scale: 0.97 }}
                  transition={{ duration: 0.25, delay: i * 0.03 }}
                  className="group relative overflow-hidden rounded-xl border transition-colors"
                  style={{ borderColor: expanded ? cfg.border : "var(--border-color)", background: expanded ? cfg.bg : (lt ? "#FFFFFF" : "rgba(12,14,20,0.88)"), boxShadow: lt ? "0 1px 4px rgba(0,0,0,0.06)" : undefined }}
                >
                  {/* Top color accent line */}
                  <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${cfg.color}60, transparent)` }} />

                  {/* Header (clickable) */}
                  <button
                    onClick={() => toggle(row.idx)}
                    aria-expanded={expanded}
                    className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-[var(--surface2)]/30 transition-colors"
                  >
                    {/* Row number + severity indicator */}
                    <div className="flex flex-col items-center gap-1 pt-0.5">
                      <span
                        className="flex h-7 w-7 items-center justify-center rounded-lg text-[11px] font-bold"
                        style={{ background: `${cfg.color}15`, color: cfg.color, border: `1px solid ${cfg.color}30` }}
                      >
                        {row.idx + 1}
                      </span>
                      <SevIcon size={10} style={{ color: cfg.color }} />
                    </div>

                    {/* Content preview */}
                    <div className="flex-1 min-w-0">
                      {/* Condition (IF) */}
                      <div className="flex items-center gap-1.5 mb-1">
                        <span className="flex-shrink-0 rounded px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wider bg-[var(--surface2)] text-[var(--accent)]">
                          IF
                        </span>
                        <span className="text-xs font-semibold text-[var(--text)] leading-snug">{row.condition}</span>
                      </div>

                      {/* Quick preview of action */}
                      {!expanded && (
                        <div className="flex items-center gap-1.5 mt-1">
                          <span className="flex-shrink-0 rounded px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wider" style={{ background: `${cfg.color}12`, color: cfg.color }}>
                            THEN
                          </span>
                          <span className="text-[11px] text-[var(--muted)] truncate">{row.action_required}</span>
                        </div>
                      )}
                    </div>

                    {/* Right side: severity badge + chevron */}
                    <div className="flex items-center gap-2 flex-shrink-0">
                      <span
                        className="rounded-full px-2 py-0.5 text-[9px] font-bold uppercase tracking-wider"
                        style={{ background: `${cfg.color}15`, color: cfg.color, border: `1px solid ${cfg.color}25` }}
                      >
                        {cfg.label}
                      </span>
                      <motion.div animate={{ rotate: expanded ? 180 : 0 }} transition={{ duration: 0.2 }}>
                        <ChevronDown size={14} style={{ color: cfg.color }} />
                      </motion.div>
                    </div>
                  </button>

                  {/* Expanded Detail */}
                  <AnimatePresence>
                    {expanded && (
                      <motion.div
                        initial={{ height: 0, opacity: 0 }}
                        animate={{ height: "auto", opacity: 1 }}
                        exit={{ height: 0, opacity: 0 }}
                        transition={{ duration: 0.25, ease: "easeInOut" }}
                        className="overflow-hidden"
                      >
                        <div className="px-4 pb-4 pt-1 space-y-3 border-t" style={{ borderColor: `${cfg.color}20` }}>
                          {/* Visual flow: IF → LAW → DO → RISK */}
                          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                            {/* Legal Regime */}
                            <div className="rounded-lg border border-[var(--border-color)]/50 bg-[var(--surface)]/60 p-3">
                              <div className="flex items-center gap-1.5 mb-1.5">
                                <Scale size={11} className="text-[var(--accent)]" />
                                <span className="text-[9px] font-bold uppercase tracking-wider text-[var(--accent)]">Legal Regime</span>
                              </div>
                              <p className="text-[11px] leading-relaxed text-[var(--text)]">{row.legal_regime}</p>
                            </div>

                            {/* Action Required */}
                            <div className="rounded-lg border border-[var(--border-color)]/50 bg-[var(--surface)]/60 p-3">
                              <div className="flex items-center gap-1.5 mb-1.5">
                                <Zap size={11} className="text-[#22C55E]" />
                                <span className="text-[9px] font-bold uppercase tracking-wider text-[#22C55E]">Action Required</span>
                              </div>
                              <p className="text-[11px] leading-relaxed text-[var(--text)]">{row.action_required}</p>
                            </div>
                          </div>

                          {/* Risk */}
                          <div className="rounded-lg border p-3" style={{ borderColor: `${cfg.color}30`, background: `${cfg.color}06` }}>
                            <div className="flex items-center gap-1.5 mb-1.5">
                              <AlertTriangle size={11} style={{ color: cfg.color }} />
                              <span className="text-[9px] font-bold uppercase tracking-wider" style={{ color: cfg.color }}>Risk if Violated</span>
                            </div>
                            <p className="text-[11px] leading-relaxed text-[var(--text)]">{row.risk_if_violated}</p>
                          </div>

                          {/* Visual flow diagram */}
                          <div className="flex items-center justify-center gap-1 text-[9px] font-bold uppercase tracking-wider text-[var(--dim)] py-1">
                            <span className="rounded bg-[var(--accent-glow)] px-2 py-0.5 text-[var(--accent)]">Condition</span>
                            <ArrowRight size={10} className="text-[var(--dim)]" />
                            <span className="rounded bg-[var(--accent-glow)] px-2 py-0.5 text-[var(--accent)]">Law</span>
                            <ArrowRight size={10} className="text-[var(--dim)]" />
                            <span className="rounded bg-[#22C55E]/10 px-2 py-0.5 text-[#22C55E]">Action</span>
                            <ArrowRight size={10} className="text-[var(--dim)]" />
                            <span className="rounded px-2 py-0.5" style={{ background: `${cfg.color}12`, color: cfg.color }}>Risk</span>
                          </div>

                          {/* Copy button */}
                          <div className="flex justify-end">
                            <button
                              onClick={(e) => { e.stopPropagation(); handleCopy(row); }}
                              className="flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-medium text-[var(--dim)] hover:text-[var(--accent)] hover:bg-[var(--surface2)] transition-colors"
                            >
                              {copiedId === row.idx ? <><Check size={10} className="text-[var(--green)]" /> Copied</> : <><Copy size={10} /> Copy Row</>}
                            </button>
                          </div>
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </motion.div>
              );
            })}
          </AnimatePresence>
        </div>
      )}

      {/* ── Table View ── */}
      {viewMode === "table" && (
        <div className="overflow-x-auto rounded-xl border border-[var(--border-color)] bg-[var(--surface)]/40">
          <table className="w-full text-[11px]">
            <thead>
              <tr className="border-b border-[var(--border-color)] bg-[var(--surface2)]/30">
                <th className="w-8 p-2.5 text-center font-bold text-[var(--dim)]">#</th>
                <th className="p-2.5 text-left font-bold uppercase tracking-wider text-[var(--dim)] text-[9px]">
                  <div className="flex items-center gap-1"><Filter size={9} /> Condition (IF)</div>
                </th>
                <th className="p-2.5 text-left font-bold uppercase tracking-wider text-[var(--dim)] text-[9px]">
                  <div className="flex items-center gap-1"><Scale size={9} /> Legal Regime</div>
                </th>
                <th className="p-2.5 text-left font-bold uppercase tracking-wider text-[var(--dim)] text-[9px]">
                  <div className="flex items-center gap-1"><Zap size={9} /> Action Required</div>
                </th>
                <th className="p-2.5 text-left font-bold uppercase tracking-wider text-[var(--dim)] text-[9px]">
                  <div className="flex items-center gap-1"><AlertTriangle size={9} /> Risk</div>
                </th>
                <th className="w-16 p-2.5 text-center font-bold uppercase tracking-wider text-[var(--dim)] text-[9px]">Level</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((row, i) => {
                const cfg = SEVERITY_CONFIG[row.severity];
                return (
                  <motion.tr
                    key={row.idx}
                    initial={{ opacity: 0 }}
                    animate={{ opacity: 1 }}
                    transition={{ delay: i * 0.03 }}
                    className="border-b border-[var(--border-color)]/30 hover:bg-[var(--surface2)]/30 transition-colors"
                  >
                    <td className="p-2.5 text-center">
                      <span
                        className="inline-flex h-5 w-5 items-center justify-center rounded text-[9px] font-bold"
                        style={{ background: `${cfg.color}15`, color: cfg.color }}
                      >
                        {row.idx + 1}
                      </span>
                    </td>
                    <td className="p-2.5 font-semibold text-[var(--text)] max-w-[200px]">
                      {row.condition}
                    </td>
                    <td className="p-2.5 text-[var(--muted)] max-w-[180px]">
                      <span className="text-[var(--accent)] font-medium">{row.legal_regime}</span>
                    </td>
                    <td className="p-2.5 text-[var(--text)] max-w-[200px]">
                      {row.action_required}
                    </td>
                    <td className="p-2.5 max-w-[200px]" style={{ color: cfg.color }}>
                      {row.risk_if_violated}
                    </td>
                    <td className="p-2.5 text-center">
                      <span
                        className="inline-block rounded-full px-2 py-0.5 text-[8px] font-bold uppercase"
                        style={{ background: `${cfg.color}15`, color: cfg.color, border: `1px solid ${cfg.color}25` }}
                      >
                        {cfg.label}
                      </span>
                    </td>
                  </motion.tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Empty state */}
      {sorted.length === 0 && (
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--surface2)]/30 p-8 text-center">
          <Search size={20} className="mx-auto mb-2 text-[var(--dim)]" />
          <p className="text-xs text-[var(--muted)]">No decisions match your filters</p>
          <button
            onClick={() => { setSearch(""); setSeverityFilter(new Set()); }}
            className="mt-2 text-[11px] text-[var(--accent)] hover:underline"
          >
            Clear all filters
          </button>
        </div>
      )}
    </div>
  );
}
