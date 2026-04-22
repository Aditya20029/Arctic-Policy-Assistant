"use client";

import { ExternalLink } from "lucide-react";
import type { ScenarioResult, Citation } from "@/lib/api";
import { safeTruncate } from "./CitationUtils";
import ReportCard from "./ReportCard";
import AnnotationButton from "./AnnotationButton";
import AnnotationList from "./AnnotationList";

const AUTHORITATIVE_PERSPECTIVES = new Set([
  "official_primary",
  "official_adjacent",
]);

type DisplayCitation = {
  citation: Citation;
  duplicateCount: number;
};

function isAuthoritativeCitation(citation: Citation): boolean {
  const perspective = (citation.source_perspective || "").toLowerCase();
  if (AUTHORITATIVE_PERSPECTIVES.has(perspective)) {
    return true;
  }

  return (
    typeof citation.authority_tier === "number"
    && citation.authority_tier > 0
    && citation.authority_tier <= 2
  );
}

function citationKindLabel(citation: Citation): string {
  const perspective = (citation.source_perspective || "").toLowerCase();
  switch (perspective) {
    case "official_primary":
      return "Official";
    case "official_adjacent":
      return "Gov Adjacent";
    case "analytical_secondary":
      return "Analysis";
    case "academic_research":
      return "Academic";
    case "news_reporting":
      return "News";
    case "opinion":
      return "Opinion";
    default:
      if (typeof citation.authority_tier === "number" && citation.authority_tier <= 2) {
        return `Tier ${citation.authority_tier}`;
      }
      return "Open Source";
  }
}

