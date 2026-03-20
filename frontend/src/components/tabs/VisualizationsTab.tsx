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
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5, ease: EASE }}
        className="flex flex-col items-center justify-center py-32 text-center"
      >
        <div className="mb-6 rounded-2xl bg-[var(--surface)] p-6" style={{ boxShadow: "var(--card-shadow)" }}>
          <Activity size={40} className="text-[var(--accent)]" strokeWidth={1.5} />
        </div>
        <p className="text-base font-semibold text-[var(--muted)]" style={{ letterSpacing: "-0.02em" }}>No Analysis Data</p>
        <p className="mt-1 text-sm text-[var(--dim)]">Run a scenario to activate the intelligence dashboard</p>
      </motion.div>
    );
  }

  return (
    <motion.div
      className="mx-auto max-w-[1200px] space-y-8"
      variants={staggerContainer}
      initial="hidden"
      animate="visible"
    >
      {/* ── Decision Banner ── */}
      {risk?.decision && (
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          className="flex items-center justify-between rounded-xl border-2 px-5 py-3"
          style={{ borderColor: decisionColor, background: `color-mix(in srgb, ${decisionColor} 6%, var(--surface))` }}
        >
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-full" style={{ background: `${decisionColor}20` }}>
              <Shield size={20} style={{ color: decisionColor }} />
            </div>
            <div>
              <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Commander&apos;s Assessment</div>
              <div className="text-lg font-extrabold tracking-tight" style={{ color: decisionColor }}>{decision}</div>
            </div>
          </div>
          <div className="text-right">
            <div className="text-[10px] text-[var(--dim)]">Risk Profile: <span className="font-bold text-[var(--muted)]">{presetLabel}</span></div>
            {risk.top_drivers && risk.top_drivers.length > 0 && (
              <div className="text-[10px] text-[var(--dim)]">
                Top drivers: {risk.top_drivers.map((d) => (
                  <span key={d.name} className="ml-1 inline-flex items-center gap-0.5">
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: d.band === "red" ? "#EF4444" : d.band === "amber" ? "#EAB308" : "#22C55E" }} />
                    <span className="font-medium text-[var(--muted)]">{d.name}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        </motion.div>
      )}

      {/* ── ROW 0: Intelligence Summary Stats ── */}
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
        {[
          { label: "Risk Score", value: `${riskScore}%`, sub: (risk?.overall || "n/a").toUpperCase(), color: riskHex(risk?.overall_score || 0), icon: <Target size={16} strokeWidth={1.5} /> },
          { label: "Assessments", value: String(totalAssess), sub: `${countries.length} countries`, color: "#3B82F6", icon: <Shield size={16} strokeWidth={1.5} /> },
          { label: "Compliant", value: String(verdicts.SATISFIED), sub: `${totalAssess ? ((verdicts.SATISFIED / totalAssess) * 100).toFixed(0) : 0}%`, color: "#22C55E", icon: <Shield size={16} strokeWidth={1.5} /> },
          { label: "Violations", value: String(verdicts.CONFLICT), sub: `${sConflicts.length} tensions (${sConflicts.filter(c => c.conflict_confidence_label === "Confirmed").length}✓ ${sConflicts.filter(c => c.conflict_confidence_label === "Tentative").length}? ${sConflicts.filter(c => c.conflict_confidence_label === "Insufficient").length}⚠)`, color: "#EF4444", icon: <AlertTriangle size={16} strokeWidth={1.5} /> },
          { label: "Legal Gaps", value: String(totalViolations), sub: `${gaps.length} policy gaps`, color: "#F59E0B", icon: <AlertTriangle size={16} strokeWidth={1.5} /> },
        ].map((stat, i) => (
          <motion.div
            key={stat.label}
            custom={i}
            variants={cardVariant}
            className="intel-stat-card"
            style={{ "--stat-accent": stat.color } as React.CSSProperties}
          >
            <div className="mb-2 flex items-center gap-2">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg" style={{ background: `${stat.color}15`, color: stat.color }}>
                {stat.icon}
              </span>
              <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-[var(--dim)]">{stat.label}</span>
            </div>
            <div className="font-mono text-[28px] font-extrabold leading-none tracking-tight" style={{ color: stat.color, filter: `drop-shadow(0 0 6px ${stat.color}25)` }}>
              {stat.value}
            </div>
            <div className="mt-1 text-[11px] font-medium text-[var(--dim)]">{stat.sub}</div>
          </motion.div>
        ))}
      </div>

      {/* ── ROW 1: Risk Gauge + Donut + Confidence ── */}
      <div className="grid gap-6 lg:grid-cols-3">
        <VizCard title="Overall Risk Score" icon={<Target size={15} strokeWidth={1.5} />} badge={`${(risk?.overall || "N/A").toUpperCase()}`} badgeColor={riskHex(risk?.overall_score || 0)} idx={0}>
          <RiskGauge score={risk?.overall_score || 0} level={risk?.overall || "low"} />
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
        <div className="space-y-3">
          {countryEntries.map(([country, stats], ci) => (
            <motion.div
              key={country}
              className="group flex items-center gap-3"
              initial={{ opacity: 0, x: -12 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: ci * 0.04, duration: 0.4, ease: EASE }}
            >
              <span className="w-28 flex-shrink-0 truncate text-right text-xs font-semibold text-[var(--muted)] transition-colors group-hover:text-[var(--text)]">{country}</span>
              <div className="flex h-6 flex-1 overflow-hidden rounded-lg bg-[var(--bg)]" style={{ border: "1px solid var(--border-color)" }}>
                {stats.sat > 0 && (
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${(stats.sat / maxCountryTotal * 100).toFixed(1)}%` }}
                    transition={{ duration: 0.7, delay: ci * 0.03, ease: EASE }}
                    className="h-full"
                    style={{ background: "linear-gradient(90deg, #22C55E, #16A34A)" }}
                  />
                )}
                {stats.con > 0 && (
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${(stats.con / maxCountryTotal * 100).toFixed(1)}%` }}
                    transition={{ duration: 0.7, delay: ci * 0.03 + 0.05, ease: EASE }}
                    className="h-full"
                    style={{ background: "linear-gradient(90deg, #EF4444, #DC2626)" }}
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
              <span className="w-20 text-right font-mono text-[10px] text-[var(--dim)] transition-colors group-hover:text-[var(--muted)]">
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
                    className="group flex items-center gap-3"
                    initial={{ opacity: 0, x: -8 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: di * 0.05, duration: 0.3, ease: EASE }}
                    title={tooltipParts.filter(Boolean).join(" · ")}
                  >
                    {/* Traffic light dot */}
                    <span className="flex h-3.5 w-3.5 flex-shrink-0 items-center justify-center rounded-full" style={{ background: bandColor, boxShadow: `0 0 6px ${bandColor}50` }} />
                    {/* DIME-FIL tag */}
                    <span className="w-5 flex-shrink-0 text-center text-[9px] font-extrabold text-[var(--dim)]">{d.dime_fil || "?"}</span>
                    <span className="w-24 flex-shrink-0 truncate text-right text-xs font-semibold text-[var(--muted)]">{d.dime_fil_label || (d.name.charAt(0).toUpperCase() + d.name.slice(1))}</span>
                    <div className="flex-1 h-4 rounded-lg bg-[var(--bg)] overflow-hidden" style={{ border: "1px solid var(--border-color)" }}>
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${(d.score * 100).toFixed(0)}%` }}
                        transition={{ duration: 0.7, delay: di * 0.06, ease: EASE }}
                        className="h-full rounded-lg transition-shadow group-hover:shadow-[0_0_12px_var(--glow)]"
                        style={{
                          background: dampened
                            ? `repeating-linear-gradient(90deg, ${bandColor}70, ${bandColor}90 4px, ${bandColor}50 4px, ${bandColor}70 8px)`
                            : `linear-gradient(90deg, ${bandColor}90, ${bandColor})`,
                          "--glow": `${bandColor}40`,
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
              <div className="flex h-9 overflow-hidden rounded-xl" style={{ border: "1px solid var(--border-color)" }}>
                {stages.map((s, si) => (
                  <motion.div
                    key={s.label}
                    initial={{ width: 0, opacity: 0 }}
                    animate={{ width: `${Math.max((s.ms / totalStageMs) * 100, 6).toFixed(1)}%`, opacity: 1 }}
                    transition={{ duration: 0.6, delay: si * 0.08, ease: EASE }}
                    className="flex items-center justify-center text-[9px] font-bold text-white"
                    style={{
                      background: `linear-gradient(135deg, ${s.color}, ${s.color}CC)`,
                    }}
                    title={`${s.label}: ${s.ms}ms`}
                  >
                    <span className="truncate px-1">{s.label}</span>
                  </motion.div>
                ))}
              </div>
              <div className="mt-3 flex flex-wrap gap-4">
                {stages.map((s) => (
                  <div key={s.label} className="flex items-center gap-2 text-[11px] text-[var(--muted)]">
                    <span className="h-2.5 w-2.5 rounded-full" style={{ background: s.color, boxShadow: `0 0 6px ${s.color}40` }} />
                    <span className="font-medium">{s.label}</span>
                    <span className="font-mono font-bold" style={{ color: s.color }}>{s.ms}ms</span>
                    <span className="text-[var(--dim)]">({((s.ms / totalStageMs) * 100).toFixed(0)}%)</span>
                  </div>
                ))}
              </div>
            </>
          ) : <EmptyState text="No timing data" />}
        </VizCard>
      </div>

      {/* ── ROW 5: Agencies + Evidence + Stakeholders ── */}
      <div className="grid gap-6 lg:grid-cols-3">
        <VizCard title="Top Agencies" icon={<Building2 size={15} strokeWidth={1.5} />} badge={`${Object.keys(agencyStats).length} total`} idx={8}>
          {topAgencies.length > 0 ? (
            <div className="flex flex-col gap-2.5">
              {topAgencies.map(([name, s], ai) => {
                const satW = (s.sat / maxAgency) * 100;
                const conW = (s.con / maxAgency) * 100;
                const othW = (s.other / maxAgency) * 100;
                return (
                  <motion.div
                    key={name}
                    className="group flex items-center gap-3"
                    initial={{ opacity: 0, x: -12 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: ai * 0.04, duration: 0.4, ease: EASE }}
                  >
                    <span className="w-[110px] flex-shrink-0 truncate text-right text-[10px] font-medium text-[var(--dim)] transition-colors group-hover:text-[var(--muted)]" title={name}>
                      {name}
                    </span>
                    <div className="flex flex-1 items-center gap-px overflow-hidden rounded-md" style={{ height: 16, background: "var(--glass-bg)" }}>
                      {s.sat > 0 && (
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${satW}%` }}
                          transition={{ duration: 0.6, delay: ai * 0.04, ease: EASE }}
                          className="h-full"
                          style={{ background: "linear-gradient(90deg, #22C55E, #16A34A)", minWidth: 3 }}
                        />
                      )}
                      {s.con > 0 && (
                        <motion.div
                          initial={{ width: 0 }}
                          animate={{ width: `${conW}%` }}
                          transition={{ duration: 0.6, delay: ai * 0.04 + 0.05, ease: EASE }}
                          className="h-full"
                          style={{ background: "linear-gradient(90deg, #EF4444, #DC2626)", minWidth: 3 }}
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
              <div className="mt-1 flex items-center justify-center gap-5">
                {[{ color: "#22C55E", label: "Compliant" }, { color: "#EF4444", label: "Violation" }, { color: "#6B7280", label: "Other" }].map((item) => (
                  <div key={item.label} className="flex items-center gap-1.5 text-[10px] text-[var(--dim)]">
                    <span className="inline-block h-2 w-2 rounded-full" style={{ background: item.color }} />
                    {item.label}
                  </div>
                ))}
              </div>
            </div>
          ) : <EmptyState text="No agency data" />}
        </VizCard>

        <VizCard title="Source Reliability" icon={<BookOpen size={15} strokeWidth={1.5} />} idx={9}>
          <div className="flex items-center justify-center gap-8">
            <div className="text-center">
              <ProgressRing pct={evPct} color="#3B82F6" />
              <p className="mt-2 text-[11px] font-semibold text-[var(--muted)]">Evidence Coverage</p>
              <p className="text-[10px] text-[var(--dim)]">{withEvidence}/{totalAssess} have quotes</p>
            </div>
            <div className="text-center">
              <ProgressRing pct={confPct} color="#22C55E" />
              <p className="mt-2 text-[11px] font-semibold text-[var(--muted)]">High Confidence</p>
              <p className="text-[10px] text-[var(--dim)]">{highConf}/{totalAssess} above 70%</p>
            </div>
          </div>
        </VizCard>

        <VizCard title="Alliance / Opposition Map" icon={<Users size={15} strokeWidth={1.5} />} badge={`${allies.length + opponents.length} links`} idx={10}>
          {allies.length + opponents.length > 0 ? (
            <>
              <StakeholderGraph allies={allies} opponents={opponents} />
              <Legend items={[{ color: "#22C55E", label: "Alliance" }, { color: "#EF4444", label: "Opposition" }]} />
            </>
          ) : <EmptyState text="No stakeholder relationships detected" />}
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
                    className="flex-1 rounded-xl p-4 transition-shadow hover:shadow-lg"
                    style={{
                      minWidth: 90,
                      background: `linear-gradient(135deg, ${c}12, ${c}06)`,
                      border: `1px solid ${c}30`,
                      flex: viols.length,
                    }}
                  >
                    <div className="text-xs font-bold" style={{ color: c }}>{country}</div>
                    <div className="font-mono text-2xl font-extrabold leading-tight" style={{ color: c, filter: `drop-shadow(0 0 4px ${c}30)` }}>{viols.length}</div>
                    {agencies.map((ag) => <div key={ag} className="truncate text-[9px] text-[var(--muted)]" title={ag}>{ag}</div>)}
                    {viols.length > agencies.length && <div className="text-[9px] text-[var(--dim)]">+{viols.length - agencies.length} more</div>}
                  </motion.div>
                );
              })}
            </div>
          ) : (
            <div className="flex flex-col items-center justify-center gap-3 py-10">
              <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-[#22C55E15]">
                <Shield size={24} className="text-[#22C55E]" strokeWidth={1.5} />
              </div>
              <span className="text-sm font-semibold text-[var(--green)]">No Violations Detected</span>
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
  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible" className="glass-card p-6">
      <h3 className="mb-4 flex items-center gap-2.5 text-[13px] font-semibold text-[var(--muted)]" style={{ letterSpacing: "-0.01em" }}>
        <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--accent-glow)] text-[var(--accent)]">{icon}</span>
        <span className="flex-1">{title}</span>
        {badge && (
          <span className="intel-badge intel-badge-info" style={badgeColor ? {
            background: `linear-gradient(135deg, ${badgeColor}18, ${badgeColor}08)`,
            color: badgeColor,
            borderColor: `${badgeColor}25`,
          } : {}}>
            {badge}
          </span>
        )}
      </h3>
      {children}
    </motion.div>
  );
}

