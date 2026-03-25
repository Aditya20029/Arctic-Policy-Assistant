"use client";

import { useState, useEffect, useCallback } from "react";
import { motion } from "framer-motion";
import {
  Database, FileText, MessageSquare, Star,
  CheckCircle2, AlertTriangle, RefreshCw, BookOpen,
  Globe2, Scale, Server, Clock,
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

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({
    opacity: 1,
    y: 0,
    transition: { delay: i * 0.06, duration: 0.35 },
  }),
};

/* ── Stat Card ─────────────────────────────────────────────── */

function StatCard({
  icon,
  label,
  value,
  sub,
  color = "var(--accent)",
}: {
  icon: React.ReactNode;
  label: string;
  value: string | number;
  sub?: string;
  color?: string;
}) {
  const hex = color.startsWith("#") ? color : color === "var(--blue)" ? "#3B82F6" : color === "var(--cyan)" ? "#06B6D4" : color === "var(--accent)" ? "#6366F1" : color === "var(--orange)" ? "#F59E0B" : "#6366F1";
  return (
    <div className="group/sc relative overflow-hidden rounded-2xl transition-all duration-300 hover:-translate-y-1">
      <div className="absolute inset-0 rounded-2xl opacity-40 group-hover/sc:opacity-80 transition-opacity duration-500" style={{ padding: "1px", background: `linear-gradient(135deg, ${hex}50, transparent 40%, transparent 60%, ${hex}30)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative flex items-start gap-3 p-4 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${hex}40, transparent)` }} />
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl" style={{ background: `linear-gradient(135deg, ${hex}25, ${hex}08)`, boxShadow: `0 0 12px ${hex}12` }}>
          <span style={{ color: hex }}>{icon}</span>
        </div>
        <div className="min-w-0">
          <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--dim)]">{label}</p>
          <p className="text-xl font-extrabold" style={{ color: hex, textShadow: `0 0 20px ${hex}25` }}>{value}</p>
          {sub && <p className="mt-0.5 text-[10px] text-[var(--dim)]">{sub}</p>}
        </div>
      </div>
      <div className="absolute -top-6 -right-6 h-16 w-16 rounded-full opacity-0 group-hover/sc:opacity-[0.06] transition-opacity duration-500 blur-xl" style={{ background: hex }} />
    </div>
  );
}

/* ── Status Pill ───────────────────────────────────────────── */

