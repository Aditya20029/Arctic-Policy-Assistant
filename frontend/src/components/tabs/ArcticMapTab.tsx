"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Globe2, AlertTriangle, Shield, Target, ChevronDown, X, Layers, ZoomIn, ZoomOut, ExternalLink } from "lucide-react";
import { useTheme } from "next-themes";
import { useAppStore } from "@/lib/store";
import { riskHex } from "@/lib/utils";
import type { ScenarioResult, Assessment } from "@/lib/api";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { escHtml } from "@/lib/utils";

// ── Arctic nation coordinates (lat/lng) ──
const COUNTRY_GEO: Record<string, { lat: number; lng: number; label: string; flag: string; fullName: string }> = {
  "United States": { lat: 64.2, lng: -152.5, label: "US", flag: "🇺🇸", fullName: "United States" },
  "US":            { lat: 64.2, lng: -152.5, label: "US", flag: "🇺🇸", fullName: "United States" },
  "Russia":        { lat: 66.5, lng: 94.0, label: "RU", flag: "🇷🇺", fullName: "Russia" },
  "Canada":        { lat: 62.0, lng: -106.3, label: "CA", flag: "🇨🇦", fullName: "Canada" },
  "Norway":        { lat: 71.0, lng: 8.0, label: "NO", flag: "🇳🇴", fullName: "Norway" },
  "Denmark":       { lat: 72.0, lng: -42.0, label: "DK", flag: "🇩🇰", fullName: "Denmark" },
  "Finland":       { lat: 64.0, lng: 30.0, label: "FI", flag: "🇫🇮", fullName: "Finland" },
  "Sweden":        { lat: 61.0, lng: 16.0, label: "SE", flag: "🇸🇪", fullName: "Sweden" },
  "Iceland":       { lat: 65.0, lng: -19.0, label: "IS", flag: "🇮🇸", fullName: "Iceland" },
  "China":         { lat: 40.0, lng: 116.4, label: "CN", flag: "🇨🇳", fullName: "China" },
  "UK":            { lat: 55.4, lng: -3.4, label: "UK", flag: "🇬🇧", fullName: "United Kingdom" },
};

// ── Known Arctic locations ──
const LOCATION_GEO: Record<string, { lat: number; lng: number }> = {
  "northern sea route":  { lat: 72.0, lng: 120.0 },
  "northwest passage":   { lat: 74.0, lng: -95.0 },
  "lomonosov ridge":     { lat: 88.0, lng: 140.0 },
  "hans island":         { lat: 80.8, lng: -66.5 },
  "svalbard":            { lat: 78.2, lng: 15.6 },
  "barents sea":         { lat: 75.0, lng: 38.0 },
  "beaufort sea":        { lat: 72.0, lng: -137.0 },
  "bering strait":       { lat: 65.8, lng: -169.0 },
  "arctic ocean":        { lat: 85.0, lng: 0.0 },
  "north pole":          { lat: 90.0, lng: 0.0 },
  "greenland":           { lat: 72.0, lng: -42.0 },
  "kara sea":            { lat: 74.0, lng: 71.0 },
  "laptev sea":          { lat: 76.0, lng: 126.0 },
  "east siberian sea":   { lat: 73.0, lng: 160.0 },
  "chukchi sea":         { lat: 70.0, lng: -171.0 },
  "norwegian sea":       { lat: 67.0, lng: 2.0 },
  "davis strait":        { lat: 67.0, lng: -58.0 },
  "hudson bay":          { lat: 60.0, lng: -85.0 },
  "franz josef land":    { lat: 80.7, lng: 52.6 },
  "novaya zemlya":       { lat: 74.0, lng: 56.0 },
  "murmansk":            { lat: 68.9, lng: 33.1 },
};

function findLocationGeo(text: string): { lat: number; lng: number } | null {
  const lower = text.toLowerCase();
  for (const [key, coords] of Object.entries(LOCATION_GEO)) {
    if (lower.includes(key)) return coords;
  }
  return null;
}

// ── Bezier arc between points (arcs northward through Arctic, never crosses antimeridian) ──
function arcBetweenPoints(lat1: number, lng1: number, lat2: number, lng2: number, n = 40): [number, number][] {
  const midLng = (lng1 + lng2) / 2;
  const lngSpan = Math.abs(lng2 - lng1);
  // Northward bulge proportional to distance, capped near pole
  const bulge = Math.min(lngSpan * 0.12, 22);
  const midLat = Math.min(Math.max(lat1, lat2) + bulge, 88);
  const points: [number, number][] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    const lat = (1 - t) * (1 - t) * lat1 + 2 * (1 - t) * t * midLat + t * t * lat2;
    const lng = (1 - t) * (1 - t) * lng1 + 2 * (1 - t) * t * midLng + t * t * lng2;
    points.push([lat, lng]);
  }
  return points;
}

