"use client";

import { useState, useMemo } from "react";
import { motion } from "framer-motion";
import { Settings2, MessageSquare } from "lucide-react";
import { useAppStore } from "@/lib/store";
import { riskHex } from "@/lib/utils";
import type { ScenarioResult } from "@/lib/api";
import { TrustBanner, QualityIndicators, ConfidenceDecomposition, CrossCountryImpacts, CostPanel, ReportFilter } from "@/components/report";
import type { ReportFilters } from "@/components/report";
import AnnotationButton from "@/components/report/AnnotationButton";
import AnnotationList from "@/components/report/AnnotationList";
import ReportCard, { cardVariant } from "@/components/report/ReportCard";
import { stripEaIds, CiteLinked } from "@/components/report/CitationUtils";
import CountryAssessments from "@/components/report/CountryAssessments";
import { ViolationsSection, StakeholdersSection, ManifestPanel, SourcesSection } from "@/components/report/ReportSections";
import { ReasoningTrace } from "@/components/report/ReportActions";
import EvidenceChainPanel, { DiagnosticsGrid } from "@/components/report/EvidenceChainPanel";

export default function TechnicalDetailsTab() {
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

  if (!data) {
    return (
      <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6 }} className="flex flex-col items-center justify-center py-28 text-center">
        <motion.div initial={{ scale: 0.8, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
          className="mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-[#8B5CF6] via-[var(--accent)] to-[#06B6D4] shadow-xl shadow-[#8B5CF6]/20">
          <Settings2 size={28} className="text-white" />
        </motion.div>
        <motion.h2 initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }}
          className="text-xl font-extrabold tracking-tight"
          style={{ background: "linear-gradient(135deg, var(--text) 0%, #8B5CF6 50%, var(--accent) 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>
          Technical Details
        </motion.h2>
        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="mt-2 text-sm text-[var(--muted)] max-w-md">
          Run a scenario analysis to view detailed assessment data, evidence chains, diagnostics, and reasoning traces.
        </motion.p>
      </motion.div>
    );
  }

  const totalCount = data.assessments?.length || 0;
  const filterActive = filters.searchQuery.length > 0 || filters.countryFilter !== "" || filters.verdictFilter.length > 0 || filters.confidenceThreshold > 0;
  const conflictCount = (data.structured_conflicts || []).length;
  const assessmentCount = totalCount;
  const gapCount = (data.policy_gaps || []).length;
  const lawPack = data.law_pack || data.diagnostics?.law_pack;
  const lawValidation = data.law_pack_validation || data.diagnostics?.law_pack_validation;
  const supportMap = data.support_map;
  const supportLinkCount = (supportMap?.bluf_supports?.length || 0) + (supportMap?.finding_supports?.length || 0);
  const policyAttributionSummary = data.policy_attribution_summary || [];

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      {/* Header */}
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-[#8B5CF6] via-[var(--accent)] to-[#06B6D4] p-6 text-white shadow-xl shadow-[#8B5CF6]/15">
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-2">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/10 backdrop-blur-sm">
              <Settings2 size={20} />
            </div>
            <div>
              <h2 className="text-sm font-bold tracking-widest uppercase">Technical Details</h2>
              <p className="text-xs font-medium opacity-80">In-depth analysis data and diagnostics</p>
            </div>
          </div>
          <p className="mt-1 text-[10px] opacity-60">
            {assessmentCount} assessments, {conflictCount} tensions{gapCount > 0 ? `, ${gapCount} gaps` : ""}
          </p>
        </div>
        <div className="absolute -right-8 -top-8 h-40 w-40 rounded-full bg-white/5" />
        <div className="absolute -bottom-6 -right-6 h-24 w-24 rounded-full bg-white/5" />
        <div className="absolute top-0 left-0 right-0 h-px bg-gradient-to-r from-transparent via-white/20 to-transparent" />
      </motion.div>

      {/* Trust & Quality */}
      <TrustBanner trust={data.trust_summary} idx={0.3} />
      <QualityIndicators data={data} idx={0.5} />
      <ConfidenceDecomposition data={data.confidence_decomposition} idx={0.6} />

      {/* Evidence Authority Breakdown */}
      {data.defensibility_scorecard?.authority_mix && (
        <ReportCard title="EVIDENCE AUTHORITY BREAKDOWN" idx={0.7} accentBorder="var(--accent)" citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            <p className="text-[10px] text-[var(--dim)]">How much of the analysis rests on binding law vs secondary analysis</p>
            {(() => {
              const mix = data.defensibility_scorecard.authority_mix;
              const total = (mix.tier1 || 0) + (mix.tier2 || 0) + (mix.tier3 || 0);
              if (total === 0) return <p className="text-xs text-[var(--muted)]">No authority data</p>;
              const tiers = [
                { label: "Tier 1A — Binding (treaties, statutes)", count: mix.tier1a || 0, color: "#22C55E" },
                { label: "Tier 1B — Official (policy, doctrine)", count: mix.tier1b || 0, color: "#3B82F6" },
                { label: "Tier 2 — Trusted secondary", count: mix.tier2 || 0, color: "#F59E0B" },
                { label: "Tier 3 — General analysis", count: mix.tier3 || 0, color: "#6B7280" },
              ];
              return (
                <>
                  <div className="flex h-4 w-full overflow-hidden rounded-full bg-[var(--surface2)]">
                    {tiers.map((t) => t.count > 0 && (
                      <div key={t.label} style={{ width: `${(t.count / total) * 100}%`, background: t.color }} className="h-full transition-all duration-500" title={`${t.label}: ${t.count}`} />
                    ))}
                  </div>
                  <div className="flex flex-wrap gap-3 text-[10px]">
                    {tiers.map((t) => (
                      <div key={t.label} className="flex items-center gap-1.5">
                        <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: t.color }} />
                        <span className="text-[var(--muted)]">{t.label}: <span className="font-bold text-[var(--text)]">{t.count}</span> ({Math.round((t.count / total) * 100)}%)</span>
                      </div>
                    ))}
                  </div>
                  {data.defensibility_scorecard.source_perspective_mix && (
                    <div className="flex flex-wrap gap-2 text-[9px] mt-1">
                      {Object.entries(data.defensibility_scorecard.source_perspective_mix).map(([k, v]) => (
                        <span key={k} className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">
                          {k.replaceAll("_", " ")}: {v as number}
                        </span>
                      ))}
                    </div>
                  )}
                </>
              );
            })()}
          </div>
        </ReportCard>
      )}

      {/* Policy Timeline */}
      {data.policy_timelines && Object.keys(data.policy_timelines).length > 0 && (
        <ReportCard title="POLICY TIMELINE" idx={0.8} accentBorder="var(--cyan)" citeTitleMap={citeTitleMap}>
          <div className="space-y-4">
            <p className="text-[10px] text-[var(--dim)]">Policy evolution per country — current vs historical/superseded documents</p>
            {Object.entries(data.policy_timelines).map(([country, timeline]) => {
              const tl = timeline as { entries?: Array<{ source_id: string; title: string; published_year?: number; policy_state: string; is_current: boolean; domain: string; superseded_by?: string }>; has_supersession?: boolean; staleness_warnings?: string[] };
              if (!tl.entries || tl.entries.length === 0) return (
                <div key={country} className="rounded-lg border border-[var(--border-color)]/50 bg-[var(--surface2)] p-3">
                  <p className="text-xs font-bold text-[var(--text)]">{country}</p>
                  <p className="text-[10px] text-[var(--dim)] mt-1">No policy timeline data available</p>
                </div>
              );
              const current = tl.entries.filter((e) => e.is_current);
              const historical = tl.entries.filter((e) => !e.is_current);
              return (
                <div key={country} className="rounded-xl border border-[var(--border-color)]/60 bg-[var(--surface)]/70 p-3">
                  <div className="flex items-center justify-between mb-2">
                    <p className="text-xs font-bold text-[var(--text)]">{country}</p>
                    <div className="flex gap-1.5 text-[9px]">
                      <span className="rounded bg-[#22C55E]/15 px-1.5 py-0.5 text-[#22C55E] font-semibold">{current.length} current</span>
                      {historical.length > 0 && <span className="rounded bg-[var(--yellow)]/15 px-1.5 py-0.5 text-[var(--yellow)] font-semibold">{historical.length} historical</span>}
                      {tl.has_supersession && <span className="rounded bg-[var(--red)]/15 px-1.5 py-0.5 text-[var(--red)] font-semibold">supersessions</span>}
                    </div>
                  </div>
                  <div className="space-y-1">
                    {current.slice(0, 5).map((e, i) => (
                      <div key={`${e.source_id}-${i}`} className="flex items-center gap-2 text-[10px]">
                        <span className="h-2 w-2 rounded-full bg-[#22C55E] flex-shrink-0" />
                        <span className="text-[var(--text)] flex-1 truncate">{e.title || e.source_id}</span>
                        {e.published_year && <span className="text-[var(--dim)] flex-shrink-0">{e.published_year}</span>}
                        <span className="rounded bg-[var(--surface2)] px-1 py-0.5 text-[8px] text-[var(--dim)]">{e.domain}</span>
                      </div>
                    ))}
                    {current.length > 5 && <p className="text-[9px] text-[var(--dim)]">+{current.length - 5} more current</p>}
                    {historical.map((e, i) => (
                      <div key={`${e.source_id}-h-${i}`} className="flex items-center gap-2 text-[10px] opacity-60">
                        <span className="h-2 w-2 rounded-full bg-[var(--yellow)] flex-shrink-0" />
                        <span className="text-[var(--muted)] flex-1 truncate line-through">{e.title || e.source_id}</span>
                        {e.published_year && <span className="text-[var(--dim)] flex-shrink-0">{e.published_year}</span>}
                        {e.superseded_by && <span className="text-[8px] text-[var(--red)]">superseded</span>}
                      </div>
                    ))}
                  </div>
                  {tl.staleness_warnings && tl.staleness_warnings.length > 0 && (
                    <div className="mt-2 text-[9px] text-[var(--yellow)]">
                      {tl.staleness_warnings.slice(0, 2).map((w, i) => <p key={i}>{w}</p>)}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </ReportCard>
      )}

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

      {(lawPack || lawValidation || supportMap) && (
        <ReportCard title="LEGAL TRACEABILITY" idx={2.6} accentBorder="var(--cyan)" citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2 text-[9px]">
              <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">
                Law Sources: {lawPack?.source_ids?.length ?? 0}
              </span>
              <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">
                Law Chunks: {lawPack?.chunk_ids?.length ?? 0}
              </span>
              <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">
                LAW Coverage: {lawValidation ? `${Math.round((lawValidation.law_pack_coverage || 0) * 100)}%` : "--"}
              </span>
              <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">
                Support Links: {supportLinkCount}
              </span>
              <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[var(--dim)]">
                Composition: {data.diagnostics?.composition_mode ?? "--"}
              </span>
            </div>

            {!!lawPack?.instruments_found?.length && (
              <div>
                <p className="mb-1 text-[9px] font-bold uppercase tracking-wider text-[var(--dim)]">Instruments</p>
                <div className="flex flex-wrap gap-1.5">
                  {lawPack.instruments_found.map((instrument) => (
                    <span key={instrument} className="rounded-full bg-[var(--accent-glow)] px-2 py-0.5 text-[10px] font-semibold text-[var(--accent)]">
                      {instrument}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {!!lawPack?.articles_found?.length && (
              <div>
                <p className="mb-1 text-[9px] font-bold uppercase tracking-wider text-[var(--dim)]">Article Hints</p>
                <div className="flex flex-wrap gap-1.5">
                  {lawPack.articles_found.slice(0, 8).map((article) => (
                    <span key={article} className="rounded-full bg-[var(--surface)] px-2 py-0.5 text-[10px] font-semibold text-[var(--text)]">
                      {article}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {lawValidation && lawValidation.law_findings_outside_pack.length > 0 && (
              <div>
                <p className="mb-1 text-[9px] font-bold uppercase tracking-wider text-[var(--dim)]">Outside-Pack Findings</p>
                <div className="space-y-1">
                  {lawValidation.law_findings_outside_pack.map((issue) => (
                    <div key={`${issue.index}-${issue.reason}`} className="rounded border border-[var(--border-color)]/50 bg-[var(--surface)] px-2.5 py-2 text-[10px] text-[var(--muted)]">
                      Finding {issue.index + 1}: {issue.reason}
                      {issue.cited && issue.cited.length > 0 ? ` (${issue.cited.join(", ")})` : ""}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </ReportCard>
      )}

      {policyAttributionSummary.length > 0 && (
        <ReportCard title="POLICY ATTRIBUTION" idx={2.8} accentBorder="var(--yellow)" citeTitleMap={citeTitleMap}>
          <div className="space-y-3">
            {policyAttributionSummary.map((item) => (
              <div key={`${item.country}-${item.attribution_level}`} className="rounded-xl border border-[var(--border-color)]/60 bg-[var(--surface)]/70 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-xs font-bold text-[var(--text)]">{item.country}</p>
                    <p className="text-[10px] uppercase tracking-wider text-[var(--dim)]">{item.attribution_level.replaceAll("_", " ")}</p>
                  </div>
                  <span className="rounded-full bg-[var(--yellow)]/15 px-2 py-1 text-[10px] font-semibold text-[var(--yellow)]">
                    {item.attribution_label}
                  </span>
                </div>

                <p className="mt-2 text-[11px] leading-relaxed text-[var(--text)]">
                  {item.required_wording}
                </p>
                <p className="mt-1 text-[10px] leading-relaxed text-[var(--muted)]">
                  {item.strength_cap}
                </p>
                <p className="mt-2 text-[10px] leading-relaxed text-[var(--dim)]">
                  {item.basis_note}
                </p>

                <div className="mt-2 flex flex-wrap gap-2 text-[9px]">
                  <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
                    Primary: {item.primary_source_count}
                  </span>
                  <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
                    Nation-authored: {item.nation_authored_source_count}
                  </span>
                  <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
                    Secondary: {item.secondary_source_count}
                  </span>
                  <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
                    Confidence: {Math.round((item.attribution_confidence || 0) * 100)}%
                  </span>
                </div>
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

      {/* Cited Sources */}
      <SourcesSection data={data} />

      {/* Annotations */}
      {runId && (
        <div className="relative overflow-hidden rounded-2xl">
          <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #8B5CF650, transparent 30%, transparent 70%, #8B5CF630)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-4 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
          <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #8B5CF640, transparent)" }} />
          <div className="flex items-center gap-2 mb-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg" style={{ background: "linear-gradient(135deg, #8B5CF625, #8B5CF608)" }}>
              <MessageSquare size={13} className="text-[#8B5CF6]" />
            </div>
            <h3 className="flex-1 text-xs font-bold tracking-[0.12em] text-[var(--muted)]">ANALYST ANNOTATIONS</h3>
            <AnnotationButton targetType="run" targetId={runId} runId={runId} onCreated={bumpAnnotations} />
          </div>
          <AnnotationList runId={runId} refreshKey={annotationKey} />
          </div>
        </div>
      )}

      {/* Diagnostics */}
      <DiagnosticsGrid data={data} />
    </div>
  );
}
