"use client";

import { useState, useMemo } from "react";
import { motion } from "framer-motion";
import { useAppStore } from "@/lib/store";
import { riskHex } from "@/lib/utils";
import RiskGauge from "@/components/charts/RiskGauge";
import DonutChart from "@/components/charts/DonutChart";
import RadarChart from "@/components/charts/RadarChart";
import ProgressRing from "@/components/charts/ProgressRing";
import PolicyTimeline from "@/components/charts/PolicyTimeline";
import EvidenceGraph from "@/components/charts/EvidenceGraph";
import { BarChart3, Target, Shield, Clock, Globe, BookOpen, AlertTriangle, Users, Building2, Activity, TrendingUp } from "lucide-react";
import InfoPopover from "@/components/InfoPopover";

// ═══════════════════════════════════════════════════
// Motion design system constants
// ═══════════════════════════════════════════════════
const EASE = [0.4, 0, 0.2, 1] as const;

const cardVariant = {
  hidden: { opacity: 0, y: 24, scale: 0.97 },
  visible: (i: number) => ({
    opacity: 1, y: 0, scale: 1,
    transition: { delay: i * 0.06, duration: 0.45, ease: EASE },
  }),
};

const staggerContainer = {
  hidden: {},
  visible: { transition: { staggerChildren: 0.06 } },
};

// ═══════════════════════════════════════════════════
// DecisionExplainer — populates the InfoPopover beside
// the GO / CAUTION / NO-GO label so users can see what
// each verdict means AND why this specific scenario got
// it. Mirrors app/analysis/risk_scoring.py:_overall_decision.
// ═══════════════════════════════════════════════════

type DecisionRiskShape = {
  decision?: string;
  overall_score?: number;
  dimensions?: { name: string; band?: string }[];
  top_drivers?: { name: string; band: string }[];
  risk_preset?: { label?: string; description?: string; t1?: number; t2?: number };
} | null | undefined;

const DECISION_DEFINITIONS: Record<string, string> = {
  "GO": "Proceed with the proposed action; no dimension scored above the elevated-risk threshold.",
  "CAUTION": "Proceed only with mitigations in place; one red dimension or two amber dimensions crossed thresholds.",
  "NO-GO": "Do not proceed with the action as proposed; two or more red dimensions or overall score above the high-risk threshold.",
  "CONDITIONAL GO": "Proceed only after closing the flagged evidence gaps; risk thresholds were not crossed but evidence was thin.",
};

function DecisionExplainer({
  decision,
  risk,
  presetLabel,
}: {
  decision: string;
  risk: DecisionRiskShape;
  presetLabel: string;
}) {
  const definition = DECISION_DEFINITIONS[decision] ||
    "Decision label not recognised — verdict came from the risk-scoring pipeline.";
  const dims = risk?.dimensions || [];
  const reds = dims.filter((d) => d.band === "red").map((d) => d.name);
  const ambers = dims.filter((d) => d.band === "amber").map((d) => d.name);
  const overallPct = risk?.overall_score != null
    ? `${Math.round((risk.overall_score || 0) * 100)}%`
    : "—";
  const t2Pct = risk?.risk_preset?.t2 != null
    ? `${Math.round((risk.risk_preset.t2 || 0) * 100)}%`
    : "—";

  return (
    <>
      <p className="text-[var(--text)]">{definition}</p>
      <div className="mt-2 rounded-md bg-white/5 px-2.5 py-2 text-[11px]">
        <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--dim)]">
          Why this verdict
        </div>
        <ul className="space-y-1 text-[var(--muted)]">
          <li>
            <span className="text-[var(--dim)]">Overall risk:</span>{" "}
            <span className="font-semibold text-[var(--text)]">{overallPct}</span>{" "}
            <span className="text-[var(--dim)]">(high-risk threshold {t2Pct})</span>
          </li>
          <li>
            <span className="text-[var(--dim)]">Red dimensions:</span>{" "}
            <span className="font-semibold text-red-400">{reds.length}</span>
            {reds.length > 0 && (
              <span className="text-[var(--dim)]"> — {reds.join(", ")}</span>
            )}
          </li>
          <li>
            <span className="text-[var(--dim)]">Amber dimensions:</span>{" "}
            <span className="font-semibold text-yellow-400">{ambers.length}</span>
            {ambers.length > 0 && (
              <span className="text-[var(--dim)]"> — {ambers.join(", ")}</span>
            )}
          </li>
          <li>
            <span className="text-[var(--dim)]">Risk profile preset:</span>{" "}
            <span className="font-semibold text-[var(--text)]">{presetLabel}</span>
          </li>
        </ul>
      </div>
      <p className="mt-2 text-[10px] text-[var(--dim)]">
        Rule (balanced preset): NO-GO = ≥2 red OR overall ≥ {t2Pct}. CAUTION = 1 red OR ≥2 amber. GO = otherwise.
      </p>
    </>
  );
}

