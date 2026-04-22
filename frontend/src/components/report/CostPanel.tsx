"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, DollarSign, Clock, Cpu } from "lucide-react";
import { useTheme } from "next-themes";
import { formatMs } from "@/lib/utils";
import type { DiagnosticsData, RunManifest } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

const STAGES: { key: string; label: string; color: string }[] = [
  { key: "parse_ms", label: "Parse", color: "#8B5CF6" },
  { key: "retrieval_ms", label: "Retrieval", color: "#3B82F6" },
  { key: "evaluation_ms", label: "Evaluation", color: "#22C55E" },
  { key: "composition_ms", label: "Composition", color: "#F59E0B" },
  { key: "analysis_ms", label: "Analysis", color: "#EF4444" },
];

export default function CostPanel({
  diagnostics,
  runManifest,
  idx,
}: {
  diagnostics?: DiagnosticsData;
  runManifest?: RunManifest;
  idx: number;
}) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const [expanded, setExpanded] = useState(false);

  if (!diagnostics) return null;

  const cost = diagnostics.cost as Record<string, unknown> | undefined;
  const totalCost = (cost?.total_cost_usd as number) || 0;
  const llmCalls = (cost?.llm_calls as number) || 0;
  const totalMs = diagnostics.total_ms || 0;

  const stageValues = STAGES.map((s) => ({
    ...s,
    ms: (diagnostics as Record<string, unknown>)[s.key] as number || 0,
  }));
  const stageTotal = stageValues.reduce((sum, s) => sum + s.ms, 0) || 1;

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      role="button" aria-expanded={expanded}
      className="relative overflow-hidden rounded-2xl cursor-pointer"
      onClick={() => setExpanded(!expanded)}
    >
      <div className="absolute inset-0 rounded-2xl opacity-30" style={{ padding: "1px", background: "linear-gradient(135deg, #6366F150, transparent 30%, transparent 70%, #6366F130)", WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative p-4 backdrop-blur-xl" style={{ background: lt ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: lt ? "0 2px 8px rgba(0,0,0,0.06)" : undefined }}>
      <div className="absolute top-0 left-0 right-0 h-[1.5px]" style={{ background: "linear-gradient(90deg, transparent, #6366F140, transparent)" }} />
      <div className="flex items-center gap-2.5">
        <div className="flex h-8 w-8 items-center justify-center rounded-xl" style={{ background: "linear-gradient(135deg, #6366F125, #6366F108)", boxShadow: "0 0 10px #6366F110" }}>
          <Cpu size={14} className="text-[#6366F1]" />
        </div>
        <div className="flex-1 flex items-center gap-3 flex-wrap">
          <span className="text-[13px] font-bold text-[var(--text)]">Performance</span>
          <span className="inline-flex items-center gap-1 text-[13px] text-[var(--muted)]">
            <Clock size={10} /> {formatMs(totalMs)}
          </span>
          {totalCost > 0 && (
            <span className="inline-flex items-center gap-1 text-[13px] text-[var(--muted)]">
              <DollarSign size={10} /> ${totalCost.toFixed(4)}
            </span>
          )}
          {llmCalls > 0 && (
            <span className="text-[13px] text-[var(--dim)]">{llmCalls} LLM calls</span>
          )}
          <ChevronDown size={12} className={`text-[var(--dim)] transition-transform ml-auto ${expanded ? "rotate-180" : ""}`} />
        </div>
      </div>

      <AnimatePresence>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.25 }}
            className="overflow-hidden"
          >
            <div className="mt-3 space-y-3">
              {/* Timing waterfall */}
              <div>
                <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-1.5">Pipeline Timing</p>
                <div className="flex h-5 rounded-full overflow-hidden bg-[var(--surface2)]">
                  {stageValues.map((s) => {
                    const pct = (s.ms / stageTotal) * 100;
                    if (pct < 1) return null;
                    return (
                      <motion.div
                        key={s.key}
                        className="h-full relative group"
                        style={{ background: s.color, width: `${pct}%` }}
                        initial={{ width: 0 }}
                        animate={{ width: `${pct}%` }}
                        transition={{ duration: 0.5, ease: [0.4, 0, 0.2, 1] }}
                        title={`${s.label}: ${formatMs(s.ms)}`}
                      />
                    );
                  })}
                </div>
                <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1">
                  {stageValues.map((s) => (
                    <div key={s.key} className="flex items-center gap-1">
                      <div className="h-2 w-2 rounded-full" style={{ background: s.color }} />
                      <span className="text-[11px] text-[var(--muted)]">{s.label}: {formatMs(s.ms)}</span>
                    </div>
                  ))}
                </div>
              </div>

              {/* Model versions */}
              {runManifest?.models && Object.keys(runManifest.models).length > 0 && (
                <div>
                  <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--dim)] mb-1">Models</p>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(runManifest.models).map(([role, model]) => (
                      <span key={role} className="rounded-full border border-[var(--border-color)] px-2 py-0.5 text-[11px] text-[var(--muted)]">
                        <span className="font-semibold text-[var(--text)]">{role}:</span> {String(model)}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* Run metadata */}
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[var(--dim)]">
                {runManifest?.run_id && <span>Run: {runManifest.run_id.slice(0, 12)}</span>}
                {runManifest?.git_sha && <span>SHA: {runManifest.git_sha.slice(0, 8)}</span>}
                {diagnostics.request_id && <span>Req: {diagnostics.request_id.slice(0, 12)}</span>}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      </div>
    </motion.div>
  );
}
