"use client";

import { motion } from "framer-motion";

// ── Arctic nation positions (polar azimuthal projection, cx/cy in 0-400 space) ──
const COUNTRY_POSITIONS: Record<string, { x: number; y: number; label: string; flag: string }> = {
  "United States":  { x: 100, y: 140, label: "US", flag: "🇺🇸" },
  "Russia":         { x: 310, y: 120, label: "RU", flag: "🇷🇺" },
  "Canada":         { x: 120, y: 220, label: "CA", flag: "🇨🇦" },
  "Norway":         { x: 250, y: 260, label: "NO", flag: "🇳🇴" },
  "Denmark":        { x: 210, y: 290, label: "DK", flag: "🇩🇰" },
  "Finland":        { x: 280, y: 230, label: "FI", flag: "🇫🇮" },
  "Sweden":         { x: 250, y: 310, label: "SE", flag: "🇸🇪" },
  "Iceland":        { x: 170, y: 300, label: "IS", flag: "🇮🇸" },
  "China":          { x: 350, y: 300, label: "CN", flag: "🇨🇳" },
};

// Known Arctic locations for action markers
const LOCATION_COORDS: Record<string, { x: number; y: number }> = {
  "northern sea route":       { x: 300, y: 160 },
  "northwest passage":        { x: 130, y: 170 },
  "lomonosov ridge":          { x: 220, y: 130 },
  "hans island":              { x: 160, y: 200 },
  "svalbard":                 { x: 240, y: 230 },
  "barents sea":              { x: 280, y: 190 },
  "beaufort sea":             { x: 110, y: 160 },
  "bering strait":            { x: 80, y: 150 },
  "arctic ocean":             { x: 200, y: 170 },
  "north pole":               { x: 200, y: 170 },
};

function findLocationCoords(text: string): { x: number; y: number } | null {
  const lower = text.toLowerCase();
  for (const [key, coords] of Object.entries(LOCATION_COORDS)) {
    if (lower.includes(key)) return coords;
  }
  return null;
}

interface ArcticMapProps {
  countries: string[];
  actions?: { actor: string; action: string; location?: string; domain?: string }[];
  violations?: Record<string, unknown[]>;
  riskScore?: number;
  conflicts?: { country_a: string; country_b: string; severity?: string }[];
}

