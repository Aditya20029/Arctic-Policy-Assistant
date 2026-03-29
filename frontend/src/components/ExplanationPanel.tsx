"use client";

/**
 * Items 24 + 27 + 28: Explanation Panel, Attribution Controls, Provenance Badges
 *
 * ExplanationPanel: Expandable panel showing confidence decomposition,
 * abstention decisions, and evidence provenance for each finding.
 *
 * AttributionControls: Toggles for filtering report content by
 * source type (primary/secondary) and confidence threshold.
 *
 * ProvenanceBadge: Visual badge showing the evidence quality behind a finding.
 */

import { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  ShieldCheck,
  Building,
  Microscope,
  Newspaper,
  Layers,
  AlertTriangle,
  UserCheck,
  Info,
  Filter,
  Eye,
  EyeOff,
} from "lucide-react";

/* ── Provenance Badge (Item 28) ── */

type BadgeType =
  | "official_primary"
  | "official_adjacent"
  | "analytical"
  | "news_reporting"
  | "mixed_sources"
  | "insufficient"
  | "overridden";

const BADGE_CONFIG: Record<BadgeType, { label: string; color: string; Icon: React.ElementType }> = {
  official_primary: { label: "Official", color: "bg-green-100 text-green-800 border-green-300", Icon: ShieldCheck },
  official_adjacent: { label: "Gov Adjacent", color: "bg-blue-100 text-blue-800 border-blue-300", Icon: Building },
  analytical: { label: "Analysis", color: "bg-yellow-100 text-yellow-800 border-yellow-300", Icon: Microscope },
  news_reporting: { label: "News", color: "bg-orange-100 text-orange-800 border-orange-300", Icon: Newspaper },
  mixed_sources: { label: "Mixed", color: "bg-gray-100 text-gray-700 border-gray-300", Icon: Layers },
  insufficient: { label: "Weak Evidence", color: "bg-red-100 text-red-800 border-red-300", Icon: AlertTriangle },
  overridden: { label: "Override", color: "bg-purple-100 text-purple-800 border-purple-300", Icon: UserCheck },
};

export function ProvenanceBadge({ type, size = "sm" }: { type: BadgeType; size?: "sm" | "md" }) {
  const config = BADGE_CONFIG[type] || BADGE_CONFIG.mixed_sources;
  const { label, color, Icon } = config;
  const sizeClass = size === "sm" ? "text-[10px] px-1.5 py-0.5" : "text-xs px-2 py-1";

  return (
    <span className={`inline-flex items-center gap-1 rounded-full border font-medium ${color} ${sizeClass}`}>
      <Icon size={size === "sm" ? 10 : 12} />
      {label}
    </span>
  );
}

/* ── Attribution Controls (Item 27) ── */

export interface AttributionFilter {
  showPrimary: boolean;
  showSecondary: boolean;
  minConfidence: number;
  showHedged: boolean;
}

export function AttributionControls({
  filter,
  onChange,
}: {
  filter: AttributionFilter;
  onChange: (f: AttributionFilter) => void;
}) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--card)] text-xs">
      <button
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left font-medium text-[var(--muted)] hover:text-[var(--text)]"
      >
        <Filter size={14} />
        <span>Attribution Filters</span>
        {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
      </button>

      {expanded && (
        <div className="space-y-2 border-t border-[var(--border)] px-3 py-2">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={filter.showPrimary}
              onChange={(e) => onChange({ ...filter, showPrimary: e.target.checked })}
              aria-label="Show primary sources"
              className="h-3 w-3"
            />
            <ShieldCheck size={12} className="text-green-600" />
            <span>Primary sources</span>
          </label>

          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={filter.showSecondary}
              onChange={(e) => onChange({ ...filter, showSecondary: e.target.checked })}
              aria-label="Show secondary sources"
              className="h-3 w-3"
            />
            <Microscope size={12} className="text-yellow-600" />
            <span>Secondary / analytical sources</span>
          </label>

          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={filter.showHedged}
              onChange={(e) => onChange({ ...filter, showHedged: e.target.checked })}
              aria-label="Show hedged findings"
              className="h-3 w-3"
            />
            <AlertTriangle size={12} className="text-orange-500" />
            <span>Show hedged findings</span>
          </label>

          <div className="flex items-center gap-2 pt-1">
            <span className="text-[var(--dim)]">Min confidence:</span>
            <input
              type="range"
              min={0}
              max={100}
              step={10}
              value={filter.minConfidence * 100}
              onChange={(e) =>
                onChange({ ...filter, minConfidence: parseInt(e.target.value) / 100 })
              }
              aria-label="Minimum confidence filter"
              className="h-1 flex-1"
            />
            <span className="w-8 text-right font-mono">{Math.round(filter.minConfidence * 100)}%</span>
          </div>
        </div>
      )}
    </div>
  );
}

/* ── Explanation Panel (Item 24) ── */

