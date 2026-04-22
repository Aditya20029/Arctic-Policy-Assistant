"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { Clock, AlertTriangle } from "lucide-react";
import type { PolicyTimeline as PolicyTimelineType } from "@/lib/api";

const STATE_COLORS: Record<string, string> = {
  current: "#22C55E",
  historical: "#6B7280",
  transitional: "#EAB308",
  unclear: "rgba(59,130,246,0.5)",
};

const DOMAIN_COLORS: Record<string, string> = {
  military: "#EF4444",
  maritime: "#3B82F6",
  diplomatic: "#8B5CF6",
  environmental: "#22C55E",
  economic: "#F59E0B",
  scientific: "#22D3EE",
  security: "#F97316",
  governance: "#A855F7",
};

function getDomainColor(domain: string): string {
  const d = domain.toLowerCase();
  for (const [key, color] of Object.entries(DOMAIN_COLORS)) {
    if (d.includes(key)) return color;
  }
  return "#6B7280";
}

export default function PolicyTimeline({ timelines }: { timelines?: Record<string, PolicyTimelineType> }) {
  const [hoveredEntry, setHoveredEntry] = useState<{ country: string; idx: number } | null>(null);

  if (!timelines || Object.keys(timelines).length === 0) return null;

  const countries = Object.entries(timelines)
    .filter(([, t]) => t.entries.length > 0)
    .sort(([a], [b]) => a.localeCompare(b));

  if (countries.length === 0) return null;

  // Find year range across all entries
  const allYears = countries.flatMap(([, t]) =>
    t.entries.map((e) => e.published_year || (e.effective_date ? new Date(e.effective_date).getFullYear() : null)).filter(Boolean)
  ) as number[];

  if (allYears.length === 0) return null;

  const minYear = Math.min(...allYears) - 1;
  const maxYear = Math.max(...allYears) + 1;
  const yearSpan = maxYear - minYear || 1;

  const ROW_H = 52;
  const PAD_L = 100;
  const PAD_R = 20;
  const PAD_T = 30;
  const W = 700;
  const chartW = W - PAD_L - PAD_R;
  const H = PAD_T + countries.length * ROW_H + 30;

  const yearToX = (year: number) => PAD_L + ((year - minYear) / yearSpan) * chartW;

  // Generate tick marks
  const tickStep = yearSpan > 30 ? 10 : yearSpan > 15 ? 5 : yearSpan > 6 ? 2 : 1;
  const ticks: number[] = [];
  for (let y = Math.ceil(minYear / tickStep) * tickStep; y <= maxYear; y += tickStep) ticks.push(y);

  return (
    <div className="rounded-xl border border-[var(--border-color)] bg-[var(--surface)] p-4">
      <div className="flex items-center gap-2 mb-3">
        <Clock size={14} className="text-[var(--accent)]" />
        <h3 className="text-[11px] font-bold tracking-wider uppercase text-[var(--muted)]">
          Policy Timeline ({countries.length} countries)
        </h3>
      </div>

      <div className="overflow-x-auto">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full" style={{ minWidth: 500 }} role="img" aria-label="Policy timeline">
          {/* Year axis ticks */}
          {ticks.map((y) => (
            <g key={y}>
              <line x1={yearToX(y)} y1={PAD_T - 5} x2={yearToX(y)} y2={H - 20} stroke="var(--border-color)" strokeWidth={0.5} strokeDasharray="3 3" />
              <text x={yearToX(y)} y={PAD_T - 10} textAnchor="middle" fill="var(--dim)" fontSize={9} fontWeight={600}>{y}</text>
            </g>
          ))}

          {/* Country rows */}
          {countries.map(([country, timeline], ci) => {
            const y = PAD_T + ci * ROW_H + ROW_H / 2;
            const entries = timeline.entries
              .filter((e) => e.published_year || e.effective_date)
              .sort((a, b) => (a.published_year || 0) - (b.published_year || 0));

            return (
              <g key={country}>
                {/* Row background */}
                {ci % 2 === 0 && (
                  <rect x={0} y={PAD_T + ci * ROW_H} width={W} height={ROW_H} fill="var(--surface2)" opacity={0.3} rx={4} />
                )}

                {/* Country label */}
                <text x={PAD_L - 8} y={y + 4} textAnchor="end" fill="var(--text)" fontSize={10} fontWeight={700}>
                  {country}
                </text>

                {/* Timeline line */}
                <motion.line
                  x1={PAD_L}
                  y1={y}
                  x2={W - PAD_R}
                  y2={y}
                  stroke="var(--border-color)"
                  strokeWidth={1}
                  initial={{ pathLength: 0 }}
                  animate={{ pathLength: 1 }}
                  transition={{ duration: 0.6, delay: ci * 0.1 }}
                />

                {/* Staleness warnings */}
                {timeline.staleness_warnings.length > 0 && (
                  <g transform={`translate(${W - PAD_R + 4}, ${y - 5})`}>
                    <title>{timeline.staleness_warnings.join("; ")}</title>
                    <AlertTriangle size={10} color="var(--yellow)" />
                  </g>
                )}

                {/* Entry nodes */}
                {entries.map((entry, ei) => {
                  const entryYear = entry.published_year || (entry.effective_date ? new Date(entry.effective_date).getFullYear() : null);
                  if (!entryYear) return null;
                  const cx = yearToX(entryYear);
                  const isHovered = hoveredEntry?.country === country && hoveredEntry?.idx === ei;
                  const color = STATE_COLORS[entry.policy_state] || STATE_COLORS.unclear;
                  const domainColor = getDomainColor(entry.domain);

                  return (
                    <g key={ei}
                      onMouseEnter={() => setHoveredEntry({ country, idx: ei })}
                      onMouseLeave={() => setHoveredEntry(null)}
                      style={{ cursor: "pointer" }}
                    >
                      {/* Node */}
                      <motion.circle
                        cx={cx}
                        cy={y}
                        r={isHovered ? 7 : entry.is_current ? 6 : 4.5}
                        fill={color}
                        stroke={domainColor}
                        strokeWidth={entry.is_current ? 2 : 1}
                        initial={{ scale: 0, opacity: 0 }}
                        animate={{ scale: 1, opacity: 1 }}
                        transition={{ delay: ci * 0.1 + ei * 0.05, duration: 0.3 }}
                      />

                      {/* Current indicator ring */}
                      {entry.is_current && (
                        <circle cx={cx} cy={y} r={10} fill="none" stroke={color} strokeWidth={0.5} opacity={0.4} />
                      )}

                      {/* Supersession arrow */}
                      {entry.supersedes_source_id && (() => {
                        const prevIdx = entries.findIndex((e) => e.source_id === entry.supersedes_source_id);
                        if (prevIdx < 0) return null;
                        const prevEntry = entries[prevIdx];
                        const prevYear = prevEntry.published_year || (prevEntry.effective_date ? new Date(prevEntry.effective_date).getFullYear() : null);
                        if (!prevYear) return null;
                        const px = yearToX(prevYear);
                        return (
                          <motion.line
                            x1={px + 5}
                            y1={y - 3}
                            x2={cx - 5}
                            y2={y - 3}
                            stroke={color}
                            strokeWidth={1}
                            strokeDasharray="3 2"
                            markerEnd="url(#arrowhead)"
                            initial={{ pathLength: 0 }}
                            animate={{ pathLength: 1 }}
                            transition={{ delay: ci * 0.1 + ei * 0.05 + 0.2, duration: 0.4 }}
                          />
                        );
                      })()}

                      {/* Tooltip */}
                      {isHovered && (
                        <foreignObject x={cx - 100} y={y - 60} width={200} height={50}>
                          <div className="rounded-lg bg-[var(--tooltip-bg)] border border-[var(--tooltip-border)] p-1.5 text-center shadow-lg pointer-events-none">
                            <p className="text-[11px] font-bold text-[var(--text)] leading-tight truncate">{entry.title}</p>
                            <p className="text-[8px] text-[var(--muted)]">
                              {entryYear} &bull; {entry.policy_state} &bull; {entry.domain}
                            </p>
                          </div>
                        </foreignObject>
                      )}
                    </g>
                  );
                })}
              </g>
            );
          })}

          {/* Arrow marker definition */}
          <defs>
            <marker id="arrowhead" markerWidth="6" markerHeight="4" refX="5" refY="2" orient="auto">
              <polygon points="0 0, 6 2, 0 4" fill="var(--dim)" />
            </marker>
          </defs>
        </svg>
      </div>

      {/* Legend */}
      <div className="flex flex-wrap gap-3 mt-2 px-1">
        {Object.entries(STATE_COLORS).map(([state, color]) => (
          <div key={state} className="flex items-center gap-1">
            <div className="h-2.5 w-2.5 rounded-full" style={{ background: color }} />
            <span className="text-[11px] text-[var(--muted)] capitalize">{state}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
