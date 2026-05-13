"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { riskHex } from "@/lib/utils";
import type { RiskDimension } from "@/lib/api";

export default function RadarChart({ dimensions }: { dimensions: RiskDimension[] }) {
  const n = dimensions.length;
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  if (n < 3) return null;

  // Expanded layout — generous padding so labels never overlap the chart
  const svgW = 520, svgH = 520;
  const cx = svgW / 2, cy = svgH / 2;
  const maxR = 160; // much larger radar area
  const levels = 5;
  const labelOffset = 42; // distance from outer ring to label text

  const dataPoints = dimensions.map((d, i) => {
    const angle = (2 * Math.PI * i / n) - Math.PI / 2;
    const dr = maxR * Math.min(d.score, 1);
    return {
      x: cx + dr * Math.cos(angle),
      y: cy + dr * Math.sin(angle),
      lx: cx + (maxR + labelOffset) * Math.cos(angle),
      ly: cy + (maxR + labelOffset) * Math.sin(angle),
      angle,
      color: riskHex(d.score),
      bandColor: d.band === "red" ? "#EF4444" : d.band === "amber" ? "#EAB308" : "#22C55E",
      ...d,
    };
  });

  const dataPolygon = dataPoints.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const zeroPolygon = dataPoints.map(() => `${cx},${cy}`).join(" ");

  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.92 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
      className="flex flex-col items-center"
    >
      <svg viewBox={`0 0 ${svgW} ${svgH}`} className="w-full max-w-[480px]" role="img" aria-label="Risk dimensions radar chart">
        <defs>
          <radialGradient id="radarFill" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="#818CF8" stopOpacity="0.55" />
            <stop offset="50%" stopColor="#6366F1" stopOpacity="0.35" />
            <stop offset="100%" stopColor="#22D3EE" stopOpacity="0.15" />
          </radialGradient>
          <radialGradient id="radarBg" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="#6366F1" stopOpacity="0.08" />
            <stop offset="70%" stopColor="#1E1B4B" stopOpacity="0.05" />
            <stop offset="100%" stopColor="transparent" stopOpacity="0" />
          </radialGradient>
          <filter id="radarGlow" x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur stdDeviation="8" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          <filter id="dotGlow" x="-100%" y="-100%" width="300%" height="300%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
        </defs>

        {/* Background circle for contrast */}
        <circle cx={cx} cy={cy} r={maxR + 20} fill="url(#radarBg)" />
        <circle cx={cx} cy={cy} r={maxR + 20} fill="none" stroke="#6366F1" strokeWidth="0.5" strokeOpacity="0.12" />

        {/* Grid polygons */}
        {Array.from({ length: levels }, (_, lev) => {
          const lr = (maxR / levels) * (lev + 1);
          const pts = Array.from({ length: n }, (_, i) => {
            const angle = (2 * Math.PI * i / n) - Math.PI / 2;
            return `${(cx + lr * Math.cos(angle)).toFixed(1)},${(cy + lr * Math.sin(angle)).toFixed(1)}`;
          }).join(" ");
          return (
            <motion.polygon
              key={lev}
              points={pts}
              fill="none"
              stroke="#94A3B8"
              strokeWidth={lev === levels - 1 ? "1.8" : "1"}
              strokeOpacity={lev === levels - 1 ? 0.45 : 0.18}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: lev * 0.06, duration: 0.3 }}
            />
          );
        })}

        {/* Level labels — along the top axis */}
        {Array.from({ length: levels }, (_, lev) => {
          const lr = (maxR / levels) * (lev + 1);
          const pctLabel = ((lev + 1) * (100 / levels)).toFixed(0);
          return (
            <text key={`lbl-${lev}`} x={cx + 6} y={cy - lr + 4}
              fontSize="10" fill="#94A3B8" fontFamily="var(--font-mono)" opacity="0.6">
              {pctLabel}%
            </text>
          );
        })}

        {/* Axis lines */}
        {dimensions.map((_, i) => {
          const angle = (2 * Math.PI * i / n) - Math.PI / 2;
          const ex = cx + maxR * Math.cos(angle);
          const ey = cy + maxR * Math.sin(angle);
          return (
            <line key={i} x1={cx} y1={cy} x2={ex.toFixed(1)} y2={ey.toFixed(1)}
              stroke="#94A3B8" strokeWidth="1" strokeOpacity="0.2" />
          );
        })}

        {/* Animated data polygon with glow */}
        <motion.polygon
          initial={{ points: zeroPolygon, opacity: 0 }}
          animate={{ points: dataPolygon, opacity: 1 }}
          transition={{ duration: 0.8, delay: 0.2, ease: [0.4, 0, 0.2, 1] }}
          fill="url(#radarFill)"
          stroke="#818CF8"
          strokeWidth="3"
          strokeLinejoin="round"
          filter="url(#radarGlow)"
        />

        {/* Secondary glow polygon */}
        <motion.polygon
          initial={{ points: zeroPolygon, opacity: 0 }}
          animate={{ points: dataPolygon, opacity: 0.25 }}
          transition={{ duration: 0.8, delay: 0.2, ease: [0.4, 0, 0.2, 1] }}
          fill="none"
          stroke="#A5B4FC"
          strokeWidth="1.5"
          strokeLinejoin="round"
          strokeDasharray="5 5"
        />

        {/* Data dots + Labels — well spaced outside the chart */}
        {dataPoints.map((p, i) => {
          const anchor = Math.abs(Math.cos(p.angle)) < 0.25 ? "middle" : Math.cos(p.angle) > 0 ? "start" : "end";
          const capLabel = (p.dime_fil_label || p.name).charAt(0).toUpperCase() + (p.dime_fil_label || p.name).slice(1);
          const isHovered = hoveredIdx === i;
          const pctText = `${(p.score * 100).toFixed(0)}%`;

          // Vertical nudge so "middle" anchored labels sit nicely
          const yOff = Math.abs(Math.sin(p.angle)) > 0.85 ? (Math.sin(p.angle) > 0 ? 8 : -4) : 0;

          return (
            <g key={i}
              onMouseEnter={() => setHoveredIdx(i)}
              onMouseLeave={() => setHoveredIdx(null)}
              style={{ cursor: "pointer" }}
            >
              {/* Connector line from dot to label */}
              <line
                x1={p.x.toFixed(1)} y1={p.y.toFixed(1)}
                x2={p.lx.toFixed(1)} y2={(p.ly + yOff).toFixed(1)}
                stroke={p.bandColor}
                strokeWidth={isHovered ? "1.2" : "0.6"}
                strokeOpacity={isHovered ? 0.5 : 0.2}
                strokeDasharray="3 3"
              />

              {/* Hover glow ring */}
              {isHovered && (
                <circle cx={p.x.toFixed(1)} cy={p.y.toFixed(1)} r="18"
                  fill={`${p.bandColor}18`} stroke={p.bandColor} strokeWidth="2" strokeOpacity="0.5" />
              )}

              {/* Data dot — large and bright */}
              <motion.circle
                initial={{ r: 0 }}
                animate={{ r: isHovered ? 9 : 7 }}
                transition={{ delay: 0.4 + i * 0.06, duration: 0.3 }}
                cx={p.x.toFixed(1)} cy={p.y.toFixed(1)}
                fill={p.bandColor} stroke="#fff" strokeWidth="2.5" strokeOpacity="0.9"
                filter="url(#dotGlow)"
              />

              {/* Dimension name */}
              <text x={p.lx.toFixed(1)} y={(p.ly + yOff).toFixed(1)} textAnchor={anchor}
                fontSize="13" fontWeight="700" fill={isHovered ? "#F1F5F9" : "#CBD5E1"}
                style={{ letterSpacing: "-0.01em", transition: "fill 0.2s" }}>
                {capLabel}
              </text>

              {/* Score percentage — colored by band, with glow */}
              <text x={p.lx.toFixed(1)} y={(p.ly + yOff + 17).toFixed(1)} textAnchor={anchor}
                fontSize="14" fontWeight="800" fill={p.bandColor}
                fontFamily="var(--font-mono)"
                style={{ filter: `drop-shadow(0 0 6px ${p.bandColor}80)` }}>
                {pctText}
              </text>

              {/* Band indicator dot next to label */}
              <circle
                cx={anchor === "start" ? Number(p.lx.toFixed(1)) - 10 : anchor === "end" ? Number(p.lx.toFixed(1)) + 10 : Number(p.lx.toFixed(1))}
                cy={Number((p.ly + yOff - 4).toFixed(1))}
                r="3"
                fill={p.bandColor}
                opacity={0.7}
              />
            </g>
          );
        })}

        {/* Center marker */}
        <circle cx={cx} cy={cy} r="3" fill="#6366F1" opacity="0.4" />
        <circle cx={cx} cy={cy} r="6" fill="none" stroke="#6366F1" strokeWidth="0.8" opacity="0.2" />
      </svg>

      {/* Bottom legend for bands */}
      <div className="mt-2 flex items-center gap-5 text-[10px] font-semibold text-[var(--dim)]">
        {[
          { color: "#22C55E", label: "Low Risk" },
          { color: "#EAB308", label: "Moderate" },
          { color: "#EF4444", label: "High Risk" },
        ].map((item) => (
          <div key={item.label} className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: item.color, boxShadow: `0 0 5px ${item.color}30` }} />
            {item.label}
          </div>
        ))}
      </div>
    </motion.div>
  );
}
