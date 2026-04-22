"use client";

import { useState, useEffect } from "react";
import { motion } from "framer-motion";
import { Database, AlertTriangle, RefreshCw } from "lucide-react";
import { fetchCorpusFreshness } from "@/lib/api";
import type { FreshnessReport } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

const FRESHNESS_COLORS: Record<string, string> = {
  current: "#22C55E",
  aging: "#EAB308",
  stale: "#F59E0B",
  outdated: "#EF4444",
  unknown: "#6B7280",
};

const TIER_COLORS: Record<string, string> = {
  curated: "#3B82F6",
  web: "#8B5CF6",
};

export default function SourceIntelligencePanel() {
  const [data, setData] = useState<FreshnessReport | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchCorpusFreshness().then((d) => { setData(d); setLoading(false); });
  }, []);

  if (loading) {
    return (
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="glass-card p-6">
        <div className="flex items-center gap-2 text-[var(--muted)]">
          <RefreshCw size={14} className="animate-spin" />
          <span className="text-xs">Loading source intelligence...</span>
        </div>
      </motion.div>
    );
  }

  if (!data) return null;

  // by_country and by_tier may be nested {key: {total, ...}} or flat {key: number}
  const resolveCount = (v: unknown): number => (typeof v === "number" ? v : typeof v === "object" && v !== null && "total" in v ? (v as Record<string, number>).total : 0);
  const freshnessEntries = Object.entries(data.by_freshness).map(([k, v]) => [k, resolveCount(v)] as [string, number]).sort(([, a], [, b]) => b - a);
  const countryEntries = Object.entries(data.by_country).map(([k, v]) => [k, resolveCount(v)] as [string, number]).sort(([, a], [, b]) => b - a).slice(0, 12);
  const tierEntries = Object.entries(data.by_tier).map(([k, v]) => [k, resolveCount(v)] as [string, number]);
  const maxCountryCount = Math.max(...countryEntries.map(([, v]) => v), 1);

  return (
    <div className="space-y-4">
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="glass-card p-6">
        <div className="flex items-center gap-2 mb-4">
          <Database size={16} className="text-[var(--accent)]" />
          <h3 className="text-sm font-bold text-[var(--text)]">Source Intelligence</h3>
          <span className="ml-auto text-[11px] text-[var(--dim)]">
            {data.total_sources} sources &bull; Score: {Math.round(data.freshness_score * 100)}%
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {/* Freshness Score Gauge */}
          <div className="rounded-lg bg-[var(--surface2)] p-4 text-center">
            <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2">Freshness Score</p>
            <div className="relative mx-auto h-20 w-20">
              <svg viewBox="0 0 100 100" className="w-full h-full">
                <circle cx="50" cy="50" r="40" fill="none" stroke="var(--surface)" strokeWidth="8" />
                <motion.circle
                  cx="50" cy="50" r="40" fill="none"
                  stroke={data.freshness_score >= 0.7 ? "#22C55E" : data.freshness_score >= 0.4 ? "#EAB308" : "#EF4444"}
                  strokeWidth="8"
                  strokeLinecap="round"
                  strokeDasharray={`${data.freshness_score * 251.2} 251.2`}
                  transform="rotate(-90 50 50)"
                  initial={{ strokeDasharray: "0 251.2" }}
                  animate={{ strokeDasharray: `${data.freshness_score * 251.2} 251.2` }}
                  transition={{ duration: 0.8, ease: [0.4, 0, 0.2, 1] }}
                />
                <text x="50" y="54" textAnchor="middle" fill="var(--text)" fontSize="18" fontWeight="800">
                  {Math.round(data.freshness_score * 100)}
                </text>
              </svg>
            </div>
            <p className="text-[13px] text-[var(--muted)] mt-1">{data.needs_recheck} need recheck</p>
          </div>

          {/* Freshness Distribution */}
          <div className="rounded-lg bg-[var(--surface2)] p-4">
            <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2">Freshness Distribution</p>
            <div className="space-y-1.5">
              {freshnessEntries.map(([key, count]) => (
                <div key={key} className="flex items-center gap-2">
                  <div className="h-2.5 w-2.5 rounded-full" style={{ background: FRESHNESS_COLORS[key] || "#6B7280" }} />
                  <span className="text-[13px] text-[var(--muted)] capitalize w-16">{key}</span>
                  <div className="flex-1 h-2 rounded-full bg-[var(--surface)] overflow-hidden">
                    <motion.div
                      className="h-full rounded-full"
                      style={{ background: FRESHNESS_COLORS[key] || "#6B7280" }}
                      initial={{ width: 0 }}
                      animate={{ width: `${(count / data.total_sources) * 100}%` }}
                      transition={{ duration: 0.5 }}
                    />
                  </div>
                  <span className="text-[11px] font-bold text-[var(--text)] w-8 text-right">{count}</span>
                </div>
              ))}
            </div>
          </div>

          {/* Tier Distribution */}
          <div className="rounded-lg bg-[var(--surface2)] p-4">
            <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2">Source Tiers</p>
            <div className="space-y-2">
              {tierEntries.map(([tier, count]) => (
                <div key={tier} className="flex items-center gap-2">
                  <div className="h-2.5 w-2.5 rounded-full" style={{ background: TIER_COLORS[tier] || "#6B7280" }} />
                  <span className="text-[13px] text-[var(--muted)] capitalize w-12">{tier}</span>
                  <span className="text-xs font-bold text-[var(--text)]">{count}</span>
                  <span className="text-[11px] text-[var(--dim)]">({Math.round((count / data.total_sources) * 100)}%)</span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Country Coverage */}
        <div className="mt-4">
          <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2">Country Coverage (Top 12)</p>
          <div className="grid grid-cols-2 md:grid-cols-3 gap-x-4 gap-y-1.5">
            {countryEntries.map(([country, count]) => (
              <div key={country} className="flex items-center gap-2">
                <span className="text-[13px] text-[var(--muted)] w-20 truncate">{country}</span>
                <div className="flex-1 h-2 rounded-full bg-[var(--surface)] overflow-hidden">
                  <motion.div
                    className="h-full rounded-full bg-[var(--accent)]"
                    initial={{ width: 0 }}
                    animate={{ width: `${(count / maxCountryCount) * 100}%` }}
                    transition={{ duration: 0.5 }}
                  />
                </div>
                <span className="text-[11px] font-bold text-[var(--text)] w-6 text-right">{count}</span>
              </div>
            ))}
          </div>
        </div>

        {/* Stale Sources */}
        {data.stale_sources.length > 0 && (
          <div className="mt-4">
            <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2 flex items-center gap-1">
              <AlertTriangle size={10} className="text-[var(--yellow)]" />
              Stale Sources ({data.stale_sources.length})
            </p>
            <div className="space-y-1 max-h-40 overflow-y-auto">
              {data.stale_sources.slice(0, 10).map((s) => (
                <div key={s.source_id} className="flex items-center gap-2 text-[13px] rounded bg-[var(--surface2)] px-2 py-1">
                  <span className="text-[var(--yellow)] font-semibold capitalize">{s.freshness}</span>
                  <span className="text-[var(--text)] truncate flex-1">{s.title}</span>
                  <span className="text-[var(--dim)]">{s.country}</span>
                  {s.days_since_check != null && <span className="text-[var(--dim)]">{s.days_since_check}d ago</span>}
                </div>
              ))}
            </div>
          </div>
        )}
      </motion.div>
    </div>
  );
}
