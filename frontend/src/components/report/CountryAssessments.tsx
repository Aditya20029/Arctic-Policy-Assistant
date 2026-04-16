"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, ChevronRight } from "lucide-react";
import { verdictLabel } from "@/lib/utils";
import type { Assessment } from "@/lib/api";
import { cardVariant } from "./ReportCard";
import { CiteBadge, safeTruncate } from "./CitationUtils";

export default function CountryAssessments({ assessments, citeTitleMap, citeUrlMap, citeNumberMap = {}, filterActive, totalCount }: { assessments: Assessment[]; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string>; citeNumberMap?: Record<string, number>; filterActive?: boolean; totalCount?: number }) {
  const byCountry: Record<string, Assessment[]> = {};
  assessments.forEach((a) => { (byCountry[a.country] = byCountry[a.country] || []).push(a); });

  return (
    <>{filterActive && <p className="text-[10px] text-[var(--muted)] px-1">Showing {assessments.length} of {totalCount ?? assessments.length} assessments</p>}
      {Object.entries(byCountry).map(([country, items], idx) => {
        const satisfied = items.filter((a) => a.verdict === "SATISFIED").length;
        const conflicts = items.filter((a) => a.verdict === "CONFLICT").length;

        return (
          <CountrySection key={country} country={country} items={items} satisfied={satisfied} conflicts={conflicts} idx={7 + idx} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
        );
      })}
    </>
  );
}

