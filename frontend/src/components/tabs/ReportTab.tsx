"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { FileText, Copy, Check, AlertTriangle, ChevronDown, ChevronRight, ExternalLink, BookOpen } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { verdictLabel, riskHex, copyToClipboard } from "@/lib/utils";
import type { ScenarioResult, Assessment, Citation } from "@/lib/api";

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
  const citeTitleMap: Record<string, string> = {};
  const citeUrlMap: Record<string, string> = {};
  (data.citation_details || []).forEach((c) => {
    citeTitleMap[c.source_id] = c.title || "";
    if (c.url) citeUrlMap[c.source_id] = c.url;
  });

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

      {/* Legal Caveats */}
      {(data.legal_caveats || []).length > 0 && (
        <ReportCard title="LEGAL CAVEATS & UNRESOLVED THRESHOLDS" idx={3} accentBorder="var(--yellow)" citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {data.legal_caveats!.map((c, i) => (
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
                {data.decision_matrix!.map((row, i) => (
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
                {data.parsed_actions!.map((a, i) => (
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

      {/* Cross-Country Tensions */}
      {(data.structured_conflicts || []).length > 0 && (
        <ReportCard title={`INTER-STATE LEGAL TENSIONS (${data.structured_conflicts!.length})`} idx={10} accentBorder="var(--red)" copyKey="conflicts" data={data} citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {data.structured_conflicts!.map((c, i) => (
              <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-bold text-[var(--text)]">{c.country_a} vs {c.country_b}</span>
                  <span className="rounded-full bg-[var(--accent-glow)] px-2 py-0.5 text-[9px] font-bold text-[var(--accent)]">{c.tension_type.replace(/_/g, " ")}</span>
                  <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${c.severity === "high" ? "bg-[var(--red)]/10 text-[var(--red)]" : c.severity === "medium" ? "bg-[var(--yellow)]/10 text-[var(--yellow)]" : "bg-[var(--blue)]/10 text-[var(--blue)]"}`}>{c.severity}</span>
                </div>
                <p className="mt-1 text-xs text-[var(--muted)]">{c.description}</p>
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Legal Coverage Gaps */}
      {(data.policy_gaps || []).length > 0 && (
        <ReportCard title={`LEGAL COVERAGE GAPS (${data.policy_gaps!.length})`} idx={11} accentBorder="var(--yellow)" copyKey="gaps" data={data} citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {data.policy_gaps!.map((g, i) => (
              <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3 text-xs text-[var(--text)]">{g.description}</div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* Violations */}
      <ViolationsSection data={data} />

      {/* Stakeholders */}
      <StakeholdersSection data={data} />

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

    copyToClipboard(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }).catch(() => {});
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
    copyToClipboard(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }).catch(() => {});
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
                      <td className="p-2"><ConfidenceBar value={a.confidence} /></td>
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

function ConfidenceBar({ value }: { value: number }) {
  const pct = Math.round((value || 0) * 100);
  const color = value >= 0.8 ? "var(--green)" : value >= 0.5 ? "var(--yellow)" : "var(--red)";
  return (
    <div className="flex items-center gap-2">
      <div className="conf-bar-track w-16">
        <div className="conf-bar-fill" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="font-mono text-[10px] font-bold" style={{ color }}>{pct}%</span>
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
