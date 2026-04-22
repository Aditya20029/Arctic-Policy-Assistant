"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import { useTheme } from "next-themes";
import { motion, AnimatePresence } from "framer-motion";
import {
  Database, FileText, MessageSquare, Star,
  CheckCircle2, AlertTriangle, RefreshCw, BookOpen,
  Globe2, Scale, Server, Clock, Activity, Shield,
  Cpu, Wifi, WifiOff, HardDrive, Zap, TrendingUp,
  BarChart3, Eye, ChevronDown, ChevronRight, X,
  Layers, Radio, Target, CircleDot, Heart, Gauge,
  Settings, Terminal, Network, Lock, Unlock,
} from "lucide-react";
import {
  checkHealth,
  fetchDataStatus,
  fetchFeedbackSummary,
  fetchCorpusSummary,
  type HealthResponse,
  type DataStatusResponse,
  type FeedbackSummaryResponse,
  type CorpusSummaryResponse,
} from "@/lib/api";
import SourceIntelligencePanel from "@/components/tabs/SourceIntelligencePanel";
import TreatyBrowser from "@/components/tabs/TreatyBrowser";
import { PageStagger } from "@/components/motion/FadeIn";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({
    opacity: 1,
    y: 0,
    transition: { delay: i * 0.06, duration: 0.35 },
  }),
};

/* ── Stat Card (enhanced) ──────────────────────────────────── */

