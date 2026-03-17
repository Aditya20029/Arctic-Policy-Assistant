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
  const curatedCount = (data.citation_details || []).filter((c: any) => c.tier === "curated").length;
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

  if (signals.length === 0) return null;

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-4 py-2.5">
      <span className="text-[9px] font-bold uppercase tracking-widest text-[var(--dim)] mr-1">QUALITY</span>
      {signals.map((s, i) => (
        <span key={i} className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold"
          style={{ background: `color-mix(in srgb, ${s.color} 12%, transparent)`, color: s.color }}>
          <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: s.color }} />
          {s.label}: {s.value}
        </span>
      ))}
      <span className="ml-auto text-[9px] text-[var(--dim)]">{totalMs > 0 ? `${(totalMs / 1000).toFixed(1)}s` : ""}</span>
    </motion.div>
  );
}
