"use client";

import { useState, useEffect } from "react";
import { motion, animate } from "framer-motion";

interface DonutSlice {
  label: string;
  value: number;
  color: string;
}

export default function DonutChart({ data, total }: { data: DonutSlice[]; total: number }) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [displayTotal, setDisplayTotal] = useState(0);

  useEffect(() => {
    const ctrl = animate(0, total, {
      duration: 0.8,
      ease: [0.4, 0, 0.2, 1],
      onUpdate: (v) => setDisplayTotal(Math.round(v)),
    });
    return () => ctrl.stop();
  }, [total]);

  if (total === 0) return <div className="py-8 text-center text-xs text-[var(--dim)]">No data</div>;

  const r = 62, ir = 40, cx = 80, cy = 80;
  const nonZero = data.filter((d) => d.value > 0);
  const gap = nonZero.length > 1 ? 0.04 : 0;

  // Precompute cumulative angles to avoid render-time mutation
  const sliceAngles = data.reduce<{ cumAngle: number; entries: { a1: number; a2: number; angle: number }[] }>(
    (acc, d) => {
      const angle = (d.value / total) * 2 * Math.PI;
      const a1 = acc.cumAngle + gap;
      const a2 = acc.cumAngle + angle - gap;
      acc.entries.push({ a1, a2, angle });
      acc.cumAngle += angle;
      return acc;
    },
    { cumAngle: -Math.PI / 2, entries: [] },
  ).entries;

  const slicePaths = data.map((d, i) => {
    if (d.value === 0) return null;
    const { a1, a2, angle } = sliceAngles[i];

    const isHovered = hoveredIdx === i;
    const expand = isHovered ? 4 : 0;
    const midAngle = (a1 + a2) / 2;
    const tx = expand * Math.cos(midAngle);
    const ty = expand * Math.sin(midAngle);

    if (nonZero.length === 1) {
      return (
        <g key={i}>
          <circle cx={cx} cy={cy} r={r} fill="none" stroke={d.color} strokeWidth={r - ir} strokeOpacity={0.85} />
          <circle cx={cx} cy={cy} r={r} fill="none" stroke={d.color} strokeWidth={r - ir}
            filter="url(#donutGlow)" strokeOpacity={0.2} />
        </g>
      );
    }

    const ox1 = cx + r * Math.cos(a1), oy1 = cy + r * Math.sin(a1);
    const ox2 = cx + r * Math.cos(a2), oy2 = cy + r * Math.sin(a2);
    const ix1 = cx + ir * Math.cos(a2), iy1 = cy + ir * Math.sin(a2);
    const ix2 = cx + ir * Math.cos(a1), iy2 = cy + ir * Math.sin(a1);
    const lg = angle - 2 * gap > Math.PI ? 1 : 0;
    const pathD = `M ${ox1.toFixed(2)} ${oy1.toFixed(2)} A ${r} ${r} 0 ${lg} 1 ${ox2.toFixed(2)} ${oy2.toFixed(2)} L ${ix1.toFixed(2)} ${iy1.toFixed(2)} A ${ir} ${ir} 0 ${lg} 0 ${ix2.toFixed(2)} ${iy2.toFixed(2)} Z`;

    return (
      <motion.path
        key={i}
        d={pathD}
        fill={d.color}
        fillOpacity={isHovered ? 1 : 0.85}
        initial={{ opacity: 0, scale: 0.8 }}
        animate={{
          opacity: 1,
          scale: 1,
          x: tx,
          y: ty,
          filter: isHovered ? `drop-shadow(0 0 8px ${d.color}60)` : "drop-shadow(0 0 0px transparent)",
        }}
        transition={{ duration: 0.3, delay: i * 0.08, ease: [0.4, 0, 0.2, 1] }}
        onMouseEnter={() => setHoveredIdx(i)}
        onMouseLeave={() => setHoveredIdx(null)}
        style={{ cursor: "pointer" }}
      />
    );
  });

  return (
    <div className="flex flex-col items-center gap-5 sm:flex-row sm:items-start">
      <motion.div
        initial={{ opacity: 0, rotate: -60 }}
        animate={{ opacity: 1, rotate: 0 }}
        transition={{ duration: 0.7, ease: [0.4, 0, 0.2, 1] }}
        className="relative"
      >
        <svg role="img" aria-label="Distribution chart" viewBox="0 0 160 160" width="160" className="max-w-full">
          <defs>
            <filter id="donutGlow" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation="3" result="blur" />
              <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
            </filter>
            <radialGradient id="donutCenter" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.06" />
              <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
            </radialGradient>
          </defs>

          {/* Center gradient */}
          <circle cx={cx} cy={cy} r={ir - 2} fill="url(#donutCenter)" />

          {slicePaths}

          {/* Center text */}
          <text x={cx} y={cy - 2} textAnchor="middle" fontSize="22" fontWeight="800"
            fill="var(--text)" fontFamily="var(--font-mono)"
            style={{ filter: "drop-shadow(0 0 4px rgba(59,130,246,0.15))" }}>
            {displayTotal}
          </text>
          <text x={cx} y={cy + 12} textAnchor="middle" fontSize="8" fontWeight="600"
            fill="var(--dim)" letterSpacing="1" style={{ textTransform: "uppercase" as const }}>
            TOTAL
          </text>
        </svg>
      </motion.div>

      <div className="flex flex-col gap-2">
        {data.map((d, i) => {
          const pct = total ? ((d.value / total) * 100).toFixed(0) : "0";
          const isHovered = hoveredIdx === i;
          return (
            <motion.div
              key={d.label}
              className="flex items-center gap-2.5 rounded-lg px-2 py-1 text-[11px] transition-colors"
              style={{
                background: isHovered ? `${d.color}10` : "transparent",
                cursor: "pointer",
              }}
              onMouseEnter={() => setHoveredIdx(i)}
              onMouseLeave={() => setHoveredIdx(null)}
              initial={{ opacity: 0, x: -8 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: 0.3 + i * 0.06 }}
            >
              <span className="h-2.5 w-2.5 rounded-full" style={{
                background: d.color,
                boxShadow: isHovered ? `0 0 6px ${d.color}60` : "none",
              }} />
              <span className="font-medium text-[var(--muted)]">{d.label}</span>
              <span className="ml-auto font-mono font-bold" style={{ color: d.color }}>{pct}%</span>
              <span className="font-mono text-[13px] text-[var(--dim)]">({d.value})</span>
            </motion.div>
          );
        })}
      </div>
    </div>
  );
}
