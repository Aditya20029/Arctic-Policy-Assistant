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
  return (
    <div className="flex items-start gap-3 rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-4 shadow-sm">
      <div
        className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg"
        style={{ background: `color-mix(in srgb, ${color} 15%, transparent)` }}
      >
        <span style={{ color }}>{icon}</span>
      </div>
      <div className="min-w-0">
        <p className="text-xs font-medium text-[var(--muted)]">{label}</p>
        <p className="text-xl font-bold text-[var(--text)]">{value}</p>
        {sub && <p className="mt-0.5 text-[10px] text-[var(--dim)]">{sub}</p>}
      </div>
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
      const [h, d, f, c] = await Promise.all([
        checkHealth().catch(() => null),
        // Surface auth errors (401) instead of silently masking them
        fetchDataStatus().catch((e) => {
          if (String(e).includes("401")) console.warn("data-status: 401 — check API key");
          return null;
        }),
        fetchFeedbackSummary().catch((e) => {
          if (String(e).includes("401")) console.warn("feedback: 401 — check API key");
          return null;
        }),
        fetchCorpusSummary().catch((e) => {
          if (String(e).includes("401")) console.warn("corpus: 401 — check API key");
          return null;
        }),
      ]);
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
        <div>
          <h2 className="text-lg font-bold text-[var(--text)]">System Health</h2>
          <p className="text-xs text-[var(--muted)]">
            Corpus status, model configuration, and operational metrics
          </p>
        </div>
        <div className="flex items-center gap-3">
          {lastRefresh && (
            <span className="text-[10px] text-[var(--dim)]">
              Updated {lastRefresh.toLocaleTimeString()}
            </span>
          )}
          <button
            onClick={loadAll}
            disabled={loading}
            className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--muted)] transition-colors hover:border-[var(--accent)] hover:text-[var(--accent)] disabled:opacity-50"
          >
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
            Refresh
          </button>
        </div>
      </motion.div>

      {/* ── Service Status ──────────────────────────────────── */}
      <motion.div
        custom={1}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-5"
      >
        <div className="mb-4 flex items-center gap-2">
          <Server size={16} className="text-[var(--accent)]" />
          <h3 className="text-sm font-semibold text-[var(--text)]">Service Status</h3>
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
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-4">
          <p className="mb-2 text-xs font-semibold text-[var(--muted)]">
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

        {/* Instruments */}
        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-4">
          <p className="mb-2 text-xs font-semibold text-[var(--muted)]">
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
      </motion.div>

      {/* ── Feedback Summary ────────────────────────────────── */}
      <motion.div
        custom={4}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-5"
      >
        <div className="mb-4 flex items-center gap-2">
          <MessageSquare size={16} className="text-[var(--accent)]" />
          <h3 className="text-sm font-semibold text-[var(--text)]">User Feedback</h3>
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
          className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-5"
        >
          <div className="mb-3 flex items-center gap-2">
            <Clock size={16} className="text-[var(--accent)]" />
            <h3 className="text-sm font-semibold text-[var(--text)]">Ingestion History</h3>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {Object.entries(dataStatus.ingestion_meta).map(([key, value]) => (
              <div key={key} className="flex items-center justify-between rounded-lg bg-[var(--surface2)] px-3 py-2">
                <span className="text-xs font-medium text-[var(--muted)]">{key.replace(/_/g, " ")}</span>
                <span className="font-mono text-xs text-[var(--text)]">{value}</span>
              </div>
            ))}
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
          className="rounded-xl border border-[var(--yellow)]/30 bg-[color-mix(in_srgb,var(--yellow)_5%,var(--surface))] p-4"
        >
          <div className="mb-2 flex items-center gap-2">
            <AlertTriangle size={14} className="text-[var(--yellow)]" />
            <p className="text-xs font-semibold text-[var(--yellow)]">Recommendations</p>
          </div>
          <ul className="space-y-1">
            {dataStatus.recommendations.map((rec, i) => (
              <li key={i} className="text-xs text-[var(--muted)]">
                <code className="rounded bg-[var(--surface2)] px-1.5 py-0.5 font-mono text-[10px]">{rec}</code>
              </li>
            ))}
          </ul>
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
