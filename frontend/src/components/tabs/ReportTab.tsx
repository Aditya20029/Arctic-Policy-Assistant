"use client";

import { useState, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { FileText, Copy, Check, AlertTriangle, ChevronDown, ChevronRight, ExternalLink, BookOpen, Download, Printer, ShieldCheck, ShieldAlert, ShieldQuestion, MessageSquare, Star } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { verdictLabel, riskHex, copyToClipboard } from "@/lib/utils";
import { submitFeedback } from "@/lib/api";
import type { ScenarioResult, Assessment, Citation, TrustSummary } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

export default function ReportTab() {
  const { scenarioData } = useAppStore();

  if (!scenarioData) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <FileText size={48} className="mb-4 text-[var(--dim)]" />
        <p className="text-sm font-semibold text-[var(--muted)]">No report generated yet</p>
        <p className="text-xs text-[var(--dim)]">Run a scenario analysis to generate a legal brief</p>
      </div>
    );
  }

  const data = scenarioData;
  const { citeTitleMap, citeUrlMap } = useMemo(() => {
    const titleMap: Record<string, string> = {};
    const urlMap: Record<string, string> = {};
    (data.citation_details || []).forEach((c: any) => {
      titleMap[c.source_id] = c.title || "";
      if (c.url) urlMap[c.source_id] = c.url;
    });
    return { citeTitleMap: titleMap, citeUrlMap: urlMap };
  }, [data.citation_details]);

  const reportDate = new Date().toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric" });

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      {/* Banner */}
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="relative overflow-hidden rounded-xl bg-gradient-to-r from-[var(--accent)] to-[#7a6ac8] p-5 text-white">
        <div className="relative z-10">
          <h2 className="text-sm font-bold tracking-widest uppercase">JAG Decision Support Brief</h2>
          <p className="text-xs font-medium opacity-80">Arctic Legal Intelligence System</p>
          <p className="mt-1 text-[10px] opacity-60">
            {reportDate} • {(data.diagnostics?.countries || []).length} Nations Assessed • {(data.assessments || []).length} Obligations Evaluated
          </p>
          <CopyFullBriefButton data={data} />
        </div>
        <div className="absolute -right-8 -top-8 h-32 w-32 rounded-full bg-white/5" />
        <div className="absolute -bottom-4 -right-4 h-20 w-20 rounded-full bg-white/5" />
      </motion.div>

      {/* Trust Summary + Quality Indicators */}
      <TrustBanner trust={data.trust_summary} idx={0.3} />
      <QualityIndicators data={data} idx={0.5} />

      {/* Run Receipt Download + Feedback */}
      <div className="flex flex-wrap items-center gap-2">
        {data.run_manifest && <DownloadReceiptButton data={data} />}
        <PrintReportButton />
        <FeedbackButton data={data} />
      </div>

      {/* BLUF — Bottom Line Up Front */}
      {data.bluf && (
        <ReportCard title="BOTTOM LINE UP FRONT" idx={0.8} accentBorder="var(--accent)" copyKey="bluf" data={data} citeTitleMap={citeTitleMap}>
          <p className="text-xs leading-relaxed text-[var(--text)] font-medium"><CiteLinked text={data.bluf} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} /></p>
        </ReportCard>
      )}

      {/* Executive Summary */}
      {data.executive_summary && (
        <ReportCard title="EXECUTIVE SUMMARY" idx={1} accentBorder="var(--accent)" copyKey="executive_summary" data={data} citeTitleMap={citeTitleMap}>
          <FormattedSummary text={data.executive_summary} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} />
        </ReportCard>
      )}

      {/* Key Findings */}
      {data.key_findings && data.key_findings.length > 0 && (
        <ReportCard title="KEY LEGAL FINDINGS" idx={2} copyKey="key_findings" data={data} citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {data.key_findings.map((f, i) => (
              <div key={i} className="flex gap-3">
                <span className="mt-0.5 flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-[var(--accent-glow)] text-[10px] font-bold text-[var(--accent)]">{i + 1}</span>
                <span className="text-xs leading-relaxed text-[var(--text)]"><CiteLinked text={f} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} /></span>
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Authorities & Constraints */}
      {(data.authorities_and_constraints || []).length > 0 && (
        <ReportCard title="APPLICABLE AUTHORITIES & CONSTRAINTS" idx={2.3} accentBorder="var(--accent)" citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            {(data.authorities_and_constraints || []).map((auth: any, i: number) => (
              <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-[var(--text)]">{typeof auth === "string" ? auth : auth.authority}</span>
                  {typeof auth === "object" && auth.status && (
                    <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${auth.status === "established" ? "bg-emerald-500/10 text-emerald-400" : auth.status === "contested" ? "bg-amber-500/10 text-amber-400" : "bg-blue-500/10 text-blue-400"}`}>{auth.status}</span>
                  )}
                </div>
                {typeof auth === "object" && auth.applies_because && (
                  <p className="mt-1 text-xs leading-relaxed text-[var(--muted)]"><CiteLinked text={auth.applies_because} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} /></p>
                )}
                {typeof auth === "object" && auth.constraint && (
                  <p className="mt-1 text-xs leading-relaxed text-[var(--text)]"><strong>Constraint:</strong> {auth.constraint}</p>
                )}
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Recommended Actions */}
      {(data.recommended_actions || []).length > 0 && (
        <ReportCard title="RECOMMENDED COURSES OF ACTION" idx={2.6} citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            {(data.recommended_actions || []).map((coa: any, i: number) => (
              <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                <div className="flex items-center gap-2">
                  <span className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-[var(--accent-glow)] text-[10px] font-bold text-[var(--accent)]">{i + 1}</span>
                  {typeof coa === "object" && coa.risk_level && (
                    <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${coa.risk_level === "low" ? "bg-emerald-500/10 text-emerald-400" : coa.risk_level === "high" ? "bg-red-500/10 text-red-400" : "bg-amber-500/10 text-amber-400"}`}>{coa.risk_level} risk</span>
                  )}
                </div>
                <p className="mt-1 text-xs leading-relaxed text-[var(--text)]">
                  <CiteLinked text={typeof coa === "string" ? coa : coa.action || ""} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} />
                </p>
                {typeof coa === "object" && coa.legal_basis && (
                  <p className="mt-1 text-[10px] text-[var(--muted)]"><strong>Legal basis:</strong> <CiteLinked text={coa.legal_basis} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} /></p>
                )}
                {typeof coa === "object" && coa.considerations && (
                  <p className="mt-1 text-[10px] text-[var(--dim)]"><strong>Considerations:</strong> {coa.considerations}</p>
                )}
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Legal Caveats */}
      {(data.legal_caveats || []).length > 0 && (
        <ReportCard title="LEGAL CAVEATS & UNRESOLVED THRESHOLDS" idx={3} accentBorder="var(--yellow)" citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {(data.legal_caveats || []).map((c, i) => (
              <div key={i} className="border-l-2 border-[var(--yellow)] py-1.5 pl-3 text-xs leading-relaxed text-[var(--text)]">{c}</div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Risk Assessment */}
      {data.risk?.overall && (
        <ReportCard title="OPERATIONAL RISK ASSESSMENT" idx={4} copyKey="risk" data={data} citeTitleMap={citeTitleMap}
          headerExtra={<span className={`risk-badge ${data.risk.overall}`}>{data.risk.overall} ({((data.risk.overall_score || 0) * 100).toFixed(0)}%)</span>}>
          {data.risk.calibration_note && <p className="mb-2 text-xs text-[var(--dim)]">{data.risk.calibration_note}</p>}
          <div className="space-y-1.5">
            {(data.risk.dimensions || []).map((d) => (
              <div key={d.name} className="flex items-center gap-2">
                <span className="w-24 flex-shrink-0 truncate text-right text-[11px] font-medium text-[var(--muted)]">{d.name.charAt(0).toUpperCase() + d.name.slice(1)}</span>
                <div className="flex-1 h-2.5 rounded-full bg-[var(--surface2)] overflow-hidden">
                  <div className="h-full rounded-full transition-all duration-700" style={{ width: `${(d.score * 100).toFixed(0)}%`, background: riskHex(d.score) }} />
                </div>
                <span className="w-10 text-right font-mono text-[10px] font-bold" style={{ color: riskHex(d.score) }}>{(d.score * 100).toFixed(0)}%</span>
              </div>
            ))}
          </div>
          <p className="mt-3 text-[9px] tracking-wider text-[var(--dim)]">
            METHODOLOGY: Composite score from {data.diagnostics?.assessments_relevant ?? "—"}/{data.diagnostics?.assessments_total ?? "—"} relevant assessments, {data.diagnostics?.violations_count ?? 0} violations, {data.diagnostics?.conflicts_count ?? 0} inter-state tensions. {(data.risk.dimensions || []).length} dimensions evaluated.
          </p>
        </ReportCard>
      )}

      {/* Decision Matrix */}
      {(data.decision_matrix || []).length > 0 && (
        <ReportCard title="CONDITIONAL DECISION MATRIX" idx={5} accentBorder="var(--accent)" citeTitleMap={citeTitleMap}>
          <div className="overflow-x-auto">
            <table className="w-full text-[11px]">
              <thead>
                <tr className="border-b border-[var(--border-color)]">
                  <th className="p-2 text-left font-bold text-[var(--muted)]">If (Condition)</th>
                  <th className="p-2 text-left font-bold text-[var(--muted)]">Legal Regime</th>
                  <th className="p-2 text-left font-bold text-[var(--muted)]">Action Required</th>
                  <th className="p-2 text-left font-bold text-[var(--red)]">Risk if Violated</th>
                </tr>
              </thead>
              <tbody>
                {(data.decision_matrix || []).map((row, i) => (
                  <tr key={i} className="border-b border-[var(--border-color)]/50">
                    <td className="p-2 font-semibold text-[var(--text)]">{row.condition}</td>
                    <td className="p-2 text-[var(--muted)]">{row.legal_regime}</td>
                    <td className="p-2 text-[var(--muted)]">{row.action_required}</td>
                    <td className="p-2 text-[var(--red)]">{row.risk_if_violated}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </ReportCard>
      )}

      {/* Parsed Actions */}
      {(data.parsed_actions || []).length > 0 && (
        <ReportCard title="OPERATIONAL ACTIONS" idx={6} copyKey="actions" data={data} citeTitleMap={citeTitleMap}>
          <div className="overflow-x-auto">
            <table className="w-full text-[11px]">
              <thead>
                <tr className="border-b border-[var(--border-color)]">
                  <th className="p-2 text-left font-bold text-[var(--muted)]">Actor</th>
                  <th className="p-2 text-left font-bold text-[var(--muted)]">Action</th>
                  <th className="p-2 text-left font-bold text-[var(--muted)]">Domain</th>
                  <th className="p-2 text-left font-bold text-[var(--muted)]">Location</th>
                </tr>
              </thead>
              <tbody>
                {(data.parsed_actions || []).map((a, i) => (
                  <tr key={i} className="border-b border-[var(--border-color)]/50">
                    <td className="p-2 font-semibold text-[var(--text)]">{a.actor}</td>
                    <td className="p-2 text-[var(--muted)]">{a.action}</td>
                    <td className="p-2 text-[var(--muted)]">{a.domain}</td>
                    <td className="p-2 text-[var(--muted)]">{a.location}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </ReportCard>
      )}

      {/* Country Assessments */}
      <CountryAssessments assessments={data.assessments || []} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} />

      {/* Cross-Country Tensions (Evidence-Aware) */}
      {(data.structured_conflicts || []).length > 0 && (
        <ReportCard title={`INTER-STATE LEGAL TENSIONS (${data.structured_conflicts!.length})`} idx={10} accentBorder="var(--red)" copyKey="conflicts" data={data} citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            {data.structured_conflicts!.map((c, i) => {
              const confLabel = c.conflict_confidence_label || "Insufficient";
              const confColor = confLabel === "Confirmed" ? "var(--red)" : confLabel === "Tentative" ? "var(--yellow)" : "var(--blue)";
              const balanceLabel = c.evidence_balance === "symmetric" ? "Balanced evidence" : c.evidence_balance === "asymmetric" ? "Asymmetric evidence" : "Weak evidence";
              return (
                <div key={i} className="rounded-lg border bg-[var(--surface2)] p-3" style={{ borderColor: `color-mix(in srgb, ${confColor} 30%, var(--border-color))` }}>
                  {/* Header row */}
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-bold text-[var(--text)]">{c.country_a} vs {c.country_b}</span>
                    <span className="rounded-full bg-[var(--accent-glow)] px-2 py-0.5 text-[9px] font-bold text-[var(--accent)]">{c.tension_type.replace(/_/g, " ")}</span>
                    <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${c.severity === "high" ? "bg-[var(--red)]/10 text-[var(--red)]" : c.severity === "medium" ? "bg-[var(--yellow)]/10 text-[var(--yellow)]" : "bg-[var(--blue)]/10 text-[var(--blue)]"}`}>{c.severity}</span>
                    {/* Evidence confidence badge */}
                    <span className="ml-auto flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[9px] font-bold" style={{ background: `color-mix(in srgb, ${confColor} 12%, transparent)`, color: confColor }}>
                      <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: confColor }} />
                      {confLabel}
                      {c.conflict_confidence != null && <span className="opacity-60">({Math.round(c.conflict_confidence * 100)}%)</span>}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-[var(--muted)]">{c.description}</p>
                  {/* Evidence explanation */}
                  {c.evidence_explanation && (
                    <p className="mt-1.5 text-[10px] italic leading-relaxed" style={{ color: confColor, opacity: 0.85 }}>
                      {c.evidence_explanation}
                    </p>
                  )}
                  {/* Per-country evidence drill-down */}
                  {(c.country_a_evidence || c.country_b_evidence) && (
                    <div className="mt-2 grid grid-cols-2 gap-2">
                      {[
                        { label: c.country_a, ev: c.country_a_evidence },
                        { label: c.country_b, ev: c.country_b_evidence },
                      ].map(({ label, ev }) => ev && (
                        <div key={label} className="rounded-md border border-[var(--border-color)] bg-[var(--surface1)] px-2.5 py-1.5">
                          <div className="flex items-center justify-between">
                            <span className="text-[10px] font-semibold text-[var(--text)]">{label}</span>
                            <span className={`text-[9px] font-bold ${ev.sufficiency_state === "FULL" ? "text-emerald-400" : ev.sufficiency_state === "QUALIFIED" ? "text-amber-400" : "text-[var(--dim)]"}`}>{ev.sufficiency_state}</span>
                          </div>
                          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[9px] text-[var(--dim)]">
                            <span>Sources: {ev.unique_sources}</span>
                            <span>T1/T2: {ev.tier1_citations + ev.tier2_citations}</span>
                            <span>Conf: {Math.round(ev.avg_confidence * 100)}%</span>
                            <span>Quotes: {Math.round(ev.evidence_quote_coverage * 100)}%</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                  {/* Evidence balance tag */}
                  {c.evidence_balance && (
                    <div className="mt-1.5 text-[9px] text-[var(--dim)]">
                      <span className="font-semibold">{balanceLabel}</span>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </ReportCard>
      )}

      {/* Legal Coverage Gaps */}
      {(data.policy_gaps || []).length > 0 && (
        <ReportCard title={`LEGAL COVERAGE GAPS (${data.policy_gaps!.length})`} idx={11} accentBorder="var(--yellow)" copyKey="gaps" data={data} citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {(data.policy_gaps || []).map((g, i) => (
              <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3 text-xs text-[var(--text)]">{g.description}</div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Violations */}
      <ViolationsSection data={data} />

      {/* Stakeholders */}
      <StakeholdersSection data={data} />

      {/* Evidence Manifest ("Show Your Cards") */}
      <ManifestPanel data={data} />

      {/* Sources */}
      <SourcesSection data={data} />

      {/* Reasoning Trace */}
      {(data.reasoning_trace || []).length > 0 && (
        <ReportCard title="ANALYSIS CHAIN OF THOUGHT" idx={16} citeTitleMap={citeTitleMap}>
          <ReasoningTrace stages={data.reasoning_trace!} />
        </ReportCard>
      )}

      {/* Diagnostics */}
      <ReportCard title="DIAGNOSTICS" idx={17} citeTitleMap={citeTitleMap}>
        <DiagnosticsGrid data={data} />
      </ReportCard>
    </div>
  );
}

// ═══════════════════════════════════════════════════
// Sub-components
// ═══════════════════════════════════════════════════

function ReportCard({ title, idx, accentBorder, copyKey, data, citeTitleMap, headerExtra, children }: {
  title: string; idx: number; accentBorder?: string; copyKey?: string; data?: ScenarioResult; citeTitleMap?: Record<string, string>; headerExtra?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="glass-card overflow-hidden" style={accentBorder ? { borderLeft: `3px solid ${accentBorder}` } : {}}>
      <div className="flex items-center gap-2 px-4 py-3">
        <h3 className="flex-1 text-xs font-bold tracking-wider text-[var(--muted)]">{title}</h3>
        {headerExtra}
        {copyKey && data && <CopySectionButton sectionKey={copyKey} data={data} />}
      </div>
      <div className="px-4 pb-4">{children}</div>
    </motion.div>
  );
}

function CopySectionButton({ sectionKey, data }: { sectionKey: string; data: ScenarioResult }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    let text = "";
    if (sectionKey === "executive_summary") text = data.executive_summary || "";
    else if (sectionKey === "key_findings") text = (data.key_findings || []).join("\n");
    else if (sectionKey === "risk") text = JSON.stringify(data.risk, null, 2);
    else if (sectionKey === "actions") text = (data.parsed_actions || []).map((a) => `${a.actor}: ${a.action} (${a.domain}, ${a.location})`).join("\n");
    else if (sectionKey === "conflicts") text = (data.structured_conflicts || []).map((c) => `${c.country_a} vs ${c.country_b}: ${c.description}`).join("\n");
    else if (sectionKey === "gaps") text = (data.policy_gaps || []).map((g) => `${g.description}${g.countries_affected?.length ? ` (${g.countries_affected.join(", ")})` : ""}`).join("\n");
    else if (sectionKey === "violations") text = Object.entries(data.violations_by_country || {}).map(([country, vs]) => `${country}:\n${vs.map((v) => `  - ${v.agency}: ${v.objective_text}`).join("\n")}`).join("\n\n");
    else if (sectionKey === "stakeholders") text = [
      ...(data.stakeholders?.allies || []).map((r) => `ALLY: ${r.country_a} — ${r.country_b} (${r.relationship_type})`),
      ...(data.stakeholders?.opponents || []).map((r) => `ADVERSARY: ${r.country_a} — ${r.country_b} (${r.relationship_type})`),
    ].join("\n");
    else text = JSON.stringify(data, null, 2);

    copyToClipboard(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }).catch(() => { console.warn("Clipboard copy failed"); });
  };

  return (
    <button onClick={handleCopy} className="flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-medium text-[var(--dim)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--accent)]">
      {copied ? <Check size={10} className="text-[var(--green)]" /> : <Copy size={10} />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

function CopyFullBriefButton({ data }: { data: ScenarioResult }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    const text = JSON.stringify(data, null, 2);
    copyToClipboard(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }).catch(() => { console.warn("Clipboard copy failed"); });
  };
  return (
    <button onClick={handleCopy} className="mt-2 rounded-md bg-white/10 px-3 py-1 text-[10px] font-bold tracking-wider uppercase backdrop-blur-sm hover:bg-white/20 transition-colors">
      {copied ? "✓ COPIED" : "COPY FULL BRIEF"}
    </button>
  );
}

function FormattedSummary({ text, citeTitleMap, citeUrlMap }: { text: string; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string> }) {
  const sections = text.split(/(SITUATION:|LEGAL ANALYSIS:|RISK ASSESSMENT:)/);
  return (
    <div className="space-y-3 text-xs leading-relaxed text-[var(--text)]">
      {sections.map((part, i) => {
        if (["SITUATION:", "LEGAL ANALYSIS:", "RISK ASSESSMENT:"].includes(part)) {
          return <p key={i} className="mt-2 text-[11px] font-bold tracking-widest text-[var(--accent)]">{part}</p>;
        }
        if (part.trim()) return <p key={i}><CiteLinked text={part.trim()} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} /></p>;
        return null;
      })}
    </div>
  );
}

function CiteLinked({ text, citeTitleMap, citeUrlMap = {} }: { text: string; citeTitleMap: Record<string, string>; citeUrlMap?: Record<string, string> }) {
  const parts = text.split(/(\[[A-Za-z0-9_]+\])/g);
  return (
    <>
      {parts.map((part, i) => {
        const match = part.match(/^\[([A-Za-z0-9_]+)\]$/);
        if (match && citeTitleMap[match[1]] !== undefined) {
          return <CiteBadge key={i} sourceId={match[1]} title={citeTitleMap[match[1]]} url={citeUrlMap[match[1]]} />;
        }
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

function buildHighlightUrl(url: string, evidenceQuote?: string): string {
  if (!evidenceQuote) return url;
  const cleaned = evidenceQuote.replace(/^[""\u201C\u201D]|[""\u201C\u201D]$/g, "").trim();
  if (!cleaned) return url;
  const words = cleaned.split(/\s+/);
  const startSnippet = words.slice(0, 6).join(" ");
  const endSnippet = words.length > 8 ? words.slice(-4).join(" ") : "";
  const fragment = endSnippet
    ? `${encodeURIComponent(startSnippet)},${encodeURIComponent(endSnippet)}`
    : encodeURIComponent(startSnippet);
  return `${url}#:~:text=${fragment}`;
}

function CiteBadge({ sourceId, title, url, evidenceQuote }: {
  sourceId: string; title?: string; url?: string; evidenceQuote?: string;
}) {
  const handleClick = () => {
    if (!url) return;
    window.open(buildHighlightUrl(url, evidenceQuote), "_blank", "noopener,noreferrer");
  };

  if (url) {
    return (
      <button
        className="cite-tag cite-tag-link"
        title={`${title || sourceId}\nClick to open source`}
        onClick={handleClick}
      >
        {sourceId}
        <ExternalLink size={7} className="ml-0.5 inline opacity-60" />
      </button>
    );
  }

  return <span className="cite-tag" title={title || sourceId}>{sourceId}</span>;
}

function CountryAssessments({ assessments, citeTitleMap, citeUrlMap }: { assessments: Assessment[]; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string> }) {
  const byCountry: Record<string, Assessment[]> = {};
  assessments.forEach((a) => { (byCountry[a.country] = byCountry[a.country] || []).push(a); });

  return (
    <>
      {Object.entries(byCountry).map(([country, items], idx) => {
        const satisfied = items.filter((a) => a.verdict === "SATISFIED").length;
        const conflicts = items.filter((a) => a.verdict === "CONFLICT").length;

        return (
          <CountrySection key={country} country={country} items={items} satisfied={satisfied} conflicts={conflicts} idx={7 + idx} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} />
        );
      })}
    </>
  );
}

function CountrySection({ country, items, satisfied, conflicts, idx, citeTitleMap, citeUrlMap }: {
  country: string; items: Assessment[]; satisfied: number; conflicts: number; idx: number; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string>;
}) {
  const [expanded, setExpanded] = useState(true);

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible" className="glass-card overflow-hidden">
      <button onClick={() => setExpanded(!expanded)} className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-[var(--surface2)] transition-colors">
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
                    <tr key={i} className="border-b border-[var(--border-color)]/30">
                      <td className="p-2 font-semibold text-[var(--text)]">{a.agency}</td>
                      <td className="max-w-[250px] p-2 text-[var(--muted)]">{(a.objective_text || "").substring(0, 180)}{(a.objective_text || "").length > 180 ? "..." : ""}</td>
                      <td className="p-2"><span className={`verdict-tag ${a.verdict}`}>{verdictLabel(a.verdict)}</span></td>
                      <td className="p-2"><ConfidenceBar value={a.confidence} assessment={a} /></td>
                      <td className="max-w-[240px] p-2"><ReasoningCell reasoning={a.reasoning} /></td>
                      <td className="max-w-[200px] p-2">
                        {a.evidence_quote ? (
                          <div className="rounded bg-[var(--surface2)] px-2 py-1 text-[10px] italic text-[var(--dim)]">
                            &quot;{a.evidence_quote.substring(0, 200)}&quot;
                          </div>
                        ) : <span className="text-[var(--dim)]">—</span>}
                        {a.citations && a.citations.length > 0 && (
                          <div className="mt-1 flex flex-wrap gap-1">
                            {a.citations.map((c) => <CiteBadge key={c} sourceId={c} title={citeTitleMap[c]} url={citeUrlMap[c]} evidenceQuote={a.evidence_quote} />)}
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
            Confidence reflects source authority, corroboration, and recency — it is not a linear probability.
          </div>
        </div>
      )}
    </div>
  );
}

function ReasoningCell({ reasoning }: { reasoning?: string }) {
  if (!reasoning) return <span className="text-[var(--dim)]">—</span>;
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

function ViolationsSection({ data }: { data: ScenarioResult }) {
  const violations = data.violations_by_country || {};
  const total = Object.values(violations).reduce((s, v) => s + v.length, 0);
  if (total === 0) return null;

  return (
    <ReportCard title={`COMPLIANCE VIOLATIONS (${total})`} idx={12} accentBorder="var(--orange)" copyKey="violations" data={data} citeTitleMap={{}}>
      {Object.entries(violations).map(([country, viols]) => (
        <div key={country} className="mb-3">
          <p className="mb-1 text-xs font-bold text-[var(--red)]">{country}</p>
          {viols.map((v, i) => (
            <div key={i} className="mb-1 border-l-2 border-[var(--red)] py-1 pl-3 text-[11px]">
              <strong>{v.agency}</strong>: {(v.objective_text || "").substring(0, 100)}...
              {v.evidence_quote && (
                <div className="mt-0.5 rounded bg-[var(--surface2)] px-2 py-1 text-[10px] italic text-[var(--dim)]">
                  &quot;{v.evidence_quote.substring(0, 200)}&quot;
                </div>
              )}
            </div>
          ))}
        </div>
      ))}
    </ReportCard>
  );
}

function StakeholdersSection({ data }: { data: ScenarioResult }) {
  const allies = data.stakeholders?.allies || [];
  const opponents = data.stakeholders?.opponents || [];
  if (allies.length === 0 && opponents.length === 0) return null;

  return (
    <ReportCard title="ALLIED AND ADVERSARY POSITIONS" idx={13} copyKey="stakeholders" data={data} citeTitleMap={{}}>
      <div className="flex flex-wrap gap-2">
        {allies.map((a, i) => (
          <span key={`a-${i}`} className="rounded-full bg-[var(--green)]/10 px-3 py-1 text-[10px] font-semibold text-[var(--green)]">
            {a.country_a} ↔ {a.country_b}: {a.relationship_type}
          </span>
        ))}
        {opponents.map((a, i) => (
          <span key={`o-${i}`} className="rounded-full bg-[var(--red)]/10 px-3 py-1 text-[10px] font-semibold text-[var(--red)]">
            {a.country_a} ↔ {a.country_b}: {a.relationship_type}
          </span>
        ))}
      </div>
    </ReportCard>
  );
}

function ManifestPanel({ data }: { data: ScenarioResult }) {
  const manifest = data.source_manifest;
  if (!manifest) return null;

  const coverage = manifest.country_coverage || {};
  const gaps = data.evidence_gaps || [];
  const gapsByType = gaps.reduce<Record<string, number>>((acc, g) => {
    acc[g.gap_type] = (acc[g.gap_type] || 0) + 1;
    return acc;
  }, {});

  return (
    <ReportCard title="EVIDENCE MANIFEST" idx={13} citeTitleMap={{}}>
      <div className="space-y-4">
        {/* Summary row */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold text-[var(--accent)]">{manifest.total_sources}</div>
            <div className="text-[9px] text-[var(--dim)]">Sources Used</div>
          </div>
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold text-[var(--accent)]">{manifest.total_chunks}</div>
            <div className="text-[9px] text-[var(--dim)]">Evidence Chunks</div>
          </div>
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold text-[var(--accent)]">{manifest.max_evidence_year || "—"}</div>
            <div className="text-[9px] text-[var(--dim)]">Latest Evidence Year</div>
          </div>
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold" style={{ color: gaps.length > 0 ? "var(--yellow)" : "var(--green)" }}>{gaps.length}</div>
            <div className="text-[9px] text-[var(--dim)]">Coverage Gaps</div>
          </div>
        </div>

        {/* Country coverage table */}
        <div>
          <div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Coverage by Country</div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[10px]">
              <thead>
                <tr className="border-b border-[var(--border-color)]">
                  <th className="p-1.5 font-bold text-[var(--dim)]">Country</th>
                  <th className="p-1.5 font-bold text-[var(--dim)]">Sources</th>
                  <th className="p-1.5 font-bold text-[var(--dim)]">Tier Mix</th>
                  <th className="p-1.5 font-bold text-[var(--dim)]">Latest Year</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(coverage).map(([country, info]) => (
                  <tr key={country} className="border-b border-[var(--border-color)]/30">
                    <td className="p-1.5 font-semibold text-[var(--text)]">{country || "Unknown"}</td>
                    <td className="p-1.5 font-mono text-[var(--muted)]">{info.count}</td>
                    <td className="p-1.5">
                      {Object.entries(info.tiers).map(([tier, count]) => (
                        <span key={tier} className="mr-1 inline-block rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[8px] font-bold text-[var(--dim)]">
                          {tier}: {count}
                        </span>
                      ))}
                    </td>
                    <td className="p-1.5 font-mono text-[var(--dim)]">{info.max_year || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Potential gaps */}
        {gaps.length > 0 && (
          <div>
            <div className="mb-2 text-[10px] font-bold uppercase tracking-wider text-[var(--yellow)]">Potential Gaps</div>
            <div className="space-y-1.5">
              {gaps.slice(0, 5).map((g, i) => (
                <div key={i} className="rounded-lg border border-[var(--yellow)]/20 bg-[var(--yellow)]/5 px-3 py-2">
                  <p className="text-[10px] font-semibold text-[var(--text)]">{g.gap_statement}</p>
                  <p className="mt-0.5 text-[9px] text-[var(--dim)]">{g.resolution_hint}</p>
                </div>
              ))}
              {gaps.length > 5 && (
                <p className="text-[9px] text-[var(--dim)]">+{gaps.length - 5} more gaps</p>
              )}
            </div>
          </div>
        )}
      </div>
    </ReportCard>
  );
}

function SourcesSection({ data }: { data: ScenarioResult }) {
  const citations = data.citation_details || [];
  if (citations.length === 0) return null;

  const curated = citations.filter((c) => c.tier === "curated");
  const web = citations.filter((c) => c.tier !== "curated");

  return (
    <>
      <ReportCard title={`AUTHORITATIVE SOURCES (${curated.length})`} idx={14} citeTitleMap={{}}>
        {curated.length > 0 ? (
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {curated.map((c) => <SourceItem key={c.source_id} citation={c} />)}
          </div>
        ) : <p className="text-xs text-[var(--dim)]">No curated sources used</p>}
      </ReportCard>
      <ReportCard title={`OPEN SOURCE INTELLIGENCE (${web.length})`} idx={15} citeTitleMap={{}}>
        {web.length > 0 ? (
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {web.map((c) => <SourceItem key={c.source_id} citation={c} />)}
          </div>
        ) : <p className="text-xs text-[var(--dim)]">No web sources used</p>}
      </ReportCard>
    </>
  );
}

function SourceItem({ citation }: { citation: Citation }) {
  return (
    <div className="flex items-baseline gap-2 border-b border-[var(--border-color)]/30 py-2">
      <span className="flex-shrink-0 font-mono text-[10px] font-bold text-[var(--accent)]">{citation.source_id}</span>
      <div className="min-w-0 flex-1">
        <p className="text-xs font-medium text-[var(--text)]">{citation.title || "Untitled"}</p>
        {citation.url && (
          <a href={citation.url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1 break-all text-[10px] text-[var(--cyan)] opacity-70 hover:opacity-100 transition-opacity">
            <ExternalLink size={8} /> {citation.url}
          </a>
        )}
      </div>
    </div>
  );
}

function ReasoningTrace({ stages }: { stages: { stage: string; model?: string; thoughts: string[] }[] }) {
  const [openIds, setOpenIds] = useState<Set<number>>(new Set());
  const toggle = (i: number) => setOpenIds((prev) => { const n = new Set(prev); n.has(i) ? n.delete(i) : n.add(i); return n; });

  const stageIcons: Record<string, string> = {
    "Answer Generation": "🤖", "Answer Generation (Escalated)": "🚀", "Verification": "✅",
    "Scenario Parsing": "🔍", "Evidence Reranking": "📈", "Evidence Summarization": "📋",
    "Objective Evaluation": "⚖", "Report Composition": "📝",
  };

  return (
    <div className="space-y-2">
      {stages.map((stage, i) => (
        <div key={i}>
          <button onClick={() => toggle(i)} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs hover:bg-[var(--surface2)] transition-colors">
            <span>{openIds.has(i) ? "▼" : "▶"}</span>
            <span>{stageIcons[stage.stage] || "🧠"}</span>
            <span className="font-semibold text-[var(--text)]">{stage.stage}</span>
            {stage.model && <span className="text-[var(--dim)]">({stage.model})</span>}
          </button>
          <AnimatePresence>
            {openIds.has(i) && (
              <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }}
                className="overflow-hidden pl-10">
                {stage.thoughts.length === 0 ? (
                  <p className="py-2 text-[10px] italic text-[var(--dim)]">No reasoning captured</p>
                ) : stage.thoughts.map((t, j) => (
                  <p key={j} className="border-l-2 border-[var(--accent-glow)] py-1 pl-3 text-[10px] leading-relaxed text-[var(--muted)]">{t}</p>
                ))}
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      ))}
    </div>
  );
}

function QualityIndicators({ data, idx }: { data: ScenarioResult; idx: number }) {
  const diag = data.diagnostics;
  if (!diag) return null;

  const evidenceCount = diag.evidence_chunks ?? 0;
  const sourcesCount = (data.citation_details || []).length;
  const curatedCount = (data.citation_details || []).filter((c: any) => c.tier === "curated").length;
  const assessmentsRelevant = diag.assessments_relevant ?? 0;
  const verifyOk = diag.verify_ok;
  const auditSummary = diag.audit_summary;
  const recencyScore = diag.recency_score;
  const stalenessWarnings = diag.staleness_warnings_count ?? 0;
  const totalMs = diag.total_ms ?? 0;

  // Compute overall quality grade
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

function TrustBanner({ trust, idx }: { trust?: TrustSummary; idx: number }) {
  if (!trust) return null;
  const [showDetail, setShowDetail] = useState(false);

  const level = trust.level;
  const Icon = level === "Strong" ? ShieldCheck : level === "Mixed" ? ShieldQuestion : ShieldAlert;
  const bg = level === "Strong" ? "rgba(34,197,94,0.08)" : level === "Mixed" ? "rgba(234,179,8,0.08)" : "rgba(239,68,68,0.08)";
  const border = level === "Strong" ? "rgba(34,197,94,0.25)" : level === "Mixed" ? "rgba(234,179,8,0.25)" : "rgba(239,68,68,0.25)";
  const color = level === "Strong" ? "var(--green)" : level === "Mixed" ? "var(--yellow)" : "var(--red)";
  const summary = level === "Strong"
    ? "Evidence base meets high-confidence standards for decision support."
    : level === "Mixed"
    ? "Evidence base has gaps — verify critical claims before acting."
    : "Evidence base is insufficient for confident recommendations.";

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="rounded-lg border p-3 cursor-pointer"
      style={{ background: bg, borderColor: border }}
      onClick={() => setShowDetail(!showDetail)}
    >
      <div className="flex items-center gap-2.5">
        <Icon size={18} style={{ color }} />
        <div className="flex-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold" style={{ color }}>Trust Level: {level}</span>
            <ChevronDown size={12} className={`text-[var(--dim)] transition-transform ${showDetail ? "rotate-180" : ""}`} />
          </div>
          <p className="text-[10px] text-[var(--muted)] mt-0.5">{summary}</p>
        </div>
      </div>
      {showDetail && (
        <div className="mt-2.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Authority</p>
            <p className="mt-0.5 text-xs font-bold" style={{ color: trust.authority_pct >= 0.4 ? "var(--green)" : trust.authority_pct >= 0.2 ? "var(--yellow)" : "var(--red)" }}>{Math.round(trust.authority_pct * 100)}%</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Corroboration</p>
            <p className="mt-0.5 text-[10px] font-bold text-[var(--text)]">{trust.corroboration.High}H {trust.corroboration.Medium}M {trust.corroboration.Low}L</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Freshness</p>
            <p className="mt-0.5 text-[10px] font-bold text-[var(--text)]">{trust.freshness.Fresh}F {trust.freshness.Aging}A {trust.freshness.Stale}S</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Coverage</p>
            <p className="mt-0.5 text-xs font-bold" style={{ color: trust.coverage_pct >= 0.5 ? "var(--green)" : trust.coverage_pct >= 0.3 ? "var(--yellow)" : "var(--red)" }}>{Math.round(trust.coverage_pct * 100)}%</p>
          </div>
        </div>
      )}
    </motion.div>
  );
}

function DownloadReceiptButton({ data }: { data: ScenarioResult }) {
  const handleDownload = () => {
    const receipt = {
      run_manifest: data.run_manifest,
      trust_summary: data.trust_summary,
      risk: data.risk ? { overall: data.risk.overall, overall_score: data.risk.overall_score } : null,
      diagnostics_snapshot: {
        countries: data.diagnostics?.countries,
        assessments_total: data.diagnostics?.assessments_total,
        assessments_relevant: data.diagnostics?.assessments_relevant,
        evidence_chunks: data.diagnostics?.evidence_chunks,
        violations_count: data.diagnostics?.violations_count,
        total_ms: data.diagnostics?.total_ms,
      },
      citation_ids: data.citations || [],
    };
    const blob = new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `run-receipt-${data.run_manifest?.run_id || "unknown"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <motion.button
      custom={0.7}
      variants={cardVariant}
      initial="hidden"
      animate="visible"
      onClick={handleDownload}
      className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[10px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
    >
      <Download size={12} />
      Download Run Receipt
    </motion.button>
  );
}

function PrintReportButton() {
  const handlePrint = () => {
    window.print();
  };

  return (
    <motion.button
      custom={0.75}
      variants={cardVariant}
      initial="hidden"
      animate="visible"
      onClick={handlePrint}
      className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[10px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
    >
      <Printer size={12} />
      Export PDF
    </motion.button>
  );
}

function FeedbackButton({ data }: { data: ScenarioResult }) {
  const [open, setOpen] = useState(false);
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    if (rating < 1) return;
    setSubmitting(true);
    try {
      await submitFeedback({
        endpoint: "scenario",
        request_text: data.scenario_summary || "scenario analysis",
        rating,
        comment,
      });
      setSubmitted(true);
    } catch {
      // Silently fail — feedback is non-critical
    } finally {
      setSubmitting(false);
    }
  };

  if (submitted) {
    return (
      <motion.div custom={0.8} variants={cardVariant} initial="hidden" animate="visible"
        className="flex items-center gap-1.5 rounded-lg border border-[var(--green)]/30 bg-[var(--green)]/5 px-3 py-1.5 text-[10px] font-semibold text-[var(--green)]">
        <Check size={12} /> Feedback submitted — thank you!
      </motion.div>
    );
  }

  return (
    <div className="relative">
      <motion.button
        custom={0.8}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        onClick={() => setOpen(!open)}
        className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[10px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
      >
        <MessageSquare size={12} />
        Rate this Analysis
      </motion.button>
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            className="absolute left-0 top-full z-20 mt-1 w-72 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] p-3 shadow-lg"
          >
            <p className="mb-2 text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Rate Analysis Quality</p>
            <div className="mb-2 flex gap-1">
              {[1, 2, 3, 4, 5].map((n) => (
                <button key={n} onClick={() => setRating(n)} className="transition-transform hover:scale-110">
                  <Star size={18} className={n <= rating ? "fill-[var(--yellow)] text-[var(--yellow)]" : "text-[var(--dim)]"} />
                </button>
              ))}
            </div>
            <textarea
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="Optional comments..."
              rows={2}
              className="mb-2 w-full rounded border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-1 text-xs text-[var(--text)] placeholder-[var(--dim)] outline-none focus:border-[var(--accent)]"
            />
            <div className="flex gap-2">
              <button
                onClick={handleSubmit}
                disabled={rating < 1 || submitting}
                className="rounded bg-[var(--accent)] px-3 py-1 text-[10px] font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-40"
              >
                {submitting ? "Sending..." : "Submit"}
              </button>
              <button
                onClick={() => setOpen(false)}
                className="rounded border border-[var(--border-color)] px-3 py-1 text-[10px] text-[var(--muted)] hover:bg-[var(--surface2)]"
              >
                Cancel
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function DiagnosticsGrid({ data }: { data: ScenarioResult }) {
  const diag = data.diagnostics;
  const items = [
    { label: "Countries", value: (diag?.countries || []).join(", ") },
    { label: "Objectives", value: String(diag?.objectives_retrieved ?? "—") },
    { label: "Evidence Chunks", value: String(diag?.evidence_chunks ?? "—") },
    { label: "Assessments", value: `${diag?.assessments_relevant ?? "—"}/${diag?.assessments_total ?? "—"}` },
    { label: "Violations", value: String(diag?.violations_count ?? 0) },
    { label: "Conflicts", value: String(diag?.conflicts_count ?? 0) },
    { label: "Risk", value: `${diag?.risk_level ?? "—"} (${((diag?.risk_score ?? 0) * 100).toFixed(0)}%)` },
    { label: "Total Time", value: `${diag?.total_ms ?? "—"}ms` },
  ];

  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      {items.map((item) => (
        <div key={item.label} className="rounded-lg bg-[var(--surface2)] p-2">
          <p className="text-[9px] font-bold uppercase tracking-wider text-[var(--dim)]">{item.label}</p>
          <p className="mt-0.5 font-mono text-xs font-bold text-[var(--text)]">{item.value}</p>
        </div>
      ))}
    </div>
  );
}
