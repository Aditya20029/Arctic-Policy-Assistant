"use client";

import { ExternalLink } from "lucide-react";
import type { ScenarioResult, Citation } from "@/lib/api";
import ReportCard from "./ReportCard";
import AnnotationButton from "./AnnotationButton";
import AnnotationList from "./AnnotationList";

export function ViolationsSection({ data, runId, annotationKey, onAnnotationCreated }: { data: ScenarioResult; runId?: string; annotationKey?: number; onAnnotationCreated?: () => void }) {
  const violations = data.violations_by_country || {};
  const total = Object.values(violations).reduce((s, v) => s + v.length, 0);
  if (total === 0) return null;

  return (
    <ReportCard title={`CONTESTED LEGAL POSITIONS (${total})`} idx={12} accentBorder="var(--orange)" copyKey="violations" data={data} citeTitleMap={{}}>
      {Object.entries(violations).map(([country, viols]) => (
        <div key={country} className="mb-3">
          <p className="mb-1 text-xs font-bold text-[var(--red)]">{country}</p>
          {viols.map((v, i) => (
            <div key={i} className="mb-1 flex items-start gap-1 border-l-2 border-[var(--red)] py-1 pl-3 text-[11px]">
              <div className="flex-1">
                <strong>{v.agency}</strong>: {(v.objective_text || "").substring(0, 100)}...
                {v.evidence_quote && (
                  <div className="mt-0.5 rounded bg-[var(--surface2)] px-2 py-1 text-[10px] italic text-[var(--dim)]">
                    &quot;{v.evidence_quote.substring(0, 200)}&quot;
                  </div>
                )}
              </div>
              <AnnotationButton targetType="conflict" targetId={`${country}-violation-${i}`} runId={runId} onCreated={onAnnotationCreated} />
            </div>
          ))}
        </div>
      ))}
      <AnnotationList targetType="conflict" runId={runId} refreshKey={annotationKey} />
    </ReportCard>
  );
}

export function StakeholdersSection({ data }: { data: ScenarioResult }) {
  const allies = data.stakeholders?.allies || [];
  const opponents = data.stakeholders?.opponents || [];
  if (allies.length === 0 && opponents.length === 0) return null;

  return (
    <ReportCard title="ALLIED AND ADVERSARY POSITIONS" idx={13} copyKey="stakeholders" data={data} citeTitleMap={{}}>
      <div className="flex flex-wrap gap-2">
        {allies.map((a, i) => (
          <span key={`a-${i}`} className="rounded-full bg-[var(--green)]/10 px-3 py-1 text-[10px] font-semibold text-[var(--green)]">
            {a.country_a} <span>&#8596;</span> {a.country_b}: {a.relationship_type}
          </span>
        ))}
        {opponents.map((a, i) => (
          <span key={`o-${i}`} className="rounded-full bg-[var(--red)]/10 px-3 py-1 text-[10px] font-semibold text-[var(--red)]">
            {a.country_a} <span>&#8596;</span> {a.country_b}: {a.relationship_type}
          </span>
        ))}
      </div>
    </ReportCard>
  );
}

export function ManifestPanel({ data }: { data: ScenarioResult }) {
  const manifest = data.source_manifest;
  if (!manifest) return null;

  const coverage = manifest.country_coverage || {};
  const gaps = data.evidence_gaps || [];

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
            <div className="font-mono text-lg font-extrabold text-[var(--accent)]">{manifest.max_evidence_year || "--"}</div>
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
                    <td className="p-1.5 font-mono text-[var(--dim)]">{info.max_year || "--"}</td>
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

export function SourcesSection({ data }: { data: ScenarioResult }) {
  const citations = data.citation_details || [];
  if (citations.length === 0) return null;

  const curated = citations.filter((c) => c.tier === "curated");
  const web = citations.filter((c) => c.tier !== "curated");

  return (
    <>
      <ReportCard title={`AUTHORITATIVE SOURCES (${curated.length})`} idx={14} citeTitleMap={{}}>
        {curated.length > 0 ? (
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {curated.map((c, i) => <SourceItem key={`${c.source_id}-${i}`} citation={c} displayNumber={i + 1} />)}
          </div>
        ) : <p className="text-xs text-[var(--dim)]">No curated sources used</p>}
      </ReportCard>
      <ReportCard title={`OPEN SOURCE INTELLIGENCE (${web.length})`} idx={15} citeTitleMap={{}}>
        {web.length > 0 ? (
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {web.map((c, i) => <SourceItem key={`${c.source_id}-w${i}`} citation={c} displayNumber={curated.length + i + 1} />)}
          </div>
        ) : <p className="text-xs text-[var(--dim)]">No web sources used</p>}
      </ReportCard>
    </>
  );
}

function SourceItem({ citation, displayNumber }: { citation: Citation; displayNumber?: number }) {
  return (
    <div className="flex items-baseline gap-2 border-b border-[var(--border-color)]/30 py-2">
      <span className="flex-shrink-0 flex items-center justify-center rounded-full bg-[var(--accent-glow)] h-5 w-5 text-[10px] font-bold text-[var(--accent)]">{displayNumber || "."}</span>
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
