"use client";

import { useState, useEffect } from "react";
import { motion, useMotionValue, useTransform, animate } from "framer-motion";
import { riskHex } from "@/lib/utils";

export default function RiskGauge({ score, level }: { score: number; level: string }) {
  const pct = Math.min(score * 100, 100);
  const cx = 130, cy = 110, r = 85, thick = 14;
  const halfCirc = Math.PI * r;

  const zones = [
    { p0: 0, p1: 25, fill: "#22C55E", label: "Low" },
    { p0: 25, p1: 50, fill: "#EAB308", label: "Medium" },
    { p0: 50, p1: 75, fill: "#F59E0B", label: "High" },
    { p0: 75, p1: 100, fill: "#EF4444", label: "Critical" },
  ];

  const semiPath = `M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`;
  const activeColor = riskHex(score);

  // Animated needle
  const motionPct = useMotionValue(0);
  const needleRotation = useTransform(motionPct, [0, 100], [180, 0]);

  // Animated counter
  const [displayPct, setDisplayPct] = useState(0);

  useEffect(() => {
    const ctrl = animate(motionPct, pct, {
      duration: 1.2,
      ease: [0.4, 0, 0.2, 1],
      onUpdate: (v) => setDisplayPct(Math.round(v)),
    });
    return () => ctrl.stop();
  }, [pct, motionPct]);

  const needleLen = r - 12;

  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.85 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.6, ease: [0.4, 0, 0.2, 1] }}
      className="flex justify-center"
    >
      <svg viewBox="0 0 260 185" width="300" className="max-w-full">
        <defs>
          <filter id="needleShadow" x="-50%" y="-50%" width="200%" height="200%">
            <feDropShadow dx="0" dy="1" stdDeviation="4" floodColor={activeColor} floodOpacity="0.6" />
          </filter>
          <filter id="gaugeGlow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="6" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          <filter id="softGlow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="3" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          {zones.map((z, i) => (
            <linearGradient key={`grad-${i}`} id={`zoneGrad${i}`} x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stopColor={z.fill} stopOpacity="0.6" />
              <stop offset="100%" stopColor={z.fill} stopOpacity="1" />
            </linearGradient>
          ))}
          <radialGradient id="centerGlow" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor={activeColor} stopOpacity="0.4" />
            <stop offset="100%" stopColor={activeColor} stopOpacity="0" />
          </radialGradient>
        </defs>

        {/* Outer glow rings */}
        {zones.map((z, i) => {
          const d = halfCirc * (z.p1 - z.p0) / 100;
          const off = halfCirc * z.p0 / 100;
          return (
            <path key={`glow-${i}`} d={semiPath} fill="none" stroke={z.fill} strokeOpacity="0.12"
              strokeWidth={thick + 20} strokeLinecap="butt"
              strokeDasharray={`${d} ${halfCirc}`} strokeDashoffset={`-${off}`} />
          );
        })}

        {/* Gradient bands */}
        {zones.map((z, i) => {
          const d = halfCirc * (z.p1 - z.p0) / 100;
          const off = halfCirc * z.p0 / 100;
          return (
            <motion.path
              key={`band-${i}`}
              d={semiPath}
              fill="none"
              stroke={`url(#zoneGrad${i})`}
              strokeWidth={thick}
              strokeLinecap="butt"
              strokeDasharray={`${d - 2} ${halfCirc - d + 2}`}
              strokeDashoffset={`-${off}`}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: 0.1 * i, duration: 0.4 }}
            />
          );
        })}

        {/* Subtle tick marks */}
        {[0, 25, 50, 75, 100].map((p) => {
          const a = Math.PI * (1 - p / 100);
          const ox = cx + (r + 8) * Math.cos(a), oy = cy - (r + 8) * Math.sin(a);
          const ix = cx + (r - 1) * Math.cos(a), iy = cy - (r - 1) * Math.sin(a);
          return <line key={p} x1={ox} y1={oy} x2={ix} y2={iy} stroke="rgba(255,255,255,.2)" strokeWidth="1.5" strokeLinecap="round" />;
        })}

        {/* Zone labels */}
        {zones.map((z) => {
          const midPct = (z.p0 + z.p1) / 2;
          const a = Math.PI * (1 - midPct / 100);
          const lx = cx + (r + 24) * Math.cos(a);
          const ly = cy - (r + 24) * Math.sin(a);
          const anchor = midPct < 30 ? "end" : midPct > 70 ? "start" : "middle";
          return (
            <text key={z.label} x={lx} y={ly + 3} textAnchor={anchor}
              fontSize="7.5" fontWeight="600" fill={z.fill} opacity="0.6"
              style={{ letterSpacing: "0.05em", textTransform: "uppercase" as const }}>{z.label}</text>
          );
        })}

        {/* Center glow */}
        <circle cx={cx} cy={cy} r="30" fill="url(#centerGlow)" />

        {/* Animated needle group */}
        <motion.g
          style={{ originX: `${cx}px`, originY: `${cy}px`, rotate: needleRotation }}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.2, duration: 0.4 }}
        >
          <line
            x1={cx} y1={cy}
            x2={cx + needleLen} y2={cy}
            stroke={activeColor}
            strokeWidth="2.5"
            strokeLinecap="round"
            filter="url(#needleShadow)"
          />
          <circle cx={cx + needleLen} cy={cy} r="3" fill={activeColor} filter="url(#softGlow)" />
        </motion.g>

        {/* Center hub */}
        <circle cx={cx} cy={cy} r="10" fill={activeColor} filter="url(#gaugeGlow)" opacity="0.8" />
        <circle cx={cx} cy={cy} r="7" fill="var(--surface)" />
        <circle cx={cx} cy={cy} r="3.5" fill={activeColor} />

        {/* Animated score counter */}
        <text x={cx} y={cy + 38} textAnchor="middle" fontSize="30" fontWeight="800"
          fill={activeColor} fontFamily="var(--font-mono)"
          style={{ filter: `drop-shadow(0 0 8px ${activeColor}40)` }}>
          {displayPct}%
        </text>
        <text x={cx} y={cy + 53} textAnchor="middle" fontSize="9" fontWeight="700"
          fill={activeColor} letterSpacing="3" opacity="0.7"
          style={{ textTransform: "uppercase" as const }}>{level.toUpperCase()}</text>

        {/* Bottom legend */}
        {[
          { x: cx - 75, label: "Low", color: "#22C55E" },
          { x: cx - 25, label: "Medium", color: "#EAB308" },
          { x: cx + 25, label: "High", color: "#F59E0B" },
          { x: cx + 75, label: "Critical", color: "#EF4444" },
        ].map((l) => (
          <g key={l.label}>
            <circle cx={l.x - 12} cy={cy + 66} r="3" fill={l.color} opacity="0.6" />
            <text x={l.x - 5} y={cy + 69} fontSize="8" fontWeight="600" fill={l.color} opacity="0.5">{l.label}</text>
          </g>
        ))}
      </svg>
    </motion.div>
  );
}
