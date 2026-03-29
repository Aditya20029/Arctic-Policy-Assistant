"use client";

import { useState, useEffect } from "react";
import { motion, useMotionValue, useTransform, animate } from "framer-motion";
import { riskHex } from "@/lib/utils";

export default function RiskGauge({ score, level }: { score: number; level: string }) {
  const pct = Math.min(score * 100, 100);
  const cx = 150, cy = 120, r = 80, thick = 16;
  const halfCirc = Math.PI * r;

  const zones = [
    { p0: 0, p1: 25, fill: "#22C55E", label: "LOW" },
    { p0: 25, p1: 50, fill: "#EAB308", label: "MED" },
    { p0: 50, p1: 75, fill: "#F59E0B", label: "HIGH" },
    { p0: 75, p1: 100, fill: "#EF4444", label: "CRIT" },
  ];

  const semiPath = `M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`;
  const activeColor = riskHex(score);

  const motionPct = useMotionValue(0);
  useTransform(motionPct, [0, 100], [180, 0]);
  const [displayPct, setDisplayPct] = useState(0);

  useEffect(() => {
    const ctrl = animate(motionPct, pct, {
      duration: 1.2,
      ease: [0.4, 0, 0.2, 1],
      onUpdate: (v) => setDisplayPct(Math.round(v)),
    });
    return () => ctrl.stop();
  }, [pct, motionPct]);

  const needleLen = r - 18;

  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.9 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.6, ease: [0.4, 0, 0.2, 1] }}
      className="flex justify-center"
    >
      <svg viewBox="0 0 300 190" className="w-full max-w-[280px]" role="img" aria-label="Risk assessment gauge">
        <defs>
          <filter id="needleShadow" x="-50%" y="-50%" width="200%" height="200%">
            <feDropShadow dx="0" dy="1" stdDeviation="3" floodColor={activeColor} floodOpacity="0.5" />
          </filter>
          <filter id="gaugeGlow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          <radialGradient id="centerGlow" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor={activeColor} stopOpacity="0.3" />
            <stop offset="100%" stopColor={activeColor} stopOpacity="0" />
          </radialGradient>
        </defs>

        {/* Background track */}
        <path d={semiPath} fill="none" stroke="rgba(255,255,255,.06)" strokeWidth={thick + 8} strokeLinecap="round" />

        {/* Colored arc bands */}
        {zones.map((z, i) => {
          const gap = 3;
          const d = halfCirc * (z.p1 - z.p0) / 100 - gap;
          const off = halfCirc * z.p0 / 100 + gap / 2;
          return (
            <motion.path
              key={`band-${i}`}
              d={semiPath}
              fill="none"
              stroke={z.fill}
              strokeWidth={thick}
              strokeLinecap="round"
              strokeDasharray={`${d} ${halfCirc - d}`}
              strokeDashoffset={`-${off}`}
              initial={{ opacity: 0 }}
              animate={{ opacity: 0.85 }}
              transition={{ delay: 0.1 * i, duration: 0.4 }}
            />
          );
        })}

        {/* Zone labels inside the arc */}
        {zones.map((z) => {
          const midPct = (z.p0 + z.p1) / 2;
          const a = Math.PI * (1 - midPct / 100);
          const lx = cx + (r + 18) * Math.cos(a);
          const ly = cy - (r + 18) * Math.sin(a);
          return (
            <text key={z.label} x={lx} y={ly + 3} textAnchor="middle"
              fontSize="7" fontWeight="700" fill={z.fill} opacity="0.5"
              style={{ letterSpacing: "0.08em" }}>{z.label}</text>
          );
        })}

        {/* Tick marks at zone boundaries */}
        {[0, 25, 50, 75, 100].map((p) => {
          const a = Math.PI * (1 - p / 100);
          const ox = cx + (r + 4) * Math.cos(a), oy = cy - (r + 4) * Math.sin(a);
          const ix = cx + (r - 4) * Math.cos(a), iy = cy - (r - 4) * Math.sin(a);
          return <line key={p} x1={ox} y1={oy} x2={ix} y2={iy} stroke="rgba(255,255,255,.15)" strokeWidth="1" strokeLinecap="round" />;
        })}

        {/* Center glow */}
        <circle cx={cx} cy={cy} r="24" fill="url(#centerGlow)" />

        {/* Arrow needle — uses SVG transform (framer-motion rotate breaks in SVG) */}
        <motion.g
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.3, duration: 0.4 }}
        >
          <g transform={`rotate(${(pct / 100) * 180 - 180}, ${cx}, ${cy})`}>
            <polygon
              points={`${cx + needleLen},${cy} ${cx + 10},${cy - 3.5} ${cx + 10},${cy + 3.5}`}
              fill={activeColor}
              filter="url(#needleShadow)"
            />
            <line x1={cx} y1={cy} x2={cx + 10} y2={cy}
              stroke={activeColor} strokeWidth="2.5" strokeLinecap="round" />
          </g>
        </motion.g>

        {/* Center hub */}
        <circle cx={cx} cy={cy} r="8" fill={activeColor} filter="url(#gaugeGlow)" opacity="0.7" />
        <circle cx={cx} cy={cy} r="5.5" fill="var(--surface)" />
        <circle cx={cx} cy={cy} r="2.5" fill={activeColor} />

        {/* Score display */}
        <text x={cx} y={cy + 34} textAnchor="middle" fontSize="26" fontWeight="800"
          fill={activeColor} fontFamily="var(--font-mono)"
          style={{ filter: `drop-shadow(0 0 6px ${activeColor}30)` }}>
          {displayPct}%
        </text>
        <text x={cx} y={cy + 48} textAnchor="middle" fontSize="8" fontWeight="700"
          fill={activeColor} letterSpacing="3" opacity="0.6"
          style={{ textTransform: "uppercase" as const }}>{level.toUpperCase()}</text>

        {/* Bottom legend */}
        {[
          { label: "Low", color: "#22C55E" },
          { label: "Medium", color: "#EAB308" },
          { label: "High", color: "#F59E0B" },
          { label: "Critical", color: "#EF4444" },
        ].map((l, i) => {
          const spacing = 60;
          const startX = cx - (spacing * 1.5);
          const lx = startX + i * spacing;
          return (
            <g key={l.label}>
              <circle cx={lx - 8} cy={cy + 62} r="2.5" fill={l.color} opacity="0.5" />
              <text x={lx} y={cy + 65} fontSize="7.5" fontWeight="600" fill="var(--dim)" opacity="0.6">{l.label}</text>
            </g>
          );
        })}
      </svg>
    </motion.div>
  );
}