function normalizeCitationTitle(title?: string): string {
  return (title || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function normalizeCitationUrl(url?: string): string {
  return (url || "")
    .trim()
    .toLowerCase()
    .split("#", 1)[0]
    .split("?", 1)[0]
    .replace(/^https?:\/\//, "")
    .replace(/\/+$/, "");
}

function citationFamilyKey(citation: Citation): string {
  const titleKey = normalizeCitationTitle(citation.title);
  if (titleKey.length >= 12) return `title:${titleKey}`;
  const urlKey = normalizeCitationUrl(citation.url);
  if (urlKey) return `url:${urlKey}`;
  return `id:${citation.source_id}`;
}

function citationDisplayScore(citation: Citation): number {
  const perspective = (citation.source_perspective || "").toLowerCase();
  let score = 0;
  if (perspective === "official_primary") score += 50;
  else if (perspective === "official_adjacent") score += 40;
  else if (perspective === "academic_research") score += 30;
  else if (perspective === "analytical_secondary") score += 25;
  else if (perspective === "news_reporting") score += 20;
  else if (perspective === "opinion") score += 10;

  if (citation.tier === "curated") score += 15;
  else if (citation.tier === "web") score += 10;
  else if (citation.tier === "local") score += 5;

  if ((citation.url || "").startsWith("https://")) score += 2;
  if (typeof citation.authority_tier === "number") {
    score += Math.max(0, 5 - citation.authority_tier);
  }
  return score;
}

function dedupeCitationsForDisplay(citations: Citation[]): DisplayCitation[] {
  const grouped = new Map<string, DisplayCitation>();

  citations.forEach((citation) => {
    const key = citationFamilyKey(citation);
    const existing = grouped.get(key);
    if (!existing) {
      grouped.set(key, { citation, duplicateCount: 1 });
      return;
    }

    existing.duplicateCount += 1;
    if (citationDisplayScore(citation) > citationDisplayScore(existing.citation)) {
      existing.citation = citation;
    }
  });

  return Array.from(grouped.values());
}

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
                <strong>{v.agency}</strong>: {safeTruncate(v.objective_text || "", 100)}
                {v.evidence_quote && (
                  <div className="mt-0.5 rounded bg-[var(--surface2)] px-2 py-1 text-[13px] italic text-[var(--dim)]">
                    &quot;{safeTruncate(v.evidence_quote, 200)}&quot;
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
          <span key={`a-${i}`} className="rounded-full bg-[var(--green)]/10 px-3 py-1 text-[13px] font-semibold text-[var(--green)]">
            {a.country_a} <span>&#8596;</span> {a.country_b}: {a.relationship_type}
          </span>
        ))}
        {opponents.map((a, i) => (
          <span key={`o-${i}`} className="rounded-full bg-[var(--red)]/10 px-3 py-1 text-[13px] font-semibold text-[var(--red)]">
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
            <div className="text-[11px] text-[var(--dim)]">Sources Used</div>
          </div>
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold text-[var(--accent)]">{manifest.total_chunks}</div>
            <div className="text-[11px] text-[var(--dim)]">Evidence Chunks</div>
          </div>
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold text-[var(--accent)]">{manifest.max_evidence_year || "--"}</div>
            <div className="text-[11px] text-[var(--dim)]">Latest Evidence Year</div>
          </div>
          <div className="rounded-lg bg-[var(--surface2)] p-3 text-center">
            <div className="font-mono text-lg font-extrabold" style={{ color: gaps.length > 0 ? "var(--yellow)" : "var(--green)" }}>{gaps.length}</div>
            <div className="text-[11px] text-[var(--dim)]">Coverage Gaps</div>
          </div>
        </div>

        {/* Country coverage table */}
        <div>
          <div className="mb-2 text-[13px] font-bold uppercase tracking-wider text-[var(--dim)]">Coverage by Country</div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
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
            <div className="mb-2 text-[13px] font-bold uppercase tracking-wider text-[var(--yellow)]">Potential Gaps</div>
            <div className="space-y-1.5">
              {gaps.slice(0, 5).map((g, i) => (
                <div key={i} className="rounded-lg border border-[var(--yellow)]/20 bg-[var(--yellow)]/5 px-3 py-2">
                  <p className="text-[13px] font-semibold text-[var(--text)]">{g.gap_statement}</p>
                  <p className="mt-0.5 text-[11px] text-[var(--dim)]">{g.resolution_hint}</p>
                </div>
              ))}
              {gaps.length > 5 && (
                <p className="text-[11px] text-[var(--dim)]">+{gaps.length - 5} more gaps</p>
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

  const deduped = dedupeCitationsForDisplay(citations);
  const authoritative = deduped.filter(({ citation }) => citation.tier !== "web" && isAuthoritativeCitation(citation));
  const osint = deduped.filter(({ citation }) => citation.tier === "web" || !isAuthoritativeCitation(citation));
  const duplicateCollapsed = citations.length - deduped.length;
  const webPolicy = data.diagnostics?.web_policy;
  const webRetrievedSources = webPolicy?.web_source_count ?? 0;
  const webRetrievedChunks = webPolicy?.web_chunk_count ?? 0;
  const webUsed = !!webPolicy?.web_used;
  const webRequested = webPolicy?.web_requested !== false;
  const webCitedCount = deduped.filter(({ citation }) => citation.tier === "web").length;

  return (
    <>
      <ReportCard title={`AUTHORITATIVE SOURCES (${authoritative.length})`} idx={14} citeTitleMap={{}}>
        {authoritative.length > 0 ? (
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {authoritative.map(({ citation, duplicateCount }, i) => <SourceItem key={`${citation.source_id}-${i}`} citation={citation} duplicateCount={duplicateCount} displayNumber={i + 1} />)}
          </div>
        ) : <p className="text-xs text-[var(--dim)]">No curated sources used</p>}
      </ReportCard>
      <ReportCard title={`WEB / OPEN-SOURCE SOURCES (${osint.length})`} idx={15} citeTitleMap={{}}>
        <div className="mb-3 flex flex-wrap gap-1.5 text-[11px]">
          <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
            Web Requested: {webRequested ? "Yes" : "No"}
          </span>
          <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
            Web Retrieved: {webRetrievedSources} source{webRetrievedSources === 1 ? "" : "s"}
          </span>
          <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
            Web Chunks: {webRetrievedChunks}
          </span>
          <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
            Web Cited: {webCitedCount}
          </span>
          {duplicateCollapsed > 0 && (
            <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[var(--dim)]">
              Mirrors Collapsed: {duplicateCollapsed}
            </span>
          )}
        </div>
        {osint.length > 0 ? (
          <div className="max-h-56 space-y-1 overflow-y-auto">
            {osint.map(({ citation, duplicateCount }, i) => <SourceItem key={`${citation.source_id}-w${i}`} citation={citation} duplicateCount={duplicateCount} displayNumber={authoritative.length + i + 1} />)}
          </div>
        ) : (
          <p className="text-xs text-[var(--dim)]">
            {webUsed
              ? `Web retrieval ran and found ${webRetrievedSources} source${webRetrievedSources === 1 ? "" : "s"}, but none survived into the final cited source list.`
              : "No web sources used"}
          </p>
        )}
      </ReportCard>
    </>
  );
}

function SourceItem({ citation, displayNumber, duplicateCount = 1 }: { citation: Citation; displayNumber?: number; duplicateCount?: number }) {
  return (
    <div className="flex items-baseline gap-2 border-b border-[var(--border-color)]/30 py-2">
      <span className="flex-shrink-0 flex items-center justify-center rounded-full bg-[var(--accent-glow)] h-5 w-5 text-[13px] font-bold text-[var(--accent)]">{displayNumber || "."}</span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <p className="text-xs font-medium text-[var(--text)]">{citation.title || "Untitled"}</p>
          <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-[var(--dim)]">
            {citationKindLabel(citation)}
          </span>
          {citation.tier === "web" && (
            <span className="rounded bg-[var(--cyan)]/10 px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-[var(--cyan)]">
              Web
            </span>
          )}
          {duplicateCount > 1 && (
            <span className="rounded bg-[var(--surface2)] px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-[var(--dim)]">
              {duplicateCount} variants
            </span>
          )}
        </div>
        {citation.url && (
          <a href={citation.url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1 break-all text-[13px] text-[var(--cyan)] opacity-70 hover:opacity-100 transition-opacity">
            <ExternalLink size={8} /> {citation.url}
          </a>
        )}
      </div>
    </div>
  );
}
