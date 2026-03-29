"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Search, Play, RotateCcw, Globe, Check, X, MapPin, Loader2,
  AlertTriangle, CheckCircle2, ChevronRight, Shield,
} from "lucide-react";
import { useAppStore } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";
import { parseScenario, confirmScenario, type ParseResponse, type Action } from "@/lib/api";
import { riskHex, formatMs } from "@/lib/utils";

const SAMPLE_PROMPTS = [
  "Russia sends military icebreakers through the Northern Sea Route near Norwegian waters, claiming sovereign transit rights under Russian domestic law.",
  "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone for violating catch quotas.",
  "China establishes a new polar research station in Svalbard and begins conducting dual-use oceanographic and seabed mapping surveys near Norway's continental shelf claim area.",
];

const EVAL_STEPS = [
  { icon: <Search size={14} />, label: "Retrieving Legal Authorities", detail: "Searching treaty and legal authority database" },
  { icon: <Globe size={14} />, label: "Gathering Open Source Intelligence", detail: "Cross-referencing current legal and geopolitical sources" },
  { icon: <CheckCircle2 size={14} />, label: "Legal Compliance Assessment", detail: "Evaluating treaty obligations and jurisdictional claims" },
  { icon: <AlertTriangle size={14} />, label: "Computing Risk Dimensions", detail: "Analyzing escalation, legal exposure, and ROE risk" },
  { icon: <ChevronRight size={14} />, label: "Composing Legal Brief", detail: "Generating JAG decision support brief" },
];