// ── Domain colors ──
const DOMAIN_COLORS: Record<string, string> = {
  military: "#EF4444",
  maritime: "#3B82F6",
  diplomatic: "#8B5CF6",
  environmental: "#22C55E",
  economic: "#F59E0B",
  scientific: "#22D3EE",
  other: "#6B7280",
};

// ── Country stats computation ──
interface CountryStats {
  satisfied: number;
  conflict: number;
  notRelevant: number;
  insufficient: number;
  total: number;
  violations: number;
  topAgencies: string[];
  avgConfidence: number;
}

function computeCountryStats(
  country: string,
  assessments: Assessment[],
  violations: Record<string, unknown[]>,
): CountryStats {
  const ca = assessments.filter((a) => a.country === country);
  const agencies: Record<string, number> = {};
  let confSum = 0;

  const stats: CountryStats = {
    satisfied: 0, conflict: 0, notRelevant: 0, insufficient: 0,
    total: ca.length, violations: 0, topAgencies: [], avgConfidence: 0,
  };

  ca.forEach((a) => {
    if (a.verdict === "SATISFIED") stats.satisfied++;
    else if (a.verdict === "CONFLICT") stats.conflict++;
    else if (a.verdict === "NOT_RELEVANT") stats.notRelevant++;
    else stats.insufficient++;
    confSum += a.confidence || 0;
    const ag = a.agency || "Unknown";
    agencies[ag] = (agencies[ag] || 0) + 1;
  });

  stats.avgConfidence = ca.length ? confSum / ca.length : 0;
  stats.violations = (violations[country] as unknown[] || []).length;
  stats.topAgencies = Object.entries(agencies)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([name]) => name);

  return stats;
}

// ═══════════════════════════════════════════════════
// Main Component
// ═══════════════════════════════════════════════════
function ArcticMapTab() {
  const { scenarioData } = useAppStore();

  if (!scenarioData) {
    return (
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6 }}
        className="flex flex-col items-center justify-center py-28 text-center"
      >
        <motion.div
          initial={{ scale: 0.8, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
          className="mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-[#06B6D4] via-[var(--accent)] to-[#8B5CF6] shadow-xl shadow-[#06B6D4]/20"
        >
          <Globe2 size={28} className="text-white" />
        </motion.div>
        <motion.h2
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.2 }}
          className="text-xl font-extrabold tracking-tight"
          style={{ background: "linear-gradient(135deg, var(--text) 0%, #06B6D4 50%, var(--accent) 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}
        >
          Arctic Geopolitical Map
        </motion.h2>
        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="mt-2 text-sm text-[var(--muted)] max-w-md">
          Run a scenario analysis to visualize country assessments, conflict zones, and action locations on the interactive Arctic map.
        </motion.p>
      </motion.div>
    );
  }

  return <ArcticMapView data={scenarioData} />;
}

// Export with SSR disabled to prevent hydration errors with Leaflet
export default dynamic(() => Promise.resolve(ArcticMapTab), { ssr: false });

