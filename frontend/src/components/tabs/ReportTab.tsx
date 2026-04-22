"use client";

import { useMemo, useState, useCallback } from "react";
import { useTheme } from "next-themes";
import { motion, AnimatePresence } from "framer-motion";
import {
  FileText, FileDown, Shield, AlertTriangle, Scale, Target,
  ChevronDown, ChevronRight, Gavel, BookOpen, Zap, Globe,
  CheckCircle2, XCircle, HelpCircle, TrendingUp, Users, Copy, Check,
} from "lucide-react";
import { useAppStore } from "@/lib/store";
import { downloadDocx } from "@/lib/api";
import type { ScenarioResult } from "@/lib/api";
import { riskHex } from "@/lib/utils";
import ReportCard, { cardVariant, CopyFullBriefButton } from "@/components/report/ReportCard";
import { PageStagger } from "@/components/motion/FadeIn";
import { stripEaIds, FormattedSummary, CiteLinked } from "@/components/report/CitationUtils";
import { SourcesSection } from "@/components/report/ReportSections";
import { DownloadReceiptButton, PrintReportButton, FeedbackButton } from "@/components/report/ReportActions";
import CountryAssessments from "@/components/report/CountryAssessments";
import DecisionMatrix from "@/components/report/DecisionMatrix";

