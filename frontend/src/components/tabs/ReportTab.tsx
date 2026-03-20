"use client";

import { useState, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { FileText, ChevronDown, ChevronRight, MessageSquare } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { riskHex } from "@/lib/utils";
import type { ScenarioResult, Assessment } from "@/lib/api";
import { TrustBanner, QualityIndicators, ConfidenceDecomposition, CrossCountryImpacts, CostPanel, ReportFilter } from "@/components/report";
import type { ReportFilters } from "@/components/report";
import AnnotationButton from "@/components/report/AnnotationButton";
import AnnotationList from "@/components/report/AnnotationList";
import ReportCard, { cardVariant, CopyFullBriefButton } from "@/components/report/ReportCard";
import { stripEaIds, FormattedSummary, CiteLinked } from "@/components/report/CitationUtils";
import CountryAssessments from "@/components/report/CountryAssessments";
import { ViolationsSection, StakeholdersSection, ManifestPanel, SourcesSection } from "@/components/report/ReportSections";
import { ReasoningTrace, DownloadReceiptButton, PrintReportButton, FeedbackButton } from "@/components/report/ReportActions";
import EvidenceChainPanel, { DiagnosticsGrid } from "@/components/report/EvidenceChainPanel";

export default function ReportTab() {
  const { scenarioData } = useAppStore();

  const [filters, setFilters] = useState<ReportFilters>({ searchQuery: "", countryFilter: "", verdictFilter: [], confidenceThreshold: 0 });
  const [annotationKey, setAnnotationKey] = useState(0);
  const bumpAnnotations = () => setAnnotationKey((k) => k + 1);

  const data = scenarioData;
  const runId = data?.run_manifest?.run_id;

  const allCountries = useMemo(() => {
    const set = new Set<string>();
    (data?.assessments || []).forEach((a) => set.add(a.country));
    return Array.from(set).sort();
  }, [data?.assessments]);

  const filteredAssessments = useMemo(() => {
    let list = data?.assessments || [];
    const q = filters.searchQuery.toLowerCase();
    if (filters.countryFilter) list = list.filter((a) => a.country === filters.countryFilter);
    if (filters.verdictFilter.length > 0) list = list.filter((a) => filters.verdictFilter.includes(a.verdict));
    if (filters.confidenceThreshold > 0) list = list.filter((a) => a.confidence * 100 >= filters.confidenceThreshold);
    if (q.length >= 2) list = list.filter((a) =>
      a.objective_text.toLowerCase().includes(q) ||
      (a.reasoning || "").toLowerCase().includes(q) ||
      (a.evidence_quote || "").toLowerCase().includes(q) ||
      a.agency.toLowerCase().includes(q)
    );
    return list;
  }, [data?.assessments, filters]);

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
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <FileText size={48} className="mb-4 text-[var(--dim)]" />
        <p className="text-sm font-semibold text-[var(--muted)]">No report generated yet</p>
        <p className="text-xs text-[var(--dim)]">Run a scenario analysis to generate a legal brief</p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      {/* Print-only branded header */}
      <div className="print-header">
        <h1>ARCTIC POLICY INTELLIGENCE ENGINE</h1>
        <p>JAG Decision Support Brief &mdash; {reportDate}</p>
        <p>{(data.diagnostics?.countries || []).join(", ")} &bull; {(data.assessments || []).length} Obligations Evaluated</p>
        {data.run_manifest?.run_id && <p style={{ fontSize: 9, color: "#9ca3af" }}>Run ID: {data.run_manifest.run_id}</p>}
      </div>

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

      {/* 1. BOTTOM LINE */}
      {data.bluf && (
        <ReportCard title="BOTTOM LINE" idx={0.8} accentBorder="var(--accent)" copyKey="bluf" data={data} citeTitleMap={citeTitleMap}
          headerExtra={data.risk?.overall ? <span className={`risk-badge ${data.risk.overall}`}>{data.risk.overall === "GO" || data.risk.overall === "CONDITIONAL GO" ? data.risk.overall : data.risk.overall}</span> : undefined}>
          <p className="text-sm leading-relaxed text-[var(--text)] font-medium"><CiteLinked text={stripEaIds(data.bluf)} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} /></p>
        </ReportCard>
      )}

      {/* 2. ANALYSIS */}
      {data.executive_summary && (
        <ReportCard title="ANALYSIS" idx={1} copyKey="executive_summary" data={data} citeTitleMap={citeTitleMap}>
          <FormattedSummary text={data.executive_summary} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
        </ReportCard>
      )}

      {/* 3. OPTIONS */}
      {(data.recommended_actions || []).length > 0 && (
        <ReportCard title="OPTIONS" idx={2} citeTitleMap={citeTitleMap}>
          <div className="space-y-2">
            {(data.recommended_actions || []).map((coa, i) => (
              <div key={i} className="border-l-2 py-1.5 pl-3" style={{ borderColor: coa.risk_level === "low" ? "var(--green)" : coa.risk_level === "high" ? "var(--red)" : "var(--yellow)" }}>
                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-[var(--text)]">Option {i + 1}</span>
                  {typeof coa === "object" && coa.risk_level && (
                    <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${coa.risk_level === "low" ? "bg-emerald-500/10 text-emerald-400" : coa.risk_level === "high" ? "bg-red-500/10 text-red-400" : "bg-amber-500/10 text-amber-400"}`}>{coa.risk_level} risk</span>
                  )}
                </div>
                <p className="mt-0.5 text-xs leading-relaxed text-[var(--text)]">
                  <CiteLinked text={stripEaIds(typeof coa === "string" ? coa : coa.action || "")} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
                </p>
                {typeof coa === "object" && coa.considerations && (
                  <p className="mt-0.5 text-[10px] text-[var(--dim)]">{stripEaIds(coa.considerations)}</p>
                )}
              </div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* 4. UNRESOLVED */}
      {(data.legal_caveats || []).length > 0 && (
        <ReportCard title="UNRESOLVED QUESTIONS" idx={3} accentBorder="var(--yellow)" citeTitleMap={citeTitleMap}>
          <div className="space-y-1.5">
            {(data.legal_caveats || []).map((c, i) => (
              <div key={i} className="border-l-2 border-[var(--yellow)] py-1 pl-3 text-xs leading-relaxed text-[var(--text)]">{stripEaIds(c)}</div>
            ))}
          </div>
        </ReportCard>
      )}

      {/* 5. SOURCES */}
      <SourcesSection data={data} />

      {/* Buttons */}
      <div className="flex flex-wrap items-center gap-2" data-print-hide>
        {data.run_manifest && <DownloadReceiptButton data={data} />}
        <PrintReportButton />
        <FeedbackButton data={data} />
      </div>

      {/* Collapsible Technical Details */}
      <TechnicalDetailsSection
        data={data}
        citeTitleMap={citeTitleMap}
        citeUrlMap={citeUrlMap}
        citeNumberMap={citeNumberMap}
        filteredAssessments={filteredAssessments}
        filters={filters}
        setFilters={setFilters}
        allCountries={allCountries}
        runId={runId}
        annotationKey={annotationKey}
        bumpAnnotations={bumpAnnotations}
      />
    </div>
  );
}

function TechnicalDetailsSection({ data, citeTitleMap, citeUrlMap, citeNumberMap, filteredAssessments, filters, setFilters, allCountries, runId, annotationKey, bumpAnnotations }: {
  data: ScenarioResult; citeTitleMap: Record<string, string>; citeUrlMap: Record<string, string>; citeNumberMap: Record<string, number>;
  filteredAssessments: Assessment[]; filters: ReportFilters; setFilters: (f: ReportFilters) => void; allCountries: string[];
  runId?: string; annotationKey: number; bumpAnnotations: () => void;
}) {
  const [open, setOpen] = useState(false);
  const filterActive = filters.searchQuery.length > 0 || filters.countryFilter !== "" || filters.verdictFilter.length > 0 || filters.confidenceThreshold > 0;
  const totalCount = data.assessments?.length || 0;

  const conflictCount = (data.structured_conflicts || []).length;
  const assessmentCount = totalCount;
  const gapCount = (data.policy_gaps || []).length;

  return (
    <motion.div custom={15} variants={cardVariant} initial="hidden" animate="visible" className="glass-card overflow-hidden" data-print-hide>
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-[var(--surface2)] transition-colors">
        {open ? <ChevronDown size={14} className="text-[var(--dim)]" /> : <ChevronRight size={14} className="text-[var(--dim)]" />}
        <h3 className="flex-1 text-xs font-bold tracking-wider text-[var(--muted)]">TECHNICAL DETAILS</h3>
        <span className="text-[10px] text-[var(--dim)]">
          {assessmentCount} assessments, {conflictCount} tensions{gapCount > 0 ? `, ${gapCount} gaps` : ""}
        </span>
      </button>
      <AnimatePresence>
        {open && (
          <motion.div initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="overflow-hidden">
            <div className="space-y-4 px-4 pb-4">
              {/* Trust & Quality */}
              <TrustBanner trust={data.trust_summary} idx={0.3} />
              <QualityIndicators data={data} idx={0.5} />
              <ConfidenceDecomposition data={data.confidence_decomposition} idx={0.6} />

              {/* Key Findings */}
              {data.key_findings && data.key_findings.length > 0 && (
                <ReportCard title="KEY FINDINGS" idx={2} copyKey="key_findings" data={data} citeTitleMap={citeTitleMap}>
                  <div className="space-y-2">
                    {data.key_findings.map((f, i) => (
                      <div key={i} className="flex gap-3">
                        <span className="mt-0.5 flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-[var(--accent-glow)] text-[10px] font-bold text-[var(--accent)]">{i + 1}</span>
                        <span className="flex-1 text-xs leading-relaxed text-[var(--text)]"><CiteLinked text={f} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} /></span>
                      </div>
                    ))}
                  </div>
                </ReportCard>
              )}

              {/* Applicable Law */}
              {(data.authorities_and_constraints || []).length > 0 && (
                <ReportCard title="APPLICABLE LAW" idx={2.3} accentBorder="var(--accent)" citeTitleMap={citeTitleMap}>
                  <div className="space-y-2">
                    {(data.authorities_and_constraints || []).map((auth, i) => (
                      <div key={i} className="border-l-2 border-[var(--accent)] py-1.5 pl-3">
                        <span className="text-xs font-bold text-[var(--text)]">{typeof auth === "string" ? auth : auth.authority}</span>
                        {typeof auth === "object" && auth.constraint && (
                          <p className="mt-0.5 text-xs text-[var(--muted)]">{auth.constraint}</p>
                        )}
                      </div>
                    ))}
                  </div>
                </ReportCard>
              )}

              {/* Risk Assessment */}
              {data.risk?.overall && (
                <ReportCard title="RISK ASSESSMENT" idx={4} copyKey="risk" data={data} citeTitleMap={citeTitleMap}
                  headerExtra={<span className={`risk-badge ${data.risk.overall}`}>{data.risk.overall}</span>}>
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
                </ReportCard>
              )}

              {/* Decision Matrix */}
              {(data.decision_matrix || []).length > 0 && (
                <ReportCard title="DECISION MATRIX" idx={5} citeTitleMap={citeTitleMap}>
                  <div className="overflow-x-auto">
                    <table className="w-full text-[11px]">
                      <thead>
                        <tr className="border-b border-[var(--border-color)]">
                          <th className="p-2 text-left font-bold text-[var(--muted)]">If...</th>
                          <th className="p-2 text-left font-bold text-[var(--muted)]">Law</th>
                          <th className="p-2 text-left font-bold text-[var(--muted)]">Do</th>
                          <th className="p-2 text-left font-bold text-[var(--red)]">Risk</th>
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

              {/* Contested Legal Positions */}
              <ViolationsSection data={data} runId={runId} annotationKey={annotationKey} onAnnotationCreated={bumpAnnotations} />

              {/* Cross-Country Impacts */}
              <CrossCountryImpacts impacts={data.cross_country_impacts} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} idx={10.5} />

              <ReportFilter filters={filters} onChange={setFilters} countries={allCountries} />

              {/* Country Assessments */}
              <CountryAssessments assessments={filteredAssessments} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} filterActive={filterActive} totalCount={totalCount} />

              {/* Inter-State Tensions */}
              {conflictCount > 0 && (
                <ReportCard title={`INTER-STATE TENSIONS (${conflictCount})`} idx={10} accentBorder="var(--red)" copyKey="conflicts" data={data} citeTitleMap={citeTitleMap}>
                  <div className="space-y-2">
                    {data.structured_conflicts!.map((c, i) => (
                      <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold text-[var(--text)]">{c.country_a} vs {c.country_b}</span>
                          <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${c.severity === "high" ? "bg-[var(--red)]/10 text-[var(--red)]" : c.severity === "medium" ? "bg-[var(--yellow)]/10 text-[var(--yellow)]" : "bg-[var(--blue)]/10 text-[var(--blue)]"}`}>{c.severity}</span>
                        </div>
                        <p className="mt-1 text-xs text-[var(--muted)]">{c.description}</p>
                      </div>
                    ))}
                  </div>
                </ReportCard>
              )}

              {/* Coverage Gaps */}
              {gapCount > 0 && (
                <ReportCard title={`COVERAGE GAPS (${gapCount})`} idx={11} accentBorder="var(--yellow)" copyKey="gaps" data={data} citeTitleMap={citeTitleMap}>
                  <div className="space-y-2">
                    {(data.policy_gaps || []).map((g, i) => (
                      <div key={i} className="rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3 text-xs text-[var(--text)]">{g.description}</div>
                    ))}
                  </div>
                </ReportCard>
              )}

              {/* Parsed Actions */}
              {(data.parsed_actions || []).length > 0 && (
                <ReportCard title="PARSED ACTIONS" idx={6} copyKey="actions" data={data} citeTitleMap={citeTitleMap}>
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

              {/* Stakeholders */}
              <StakeholdersSection data={data} />

              {/* Evidence Chain */}
              <EvidenceChainPanel data={data} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />

              {/* Evidence Manifest */}
              <ManifestPanel data={data} />

              {/* Reasoning Trace */}
              {(data.reasoning_trace || []).length > 0 && (
                <ReportCard title="ANALYSIS CHAIN OF THOUGHT" idx={16} citeTitleMap={citeTitleMap}>
                  <ReasoningTrace stages={data.reasoning_trace!} />
                </ReportCard>
              )}

              {/* Cost & Performance */}
              <CostPanel diagnostics={data.diagnostics} runManifest={data.run_manifest} idx={16.5} />

              {/* Annotations */}
              {runId && (
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--surface)] p-3">
                  <div className="flex items-center gap-2 mb-2">
                    <MessageSquare size={14} className="text-[var(--accent)]" />
                    <h3 className="flex-1 text-xs font-bold tracking-wider text-[var(--muted)]">ANALYST ANNOTATIONS</h3>
                    <AnnotationButton targetType="run" targetId={runId} runId={runId} onCreated={bumpAnnotations} />
                  </div>
                  <AnnotationList runId={runId} refreshKey={annotationKey} />
                </div>
              )}

              {/* Diagnostics */}
              <DiagnosticsGrid data={data} />
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