function StatCard({
  icon,
  label,
  value,
  sub,
  color = "var(--accent)",
  trend,
  sparkData,
}: {
  icon: React.ReactNode;
  label: string;
  value: string | number;
  sub?: string;
  color?: string;
  trend?: "up" | "down" | "stable";
  sparkData?: number[];
}) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const hex = color.startsWith("#") ? color : color === "var(--blue)" ? "#3B82F6" : color === "var(--cyan)" ? "#06B6D4" : color === "var(--accent)" ? "#6366F1" : color === "var(--orange)" ? "#F59E0B" : "#6366F1";
  return (
    <motion.div whileHover={{ y: -4, scale: 1.02 }} transition={{ duration: 0.2 }} className="group/sc relative overflow-hidden rounded-2xl cursor-default">
      <div className="absolute inset-0 rounded-2xl opacity-40 group-hover/sc:opacity-80 transition-opacity duration-500" style={{ padding: "1px", background: `linear-gradient(135deg, ${hex}${lt ? "90" : "50"}, transparent 40%, transparent 60%, ${hex}${lt ? "70" : "30"})`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative flex items-start gap-3 p-4 backdrop-blur-xl" style={{ background: lt ? `linear-gradient(160deg, ${hex}10, #FFFFFF 50%)` : "rgba(12,14,20,0.88)", boxShadow: lt ? "0 2px 8px rgba(0,0,0,0.06)" : undefined }}>
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${hex}${lt ? "90" : "40"}, transparent)` }} />
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl" style={{ background: lt ? `linear-gradient(135deg, ${hex}35, ${hex}15)` : `linear-gradient(135deg, ${hex}25, ${hex}08)`, boxShadow: lt ? `0 0 16px ${hex}20` : `0 0 12px ${hex}12` }}>
          <span style={{ color: hex }}>{icon}</span>
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[11px] font-bold uppercase tracking-[0.12em]" style={{ color: lt ? "#444444" : "var(--dim)" }}>{label}</p>
          <div className="flex items-baseline gap-2">
            <p className="text-xl font-extrabold" style={{ color: hex, textShadow: lt ? "none" : `0 0 20px ${hex}25` }}>{value}</p>
            {trend && (
              <span className="text-[10px] font-bold" style={{ color: trend === "up" ? "#22C55E" : trend === "down" ? "#EF4444" : "#6B7280" }}>
                {trend === "up" ? "↑" : trend === "down" ? "↓" : "—"}
              </span>
            )}
          </div>
          {sub && <p className="mt-0.5 text-[11px]" style={{ color: lt ? "#666666" : "var(--dim)" }}>{sub}</p>}
          {/* Mini sparkline */}
          {sparkData && sparkData.length > 1 && (
            <div className="mt-1.5 flex items-end gap-px h-4">
              {sparkData.map((v, i) => {
                const max = Math.max(...sparkData);
                const h = max > 0 ? (v / max) * 100 : 0;
                return <div key={i} className="flex-1 rounded-sm transition-all" style={{ height: `${Math.max(h, 8)}%`, background: `${hex}${i === sparkData.length - 1 ? "80" : "30"}`, minWidth: 2 }} />;
              })}
            </div>
          )}
        </div>
      </div>
      <div className="absolute -top-6 -right-6 h-16 w-16 rounded-full opacity-0 group-hover/sc:opacity-[0.06] transition-opacity duration-500 blur-xl" style={{ background: hex }} />
    </motion.div>
  );
}

/* ── Status Pill (enhanced) ───────────────────────────────── */

function StatusPill({ ok, label, pulse }: { ok: boolean; label: string; pulse?: boolean }) {
  return (
    <motion.span
      initial={{ opacity: 0, scale: 0.9 }}
      animate={{ opacity: 1, scale: 1 }}
      className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
      style={{
        background: ok ? "rgba(34,197,94,0.12)" : "rgba(239,68,68,0.12)",
        color: ok ? "#22C55E" : "#EF4444",
        border: `1px solid ${ok ? "rgba(34,197,94,0.25)" : "rgba(239,68,68,0.25)"}`,
      }}
    >
      <span className="relative">
        {ok ? <CheckCircle2 size={12} /> : <AlertTriangle size={12} />}
        {pulse && ok && <span className="absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full bg-[#22C55E] animate-ping" />}
      </span>
      {label}
    </motion.span>
  );
}

/* ── Service Row ──────────────────────────────────────────── */

function ServiceRow({ icon, name, status, detail, color }: { icon: React.ReactNode; name: string; status: string; detail?: string; color: string }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const ok = status === "ok" || status === "configured" || status === "healthy";
  return (
    <div className="flex items-center gap-3 rounded-xl p-3 transition-all" style={{ border: lt ? `1.5px solid ${ok ? `${color}30` : "rgba(239,68,68,0.25)"}` : `1px solid ${ok ? `${color}15` : "rgba(239,68,68,0.15)"}`, background: lt ? "#FFFFFF" : undefined, boxShadow: lt ? "0 1px 4px rgba(0,0,0,0.04)" : undefined }}>
      <div className="flex h-8 w-8 items-center justify-center rounded-lg" style={{ background: lt ? `${color}20` : `${color}12` }}>
        <span style={{ color }}>{icon}</span>
      </div>
      <div className="flex-1 min-w-0">
        <div className="text-xs font-bold text-[var(--text)]">{name}</div>
        {detail && <div className="text-[10px] text-[var(--dim)] truncate">{detail}</div>}
      </div>
      <div className="flex items-center gap-1.5">
        <span className="h-2 w-2 rounded-full" style={{ background: ok ? "#22C55E" : "#EF4444", boxShadow: ok ? "0 0 6px rgba(34,197,94,0.5)" : "0 0 6px rgba(239,68,68,0.5)" }} />
        <span className="text-[10px] font-bold uppercase" style={{ color: ok ? "#22C55E" : "#EF4444" }}>{ok ? "Online" : "Offline"}</span>
      </div>
    </div>
  );
}

/* ── Collapsible Section ──────────────────────────────────── */

function CollapsibleSection({ title, icon, color, badge, defaultOpen = false, children }: { title: string; icon: React.ReactNode; color: string; badge?: string | number; defaultOpen?: boolean; children: React.ReactNode }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const [open, setOpen] = useState(defaultOpen);
  return (
    <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible" className="relative overflow-hidden rounded-2xl" style={{ border: lt ? `1.5px solid ${color}25` : `1px solid ${color}15`, boxShadow: lt ? "0 2px 8px rgba(0,0,0,0.05)" : undefined }}>
      <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: `linear-gradient(135deg, ${color}${lt ? "80" : "50"}, transparent 30%, transparent 70%, ${color}${lt ? "60" : "30"})`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <button onClick={() => setOpen(!open)} className="relative flex w-full items-center justify-between px-5 py-3.5 transition-colors" style={{ background: lt ? "#FFFFFF" : "rgba(12,14,20,0.88)" }}>
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${color}40, transparent)` }} />
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl" style={{ background: `${color}15` }}>
            <span style={{ color }}>{icon}</span>
          </div>
          <span className="text-sm font-bold text-[var(--text)]">{title}</span>
          {badge != null && (
            <span className="rounded-full px-2 py-0.5 text-[10px] font-bold" style={{ background: `${color}15`, color }}>{badge}</span>
          )}
        </div>
        <motion.div animate={{ rotate: open ? 180 : 0 }} transition={{ duration: 0.2 }}>
          <ChevronDown size={16} className="text-[var(--muted)]" />
        </motion.div>
      </button>
      <AnimatePresence>
        {open && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.25 }} className="overflow-hidden">
            <div className="relative px-5 pb-4" style={{ background: lt ? "#FAFAFA" : "rgba(12,14,20,0.88)", borderTop: `1px solid ${color}${lt ? "20" : "10"}` }}>
              {children}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}

