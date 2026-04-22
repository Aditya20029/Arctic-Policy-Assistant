"use client";

import { motion, AnimatePresence } from "framer-motion";
import { X, GitCompare, ArrowUp, ArrowDown, Minus, AlertTriangle, ShieldCheck } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";
import { riskHex, verdictLabel } from "@/lib/utils";
import { useFocusTrap } from "@/lib/useFocusTrap";

function DiffBadge({ a, b, label, higher = "worse" }: { a: number; b: number; label: string; higher?: "worse" | "better" }) {
  const diff = b - a;
  if (Math.abs(diff) < 0.001) return <span className="text-[var(--dim)]"><Minus size={10} className="inline" /> {label}: no change</span>;
  const improved = higher === "worse" ? diff < 0 : diff > 0;
  return (
    <span className={improved ? "text-[var(--green)]" : "text-[var(--red)]"}>
      {improved ? <ArrowDown size={10} className="inline" /> : <ArrowUp size={10} className="inline" />}{" "}
      {label}: {diff > 0 ? "+" : ""}{typeof a === "number" && a < 1 && b < 1 ? (diff * 100).toFixed(1) + "%" : diff.toFixed(0)}
    </span>
  );
}

function MetricRow({ label, valA, valB }: { label: string; valA: React.ReactNode; valB: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[1fr_1fr_1fr] items-center gap-2 border-b border-[var(--border-color)]/30 py-1.5 text-[13px]">
      <span className="font-semibold text-[var(--muted)]">{label}</span>
      <span className="text-center text-[var(--text)]">{valA}</span>
      <span className="text-center text-[var(--text)]">{valB}</span>
    </div>
  );
}

function ScorePill({ score }: { score: number }) {
  return (
    <span className="rounded-full px-2 py-0.5 text-[13px] font-bold" style={{ background: `${riskHex(score)}20`, color: riskHex(score) }}>
      {(score * 100).toFixed(0)}%
    </span>
  );
}