function StatusPill({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium"
      style={{
        background: ok
          ? "color-mix(in srgb, var(--green) 15%, transparent)"
          : "color-mix(in srgb, var(--red) 15%, transparent)",
        color: ok ? "var(--green)" : "var(--red)",
      }}
    >
      {ok ? <CheckCircle2 size={12} /> : <AlertTriangle size={12} />}
      {label}
    </span>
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
        console.warn("SystemHealthTab fetch errors:", errors);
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

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* ── Header ──────────────────────────────────────────── */}
      <motion.div
        custom={0}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        className="flex items-center justify-between"
      >
        <div className="flex items-center gap-3">
          <motion.div
            initial={{ scale: 0.8, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ type: "spring", stiffness: 200 }}
            className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-[#22C55E] via-[var(--accent)] to-[#8B5CF6] shadow-lg shadow-[#22C55E]/15"
          >
            <Server size={20} className="text-white" />
          </motion.div>
          <div>
            <h2 className="text-lg font-extrabold tracking-tight" style={{ background: "linear-gradient(135deg, var(--text) 0%, #22C55E 60%, var(--accent) 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>System Health</h2>
            <p className="text-xs text-[var(--muted)]">
              Corpus status, model configuration, and operational metrics
            </p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          {lastRefresh && (
            <span className="text-[10px] text-[var(--dim)]">
              Updated {lastRefresh.toLocaleTimeString()}
            </span>
          )}
          <motion.button
            whileHover={{ scale: 1.03 }}
            whileTap={{ scale: 0.97 }}
            onClick={loadAll}
            disabled={loading}
            className="flex items-center gap-1.5 rounded-xl border border-[var(--border-color)] bg-[var(--surface)]/80 backdrop-blur-sm px-4 py-2 text-xs font-semibold text-[var(--muted)] transition-all hover:border-[var(--accent)]/50 hover:text-[var(--accent)] disabled:opacity-50"
          >
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
            Refresh
          </motion.button>
        </div>
      </motion.div>

      {/* ── Service Status ──────────────────────────────────── */}
      <motion.div
        custom={1}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        className="relative overflow-hidden rounded-2xl"
      >
        <div className="absolute inset-0 rounded-2xl opacity-40" style={{ padding: "1px", background: "linear-gradient(135deg, #22C55E50, transparent 30%, transparent 70%, #22C55E30)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
        <div className="relative p-5 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: "linear-gradient(90deg, transparent, #22C55E40, transparent)" }} />
        <div className="mb-4 flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl" style={{ background: "linear-gradient(135deg, #22C55E25, #22C55E08)", boxShadow: "0 0 12px #22C55E12" }}>
            <Server size={14} className="text-[#22C55E]" />
          </div>
          <h3 className="text-sm font-bold text-[var(--text)]">Service Status</h3>
        </div>
        <div className="flex flex-wrap gap-2">
          <StatusPill ok={isHealthy} label={isHealthy ? "Backend Healthy" : "Backend Degraded"} />
          <StatusPill
            ok={health?.openai_key === "configured"}
            label={health?.openai_key === "configured" ? "OpenAI Key OK" : "OpenAI Key Missing"}
          />
          <StatusPill
            ok={health?.exa_key === "configured" || false}
            label={
              health?.exa_key === "configured"
                ? "Web Search OK (Exa)"
                : "Web Search N/A"
            }
          />
          <StatusPill
            ok={!dataStatus?.needs_reingest}
            label={dataStatus?.needs_reingest ? "Needs Reingest" : "Corpus Loaded"}
          />
          {health?.demo_mode && <StatusPill ok={true} label="Demo Mode" />}
        </div>

        {/* Model info */}
        {health && (
          <div className="mt-4 grid grid-cols-2 gap-x-6 gap-y-1 text-xs sm:grid-cols-3">
            {health.answer_model && (
              <div>
                <span className="text-[var(--dim)]">Answer: </span>
                <span className="font-mono text-[var(--text)]">{health.answer_model}</span>
              </div>
            )}
            {health.verify_model && (
              <div>
                <span className="text-[var(--dim)]">Verify: </span>
                <span className="font-mono text-[var(--text)]">{health.verify_model}</span>
              </div>
            )}
            {health.web_search_provider && (
              <div>
                <span className="text-[var(--dim)]">Search: </span>
                <span className="font-mono text-[var(--text)]">{health.web_search_provider}</span>
              </div>
            )}
          </div>
        )}
        </div>
      </motion.div>

      {/* ── Corpus Overview Grid ────────────────────────────── */}
      <motion.div
        custom={2}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
      >
        <div className="mb-3 flex items-center gap-2">
          <Database size={16} className="text-[var(--accent)]" />
          <h3 className="text-sm font-semibold text-[var(--text)]">Knowledge Base</h3>
        </div>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatCard
            icon={<FileText size={18} />}
            label="Sources"
            value={dataStatus?.sources?.toLocaleString() ?? "—"}
            sub="Curated documents"
            color="var(--blue)"
          />
          <StatCard
            icon={<BookOpen size={18} />}
            label="Chunks"
            value={dataStatus?.chunks?.toLocaleString() ?? "—"}
            sub="Parent + child segments"
            color="var(--cyan)"
          />
          <StatCard
            icon={<Globe2 size={18} />}
            label="Embeddings"
            value={dataStatus?.embeddings?.toLocaleString() ?? "—"}
            sub="Vector index entries"
            color="var(--accent)"
          />
          <StatCard
            icon={<Scale size={18} />}
            label="Objectives"
            value={dataStatus?.objectives?.toLocaleString() ?? "—"}
            sub="Policy objectives extracted"
            color="var(--orange)"
          />
        </div>
      </motion.div>

      {/* ── Coverage: Countries + Instruments ───────────────── */}
      <motion.div
        custom={3}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        className="grid gap-4 sm:grid-cols-2"
      >
        {/* Countries */}
        <div className="relative overflow-hidden rounded-2xl">
          <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #3B82F650, transparent 30%, transparent 70%, #3B82F630)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-4 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
          <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #3B82F640, transparent)" }} />
          <p className="mb-2 text-xs font-bold text-[var(--muted)]">
            Countries Covered ({countries.length})
          </p>
          <div className="flex flex-wrap gap-1.5">
            {countries.length > 0 ? (
              countries.map((c) => (
                <span
                  key={c}
                  className="rounded-md border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-0.5 text-xs font-medium text-[var(--text)]"
                >
                  {c}
                </span>
              ))
            ) : (
              <span className="text-xs text-[var(--dim)]">Loading...</span>
            )}
          </div>
          </div>
        </div>

        {/* Instruments */}
        <div className="relative overflow-hidden rounded-2xl">
          <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #8B5CF650, transparent 30%, transparent 70%, #8B5CF630)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-4 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
          <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #8B5CF640, transparent)" }} />
          <p className="mb-2 text-xs font-bold text-[var(--muted)]">
            Legal Instruments ({instruments.length})
          </p>
          <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">
            {instruments.length > 0 ? (
              instruments.map((inst) => (
                <span
                  key={inst}
                  className="rounded-md border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-0.5 text-xs font-medium text-[var(--text)]"
                >
                  {inst}
                </span>
              ))
            ) : (
              <span className="text-xs text-[var(--dim)]">Loading...</span>
            )}
          </div>
          </div>
        </div>
      </motion.div>

      {/* ── Feedback Summary ────────────────────────────────── */}
      <motion.div
        custom={4}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        className="relative overflow-hidden rounded-2xl"
      >
        <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #6366F150, transparent 30%, transparent 70%, #6366F130)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
        <div className="relative p-5 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
        <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #6366F140, transparent)" }} />
        <div className="mb-4 flex items-center gap-2">
          <div className="flex h-8 w-8 items-center justify-center rounded-xl" style={{ background: "linear-gradient(135deg, #6366F125, #6366F108)", boxShadow: "0 0 12px #6366F112" }}>
            <MessageSquare size={14} className="text-[#6366F1]" />
          </div>
          <h3 className="text-sm font-bold text-[var(--text)]">User Feedback</h3>
        </div>

        {feedback && feedback.total > 0 ? (
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <div>
              <p className="text-xs text-[var(--muted)]">Total Ratings</p>
              <p className="text-2xl font-bold text-[var(--text)]">{feedback.total}</p>
            </div>
            <div>
              <p className="text-xs text-[var(--muted)]">Average Rating</p>
              <div className="flex items-center gap-1">
                <p className="text-2xl font-bold text-[var(--text)]">{feedback.avg_rating.toFixed(1)}</p>
                <Star size={16} className="text-[var(--yellow)]" fill="var(--yellow)" />
              </div>
            </div>
            {Object.entries(feedback.by_endpoint).map(([ep, stats]) => (
              <div key={ep}>
                <p className="text-xs text-[var(--muted)] capitalize">{ep} Avg</p>
                <div className="flex items-center gap-1">
                  <p className="text-2xl font-bold text-[var(--text)]">{stats.avg_rating.toFixed(1)}</p>
                  <span className="text-xs text-[var(--dim)]">({stats.count})</span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs text-[var(--dim)]">
            No feedback collected yet. Users can submit ratings from the Legal Brief tab.
          </p>
        )}
        </div>
      </motion.div>

      {/* ── Source Intelligence ─────────────────────────────── */}
      <SourceIntelligencePanel />

      {/* ── Treaty & Authority Browser ────────────────────────── */}
      <TreatyBrowser />

      {/* ── Ingestion Metadata ──────────────────────────────── */}
      {dataStatus?.ingestion_meta && Object.keys(dataStatus.ingestion_meta).length > 0 && (
        <motion.div
          custom={5}
          variants={cardVariant}
          initial="hidden"
          animate="visible"
          className="relative overflow-hidden rounded-2xl"
        >
          <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #06B6D450, transparent 30%, transparent 70%, #06B6D430)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-5 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
          <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #06B6D440, transparent)" }} />
          <div className="mb-3 flex items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl" style={{ background: "linear-gradient(135deg, #06B6D425, #06B6D408)", boxShadow: "0 0 12px #06B6D412" }}>
              <Clock size={14} className="text-[#06B6D4]" />
            </div>
            <h3 className="text-sm font-bold text-[var(--text)]">Ingestion History</h3>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {Object.entries(dataStatus.ingestion_meta).map(([key, value]) => (
              <div key={key} className="flex items-center justify-between rounded-lg bg-[var(--surface2)] px-3 py-2">
                <span className="text-xs font-medium text-[var(--muted)]">{key.replace(/_/g, " ")}</span>
                <span className="font-mono text-xs text-[var(--text)]">{value}</span>
              </div>
            ))}
          </div>
          </div>
        </motion.div>
      )}

      {/* ── Recommendations ─────────────────────────────────── */}
      {dataStatus?.recommendations && dataStatus.recommendations.length > 0 && (
        <motion.div
          custom={6}
          variants={cardVariant}
          initial="hidden"
          animate="visible"
          className="relative overflow-hidden rounded-2xl"
        >
          <div className="absolute inset-0 rounded-2xl opacity-40" style={{ padding: "1px", background: "linear-gradient(135deg, #F59E0B50, transparent 30%, transparent 70%, #F59E0B30)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-4 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
          <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: "linear-gradient(90deg, transparent, #F59E0B50, transparent)" }} />
          <div className="mb-2 flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg" style={{ background: "linear-gradient(135deg, #F59E0B25, #F59E0B08)" }}>
              <AlertTriangle size={13} className="text-[#F59E0B]" />
            </div>
            <p className="text-xs font-bold text-[#F59E0B]">Recommendations</p>
          </div>
          <ul className="space-y-1">
            {dataStatus.recommendations.map((rec, i) => (
              <li key={i} className="text-xs text-[var(--muted)]">
                <code className="rounded bg-[var(--surface2)] px-1.5 py-0.5 font-mono text-[10px]">{rec}</code>
              </li>
            ))}
          </ul>
          </div>
        </motion.div>
      )}

      {/* ── Footer ──────────────────────────────────────────── */}
      <motion.div custom={7} variants={cardVariant} initial="hidden" animate="visible">
        <p className="text-center text-[10px] text-[var(--dim)]">
          Arctic Policy Intelligence Engine &middot; System Health Dashboard
        </p>
      </motion.div>
    </div>
  );
}