// ═══════════════════════════════════════════════════
// Main Component
// ═══════════════════════════════════════════════════
export default function VisualizationsTab() {
  const { scenarioData } = useAppStore();

  const data = scenarioData;
  const risk = data?.risk;
  const diag = data?.diagnostics;
  const assessments = useMemo(() => data?.assessments || [], [data?.assessments]);
  const sConflicts = data?.structured_conflicts || [];
  const gaps = data?.policy_gaps || [];
  const violations = data?.violations_by_country || {};
  const totalViolations = Object.values(violations).reduce((s, v) => s + v.length, 0);

  // Verdict counts (memoized to avoid recalculation on every render)
  const { verdicts, totalAssess, byCountry, confBuckets, maxBucket } = useMemo(() => {
    const v = { SATISFIED: 0, CONFLICT: 0, NOT_RELEVANT: 0, INSUFFICIENT_EVIDENCE: 0 };
    assessments.forEach((a) => {
      if (a.verdict in v) v[a.verdict as keyof typeof v]++;
    });

    const bc: Record<string, { sat: number; con: number; other: number; total: number }> = {};
    assessments.forEach((a) => {
      if (!bc[a.country]) bc[a.country] = { sat: 0, con: 0, other: 0, total: 0 };
      bc[a.country].total++;
      if (a.verdict === "SATISFIED") bc[a.country].sat++;
      else if (a.verdict === "CONFLICT") bc[a.country].con++;
      else bc[a.country].other++;
    });

    const cb = Array(10).fill(0) as number[];
    assessments.forEach((a) => {
      const idx = Math.min(Math.floor((a.confidence || 0) * 10), 9);
      cb[idx]++;
    });

    return { verdicts: v, totalAssess: assessments.length, byCountry: bc, confBuckets: cb, maxBucket: Math.max(...cb, 1) };
  }, [assessments]);

  const countries = diag?.countries || [];
  const dims = risk?.dimensions || [];

  // Donut data
  const donutData = [
    { label: "Compliant", value: verdicts.SATISFIED, color: "#22C55E" },
    { label: "Violation", value: verdicts.CONFLICT, color: "#EF4444" },
    { label: "N/A", value: verdicts.NOT_RELEVANT, color: "#6B7280" },
    { label: "Inconclusive", value: verdicts.INSUFFICIENT_EVIDENCE, color: "#EAB308" },
  ];

  // Agency stats
  const agencyStats: Record<string, { sat: number; con: number; other: number; total: number }> = {};
  assessments.forEach((a) => {
    const ag = a.agency || "Unknown";
    if (!agencyStats[ag]) agencyStats[ag] = { sat: 0, con: 0, other: 0, total: 0 };
    agencyStats[ag].total++;
    if (a.verdict === "SATISFIED") agencyStats[ag].sat++;
    else if (a.verdict === "CONFLICT") agencyStats[ag].con++;
    else agencyStats[ag].other++;
  });
  const topAgencies = Object.entries(agencyStats).sort((a, b) => b[1].total - a[1].total).slice(0, 8);
  const maxAgency = topAgencies.length ? Math.max(...topAgencies.map(([, s]) => s.total)) : 1;

  // Evidence coverage
  let withEvidence = 0, highConf = 0;
  assessments.forEach((a) => {
    if (a.evidence_quote && a.evidence_quote.length > 5) withEvidence++;
    if ((a.confidence || 0) >= 0.7) highConf++;
  });
  const evPct = totalAssess ? Math.round((withEvidence / totalAssess) * 100) : 0;
  const confPct = totalAssess ? Math.round((highConf / totalAssess) * 100) : 0;

  // Pipeline timing
  const stages = [
    { label: "Parse", ms: diag?.parse_ms, color: "#3B82F6" },
    { label: "Retrieve", ms: diag?.retrieval_ms, color: "#22D3EE" },
    { label: "Evaluate", ms: diag?.evaluation_ms, color: "#8B5CF6" },
    { label: "Compose", ms: diag?.composition_ms, color: "#22C55E" },
    { label: "Analysis", ms: diag?.analysis_ms, color: "#F59E0B" },
  ].filter((s) => s.ms && s.ms > 0) as { label: string; ms: number; color: string }[];
  const totalStageMs = stages.reduce((s, st) => s + st.ms, 0) || 1;

  // Tension heatmap (with evidence-aware confidence labels)
  const heatCountries = [...new Set(sConflicts.flatMap((c) => [c.country_a, c.country_b]))];
  const sevMap: Record<string, number> = {};
  const confLabelMap: Record<string, string> = {};
  const balanceMap: Record<string, string> = {};
  sConflicts.forEach((c) => {
    const val = c.severity === "high" ? 3 : c.severity === "medium" ? 2 : 1;
    const k1 = `${c.country_a}|${c.country_b}`;
    const k2 = `${c.country_b}|${c.country_a}`;
    sevMap[k1] = Math.max(sevMap[k1] || 0, val);
    sevMap[k2] = Math.max(sevMap[k2] || 0, val);
    if (c.conflict_confidence_label) {
      confLabelMap[k1] = c.conflict_confidence_label;
      confLabelMap[k2] = c.conflict_confidence_label;
    }
    if (c.evidence_balance) {
      balanceMap[k1] = c.evidence_balance;
      balanceMap[k2] = c.evidence_balance;
    }
  });

  // Stakeholders
  const allies = data?.stakeholders?.allies || [];
  const opponents = data?.stakeholders?.opponents || [];

  // Citations
  const citations = data?.citation_details || [];
  const curatedCount = citations.filter((c) => !c.source_id?.startsWith("W")).length;
  const webCount = citations.filter((c) => c.source_id?.startsWith("W")).length;

  // Actions
  const actions = data?.parsed_actions || [];
  const domainCounts: Record<string, number> = {};
  actions.forEach((a) => { domainCounts[a.domain || "Unknown"] = (domainCounts[a.domain || "Unknown"] || 0) + 1; });
  const domainEntries = Object.entries(domainCounts).sort((a, b) => b[1] - a[1]);
  const maxDomain = domainEntries.length ? Math.max(...domainEntries.map(([, v]) => v)) : 1;

  // Country entries sorted
  const countryEntries = Object.entries(byCountry).sort((a, b) => b[1].total - a[1].total);
  const maxCountryTotal = Math.max(...countryEntries.map(([, c]) => c.total), 1);

  // Violation countries
  const violCountries = Object.entries(violations).filter(([, v]) => v.length > 0).sort((a, b) => b[1].length - a[1].length);

  const riskScore = ((risk?.overall_score || 0) * 100).toFixed(0);
  const decision = risk?.decision || "—";
  const decisionColor = decision === "GO" ? "#22C55E" : decision === "CAUTION" ? "#EAB308" : decision === "NO-GO" ? "#EF4444" : "var(--dim)";
  const presetLabel = risk?.risk_preset?.label || "Balanced";

  if (!data) {
    return (
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, ease: EASE }}
        className="flex flex-col items-center justify-center py-28 text-center"
      >
        <motion.div
          initial={{ scale: 0.8, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
          className="mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] shadow-xl shadow-[var(--accent)]/20"
        >
          <BarChart3 size={28} className="text-white" />
        </motion.div>
        <motion.h2
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.2 }}
          className="text-xl font-extrabold tracking-tight"
          style={{ background: "linear-gradient(135deg, var(--text) 0%, var(--accent) 50%, #8B5CF6 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}
        >
          Situation Awareness Dashboard
        </motion.h2>
        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="mt-2 text-sm text-[var(--muted)] max-w-md">
          Run a scenario analysis to activate the intelligence dashboard with risk gauges, compliance charts, and geopolitical insights.
        </motion.p>
      </motion.div>
    );
  }

  return (
    <motion.div
      className="mx-auto max-w-[1200px] space-y-6"
      variants={staggerContainer}
      initial="hidden"
      animate="visible"
    >
      {/* ── Decision Banner ── */}
      {risk?.decision && (
        <motion.div
          initial={{ opacity: 0, y: -10, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          transition={{ type: "spring", stiffness: 300, damping: 25 }}
          className="relative overflow-hidden rounded-2xl"
        >
          {/* Animated gradient border */}
          <div className="absolute inset-0 rounded-2xl" style={{ padding: "1.5px", background: `linear-gradient(135deg, ${decisionColor}, ${decisionColor}60, transparent, ${decisionColor}60, ${decisionColor})`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative flex items-center justify-between px-6 py-5 backdrop-blur-xl" style={{ background: `linear-gradient(135deg, ${decisionColor}08, transparent 60%, ${decisionColor}05)` }}>
            <div className="flex items-center gap-4">
              <motion.div
                animate={{ boxShadow: [`0 0 15px ${decisionColor}30`, `0 0 25px ${decisionColor}50`, `0 0 15px ${decisionColor}30`] }}
                transition={{ duration: 2, repeat: Infinity }}
                className="flex h-14 w-14 items-center justify-center rounded-2xl"
                style={{ background: `linear-gradient(135deg, ${decisionColor}35, ${decisionColor}15)` }}
              >
                <Shield size={24} style={{ color: decisionColor }} />
              </motion.div>
              <div>
                <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.15em] text-[var(--dim)]">
                  <span>Commander&apos;s Assessment</span>
                  <InfoPopover
                    title="What this means"
                    ariaLabel="Explain GO / CAUTION / NO-GO decision"
                    iconSize={12}
                  >
                    <DecisionExplainer
                      decision={decision}
                      risk={risk}
                      presetLabel={presetLabel}
                    />
                  </InfoPopover>
                </div>
                <div className="text-xl font-extrabold tracking-tight" style={{ color: decisionColor, textShadow: `0 0 20px ${decisionColor}40` }}>{decision}</div>
              </div>
            </div>
            <div className="text-right">
              <div className="inline-block rounded-lg px-3 py-1 text-[10px]" style={{ background: `${decisionColor}10`, border: `1px solid ${decisionColor}20` }}>
                <span className="text-[var(--dim)]">Risk Profile: </span><span className="font-bold text-[var(--muted)]">{presetLabel}</span>
              </div>
              {risk.top_drivers && risk.top_drivers.length > 0 && (
                <div className="mt-1.5 text-[10px] text-[var(--dim)]">
                  Top drivers: {risk.top_drivers.map((d) => (
                    <span key={d.name} className="ml-1.5 inline-flex items-center gap-1">
                      <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: d.band === "red" ? "#EF4444" : d.band === "amber" ? "#EAB308" : "#22C55E", boxShadow: `0 0 6px ${d.band === "red" ? "#EF4444" : d.band === "amber" ? "#EAB308" : "#22C55E"}50` }} />
                      <span className="font-semibold text-[var(--muted)]">{d.name}</span>
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
          {/* Ambient glow */}
          <div className="absolute -bottom-8 left-1/2 h-16 w-2/3 -translate-x-1/2 rounded-full blur-2xl" style={{ background: decisionColor, opacity: 0.08 }} />
        </motion.div>
      )}

      {/* ── ROW 0: Intelligence Summary Stats ── */}
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
        {[
          { label: "Risk Score", value: `${riskScore}%`, sub: (risk?.overall || "n/a").toUpperCase(), color: riskHex(risk?.overall_score || 0), icon: <Target size={18} strokeWidth={1.5} /> },
          { label: "Assessments", value: String(totalAssess), sub: `${countries.length} countries`, color: "#3B82F6", icon: <Shield size={18} strokeWidth={1.5} /> },
          { label: "Compliant", value: String(verdicts.SATISFIED), sub: `${totalAssess ? ((verdicts.SATISFIED / totalAssess) * 100).toFixed(0) : 0}%`, color: "#22C55E", icon: <Shield size={18} strokeWidth={1.5} /> },
          { label: "Violations", value: String(verdicts.CONFLICT), sub: `${sConflicts.length} tensions (${sConflicts.filter(c => c.conflict_confidence_label === "Confirmed").length}✓ ${sConflicts.filter(c => c.conflict_confidence_label === "Tentative").length}? ${sConflicts.filter(c => c.conflict_confidence_label === "Insufficient").length}⚠)`, color: "#EF4444", icon: <AlertTriangle size={18} strokeWidth={1.5} /> },
          { label: "Legal Gaps", value: String(totalViolations), sub: `${gaps.length} policy gaps`, color: "#F59E0B", icon: <AlertTriangle size={18} strokeWidth={1.5} /> },
        ].map((stat, i) => (
          <motion.div
            key={stat.label}
            custom={i}
            variants={cardVariant}
            whileHover={{ y: -4, transition: { duration: 0.2 } }}
            className="group relative overflow-hidden rounded-2xl"
          >
            {/* Gradient border effect */}
            <div className="absolute inset-0 rounded-2xl opacity-50 group-hover:opacity-100 transition-opacity duration-500" style={{ padding: "1px", background: `linear-gradient(135deg, ${stat.color}60, transparent 40%, transparent 60%, ${stat.color}40)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
            <div className="relative p-5 backdrop-blur-xl" style={{ background: `linear-gradient(160deg, ${stat.color}06, transparent 50%)` }}>
              <div className="mb-3 flex items-center gap-2.5">
                <span className="flex h-9 w-9 items-center justify-center rounded-xl" style={{ background: `linear-gradient(135deg, ${stat.color}25, ${stat.color}10)`, color: stat.color, boxShadow: `0 0 12px ${stat.color}15` }}>
                  {stat.icon}
                </span>
                <span className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--dim)]">{stat.label}</span>
              </div>
              <div className="font-mono text-[32px] font-extrabold leading-none tracking-tight" style={{ color: stat.color, textShadow: `0 0 25px ${stat.color}35` }}>
                {stat.value}
              </div>
              <div className="mt-2 text-[11px] font-medium text-[var(--muted)]">{stat.sub}</div>
            </div>
            {/* Bottom accent line */}
            <div className="absolute bottom-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${stat.color}60, transparent)` }} />
            {/* Corner glow */}
            <div className="absolute -top-6 -right-6 h-20 w-20 rounded-full opacity-0 group-hover:opacity-100 transition-opacity duration-500 blur-2xl" style={{ background: stat.color }} />
          </motion.div>
        ))}
      </div>

      {/* ── ROW 1: Risk Gauge + Donut + Confidence ── */}
      <div className="grid gap-6 lg:grid-cols-3">
        <VizCard title="Overall Risk Score" icon={<Target size={15} strokeWidth={1.5} />} badge={`${(risk?.overall || "N/A").toUpperCase()}`} badgeColor={riskHex(risk?.raw_overall_score ?? risk?.overall_score ?? 0)} idx={0}>
          <RiskGauge score={risk?.raw_overall_score ?? risk?.overall_score ?? 0} level={risk?.overall || "low"} />
        </VizCard>

        <VizCard title="Legal Compliance" icon={<Shield size={15} strokeWidth={1.5} />} badge={`${totalAssess} assessed`} idx={1}>
          <DonutChart data={donutData} total={totalAssess} />
        </VizCard>

        <VizCard title="Confidence Distribution" icon={<TrendingUp size={15} strokeWidth={1.5} />} idx={2}>
          <ConfidenceHistogram buckets={confBuckets} maxBucket={maxBucket} />
        </VizCard>
      </div>

      {/* ── ROW 2: National Legal Posture ── */}
      <VizCard title="National Legal Posture Analysis" icon={<Globe size={15} strokeWidth={1.5} />} badge={`${countryEntries.length} nations`} idx={3}>
        <div className="space-y-3.5">
          {countryEntries.map(([country, stats], ci) => (
            <motion.div
              key={country}
              className="group flex items-center gap-3 rounded-lg px-2 py-1 -mx-2 transition-colors hover:bg-[var(--accent-glow)]"
              initial={{ opacity: 0, x: -12 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: ci * 0.04, duration: 0.4, ease: EASE }}
            >
              <span className="w-28 flex-shrink-0 truncate text-right text-xs font-bold text-[var(--muted)] transition-colors group-hover:text-[var(--text)]">{country}</span>
              <div className="flex h-7 flex-1 overflow-hidden rounded-xl bg-[var(--surface2)]/50" style={{ border: "1px solid var(--border-color)" }}>
                {stats.sat > 0 && (
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${(stats.sat / maxCountryTotal * 100).toFixed(1)}%` }}
                    transition={{ duration: 0.7, delay: ci * 0.03, ease: EASE }}
                    className="h-full"
                    style={{ background: "linear-gradient(90deg, #22C55E, #16A34A)", boxShadow: "inset 0 1px 0 rgba(255,255,255,0.15)" }}
                  />
                )}
                {stats.con > 0 && (
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${(stats.con / maxCountryTotal * 100).toFixed(1)}%` }}
                    transition={{ duration: 0.7, delay: ci * 0.03 + 0.05, ease: EASE }}
                    className="h-full"
                    style={{ background: "linear-gradient(90deg, #EF4444, #DC2626)", boxShadow: "inset 0 1px 0 rgba(255,255,255,0.1)" }}
                  />
                )}
                {stats.other > 0 && (
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${(stats.other / maxCountryTotal * 100).toFixed(1)}%` }}
                    transition={{ duration: 0.7, delay: ci * 0.03 + 0.1, ease: EASE }}
                    className="h-full"
                    style={{ background: "#6B7280" }}
                  />
                )}
              </div>
              <span className="w-20 text-right font-mono text-[10px] font-semibold text-[var(--dim)] transition-colors group-hover:text-[var(--muted)]">
                {stats.sat}/{stats.con}/{stats.other}
              </span>
            </motion.div>
          ))}
        </div>
        <Legend items={[{ color: "#22C55E", label: "Compliant" }, { color: "#EF4444", label: "Violation" }, { color: "#6B7280", label: "Other" }]} />
      </VizCard>

      {/* ── ROW 3: Risk Radar + Tension Heatmap ── */}
      <div className="grid gap-6 lg:grid-cols-2">
        <VizCard title="Risk Radar" icon={<Shield size={15} strokeWidth={1.5} />} idx={4}>
          {dims.length >= 3 ? <RadarChart dimensions={dims} /> : <EmptyState text="No risk dimension data available" />}
        </VizCard>

        <VizCard title="Cross-Country Tension Matrix" icon={<AlertTriangle size={15} strokeWidth={1.5} />} badge={sConflicts.length > 0 ? `${sConflicts.length} tensions` : undefined} badgeColor="#EF4444" idx={5}>
          {sConflicts.length > 0 && heatCountries.length > 1 ? (
            <HeatmapTable countries={heatCountries} sevMap={sevMap} confLabelMap={confLabelMap} balanceMap={balanceMap} />
          ) : (
            <EmptyState text="No cross-country tensions detected" />
          )}
        </VizCard>
      </div>

      {/* ── ROW 4: Risk Breakdown + Pipeline Timing ── */}
      <div className="grid gap-6 lg:grid-cols-2">
        <VizCard title="Risk Breakdown (DIME-FIL)" icon={<BarChart3 size={15} strokeWidth={1.5} />} badge={risk?.risk_preset?.label} idx={6}>
          {dims.length > 0 ? (
            <div className="space-y-3">
              {[...dims].sort((a, b) => b.score - a.score).map((d, di) => {
                const bandColor = d.band === "red" ? "#EF4444" : d.band === "amber" ? "#EAB308" : d.band === "green" ? "#22C55E" : riskHex(d.score);
                const evSuff = d.evidence_sufficiency;
                const evColor = evSuff === "FULL" ? "#22C55E" : evSuff === "QUALIFIED" ? "#EAB308" : evSuff === "DECLINE" ? "#6B7280" : undefined;
                const evLabel = evSuff === "FULL" ? "Strong" : evSuff === "QUALIFIED" ? "Partial" : evSuff === "DECLINE" ? "Weak" : null;
                const dampened = d.evidence_dampener != null && d.evidence_dampener < 1.0;
                const evProfile = d.evidence_profile;
                const tooltipParts = [d.rationale || ""];
                if (evSuff) tooltipParts.push(`Evidence: ${evLabel} (${evSuff})`);
                if (evProfile) tooltipParts.push(`Sources: ${evProfile.unique_sources}, T1/T2: ${evProfile.tier1_citations + evProfile.tier2_citations}`);
                if (dampened && d.raw_score != null) tooltipParts.push(`Raw score: ${(d.raw_score * 100).toFixed(0)}% → dampened to ${(d.score * 100).toFixed(0)}%`);
                return (
                  <motion.div
                    key={d.name}
                    className="group flex items-center gap-3 rounded-lg px-2 py-1.5 -mx-2 transition-colors hover:bg-[var(--accent-glow)]"
                    initial={{ opacity: 0, x: -8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: di * 0.05, duration: 0.3, ease: EASE }}
                    title={tooltipParts.filter(Boolean).join(" · ")}
                  >
                    {/* Traffic light dot */}
                    <span className="flex h-4 w-4 flex-shrink-0 items-center justify-center rounded-full" style={{ background: bandColor, boxShadow: `0 0 8px ${bandColor}50` }} />
                    {/* DIME-FIL tag */}
                    <span className="w-5 flex-shrink-0 text-center text-[9px] font-extrabold text-[var(--dim)]">{d.dime_fil || "?"}</span>
                    <span className="w-24 flex-shrink-0 truncate text-right text-xs font-bold text-[var(--muted)] transition-colors group-hover:text-[var(--text)]">{d.dime_fil_label || (d.name.charAt(0).toUpperCase() + d.name.slice(1))}</span>
                    <div className="flex-1 h-5 rounded-xl bg-[var(--surface2)]/50 overflow-hidden" style={{ border: "1px solid var(--border-color)" }}>
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${(d.score * 100).toFixed(0)}%` }}
                        transition={{ duration: 0.7, delay: di * 0.06, ease: EASE }}
                        className="h-full rounded-xl transition-shadow group-hover:shadow-[0_0_14px_var(--glow)]"
                        style={{
                          background: dampened
                            ? `repeating-linear-gradient(90deg, ${bandColor}70, ${bandColor}90 4px, ${bandColor}50 4px, ${bandColor}70 8px)`
                            : `linear-gradient(90deg, ${bandColor}90, ${bandColor})`,
                          "--glow": `${bandColor}40`,
                          boxShadow: `inset 0 1px 0 rgba(255,255,255,0.12)`,
                        } as React.CSSProperties}
                      />
                    </div>
                    <span className="w-12 text-right font-mono text-xs font-bold" style={{ color: bandColor }}>{(d.score * 100).toFixed(0)}%</span>
                    {/* Evidence sufficiency badge */}
                    {evLabel && (
                      <span className="w-14 flex-shrink-0 text-center text-[8px] font-bold rounded-full px-1 py-0.5" style={{ color: evColor, background: `${evColor}15`, border: `1px solid ${evColor}30` }}>
                        {evLabel}
                      </span>
                    )}
                  </motion.div>
                );
              })}
            </div>
          ) : <EmptyState text="No risk dimension data" />}
        </VizCard>

        <VizCard title="Pipeline Timing" icon={<Clock size={15} strokeWidth={1.5} />} badge={diag?.total_ms ? `${diag.total_ms}ms total` : undefined} idx={7}>
          {stages.length > 0 ? (
            <>
              <div className="flex h-10 overflow-hidden rounded-xl shadow-inner" style={{ border: "1px solid var(--border-color)", background: "var(--surface2)" }}>
                {stages.map((s, si) => (
                  <motion.div
                    key={s.label}
                    initial={{ width: 0, opacity: 0 }}
                    animate={{ width: `${Math.max((s.ms / totalStageMs) * 100, 6).toFixed(1)}%`, opacity: 1 }}
                    transition={{ duration: 0.6, delay: si * 0.08, ease: EASE }}
                    className="flex items-center justify-center text-[9px] font-bold text-white"
                    style={{
                      background: `linear-gradient(135deg, ${s.color}, ${s.color}CC)`,
                      boxShadow: `inset 0 1px 0 rgba(255,255,255,0.15), 0 0 8px ${s.color}20`,
                    }}
                    title={`${s.label}: ${s.ms}ms`}
                  >
                    <span className="truncate px-1.5">{s.label}</span>
                  </motion.div>
                ))}
              </div>
              <div className="mt-4 flex flex-wrap gap-4 rounded-xl bg-[var(--surface2)]/30 px-4 py-2.5">
                {stages.map((s) => (
                  <div key={s.label} className="flex items-center gap-2 text-[11px] text-[var(--muted)]">
                    <span className="h-2.5 w-2.5 rounded-full" style={{ background: s.color, boxShadow: `0 0 6px ${s.color}40` }} />
                    <span className="font-semibold">{s.label}</span>
                    <span className="font-mono font-bold" style={{ color: s.color }}>{s.ms}ms</span>
                    <span className="text-[var(--dim)]">({((s.ms / totalStageMs) * 100).toFixed(0)}%)</span>
                  </div>
                ))}
              </div>
            </>
          ) : <EmptyState text="No timing data" />}
        </VizCard>
      </div>

      {/* ── ROW 5a: Alliance / Opposition Map (full width) + Nations ── */}
      <div className="grid gap-6 lg:grid-cols-2">
        <VizCard title="Alliance / Opposition Map" icon={<Users size={15} strokeWidth={1.5} />} badge={`${allies.length + opponents.length} links`} idx={10}>
          {allies.length + opponents.length > 0 ? (
            <>
              <StakeholderGraph allies={allies} opponents={opponents} />
              <Legend items={[
                { color: "#22C55E", label: "Alliance" },
                { color: "#EF4444", label: "Opposition" },
                { color: "#EAB308", label: "Mixed (both)" },
              ]} />
            </>
          ) : <EmptyState text="No stakeholder relationships detected" />}
        </VizCard>

        <VizCard title="Nations Assessed" icon={<Globe size={15} strokeWidth={1.5} />} badge={`${countries.length} nations`} badgeColor="#6366F1" idx={10.5}>
          {countries.length > 0 ? (
            <div className="space-y-4">
              {/* Nation chips */}
              <div className="flex flex-wrap gap-2">
                {countries.map((c, ci) => {
                  const stats = byCountry[c];
                  const total = stats?.total || 0;
                  const satPct = total > 0 ? ((stats?.sat || 0) / total * 100).toFixed(0) : "0";
                  const conPct = total > 0 ? ((stats?.con || 0) / total * 100).toFixed(0) : "0";
                  const otherPct = total > 0 ? (((stats?.other || 0) / total) * 100).toFixed(0) : "0";
                  const mainColor = (stats?.con || 0) > (stats?.sat || 0) ? "#EF4444" : (stats?.sat || 0) > 0 ? "#22C55E" : "#6366F1";
                  return (
                    <motion.div
                      key={c}
                      initial={{ opacity: 0, scale: 0.9 }}
                      animate={{ opacity: 1, scale: 1 }}
                      transition={{ delay: ci * 0.05, duration: 0.3, ease: EASE }}
                      className="group relative flex flex-col items-center rounded-2xl p-3.5 transition-all hover:shadow-lg hover:-translate-y-1"
                      style={{
                        minWidth: 95,
                        background: `linear-gradient(145deg, ${mainColor}18, ${mainColor}08, rgba(15,18,30,0.6))`,
                        border: `1.5px solid ${mainColor}40`,
                        boxShadow: `0 0 12px ${mainColor}10, inset 0 1px 0 rgba(255,255,255,0.04)`,
                      }}
                    >
                      <span className="text-[13px] font-extrabold" style={{ color: "#E2E8F0" }}>{c}</span>
                      <span className="mt-1.5 font-mono text-2xl font-extrabold" style={{ color: mainColor, filter: `drop-shadow(0 0 8px ${mainColor}50)` }}>{total}</span>
                      <span className="text-[9px] font-semibold" style={{ color: "#94A3B8" }}>assessments</span>
                      <div className="mt-2 flex items-center gap-3 text-[9px] font-bold">
                        <span style={{ color: "#4ADE80" }}>{satPct}% ✓</span>
                        <span style={{ color: "#F87171" }}>{conPct}% ✗</span>
                        {Number(otherPct) > 0 && <span style={{ color: "#94A3B8" }}>{otherPct}%</span>}
                      </div>
                      {/* Mini compliance bar */}
                      <div className="mt-2 flex h-2 w-full overflow-hidden rounded-full" style={{ background: "rgba(100,116,139,0.2)", border: "1px solid rgba(148,163,184,0.15)" }}>
                        {(stats?.sat || 0) > 0 && <div className="h-full" style={{ width: `${satPct}%`, background: "linear-gradient(90deg, #22C55E, #4ADE80)" }} />}
                        {(stats?.con || 0) > 0 && <div className="h-full" style={{ width: `${conPct}%`, background: "linear-gradient(90deg, #EF4444, #F87171)" }} />}
                        {(stats?.other || 0) > 0 && <div className="h-full" style={{ width: `${otherPct}%`, background: "rgba(148,163,184,0.4)" }} />}
                      </div>
                    </motion.div>
                  );
                })}
              </div>
              {/* Summary row */}
              <div className="flex items-center justify-between rounded-xl px-5 py-3 text-[11px]"
                style={{ background: "linear-gradient(135deg, rgba(99,102,241,0.1), rgba(99,102,241,0.03))", border: "1px solid rgba(99,102,241,0.2)" }}>
                <span className="font-bold" style={{ color: "#CBD5E1" }}>Total across all nations</span>
                <div className="flex items-center gap-5 font-mono font-extrabold">
                  <span style={{ color: "#4ADE80", filter: "drop-shadow(0 0 4px #22C55E50)" }}>{verdicts.SATISFIED} compliant</span>
                  <span style={{ color: "#F87171", filter: "drop-shadow(0 0 4px #EF444450)" }}>{verdicts.CONFLICT} violations</span>
                  <span style={{ color: "#94A3B8" }}>{verdicts.NOT_RELEVANT + verdicts.INSUFFICIENT_EVIDENCE} other</span>
                </div>
              </div>
            </div>
          ) : <EmptyState text="No nation data available" />}
        </VizCard>
      </div>

      {/* ── ROW 5b: Agencies + Evidence ── */}
      <div className="grid gap-6 lg:grid-cols-2">
        <VizCard title="Top Agencies" icon={<Building2 size={15} strokeWidth={1.5} />} badge={`${Object.keys(agencyStats).length} total`} idx={8}>
          {topAgencies.length > 0 ? (
            <div className="flex flex-col gap-3">
              {topAgencies.map(([name, s], ai) => {
                const satW = (s.sat / maxAgency) * 100;
                const conW = (s.con / maxAgency) * 100;
                const othW = (s.other / maxAgency) * 100;
                return (
                  <motion.div
                    key={name}
                    className="group flex items-center gap-3 rounded-lg px-2 py-1 -mx-2 transition-colors hover:bg-[var(--accent-glow)]"
                    initial={{ opacity: 0, x: -12 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: ai * 0.04, duration: 0.4, ease: EASE }}
                  >
                    <span className="w-[110px] flex-shrink-0 truncate text-right text-[10px] font-semibold text-[var(--dim)] transition-colors group-hover:text-[var(--muted)]" title={name}>
                      {name}
                    </span>
                    <div className="flex flex-1 items-center gap-px overflow-hidden rounded-lg" style={{ height: 18, background: "var(--surface2)" }}>
                      {s.sat > 0 && (
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${satW}%` }}
                          transition={{ duration: 0.6, delay: ai * 0.04, ease: EASE }}
                          className="h-full"
                          style={{ background: "linear-gradient(90deg, #22C55E, #16A34A)", minWidth: 3, boxShadow: "inset 0 1px 0 rgba(255,255,255,0.12)" }}
                        />
                      )}
                      {s.con > 0 && (
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${conW}%` }}
                          transition={{ duration: 0.6, delay: ai * 0.04 + 0.05, ease: EASE }}
                          className="h-full"
                          style={{ background: "linear-gradient(90deg, #EF4444, #DC2626)", minWidth: 3, boxShadow: "inset 0 1px 0 rgba(255,255,255,0.1)" }}
                        />
                      )}
                      {s.other > 0 && (
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${othW}%` }}
                          transition={{ duration: 0.6, delay: ai * 0.04 + 0.1, ease: EASE }}
                          className="h-full"
                          style={{ background: "#6B7280", minWidth: 3 }}
                        />
                      )}
                    </div>
                    <span className="w-6 flex-shrink-0 text-right font-mono text-[9px] font-bold text-[var(--dim)]">{s.total}</span>
                  </motion.div>
                );
              })}
              <div className="mt-2 flex items-center justify-center gap-5 rounded-xl bg-[var(--surface2)]/30 px-4 py-2">
                {[{ color: "#22C55E", label: "Compliant" }, { color: "#EF4444", label: "Violation" }, { color: "#6B7280", label: "Other" }].map((item) => (
                  <div key={item.label} className="flex items-center gap-1.5 text-[10px] font-semibold text-[var(--dim)]">
                    <span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: item.color, boxShadow: `0 0 5px ${item.color}30` }} />
                    {item.label}
                  </div>
                ))}
              </div>
            </div>
          ) : <EmptyState text="No agency data" />}
        </VizCard>

        <VizCard title="Source Reliability" icon={<BookOpen size={15} strokeWidth={1.5} />} idx={9}>
          <div className="flex items-center justify-center gap-10">
            <div className="text-center">
              <div className="rounded-2xl bg-[var(--surface2)]/30 p-4">
                <ProgressRing pct={evPct} color="#3B82F6" />
              </div>
              <p className="mt-3 text-[11px] font-bold text-[var(--muted)]">Evidence Coverage</p>
              <p className="text-[10px] text-[var(--dim)]">{withEvidence}/{totalAssess} have quotes</p>
            </div>
            <div className="text-center">
              <div className="rounded-2xl bg-[var(--surface2)]/30 p-4">
                <ProgressRing pct={confPct} color="#22C55E" />
              </div>
              <p className="mt-3 text-[11px] font-bold text-[var(--muted)]">High Confidence</p>
              <p className="text-[10px] text-[var(--dim)]">{highConf}/{totalAssess} above 70%</p>
            </div>
          </div>
        </VizCard>
      </div>

      {/* ── ROW 6: Domain Distribution + Compliance Matrix ── */}
      <div className="grid gap-6 lg:grid-cols-2">
        <VizCard title="Operational Domain Distribution" icon={<Globe size={15} strokeWidth={1.5} />} badge={`${actions.length} actions`} idx={11}>
          {domainEntries.length > 0 ? (
            <div className="space-y-2.5">
              {domainEntries.map(([domain, count], i) => {
                const colors = ["#3B82F6", "#22D3EE", "#8B5CF6", "#22C55E", "#F59E0B", "#F97316", "#EC4899", "#EF4444"];
                const c = colors[i % colors.length];
                return (
                  <motion.div
                    key={domain}
                    className="group flex items-center gap-3"
                    initial={{ opacity: 0, x: -8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: i * 0.04, duration: 0.3, ease: EASE }}
                  >
                    <span className="w-20 flex-shrink-0 truncate text-right text-[11px] font-semibold text-[var(--muted)]">{domain.charAt(0).toUpperCase() + domain.slice(1)}</span>
                    <div className="flex-1 h-5 overflow-hidden rounded-lg bg-[var(--bg)]" style={{ border: "1px solid var(--border-color)" }}>
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${(count / maxDomain * 100).toFixed(0)}%` }}
                        transition={{ duration: 0.6, delay: i * 0.05, ease: EASE }}
                        className="h-full rounded-lg"
                        style={{ background: `linear-gradient(90deg, ${c}80, ${c})` }}
                      />
                    </div>
                    <span className="w-8 text-right font-mono text-[11px] font-bold" style={{ color: c }}>{count}</span>
                  </motion.div>
                );
              })}
            </div>
          ) : <EmptyState text="No parsed actions available" />}
        </VizCard>

        <VizCard title="Compliance-by-Country Matrix" icon={<BarChart3 size={15} strokeWidth={1.5} />} idx={12}>
          {Object.keys(byCountry).length > 0 ? (
            <ComplianceMatrix assessments={assessments} byCountry={byCountry} />
          ) : <EmptyState text="No country data" />}
        </VizCard>
      </div>

      {/* ── ROW 7: Citation Source + Violations ── */}
      <div className="grid gap-6 lg:grid-cols-2">
        <VizCard title="Intelligence Source Breakdown" icon={<BookOpen size={15} strokeWidth={1.5} />} badge={`${citations.length} sources`} idx={13}>
          {citations.length > 0 ? (
            <div className="space-y-4">
              <div>
                <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-[var(--dim)]">Curated vs Web</p>
                <div className="flex h-8 overflow-hidden rounded-xl" style={{ border: "1px solid var(--border-color)" }}>
                  {curatedCount > 0 && (
                    <motion.div
                      initial={{ width: 0 }}
                      animate={{ width: `${(curatedCount / citations.length * 100).toFixed(0)}%` }}
                      transition={{ duration: 0.6, ease: EASE }}
                      className="flex items-center justify-center text-[10px] font-bold text-white"
                      style={{ background: "linear-gradient(90deg, #22C55E, #16A34A)", minWidth: 40 }}
                    >
                      Curated {curatedCount}
                    </motion.div>
                  )}
                  {webCount > 0 && (
                    <motion.div
                      initial={{ width: 0 }}
                      animate={{ width: `${(webCount / citations.length * 100).toFixed(0)}%` }}
                      transition={{ duration: 0.6, delay: 0.1, ease: EASE }}
                      className="flex items-center justify-center text-[10px] font-bold text-white"
                      style={{ background: "linear-gradient(90deg, #8B5CF6, #7C3AED)", minWidth: 40 }}
                    >
                      Web {webCount}
                    </motion.div>
                  )}
                </div>
              </div>
              <TierBreakdown citations={citations} />
            </div>
          ) : <EmptyState text="No citation data" />}
        </VizCard>

        <VizCard title="Legal Violations by Country" icon={<AlertTriangle size={15} strokeWidth={1.5} />} badge={`${totalViolations} total`} badgeColor="#EF4444" idx={14}>
          {violCountries.length > 0 ? (
            <div className="flex flex-wrap gap-3" style={{ minHeight: 120 }}>
              {violCountries.map(([country, viols], i) => {
                const colors = ["#EF4444", "#F97316", "#F59E0B", "#EC4899", "#8B5CF6", "#3B82F6"];
                const c = colors[i % colors.length];
                const agencies = [...new Set(viols.map((v) => v.agency))].slice(0, 3);
                return (
                  <motion.div
                    key={country}
                    initial={{ opacity: 0, scale: 0.9 }}
                    animate={{ opacity: 1, scale: 1 }}
                    transition={{ delay: i * 0.06, duration: 0.35, ease: EASE }}
                    className="flex-1 rounded-2xl p-4 transition-all duration-300 hover:shadow-xl hover:-translate-y-0.5"
                    style={{
                      minWidth: 100,
                      background: `linear-gradient(135deg, ${c}12, ${c}04)`,
                      border: `1px solid ${c}25`,
                      flex: viols.length,
                      boxShadow: `0 0 12px ${c}08`,
                    }}
                  >
                    <div className="text-xs font-bold" style={{ color: c }}>{country}</div>
                    <div className="font-mono text-3xl font-extrabold leading-tight" style={{ color: c, filter: `drop-shadow(0 0 6px ${c}35)` }}>{viols.length}</div>
                    {agencies.map((ag) => <div key={ag} className="truncate text-[9px] text-[var(--muted)]" title={ag}>{ag}</div>)}
                    {viols.length > agencies.length && <div className="text-[9px] text-[var(--dim)]">+{viols.length - agencies.length} more</div>}
                  </motion.div>
                );
              })}
            </div>
          ) : (
            <div className="flex flex-col items-center justify-center gap-3 py-10">
              <motion.div
                initial={{ scale: 0.8 }}
                animate={{ scale: 1 }}
                transition={{ type: "spring", stiffness: 200 }}
                className="flex h-14 w-14 items-center justify-center rounded-2xl shadow-lg"
                style={{ background: "linear-gradient(135deg, #22C55E20, #16A34A10)", boxShadow: "0 0 20px #22C55E15" }}
              >
                <Shield size={26} className="text-[#22C55E]" strokeWidth={1.5} />
              </motion.div>
              <span className="text-sm font-bold" style={{ background: "linear-gradient(135deg, #22C55E, #16A34A)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>No Violations Detected</span>
              <span className="text-[11px] text-[var(--dim)]">All objectives are within compliance</span>
            </div>
          )}
        </VizCard>
      </div>

      {/* ── Policy Timeline ── */}
      {data.policy_timelines && Object.keys(data.policy_timelines).length > 0 && (
        <motion.div custom={14} variants={cardVariant}>
          <PolicyTimeline timelines={data.policy_timelines} />
        </motion.div>
      )}

      {/* ── Evidence Knowledge Graph ── */}
      {((data.claim_groundings && data.claim_groundings.length > 0) ||
        (data.evidence_assertions && data.evidence_assertions.length > 0) ||
        (data.structured_findings && data.structured_findings.length > 0)) && (
        <motion.div custom={15} variants={cardVariant}>
          <EvidenceGraph
            claims={data.claim_groundings}
            assertions={data.evidence_assertions}
            findings={data.structured_findings}
          />
        </motion.div>
      )}
    </motion.div>
  );
}

// ═══════════════════════════════════════════════════
// Sub-components — Intelligence Grade
// ═══════════════════════════════════════════════════

function VizCard({ title, icon, badge, badgeColor, idx, children }: {
  title: string; icon: React.ReactNode; badge?: string; badgeColor?: string; idx: number; children: React.ReactNode;
}) {
  const hex = badgeColor || "#6366F1";
  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible" className="group/card relative overflow-hidden rounded-2xl">
      {/* Gradient border */}
      <div className="absolute inset-0 rounded-2xl opacity-40 group-hover/card:opacity-80 transition-opacity duration-500" style={{ padding: "1px", background: `linear-gradient(135deg, ${hex}60, transparent 30%, transparent 70%, ${hex}35)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      {/* Card content */}
      <div className="relative p-6 backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
        {/* Top accent line */}
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${hex}50, transparent)` }} />
        {/* Header */}
        <h3 className="mb-5 flex items-center gap-3 text-[13px] font-bold text-[var(--text)]">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl" style={{ background: `linear-gradient(135deg, ${hex}25, ${hex}08)`, color: hex, boxShadow: `0 0 12px ${hex}12` }}>{icon}</span>
          <span className="flex-1 tracking-tight">{title}</span>
          {badge && (
            <span className="rounded-lg px-3 py-1 text-[10px] font-bold tracking-wide" style={{
              background: `linear-gradient(135deg, ${hex}15, ${hex}06)`,
              color: hex,
              border: `1px solid ${hex}22`,
              boxShadow: `0 0 10px ${hex}08`,
            }}>
              {badge}
            </span>
          )}
        </h3>
        {children}
      </div>
      {/* Corner glow on hover */}
      <div className="absolute -top-10 -right-10 h-24 w-24 rounded-full opacity-0 group-hover/card:opacity-[0.06] transition-opacity duration-700 blur-xl" style={{ background: hex }} />
    </motion.div>
  );
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-10">
      <div className="h-10 w-10 rounded-xl bg-gradient-to-br from-[var(--accent)]/10 to-[#8B5CF6]/5 flex items-center justify-center">
        <BarChart3 size={18} className="text-[var(--accent)]/50" strokeWidth={1.5} />
      </div>
      <span className="text-xs font-semibold text-[var(--dim)]">{text}</span>
    </div>
  );
}