/* ── Main Component ────────────────────────────────────────── */

export default function SystemHealthTab() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [dataStatus, setDataStatus] = useState<DataStatusResponse | null>(null);
  const [feedback, setFeedback] = useState<FeedbackSummaryResponse | null>(null);
  const [corpus, setCorpus] = useState<CorpusSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
  const { theme } = useTheme();
  const isLight = theme === "light";

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const errors: string[] = [];
      const [h, d, f, c] = await Promise.all([
        checkHealth().catch(() => null),
        fetchDataStatus().catch((e) => { errors.push(String(e)); return null; }),
        fetchFeedbackSummary().catch((e) => { errors.push(String(e)); return null; }),
        fetchCorpusSummary().catch((e) => { errors.push(String(e)); return null; }),
      ]);
      if (errors.length > 0) {
        // errors are shown in the UI via status indicators
      }
      setHealth(h);
      setDataStatus(d);
      setFeedback(f);
      setCorpus(c);
      setLastRefresh(new Date());
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const isHealthy = health?.status === "healthy";
  const countries = corpus?.summary?.countries ?? [];
  const instruments = corpus?.summary?.instruments ?? [];

  // Computed stats
  const totalServices = 4;
  const onlineServices = [
    isHealthy,
    health?.openai_key === "configured",
    health?.exa_key === "configured",
    !dataStatus?.needs_reingest,
  ].filter(Boolean).length;
  const uptimePct = Math.round((onlineServices / totalServices) * 100);
  const healthColor = uptimePct === 100 ? "#22C55E" : uptimePct >= 75 ? "#F59E0B" : "#EF4444";

  return (
    <PageStagger className="mx-auto max-w-7xl space-y-5">
      {/* ═══════════════════════════════════════════════════════
          HERO HEADER
         ═══════════════════════════════════════════════════════ */}
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="relative overflow-hidden rounded-2xl p-6" style={{ background: `linear-gradient(135deg, rgba(34,197,94,0.15), rgba(99,102,241,0.1), rgba(139,92,246,0.08))`, border: "1px solid rgba(34,197,94,0.15)" }}>
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: "linear-gradient(90deg, #22C55E, #6366F1, #8B5CF6)" }} />
        <div className="relative z-10 flex items-center justify-between flex-wrap gap-4">
          <div className="flex items-center gap-4">
            <motion.div
              initial={{ scale: 0.8, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              transition={{ type: "spring", stiffness: 200 }}
              className="relative flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-[#22C55E] via-[var(--accent)] to-[#8B5CF6] shadow-xl shadow-[#22C55E]/20"
            >
              <Server size={24} className="text-white" />
              <span className="absolute -top-1 -right-1 h-4 w-4 rounded-full border-2 border-[var(--bg)]" style={{ background: healthColor, boxShadow: `0 0 8px ${healthColor}` }} />
            </motion.div>
            <div>
              <h2 className="text-xl font-extrabold tracking-tight" style={isLight ? { color: "#111111" } : { background: "linear-gradient(135deg, var(--text) 0%, #22C55E 50%, var(--accent) 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>System Health Dashboard</h2>
              <p className="text-sm text-[var(--muted)]">Corpus status, model configuration, and operational metrics</p>
            </div>
          </div>
          <div className="flex items-center gap-4">
            {/* Uptime indicator */}
            <div className="flex items-center gap-3 rounded-xl px-4 py-2" style={{ background: isLight ? "#FFFFFF" : "rgba(12,14,20,0.6)", border: `1px solid ${healthColor}${isLight ? "40" : "30"}`, boxShadow: isLight ? "0 1px 4px rgba(0,0,0,0.06)" : undefined }}>
              <Heart size={14} style={{ color: healthColor }} />
              <div>
                <div className="font-mono text-lg font-extrabold" style={{ color: healthColor }}>{uptimePct}%</div>
                <div className="text-[10px] text-[var(--dim)]">Uptime</div>
              </div>
              <div className="text-[10px] text-[var(--dim)]">{onlineServices}/{totalServices} services</div>
            </div>
            {lastRefresh && (
              <div className="text-right">
                <div className="text-[10px] text-[var(--dim)]">Last refreshed</div>
                <div className="text-xs font-semibold text-[var(--muted)]">{lastRefresh.toLocaleTimeString()}</div>
              </div>
            )}
            <motion.button
              whileHover={{ scale: 1.05 }}
              whileTap={{ scale: 0.95 }}
              onClick={loadAll}
              disabled={loading}
              className="flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs font-bold transition-all disabled:opacity-50"
              style={{ background: "rgba(34,197,94,0.15)", border: "1px solid rgba(34,197,94,0.3)", color: "#22C55E" }}
            >
              <RefreshCw size={14} className={loading ? "animate-spin" : ""} />
              {loading ? "Refreshing..." : "Refresh All"}
            </motion.button>
          </div>
        </div>

        {/* Quick Status Pills */}
        <div className="mt-4 flex flex-wrap gap-2">
          <StatusPill ok={isHealthy} label={isHealthy ? "Backend Healthy" : "Backend Degraded"} pulse />
          <StatusPill ok={health?.openai_key === "configured"} label={health?.openai_key === "configured" ? "OpenAI Connected" : "OpenAI Missing"} />
          <StatusPill ok={health?.exa_key === "configured" || false} label={health?.exa_key === "configured" ? "Web Search Active" : "Web Search N/A"} />
          <StatusPill ok={!dataStatus?.needs_reingest} label={dataStatus?.needs_reingest ? "Needs Reingest" : "Corpus Loaded"} />
          {health?.demo_mode && <StatusPill ok={true} label="Demo Mode" />}
        </div>
      </motion.div>

      {/* ═══════════════════════════════════════════════════════
          SERVICE GRID
         ═══════════════════════════════════════════════════════ */}
      <motion.div custom={1} variants={cardVariant} initial="hidden" animate="visible">
        <div className="mb-3 flex items-center gap-2">
          <Activity size={16} className="text-[#22C55E]" />
          <h3 className="text-sm font-bold text-[var(--text)]">Service Status</h3>
        </div>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          <ServiceRow icon={<Server size={14} />} name="Backend API" status={health?.status || "unknown"} detail={`Status: ${health?.status || "checking..."}`} color="#22C55E" />
          <ServiceRow icon={<Cpu size={14} />} name="Answer Model" status={health?.answer_model ? "configured" : "missing"} detail={health?.answer_model || "Not configured"} color="#3B82F6" />
          <ServiceRow icon={<Shield size={14} />} name="Verify Model" status={health?.verify_model ? "configured" : "missing"} detail={health?.verify_model || "Not configured"} color="#8B5CF6" />
          <ServiceRow icon={<Globe2 size={14} />} name="Web Search" status={health?.exa_key || "missing"} detail={health?.web_search_provider || "No provider"} color="#06B6D4" />
          <ServiceRow icon={<Lock size={14} />} name="OpenAI Key" status={health?.openai_key || "missing"} detail={health?.openai_key === "configured" ? "API key configured" : "Key not found"} color="#F59E0B" />
          <ServiceRow icon={<Database size={14} />} name="Vector Store" status={!dataStatus?.needs_reingest ? "healthy" : "degraded"} detail={`${dataStatus?.embeddings?.toLocaleString() || "—"} embeddings`} color="#EC4899" />
        </div>
      </motion.div>

      {/* ═══════════════════════════════════════════════════════
          KNOWLEDGE BASE STATS
         ═══════════════════════════════════════════════════════ */}
      <motion.div custom={2} variants={cardVariant} initial="hidden" animate="visible">
        <div className="mb-3 flex items-center gap-2">
          <Database size={16} className="text-[var(--accent)]" />
          <h3 className="text-sm font-bold text-[var(--text)]">Knowledge Base</h3>
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatCard icon={<FileText size={18} />} label="Sources" value={dataStatus?.sources?.toLocaleString() ?? "—"} sub="Curated documents" color="var(--blue)" trend="stable" />
          <StatCard icon={<BookOpen size={18} />} label="Chunks" value={dataStatus?.chunks?.toLocaleString() ?? "—"} sub="Parent + child segments" color="var(--cyan)" trend="stable" />
          <StatCard icon={<Globe2 size={18} />} label="Embeddings" value={dataStatus?.embeddings?.toLocaleString() ?? "—"} sub="Vector index entries" color="var(--accent)" trend="up" />
          <StatCard icon={<Scale size={18} />} label="Objectives" value={dataStatus?.objectives?.toLocaleString() ?? "—"} sub="Policy objectives extracted" color="var(--orange)" trend="stable" />
        </div>

        {/* Additional Knowledge Metrics */}
        <div className="mt-3 grid grid-cols-3 gap-3 sm:grid-cols-6">
          <StatCard icon={<Globe2 size={14} />} label="Countries" value={countries.length} color="#3B82F6" />
          <StatCard icon={<Scale size={14} />} label="Instruments" value={instruments.length} color="#8B5CF6" />
          <StatCard icon={<MessageSquare size={14} />} label="Feedback" value={feedback?.total ?? 0} color="#6366F1" />
          <StatCard icon={<Star size={14} />} label="Avg Rating" value={feedback?.avg_rating?.toFixed(1) ?? "—"} color="#F59E0B" />
          <StatCard icon={<HardDrive size={14} />} label="Relationships" value={health?.relationships?.toLocaleString() ?? "—"} color="#EC4899" />
          <StatCard icon={<Layers size={14} />} label="Curated" value={health?.curated_chunks?.toLocaleString() ?? "—"} color="#14B8A6" />
        </div>
      </motion.div>

      {/* ═══════════════════════════════════════════════════════
          COVERAGE: COUNTRIES
         ═══════════════════════════════════════════════════════ */}
      <CollapsibleSection title="Countries Covered" icon={<Globe2 size={14} />} color="#3B82F6" badge={countries.length} defaultOpen>
        <div className="pt-3 flex flex-wrap gap-2">
          {countries.length > 0 ? (
            countries.map((c) => (
              <motion.span key={c} whileHover={{ scale: 1.05 }} className="rounded-lg px-3 py-1.5 text-xs font-semibold transition-all cursor-default" style={{ background: "rgba(59,130,246,0.1)", border: "1px solid rgba(59,130,246,0.25)", color: "#93C5FD" }}>
                {c}
              </motion.span>
            ))
          ) : (
            <span className="text-xs text-[var(--dim)]">Loading...</span>
          )}
        </div>
      </CollapsibleSection>

      {/* ═══════════════════════════════════════════════════════
          COVERAGE: LEGAL INSTRUMENTS
         ═══════════════════════════════════════════════════════ */}
      <CollapsibleSection title="Legal Instruments" icon={<Scale size={14} />} color="#8B5CF6" badge={instruments.length}>
        <div className="pt-3 flex flex-wrap gap-2 max-h-48 overflow-y-auto">
          {instruments.length > 0 ? (
            instruments.map((inst) => (
              <motion.span key={inst} whileHover={{ scale: 1.03 }} className="rounded-lg px-3 py-1.5 text-xs font-medium transition-all cursor-default" style={{ background: "rgba(139,92,246,0.1)", border: "1px solid rgba(139,92,246,0.2)", color: "#C4B5FD" }}>
                {inst}
              </motion.span>
            ))
          ) : (
            <span className="text-xs text-[var(--dim)]">Loading...</span>
          )}
        </div>
      </CollapsibleSection>

      {/* ═══════════════════════════════════════════════════════
          USER FEEDBACK (ENHANCED)
         ═══════════════════════════════════════════════════════ */}
      <CollapsibleSection title="User Feedback" icon={<MessageSquare size={14} />} color="#6366F1" badge={feedback?.total ?? 0} defaultOpen>
        <div className="pt-3">
          {feedback && feedback.total > 0 ? (
            <div className="space-y-4">
              {/* Summary row */}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl p-3" style={{ background: "rgba(99,102,241,0.08)", border: "1px solid rgba(99,102,241,0.2)" }}>
                  <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Total Ratings</p>
                  <p className="text-2xl font-extrabold text-[var(--text)]">{feedback.total}</p>
                </div>
                <div className="rounded-xl p-3" style={{ background: "rgba(245,158,11,0.08)", border: "1px solid rgba(245,158,11,0.2)" }}>
                  <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Avg Rating</p>
                  <div className="flex items-center gap-2">
                    <p className="text-2xl font-extrabold text-[#F59E0B]">{feedback.avg_rating.toFixed(1)}</p>
                    <div className="flex gap-0.5">
                      {[1, 2, 3, 4, 5].map((s) => (
                        <Star key={s} size={12} style={{ color: s <= Math.round(feedback.avg_rating) ? "#F59E0B" : "rgba(255,255,255,0.1)" }} fill={s <= Math.round(feedback.avg_rating) ? "#F59E0B" : "transparent"} />
                      ))}
                    </div>
                  </div>
                </div>
                {Object.entries(feedback.by_endpoint).map(([ep, stats]) => {
                  const epColor = ep === "scenario" ? "#22C55E" : ep === "parse" ? "#3B82F6" : "#8B5CF6";
                  return (
                    <div key={ep} className="rounded-xl p-3" style={{ background: `${epColor}08`, border: `1px solid ${epColor}20` }}>
                      <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)] capitalize">{ep}</p>
                      <div className="flex items-center gap-2">
                        <p className="text-2xl font-extrabold" style={{ color: epColor }}>{stats.avg_rating.toFixed(1)}</p>
                        <span className="text-xs text-[var(--dim)]">{stats.count} reviews</span>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Rating distribution bar */}
              <div className="rounded-xl p-3" style={{ background: "rgba(255,255,255,0.02)", border: "1px solid rgba(255,255,255,0.05)" }}>
                <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2">Rating Quality</p>
                <div className="h-3 overflow-hidden rounded-full bg-white/5">
                  <motion.div initial={{ width: 0 }} animate={{ width: `${Math.min(feedback.avg_rating / 5 * 100, 100)}%` }} transition={{ duration: 1 }} className="h-full rounded-full" style={{ background: `linear-gradient(90deg, #EF4444, #F59E0B, #22C55E)` }} />
                </div>
                <div className="mt-1 flex justify-between text-[9px] text-[var(--dim)]">
                  <span>Poor</span><span>Average</span><span>Excellent</span>
                </div>
              </div>
            </div>
          ) : (
            <div className="text-center py-6">
              <MessageSquare size={24} className="mx-auto mb-2 text-[var(--dim)]" />
              <p className="text-xs text-[var(--dim)]">No feedback collected yet</p>
              <p className="text-[10px] text-[var(--dim)] mt-1">Users can submit ratings from the Legal Brief tab</p>
            </div>
          )}
        </div>
      </CollapsibleSection>

      {/* ── Source Intelligence ─────────────────────────────── */}
      <SourceIntelligencePanel />

      {/* ── Treaty & Authority Browser ────────────────────────── */}
      <TreatyBrowser />

      {/* ═══════════════════════════════════════════════════════
          INGESTION HISTORY
         ═══════════════════════════════════════════════════════ */}
      {dataStatus?.ingestion_meta && Object.keys(dataStatus.ingestion_meta).length > 0 && (
        <CollapsibleSection title="Ingestion History" icon={<Clock size={14} />} color="#06B6D4" badge={Object.keys(dataStatus.ingestion_meta).length}>
          <div className="pt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
            {Object.entries(dataStatus.ingestion_meta).map(([key, value]) => (
              <div key={key} className="flex items-center justify-between rounded-xl p-3 transition-all hover:bg-white/[0.02]" style={{ background: "rgba(6,182,212,0.04)", border: "1px solid rgba(6,182,212,0.12)" }}>
                <span className="text-xs font-semibold text-[var(--muted)] capitalize">{key.replace(/_/g, " ")}</span>
                <span className="font-mono text-xs font-bold text-[#06B6D4]">{value}</span>
              </div>
            ))}
          </div>
        </CollapsibleSection>
      )}

      {/* ═══════════════════════════════════════════════════════
          RECOMMENDATIONS
         ═══════════════════════════════════════════════════════ */}
      {dataStatus?.recommendations && dataStatus.recommendations.length > 0 && (
        <CollapsibleSection title="System Recommendations" icon={<AlertTriangle size={14} />} color="#F59E0B" badge={dataStatus.recommendations.length} defaultOpen>
          <div className="pt-3 space-y-2">
            {dataStatus.recommendations.map((rec, i) => (
              <motion.div key={i} initial={{ opacity: 0, x: -10 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: i * 0.05 }}
                className="flex items-start gap-3 rounded-xl p-3" style={{ background: "rgba(245,158,11,0.06)", border: "1px solid rgba(245,158,11,0.15)" }}>
                <div className="flex h-6 w-6 items-center justify-center rounded-lg flex-shrink-0" style={{ background: "rgba(245,158,11,0.15)" }}>
                  <span className="text-[10px] font-bold text-[#F59E0B]">{i + 1}</span>
                </div>
                <p className="text-xs leading-relaxed text-[var(--muted)]">{rec}</p>
              </motion.div>
            ))}
          </div>
        </CollapsibleSection>
      )}

      {/* ═══════════════════════════════════════════════════════
          SYSTEM INFO FOOTER
         ═══════════════════════════════════════════════════════ */}
      <motion.div custom={7} variants={cardVariant} initial="hidden" animate="visible"
        className="rounded-xl p-4" style={{ background: isLight ? "#FFFFFF" : "rgba(12,14,20,0.6)", border: isLight ? "1.5px solid rgba(0,0,0,0.08)" : "1px solid rgba(255,255,255,0.04)", boxShadow: isLight ? "0 1px 4px rgba(0,0,0,0.04)" : undefined }}>
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div className="flex items-center gap-3">
            <Terminal size={12} className="text-[var(--dim)]" />
            <span className="text-[11px] text-[var(--dim)]">Arctic Policy Intelligence Engine</span>
          </div>
          <div className="flex items-center gap-4 text-[10px] text-[var(--dim)]">
            {health?.answer_model && <span>Model: <span className="font-mono text-[var(--muted)]">{health.answer_model}</span></span>}
            {health?.web_search_provider && <span>Search: <span className="font-mono text-[var(--muted)]">{health.web_search_provider}</span></span>}
            <span>Status: <span className="font-bold" style={{ color: healthColor }}>{isHealthy ? "Operational" : "Degraded"}</span></span>
          </div>
        </div>
      </motion.div>
    </PageStagger>
  );
}