/* ── DOCX Download Button ── */
function DownloadDocxButton({ data }: { data: ScenarioResult }) {
  const [loading, setLoading] = useState(false);
  const handleDownload = useCallback(async () => {
    setLoading(true);
    try {
      const blob = await downloadDocx(data);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `arctic_legal_brief_${new Date().toISOString().slice(0, 16).replace(/[:-]/g, "")}.docx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.error("DOCX export failed:", err);
    } finally {
      setLoading(false);
    }
  }, [data]);
  return (
    <button onClick={handleDownload} disabled={loading}
      className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text)] hover:bg-[var(--surface2)] transition-colors disabled:opacity-50">
      <FileDown size={14} className={loading ? "animate-pulse" : ""} />
      {loading ? "Generating..." : "Download DOCX"}
    </button>
  );
}

/* ── Quick stat pill ── */
function StatPill({ icon, label, value, color }: { icon: React.ReactNode; label: string; value: string | number; color: string }) {
  return (
    <div className="flex items-center gap-2 rounded-xl px-3 py-2 backdrop-blur-sm" style={{ background: `${color}30`, border: `1.5px solid ${color}55`, boxShadow: `0 0 12px ${color}25` }}>
      <span style={{ color, filter: "brightness(1.3)" }}>{icon}</span>
      <div>
        <p className="text-[9px] font-bold uppercase tracking-wider text-white/70">{label}</p>
        <p className="text-xs font-extrabold" style={{ color, filter: "brightness(1.3)" }}>{value}</p>
      </div>
    </div>
  );
}

/* ── Section jump link ── */
function JumpLink({ label, section, active, onClick }: { label: string; section: string; active: boolean; onClick: (s: string) => void }) {
  return (
    <button onClick={() => onClick(section)}
      className={`rounded-lg px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider transition-all ${active ? "bg-[var(--accent-glow)] text-[var(--accent)]" : "text-[var(--dim)] hover:text-[var(--text)] hover:bg-[var(--surface2)]"}`}>
      {label}
    </button>
  );
}

export default function ReportTab() {
  const { scenarioData } = useAppStore();
  const { theme } = useTheme();
  const isLight = theme === "light";
  const [activeSection, setActiveSection] = useState("bluf");
  const [expandedCoas, setExpandedCoas] = useState<Set<number>>(new Set([0]));

  const data = scenarioData;

  const { citeTitleMap, citeUrlMap, citeNumberMap } = useMemo(() => {
    const titleMap: Record<string, string> = {};
    const urlMap: Record<string, string> = {};
    const numberMap: Record<string, number> = {};
    (data?.citation_details || []).forEach((c, idx) => {
      titleMap[c.source_id] = c.title || "";
      if (c.url) urlMap[c.source_id] = c.url;
      numberMap[c.source_id] = idx + 1;
    });
    return { citeTitleMap: titleMap, citeUrlMap: urlMap, citeNumberMap: numberMap };
  }, [data?.citation_details]);

  const reportDate = useMemo(() => {
    const ts = data?.run_manifest?.timestamp;
    const d = ts ? new Date(ts) : new Date();
    return d.toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }, [data?.run_manifest?.timestamp]);

  const toggleCoa = (i: number) => setExpandedCoas(prev => { const n = new Set(prev); if (n.has(i)) n.delete(i); else n.add(i); return n; });

  // Computed stats
  const riskLevel = data?.risk?.overall || "unknown";
  const riskScore = data?.risk?.overall_score != null ? Math.round(data.risk.overall_score * 100) : 0;
  const countries = data?.diagnostics?.countries || [];
  const assessmentCount = (data?.assessments || []).length;
  const satisfiedCount = (data?.assessments || []).filter(a => a.verdict === "SATISFIED").length;
  const conflictCount = (data?.assessments || []).filter(a => a.verdict === "CONFLICT").length;
  const confidenceComposite = data?.confidence_decomposition?.composite;
  const confidencePct = confidenceComposite != null ? Math.round(confidenceComposite * 100) : null;
  const findingsCount = (data?.key_findings || []).length;
  const coaCount = (data?.recommended_actions || []).length;
  const caveatCount = (data?.legal_caveats || []).length;
  const conflictsCount = (data?.structured_conflicts || []).length;
  const sourceCount = (data?.citation_details || []).length;

  if (!data) {
    return (
      <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.6 }} className="flex flex-col items-center justify-center py-28 text-center">
        <motion.div initial={{ scale: 0.8, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
          className="mb-5 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] shadow-xl shadow-[var(--accent)]/20">
          <FileText size={28} className="text-white" />
        </motion.div>
        <motion.h2 initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.2 }}
          className="text-xl font-extrabold tracking-tight"
          style={isLight ? { color: "#111111" } : { background: "linear-gradient(135deg, var(--text) 0%, var(--accent) 50%, #8B5CF6 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>
          JAG Legal Brief
        </motion.h2>
        <motion.p initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.3 }} className="mt-2 text-sm text-[var(--muted)] max-w-md">
          Run a scenario analysis to generate a comprehensive legal brief with risk assessments, treaty obligations, and recommended courses of action.
        </motion.p>
      </motion.div>
    );
  }

  return (
    <PageStagger className="mx-auto max-w-7xl space-y-5">
      {/* Print-only branded header */}
      <div className="print-header">
        <h1>ARCTIC POLICY INTELLIGENCE ENGINE</h1>
        <p>JAG Decision Support Brief &mdash; {reportDate}</p>
        <p>{countries.join(", ")} &bull; {assessmentCount} Obligations Evaluated</p>
        {data.run_manifest?.run_id && <p style={{ fontSize: 9, color: "#9ca3af" }}>Run ID: {data.run_manifest.run_id}</p>}
      </div>

      {/* ═══════════════════════════════════════════════════════
          HERO BANNER
         ═══════════════════════════════════════════════════════ */}
      <motion.div custom={0} variants={cardVariant} initial="hidden" animate="visible"
        className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-[var(--accent)] via-[#7C3AED] to-[#8B5CF6] p-6 text-white shadow-xl shadow-[var(--accent)]/15">
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-white/10 backdrop-blur-sm">
              <Gavel size={22} />
            </div>
            <div>
              <h2 className="text-base font-bold tracking-widest uppercase">JAG Decision Support Brief</h2>
              <p className="text-xs font-medium opacity-80">Arctic Legal Intelligence System</p>
            </div>
            <div className="ml-auto flex items-center gap-2">
              {data.risk?.overall && (
                <span className={`rounded-lg px-3 py-1.5 text-xs font-extrabold uppercase tracking-wider ${riskLevel === "GO" ? "bg-emerald-500/25 text-emerald-200" : riskLevel === "NO GO" ? "bg-red-500/25 text-red-200" : "bg-amber-500/25 text-amber-200"}`}>
                  {riskLevel}
                </span>
              )}
            </div>
          </div>
          <p className="text-[11px] opacity-60 mb-3">
            {reportDate} • {countries.length} Nations • {assessmentCount} Obligations • {sourceCount} Sources
          </p>
          {/* Quick stats row */}
          <div className="flex flex-wrap gap-2 mb-3">
            <StatPill icon={<Target size={12} />} label="Risk Score" value={`${riskScore}%`} color={riskHex(data.risk?.overall_score || 0)} />
            {confidencePct != null && <StatPill icon={<Shield size={12} />} label="Confidence" value={`${confidencePct}%`} color={confidencePct >= 70 ? "#22C55E" : confidencePct >= 40 ? "#EAB308" : "#EF4444"} />}
            <StatPill icon={<CheckCircle2 size={12} />} label="Satisfied" value={satisfiedCount} color="#22C55E" />
            <StatPill icon={<XCircle size={12} />} label="Conflicts" value={conflictCount} color="#EF4444" />
            {findingsCount > 0 && <StatPill icon={<BookOpen size={12} />} label="Findings" value={findingsCount} color="#3B82F6" />}
            {coaCount > 0 && <StatPill icon={<Zap size={12} />} label="Options" value={coaCount} color="#8B5CF6" />}
          </div>
          {/* Section quick-jump nav */}
          <div className="flex flex-wrap gap-1" data-print-hide>
            {data.bluf && <JumpLink label="Bottom Line" section="bluf" active={activeSection === "bluf"} onClick={s => { setActiveSection(s); document.getElementById("brief-bluf")?.scrollIntoView({ behavior: "smooth" }); }} />}
            {data.executive_summary && <JumpLink label="Analysis" section="analysis" active={activeSection === "analysis"} onClick={s => { setActiveSection(s); document.getElementById("brief-analysis")?.scrollIntoView({ behavior: "smooth" }); }} />}
            {findingsCount > 0 && <JumpLink label="Findings" section="findings" active={activeSection === "findings"} onClick={s => { setActiveSection(s); document.getElementById("brief-findings")?.scrollIntoView({ behavior: "smooth" }); }} />}
            {coaCount > 0 && <JumpLink label="Options" section="options" active={activeSection === "options"} onClick={s => { setActiveSection(s); document.getElementById("brief-options")?.scrollIntoView({ behavior: "smooth" }); }} />}
            {caveatCount > 0 && <JumpLink label="Unresolved" section="caveats" active={activeSection === "caveats"} onClick={s => { setActiveSection(s); document.getElementById("brief-caveats")?.scrollIntoView({ behavior: "smooth" }); }} />}
            <JumpLink label="Sources" section="sources" active={activeSection === "sources"} onClick={s => { setActiveSection(s); document.getElementById("brief-sources")?.scrollIntoView({ behavior: "smooth" }); }} />
          </div>
          <div className="mt-3"><CopyFullBriefButton data={data} /></div>
        </div>
        <div className="absolute -right-8 -top-8 h-40 w-40 rounded-full bg-white/5" />
        <div className="absolute -bottom-6 -right-6 h-24 w-24 rounded-full bg-white/5" />
        <div className="absolute top-0 left-0 right-0 h-px bg-gradient-to-r from-transparent via-white/20 to-transparent" />
      </motion.div>

      {/* ═══════════════════════════════════════════════════════
          RISK OVERVIEW BAR
         ═══════════════════════════════════════════════════════ */}
      {data.risk?.dimensions && data.risk.dimensions.length > 0 && (
        <motion.div custom={0.3} variants={cardVariant} initial="hidden" animate="visible"
          className="relative overflow-hidden rounded-2xl">
          <div className="absolute inset-0 rounded-2xl opacity-40" style={{ padding: "1px", background: `linear-gradient(135deg, ${riskHex(data.risk?.overall_score || 0)}50, transparent 30%, transparent 70%, ${riskHex(data.risk?.overall_score || 0)}30)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
          <div className="relative p-5 backdrop-blur-xl" style={{ background: isLight ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: isLight ? "0 2px 8px rgba(0,0,0,0.06)" : undefined }}>
            <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${riskHex(data.risk?.overall_score || 0)}50, transparent)` }} />
            <div className="flex items-center gap-2 mb-3">
              <AlertTriangle size={14} style={{ color: riskHex(data.risk?.overall_score || 0) }} />
              <h3 className="text-[11px] font-bold uppercase tracking-[0.15em] text-[var(--muted)]">Risk Dimensions</h3>
              <span className="ml-auto rounded-full px-2 py-0.5 text-[10px] font-bold uppercase" style={{ background: `${riskHex(data.risk?.overall_score || 0)}15`, color: riskHex(data.risk?.overall_score || 0) }}>
                Overall {riskScore}%
              </span>
            </div>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {data.risk.dimensions.map(d => (
                <div key={d.name} className="flex items-center gap-2">
                  <span className="w-20 truncate text-right text-[10px] font-medium text-[var(--dim)]">{d.name.charAt(0).toUpperCase() + d.name.slice(1)}</span>
                  <div className="flex-1 h-2 rounded-full bg-[var(--surface2)] overflow-hidden">
                    <div className="h-full rounded-full transition-all duration-700" style={{ width: `${(d.score * 100).toFixed(0)}%`, background: riskHex(d.score) }} />
                  </div>
                  <span className="w-8 text-right font-mono text-[10px] font-bold" style={{ color: riskHex(d.score) }}>{(d.score * 100).toFixed(0)}%</span>
                </div>
              ))}
            </div>
          </div>
        </motion.div>
      )}

      {/* ═══════════════════════════════════════════════════════
          1. BOTTOM LINE (BLUF)
         ═══════════════════════════════════════════════════════ */}
      {data.bluf && (
        <div id="brief-bluf">
          <ReportCard title="BOTTOM LINE UP FRONT" idx={0.8} accentBorder="var(--accent)" copyKey="bluf" data={data} citeTitleMap={citeTitleMap}
            headerExtra={data.risk?.overall ? <span className={`risk-badge ${data.risk.overall}`}>{data.risk.overall}</span> : undefined}>
            <div className="space-y-3">
              <p className="text-sm leading-[1.85] text-[var(--text)] font-medium">
                <CiteLinked text={stripEaIds(data.bluf)} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
              </p>
              {/* Country tags */}
              {countries.length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-2 border-t border-[var(--border-color)]/30">
                  <Globe size={11} className="text-[var(--dim)] mt-0.5" />
                  {countries.map(c => (
                    <span key={c} className="rounded-md bg-[var(--surface2)] px-2 py-0.5 text-[10px] font-semibold text-[var(--text)]">{c}</span>
                  ))}
                </div>
              )}
            </div>
          </ReportCard>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════
          2. ANALYSIS
         ═══════════════════════════════════════════════════════ */}
      {data.executive_summary && (
        <div id="brief-analysis">
          <ReportCard title="LEGAL ANALYSIS" idx={1} copyKey="executive_summary" data={data} citeTitleMap={citeTitleMap}>
            <FormattedSummary text={data.executive_summary} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
          </ReportCard>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════
          3. KEY FINDINGS
         ═══════════════════════════════════════════════════════ */}
      {findingsCount > 0 && (
        <div id="brief-findings">
          <ReportCard title={`KEY FINDINGS (${findingsCount})`} idx={1.5} accentBorder="#3B82F6" copyKey="key_findings" data={data} citeTitleMap={citeTitleMap}>
            <div className="space-y-2">
              {(data.key_findings || []).map((f, i) => {
                const tagMatch = f.match(/^\[(\w+)\]/);
                const tag = tagMatch ? tagMatch[1] : null;
                const tagColor = tag === "LAW" ? "#6366F1" : tag === "POLICY" ? "#3B82F6" : tag === "FACT" ? "#22C55E" : tag === "GAP" ? "#EF4444" : "#6B7280";
                return (
                  <div key={i} className="flex gap-3 items-start rounded-lg p-2.5 hover:bg-[var(--surface2)]/30 transition-colors">
                    <span className="mt-0.5 flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-lg text-[10px] font-bold" style={{ background: `${tagColor}15`, color: tagColor, border: `1px solid ${tagColor}25` }}>
                      {i + 1}
                    </span>
                    <div className="flex-1 min-w-0">
                      {tag && (
                        <span className="inline-block rounded px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wider mb-1 mr-1" style={{ background: `${tagColor}15`, color: tagColor }}>
                          {tag}
                        </span>
                      )}
                      <span className="text-xs leading-relaxed text-[var(--text)]">
                        <CiteLinked text={stripEaIds(tag ? f.replace(/^\[\w+\]\s*/, "") : f)} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          </ReportCard>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════
          4. AUTHORITIES & CONSTRAINTS
         ═══════════════════════════════════════════════════════ */}
      {(data.authorities_and_constraints || []).length > 0 && (
        <ReportCard title={`APPLICABLE LAW (${(data.authorities_and_constraints || []).length})`} idx={1.8} accentBorder="#6366F1" citeTitleMap={citeTitleMap}>
          <div className="grid gap-2 sm:grid-cols-2">
            {(data.authorities_and_constraints || []).map((auth, i) => {
              const name = typeof auth === "string" ? auth : auth.authority;
              const constraint = typeof auth === "object" ? auth.constraint : null;
              return (
                <div key={i} className="rounded-lg border border-[var(--border-color)]/50 bg-[var(--surface)]/60 p-3 hover:border-[var(--accent)]/30 transition-colors">
                  <div className="flex items-start gap-2">
                    <Scale size={12} className="text-[var(--accent)] mt-0.5 flex-shrink-0" />
                    <div>
                      <p className="text-xs font-bold text-[var(--text)]">{name}</p>
                      {constraint && <p className="mt-1 text-[11px] leading-relaxed text-[var(--muted)]">{constraint}</p>}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </ReportCard>
      )}

      {/* ═══════════════════════════════════════════════════════
          5. COURSES OF ACTION (OPTIONS)
         ═══════════════════════════════════════════════════════ */}
      {coaCount > 0 && (
        <div id="brief-options">
          <ReportCard title={`COURSES OF ACTION (${coaCount})`} idx={2} citeTitleMap={citeTitleMap}>
            <div className="space-y-3">
              {(data.recommended_actions || []).map((coa, i) => {
                const riskLvl = typeof coa === "object" ? coa.risk_level : undefined;
                const riskColor = riskLvl === "low" ? "#22C55E" : riskLvl === "high" ? "#EF4444" : "#F59E0B";
                const expanded = expandedCoas.has(i);
                const action = typeof coa === "string" ? coa : coa.action || "";
                return (
                  <motion.div key={i} layout className="overflow-hidden rounded-xl border transition-colors"
                    style={{ borderColor: expanded ? `${riskColor}30` : "var(--border-color)", background: expanded ? `${riskColor}04` : "transparent" }}>
                    {/* Top accent */}
                    <div className="h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${riskColor}50, transparent)` }} />
                    {/* Header */}
                    <button onClick={() => toggleCoa(i)} className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-[var(--surface2)]/30 transition-colors">
                      <span className="flex h-8 w-8 items-center justify-center rounded-lg text-xs font-bold" style={{ background: `${riskColor}12`, color: riskColor, border: `1px solid ${riskColor}25` }}>
                        {String.fromCharCode(65 + i)}
                      </span>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2 mb-0.5">
                          <span className="text-xs font-bold text-[var(--text)]">Option {String.fromCharCode(65 + i)}</span>
                          {riskLvl && (
                            <span className="rounded-full px-2 py-0.5 text-[9px] font-bold uppercase" style={{ background: `${riskColor}12`, color: riskColor }}>{riskLvl} risk</span>
                          )}
                        </div>
                        {!expanded && <p className="text-[11px] text-[var(--muted)] truncate">{stripEaIds(action)}</p>}
                      </div>
                      <motion.div animate={{ rotate: expanded ? 180 : 0 }} transition={{ duration: 0.2 }}>
                        <ChevronDown size={14} style={{ color: riskColor }} />
                      </motion.div>
                    </button>
                    {/* Expanded content */}
                    <AnimatePresence>
                      {expanded && (
                        <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.25 }}
                          className="overflow-hidden">
                          <div className="px-4 pb-4 space-y-3 border-t" style={{ borderColor: `${riskColor}15` }}>
                            {/* Action */}
                            <p className="text-xs leading-[1.8] text-[var(--text)] pt-3">
                              <CiteLinked text={stripEaIds(action)} citeTitleMap={citeTitleMap} citeUrlMap={citeUrlMap} citeNumberMap={citeNumberMap} />
                            </p>
                            {/* Trigger */}
                            {typeof coa === "object" && coa.trigger && (
                              <div className="flex items-start gap-2 rounded-lg bg-amber-500/5 border border-amber-500/15 p-2.5">
                                <Zap size={11} className="text-amber-400 mt-0.5 flex-shrink-0" />
                                <p className="text-[11px] leading-relaxed text-amber-300">{stripEaIds(coa.trigger)}</p>
                              </div>
                            )}
                            {/* Benefit / Downside / Escalation grid */}
                            {typeof coa === "object" && (coa.benefit || coa.downside || coa.escalation_risk) && (
                              <div className="grid gap-2 sm:grid-cols-2">
                                {coa.benefit && (
                                  <div className="rounded-lg bg-emerald-500/5 border border-emerald-500/15 p-2.5">
                                    <p className="text-[9px] font-bold uppercase tracking-wider text-emerald-400 mb-1">Benefit</p>
                                    <p className="text-[11px] leading-relaxed text-emerald-300/80">{stripEaIds(coa.benefit)}</p>
                                  </div>
                                )}
                                {coa.downside && (
                                  <div className="rounded-lg bg-red-500/5 border border-red-500/15 p-2.5">
                                    <p className="text-[9px] font-bold uppercase tracking-wider text-red-400 mb-1">Downside</p>
                                    <p className="text-[11px] leading-relaxed text-red-300/80">{stripEaIds(coa.downside)}</p>
                                  </div>
                                )}
                                {coa.escalation_risk && (
                                  <div className="rounded-lg bg-amber-500/5 border border-amber-500/15 p-2.5">
                                    <p className="text-[9px] font-bold uppercase tracking-wider text-amber-400 mb-1">Escalation Risk</p>
                                    <p className="text-[11px] leading-relaxed text-amber-300/80">{stripEaIds(coa.escalation_risk)}</p>
                                  </div>
                                )}
                                {coa.switch_trigger && (
                                  <div className="rounded-lg bg-[var(--surface2)] border border-[var(--border-color)] p-2.5">
                                    <p className="text-[9px] font-bold uppercase tracking-wider text-[var(--dim)] mb-1">Switch Trigger</p>
                                    <p className="text-[11px] leading-relaxed text-[var(--muted)] italic">{stripEaIds(coa.switch_trigger)}</p>
                                  </div>
                                )}
                              </div>
                            )}
                            {typeof coa === "object" && coa.considerations && !coa.trigger && (
                              <p className="text-[11px] leading-relaxed text-[var(--dim)] italic border-l-2 border-[var(--border-color)] pl-3">{stripEaIds(coa.considerations)}</p>
                            )}
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </motion.div>
                );
              })}
            </div>
          </ReportCard>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════
          6. DECISION MATRIX
         ═══════════════════════════════════════════════════════ */}
      {(data.decision_matrix || []).length > 0 && (
        <ReportCard title={`CONDITIONAL DECISION MATRIX (${(data.decision_matrix || []).length})`} idx={2.5} citeTitleMap={citeTitleMap}>
          <DecisionMatrix rows={data.decision_matrix!} />
        </ReportCard>
      )}

      {/* ═══════════════════════════════════════════════════════
          7. CROSS-COUNTRY TENSIONS
         ═══════════════════════════════════════════════════════ */}
      {conflictsCount > 0 && (
        <ReportCard title={`CROSS-JURISDICTION TENSIONS (${conflictsCount})`} idx={2.8} accentBorder="#EF4444" citeTitleMap={citeTitleMap}>
          <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${Math.min(conflictsCount, 2)}, 1fr)` }}>
            {data.structured_conflicts!.slice(0, 6).map((c, i) => {
              const sevColor = c.severity === "high" ? "#EF4444" : c.severity === "medium" ? "#F59E0B" : "#3B82F6";
              return (
                <div key={i} className="rounded-lg border p-3" style={{ borderColor: `${sevColor}20`, background: `${sevColor}04` }}>
                  <div className="flex items-center justify-between mb-1.5">
                    <span className="text-xs font-bold text-[var(--text)]">{c.country_a} ↔ {c.country_b}</span>
                    <span className="rounded-full px-2 py-0.5 text-[9px] font-bold uppercase" style={{ background: `${sevColor}15`, color: sevColor }}>{c.severity}</span>
                  </div>
                  <p className="text-[11px] leading-relaxed text-[var(--muted)]">{c.description}</p>
                </div>
              );
            })}
          </div>
        </ReportCard>
      )}

      {/* ═══════════════════════════════════════════════════════
          8. UNRESOLVED QUESTIONS
         ═══════════════════════════════════════════════════════ */}
      {caveatCount > 0 && (
        <div id="brief-caveats">
          <ReportCard title={`UNRESOLVED QUESTIONS (${caveatCount})`} idx={3} accentBorder="var(--yellow)" citeTitleMap={citeTitleMap}>
            <div className="space-y-2">
              {(data.legal_caveats || []).map((c, i) => (
                <div key={i} className="flex items-start gap-2.5 rounded-lg border border-amber-500/15 bg-amber-500/4 p-3">
                  <HelpCircle size={13} className="text-amber-400 mt-0.5 flex-shrink-0" />
                  <p className="text-xs leading-[1.75] text-[var(--text)]">{stripEaIds(c)}</p>
                </div>
              ))}
            </div>
          </ReportCard>
        </div>
      )}

      {/* ═══════════════════════════════════════════════════════
          9. STAKEHOLDER RELATIONSHIPS
         ═══════════════════════════════════════════════════════ */}
      {data.stakeholders && ((data.stakeholders.allies || []).length > 0 || (data.stakeholders.opponents || []).length > 0) && (
        <ReportCard title="STAKEHOLDER RELATIONSHIPS" idx={3.5} accentBorder="#06B6D4" citeTitleMap={citeTitleMap}>
          <div className="grid gap-3 sm:grid-cols-2">
            {(data.stakeholders.allies || []).length > 0 && (
              <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/4 p-3">
                <p className="text-[9px] font-bold uppercase tracking-wider text-emerald-400 mb-2 flex items-center gap-1"><Users size={10} /> Allied Interests</p>
                {data.stakeholders.allies.map((a, i) => (
                  <div key={i} className="mb-1.5 last:mb-0">
                    <p className="text-[11px] font-bold text-emerald-300">{a.country_a} — {a.country_b}</p>
                    <p className="text-[10px] text-emerald-300/60">{a.relationship_type}</p>
                  </div>
                ))}
              </div>
            )}
            {(data.stakeholders.opponents || []).length > 0 && (
              <div className="rounded-lg border border-red-500/20 bg-red-500/4 p-3">
                <p className="text-[9px] font-bold uppercase tracking-wider text-red-400 mb-2 flex items-center gap-1"><AlertTriangle size={10} /> Adversarial Interests</p>
                {data.stakeholders.opponents.map((a, i) => (
                  <div key={i} className="mb-1.5 last:mb-0">
                    <p className="text-[11px] font-bold text-red-300">{a.country_a} — {a.country_b}</p>
                    <p className="text-[10px] text-red-300/60">{a.relationship_type}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </ReportCard>
      )}

      {/* ═══════════════════════════════════════════════════════
          10. SOURCES
         ═══════════════════════════════════════════════════════ */}
      <div id="brief-sources">
        <SourcesSection data={data} />
      </div>

      {/* ═══════════════════════════════════════════════════════
          ACTION BAR
         ═══════════════════════════════════════════════════════ */}
      <motion.div custom={4} variants={cardVariant} initial="hidden" animate="visible" data-print-hide
        className="sticky bottom-4 z-30 flex flex-wrap items-center justify-center gap-2 rounded-2xl border border-[var(--border-color)] bg-[var(--surface)]/95 backdrop-blur-xl p-3 shadow-xl">
        {data.run_manifest && <DownloadReceiptButton data={data} />}
        <PrintReportButton />
        <DownloadDocxButton data={data} />
        <FeedbackButton data={data} />
      </motion.div>
    </PageStagger>
  );
}
