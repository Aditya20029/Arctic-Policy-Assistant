"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { riskHex } from "@/lib/utils";
import type { RiskDimension } from "@/lib/api";

export default function RadarChart({ dimensions }: { dimensions: RiskDimension[] }) {
  const n = dimensions.length;
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  if (n < 3) return null;
  const cx = 170, cy = 170, maxR = 100;
  const levels = 5;

  const dataPoints = dimensions.map((d, i) => {
    const angle = (2 * Math.PI * i / n) - Math.PI / 2;
    const dr = maxR * Math.min(d.score, 1);
    return {
      x: cx + dr * Math.cos(angle),
      y: cy + dr * Math.sin(angle),
      angle,
      color: riskHex(d.score),
      ...d,
    };
  });

  const dataPolygon = dataPoints.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const zeroPolygon = dataPoints.map(() => `${cx},${cy}`).join(" ");

  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.9 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
      className="flex justify-center"
    >
      <svg viewBox="0 0 340 340" width="320" className="max-w-full" role="img" aria-label="Risk dimensions radar chart">
        <defs>
          <radialGradient id="radarFill" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="#3B82F6" stopOpacity="0.25" />
            <stop offset="100%" stopColor="#22D3EE" stopOpacity="0.05" />
          </radialGradient>
          <filter id="radarGlow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          <filter id="dotGlow" x="-100%" y="-100%" width="300%" height="300%">
            <feGaussianBlur stdDeviation="2" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
        </defs>

        {/* Grid polygons with gradient opacity */}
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
              stroke="var(--chart-grid)"
              strokeWidth="1"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: lev * 0.06, duration: 0.3 }}
            />
          );
        })}

        {/* Level labels */}
        {Array.from({ length: levels }, (_, lev) => {
          const lr = (maxR / levels) * (lev + 1);
          const pctLabel = ((lev + 1) * (100 / levels)).toFixed(0);
          return (
            <text key={`lbl-${lev}`} x={cx + 4} y={cy - lr + 3}
              fontSize="7" fill="var(--dim)" fontFamily="var(--font-mono)" opacity="0.5">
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
              stroke="var(--chart-grid)" strokeWidth="1" />
          );
        })}

        {/* Animated data polygon with glow */}
        <motion.polygon
          initial={{ points: zeroPolygon, opacity: 0 }}
          animate={{ points: dataPolygon, opacity: 1 }}
          transition={{ duration: 0.8, delay: 0.2, ease: [0.4, 0, 0.2, 1] }}
          fill="url(#radarFill)"
          stroke="#3B82F6"
          strokeWidth="2"
          strokeLinejoin="round"
          filter="url(#radarGlow)"
        />

        {/* Second polygon stroke for glow effect */}
        <motion.polygon
          initial={{ points: zeroPolygon, opacity: 0 }}
          animate={{ points: dataPolygon, opacity: 0.3 }}
          transition={{ duration: 0.8, delay: 0.2, ease: [0.4, 0, 0.2, 1] }}
          fill="none"
          stroke="#22D3EE"
          strokeWidth="1"
          strokeLinejoin="round"
          strokeDasharray="4 4"
        />

        {/* Data dots + Labels */}
        {dataPoints.map((p, i) => {
          const lx = cx + (maxR + 22) * Math.cos(p.angle);
          const ly = cy + (maxR + 22) * Math.sin(p.angle);
          const anchor = Math.abs(Math.cos(p.angle)) < 0.3 ? "middle" : Math.cos(p.angle) > 0 ? "start" : "end";
          const capLabel = p.name.charAt(0).toUpperCase() + p.name.slice(1);
          const isHovered = hoveredIdx === i;

          return (
            <g key={i}
              onMouseEnter={() => setHoveredIdx(i)}
              onMouseLeave={() => setHoveredIdx(null)}
              style={{ cursor: "pointer" }}
            >
              {/* Hover glow ring */}
              {isHovered && (
                <circle cx={p.x.toFixed(1)} cy={p.y.toFixed(1)} r="12"
                  fill={`${p.color}15`} stroke={p.color} strokeWidth="1" strokeOpacity="0.3" />
              )}

              <motion.circle
                initial={{ r: 0 }}
                animate={{ r: isHovered ? 6 : 4 }}
                transition={{ delay: 0.4 + i * 0.06, duration: 0.3 }}
                cx={p.x.toFixed(1)} cy={p.y.toFixed(1)}
                fill={p.color} stroke="var(--surface)" strokeWidth="2"
                filter={isHovered ? "url(#dotGlow)" : undefined}
              />

              <text x={lx.toFixed(1)} y={(ly + 3).toFixed(1)} textAnchor={anchor}
                fontSize="9" fontWeight="600" fill="var(--muted)"
                style={{ letterSpacing: "-0.02em" }}>
                {capLabel}
              </text>
              <text x={lx.toFixed(1)} y={(ly + 14).toFixed(1)} textAnchor={anchor}
                fontSize="10" fontWeight="700" fill={p.color}
                fontFamily="var(--font-mono)">
                {(p.score * 100).toFixed(0)}%
              </text>
            </g>
          );
        })}
      </svg>
    </motion.div>
  );
}