function Legend({ items }: { items: { color: string; label: string }[] }) {
  return (
    <div className="mt-5 flex flex-wrap items-center justify-center gap-5 rounded-xl bg-[var(--surface2)]/30 px-4 py-2.5">
      {items.map((item) => (
        <div key={item.label} className="flex items-center gap-2 text-[10px] font-semibold text-[var(--muted)]">
          <span className="h-2.5 w-2.5 rounded-full" style={{ background: item.color, boxShadow: `0 0 6px ${item.color}40` }} />
          {item.label}
        </div>
      ))}
    </div>
  );
}

function ConfidenceHistogram({ buckets, maxBucket }: { buckets: number[]; maxBucket: number }) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const labels = ["0-10", "10-20", "20-30", "30-40", "40-50", "50-60", "60-70", "70-80", "80-90", "90-100"];
  const colors = ["#EF4444", "#EF4444", "#F97316", "#F97316", "#F59E0B", "#F59E0B", "#22C55E", "#22C55E", "#3B82F6", "#3B82F6"];

  const barAreaH = 110;
  return (
    <div className="rounded-xl bg-[var(--surface2)]/20 p-3">
      <div className="flex items-end gap-2" style={{ height: 150 }}>
        {buckets.map((count, i) => {
          const barH = maxBucket > 0 ? (count / maxBucket) * barAreaH : 0;
          const isHovered = hoveredIdx === i;
          return (
            <div
              key={i}
              className="flex flex-1 flex-col items-center gap-1"
              onMouseEnter={() => setHoveredIdx(i)}
              onMouseLeave={() => setHoveredIdx(null)}
              style={{ cursor: "pointer" }}
            >
              <span className="font-mono text-[8px] font-bold transition-colors duration-200"
                style={{ color: isHovered ? colors[i] : "var(--dim)" }}>
                {count || ""}
              </span>
              <div className="flex w-full items-end justify-center" style={{ height: barAreaH }}>
                <motion.div
                  initial={{ height: 0 }}
                  animate={{ height: Math.max(barH, count > 0 ? 6 : 2) }}
                  transition={{ duration: 0.6, delay: i * 0.04, ease: [0.4, 0, 0.2, 1] }}
                  className="w-full rounded-t-lg transition-all duration-200"
                  style={{
                    background: count > 0
                      ? `linear-gradient(180deg, ${colors[i]}, ${colors[i]}80)`
                      : `${colors[i]}15`,
                    boxShadow: isHovered && count > 0 ? `0 0 14px ${colors[i]}50, inset 0 1px 0 rgba(255,255,255,0.15)` : count > 0 ? `inset 0 1px 0 rgba(255,255,255,0.1)` : "none",
                    transform: isHovered ? "scaleY(1.08) scaleX(1.05)" : "scaleY(1)",
                    transformOrigin: "bottom",
                  }}
                />
              </div>
              <span className="text-[7px] font-semibold transition-colors" style={{ color: isHovered ? colors[i] : "var(--dim)" }}>{labels[i]}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function HeatmapTable({ countries, sevMap, confLabelMap, balanceMap }: { countries: string[]; sevMap: Record<string, number>; confLabelMap?: Record<string, string>; balanceMap?: Record<string, string> }) {
  return (
    <div className="overflow-x-auto rounded-xl bg-[var(--surface2)]/20 p-2">
      <table className="w-full border-collapse text-center text-[10px]">
        <thead>
          <tr>
            <th className="p-2" />
            {countries.map((c) => (
              <th key={c} className="p-2 font-bold text-[var(--muted)]">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {countries.map((row) => (
            <tr key={row} className="transition-colors hover:bg-[var(--accent-glow)]">
              <td className="p-2 text-right font-bold text-[var(--muted)]">{row}</td>
              {countries.map((col) => {
                if (row === col) return <td key={col} className="p-1.5"><span className="text-[var(--dim)]">--</span></td>;
                const k = `${row}|${col}`;
                const sev = sevMap[k] || 0;
                const confLabel = confLabelMap?.[k];
                const balance = balanceMap?.[k];
                const bg = sev === 3 ? "linear-gradient(135deg, rgba(239,68,68,.4), rgba(185,28,28,.3))"
                  : sev === 2 ? "linear-gradient(135deg, rgba(245,158,11,.3), rgba(217,119,6,.2))"
                  : sev === 1 ? "linear-gradient(135deg, rgba(59,130,246,.25), rgba(37,99,235,.15))"
                  : "var(--surface2)";
                const fg = sev === 3 ? "#FCA5A5" : sev === 2 ? "#FDE68A" : sev === 1 ? "#93C5FD" : "var(--dim)";
                const label = sev === 3 ? "HIGH" : sev === 2 ? "MED" : sev === 1 ? "LOW" : "";
                // Confidence sub-label
                const confIcon = confLabel === "Confirmed" ? "✓" : confLabel === "Tentative" ? "?" : confLabel === "Insufficient" ? "⚠" : "";
                return (
                  <td key={col} className="p-1.5" title={confLabel ? `${confLabel}${balance ? ` · ${balance} evidence` : ""}` : undefined}>
                    <span
                      className="inline-flex flex-col items-center rounded-lg px-2 py-1 text-[9px] font-bold tracking-wide"
                      style={{
                        background: bg,
                        color: fg,
                        animation: sev === 3 && confLabel === "Confirmed" ? "tension-pulse 2s ease-in-out infinite" : undefined,
                      }}
                    >
                      <span>{label}</span>
                      {confIcon && <span className="mt-0.5 text-[7px] opacity-70">{confIcon} {confLabel}</span>}
                    </span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-2 flex flex-wrap items-center gap-4">
        <Legend items={[{ color: "#EF4444", label: "High" }, { color: "#F59E0B", label: "Medium" }, { color: "#3B82F6", label: "Low" }]} />
        <div className="flex items-center gap-3 text-[9px] text-[var(--dim)]">
          <span>✓ Confirmed</span>
          <span>? Tentative</span>
          <span>⚠ Insufficient</span>
        </div>
      </div>
    </div>
  );
}

function ComplianceMatrix({ assessments, byCountry }: { assessments: { country: string; verdict: string }[]; byCountry: Record<string, { sat: number; con: number; other: number; total: number }> }) {
  const countryNames = Object.keys(byCountry);
  const verdictTypes = ["SATISFIED", "CONFLICT", "NOT_RELEVANT", "INSUFFICIENT_EVIDENCE"] as const;
  const verdictLabels: Record<string, string> = { SATISFIED: "Compliant", CONFLICT: "Violation", NOT_RELEVANT: "N/A", INSUFFICIENT_EVIDENCE: "Inconclusive" };
  const verdictColors: Record<string, string> = { SATISFIED: "#22C55E", CONFLICT: "#EF4444", NOT_RELEVANT: "#6B7280", INSUFFICIENT_EVIDENCE: "#EAB308" };

  const matrix: Record<string, number> = {};
  assessments.forEach((a) => { matrix[`${a.country}|${a.verdict}`] = (matrix[`${a.country}|${a.verdict}`] || 0) + 1; });
  const maxCell = Math.max(...Object.values(matrix), 1);

  return (
    <div className="overflow-x-auto rounded-xl bg-[var(--surface2)]/20 p-1" style={{ border: "1px solid var(--border-color)" }}>
      <table className="w-full border-collapse text-center text-[10px]">
        <thead>
          <tr style={{ background: "var(--glass-bg)" }}>
            <th className="px-3 py-2.5 rounded-tl-lg" />
            {verdictTypes.map((v) => (
              <th key={v} className="px-3 py-2.5 text-[10px] font-bold tracking-wide" style={{ color: verdictColors[v] }}>{verdictLabels[v]}</th>
            ))}
            <th className="px-3 py-2.5 text-[10px] font-bold tracking-wide text-[var(--muted)] rounded-tr-lg">Total</th>
          </tr>
        </thead>
        <tbody>
          {countryNames.map((country) => {
            const cs = byCountry[country];
            return (
              <tr key={country} className="transition-colors hover:bg-[var(--accent-glow)]"
                style={{ borderTop: "1px solid var(--border-color)" }}>
                <td className="px-3 py-3 text-right text-[10px] font-bold tracking-wide text-[var(--muted)]">{country}</td>
                {verdictTypes.map((v) => {
                  const count = matrix[`${country}|${v}`] || 0;
                  const intensity = count > 0 ? 0.2 + (count / maxCell) * 0.5 : 0;
                  const hex = Math.round(intensity * 255).toString(16).padStart(2, "0");
                  return (
                    <td key={v} className="px-3 py-3">
                      <span className="inline-block rounded-lg px-2.5 py-1 font-mono text-[9px] font-bold tracking-wider transition-all"
                        style={{
                          minWidth: 36,
                          background: count > 0 ? `${verdictColors[v]}${hex}` : "transparent",
                          border: count > 0 ? `1px solid ${verdictColors[v]}40` : "1px solid transparent",
                          color: count > 0 ? "#fff" : "var(--dim)",
                          boxShadow: count > 0 ? `0 0 6px ${verdictColors[v]}15` : "none",
                        }}>
                        {count || "—"}
                      </span>
                    </td>
                  );
                })}
                <td className="px-3 py-3">
                  <span className="inline-block rounded-lg bg-[var(--accent-glow)] px-2 py-1 font-mono text-[10px] font-bold text-[var(--accent)]">{cs.total}</span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function StakeholderGraph({ allies, opponents }: {
  allies: { country_a: string; country_b: string; relationship_type?: string; basis_text?: string }[];
  opponents: { country_a: string; country_b: string; relationship_type?: string; basis_text?: string }[];
}) {
  const [hoveredNode, setHoveredNode] = useState<string | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [showLabels, setShowLabels] = useState(true);
  const activeNode = selectedNode || hoveredNode;

  const countrySet = new Set<string>();
  allies.forEach((a) => { countrySet.add(a.country_a); countrySet.add(a.country_b); });
  opponents.forEach((a) => { countrySet.add(a.country_a); countrySet.add(a.country_b); });
  const countries = [...countrySet];
  if (countries.length === 0) return null;

  // Count connections per country
  const connCount: Record<string, { ally: number; opp: number }> = {};
  countries.forEach((c) => { connCount[c] = { ally: 0, opp: 0 }; });
  allies.forEach((a) => { connCount[a.country_a].ally++; connCount[a.country_b].ally++; });
  opponents.forEach((a) => { connCount[a.country_a].opp++; connCount[a.country_b].opp++; });

  const n = countries.length;
  const svgW = 560, svgH = 400;
  const cx = svgW / 2, cy = svgH / 2, r = Math.min(svgW, svgH) * 0.32;
  const pos: Record<string, { x: number; y: number }> = {};
  countries.forEach((c, i) => {
    const angle = (2 * Math.PI * i / n) - Math.PI / 2;
    pos[c] = { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
  });

  // Get connections for active node
  const activeAllies = activeNode ? allies.filter((a) => a.country_a === activeNode || a.country_b === activeNode) : [];
  const activeOpps = activeNode ? opponents.filter((a) => a.country_a === activeNode || a.country_b === activeNode) : [];
  const connectedCountries = new Set<string>();
  if (activeNode) {
    connectedCountries.add(activeNode);
    activeAllies.forEach((a) => { connectedCountries.add(a.country_a); connectedCountries.add(a.country_b); });
    activeOpps.forEach((a) => { connectedCountries.add(a.country_a); connectedCountries.add(a.country_b); });
  }

  return (
    <div className="flex flex-col gap-3">
      {/* Controls */}
      <div className="flex items-center gap-3">
        <label className="flex items-center gap-1.5 text-[10px] text-[var(--dim)] cursor-pointer">
          <input type="checkbox" checked={showLabels} onChange={(e) => setShowLabels(e.target.checked)}
            className="rounded border-[var(--border-color)] accent-[var(--accent)]" />
          Show relationship labels
        </label>
        {selectedNode && (
          <button onClick={() => setSelectedNode(null)}
            className="rounded-md px-2 py-0.5 text-[9px] font-semibold text-[var(--accent)] hover:bg-[var(--accent-glow)] transition-colors">
            Clear selection
          </button>
        )}
      </div>

      <motion.svg
        viewBox={`0 0 ${svgW} ${svgH}`}
        className="mx-auto block w-full"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
      >
        <defs>
          <filter id="allianceGlow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="4" result="blur" />
            <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          <marker id="arrowGreen" viewBox="0 0 10 7" refX="10" refY="3.5" markerWidth="8" markerHeight="6" orient="auto">
            <path d="M0,0 L10,3.5 L0,7" fill="#22C55E" opacity="0.6" />
          </marker>
          <marker id="arrowRed" viewBox="0 0 10 7" refX="10" refY="3.5" markerWidth="8" markerHeight="6" orient="auto">
            <path d="M0,0 L10,3.5 L0,7" fill="#EF4444" opacity="0.6" />
          </marker>
        </defs>

        {/* Subtle radial guide */}
        <circle cx={cx} cy={cy} r={r} fill="none" stroke="var(--chart-grid)" strokeWidth="0.5" strokeDasharray="4 6" opacity="0.2" />
        <circle cx={cx} cy={cy} r={r * 0.5} fill="none" stroke="var(--chart-grid)" strokeWidth="0.3" strokeDasharray="3 5" opacity="0.1" />

        {/* Alliance lines */}
        {allies.map((a, i) => {
          const p1 = pos[a.country_a], p2 = pos[a.country_b];
          if (!p1 || !p2) return null;
          const isHighlighted = activeNode === a.country_a || activeNode === a.country_b;
          const dimmed = activeNode && !isHighlighted;
          const mx = (p1.x + p2.x) / 2, my = (p1.y + p2.y) / 2;
          return (
            <g key={`a-${i}`}>
              <motion.line
                x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y}
                stroke="#22C55E"
                strokeWidth={isHighlighted ? 3 : 2}
                strokeOpacity={dimmed ? 0.12 : isHighlighted ? 0.85 : 0.4}
                markerEnd={isHighlighted ? "url(#arrowGreen)" : undefined}
                initial={{ pathLength: 0, opacity: 0 }}
                animate={{ pathLength: 1, opacity: 1 }}
                transition={{ duration: 0.8, delay: i * 0.06, ease: [0.4, 0, 0.2, 1] }}
                style={{ transition: "stroke-opacity 0.3s, stroke-width 0.2s" }}
              />
              {showLabels && isHighlighted && a.relationship_type && (
                <text x={mx} y={my - 6} textAnchor="middle" fontSize="8" fontWeight="600" fill="#22C55E" opacity="0.8">
                  {a.relationship_type}
                </text>
              )}
            </g>
          );
        })}

        {/* Opposition lines */}
        {opponents.map((a, i) => {
          const p1 = pos[a.country_a], p2 = pos[a.country_b];
          if (!p1 || !p2) return null;
          const isHighlighted = activeNode === a.country_a || activeNode === a.country_b;
          const dimmed = activeNode && !isHighlighted;
          const mx = (p1.x + p2.x) / 2, my = (p1.y + p2.y) / 2;
          return (
            <g key={`o-${i}`}>
              <motion.line
                x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y}
                stroke="#EF4444"
                strokeWidth={isHighlighted ? 3 : 2}
                strokeOpacity={dimmed ? 0.12 : isHighlighted ? 0.85 : 0.4}
                strokeDasharray="8 4"
                markerEnd={isHighlighted ? "url(#arrowRed)" : undefined}
                initial={{ pathLength: 0, opacity: 0 }}
                animate={{ pathLength: 1, opacity: 1 }}
                transition={{ duration: 0.8, delay: allies.length * 0.06 + i * 0.06, ease: [0.4, 0, 0.2, 1] }}
                style={{ transition: "stroke-opacity 0.3s, stroke-width 0.2s" }}
              />
              {showLabels && isHighlighted && a.relationship_type && (
                <text x={mx} y={my - 6} textAnchor="middle" fontSize="8" fontWeight="600" fill="#EF4444" opacity="0.8">
                  {a.relationship_type}
                </text>
              )}
            </g>
          );
        })}

        {/* Country nodes */}
        {countries.map((c, ci) => {
          const p = pos[c];
          const conn = connCount[c];
          const isAlly = conn.ally > 0;
          const isOpp = conn.opp > 0;
          const nodeColor = isOpp && isAlly ? "#EAB308" : isOpp && !isAlly ? "#EF4444" : isAlly ? "#22C55E" : "#3B82F6";
          const isActive = activeNode === c;
          const dimmed = activeNode && !connectedCountries.has(c);
          const nodeR = 22 + Math.min((conn.ally + conn.opp) * 2, 8);

          // Label position — outside the node
          const angle = (2 * Math.PI * ci / n) - Math.PI / 2;
          const labelDist = nodeR + 16;
          const lx = p.x + labelDist * Math.cos(angle);
          const ly = p.y + labelDist * Math.sin(angle);
          const anchor = Math.abs(Math.cos(angle)) < 0.3 ? "middle" : Math.cos(angle) > 0 ? "start" : "end";

          return (
            <motion.g
              key={c}
              initial={{ scale: 0, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              transition={{ delay: 0.3 + ci * 0.06, duration: 0.4, ease: [0.4, 0, 0.2, 1] }}
              onMouseEnter={() => setHoveredNode(c)}
              onMouseLeave={() => setHoveredNode(null)}
              onClick={() => setSelectedNode((prev) => prev === c ? null : c)}
              style={{ cursor: "pointer", opacity: dimmed ? 0.25 : 1, transition: "opacity 0.3s" }}
            >
              {/* Selection ring */}
              {isActive && (
                <circle cx={p.x} cy={p.y} r={nodeR + 8} fill={`${nodeColor}08`} stroke={nodeColor}
                  strokeWidth="2" strokeOpacity="0.4" strokeDasharray="4 3" />
              )}
              {/* Main circle */}
              <circle cx={p.x} cy={p.y} r={nodeR} fill={`${nodeColor}15`} stroke={nodeColor}
                strokeWidth={isActive ? 3 : 1.5}
                filter={isActive ? "url(#allianceGlow)" : undefined}
                style={{ transition: "stroke-width 0.2s" }} />
              {/* Country name inside */}
              <text x={p.x} y={p.y + 1} textAnchor="middle" fontSize="10" fontWeight="800"
                fill="var(--text)" dominantBaseline="middle">{c}</text>
              {/* Connection count badge */}
              <text x={p.x} y={p.y + 13} textAnchor="middle" fontSize="7" fontWeight="600"
                fill={nodeColor} opacity="0.7">{conn.ally + conn.opp} links</text>
              {/* External label with ally/opp split */}
              {isActive && (
                <text x={lx} y={ly} textAnchor={anchor} fontSize="9" fontWeight="700" fill={nodeColor}>
                  {conn.ally > 0 ? `${conn.ally} ally` : ""}{conn.ally > 0 && conn.opp > 0 ? " · " : ""}{conn.opp > 0 ? `${conn.opp} opp` : ""}
                </text>
              )}
            </motion.g>
          );
        })}
      </motion.svg>

      {/* Detail panel when node is selected */}
      {selectedNode && (
        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          className="rounded-xl border border-[var(--border-color)] bg-[var(--surface2)]/50 p-3 space-y-2"
        >
          <div className="flex items-center gap-2">
            <span className="text-xs font-extrabold text-[var(--text)]">{selectedNode}</span>
            <span className="text-[9px] text-[var(--dim)]">
              {connCount[selectedNode]?.ally || 0} alliances · {connCount[selectedNode]?.opp || 0} oppositions
            </span>
          </div>
          {activeAllies.length > 0 && (
            <div>
              <p className="text-[9px] font-bold text-[#22C55E] uppercase tracking-wider mb-1">Alliances</p>
              {activeAllies.map((a, i) => {
                const other = a.country_a === selectedNode ? a.country_b : a.country_a;
                return (
                  <div key={i} className="flex items-center gap-2 text-[10px] text-[var(--muted)] py-0.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#22C55E]" />
                    <span className="font-semibold">{other}</span>
                    {a.relationship_type && <span className="text-[var(--dim)]">— {a.relationship_type}</span>}
                  </div>
                );
              })}
            </div>
          )}
          {activeOpps.length > 0 && (
            <div>
              <p className="text-[9px] font-bold text-[#EF4444] uppercase tracking-wider mb-1">Oppositions</p>
              {activeOpps.map((a, i) => {
                const other = a.country_a === selectedNode ? a.country_b : a.country_a;
                return (
                  <div key={i} className="flex items-center gap-2 text-[10px] text-[var(--muted)] py-0.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#EF4444]" />
                    <span className="font-semibold">{other}</span>
                    {a.relationship_type && <span className="text-[var(--dim)]">— {a.relationship_type}</span>}
                  </div>
                );
              })}
            </div>
          )}
        </motion.div>
      )}
    </div>
  );
}

function TierBreakdown({ citations }: { citations: { tier: string }[] }) {
  const tierCounts: Record<string, number> = {};
  citations.forEach((c) => { tierCounts[c.tier || "unknown"] = (tierCounts[c.tier || "unknown"] || 0) + 1; });
  const tierEntries = Object.entries(tierCounts).sort((a, b) => b[1] - a[1]);
  const tierColors: Record<string, string> = { curated: "#22C55E", web: "#8B5CF6", official: "#3B82F6", academic: "#22D3EE", news: "#F59E0B", unknown: "#6B7280" };

  return (
    <div>
      <p className="mb-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-[var(--dim)]">By Tier</p>
      <div className="space-y-1.5">
        {tierEntries.map(([tier, count], ti) => {
          const w = (count / citations.length * 100).toFixed(0);
          const tc = tierColors[tier] || "#6B7280";
          return (
            <motion.div
              key={tier}
              className="flex items-center gap-2.5"
              initial={{ opacity: 0, x: -8 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: ti * 0.04, duration: 0.3, ease: [0.4, 0, 0.2, 1] }}
            >
              <span className="w-14 flex-shrink-0 truncate text-right text-[11px] font-semibold capitalize text-[var(--muted)]">{tier}</span>
              <div className="flex-1 h-4 overflow-hidden rounded-lg bg-[var(--bg)]" style={{ border: "1px solid var(--border-color)" }}>
                <motion.div
                  initial={{ width: 0 }}
                  animate={{ width: `${w}%` }}
                  transition={{ duration: 0.6, delay: ti * 0.05, ease: [0.4, 0, 0.2, 1] }}
                  className="h-full rounded-lg"
                  style={{ background: `linear-gradient(90deg, ${tc}80, ${tc})` }}
                />
              </div>
              <span className="w-16 text-right font-mono text-[10px] font-bold" style={{ color: tc }}>{count} ({w}%)</span>
            </motion.div>
          );
        })}
      </div>
    </div>
  );
}