export default function ScenarioTab() {
  const {
    pendingSession, setPendingSession,
    scenarioRunning, setScenarioRunning,
    setScenarioData, setVizBadge, setReportBadge, setMapBadge,
    saveToHistory,
  } = useAppStore(useShallow((s) => ({
    pendingSession: s.pendingSession, setPendingSession: s.setPendingSession,
    scenarioRunning: s.scenarioRunning, setScenarioRunning: s.setScenarioRunning,
    setScenarioData: s.setScenarioData, setVizBadge: s.setVizBadge, setReportBadge: s.setReportBadge, setMapBadge: s.setMapBadge,
    saveToHistory: s.saveToHistory,
  })));

  const [input, setInput] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [useWeb, setUseWeb] = useState(true);
  const [phase, setPhase] = useState<"idle" | "parsing" | "review" | "evaluating" | "done">("idle");

  // Evaluation progress state
  const [currentStep, setCurrentStep] = useState(0);
  const [completedSteps, setCompletedSteps] = useState<Set<number>>(new Set());
  const [elapsed, setElapsed] = useState(0);
  const [summaryData, setSummaryData] = useState<{ riskScore: number; riskLevel: string; assessments: number; conflicts: number; violations: number; totalMs: number } | null>(null);

  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const stepTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const t0Ref = useRef(0);
  const lastParseRef = useRef(0);

  const clearTimers = useCallback(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    if (stepTimerRef.current) clearInterval(stepTimerRef.current);
    timerRef.current = null;
    stepTimerRef.current = null;
  }, []);

  useEffect(() => () => clearTimers(), [clearTimers]);

  // Phase 1: Parse — accepts optional override text for sample prompts
  const handleParse = async (overrideText?: string) => {
    if (Date.now() - lastParseRef.current < 1000) return;
    lastParseRef.current = Date.now();
    const text = overrideText || input;
    if (scenarioRunning || !text.trim()) return;
    setScenarioRunning(true);
    setError(null);
    setPhase("parsing");
    setStatus("Parsing scenario...");

    try {
      const data = await parseScenario(text.trim());
      setPendingSession(data);
      setPhase("review");
      setStatus(`Parsed in ${(data.parse_ms / 1000).toFixed(1)}s — review below`);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Unknown error";
      setError(msg);
      setPhase("idle");
      setStatus("Parse failed");
    } finally {
      setScenarioRunning(false);
    }
  };

  // Phase 2: Confirm
  const handleConfirm = async (selectedCountries: string[], editedSummary: string, actions: Action[], riskProfile: "conservative" | "balanced" | "aggressive" = "balanced") => {
    if (scenarioRunning || !pendingSession) return;
    if (selectedCountries.length === 0) {
      setError("Please select at least one country to evaluate.");
      return;
    }

    setScenarioRunning(true);
    setError(null);
    setPhase("evaluating");
    setStatus("Evaluating...");
    setCurrentStep(0);
    setCompletedSteps(new Set());
    setSummaryData(null);

    t0Ref.current = performance.now();
    setElapsed(0);

    // Clear any leftover intervals before creating new ones
    clearTimers();

    timerRef.current = setInterval(() => {
      setElapsed(performance.now() - t0Ref.current);
    }, 100);

    let stepIdx = 0;
    // Mark step 0 as in-progress immediately, then advance every 25s
    setCompletedSteps(new Set());
    setCurrentStep(0);
    stepTimerRef.current = setInterval(() => {
      if (stepIdx < EVAL_STEPS.length - 1) {
        setCompletedSteps((prev) => {
          const next = new Set(prev);
          // Mark all steps up to and including current as complete
          for (let i = 0; i <= stepIdx; i++) next.add(i);
          return next;
        });
        stepIdx++;
        setCurrentStep(stepIdx);
      }
    }, 25000);

    try {
      const { data } = await confirmScenario({
        session_id: pendingSession.session_id,
        countries: selectedCountries,
        actions,
        scenario_summary: editedSummary,
        use_web: useWeb,
        include_evidence: false,
        risk_profile: riskProfile,
      });

      clearTimers();
      const totalMs = Math.round(performance.now() - t0Ref.current);
      setElapsed(totalMs);

      // Mark all steps complete
      const allSteps = new Set<number>();
      for (let i = 0; i < EVAL_STEPS.length; i++) allSteps.add(i);
      setCompletedSteps(allSteps);
      setCurrentStep(EVAL_STEPS.length);

      const risk = data.risk;
      const diag = data.diagnostics;

      setSummaryData({
        riskScore: risk?.overall_score ?? 0,
        riskLevel: risk?.overall ?? "unknown",
        assessments: diag?.assessments_total ?? 0,
        conflicts: diag?.conflicts_count ?? 0,
        violations: diag?.violations_count ?? 0,
        totalMs,
      });

      setScenarioData(data);
      setVizBadge((data.assessments || []).length);
      setMapBadge((data.diagnostics?.countries || []).length);
      setReportBadge((data.key_findings || []).length);
      saveToHistory(data);

      const secs = totalMs / 1000;
      const mins = Math.floor(secs / 60);
      const rem = (secs % 60).toFixed(1);
      setStatus(`Done — ${mins}m ${rem}s`);
      setPhase("done");
    } catch (err: unknown) {
      clearTimers();
      const msg = err instanceof Error ? err.message : "Unknown error";
      setError(msg);
      setPhase("idle");
      setStatus("Evaluation failed");
    } finally {
      setScenarioRunning(false);
      setPendingSession(null);
    }
  };

  const handleRetry = () => {
    setPhase("idle");
    setError(null);
    setSummaryData(null);
    setPendingSession(null);
    if (input.trim()) handleParse();
  };

  const SCENARIO_ICONS = [<Globe key="g" size={16} />, <Shield key="s" size={16} />, <MapPin key="m" size={16} />];

  return (
    <div className="mx-auto max-w-4xl space-y-8">
      {/* Hero Header */}
      <motion.div
        initial={{ opacity: 0, y: 30 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, ease: [0.4, 0, 0.2, 1] }}
        className="text-center py-6"
      >
        <motion.div
          initial={{ scale: 0.8, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{ delay: 0.1, type: "spring", stiffness: 200 }}
          className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] shadow-xl shadow-[var(--accent)]/20"
        >
          <Shield size={28} className="text-white" />
        </motion.div>
        <motion.h1
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.2 }}
          className="text-2xl font-extrabold tracking-tight sm:text-3xl"
          style={{ background: "linear-gradient(135deg, var(--text) 0%, var(--accent) 50%, #8B5CF6 100%)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}
        >
          Arctic Legal Intelligence
        </motion.h1>
        <motion.p
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.3 }}
          className="mt-2 text-sm text-[var(--muted)] max-w-lg mx-auto"
        >
          Describe an international scenario and receive a comprehensive legal analysis across jurisdictions, treaties, and risk dimensions.
        </motion.p>
      </motion.div>

      {/* Input Area */}
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: 0.35 }}
        className="relative group"
      >
        {/* Glow ring behind the card */}
        <div className="absolute -inset-[1px] rounded-2xl bg-gradient-to-r from-[var(--accent)] via-[#8B5CF6] to-[#06B6D4] opacity-0 group-focus-within:opacity-40 transition-opacity duration-500 blur-sm" />
        <div className="relative glass-card p-6 rounded-2xl">
          <label className="mb-3 flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[var(--muted)]">
            <Search size={12} className="text-[var(--accent)]" />
            Describe the scenario for legal analysis
          </label>
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="e.g. Russia sends military icebreakers through the Northern Sea Route near Norwegian waters..."
            rows={3}
            aria-label="Scenario description"
            className="w-full resize-none rounded-xl border border-[var(--border-color)] bg-[var(--surface2)]/50 px-4 py-3 text-sm text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/30 transition-all duration-300 backdrop-blur-sm"
            disabled={scenarioRunning}
          />
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <motion.button
              whileHover={{ scale: 1.03, boxShadow: "0 0 30px rgba(99,102,241,0.4)" }}
              whileTap={{ scale: 0.97 }}
              onClick={() => handleParse()}
              disabled={scenarioRunning || !input.trim()}
              className="flex items-center gap-2.5 rounded-xl bg-gradient-to-r from-[var(--accent)] via-[#7C3AED] to-[#8B5CF6] px-6 py-2.5 text-sm font-bold text-white shadow-lg shadow-[var(--accent)]/25 transition-all disabled:opacity-40 disabled:shadow-none"
            >
              {scenarioRunning && phase === "parsing" ? (
                <Loader2 size={15} className="animate-spin" />
              ) : (
                <Play size={15} />
              )}
              Analyze Scenario
            </motion.button>

            <label className="flex items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--surface2)]/50 px-3 py-2 text-xs text-[var(--muted)] cursor-pointer hover:border-[var(--accent)]/50 transition-all">
              <input
                type="checkbox"
                checked={useWeb}
                onChange={(e) => setUseWeb(e.target.checked)}
                aria-label="Enable web search"
                className="rounded border-[var(--border-color)] accent-[var(--accent)]"
              />
              <Globe size={12} className="text-[var(--accent)]" />
              Web Search
            </label>

            {status && (
              <span role="status" aria-live="polite" className="text-xs font-medium text-[var(--dim)]">{status}</span>
            )}
          </div>
        </div>
      </motion.div>

      {/* Sample Prompts */}
      <AnimatePresence>
        {phase === "idle" && !input.trim() && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="space-y-3"
          >
            <p className="text-xs font-bold text-[var(--dim)] uppercase tracking-[0.15em] flex items-center gap-2">
              <span className="h-px flex-1 bg-gradient-to-r from-[var(--border-color)] to-transparent" />
              Example Scenarios
              <span className="h-px flex-1 bg-gradient-to-l from-[var(--border-color)] to-transparent" />
            </p>
            <div className="grid gap-3 sm:grid-cols-1">
              {SAMPLE_PROMPTS.map((prompt, i) => (
                <motion.button
                  key={i}
                  initial={{ opacity: 0, y: 15 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.1 + i * 0.1, type: "spring", stiffness: 300, damping: 25 }}
                  onClick={() => {
                    setInput(prompt);
                    handleParse(prompt);
                  }}
                  className="group/card relative flex items-start gap-4 rounded-xl border border-[var(--border-color)] bg-[var(--surface)]/60 backdrop-blur-md px-5 py-4 text-left transition-all duration-300 hover:border-[var(--accent)]/50 hover:bg-[var(--surface)]/80 hover:shadow-lg hover:shadow-[var(--accent)]/5 hover:-translate-y-0.5"
                >
                  <div className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-[var(--accent)]/15 to-[#8B5CF6]/10 text-[var(--accent)] transition-all group-hover/card:from-[var(--accent)]/25 group-hover/card:to-[#8B5CF6]/20 group-hover/card:shadow-md group-hover/card:shadow-[var(--accent)]/10">
                    {SCENARIO_ICONS[i]}
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-xs leading-relaxed text-[var(--muted)] group-hover/card:text-[var(--text)] transition-colors">
                      {prompt}
                    </p>
                  </div>
                  <ChevronRight size={16} className="flex-shrink-0 mt-1 text-[var(--dim)] opacity-0 -translate-x-2 group-hover/card:opacity-100 group-hover/card:translate-x-0 transition-all duration-300" />
                </motion.button>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Error */}
      <AnimatePresence>
        {error && (
          <motion.div
            initial={{ opacity: 0, y: -10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10 }}
            className="rounded-lg border border-[var(--red)]/30 bg-[var(--red)]/5 p-4"
          >
            <div className="flex items-start gap-2">
              <AlertTriangle size={16} className="mt-0.5 text-[var(--red)]" />
              <div className="flex-1">
                <p className="text-sm font-semibold text-[var(--red)]">Error</p>
                <p className="text-xs text-[var(--muted)]">{error}</p>
              </div>
              <button
                onClick={handleRetry}
                className="flex items-center gap-1 rounded-lg bg-[var(--surface2)] px-3 py-1 text-xs font-medium text-[var(--text)] hover:bg-[var(--surface3)]"
              >
                <RotateCcw size={12} /> Retry
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Review Panel */}
      <AnimatePresence>
        {phase === "review" && pendingSession && (
          <ReviewPanel
            data={pendingSession}
            useWeb={useWeb}
            setUseWeb={setUseWeb}
            onConfirm={handleConfirm}
            onRetry={handleRetry}
            disabled={scenarioRunning}
          />
        )}
      </AnimatePresence>

      {/* Evaluation Progress */}
      <AnimatePresence>
        {(phase === "evaluating" || phase === "done") && (
          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            className="glass-card p-6 space-y-5 rounded-2xl"
          >
            {/* Timer */}
            <div className="flex items-center justify-between">
              <div>
                <p className="text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Evaluation Time</p>
                <p className="font-mono text-2xl font-extrabold" style={{ background: "linear-gradient(135deg, var(--accent), #8B5CF6)", WebkitBackgroundClip: "text", WebkitTextFillColor: "transparent" }}>{formatMs(Math.round(elapsed))}</p>
              </div>
              {elapsed > 15000 && phase === "evaluating" && (
                <div className="flex items-center gap-2 rounded-lg border border-[var(--yellow)]/20 bg-[var(--yellow)]/5 px-3 py-1.5 text-xs text-[var(--yellow)]">
                  <Loader2 size={12} className="animate-spin" />
                  {elapsed > 120000
                    ? "Almost done — finalizing legal brief..."
                    : "Deep legal analysis in progress — typically 2–3 minutes"}
                </div>
              )}
            </div>

            {/* Steps */}
            <div className="space-y-3">
              {EVAL_STEPS.map((step, i) => {
                const isCompleted = completedSteps.has(i);
                const isActive = currentStep === i && !isCompleted;
                const isVisible = i <= currentStep;

                return (
                  <AnimatePresence key={i}>
                    {isVisible && (
                      <motion.div
                        initial={{ opacity: 0, x: -15 }}
                        animate={{ opacity: 1, x: 0 }}
                        transition={{ type: "spring", stiffness: 300, damping: 25 }}
                        className="flex items-start gap-3 rounded-lg px-3 py-2 transition-colors"
                        style={{ background: isActive ? "var(--accent-glow)" : "transparent" }}
                      >
                        <div className="mt-0.5 flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full border-2 transition-all"
                          style={{
                            borderColor: isCompleted ? "var(--green)" : isActive ? "var(--accent)" : "var(--border-color)",
                            background: isCompleted ? "rgba(34,197,94,0.15)" : isActive ? "rgba(99,102,241,0.1)" : "transparent",
                          }}
                        >
                          {isCompleted ? (
                            <Check size={13} className="text-[var(--green)]" />
                          ) : isActive ? (
                            <Loader2 size={13} className="animate-spin text-[var(--accent)]" />
                          ) : (
                            <span className="h-1.5 w-1.5 rounded-full bg-[var(--dim)]" />
                          )}
                        </div>
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="text-[var(--accent)]">{step.icon}</span>
                            <span className={`text-sm font-semibold ${isCompleted ? "text-[var(--green)]" : isActive ? "text-[var(--text)]" : "text-[var(--muted)]"}`}>
                              {step.label}
                            </span>
                          </div>
                          <p className="text-xs text-[var(--dim)]">{step.detail}</p>
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                );
              })}
            </div>

            {/* Summary */}
            <AnimatePresence>
              {summaryData && (
                <motion.div
                  initial={{ opacity: 0, y: 10, scale: 0.98 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  transition={{ type: "spring", stiffness: 300, damping: 25 }}
                  className="rounded-2xl border border-[var(--green)]/20 bg-gradient-to-br from-[var(--green)]/5 to-transparent p-5"
                >
                  <div className="mb-4 flex items-center gap-2">
                    <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--green)]/15">
                      <CheckCircle2 size={18} className="text-[var(--green)]" />
                    </div>
                    <div>
                      <span className="text-sm font-bold text-[var(--green)]">Analysis Complete</span>
                      <span className="ml-2 text-xs text-[var(--dim)]">
                        Processed in {formatMs(summaryData.totalMs)}
                      </span>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <StatCard label="Risk Score" value={`${(summaryData.riskScore * 100).toFixed(0)}%`} color={riskHex(summaryData.riskScore)} />
                    <StatCard label="Assessments" value={String(summaryData.assessments)} color="var(--accent)" />
                    <StatCard label="Conflicts" value={String(summaryData.conflicts)} color="var(--red)" />
                    <StatCard label="Violations" value={String(summaryData.violations)} color="var(--orange)" />
                  </div>
                  <div className="mt-4 flex gap-3">
                    <motion.button whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }} onClick={() => useAppStore.getState().setActiveTab("visualizations")} className="flex-1 rounded-xl bg-gradient-to-r from-[var(--accent)] to-[#8B5CF6] py-2.5 text-xs font-bold text-white shadow-lg shadow-[var(--accent)]/20 transition-all hover:shadow-xl hover:shadow-[var(--accent)]/30">
                      View Situation Awareness
                    </motion.button>
                    <motion.button whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }} onClick={() => useAppStore.getState().setActiveTab("report")} className="flex-1 rounded-xl border border-[var(--border-color)] bg-[var(--surface)]/80 backdrop-blur-sm py-2.5 text-xs font-bold text-[var(--text)] transition-all hover:bg-[var(--surface2)] hover:border-[var(--accent)]/30">
                      View Legal Brief
                    </motion.button>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

function StatCard({ label, value, color }: { label: string; value: string; color: string }) {
  return (
    <div className="rounded-xl bg-[var(--surface)]/80 backdrop-blur-sm border border-[var(--border-color)] p-3 text-center transition-all hover:border-[var(--accent)]/30 hover:-translate-y-0.5">
      <div className="font-mono text-xl font-extrabold" style={{ color }}>{value}</div>
      <div className="text-[10px] font-semibold text-[var(--muted)] uppercase tracking-wider">{label}</div>
    </div>
  );
}

// ═══════════════════════════════════════════════════
// Review Panel Sub-Component
// ═══════════════════════════════════════════════════
const RISK_PRESETS = [
  { value: "conservative" as const, label: "Conservative", desc: "Lower thresholds — flags risk early", color: "var(--green)" },
  { value: "balanced" as const, label: "Balanced", desc: "Standard thresholds for routine planning", color: "var(--yellow)" },
  { value: "aggressive" as const, label: "Aggressive", desc: "Higher tolerance — only flags severe risk", color: "var(--orange)" },
];

function ReviewPanel({
  data, useWeb, setUseWeb, onConfirm, onRetry, disabled,
}: {
  data: ParseResponse;
  useWeb: boolean;
  setUseWeb: (v: boolean) => void;
  onConfirm: (countries: string[], summary: string, actions: Action[], riskProfile: "conservative" | "balanced" | "aggressive") => void;
  onRetry: () => void;
  disabled: boolean;
}) {
  const [selectedCountries, setSelectedCountries] = useState<Set<string>>(new Set(data.countries));
  const [editedSummary, setEditedSummary] = useState(data.scenario_summary);
  const [actions, setActions] = useState<Action[]>([...data.actions]);
  const [riskProfile, setRiskProfile] = useState<"conservative" | "balanced" | "aggressive">("balanced");

  const toggleCountry = (c: string) => {
    setSelectedCountries((prev) => {
      const next = new Set(prev);
      if (next.has(c)) next.delete(c);
      else next.add(c);
      return next;
    });
  };

  const removeAction = (idx: number) => {
    setActions((prev) => prev.filter((_, i) => i !== idx));
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -20 }}
      className="glass-card overflow-hidden"
    >
      <div className="border-b border-[var(--border-color)] px-5 py-4 bg-gradient-to-r from-[var(--accent)]/5 to-transparent">
        <h3 className="text-sm font-bold text-[var(--text)] flex items-center gap-2">
          <Search size={15} className="text-[var(--accent)]" />
          Review & Confirm Analysis Parameters
        </h3>
        <p className="mt-1 text-xs text-[var(--muted)]">
          The system parsed your scenario for legal analysis. Review the interpretation below — confirm or modify countries and actions before the legal compliance assessment.
        </p>
      </div>

      <div className="space-y-4 px-5 py-4">
        {/* Summary */}
        <div>
          <label className="mb-1.5 block text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">
            Scenario Summary
          </label>
          <textarea
            value={editedSummary}
            onChange={(e) => setEditedSummary(e.target.value)}
            rows={2}
            aria-label="Scenario summary"
            className="w-full resize-none rounded-lg border border-[var(--border-color)] bg-[var(--bg)] px-3 py-2 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]"
          />
        </div>

        {/* Countries */}
        <div>
          <label className="mb-1.5 block text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">
            Nations for Legal Assessment <span className="font-normal normal-case text-[var(--dim)]">(click to toggle)</span>
          </label>
          <div className="flex flex-wrap gap-2">
            {(data.available_countries || []).map((c) => (
              <motion.button
                key={c}
                whileTap={{ scale: 0.95 }}
                onClick={() => toggleCountry(c)}
                className={`rounded-full px-3 py-1 text-xs font-semibold transition-all ${
                  selectedCountries.has(c)
                    ? "bg-[var(--accent)] text-white shadow-md"
                    : "border border-[var(--border-color)] bg-[var(--surface2)] text-[var(--muted)] hover:border-[var(--accent)]"
                }`}
              >
                {c}
              </motion.button>
            ))}
          </div>
        </div>

        {/* Actions */}
        <div>
          <label className="mb-1.5 block text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">
            Identified Actions
          </label>
          <div className="space-y-2">
            {actions.map((a, i) => (
              <motion.div
                key={i}
                layout
                className="group rounded-lg border border-[var(--border-color)] bg-[var(--surface2)] p-3"
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-bold text-[var(--accent)]">{a.actor}</span>
                    <span className="rounded-full bg-[var(--accent-glow)] px-2 py-0.5 text-[9px] font-bold text-[var(--accent)]">
                      {a.domain || "other"}
                    </span>
                  </div>
                  <button
                    onClick={() => removeAction(i)}
                    className="opacity-0 group-hover:opacity-100 transition-opacity text-[var(--dim)] hover:text-[var(--red)]"
                  >
                    <X size={14} />
                  </button>
                </div>
                <p className="mt-1 text-xs text-[var(--text)]">{a.action}</p>
                <p className="mt-0.5 flex items-center gap-1 text-[10px] text-[var(--dim)]">
                  <MapPin size={10} /> {a.location || "unspecified"}
                </p>
              </motion.div>
            ))}
          </div>
        </div>

        {/* Commander's Intent / Risk Tolerance */}
        <div>
          <label className="mb-1.5 flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">
            <Shield size={10} />
            Risk Tolerance (Commander&apos;s Intent)
          </label>
          <div className="flex gap-2">
            {RISK_PRESETS.map((p) => (
              <motion.button
                key={p.value}
                whileTap={{ scale: 0.95 }}
                onClick={() => setRiskProfile(p.value)}
                className={`flex-1 rounded-lg px-3 py-2 text-center transition-all ${
                  riskProfile === p.value
                    ? "border-2 shadow-md"
                    : "border border-[var(--border-color)] bg-[var(--surface2)] hover:border-[var(--accent)]"
                }`}
                style={riskProfile === p.value ? { borderColor: p.color, background: `color-mix(in srgb, ${p.color} 8%, var(--surface))` } : {}}
              >
                <div className={`text-xs font-bold ${riskProfile === p.value ? "text-[var(--text)]" : "text-[var(--muted)]"}`}>
                  {p.label}
                </div>
                <div className="text-[9px] text-[var(--dim)]">{p.desc}</div>
              </motion.button>
            ))}
          </div>
        </div>
      </div>

      {/* Controls */}
      <div className="flex flex-wrap items-center gap-3 border-t border-[var(--border-color)] px-5 py-4 bg-[var(--surface2)]/30">
        <motion.button
          whileHover={{ scale: 1.03, boxShadow: "0 0 30px rgba(99,102,241,0.4)" }}
          whileTap={{ scale: 0.97 }}
          onClick={() => onConfirm([...selectedCountries], editedSummary, actions, riskProfile)}
          disabled={disabled || selectedCountries.size === 0}
          className="flex items-center gap-2.5 rounded-xl bg-gradient-to-r from-[var(--accent)] via-[#7C3AED] to-[#8B5CF6] px-6 py-2.5 text-sm font-bold text-white shadow-lg shadow-[var(--accent)]/25 transition-all disabled:opacity-40 disabled:shadow-none"
        >
          {disabled ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
          Confirm & Begin Legal Assessment
        </motion.button>
        <motion.button
          whileHover={{ scale: 1.02 }}
          whileTap={{ scale: 0.98 }}
          onClick={onRetry}
          className="flex items-center gap-1.5 rounded-xl border border-[var(--border-color)] px-4 py-2.5 text-xs font-semibold text-[var(--muted)] hover:bg-[var(--surface2)] hover:border-[var(--accent)]/30 transition-all"
        >
          <RotateCcw size={12} /> Re-analyze
        </motion.button>
        <label className="flex items-center gap-2 rounded-lg border border-[var(--border-color)] bg-[var(--surface2)]/50 px-3 py-2 text-xs text-[var(--muted)] cursor-pointer hover:border-[var(--accent)]/50 transition-all">
          <input
            type="checkbox"
            checked={useWeb}
            onChange={(e) => setUseWeb(e.target.checked)}
            aria-label="Enable web search"
            className="rounded border-[var(--border-color)] accent-[var(--accent)]"
          />
          <Globe size={12} className="text-[var(--accent)]" /> Web Search
        </label>
      </div>
    </motion.div>
  );
}