function CountrySection({ country, items, satisfied, conflicts, idx, citeTitleMap, citeUrlMap, citeNumberMap = {} }: {
  country: string; items: Assessment[]; satisfied: number; conflicts: number; idx: number; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string>; citeNumberMap?: Record<string, number>;
}) {
  const [expanded, setExpanded] = useState(false);

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible" className="glass-card overflow-hidden">
      <button aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-[var(--surface2)] transition-colors">
        {expanded ? <ChevronDown size={14} className="text-[var(--dim)]" /> : <ChevronRight size={14} className="text-[var(--dim)]" />}
        <h3 className="flex-1 text-xs font-bold tracking-wider text-[var(--muted)]">
          LEGAL ASSESSMENT: {country}
        </h3>
        <span className="text-[10px] text-[var(--muted)]">{satisfied} compliant, {conflicts} violations, {items.length} total</span>
      </button>

      <AnimatePresence>
        {expanded && (
          <motion.div initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="overflow-hidden">
            <div className="overflow-x-auto px-4 pb-4">
              <table className="w-full text-[11px]">
                <thead>
                  <tr className="border-b border-[var(--border-color)]">
                    <th className="p-2 text-left font-bold text-[var(--muted)]">Agency</th>
                    <th className="p-2 text-left font-bold text-[var(--muted)]">Legal Obligation</th>
                    <th className="p-2 text-left font-bold text-[var(--muted)]">Assessment</th>
                    <th className="p-2 text-left font-bold text-[var(--muted)]">Confidence</th>
                    <th className="p-2 text-left font-bold text-[var(--muted)]">Reasoning</th>
                    <th className="p-2 text-left font-bold text-[var(--muted)]">Evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((a, i) => (
                    <tr key={`${a.country}-${a.agency}-${a.objective_text ?? ""}-${i}`} className="border-b border-[var(--border-color)]/30">
                      <td className="p-2 font-semibold text-[var(--text)]">{a.agency}</td>
                      <td className="max-w-[250px] p-2 text-[var(--muted)]">{safeTruncate(a.objective_text || "", 180)}</td>
                      <td className="p-2"><span className={`verdict-tag ${a.verdict}`}>{verdictLabel(a.verdict)}</span></td>
                      <td className="p-2"><ConfidenceBar value={a.confidence} assessment={a} /></td>
                      <td className="max-w-[240px] p-2"><ReasoningCell reasoning={a.reasoning} /></td>
                      <td className="max-w-[200px] p-2">
                        {a.evidence_quote ? (
                          <div className="rounded bg-[var(--surface2)] px-2 py-1 text-[10px] italic text-[var(--dim)]">
                            &quot;{safeTruncate(a.evidence_quote, 200)}&quot;
                          </div>
                        ) : <span className="text-[var(--dim)]">--</span>}
                        {a.citations && a.citations.length > 0 && (
                          <div className="mt-1 flex flex-wrap gap-1">
                            {a.citations.map((c, ci) => <CiteBadge key={`${a.country}-${a.agency}-${c}-${ci}`} sourceId={c} title={citeTitleMap[c]} url={citeUrlMap[c]} evidenceQuote={a.evidence_quote} displayNumber={citeNumberMap[c]} />)}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}

function ConfidenceBar({ value, assessment }: { value: number; assessment?: Assessment }) {
  const drivers = assessment?.confidence_drivers;
  const label = drivers?.label || (value >= 0.8 ? "High" : value >= 0.55 ? "Medium" : "Low");
  const dotColor = label === "High" ? "#22C55E" : label === "Medium" ? "#EAB308" : "#EF4444";
  const cssColor = label === "High" ? "var(--green)" : label === "Medium" ? "var(--yellow)" : "var(--red)";
  const [showTip, setShowTip] = useState(false);

  return (
    <div className="relative">
      <button
        className="flex items-center gap-1.5 cursor-default"
        onMouseEnter={() => setShowTip(true)}
        onMouseLeave={() => setShowTip(false)}
      >
        <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: dotColor, boxShadow: `0 0 4px ${dotColor}40` }} />
        <span className="text-[10px] font-bold" style={{ color: cssColor }}>{label}</span>
      </button>
      {showTip && drivers && (
        <div className="absolute bottom-full left-0 z-50 mb-1 w-56 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] p-2.5 shadow-lg">
          <div className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-[var(--dim)]">Confidence Drivers</div>
          <div className="space-y-1 text-[10px]">
            <div className="flex items-center justify-between">
              <span className="text-[var(--dim)]">Authority (Tier 1/2)</span>
              <span className={`font-bold ${drivers.authority ? "text-[var(--green)]" : "text-[var(--red)]"}`}>{drivers.authority ? "Yes" : "No"}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-[var(--dim)]">Corroboration</span>
              <span className={`font-bold ${drivers.agreement === "High" ? "text-[var(--green)]" : drivers.agreement === "Medium" ? "text-[var(--yellow)]" : "text-[var(--red)]"}`}>{drivers.agreement}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-[var(--dim)]">Freshness</span>
              <span className={`font-bold ${drivers.freshness === "Fresh" ? "text-[var(--green)]" : drivers.freshness === "Aging" ? "text-[var(--yellow)]" : "text-[var(--red)]"}`}>{drivers.freshness}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-[var(--dim)]">Evidence Coverage</span>
              <span className={`font-bold ${drivers.coverage ? "text-[var(--green)]" : "text-[var(--red)]"}`}>{drivers.coverage ? "Yes" : "No"}</span>
            </div>
          </div>
          <div className="mt-1.5 border-t border-[var(--border-color)] pt-1.5 text-[8px] text-[var(--dim)]">
            Confidence reflects source authority, corroboration, and recency -- it is not a linear probability.
          </div>
        </div>
      )}
    </div>
  );
}

function ReasoningCell({ reasoning }: { reasoning?: string }) {
  if (!reasoning) return <span className="text-[var(--dim)]">--</span>;
  let badge = null;
  let text = reasoning;
  if (text.startsWith("[LAW]")) {
    badge = <span className="mr-1 inline-block rounded bg-[var(--blue)]/15 px-1.5 py-0.5 text-[8px] font-bold text-[var(--blue)]">LAW</span>;
    text = text.substring(5).trim();
  } else if (text.startsWith("[POLICY]")) {
    badge = <span className="mr-1 inline-block rounded bg-[var(--yellow)]/15 px-1.5 py-0.5 text-[8px] font-bold text-[var(--yellow)]">POLICY</span>;
    text = text.substring(8).trim();
  }
  return <div className="text-[10px] leading-relaxed text-[var(--text)]">{badge}{text}</div>;
}
