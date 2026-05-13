"use client";

import { motion } from "framer-motion";
import type { ScenarioResult } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

export default function QualityIndicators({ data, idx }: { data: ScenarioResult; idx: number }) {
  const diag = data.diagnostics;
  if (!diag) return null;

  const evidenceCount = diag.evidence_chunks ?? 0;
  const sourcesCount = (data.citation_details || []).length;
  const curatedCount = (data.citation_details || []).filter((c) => c.tier === "curated").length;
  const verifyOk = diag.verify_ok;
  const auditSummary = diag.audit_summary;
  const recencyScore = diag.recency_score;
  const stalenessWarnings = diag.staleness_warnings_count ?? 0;
  const totalMs = diag.total_ms ?? 0;

  const signals: { label: string; value: string; color: string }[] = [];

  // Evidence depth
  if (evidenceCount >= 15) signals.push({ label: "Evidence", value: `${evidenceCount} chunks`, color: "var(--green)" });
  else if (evidenceCount >= 5) signals.push({ label: "Evidence", value: `${evidenceCount} chunks`, color: "var(--yellow)" });
  else signals.push({ label: "Evidence", value: `${evidenceCount} chunks`, color: "var(--red)" });

  // Source diversity
  if (sourcesCount >= 4) signals.push({ label: "Sources", value: `${curatedCount}C + ${sourcesCount - curatedCount}W`, color: "var(--green)" });
  else if (sourcesCount >= 2) signals.push({ label: "Sources", value: `${curatedCount}C + ${sourcesCount - curatedCount}W`, color: "var(--yellow)" });
  else signals.push({ label: "Sources", value: `${sourcesCount} total`, color: "var(--red)" });

  // Verification
  if (verifyOk === true) signals.push({ label: "Verified", value: "PASS", color: "var(--green)" });
  else if (verifyOk === false) signals.push({ label: "Verified", value: "FLAGGED", color: "var(--red)" });

  // Claim audit
  if (auditSummary) signals.push({ label: "Audit", value: auditSummary, color: auditSummary.startsWith("0/") ? "var(--red)" : "var(--green)" });

  // Recency
  if (recencyScore !== undefined && recencyScore !== null) {
    const pct = Math.round(recencyScore * 100);
    if (recencyScore >= 0.7) signals.push({ label: "Recency", value: `${pct}%`, color: "var(--green)" });
    else if (recencyScore >= 0.4) signals.push({ label: "Recency", value: `${pct}%`, color: "var(--yellow)" });
    else signals.push({ label: "Recency", value: `${pct}%`, color: "var(--red)" });
  }

  // Staleness warnings
  if (stalenessWarnings > 0) signals.push({ label: "Stale", value: `${stalenessWarnings} warnings`, color: "var(--yellow)" });

  // ── Stage 1/2 defense signals ───────────────────────────────────────
  // Phantom citations: the enum-constrained schema + structured citation_map
  // + regex backstop should all agree on zero. Non-zero means the fallback
  // layer actually found something to flag — investigate.
  const phantoms = diag.phantom_citations ?? [];
  if (phantoms.length > 0) {
    signals.push({
      label: "Phantom IDs",
      value: `${phantoms.length}`,
      color: "var(--red)",
    });
  }

  // Composer parse failure: model output couldn't be parsed (truncation or
  // malformed JSON). Layer 1/2 may have fired or fallback schema was in use.
  if (diag.composer_parse_error || diag.answer_parse_error) {
    const reason =
      diag.composer_stop_reason || diag.answer_stop_reason || "malformed";
    signals.push({ label: "Parse", value: reason, color: "var(--red)" });
  }

  // Citation map present = structured (authoritative) evidence→claim mapping
  // is live. Absent on V1 classic fallback path — surface as a quiet signal.
  const cmap = data.citation_map;
  const mappedCount = cmap?.all_cited_source_ids?.length ?? 0;
  if (mappedCount > 0) {
    signals.push({
      label: "Map",
      value: `${mappedCount} cited`,
      color: "var(--green)",
    });
  }

  // Composer sanitizer hits: prompt disobedience signal.
  const sstats = diag.composer_sanitize_stats;
  const sanitizeHits =
    (sstats?.dropped ?? 0) + (sstats?.retagged ?? 0) + (sstats?.citation_noise ?? 0);
  if (sanitizeHits > 0) {
    signals.push({
      label: "Sanitizer",
      value: `${sanitizeHits} fixes`,
      color: "var(--yellow)",
    });
  }

  if (signals.length === 0) return null;

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="relative overflow-hidden rounded-2xl">
      <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #06B6D450, transparent 30%, transparent 70%, #06B6D430)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative flex flex-wrap items-center gap-2 px-4 py-3 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
        <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #06B6D440, transparent)" }} />
        <span className="text-[9px] font-bold uppercase tracking-[0.12em] text-[var(--dim)] mr-1">QUALITY</span>
        {signals.map((s, i) => {
          const hex = s.color === "var(--green)" ? "#22C55E" : s.color === "var(--yellow)" ? "#EAB308" : s.color === "var(--red)" ? "#EF4444" : "#6366F1";
          return (
            <span key={i} className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[10px] font-semibold"
              style={{ background: `${hex}12`, color: hex, border: `1px solid ${hex}18` }}>
              <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: hex, boxShadow: `0 0 4px ${hex}50` }} />
              {s.label}: {s.value}
            </span>
          );
        })}
        <span className="ml-auto text-[9px] text-[var(--dim)]">{totalMs > 0 ? `${(totalMs / 1000).toFixed(1)}s` : ""}</span>
      </div>
    </motion.div>
  );
}