export default function ComparisonDrawer() {
  const { compareOpen, setCompareOpen, compareData } = useAppStore(
    useShallow((s) => ({ compareOpen: s.compareOpen, setCompareOpen: s.setCompareOpen, compareData: s.compareData }))
  );

  const [dataA, dataB] = compareData;
  const trapRef = useFocusTrap(compareOpen);

  return (
    <AnimatePresence>
      {compareOpen && dataA && dataB && (
        <>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-[60] bg-black/50 backdrop-blur-sm"
            onClick={() => setCompareOpen(false)}
          />
          <motion.div
            ref={trapRef}
            initial={{ y: "100%" }}
            animate={{ y: 0 }}
            exit={{ y: "100%" }}
            transition={{ type: "spring", stiffness: 280, damping: 30 }}
            role="dialog"
            aria-modal="true"
            aria-label="Scenario comparison"
            onKeyDown={(e) => { if (e.key === "Escape") setCompareOpen(false); }}
            className="fixed inset-x-0 bottom-0 z-[60] flex max-h-[85vh] flex-col rounded-t-2xl border-t border-[var(--border-color)] bg-[var(--surface)] shadow-2xl"
          >
            {/* Header */}
            <div className="flex items-center justify-between border-b border-[var(--border-color)] px-6 py-4">
              <div className="flex items-center gap-2">
                <GitCompare size={16} className="text-[var(--accent)]" />
                <h2 className="text-sm font-bold text-[var(--text)]">Scenario Comparison</h2>
              </div>
              <button onClick={() => setCompareOpen(false)} aria-label="Close comparison" className="rounded-lg p-1 hover:bg-[var(--surface2)]">
                <X size={16} className="text-[var(--muted)]" />
              </button>
            </div>

            {/* Content */}
            <div className="flex-1 overflow-y-auto px-6 py-4">
              {/* Scenario headers */}
              <div className="mb-4 grid grid-cols-[1fr_1fr_1fr] gap-2">
                <div />
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                  <p className="text-[11px] font-bold text-[var(--accent)]">SCENARIO A</p>
                  <p className="mt-0.5 line-clamp-2 text-[13px] text-[var(--text)]">{dataA.scenario_summary || "Analysis A"}</p>
                  <p className="mt-0.5 text-[8px] text-[var(--dim)]">{(dataA.diagnostics?.countries || []).join(", ")}</p>
                </div>
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                  <p className="text-[11px] font-bold text-[var(--accent)]">SCENARIO B</p>
                  <p className="mt-0.5 line-clamp-2 text-[13px] text-[var(--text)]">{dataB.scenario_summary || "Analysis B"}</p>
                  <p className="mt-0.5 text-[8px] text-[var(--dim)]">{(dataB.diagnostics?.countries || []).join(", ")}</p>
                </div>
              </div>

              {/* Risk comparison */}
              <h3 className="mb-2 text-[13px] font-bold tracking-wider text-[var(--muted)]">RISK ASSESSMENT</h3>
              <div className="mb-4 rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                <MetricRow
                  label="Overall Risk"
                  valA={<ScorePill score={dataA.risk?.overall_score || 0} />}
                  valB={<ScorePill score={dataB.risk?.overall_score || 0} />}
                />
                <MetricRow
                  label="Risk Level"
                  valA={<span className="font-bold uppercase">{dataA.risk?.overall || "—"}</span>}
                  valB={<span className="font-bold uppercase">{dataB.risk?.overall || "—"}</span>}
                />
                <MetricRow
                  label="Violations"
                  valA={<span className="font-bold text-[var(--red)]">{dataA.diagnostics?.violations_count ?? 0}</span>}
                  valB={<span className="font-bold text-[var(--red)]">{dataB.diagnostics?.violations_count ?? 0}</span>}
                />
                <MetricRow
                  label="Assessments"
                  valA={<span>{(dataA.assessments || []).length}</span>}
                  valB={<span>{(dataB.assessments || []).length}</span>}
                />

                {/* Delta summary */}
                <div className="mt-2 flex flex-wrap gap-3 text-[13px]">
                  <DiffBadge a={dataA.risk?.overall_score || 0} b={dataB.risk?.overall_score || 0} label="Risk" higher="worse" />
                  <DiffBadge a={dataA.diagnostics?.violations_count || 0} b={dataB.diagnostics?.violations_count || 0} label="Violations" higher="worse" />
                </div>
              </div>

              {/* Key findings comparison */}
              <h3 className="mb-2 text-[13px] font-bold tracking-wider text-[var(--muted)]">KEY FINDINGS</h3>
              <div className="mb-4 grid grid-cols-2 gap-3">
                <FindingsList findings={dataA.key_findings || []} label="A" />
                <FindingsList findings={dataB.key_findings || []} label="B" />
              </div>

              {/* Assessment verdict comparison */}
              <h3 className="mb-2 text-[13px] font-bold tracking-wider text-[var(--muted)]">VERDICT DISTRIBUTION</h3>
              <div className="mb-4 grid grid-cols-[1fr_1fr_1fr] gap-2">
                <div />
                <VerdictSummary assessments={dataA.assessments || []} />
                <VerdictSummary assessments={dataB.assessments || []} />
              </div>

              {/* Confidence comparison */}
              {(dataA.confidence_decomposition || dataB.confidence_decomposition) && (
                <>
                  <h3 className="mb-2 text-[13px] font-bold tracking-wider text-[var(--muted)]">CONFIDENCE</h3>
                  <div className="mb-4 rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                    <MetricRow
                      label="Composite"
                      valA={<span className="font-bold">{((dataA.confidence_decomposition?.composite || 0) * 100).toFixed(0)}%</span>}
                      valB={<span className="font-bold">{((dataB.confidence_decomposition?.composite || 0) * 100).toFixed(0)}%</span>}
                    />
                    {["retrieval", "attribution", "temporal", "diversity", "legal_anchor"].map((dim) => (
                      <MetricRow
                        key={dim}
                        label={dim.replace("_", " ")}
                        valA={<span>{(((dataA.confidence_decomposition as unknown as Record<string, unknown>)?.[dim] as number || 0) * 100).toFixed(0)}%</span>}
                        valB={<span>{(((dataB.confidence_decomposition as unknown as Record<string, unknown>)?.[dim] as number || 0) * 100).toFixed(0)}%</span>}
                      />
                    ))}
                  </div>
                </>
              )}
            </div>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}

function FindingsList({ findings, label }: { findings: string[]; label: string }) {
  return (
    <div className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-2">
      <p className="mb-1 text-[8px] font-bold text-[var(--accent)]">SCENARIO {label} ({findings.length})</p>
      {findings.length === 0 ? (
        <p className="text-[11px] text-[var(--dim)]">No findings</p>
      ) : (
        <div className="space-y-1">
          {findings.slice(0, 8).map((f, i) => (
            <p key={i} className="text-[11px] leading-relaxed text-[var(--text)]">
              <span className="mr-1 font-bold text-[var(--accent)]">{i + 1}.</span>
              {f.substring(0, 150)}{f.length > 150 ? "..." : ""}
            </p>
          ))}
          {findings.length > 8 && <p className="text-[8px] text-[var(--dim)]">+{findings.length - 8} more</p>}
        </div>
      )}
    </div>
  );
}

function VerdictSummary({ assessments }: { assessments: { verdict: string }[] }) {
  const counts: Record<string, number> = {};
  assessments.forEach((a) => { counts[a.verdict] = (counts[a.verdict] || 0) + 1; });

  return (
    <div className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-2">
      {Object.entries(counts).map(([v, c]) => (
        <div key={v} className="flex items-center justify-between py-0.5">
          <span className={`text-[11px] font-bold ${v === "SATISFIED" ? "text-[var(--green)]" : v === "CONFLICT" ? "text-[var(--red)]" : "text-[var(--dim)]"}`}>
            {v === "SATISFIED" && <ShieldCheck size={9} className="mr-0.5 inline" />}
            {v === "CONFLICT" && <AlertTriangle size={9} className="mr-0.5 inline" />}
            {verdictLabel(v)}
          </span>
          <span className="text-[13px] font-bold text-[var(--text)]">{c}</span>
        </div>
      ))}
      <div className="mt-1 border-t border-[var(--border-color)]/30 pt-1">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-bold text-[var(--muted)]">Total</span>
          <span className="text-[13px] font-bold text-[var(--text)]">{assessments.length}</span>
        </div>
      </div>
    </div>
  );
}
