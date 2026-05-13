"use client";

import { useMemo, useState, useCallback } from "react";
import { motion } from "framer-motion";
import { FileText, FileDown } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { downloadDocx } from "@/lib/api";
import type { ScenarioResult } from "@/lib/api";
import ReportCard, { cardVariant, CopyFullBriefButton } from "@/components/report/ReportCard";
import { stripEaIds, FormattedSummary, CiteLinked, CiteBadge } from "@/components/report/CitationUtils";
import { SourcesSection } from "@/components/report/ReportSections";
import { DownloadReceiptButton, PrintReportButton, FeedbackButton } from "@/components/report/ReportActions";

function DownloadDocxButton({ data }: { data: ScenarioResult }) {
  const [loading, setLoading] = useState(false);

  const handleDownload = useCallback(async () => {
    setLoading(true);
    try {
      const blob = await downloadDocx(data);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `arctic_legal_brief_${new Date().toISOString().slice(0, 16).replace(/[:-]/g, "")}.docx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.error("DOCX export failed:", err);
    } finally {
      setLoading(false);
    }
  }, [data]);

  return (
    <button
      onClick={handleDownload}
      disabled={loading}
      className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text)] hover:bg-[var(--surface2)] transition-colors disabled:opacity-50"
    >
      <FileDown size={14} className={loading ? "animate-pulse" : ""} />
      {loading ? "Generating..." : "Download DOCX"}
    </button>
  );
}

export default function ReportTab() {
  const { scenarioData } = useAppStore();

  const data = scenarioData;

  const { citeTitleMap, citeUrlMap, citeNumberMap } = useMemo(() => {
    const titleMap: Record<string, string> = {};
    const urlMap: Record<string, string> = {};
    const numberMap: Record<string, number> = {};
    (data?.citation_details || []).forEach((c, idx) => {
      titleMap[c.source_id] = c.title || "";
      if (c.url) urlMap[c.source_id] = c.url;
      numberMap[c.source_id] = idx + 1;
    });
    return { citeTitleMap: titleMap, citeUrlMap: urlMap, citeNumberMap: numberMap };
  }, [data?.citation_details]);

  const reportDate = useMemo(() => {
    const ts = data?.run_manifest?.timestamp;
    const d = ts ? new Date(ts) : new Date();
    return d.toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric" });
  }, [data?.run_manifest?.timestamp]);

  if (!data) {
    return (
      <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6 }} className="flex flex-col items-center justify-center py-28 text-center">
        <motion.div initial={{ scale: 0.8, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
          className="mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] shadow-xl shadow-[var(--accent)]/20">
          <FileText size={28} className="text-white" />
        </motion.div>
        <motion.h2 initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }}
          className="text-xl font-extrabold tracking-tight"
          style={{ background: "linear-gradient(135deg, var(--text) 0%, var(--accent) 50%, #8B5CF6 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>
          JAG Legal Brief
        </motion.h2>
        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="mt-2 text-sm text-[var(--muted)] max-w-md">
          Run a scenario analysis to generate a comprehensive legal brief with risk assessments, treaty obligations, and recommended courses of action.
        </motion.p>
      </motion.div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      {/* Print-only branded header */}
      <div className="print-header">
        <h1>ARCTIC POLICY INTELLIGENCE ENGINE</h1>
        <p>JAG Decision Support Brief &mdash; {reportDate}</p>
        <p>{(data.diagnostics?.countries || []).join(", ")} &bull; {(data.assessments || []).length} Obligations Evaluated</p>
        {data.run_manifest?.run_id && <p style={{ fontSize: 9, color: "#9ca3af" }}>Run ID: {data.run_manifest.run_id}</p>}
      </div>

      {/* Banner */}
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-[var(--accent)] via-[#7C3AED] to-[#8B5CF6] p-6 text-white shadow-xl shadow-[var(--accent)]/15">
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-2">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/10 backdrop-blur-sm">
              <FileText size={20} />
            </div>
            <div>
              <h2 className="text-sm font-bold tracking-widest uppercase">JAG Decision Support Brief</h2>
              <p className="text-xs font-medium opacity-80">Arctic Legal Intelligence System</p>
            </div>
          </div>
          <p className="mt-1 text-[10px] opacity-60">
            {reportDate} • {(data.diagnostics?.countries || []).length} Nations Assessed • {(data.assessments || []).length} Obligations Evaluated
          </p>
          <CopyFullBriefButton data={data} />
        </div>
        <div className="absolute -right-8 -top-8 h-40 w-40 rounded-full bg-white/5" />
        <div className="absolute -bottom-6 -right-6 h-24 w-24 rounded-full bg-white/5" />
        <div className="absolute top-0 left-0 right-0 h-px bg-gradient-to-r from-transparent via-white/20 to-transparent" />
      </motion.div>

      {/* 1. BOTTOM LINE */}
      {data.bluf && (
        <ReportCard title="BOTTOM LINE" idx={0.8} accentBorder="var(--accent)" copyKey="bluf" data={data} citeTitleMap={citeTitleMap}
          headerExtra={data.risk?.overall ? <span className={`risk-badge ${data.risk.overall}`}>{data.risk.overall === "GO" || data.risk.overall === "CONDITIONAL GO" ? data.risk.overall : data.risk.overall}</span> : undefined}>
          <p className="text-sm leading-[1.8] text-[var(--text)] font-medium"><CiteLinked text={stripEaIds(data.bluf)} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} /></p>
        </ReportCard>
      )}

      {/* 2. ANALYSIS */}
      {data.executive_summary && (
        <ReportCard title="ANALYSIS" idx={1} copyKey="executive_summary" data={data} citeTitleMap={citeTitleMap}>
          <FormattedSummary text={data.executive_summary} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
        </ReportCard>
      )}

      {/* 2.5 CONTESTED LEGAL POSITIONS — surfaces only when the scenario
          involves genuinely contested interpretations (Art. 234, baselines,
          EEZ vs high-seas, FONOPs, domestic-vs-international tension, etc.). */}
      {(data.contested_positions || []).length > 0 && (
        <ReportCard title="CONTESTED LEGAL POSITIONS" idx={1.5} accentBorder="var(--orange, #F59E0B)" citeTitleMap={citeTitleMap}>
          <div className="space-y-5">
            {(data.contested_positions || []).map((cp, i) => (
              <div key={i} className="rounded-lg border border-amber-500/20 bg-amber-500/[0.03] p-4">
                <div className="mb-3">
                  <p className="text-[10px] font-bold uppercase tracking-wider text-amber-400/80 mb-1">Contested Issue {i + 1}</p>
                  <p className="text-[13px] font-semibold leading-snug text-[var(--text)]">{stripEaIds(cp.issue)}</p>
                </div>

                {(cp.actor_positions || []).length > 0 && (
                  <div className="space-y-3">
                    {cp.actor_positions.map((ap, j) => (
                      <div key={j} className="border-l-2 border-amber-500/40 py-1.5 pl-3">
                        <p className="text-[12px] font-bold text-[var(--text)]">{ap.actor}</p>
                        <p className="mt-1 text-[12px] leading-[1.7] text-[var(--text)]">
                          <CiteLinked text={stripEaIds(ap.position)} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
                        </p>
                        {(ap.legal_basis || []).length > 0 && (
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {ap.legal_basis.map((lb, k) => (
                              <span key={k} className="rounded bg-[var(--surface2)] px-2 py-0.5 text-[10px] font-medium text-[var(--text)]">{lb}</span>
                            ))}
                          </div>
                        )}
                        {ap.weakness && (
                          <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--dim)] italic">
                            <span className="not-italic font-semibold text-amber-400/80">Weakness: </span>
                            {stripEaIds(ap.weakness)}
                          </p>
                        )}
                        {(ap.evidence_ids || []).length > 0 && (
                          <div className="mt-1.5 flex flex-wrap items-center gap-1">
                            <span className="text-[9px] font-semibold uppercase tracking-wider text-[var(--dim)]">Sources:</span>
                            {ap.evidence_ids.map((sid, k) => (
                              <CiteBadge
                                key={`${sid}-${k}`}
                                sourceId={sid}
                                title={citeTitleMap[sid]}
                                url={citeUrlMap[sid]}
                                displayNumber={citeNumberMap[sid]}
                              />
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {(cp.decision_triggers || []).length > 0 && (
                  <div className="mt-3 border-t border-amber-500/15 pt-3">
                    <p className="text-[10px] font-bold uppercase tracking-wider text-amber-400/70 mb-1.5">Decision-Changing Facts</p>
                    <ul className="space-y-1">
                      {cp.decision_triggers.map((t, k) => (
                        <li key={k} className="flex items-start gap-2 text-[12px] leading-relaxed text-[var(--text)]">
                          <span className="text-amber-400/60 mt-0.5">•</span>
                          <span>{stripEaIds(t)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {cp.operational_effect && (
                  <div className="mt-3 border-t border-amber-500/15 pt-3">
                    <p className="text-[10px] font-bold uppercase tracking-wider text-amber-400/70 mb-1">Operational Effect</p>
                    <p className="text-[12px] leading-[1.7] text-[var(--text)]">{stripEaIds(cp.operational_effect)}</p>
                  </div>
                )}
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* 3. OPTIONS */}
      {(data.recommended_actions || []).length > 0 && (
        <ReportCard title="OPTIONS" idx={2} citeTitleMap={citeTitleMap}>
          <div className="space-y-4">
            {(data.recommended_actions || []).map((coa, i) => (
              <div key={i} className="border-l-2 py-2.5 pl-4" style={{ borderColor: coa.risk_level === "low" ? "var(--green)" : coa.risk_level === "high" ? "var(--red)" : "var(--yellow)" }}>
                <div className="flex items-center gap-2.5 mb-1.5">
                  <span className="text-sm font-bold text-[var(--text)]">Option {i + 1}</span>
                  {typeof coa === "object" && coa.risk_level && (
                    <span className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold ${coa.risk_level === "low" ? "bg-emerald-500/10 text-emerald-400" : coa.risk_level === "high" ? "bg-red-500/10 text-red-400" : "bg-amber-500/10 text-amber-400"}`}>{coa.risk_level} risk</span>
                  )}
                </div>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">
                  <CiteLinked text={stripEaIds(typeof coa === "string" ? coa : coa.action || "")} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
                </p>
                {typeof coa === "object" && coa.trigger && (
                  <p className="mt-1.5 text-[11px] leading-relaxed text-amber-400/80 font-medium">⟶ {stripEaIds(coa.trigger)}</p>
                )}
                {typeof coa === "object" && (coa.benefit || coa.downside || coa.escalation_risk) && (
                  <div className="mt-2 grid gap-1">
                    {coa.benefit && <p className="text-[11px] leading-relaxed text-emerald-400/70"><span className="font-semibold text-emerald-400/90">Benefit:</span> {stripEaIds(coa.benefit)}</p>}
                    {coa.downside && <p className="text-[11px] leading-relaxed text-red-400/70"><span className="font-semibold text-red-400/90">Downside:</span> {stripEaIds(coa.downside)}</p>}
                    {coa.escalation_risk && <p className="text-[11px] leading-relaxed text-amber-400/70"><span className="font-semibold text-amber-400/90">Escalation:</span> {stripEaIds(coa.escalation_risk)}</p>}
                    {coa.switch_trigger && <p className="text-[11px] leading-relaxed text-[var(--dim)] italic">Switch to another COA if: {stripEaIds(coa.switch_trigger)}</p>}
                  </div>
                )}
                {typeof coa === "object" && coa.considerations && !coa.trigger && (
                  <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--dim)] italic">{stripEaIds(coa.considerations)}</p>
                )}
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* 4. UNRESOLVED */}
      {(data.legal_caveats || []).length > 0 && (
        <ReportCard title="UNRESOLVED QUESTIONS" idx={3} accentBorder="var(--yellow)" citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            {(data.legal_caveats || []).map((c, i) => (
              <div key={i} className="border-l-2 border-[var(--yellow)] py-2 pl-4 text-[13px] leading-[1.75] text-[var(--text)]">{stripEaIds(c)}</div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* 5. STRATEGIC IMPLICATIONS */}
      {data.strategic_implications && (data.strategic_implications.posture_impact || data.strategic_implications.escalation_pathway) && (
        <ReportCard title="STRATEGIC IMPLICATIONS" idx={4} accentBorder="var(--purple)" citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            {data.strategic_implications.posture_impact && (
              <div className="border-l-2 border-purple-500/50 py-2 pl-4">
                <p className="text-[10px] font-bold uppercase tracking-wider text-purple-400/70 mb-1">US Posture Impact</p>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">{data.strategic_implications.posture_impact}</p>
              </div>
            )}
            {data.strategic_implications.escalation_pathway && (
              <div className="border-l-2 border-red-500/50 py-2 pl-4">
                <p className="text-[10px] font-bold uppercase tracking-wider text-red-400/70 mb-1">Escalation Pathway</p>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">{data.strategic_implications.escalation_pathway}</p>
              </div>
            )}
            {data.strategic_implications.precedent_effect && (
              <div className="border-l-2 border-amber-500/50 py-2 pl-4">
                <p className="text-[10px] font-bold uppercase tracking-wider text-amber-400/70 mb-1">Precedent Effect</p>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">{data.strategic_implications.precedent_effect}</p>
              </div>
            )}
            {data.strategic_implications.alliance_impact && (
              <div className="border-l-2 border-blue-500/50 py-2 pl-4">
                <p className="text-[10px] font-bold uppercase tracking-wider text-blue-400/70 mb-1">Alliance Impact</p>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">{data.strategic_implications.alliance_impact}</p>
              </div>
            )}
          </div>
        </ReportCard>
      )}

      {/* 6. DECISION URGENCY & SECOND-ORDER EFFECTS */}
      {(data.decision_urgency?.timeline || (data.second_order_effects || []).length > 0) && (
        <ReportCard title="DECISION CONTEXT" idx={5} citeTitleMap={citeTitleMap}>
          <div className="space-y-4">
            {data.decision_urgency && (
              <div className="rounded-lg border border-[var(--border-color)] p-4">
                <div className="flex items-center gap-3 mb-2">
                  <span className={`rounded-full px-3 py-1 text-[10px] font-bold ${
                    data.decision_urgency.timeline === "immediate" ? "bg-red-500/20 text-red-400" :
                    data.decision_urgency.timeline === "24-48 hours" ? "bg-amber-500/20 text-amber-400" :
                    "bg-emerald-500/20 text-emerald-400"
                  }`}>{data.decision_urgency.timeline?.toUpperCase()}</span>
                  <span className="text-[12px] text-[var(--dim)]">{data.decision_urgency.reason}</span>
                </div>
                {data.decision_urgency.agencies && data.decision_urgency.agencies.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    <span className="text-[10px] text-[var(--dim)] mr-1">Agencies:</span>
                    {data.decision_urgency.agencies.map((a, i) => (
                      <span key={i} className="rounded bg-[var(--surface2)] px-2 py-0.5 text-[10px] font-medium text-[var(--text)]">{a}</span>
                    ))}
                  </div>
                )}
              </div>
            )}
            {(data.second_order_effects || []).length > 0 && (
              <div>
                <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)] mb-2">Second-Order Effects</p>
                <div className="space-y-2">
                  {(data.second_order_effects || []).map((e, i) => (
                    <div key={i} className="flex items-start gap-2 text-[12px] leading-relaxed text-[var(--text)]">
                      <span className="text-[var(--dim)] mt-0.5">→</span>
                      <span>{e}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </ReportCard>
      )}

      {/* 7. HISTORICAL PRECEDENT */}
      {data.historical_precedent && data.historical_precedent.precedent && (
        <ReportCard title="HISTORICAL PRECEDENT" idx={6} citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            <div className="border-l-2 border-[var(--text)]/20 py-2 pl-4">
              <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)] mb-1">What Happened</p>
              <p className="text-[13px] leading-[1.75] text-[var(--text)]">{data.historical_precedent.precedent}</p>
            </div>
            {data.historical_precedent.outcome && (
              <div className="border-l-2 border-emerald-500/40 py-2 pl-4">
                <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-400/70 mb-1">How It Was Resolved</p>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">{data.historical_precedent.outcome}</p>
              </div>
            )}
            {data.historical_precedent.relevance && (
              <p className="text-[12px] italic leading-relaxed text-[var(--dim)] pl-4">{data.historical_precedent.relevance}</p>
            )}
          </div>
        </ReportCard>
      )}

      {/* 8. TALKING POINTS */}
      {(data.talking_points || []).length > 0 && (
        <ReportCard title="KEY MESSAGES" idx={7} accentBorder="var(--blue)" citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {(data.talking_points || []).map((tp, i) => (
              <div key={i} className="flex items-start gap-3 py-1.5">
                <span className="flex-shrink-0 flex items-center justify-center w-5 h-5 rounded-full bg-blue-500/15 text-[10px] font-bold text-blue-400">{i + 1}</span>
                <p className="text-[13px] leading-[1.75] text-[var(--text)]">{tp}</p>
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* 9. SOURCES */}
      <SourcesSection data={data} />

      {/* Buttons */}
      <div className="flex flex-wrap items-center gap-2" data-print-hide>
        {data.run_manifest && <DownloadReceiptButton data={data} />}
        <PrintReportButton />
        <DownloadDocxButton data={data} />
        <FeedbackButton data={data} />
      </div>

    </div>
  );
}

