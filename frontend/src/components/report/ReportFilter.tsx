"use client";

import { Search, Filter, X } from "lucide-react";
import { motion, AnimatePresence } from "framer-motion";
import { useTheme } from "next-themes";

export interface ReportFilters {
  searchQuery: string;
  countryFilter: string;
  verdictFilter: string[];
  confidenceThreshold: number;
}

const VERDICTS = [
  { value: "SATISFIED", label: "Compliant", color: "var(--green)" },
  { value: "CONFLICT", label: "Violation", color: "var(--red)" },
  { value: "NOT_RELEVANT", label: "N/A", color: "var(--dim)" },
  { value: "INSUFFICIENT_EVIDENCE", label: "Insufficient", color: "var(--yellow)" },
];

export default function ReportFilter({
  filters,
  onChange,
  countries,
}: {
  filters: ReportFilters;
  onChange: (f: ReportFilters) => void;
  countries: string[];
}) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const hasActive = filters.searchQuery || filters.countryFilter || filters.verdictFilter.length > 0 || filters.confidenceThreshold > 0;

  const clearAll = () =>
    onChange({ searchQuery: "", countryFilter: "", verdictFilter: [], confidenceThreshold: 0 });

  return (
    <motion.div
      initial={{ opacity: 0, y: -8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3 }}
      className="relative overflow-hidden rounded-2xl"
      data-print-hide
    >
      <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #6366F140, transparent 30%, transparent 70%, #6366F120)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative p-3 space-y-2.5 backdrop-blur-xl" style={{ background: lt ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: lt ? "0 2px 8px rgba(0,0,0,0.06)" : undefined }}>
      <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #6366F130, transparent)" }} />
      {/* Search bar */}
      <div className="relative">
        <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--dim)]" />
        <input
          type="text"
          placeholder="Search findings, assessments, authorities..."
          value={filters.searchQuery}
          onChange={(e) => onChange({ ...filters, searchQuery: e.target.value })}
          aria-label="Search findings"
          className="w-full rounded-md border border-[var(--border-color)] bg-[var(--surface2)] py-1.5 pl-8 pr-8 text-[11px] text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none"
        />
        {filters.searchQuery && (
          <button onClick={() => onChange({ ...filters, searchQuery: "" })}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--dim)] hover:text-[var(--text)]">
            <X size={12} />
          </button>
        )}
      </div>

      {/* Filter row */}
      <div className="flex flex-wrap items-center gap-2">
        <Filter size={11} className="text-[var(--dim)]" />

        {/* Country */}
        <select
          value={filters.countryFilter}
          onChange={(e) => onChange({ ...filters, countryFilter: e.target.value })}
          aria-label="Filter by country"
          className="rounded-md border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-1 text-[13px] text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
        >
          <option value="">All Countries</option>
          {countries.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>

        {/* Verdict toggles */}
        {VERDICTS.map((v) => {
          const active = filters.verdictFilter.includes(v.value);
          return (
            <button
              key={v.value}
              onClick={() => {
                const next = active
                  ? filters.verdictFilter.filter((x) => x !== v.value)
                  : [...filters.verdictFilter, v.value];
                onChange({ ...filters, verdictFilter: next });
              }}
              className="rounded-full px-2 py-0.5 text-[11px] font-bold transition-all border"
              style={{
                color: active ? v.color : "var(--dim)",
                borderColor: active ? v.color : "var(--border-color)",
                background: active ? `color-mix(in srgb, ${v.color} 12%, transparent)` : "transparent",
              }}
            >
              {v.label}
            </button>
          );
        })}

        {/* Confidence threshold */}
        <div className="flex items-center gap-1.5 ml-auto">
          <span className="text-[11px] text-[var(--dim)]">Min confidence:</span>
          <input
            type="range"
            min={0}
            max={100}
            step={5}
            value={filters.confidenceThreshold}
            onChange={(e) => onChange({ ...filters, confidenceThreshold: Number(e.target.value) })}
            aria-label="Minimum confidence threshold"
            className="h-1 w-16 accent-[var(--accent)]"
          />
          <span className="text-[11px] font-bold text-[var(--text)] w-6">{filters.confidenceThreshold}%</span>
        </div>

        {/* Clear all */}
        <AnimatePresence>
          {hasActive && (
            <motion.button
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.8 }}
              onClick={clearAll}
              className="rounded-full border border-[var(--border-color)] px-2 py-0.5 text-[11px] font-semibold text-[var(--red)] hover:bg-[var(--surface2)]"
            >
              Clear
            </motion.button>
          )}
        </AnimatePresence>
      </div>
      </div>
    </motion.div>
  );
}

/** Highlight matching text in a string */
export function highlightMatch(text: string, query: string): React.ReactNode {
  if (!query || query.length < 2) return text;
  const regex = new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi");
  const parts = text.split(regex);
  return parts.map((part, i) =>
    regex.test(part)
      ? <mark key={i} className="rounded-sm px-0.5" style={{ background: "color-mix(in srgb, var(--accent) 25%, transparent)" }}>{part}</mark>
      : part
  );
}
