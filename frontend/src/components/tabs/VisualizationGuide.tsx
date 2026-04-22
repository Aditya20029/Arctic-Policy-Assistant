"use client";

import { useState, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { useTheme } from "next-themes";
import { BookOpen, X, ChevronDown, ChevronRight, HelpCircle, Shield, Target, AlertTriangle, Users, Building2, Globe, Clock, TrendingUp, BarChart3 } from "lucide-react";

/* ═══════════════════════════════════════════════════
   Visualization Guide — a comprehensive side panel that
   explains every chart, stat, and decision badge shown
   on the Visualizations tab. Opens via a floating button.
   ═══════════════════════════════════════════════════ */

type GuideEntry = {
  id: string;
  title: string;
  icon: React.ReactNode;
  short: string;
  body: React.ReactNode;
  accent?: string;
};

const GUIDE_SECTIONS: { group: string; entries: GuideEntry[] }[] = [
  {
    group: "Decision & Overall Posture",
    entries: [
      {
        id: "decision",
        title: "Commander's Assessment (GO / NO-GO / AMBER)",
        icon: <Shield size={14} />,
        accent: "#3B82F6",
        short: "The single-line go/no-go recommendation for the scenario.",
        body: (
          <>
            <p>
              The <b>GO / NO-GO / AMBER</b> badge is a deterministic rule-based recommendation derived from the overall risk score,
              the evidence sufficiency of every assessment, and the presence of confirmed legal conflicts. It is <i>not</i> an LLM opinion — it is
              computed from the underlying legal assessments.
            </p>
            <ul className="guide-list">
              <li><b style={{ color: "#22C55E" }}>GO</b> — Overall risk is LOW (&lt; 30%), no confirmed conflicts, and evidence sufficiency is FULL or QUALIFIED across dimensions. The action is legally supported.</li>
              <li><b style={{ color: "#F59E0B" }}>AMBER / CAUTION</b> — Risk is MEDIUM (30–60%), or some dimensions have partial evidence / tentative conflicts. Proceed with mitigation and escalate ambiguous items.</li>
              <li><b style={{ color: "#EF4444" }}>NO-GO</b> — Risk is HIGH / CRITICAL (&gt; 60%), or confirmed legal violations / treaty breaches exist. Do not proceed without political-level authorization.</li>
            </ul>
            <p className="guide-small">The <b>Risk Profile</b> (e.g. <i>Balanced</i>, <i>Risk-Averse</i>) shown on the right is the scoring preset applied — it controls how aggressively each dimension contributes to the overall score.</p>
          </>
        ),
      },
      {
        id: "overall-risk",
        title: "Overall Risk Score (gauge)",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "0–100 composite risk for the scenario, colored by band.",
        body: (
          <>
            <p>A weighted aggregate of all DIME-FIL dimension scores (see <i>Risk Breakdown</i> below), adjusted by evidence sufficiency and the chosen risk preset.</p>
            <ul className="guide-list">
              <li><span className="dot" style={{ background: "#22C55E" }} /> <b>0–30 LOW / GREEN</b> — routine operation, standard rules apply.</li>
              <li><span className="dot" style={{ background: "#EAB308" }} /> <b>30–50 MEDIUM / AMBER</b> — elevated legal or diplomatic friction.</li>
              <li><span className="dot" style={{ background: "#F97316" }} /> <b>50–70 HIGH</b> — significant risk of violation or escalation.</li>
              <li><span className="dot" style={{ background: "#EF4444" }} /> <b>70–100 CRITICAL / RED</b> — near-certain conflict with law, treaty, or ally posture.</li>
            </ul>
          </>
        ),
      },
    ],
  },
  {
    group: "Intelligence Summary (top row of 5 stat cards)",
    entries: [
      {
        id: "stat-risk",
        title: "Risk Score",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "Same value as the gauge, shown as a single percentage.",
        body: <p>Mirrors the Overall Risk Score. The sub-label (LOW / MEDIUM / HIGH / CRITICAL) is the banded classification used in the GO/NO-GO rule.</p>,
      },
      {
        id: "stat-assess",
        title: "Assessments",
        icon: <Shield size={14} />,
        accent: "#3B82F6",
        short: "Total legal questions the pipeline answered.",
        body: <p>Every nation × action pair produces one legal assessment (e.g. <i>\"Is Russia&apos;s icebreaker transit lawful under UNCLOS Art. 234?\"</i>). The sub-label shows how many distinct countries were analyzed.</p>,
      },
      {
        id: "stat-compliant",
        title: "Compliant",
        icon: <Shield size={14} />,
        accent: "#22C55E",
        short: "Assessments returning a SATISFIED verdict.",
        body: <p>The action is lawful for the named country under the cited authority. Percentage is out of all assessments.</p>,
      },
      {
        id: "stat-violations",
        title: "Violations",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "Assessments returning a CONFLICT verdict.",
        body: (
          <>
            <p>The action appears to breach the cited law or treaty. The sub-label also shows cross-country <b>tensions</b>:</p>
            <ul className="guide-list">
              <li>✓ <b>Confirmed</b> — opposing legal positions backed by cited authorities.</li>
              <li>? <b>Tentative</b> — likely conflict but evidence is partial.</li>
              <li>⚠ <b>Insufficient</b> — conflict suspected; the system declined to assert it.</li>
            </ul>
          </>
        ),
      },
      {
        id: "stat-gaps",
        title: "Legal Gaps",
        icon: <AlertTriangle size={14} />,
        accent: "#F59E0B",
        short: "Total violations across all nations + unresolved policy gaps.",
        body: <p>Counts the union of per-country violations and policy gaps (questions the corpus could not answer definitively). A high gap count means the brief should flag <i>What Is Unresolved</i>.</p>,
      },
    ],
  },
  {
    group: "Row 1 — Risk at a glance",
    entries: [
      {
        id: "viz-gauge",
        title: "Overall Risk Score (half-moon gauge)",
        icon: <Target size={14} />,
        accent: "#EF4444",
        short: "Visual form of the overall score; needle sweeps through color bands.",
        body: <p>The arc is divided into GREEN / AMBER / ORANGE / RED segments matching the banding above. The numeric readout is the <i>raw</i> (pre-preset) score when available, so you can compare across risk presets.</p>,
      },
      {
        id: "viz-donut",
        title: "Legal Compliance (donut)",
        icon: <Shield size={14} />,
        accent: "#22C55E",
        short: "SATISFIED vs. CONFLICT vs. INSUFFICIENT share of all assessments.",
        body: <p>A quick ratio view. A mostly-green donut = the action is largely lawful across the corpus. Red-heavy = expect a NO-GO.</p>,
      },
      {
        id: "viz-conf",
        title: "Confidence Distribution (histogram)",
        icon: <TrendingUp size={14} />,
        accent: "#8B5CF6",
        short: "How confident each individual assessment is.",
        body: <p>Each bucket is a confidence band (0–20%, 20–40%, …). A left-skewed chart means many assessments are weakly supported — treat the brief as preliminary.</p>,
      },
    ],
  },
  {
    group: "Row 2 — By nation",
    entries: [
      {
        id: "viz-posture",
        title: "National Legal Posture Analysis",
        icon: <Globe size={14} />,
        accent: "#3B82F6",
        short: "Per-country bar of SATISFIED / CONFLICT / INSUFFICIENT counts.",
        body: <p>Sorted by violation count. Use this to see <i>which nation drives the risk</i> — e.g. if Russia has 6 conflicts and Norway has 0, the NO-GO is Russia-specific.</p>,
      },
    ],
  },
  {
    group: "Row 3 — Risk shape & friction",
    entries: [
      {
        id: "viz-radar",
        title: "Risk Radar",
        icon: <Shield size={14} />,
        accent: "#EF4444",
        short: "Dimension-by-dimension risk as a radar polygon.",
        body: <p>A spike pointing at <i>Military</i> means most of the risk is kinetic. A spike at <i>Diplomatic</i> means the exposure is reputational / alliance-based. Round = evenly distributed risk.</p>,
      },
      {
        id: "viz-heatmap",
        title: "Cross-Country Tension Matrix",
        icon: <AlertTriangle size={14} />,
        accent: "#F97316",
        short: "Pairwise friction between every two nations in the scenario.",
        body: (
          <>
            <p>Cell color = severity; symbol = confidence tier (✓ Confirmed, ? Tentative, ⚠ Insufficient). The diagonal is blank (a country vs itself).</p>
            <p className="guide-small">Hover a cell to see the exact legal basis for the friction.</p>
          </>
        ),
      },
    ],
  },
  {
    group: "Row 4 — Where the risk lives",
    entries: [
      {
        id: "viz-dime",
        title: "Risk Breakdown (DIME-FIL)",
        icon: <BarChart3 size={14} />,
        accent: "#8B5CF6",
        short: "Per-dimension bar chart using the DIME-FIL framework.",
        body: (
          <>
            <p>DIME-FIL groups national power into eight instruments:</p>
            <ul className="guide-list guide-grid">
              <li><b>D</b> — Diplomatic</li>
              <li><b>I</b> — Information</li>
              <li><b>M</b> — Military</li>
              <li><b>E</b> — Economic</li>
              <li><b>F</b> — Financial</li>
              <li><b>I</b> — Intelligence</li>
              <li><b>L</b> — Legal</li>
              <li>+ mission-specific (maritime, cascade, sovereignty…)</li>
            </ul>
            <p className="guide-small">Striped bars indicate the raw score was <b>dampened</b> because evidence was thin. Hover any row for the rationale.</p>
          </>
        ),
      },
      {
        id: "viz-pipeline",
        title: "Pipeline Timing",
        icon: <Clock size={14} />,
        accent: "#06B6D4",
        short: "Milliseconds spent in each pipeline stage.",
        body: <p>Diagnostic only. Use it to verify the analysis completed in full (all stages visible) and to spot slow retrieval / composition runs.</p>,
      },
    ],
  },
  {
    group: "Row 5 — Stakeholders",
    entries: [
      {
        id: "viz-alliance",
        title: "Alliance / Opposition Map",
        icon: <Users size={14} />,
        accent: "#22C55E",
        short: "Force-directed graph of allied vs opposing nations.",
        body: <p>Green edges = cooperative relationships (treaties, joint exercises, aligned positions). Red edges = legal/strategic opposition. Node size = centrality in the scenario.</p>,
      },
      {
        id: "viz-nations",
        title: "Nations Assessed",
        icon: <Globe size={14} />,
        accent: "#6366F1",
        short: "All countries in scope, each with its own risk profile chip.",
        body: <p>Click a chip to jump to that nation&apos;s detail in the brief. A red chip = that country has confirmed violations; amber = tentative; green = clean.</p>,
      },
    ],
  },
  {
    group: "Row 5b — Sources",
    entries: [
      {
        id: "viz-agencies",
        title: "Top Agencies",
        icon: <Building2 size={14} />,
        accent: "#F59E0B",
        short: "Which agencies authored the evidence used.",
        body: <p>Lists the agencies / publishers cited most often (e.g. UN, NATO, US DoD). A source list dominated by a single agency warns that the brief may be one-sided.</p>,
      },
      {
        id: "viz-reliability",
        title: "Source Reliability",
        icon: <BookOpen size={14} />,
        accent: "#22C55E",
        short: "Tier-1 vs Tier-2 vs Tier-3 source mix.",
        body: (
          <>
            <p>Sources are ranked by how authoritative they are for legal reasoning:</p>
            <ul className="guide-list">
              <li><b>Tier 1</b> — primary law: treaties, UN resolutions, court rulings, statutes.</li>
              <li><b>Tier 2</b> — official government &amp; IGO documents, peer-reviewed legal scholarship.</li>
              <li><b>Tier 3</b> — reputable news &amp; think-tank analysis.</li>
            </ul>
            <p className="guide-small">A T1-heavy mix means the brief is built on primary sources — strongest possible evidence.</p>
          </>
        ),
      },
    ],
  },
  {
    group: "Row 6 — Actions & compliance",
    entries: [
      {
        id: "viz-domain",
        title: "Operational Domain Distribution",
        icon: <Globe size={14} />,
        accent: "#06B6D4",
        short: "How the scenario&apos;s parsed actions split across domains.",
        body: <p>Domains include Maritime, Air, Land, Cyber, Space, Information. A maritime-only scenario with zero cyber actions should have a single tall bar.</p>,
      },
      {
        id: "viz-compliance-matrix",
        title: "Compliance-by-Country Matrix",
        icon: <BarChart3 size={14} />,
        accent: "#3B82F6",
        short: "Grid: rows = countries, columns = actions, cells = verdict.",
        body: <p>Use this to see at a glance which specific nation × action pair is the sticking point. Red cells are the most actionable items for mitigation.</p>,
      },
    ],
  },
  {
    group: "Row 7 — Evidence & violations",
    entries: [
      {
        id: "viz-citations",
        title: "Intelligence Source Breakdown",
        icon: <BookOpen size={14} />,
        accent: "#8B5CF6",
        short: "Citation counts grouped by source type and tier.",
        body: <p>Complements <i>Source Reliability</i> by showing raw citation counts (not just the mix). A long tail = many unique sources, which usually means a broader evidence base.</p>,
      },
      {
        id: "viz-violations-country",
        title: "Legal Violations by Country",
        icon: <AlertTriangle size={14} />,
        accent: "#EF4444",
        short: "For each country, the specific instruments it allegedly violates.",
        body: <p>Each chip is a violated authority (e.g. UNCLOS Art. 17, NATO Art. 5 trigger). Click through to <i>Legal Brief → Applicable Law</i> for the full citation text.</p>,
      },
    ],
  },
];

export default function VisualizationGuide() {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState<string | null>("decision");
  const [hasSeenHint, setHasSeenHint] = useState(true);
  const { theme } = useTheme();
  const isLight = theme === "light";

  useEffect(() => {
    try {
      const seen = localStorage.getItem("viz_guide_hint_seen");
      setHasSeenHint(!!seen);
    } catch {}
  }, []);

  const dismissHint = () => {
    setHasSeenHint(true);
    try { localStorage.setItem("viz_guide_hint_seen", "1"); } catch {}
  };

  const openPanel = () => {
    setOpen(true);
    dismissHint();
  };

  return (
    <>
      {/* Floating trigger button */}
      <motion.button
        onClick={openPanel}
        whileHover={{ scale: 1.05 }}
        whileTap={{ scale: 0.95 }}
        initial={{ opacity: 0, x: 20 }}
        animate={{ opacity: 1, x: 0 }}
        className="fixed right-5 bottom-6 z-[9998] flex items-center gap-2 rounded-full px-4 py-3 font-bold text-sm shadow-2xl"
        style={{
          background: isLight
            ? "linear-gradient(135deg, #0D9488, #06B6D4)"
            : "linear-gradient(135deg, #6366F1, #8B5CF6)",
          color: "#FFFFFF",
          boxShadow: isLight
            ? "0 12px 32px rgba(13,148,136,0.35), 0 0 0 1px rgba(255,255,255,0.3)"
            : "0 12px 32px rgba(99,102,241,0.45), 0 0 0 1px rgba(255,255,255,0.1)",
        }}
        aria-label="Open visualization guide"
      >
        <HelpCircle size={18} />
        <span>Guide</span>
      </motion.button>

      {/* First-time hint bubble */}
      <AnimatePresence>
        {!hasSeenHint && !open && (
          <motion.div
            initial={{ opacity: 0, y: 8, scale: 0.9 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, scale: 0.9 }}
            className="fixed right-5 bottom-24 z-40 max-w-[260px] rounded-xl px-4 py-3 text-xs font-medium shadow-2xl"
            style={{
              background: isLight ? "#0F172A" : "#FFFFFF",
              color: isLight ? "#F1F5F9" : "#0F172A",
              border: "2px solid var(--accent)",
            }}
          >
            <div className="flex items-start gap-2">
              <BookOpen size={14} className="mt-0.5 flex-shrink-0" />
              <div>
                <b>New to the dashboard?</b>
                <div className="mt-1 opacity-80">Click <b>Guide</b> for a full explanation of every chart, stat and the GO / NO-GO logic.</div>
              </div>
              <button onClick={dismissHint} className="ml-1 opacity-60 hover:opacity-100" aria-label="Dismiss hint">
                <X size={12} />
              </button>
            </div>
            {/* Arrow pointing at button */}
            <div
              className="absolute -bottom-2 right-6 h-3 w-3 rotate-45"
              style={{ background: isLight ? "#0F172A" : "#FFFFFF", borderRight: "2px solid var(--accent)", borderBottom: "2px solid var(--accent)" }}
            />
          </motion.div>
        )}
      </AnimatePresence>

      {/* Drawer */}
      <AnimatePresence>
        {open && (
          <>
            {/* Backdrop */}
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setOpen(false)}
              className="fixed inset-0 z-[9998] backdrop-blur-[2px]"
              style={{ background: "rgba(0,0,0,0.45)" }}
            />
            {/* Panel */}
            <motion.aside
              key="guide-panel"
              initial={{ x: "100%" }}
              animate={{ x: 0 }}
              exit={{ x: "100%" }}
              transition={{ type: "spring", damping: 28, stiffness: 260 }}
              className="fixed right-0 top-0 bottom-0 z-[9999] flex w-full max-w-[460px] flex-col shadow-2xl"
              style={{
                background: isLight ? "#FFFFFF" : "#0B0D12",
                borderLeft: `1px solid ${isLight ? "rgba(0,0,0,0.1)" : "rgba(255,255,255,0.08)"}`,
              }}
            >
              {/* Header */}
              <div
                className="flex items-center justify-between px-5 py-4"
                style={{
                  background: isLight
                    ? "linear-gradient(135deg, #0D9488, #06B6D4)"
                    : "linear-gradient(135deg, #6366F1, #8B5CF6)",
                  color: "#FFFFFF",
                }}
              >
                <div className="flex items-center gap-2.5">
                  <BookOpen size={18} />
                  <div>
                    <div className="text-[13px] font-extrabold uppercase tracking-[0.12em]">Visualization Guide</div>
                    <div className="text-[11px] font-medium opacity-80">What does each section mean?</div>
                  </div>
                </div>
                <button
                  onClick={() => setOpen(false)}
                  className="rounded-lg p-1.5 transition-colors hover:bg-white/15"
                  aria-label="Close guide"
                >
                  <X size={18} />
                </button>
              </div>

              {/* Intro */}
              <div
                className="px-5 py-3 text-[13px] leading-relaxed"
                style={{
                  background: isLight ? "#F7F4EF" : "rgba(255,255,255,0.03)",
                  color: isLight ? "#333333" : "#C7CBD4",
                  borderBottom: `1px solid ${isLight ? "rgba(0,0,0,0.08)" : "rgba(255,255,255,0.06)"}`,
                }}
              >
                This page shows <b>15 visualizations</b> plus a summary strip. Every chart is computed deterministically
                from the legal assessments — hover any item for raw values. Expand a section below for a plain-English
                explanation and how to read it.
              </div>

              {/* Scrollable content */}
              <div className="flex-1 overflow-y-auto px-4 py-3">
                {GUIDE_SECTIONS.map((group, gi) => (
                  <div key={group.group} className={gi > 0 ? "mt-4" : ""}>
                    <div
                      className="px-1 pb-2 text-[10px] font-extrabold uppercase tracking-[0.18em]"
                      style={{ color: isLight ? "#0D9488" : "#8B5CF6" }}
                    >
                      {group.group}
                    </div>
                    <div className="space-y-1.5">
                      {group.entries.map((e) => {
                        const isOpen = expanded === e.id;
                        return (
                          <div
                            key={e.id}
                            className="overflow-hidden rounded-xl"
                            style={{
                              background: isLight ? "#FAFAF7" : "rgba(255,255,255,0.025)",
                              border: `1px solid ${isOpen ? e.accent + "55" : isLight ? "rgba(0,0,0,0.08)" : "rgba(255,255,255,0.06)"}`,
                              boxShadow: isOpen ? `0 0 0 2px ${e.accent}22` : "none",
                              transition: "border-color 0.2s, box-shadow 0.2s",
                            }}
                          >
                            <button
                              onClick={() => setExpanded(isOpen ? null : e.id)}
                              className="flex w-full items-start gap-2.5 px-3 py-2.5 text-left"
                              aria-expanded={isOpen}
                            >
                              <span
                                className="mt-0.5 flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md"
                                style={{ background: (e.accent || "#3B82F6") + "22", color: e.accent || "#3B82F6" }}
                              >
                                {e.icon}
                              </span>
                              <div className="flex-1">
                                <div className="text-[13px] font-bold" style={{ color: isLight ? "#111" : "#E6E8EE" }}>
                                  {e.title}
                                </div>
                                <div className="mt-0.5 text-[11px]" style={{ color: isLight ? "#555" : "#9AA0AC" }}>
                                  {e.short}
                                </div>
                              </div>
                              <span style={{ color: isLight ? "#777" : "#9AA0AC" }} className="mt-1">
                                {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                              </span>
                            </button>
                            <AnimatePresence initial={false}>
                              {isOpen && (
                                <motion.div
                                  initial={{ height: 0, opacity: 0 }}
                                  animate={{ height: "auto", opacity: 1 }}
                                  exit={{ height: 0, opacity: 0 }}
                                  transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                                  className="overflow-hidden"
                                >
                                  <div
                                    className="guide-body px-3 pb-3 pt-1 text-[12.5px] leading-[1.65]"
                                    style={{ color: isLight ? "#222" : "#C7CBD4" }}
                                  >
                                    {e.body}
                                  </div>
                                </motion.div>
                              )}
                            </AnimatePresence>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}

                {/* Footer note */}
                <div
                  className="mt-5 rounded-xl px-3 py-3 text-[11px] leading-relaxed"
                  style={{
                    background: isLight ? "rgba(13,148,136,0.06)" : "rgba(139,92,246,0.08)",
                    border: `1px dashed ${isLight ? "rgba(13,148,136,0.25)" : "rgba(139,92,246,0.3)"}`,
                    color: isLight ? "#0F766E" : "#C4B5FD",
                  }}
                >
                  <b>Tip:</b> Everything here is reproducible — the raw numbers, citations and rule definitions live in
                  the <i>Technical Details</i> tab. The <i>Legal Brief</i> tab is the same analysis written as a JAG-style memo.
                </div>
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>

    </>
  );
}