function EmptyState({ text }: { text: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-8">
      <div className="h-8 w-8 rounded-lg bg-[var(--surface2)] flex items-center justify-center">
        <BarChart3 size={16} className="text-[var(--dim)]" strokeWidth={1.5} />
      </div>
      <span className="text-xs font-medium text-[var(--dim)]">{text}</span>
    </div>
  );
}

function Legend({ items }: { items: { color: string; label: string }[] }) {
  return (
    <div className="mt-4 flex flex-wrap gap-4">
      {items.map((item) => (
        <div key={item.label} className="flex items-center gap-2 text-[10px] font-medium text-[var(--muted)]">
          <span className="h-2.5 w-2.5 rounded-full" style={{ background: item.color, boxShadow: `0 0 4px ${item.color}30` }} />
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

  const barAreaH = 100;
  return (
    <div className="flex items-end gap-1.5" style={{ height: 140 }}>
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
            <span className="font-mono text-[8px] font-bold transition-colors"
              style={{ color: isHovered ? colors[i] : "var(--dim)" }}>
              {count || ""}
            </span>
            <div className="flex w-full items-end justify-center" style={{ height: barAreaH }}>
              <motion.div
                initial={{ height: 0 }}
                animate={{ height: Math.max(barH, count > 0 ? 6 : 2) }}
                transition={{ duration: 0.6, delay: i * 0.04, ease: [0.4, 0, 0.2, 1] }}
                className="w-full rounded-t-md transition-all"
                style={{
                  background: count > 0
                    ? `linear-gradient(180deg, ${colors[i]}, ${colors[i]}90)`
                    : `${colors[i]}20`,
                  boxShadow: isHovered && count > 0 ? `0 0 10px ${colors[i]}40` : "none",
                  transform: isHovered ? "scaleY(1.05)" : "scaleY(1)",
                  transformOrigin: "bottom",
                }}
              />
            </div>
            <span className="text-[7px] font-medium text-[var(--dim)]">{labels[i]}</span>
          </div>
        );
      })}
    </div>
  );
}

