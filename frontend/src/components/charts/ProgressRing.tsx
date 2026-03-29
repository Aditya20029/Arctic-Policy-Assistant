"use client";

import { useState, useEffect } from "react";
import { motion, animate } from "framer-motion";

export default function ProgressRing({ pct, color, size = 100, label }: { pct: number; color: string; size?: number; label?: string }) {
  const r = 38, cx = 50, cy = 50, thick = 7;
  const circ = 2 * Math.PI * r;
  const dash = circ * pct / 100;
  const gap = circ - dash;

  const [displayPct, setDisplayPct] = useState(0);

  useEffect(() => {
    const ctrl = animate(0, pct, {
      duration: 0.9,
      ease: [0.4, 0, 0.2, 1],
      onUpdate: (v) => setDisplayPct(Math.round(v)),
    });
    return () => ctrl.stop();
  }, [pct, color]);

  return (
    <motion.svg
      viewBox="0 0 100 100"
      width={size}
      role="img"
      aria-label="Progress indicator"
      initial={{ opacity: 0, scale: 0.85 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
    >
      <defs>
        <filter id={`ringGlow-${color.replace(/[^a-zA-Z0-9]/g, '')}`} x="-20%" y="-20%" width="140%" height="140%">
          <feGaussianBlur stdDeviation="2.5" result="blur" />
          <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
        <linearGradient id={`ringGrad-${color.replace(/[^a-zA-Z0-9]/g, '')}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="1" />
          <stop offset="100%" stopColor={color} stopOpacity="0.6" />
        </linearGradient>
      </defs>

      {/* Background track */}
      <circle cx={cx} cy={cy} r={r} fill="none" stroke="var(--chart-grid)" strokeWidth={thick} />

      {/* Glow layer */}
      <motion.circle
        cx={cx} cy={cy} r={r} fill="none" stroke={color} strokeWidth={thick + 4}
        strokeDasharray={`${dash.toFixed(1)} ${gap.toFixed(1)}`}
        strokeDashoffset={(circ * 0.25).toFixed(1)}
        strokeLinecap="round"
        strokeOpacity="0.15"
        initial={{ strokeDasharray: `0 ${circ}` }}
        animate={{ strokeDasharray: `${dash.toFixed(1)} ${gap.toFixed(1)}` }}
        transition={{ duration: 0.9, ease: [0.4, 0, 0.2, 1] }}
      />

      {/* Main progress arc */}
      <motion.circle
        cx={cx} cy={cy} r={r} fill="none"
        stroke={`url(#ringGrad-${color.replace(/[^a-zA-Z0-9]/g, '')})`}
        strokeWidth={thick}
        strokeDasharray={`${dash.toFixed(1)} ${gap.toFixed(1)}`}
        strokeDashoffset={(circ * 0.25).toFixed(1)}
        strokeLinecap="round"
        filter={`url(#ringGlow-${color.replace(/[^a-zA-Z0-9]/g, '')})`}
        initial={{ strokeDasharray: `0 ${circ}` }}
        animate={{ strokeDasharray: `${dash.toFixed(1)} ${gap.toFixed(1)}` }}
        transition={{ duration: 0.9, ease: [0.4, 0, 0.2, 1] }}
      />

      {/* Animated counter */}
      <text x={cx} y={cy + 2} textAnchor="middle" fontSize="17" fontWeight="800"
        fill={color} fontFamily="var(--font-mono)"
        style={{ filter: `drop-shadow(0 0 4px ${color}30)` }}>
        {displayPct}%
      </text>

      {label && (
        <text x={cx} y={cy + 14} textAnchor="middle" fontSize="7" fontWeight="600"
          fill="var(--dim)" letterSpacing="0.5">
          {label}
        </text>
      )}
    </motion.svg>
  );
}