// ═══════════════════════════════════════════════════
// Map View (separated to avoid Leaflet SSR issues)
// ═══════════════════════════════════════════════════
function ArcticMapView({ data }: { data: ScenarioResult }) {
  const mapRef = useRef<L.Map | null>(null);
  const mapContainerRef = useRef<HTMLDivElement>(null);
  const tileRef = useRef<L.TileLayer | null>(null);
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme !== "light";
  const [selectedCountry, setSelectedCountry] = useState<string | null>(null);
  const [showConflicts, setShowConflicts] = useState(true);
  const [showActions, setShowActions] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [panelOpen, setPanelOpen] = useState(true);
  const [expandedConflicts, setExpandedConflicts] = useState<Set<number>>(new Set());
  const [scenarioExpanded, setScenarioExpanded] = useState(false);

  const assessments = useMemo(() => data.assessments || [], [data.assessments]);
  const conflicts = useMemo(() => data.structured_conflicts || [], [data.structured_conflicts]);
  const violations = useMemo(() => data.violations_by_country || {}, [data.violations_by_country]);
  const actions = useMemo(() => data.parsed_actions || [], [data.parsed_actions]);
  const countries = useMemo(() => data.diagnostics?.countries || [], [data.diagnostics?.countries]);
  const risk = data.risk;

  // Build citation lookup maps
  const citeTitleMap: Record<string, string> = {};
  const citeUrlMap: Record<string, string> = {};
  (data.citation_details || []).forEach((c) => {
    citeTitleMap[c.source_id] = c.title || "";
    if (c.url) citeUrlMap[c.source_id] = c.url;
  });

  // Compute per-country stats
  const countryStats = useMemo(() => {
    const stats: Record<string, CountryStats> = {};
    countries.forEach((c) => {
      stats[c] = computeCountryStats(c, assessments, violations);
    });
    return stats;
  }, [countries, assessments, violations]);

  // Action markers with geo coordinates
  const actionMarkers = useMemo(() => {
    return actions
      .map((a) => {
        if (!a.location) return null;
        const coords = findLocationGeo(a.location);
        if (!coords) return null;
        return { ...coords, label: a.location, domain: a.domain || "other", actor: a.actor, action: a.action };
      })
      .filter(Boolean) as { lat: number; lng: number; label: string; domain: string; actor: string; action: string }[];
  }, [actions]);

  // Initialize Leaflet map
  useEffect(() => {
    const container = mapContainerRef.current;
    if (!container) return;

    // Clean up prior Leaflet instance (React strict-mode double-mount safety)
    if (mapRef.current) { mapRef.current.remove(); mapRef.current = null; }
    delete (container as unknown as Record<string, unknown>)._leaflet_id;

    const map = L.map(container, {
      center: [72, 0],
      zoom: 3,
      minZoom: 2,
      maxZoom: 8,
      zoomControl: false,
      attributionControl: false,
      worldCopyJump: false,
      maxBounds: [[-85, -200], [90, 200]],
      maxBoundsViscosity: 1.0,
    });

    // Tile layer — swapped by theme effect below
    tileRef.current = L.tileLayer(
      "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png",
      { subdomains: "abcd", maxZoom: 19 },
    ).addTo(map);

    // Arctic Circle line
    const arcticCirclePoints: L.LatLngExpression[] = [];
    for (let lng = -180; lng <= 180; lng += 2) {
      arcticCirclePoints.push([66.56, lng]);
    }
    L.polyline(arcticCirclePoints, {
      color: "#3B82F680",
      weight: 1.5,
      dashArray: "8 6",
    }).addTo(map);

    // North Pole marker (small, subtle)
    L.circleMarker([90, 0], {
      radius: 3,
      fillColor: "#3B82F6",
      fillOpacity: 0.15,
      color: "#3B82F6",
      weight: 0.5,
      opacity: 0.3,
    }).addTo(map).bindTooltip("North Pole", {
      permanent: false,
      direction: "bottom",
      className: "arctic-tooltip",
    });

    mapRef.current = map;

    // ResizeObserver to handle container sizing after dynamic import
    const observer = new ResizeObserver(() => {
      if (mapRef.current === map) map.invalidateSize();
    });
    observer.observe(container);

    // Fallback: force correct view after layout settles
    const timerId = setTimeout(() => {
      if (mapRef.current === map) {
        map.invalidateSize();
        map.setView([72, 0], 3);
      }
    }, 250);

    return () => {
      clearTimeout(timerId);
      observer.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Swap tile layer when theme changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const url = isDark
      ? "https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png"
      : "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png";
    if (tileRef.current) map.removeLayer(tileRef.current);
    tileRef.current = L.tileLayer(url, { subdomains: "abcd", maxZoom: 19 }).addTo(map);
    setTimeout(() => map.invalidateSize(), 50);
  }, [isDark]);

  // Add/update country markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const layerGroup = L.layerGroup().addTo(map);

    countries.forEach((country) => {
      const geo = COUNTRY_GEO[country];
      if (!geo) return;

      const stats = countryStats[country];
      if (!stats) return;

      const hasViolations = stats.violations > 0 || stats.conflict > 0;
      const primaryColor = hasViolations ? "#EF4444" : "#22C55E";
      const compliancePct = stats.total > 0 ? Math.round((stats.satisfied / stats.total) * 100) : 0;

      // Outer pulse ring for violation countries
      if (hasViolations) {
        const pulseIcon = L.divIcon({
          className: "",
          html: `<div class="arctic-pulse-ring" style="--pulse-color: ${primaryColor}"></div>`,
          iconSize: [50, 50],
          iconAnchor: [25, 25],
        });
        L.marker([geo.lat, geo.lng], { icon: pulseIcon, interactive: false }).addTo(layerGroup);
      }

      // Main country marker
      const size = hasViolations ? 38 : 32;
      const markerIcon = L.divIcon({
        className: "",
        html: `
          <div class="arctic-country-marker ${selectedCountry === country ? "arctic-marker-selected" : ""}"
               style="--marker-color: ${primaryColor}; width: ${size}px; height: ${size}px;">
            <span class="arctic-marker-flag">${escHtml(geo.flag)}</span>
            <span class="arctic-marker-label">${escHtml(geo.label)}</span>
            ${hasViolations ? `<span class="arctic-marker-badge" style="background: #EF4444;">${Number(stats.violations || stats.conflict)}</span>` : ""}
          </div>
          ${showLabels ? `<div class="arctic-marker-name">${escHtml(geo.fullName)}</div>` : ""}
        `,
        iconSize: [size, size + 18],
        iconAnchor: [size / 2, size / 2],
      });

      const marker = L.marker([geo.lat, geo.lng], { icon: markerIcon }).addTo(layerGroup);

      // Popup content
      const popupHtml = `
        <div class="arctic-popup">
          <div class="arctic-popup-header" style="border-color: ${primaryColor}40;">
            <span class="arctic-popup-flag">${escHtml(geo.flag)}</span>
            <div>
              <div class="arctic-popup-title">${escHtml(geo.fullName)}</div>
              <div class="arctic-popup-subtitle">${Number(stats.total)} objectives assessed</div>
            </div>
          </div>
          <div class="arctic-popup-stats">
            <div class="arctic-popup-stat">
              <div class="arctic-popup-stat-value" style="color: #22C55E;">${Number(stats.satisfied)}</div>
              <div class="arctic-popup-stat-label">Compliant</div>
            </div>
            <div class="arctic-popup-stat">
              <div class="arctic-popup-stat-value" style="color: #EF4444;">${Number(stats.conflict)}</div>
              <div class="arctic-popup-stat-label">Violations</div>
            </div>
            <div class="arctic-popup-stat">
              <div class="arctic-popup-stat-value" style="color: #3B82F6;">${Number(compliancePct)}%</div>
              <div class="arctic-popup-stat-label">Compliance</div>
            </div>
            <div class="arctic-popup-stat">
              <div class="arctic-popup-stat-value" style="color: #F59E0B;">${Math.round(stats.avgConfidence * 100)}%</div>
              <div class="arctic-popup-stat-label">Confidence</div>
            </div>
          </div>
          ${stats.topAgencies.length > 0 ? `
            <div class="arctic-popup-agencies">
              <div class="arctic-popup-agencies-title">Key Agencies</div>
              ${stats.topAgencies.map((ag) => `<span class="arctic-popup-agency-tag">${escHtml(ag)}</span>`).join("")}
            </div>
          ` : ""}
        </div>
      `;

      marker.bindPopup(popupHtml, {
        className: "arctic-popup-container",
        maxWidth: 320,
        minWidth: 260,
      });

      marker.on("click", () => {
        setSelectedCountry(country);
      });
    });

    return () => {
      layerGroup.clearLayers();
      map.removeLayer(layerGroup);
    };
  }, [countries, countryStats, selectedCountry, showLabels]);

  // Add conflict lines
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !showConflicts) return;

    const layerGroup = L.layerGroup().addTo(map);

    conflicts.forEach((c) => {
      const geoA = COUNTRY_GEO[c.country_a];
      const geoB = COUNTRY_GEO[c.country_b];
      if (!geoA || !geoB) return;

      const confLabel = c.conflict_confidence_label || "";
      const sevColor = c.severity === "high" ? "#EF4444" : c.severity === "medium" ? "#F59E0B" : "#6B7280";
      // Modulate opacity by evidence confidence
      const opacity = confLabel === "Confirmed" ? 0.85 : confLabel === "Tentative" ? 0.55 : 0.35;
      const weight = c.severity === "high" ? 2.5 : c.severity === "medium" ? 2 : 1.5;
      const dashArray = confLabel === "Confirmed" ? "12 4" : confLabel === "Tentative" ? "8 6" : "4 8";

      const arcPoints = arcBetweenPoints(geoA.lat, geoA.lng, geoB.lat, geoB.lng, 40);

      // Dark mode glow: wider semi-transparent line underneath
      if (isDark) {
        L.polyline(arcPoints, {
          color: sevColor,
          weight: weight + 6,
          dashArray: undefined,
          opacity: opacity * 0.15,
          interactive: false,
        }).addTo(layerGroup);
      }

      const line = L.polyline(
        arcPoints,
        { color: sevColor, weight, dashArray, opacity: isDark ? Math.min(opacity * 1.3, 0.95) : opacity },
      ).addTo(layerGroup);

      const confBadge = confLabel ? `<div style="margin-top:3px;font-size:9px;font-weight:700;color:${confLabel === "Confirmed" ? "#EF4444" : confLabel === "Tentative" ? "#F59E0B" : "#6B7280"}">${escHtml(confLabel)}${c.conflict_confidence != null ? ` (${Math.round(c.conflict_confidence * 100)}%)` : ""}</div>` : "";
      const balanceBadge = c.evidence_balance ? `<div style="font-size:9px;opacity:0.7;margin-top:1px;">${escHtml(c.evidence_balance)} evidence</div>` : "";

      line.bindTooltip(
        `<div class="arctic-conflict-tooltip">
          <div style="font-weight:700;margin-bottom:2px;">${escHtml(c.country_a)} ↔ ${escHtml(c.country_b)}</div>
          <div style="color:${sevColor};font-weight:600;text-transform:uppercase;font-size:10px;">${escHtml(c.severity || "")} tension</div>
          ${confBadge}${balanceBadge}
          <div style="font-size:11px;margin-top:4px;opacity:0.85;">${escHtml((c.description?.substring(0, 120) || c.tension_type || ""))}${(c.description?.length || 0) > 120 ? "…" : ""}</div>
        </div>`,
        { sticky: true, className: "arctic-tooltip" },
      );
    });

    return () => {
      layerGroup.clearLayers();
      map.removeLayer(layerGroup);
    };
  }, [conflicts, showConflicts, isDark]);

  // Add action location markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !showActions) return;

    const layerGroup = L.layerGroup().addTo(map);

    actionMarkers.filter((m) => m.lat <= 85).forEach((m) => {
      const color = DOMAIN_COLORS[m.domain] || "#6B7280";

      const actionIcon = L.divIcon({
        className: "",
        html: `
          <div class="arctic-action-marker" style="--action-color: ${color};">
            <div class="arctic-action-dot"></div>
            <div class="arctic-action-ring"></div>
          </div>
          <div class="arctic-action-label" style="color: ${color};">${escHtml(m.label)}</div>
        `,
        iconSize: [24, 24],
        iconAnchor: [12, 12],
      });

      L.marker([m.lat, m.lng], { icon: actionIcon })
        .addTo(layerGroup)
        .bindTooltip(m.label, { className: "arctic-tooltip", direction: "top", offset: [0, -10] })
        .bindPopup(
          `<div class="arctic-popup">
            <div class="arctic-popup-header" style="border-color: ${color}40;">
              <div>
                <div class="arctic-popup-title">${escHtml(m.label)}</div>
                <div class="arctic-popup-subtitle" style="color: ${color}; text-transform: capitalize;">${escHtml(m.domain)} domain</div>
              </div>
            </div>
            <div style="padding: 8px 12px; font-size: 12px; color: #CBD5E1;">
              <div style="margin-bottom: 4px;"><strong>Actor:</strong> ${escHtml(m.actor)}</div>
              <div><strong>Action:</strong> ${escHtml(m.action)}</div>
            </div>
          </div>`,
          { className: "arctic-popup-container", maxWidth: 300 },
        );
    });

    return () => {
      layerGroup.clearLayers();
      map.removeLayer(layerGroup);
    };
  }, [actionMarkers, showActions]);

  // Helper to fly to country
  const flyToCountry = (country: string) => {
    const geo = COUNTRY_GEO[country];
    if (geo && mapRef.current) {
      mapRef.current.flyTo([geo.lat, geo.lng], 5, { duration: 1.2 });
      setSelectedCountry(country);
    }
  };

  const riskScore = Math.round((risk?.overall_score || 0) * 100);
  const riskLevel = (risk?.overall || "N/A").toUpperCase();

  return (
    <div className="mx-auto max-w-[1440px] space-y-4">
      {/* ── Header Stats Bar ── */}
      <motion.div
        initial={{ opacity: 0, y: -12 }}
        animate={{ opacity: 1, y: 0 }}
        className="flex flex-wrap items-center gap-3"
      >
        {[
          { icon: <Target size={14} style={{ color: riskHex(risk?.overall_score || 0) }} />, text: <><span className="text-xs font-semibold text-[var(--muted)]">Risk:</span> <span className="font-mono text-sm font-bold" style={{ color: riskHex(risk?.overall_score || 0) }}>{riskScore}% {riskLevel}</span></>, hex: riskHex(risk?.overall_score || 0) },
          { icon: <Shield size={14} className="text-[#3B82F6]" />, text: <span className="text-xs font-semibold text-[var(--muted)]">{assessments.length} assessments</span>, hex: "#3B82F6" },
          { icon: <AlertTriangle size={14} className="text-[#EF4444]" />, text: <span className="text-xs font-semibold text-[var(--muted)]">{conflicts.length} tensions</span>, hex: "#EF4444" },
          { icon: <Globe2 size={14} className="text-[#22D3EE]" />, text: <span className="text-xs font-semibold text-[var(--muted)]">{countries.length} nations</span>, hex: "#22D3EE" },
        ].map((pill, pi) => (
          <div key={pi} className="relative overflow-hidden rounded-xl">
            <div className="absolute inset-0 rounded-xl opacity-40" style={{ padding: "1px", background: `linear-gradient(135deg, ${pill.hex}40, transparent 50%, ${pill.hex}20)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
            <div className="relative flex items-center gap-2 px-4 py-2 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.6)" }}>
              {pill.icon}{pill.text}
            </div>
          </div>
        ))}
      </motion.div>

      {/* ── Map + Side Panel ── */}
      <div className="relative flex gap-4" style={{ height: "calc(100vh - 240px)", minHeight: 500 }}>
        {/* Map Container */}
        <motion.div
          initial={{ opacity: 0, scale: 0.98 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.5 }}
          className="relative flex-1 overflow-hidden rounded-2xl"
          style={{ border: "1px solid var(--border-color)", boxShadow: "var(--card-shadow)" }}
        >
          <div ref={mapContainerRef} className="h-full w-full" style={{ background: isDark ? "#0F172A" : "#f8fafc" }} />

          {/* Map Controls Overlay */}
          <div className="absolute left-3 top-3 z-[1000] flex flex-col gap-2">
            <button
              onClick={() => mapRef.current?.zoomIn()}
              className="arctic-map-btn"
              title="Zoom In"
            >
              <ZoomIn size={16} />
            </button>
            <button
              onClick={() => mapRef.current?.zoomOut()}
              className="arctic-map-btn"
              title="Zoom Out"
            >
              <ZoomOut size={16} />
            </button>
            <button
              onClick={() => mapRef.current?.flyTo([72, 0], 3, { duration: 1 })}
              className="arctic-map-btn"
              title="Reset View"
            >
              <Globe2 size={16} />
            </button>
          </div>

          {/* Layer Toggle Overlay */}
          <div className="absolute right-3 top-3 z-[1000] flex flex-col gap-1.5">
            <button
              onClick={() => setShowConflicts(!showConflicts)}
              className={`arctic-map-btn ${showConflicts ? "arctic-map-btn-active" : ""}`}
              title="Toggle Conflict Lines"
            >
              <AlertTriangle size={14} />
              <span className="text-[10px]">Tensions</span>
            </button>
            <button
              onClick={() => setShowActions(!showActions)}
              className={`arctic-map-btn ${showActions ? "arctic-map-btn-active" : ""}`}
              title="Toggle Action Markers"
            >
              <Target size={14} />
              <span className="text-[10px]">Actions</span>
            </button>
            <button
              onClick={() => setShowLabels(!showLabels)}
              className={`arctic-map-btn ${showLabels ? "arctic-map-btn-active" : ""}`}
              title="Toggle Labels"
            >
              <Layers size={14} />
              <span className="text-[10px]">Labels</span>
            </button>
          </div>

          {/* Legend */}
          <div className="absolute bottom-3 left-3 z-[1000] rounded-xl px-3 py-2 backdrop-blur-md"
            style={{ background: isDark ? "#0F172AE6" : "#ffffffee", border: `1px solid ${isDark ? "#1E293B" : "#e2e8f0"}` }}>
            <div className="mb-1.5 text-[9px] font-bold uppercase tracking-widest" style={{ color: isDark ? "#94a3b8" : "#64748b" }}>Legend</div>
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              <LegendItem color="#22C55E" label="Compliant" />
              <LegendItem color="#EF4444" label="Violation" />
              <LegendItem color="#F59E0B" dashed label="Med. Tension" />
              <LegendItem color="#EF4444" dashed label="High Tension" />
              <LegendItem color="#3B82F6" dot label="Action" />
              <LegendItem color="#3B82F680" dashed label="Arctic Circle" />
            </div>
          </div>

          {/* Scenario Summary Overlay */}
          {data.scenario_summary && (
            <div className={`absolute bottom-3 right-3 z-[1000] rounded-xl px-3 py-2 backdrop-blur-md ${scenarioExpanded ? "max-w-[340px]" : "max-w-[220px]"}`}
              style={{ background: isDark ? "#0F172AE6" : "#ffffffee", border: `1px solid ${isDark ? "#1E293B" : "#e2e8f0"}`, transition: "max-width 0.2s ease" }}>
              <div className="mb-1 text-[9px] font-bold uppercase tracking-widest" style={{ color: isDark ? "#94a3b8" : "#64748b" }}>Scenario</div>
              <div className="text-[10px] leading-snug" style={{ color: isDark ? "#cbd5e1" : "#334155" }}>
                {scenarioExpanded
                  ? data.scenario_summary
                  : (data.scenario_summary.length > 120 ? data.scenario_summary.substring(0, 120) : data.scenario_summary)}
                {data.scenario_summary.length > 120 && !scenarioExpanded && "… "}
                {data.scenario_summary.length > 120 && (
                  <button
                    onClick={() => setScenarioExpanded(!scenarioExpanded)}
                    className="ml-0.5 font-semibold hover:underline"
                    style={{ color: "var(--accent)", cursor: "pointer", background: "none", border: "none", padding: 0, fontSize: "10px" }}
                    aria-label={scenarioExpanded ? "Show less scenario text" : "Show more scenario text"}
                  >
                    {scenarioExpanded ? "…less" : "…more"}
                  </button>
                )}
              </div>
            </div>
          )}
        </motion.div>

        {/* ── Side Panel ── */}
        <AnimatePresence>
          {panelOpen && (
            <motion.div
              initial={{ opacity: 0, x: 20 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: 20 }}
              transition={{ duration: 0.3 }}
              className="w-[300px] flex-shrink-0 overflow-hidden rounded-2xl relative"
            >
              <div className="absolute inset-0 rounded-2xl opacity-50" style={{ padding: "1px", background: "linear-gradient(180deg, #6366F140, transparent 30%, transparent 70%, #6366F120)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
              <div className="flex h-full flex-col relative backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.7)" }}>
                {/* Panel Header */}
                <div className="flex items-center justify-between px-4 py-3" style={{ borderBottom: "1px solid rgba(255,255,255,0.06)" }}>
                  <h3 className="text-xs font-bold uppercase tracking-widest text-[var(--muted)]">
                    Country Intel
                  </h3>
                  <button onClick={() => setPanelOpen(false)} className="text-[var(--dim)] hover:text-[var(--muted)]" aria-label="Close country panel">
                    <X size={14} />
                  </button>
                </div>

                {/* Country List */}
                <div className="flex-1 overflow-y-auto p-3 space-y-2">
                  {countries.map((country) => {
                    const stats = countryStats[country];
                    const geo = COUNTRY_GEO[country];
                    if (!stats || !geo) return null;

                    const hasViolations = stats.violations > 0 || stats.conflict > 0;
                    const primaryColor = hasViolations ? "#EF4444" : "#22C55E";
                    const compliancePct = stats.total > 0 ? Math.round((stats.satisfied / stats.total) * 100) : 0;
                    const isSelected = selectedCountry === country;

                    return (
                      <motion.button
                        key={country}
                        onClick={() => flyToCountry(country)}
                        className={`w-full rounded-xl p-3 text-left transition-all duration-300 ${
                          isSelected
                            ? "ring-1"
                            : ""
                        }`}
                        style={{
                          background: isSelected ? `${primaryColor}10` : "rgba(255,255,255,0.02)",
                          border: `1px solid ${isSelected ? `${primaryColor}40` : "rgba(255,255,255,0.04)"}`,
                          boxShadow: isSelected ? `0 0 12px ${primaryColor}15` : undefined,
                        }}
                        whileHover={{ scale: 1.01 }}
                        whileTap={{ scale: 0.99 }}
                      >
                        <div className="flex items-center gap-2.5">
                          <span className="text-lg">{geo.flag}</span>
                          <div className="flex-1 min-w-0">
                            <div className="text-xs font-bold text-[var(--text)]">{geo.fullName}</div>
                            <div className="text-[10px] text-[var(--dim)]">{stats.total} objectives</div>
                          </div>
                          <div className="text-right">
                            <div className="font-mono text-sm font-bold" style={{ color: primaryColor }}>
                              {compliancePct}%
                            </div>
                            <div className="text-[9px] text-[var(--dim)]">compliance</div>
                          </div>
                        </div>

                        {/* Mini bar */}
                        <div className="mt-2 flex h-1.5 overflow-hidden rounded-full bg-[var(--bg)]">
                          {stats.satisfied > 0 && (
                            <div style={{ width: `${(stats.satisfied / stats.total) * 100}%`, background: "#22C55E" }} />
                          )}
                          {stats.conflict > 0 && (
                            <div style={{ width: `${(stats.conflict / stats.total) * 100}%`, background: "#EF4444" }} />
                          )}
                          {(stats.notRelevant + stats.insufficient) > 0 && (
                            <div style={{ width: `${((stats.notRelevant + stats.insufficient) / stats.total) * 100}%`, background: "#6B7280" }} />
                          )}
                        </div>

                        {/* Stats row */}
                        <div className="mt-2 flex gap-3 text-[9px]">
                          <span style={{ color: "#22C55E" }}>✓ {stats.satisfied}</span>
                          <span style={{ color: "#EF4444" }}>✗ {stats.conflict}</span>
                          {stats.violations > 0 && (
                            <span style={{ color: "#F59E0B" }}>⚠ {stats.violations} violations</span>
                          )}
                        </div>
                      </motion.button>
                    );
                  })}

                  {/* Conflicts Section (Evidence-Aware) */}
                  {conflicts.length > 0 && (
                    <div className="mt-4">
                      <div className="mb-2 text-[10px] font-bold uppercase tracking-widest text-[var(--dim)]">
                        Cross-Country Tensions
                      </div>
                      {conflicts.map((c, i) => {
                        const sevColor = c.severity === "high" ? "#EF4444" : c.severity === "medium" ? "#F59E0B" : "#6B7280";
                        const confLabel = c.conflict_confidence_label;
                        const confColor = confLabel === "Confirmed" ? "#EF4444" : confLabel === "Tentative" ? "#F59E0B" : "#6B7280";
                        const isLong = (c.description?.length || 0) > 100;
                        const isExpanded = expandedConflicts.has(i);
                        const toggleExpand = () => {
                          setExpandedConflicts((prev) => {
                            const next = new Set(prev);
                            if (next.has(i)) next.delete(i);
                            else next.add(i);
                            return next;
                          });
                        };
                        return (
                          <div
                            key={i}
                            className="mb-1.5 rounded-lg p-2.5"
                            style={{ background: `${sevColor}08`, border: `1px solid ${sevColor}20` }}
                          >
                            <div className="flex items-center gap-2">
                              <span className="text-[10px] font-bold" style={{ color: sevColor }}>
                                {c.severity?.toUpperCase()}
                              </span>
                              <span className="text-[10px] font-semibold text-[var(--muted)]">
                                {c.country_a} ↔ {c.country_b}
                              </span>
                              {confLabel && (
                                <span className="ml-auto text-[8px] font-bold" style={{ color: confColor }}>
                                  {confLabel === "Confirmed" ? "✓" : confLabel === "Tentative" ? "?" : "⚠"} {confLabel}
                                </span>
                              )}
                            </div>
                            <div className="mt-1 text-[10px] leading-relaxed text-[var(--dim)]">
                              {isExpanded
                                ? c.description || c.tension_type
                                : (c.description?.substring(0, 100) || c.tension_type)}
                              {isLong && !isExpanded && "… "}
                              {isLong && (
                                <button
                                  aria-expanded={isExpanded}
                                  onClick={toggleExpand}
                                  className="ml-0.5 font-semibold hover:underline"
                                  style={{ color: sevColor, cursor: "pointer", background: "none", border: "none", padding: 0, fontSize: "10px" }}
                                  aria-label={isExpanded ? "Show less conflict detail" : "Show more conflict detail"}
                                >
                                  {isExpanded ? "…less" : "…more"}
                                </button>
                              )}
                            </div>
                            {confLabel && (
                              <div className="mt-1 text-[8px] font-bold" style={{ color: confColor }}>
                                {confLabel}{c.conflict_confidence != null ? ` (${Math.round(c.conflict_confidence * 100)}%)` : ""}
                              </div>
                            )}
                            {c.citations && c.citations.length > 0 && (
                              <div className="mt-1.5 flex flex-wrap gap-1">
                                {c.citations.map((citeId, cIdx) => {
                                  const title = citeTitleMap[citeId];
                                  const url = citeUrlMap[citeId];
                                  const handleCiteClick = () => {
                                    if (!url) return;
                                    try {
                                      const parsed = new URL(url);
                                      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return;
                                    } catch { return; }
                                    const match = assessments.find((a) =>
                                      (a.country === c.country_a || a.country === c.country_b) &&
                                      a.citations?.includes(citeId) &&
                                      a.evidence_quote
                                    );
                                    const quote = match?.evidence_quote || "";
                                    if (!quote) {
                                      window.open(url, "_blank", "noopener,noreferrer");
                                      return;
                                    }
                                    const cleaned = quote.replace(/["']/g, "").trim();
                                    const words = cleaned.split(/\s+/);
                                    const start = words.slice(0, 6).join(" ");
                                    const end = words.length > 8 ? words.slice(-4).join(" ") : "";
                                    const frag = end
                                      ? `${encodeURIComponent(start)},${encodeURIComponent(end)}`
                                      : encodeURIComponent(start);
                                    window.open(`${url}#:~:text=${frag}`, "_blank", "noopener,noreferrer");
                                  };
                                  return url ? (
                                    <button
                                      key={`${citeId}-${cIdx}`}
                                      onClick={handleCiteClick}
                                      className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[9px] font-semibold transition-opacity hover:opacity-100"
                                      style={{
                                        background: `${sevColor}15`,
                                        color: sevColor,
                                        border: `1px solid ${sevColor}30`,
                                        cursor: "pointer",
                                        opacity: 0.8,
                                      }}
                                      title={`${title || citeId}\nClick to open source`}
                                    >
                                      {citeId}
                                      <ExternalLink size={7} />
                                    </button>
                                  ) : (
                                    <span
                                      key={`${citeId}-${cIdx}`}
                                      className="inline-flex items-center rounded px-1.5 py-0.5 text-[9px] font-semibold"
                                      style={{ background: "rgba(255,255,255,.06)", color: "var(--dim)" }}
                                      title={title || citeId}
                                    >
                                      {citeId}
                                    </span>
                                  );
                                })}
                              </div>
                            )}
                            {c.evidence_balance && (
                              <div className="mt-0.5 text-[8px] text-[var(--dim)]" style={{ opacity: 0.6 }}>
                                {c.evidence_balance} evidence
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Toggle panel button when closed */}
        {!panelOpen && (
          <motion.button
            initial={{ opacity: 0, scale: 0.9 }}
            animate={{ opacity: 1, scale: 1 }}
            onClick={() => setPanelOpen(true)}
            className="absolute right-3 top-1/2 z-[1000] -translate-y-1/2 rounded-xl bg-[var(--surface)] p-2 shadow-lg"
            style={{ border: "1px solid var(--border-color)" }}
            title="Show Country Panel"
            aria-label="Show country panel"
          >
            <ChevronDown size={16} className="rotate-90 text-[var(--muted)]" />
          </motion.button>
        )}
      </div>
    </div>
  );
}

// ── Legend Item ──
function LegendItem({ color, label, dashed, dot }: { color: string; label: string; dashed?: boolean; dot?: boolean }) {
  const { resolvedTheme } = useTheme();
  const dark = resolvedTheme !== "light";
  return (
    <div className="flex items-center gap-1.5 text-[10px]" style={{ color: dark ? "#94a3b8" : "#64748b" }}>
      {dot ? (
        <span className="h-2 w-2 rounded-full" style={{ background: color }} />
      ) : dashed ? (
        <span className="h-0 w-4" style={{ borderTop: `2px dashed ${color}` }} />
      ) : (
        <span className="h-2.5 w-2.5 rounded-sm" style={{ background: `${color}30`, border: `1.5px solid ${color}` }} />
      )}
      {label}
    </div>
  );
}