function HeatmapTable({ countries, sevMap, confLabelMap, balanceMap }: { countries: string[]; sevMap: Record<string, number>; confLabelMap?: Record<string, string>; balanceMap?: Record<string, string> }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-center text-[10px]">
        <thead>
          <tr>
            <th className="p-1.5" />
            {countries.map((c) => (
              <th key={c} className="p-1.5 font-semibold text-[var(--muted)]">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {countries.map((row) => (
            <tr key={row} className="transition-colors hover:bg-[var(--glass-bg)]">
              <td className="p-1.5 text-right font-semibold text-[var(--muted)]">{row}</td>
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
    <div className="overflow-x-auto rounded-lg" style={{ border: "1px solid var(--border-color)" }}>
      <table className="w-full border-collapse text-center text-[10px]">
        <thead>
          <tr style={{ background: "var(--glass-bg)" }}>
            <th className="px-3 py-2" />
            {verdictTypes.map((v) => (
              <th key={v} className="px-3 py-2 text-[10px] font-bold tracking-wide" style={{ color: verdictColors[v] }}>{verdictLabels[v]}</th>
            ))}
            <th className="px-3 py-2 text-[10px] font-bold tracking-wide text-[var(--muted)]">Total</th>
          </tr>
        </thead>
        <tbody>
          {countryNames.map((country) => {
            const cs = byCountry[country];
            return (
              <tr key={country} className="transition-colors hover:bg-[var(--glass-bg)]"
                style={{ borderTop: "1px solid var(--border-color)" }}>
                <td className="px-3 py-2.5 text-right text-[10px] font-bold tracking-wide text-[var(--muted)]">{country}</td>
                {verdictTypes.map((v) => {
                  const count = matrix[`${country}|${v}`] || 0;
                  const intensity = count > 0 ? 0.2 + (count / maxCell) * 0.5 : 0;
                  const hex = Math.round(intensity * 255).toString(16).padStart(2, "0");
                  return (
                    <td key={v} className="px-3 py-2.5">
                      <span className="inline-block rounded-md px-2.5 py-1 font-mono text-[9px] font-bold tracking-wider"
                        style={{
                          minWidth: 36,
                          background: count > 0 ? `${verdictColors[v]}${hex}` : "transparent",
                          border: count > 0 ? `1px solid ${verdictColors[v]}40` : "1px solid transparent",
                          color: count > 0 ? "#fff" : "var(--dim)",
                        }}>
                        {count || "—"}
                      </span>
                    </td>
                  );
                })}
                <td className="px-3 py-2.5">
                  <span className="font-mono text-[10px] font-bold text-[var(--muted)]">{cs.total}</span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function StakeholderGraph({ allies, opponents }: { allies: { country_a: string; country_b: string }[]; opponents: { country_a: string; country_b: string }[] }) {
  const [hoveredNode, setHoveredNode] = useState<string | null>(null);
  const countrySet = new Set<string>();
  allies.forEach((a) => { countrySet.add(a.country_a); countrySet.add(a.country_b); });
  opponents.forEach((a) => { countrySet.add(a.country_a); countrySet.add(a.country_b); });
  const countries = [...countrySet];
  if (countries.length === 0) return null;

  const n = countries.length;
  const cx = 140, cy = 105, r = 75;
  const pos: Record<string, { x: number; y: number }> = {};
  countries.forEach((c, i) => {
    const angle = (2 * Math.PI * i / n) - Math.PI / 2;
    pos[c] = { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
  });

  return (
    <motion.svg
      viewBox="0 0 280 210"
      className="mx-auto block w-full max-w-xs"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
    >
      <defs>
        <filter id="nodeGlow" x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur stdDeviation="3" result="blur" />
          <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
      </defs>

      {/* Alliance lines with draw animation */}
      {allies.map((a, i) => {
        const p1 = pos[a.country_a], p2 = pos[a.country_b];
        if (!p1 || !p2) return null;
        const isHighlighted = hoveredNode === a.country_a || hoveredNode === a.country_b;
        return (
          <motion.line
            key={`a-${i}`}
            x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y}
            stroke="#22C55E"
            strokeWidth={isHighlighted ? 3 : 2}
            strokeOpacity={isHighlighted ? 0.9 : 0.45}
            initial={{ pathLength: 0, opacity: 0 }}
            animate={{ pathLength: 1, opacity: 1 }}
            transition={{ duration: 0.8, delay: i * 0.08, ease: [0.4, 0, 0.2, 1] }}
          />
        );
      })}

      {/* Opposition lines with draw animation */}
      {opponents.map((a, i) => {
        const p1 = pos[a.country_a], p2 = pos[a.country_b];
        if (!p1 || !p2) return null;
        const isHighlighted = hoveredNode === a.country_a || hoveredNode === a.country_b;
        return (
          <motion.line
            key={`o-${i}`}
            x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y}
            stroke="#EF4444"
            strokeWidth={isHighlighted ? 3 : 2}
            strokeOpacity={isHighlighted ? 0.9 : 0.45}
            strokeDasharray="6 4"
            initial={{ pathLength: 0, opacity: 0 }}
            animate={{ pathLength: 1, opacity: 1 }}
            transition={{ duration: 0.8, delay: allies.length * 0.08 + i * 0.08, ease: [0.4, 0, 0.2, 1] }}
          />
        );
      })}

      {/* Country nodes */}
      {countries.map((c, ci) => {
        const p = pos[c];
        const isAlly = allies.some((a) => a.country_a === c || a.country_b === c);
        const isOpp = opponents.some((a) => a.country_a === c || a.country_b === c);
        const nodeColor = isOpp && !isAlly ? "#EF4444" : isAlly ? "#22C55E" : "#3B82F6";
        const isHovered = hoveredNode === c;

        return (
          <motion.g
            key={c}
            initial={{ scale: 0, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ delay: 0.3 + ci * 0.06, duration: 0.4, ease: [0.4, 0, 0.2, 1] }}
            onMouseEnter={() => setHoveredNode(c)}
            onMouseLeave={() => setHoveredNode(null)}
            style={{ cursor: "pointer" }}
          >
            {/* Glow ring on hover */}
            {isHovered && (
              <circle cx={p.x} cy={p.y} r="24" fill={`${nodeColor}10`} stroke={nodeColor}
                strokeWidth="1" strokeOpacity="0.3" />
            )}
            <circle cx={p.x} cy={p.y} r="18" fill={`${nodeColor}18`} stroke={nodeColor}
              strokeWidth={isHovered ? 2.5 : 1.5}
              filter={isHovered ? "url(#nodeGlow)" : undefined} />
            <text x={p.x} y={p.y + 4} textAnchor="middle" fontSize="8.5" fontWeight="700"
              fill="var(--text)">{c}</text>
          </motion.g>
        );
      })}
    </motion.svg>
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
