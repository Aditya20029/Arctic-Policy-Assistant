"use client";

import { useState, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useTheme } from "next-themes";
import type { ScenarioResult, EvidenceAssertionSummary, ClaimGroundingSummary } from "@/lib/api";
import ReportCard from "./ReportCard";
import { CiteLinked, CiteBadge, safeTruncate } from "./CitationUtils";

export default function EvidenceChainPanel({ data, citeTitleMap, citeUrlMap, citeNumberMap = {} }: { data: ScenarioResult; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string>; citeNumberMap?: Record<string, number> }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const findings = data.structured_findings || [];

  const assertionMap = useMemo(() => {
    const m: Record<string, EvidenceAssertionSummary> = {};
    (data.evidence_assertions || []).forEach((a) => { m[a.assertion_id] = a; });
    return m;
  }, [data.evidence_assertions]);

  const groundingMap = useMemo(() => {
    const m: Record<string, ClaimGroundingSummary[]> = {};
    (data.claim_groundings || []).forEach((g) => { (m[g.claim_id] = m[g.claim_id] || []).push(g); });
    return m;
  }, [data.claim_groundings]);

  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const toggle = (id: string) => setExpandedIds((prev) => { const n = new Set(prev); if (n.has(id)) { n.delete(id); } else { n.add(id); } return n; });

  if (findings.length === 0) return null;

  const labelColors: Record<string, { bg: string; text: string }> = {
    LAW: { bg: "var(--blue)", text: "var(--blue)" },
    POLICY: { bg: "var(--yellow)", text: "var(--yellow)" },
    FACT: { bg: "var(--green)", text: "var(--green)" },
    INFERENCE: { bg: "var(--accent)", text: "var(--accent)" },
    GAP: { bg: "var(--red)", text: "var(--red)" },
  };

  return (
    <ReportCard title={`EVIDENCE CHAIN (${findings.length} findings)`} idx={12.5} accentBorder="var(--cyan)" citeTitleMap={citeTitleMap}>
      <div className="space-y-2">
        {findings.map((sf, i) => {
          const lc = labelColors[sf.draft_label] || labelColors.INFERENCE;
          const expanded = expandedIds.has(sf.claim_id);
          const linkedAssertions = (sf.evidence_ids || []).map((id) => assertionMap[id]).filter(Boolean);
          const linkedGroundings = groundingMap[sf.claim_id] || [];

          return (
            <div key={sf.claim_id} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] overflow-hidden">
              {/* Finding header */}
              <button aria-expanded={expanded} onClick={() => toggle(sf.claim_id)} className="flex w-full items-center gap-2 px-3 py-2.5 text-left hover:bg-[var(--surface)] transition-colors">
                <span className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full text-[13px] font-bold text-white" style={{ background: lc.bg }}>{i + 1}</span>
                <span className="inline-block rounded px-1.5 py-0.5 text-[8px] font-bold" style={{ background: `color-mix(in srgb, ${lc.bg} 15%, transparent)`, color: lc.text }}>{sf.draft_label}</span>
                <span className="flex-1 text-xs text-[var(--text)] leading-relaxed"><CiteLinked text={sf.claim_text} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} /></span>
                <span className="text-[11px] text-[var(--dim)]">{linkedAssertions.length} assertions</span>
                {expanded ? <ChevronDown size={12} className="text-[var(--dim)]" /> : <ChevronRight size={12} className="text-[var(--dim)]" />}
              </button>

              {/* Expanded detail */}
              <AnimatePresence>
                {expanded && (
                  <motion.div initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="overflow-hidden">
                    <div className="border-t border-[var(--border-color)] px-3 py-2.5 space-y-2">
                      {/* Metadata */}
                      <div className="flex flex-wrap gap-2 text-[11px]">
                        <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">Type: {sf.claim_type}</span>
                        <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">Support: {sf.support_type}</span>
                        <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">Authority: {sf.authority_requirement}</span>
                      </div>

                      {/* Linked assertions */}
                      {linkedAssertions.length > 0 && (
                        <div>
                          <p className="mb-1 text-[11px] font-bold uppercase tracking-wider text-[var(--dim)]">Evidence Assertions</p>
                          <div className="space-y-1.5">
                            {linkedAssertions.map((ea) => {
                              const confColor = ea.confidence >= 0.75 ? "var(--green)" : ea.confidence >= 0.5 ? "var(--yellow)" : "var(--red)";
                              return (
                                <div key={ea.assertion_id} className="rounded border border-[var(--border-color)]/50 bg-[var(--surface)] px-2.5 py-2">
                                  <div className="flex items-center gap-2 mb-1">
                                    <span className="font-mono text-[11px] font-bold text-[var(--accent)]">{ea.assertion_id}</span>
                                    <span className="rounded px-1 py-0.5 text-[8px] font-bold" style={{ background: `color-mix(in srgb, ${confColor} 15%, transparent)`, color: confColor }}>
                                      {Math.round(ea.confidence * 100)}%
                                    </span>
                                    <span className="text-[8px] text-[var(--dim)]">{ea.assertion_mode} | {ea.support_type} | Tier {ea.best_authority_sub_tier}</span>
                                    <span className="ml-auto text-[8px] text-[var(--dim)]">{ea.topic_cluster}</span>
                                  </div>
                                  <p className="text-[13px] leading-relaxed text-[var(--muted)]">{ea.assertion_text}</p>
                                  {ea.eligible_labels && (
                                    <div className="mt-1 flex gap-1">
                                      {ea.eligible_labels.map((l) => (
                                        <span key={l} className="rounded px-1 py-0.5 text-[7px] font-bold" style={{ background: `color-mix(in srgb, ${(labelColors[l] || labelColors.INFERENCE).bg} 10%, transparent)`, color: (labelColors[l] || labelColors.INFERENCE).text }}>{l}</span>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      )}

                      {/* Groundings */}
                      {linkedGroundings.length > 0 && (
                        <div>
                          <p className="mb-1 text-[11px] font-bold uppercase tracking-wider text-[var(--dim)]">Source Groundings</p>
                          <div className="space-y-1">
                            {linkedGroundings.map((g, gi) => (
                              <div key={gi} className="flex items-start gap-2 rounded bg-[var(--surface)] px-2 py-1.5">
                                <CiteBadge sourceId={g.source_id} title={citeTitleMap[g.source_id]} url={citeUrlMap[g.source_id]} />
                                <div className="min-w-0 flex-1">
                                  {g.span_text && (
                                    <p className="text-[13px] italic leading-relaxed text-[var(--dim)]">&quot;{safeTruncate(g.span_text, 200)}&quot;</p>
                                  )}
                                  <div className="mt-0.5 flex gap-2 text-[8px] text-[var(--dim)]">
                                    <span>{g.support_type}</span>
                                    <span>Conf: {Math.round(g.confidence * 100)}%</span>
                                    <span className="font-mono">{g.chunk_id}</span>
                                  </div>
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* No evidence message for GAP findings */}
                      {linkedAssertions.length === 0 && linkedGroundings.length === 0 && (
                        <p className="text-[13px] italic text-[var(--yellow)]">No supporting evidence found -- this is an identified gap in available intelligence.</p>
                      )}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          );
        })}
      </div>
    </ReportCard>
  );
}

export function DiagnosticsGrid({ data }: { data: ScenarioResult }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const diag = data.diagnostics;
  const lawValidation = data.law_pack_validation || diag?.law_pack_validation;
  const supportMap = data.support_map;
  const items = [
    { label: "Countries", value: (diag?.countries || []).join(", ") },
    { label: "Objectives", value: String(diag?.objectives_retrieved ?? "--") },
    { label: "Evidence Chunks", value: String(diag?.evidence_chunks ?? "--") },
    { label: "Assessments", value: `${diag?.assessments_relevant ?? "--"}/${diag?.assessments_total ?? "--"}` },
    { label: "Violations", value: String(diag?.violations_count ?? 0) },
    { label: "Conflicts", value: String(diag?.conflicts_count ?? 0) },
    { label: "Composition", value: diag?.composition_mode ?? "--" },
    {
      label: "LAW Support",
      value:
        lawValidation && typeof lawValidation.law_pack_coverage === "number"
          ? `${Math.round(lawValidation.law_pack_coverage * 100)}%`
          : "--",
    },
    {
      label: "Support Links",
      value: String(
        (supportMap?.bluf_supports?.length || 0) + (supportMap?.finding_supports?.length || 0)
      ),
    },
    { label: "Risk", value: `${diag?.risk_level ?? "--"} (${((diag?.risk_score ?? 0) * 100).toFixed(0)}%)` },
    { label: "Total Time", value: `${diag?.total_ms ?? "--"}ms` },
  ];

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-5">
      {items.map((item) => (
        <div key={item.label} className="relative overflow-hidden rounded-xl">
          <div className="absolute inset-0 rounded-xl opacity-20" style={{ padding: "1px", background: "linear-gradient(135deg, #6366F140, transparent 50%, #6366F120)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-2.5 backdrop-blur-xl" style={{ background: lt ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: lt ? "0 1px 4px rgba(0,0,0,0.06)" : undefined }}>
            <p className="text-[11px] font-bold uppercase tracking-[0.1em] text-[var(--dim)]">{item.label}</p>
            <p className="mt-0.5 font-mono text-xs font-bold text-[var(--text)]">{item.value}</p>
          </div>
        </div>
      ))}
    </div>
  );
}