// eslint-disable-next-line @typescript-eslint/no-unused-vars
export default function ArcticMap({ countries, actions = [], violations = {}, riskScore = 0, conflicts = [] }: ArcticMapProps) {
  const violCountries = new Set(Object.keys(violations).filter((k) => (violations[k]?.length || 0) > 0));

  // Collect action locations
  const actionMarkers: { x: number; y: number; label: string; domain: string }[] = [];
  for (const a of actions) {
    if (a.location) {
      const coords = findLocationCoords(a.location);
      if (coords) {
        actionMarkers.push({ ...coords, label: a.location, domain: a.domain || "other" });
      }
    }
  }

  const domainColors: Record<string, string> = {
    military: "#EF4444",
    maritime: "#3B82F6",
    diplomatic: "#8B5CF6",
    environmental: "#22C55E",
    economic: "#F59E0B",
    scientific: "#22D3EE",
    other: "#6B7280",
  };

  return (
    <motion.svg
      viewBox="0 0 400 380"
      className="w-full"
      role="img"
      aria-label="Arctic region policy map"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.6 }}
    >
      <defs>
        <radialGradient id="arcticGlow" cx="50%" cy="45%" r="50%">
          <stop offset="0%" stopColor="#3B82F620" />
          <stop offset="100%" stopColor="transparent" />
        </radialGradient>
        <filter id="mapGlow">
          <feGaussianBlur stdDeviation="3" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* Background */}
      <rect width="400" height="380" fill="var(--bg)" rx="12" />

      {/* Arctic circle rings */}
      <circle cx="200" cy="185" r="140" fill="url(#arcticGlow)" stroke="var(--border-color)" strokeWidth="0.5" strokeDasharray="4 3" />
      <circle cx="200" cy="185" r="90" fill="none" stroke="var(--border-color)" strokeWidth="0.3" strokeDasharray="3 4" />
      <circle cx="200" cy="185" r="40" fill="none" stroke="var(--border-color)" strokeWidth="0.3" strokeDasharray="2 4" />

      {/* North Pole marker */}
      <circle cx="200" cy="185" r="3" fill="#3B82F640" stroke="#3B82F6" strokeWidth="0.5" />
      <text x="200" y="178" textAnchor="middle" fontSize="7" fill="var(--dim)" fontWeight="600">POLE</text>

      {/* Conflict lines */}
      {conflicts.map((c, i) => {
        const pa = COUNTRY_POSITIONS[c.country_a];
        const pb = COUNTRY_POSITIONS[c.country_b];
        if (!pa || !pb) return null;
        const sev = c.severity === "high" ? "#EF4444" : c.severity === "medium" ? "#F59E0B" : "#6B7280";
        return (
          <motion.line
            key={`conflict-${i}`}
            x1={pa.x} y1={pa.y} x2={pb.x} y2={pb.y}
            stroke={sev} strokeWidth="1.5" strokeDasharray="4 3" strokeOpacity="0.6"
            initial={{ pathLength: 0, opacity: 0 }}
            animate={{ pathLength: 1, opacity: 1 }}
            transition={{ duration: 0.8, delay: 0.3 + i * 0.1 }}
          />
        );
      })}

      {/* Country nodes */}
      {countries.map((country, ci) => {
        const pos = COUNTRY_POSITIONS[country];
        if (!pos) return null;
        const hasViol = violCountries.has(country);
        const color = hasViol ? "#EF4444" : "#22C55E";
        const r = hasViol ? 20 : 16;

        return (
          <motion.g
            key={country}
            initial={{ scale: 0, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ delay: 0.2 + ci * 0.08, duration: 0.4, ease: [0.4, 0, 0.2, 1] }}
          >
            {/* Risk ring for violation countries */}
            {hasViol && (
              <motion.circle
                cx={pos.x} cy={pos.y} r={r + 6}
                fill="none" stroke="#EF444440" strokeWidth="2"
                initial={{ r: r }}
                animate={{ r: r + 6 }}
                transition={{ duration: 1.5, repeat: Infinity, repeatType: "reverse" }}
              />
            )}
            <circle cx={pos.x} cy={pos.y} r={r} fill={`${color}15`} stroke={color} strokeWidth="1.5" />
            <text x={pos.x} y={pos.y - 4} textAnchor="middle" fontSize="12">{pos.flag}</text>
            <text x={pos.x} y={pos.y + 10} textAnchor="middle" fontSize="7" fontWeight="700" fill="var(--text)">
              {pos.label}
            </text>
          </motion.g>
        );
      })}

      {/* Action location markers */}
      {actionMarkers.map((m, i) => {
        const c = domainColors[m.domain] || "#6B7280";
        return (
          <motion.g
            key={`action-${i}`}
            initial={{ scale: 0, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ delay: 0.6 + i * 0.1, duration: 0.3 }}
          >
            {/* Pulsing ring */}
            <motion.circle
              cx={m.x} cy={m.y} r="10"
              fill={`${c}10`} stroke={c} strokeWidth="1" strokeDasharray="3 2"
              initial={{ r: 6 }}
              animate={{ r: 12 }}
              transition={{ duration: 2, repeat: Infinity, repeatType: "reverse" }}
            />
            {/* Marker dot */}
            <circle cx={m.x} cy={m.y} r="4" fill={c} filter="url(#mapGlow)" />
            <text x={m.x} y={m.y - 14} textAnchor="middle" fontSize="6.5" fontWeight="600" fill={c}>
              {m.label}
            </text>
          </motion.g>
        );
      })}

      {/* Legend */}
      <g transform="translate(8, 345)">
        <text x="0" y="0" fontSize="7" fontWeight="700" fill="var(--dim)">LEGEND:</text>
        <circle cx="50" cy="-3" r="4" fill="#22C55E15" stroke="#22C55E" strokeWidth="1" />
        <text x="58" y="0" fontSize="6.5" fill="var(--muted)">Compliant</text>
        <circle cx="100" cy="-3" r="4" fill="#EF444415" stroke="#EF4444" strokeWidth="1" />
        <text x="108" y="0" fontSize="6.5" fill="var(--muted)">Violation</text>
        <circle cx="152" cy="-3" r="3" fill="#3B82F6" />
        <text x="159" y="0" fontSize="6.5" fill="var(--muted)">Action</text>
        <line x1="190" y1="-3" x2="208" y2="-3" stroke="#F59E0B" strokeWidth="1.5" strokeDasharray="3 2" />
        <text x="212" y="0" fontSize="6.5" fill="var(--muted)">Conflict</text>
      </g>
    </motion.svg>
  );
}