interface ConfidenceDecomposition {
  retrieval: number;
  attribution: number;
  temporal: number;
  diversity: number;
  legal_anchor: number;
  composite: number;
  weakest_dimension: string;
}

interface AbstentionDecision {
  level: string;
  reason: string;
  aspect: string;
}

export function ExplanationPanel({
  confidenceDecomp,
  abstentionDecisions,
  queryIntent,
  fairnessReport,
}: {
  confidenceDecomp?: ConfidenceDecomposition;
  abstentionDecisions?: AbstentionDecision[];
  queryIntent?: { intent: string; attribution_sensitivity: number; detected_countries: string[] };
  fairnessReport?: { fairness_score: number; imbalances: string[] };
}) {
  const [expanded, setExpanded] = useState(false);

  const hasContent = confidenceDecomp || abstentionDecisions?.length || queryIntent;
  if (!hasContent) return null;

  return (
    <div className="rounded-lg border border-[var(--border)] bg-[var(--card)]">
      <button
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs font-medium text-[var(--muted)] hover:text-[var(--text)]"
      >
        <Info size={14} />
        <span>Analysis Explanation</span>
        {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
      </button>

      {expanded && (
        <div className="space-y-3 border-t border-[var(--border)] px-3 py-2 text-xs">
          {/* Query Intent */}
          {queryIntent && (
            <div>
              <h4 className="font-semibold text-[var(--text)]">Query Classification</h4>
              <p className="text-[var(--muted)]">
                Intent: <span className="font-mono">{queryIntent.intent}</span> ·
                Attribution sensitivity: <span className="font-mono">{(queryIntent.attribution_sensitivity * 100).toFixed(0)}%</span>
              </p>
              {queryIntent.detected_countries.length > 0 && (
                <p className="text-[var(--dim)]">
                  Countries: {queryIntent.detected_countries.join(", ")}
                </p>
              )}
            </div>
          )}

          {/* Confidence Decomposition */}
          {confidenceDecomp && (
            <div>
              <h4 className="font-semibold text-[var(--text)]">Confidence Breakdown</h4>
              <div className="mt-1 space-y-1">
                {(["retrieval", "attribution", "temporal", "diversity", "legal_anchor"] as const).map((dim) => {
                  const val = confidenceDecomp[dim];
                  const isWeakest = confidenceDecomp.weakest_dimension === dim;
                  return (
                    <div key={dim} className="flex items-center gap-2">
                      <span className={`w-24 ${isWeakest ? "text-red-500 font-semibold" : "text-[var(--muted)]"}`}>
                        {dim.replace("_", " ")}
                      </span>
                      <div className="flex-1 h-1.5 rounded-full bg-[var(--border)]">
                        <div
                          className={`h-full rounded-full ${val >= 0.7 ? "bg-green-500" : val >= 0.4 ? "bg-yellow-500" : "bg-red-500"}`}
                          style={{ width: `${val * 100}%` }}
                        />
                      </div>
                      <span className="w-8 text-right font-mono text-[10px]">{(val * 100).toFixed(0)}%</span>
                    </div>
                  );
                })}
                <p className="text-[var(--dim)] mt-1">
                  Composite: <span className="font-mono font-semibold">{(confidenceDecomp.composite * 100).toFixed(0)}%</span>
                  {confidenceDecomp.weakest_dimension && (
                    <> · Weakest: <span className="text-red-500">{confidenceDecomp.weakest_dimension.replace("_", " ")}</span></>
                  )}
                </p>
              </div>
            </div>
          )}

          {/* Abstention Decisions */}
          {abstentionDecisions && abstentionDecisions.length > 0 && (
            <div>
              <h4 className="font-semibold text-[var(--text)]">Evidence Sufficiency</h4>
              {abstentionDecisions.map((d, i) => (
                <div key={i} className={`mt-1 flex items-start gap-2 ${d.level === "ABSTAIN" ? "text-red-600" : d.level === "HEDGE" ? "text-yellow-600" : "text-green-600"}`}>
                  {d.level === "ABSTAIN" ? <EyeOff size={12} className="mt-0.5" /> : d.level === "HEDGE" ? <AlertTriangle size={12} className="mt-0.5" /> : <Eye size={12} className="mt-0.5" />}
                  <span>
                    <strong>{d.level}</strong>: {d.reason}
                    {d.aspect && <span className="text-[var(--dim)]"> ({d.aspect})</span>}
                  </span>
                </div>
              ))}
            </div>
          )}

          {/* Fairness Report */}
          {fairnessReport && fairnessReport.imbalances.length > 0 && (
            <div>
              <h4 className="font-semibold text-[var(--text)]">Evidence Balance</h4>
              <p className="text-[var(--muted)]">
                Fairness score: <span className="font-mono">{(fairnessReport.fairness_score * 100).toFixed(0)}%</span>
              </p>
              {fairnessReport.imbalances.map((imb, i) => (
                <p key={i} className="text-yellow-600 text-[10px]">⚠ {imb}</p>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
