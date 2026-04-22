"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, Target, AlertTriangle } from "lucide-react";
import { useTheme } from "next-themes";
import type { ConfidenceDecompositionData } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

const DIMENSIONS: { key: keyof Omit<ConfidenceDecompositionData, "composite" | "weakest_dimension">; label: string; description: string }[] = [
  { key: "retrieval", label: "Retrieval", description: "Quality and relevance of retrieved evidence" },
  { key: "attribution", label: "Attribution", description: "Source authority and credibility" },
  { key: "temporal", label: "Temporal", description: "Recency and currency of evidence" },
  { key: "diversity", label: "Diversity", description: "Breadth of perspectives and sources" },
  { key: "legal_anchor", label: "Legal Anchor", description: "Grounding in binding legal instruments" },
];

function barColor(value: number): string {
  if (value >= 0.7) return "var(--green)";
  if (value >= 0.4) return "var(--yellow)";
  return "var(--red)";
}

export default function ConfidenceDecomposition({ data, idx }: { data?: ConfidenceDecompositionData; idx: number }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const [expanded, setExpanded] = useState(false);

  if (!data) return null;

  const composite = data.composite ?? 0;
  const compositeColor = barColor(composite);

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      role="button" aria-expanded={expanded}
      className="relative overflow-hidden rounded-2xl cursor-pointer"
      onClick={() => setExpanded(!expanded)}
    >
      {(() => { const hex = composite >= 0.7 ? "#22C55E" : composite >= 0.4 ? "#EAB308" : "#EF4444"; return <div className="absolute inset-0 rounded-2xl opacity-40" style={{ padding: "1px", background: `linear-gradient(135deg, ${hex}50, transparent 30%, transparent 70%, ${hex}30)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />; })()}
      <div className="relative p-4 backdrop-blur-xl" style={{ background: lt ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: lt ? "0 2px 8px rgba(0,0,0,0.06)" : undefined }}>
      {(() => { const hex = composite >= 0.7 ? "#22C55E" : composite >= 0.4 ? "#EAB308" : "#EF4444"; return <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${hex}50, transparent)` }} />; })()}
      <div className="flex items-center gap-2.5">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl" style={{ background: `linear-gradient(135deg, ${composite >= 0.7 ? "#22C55E" : composite >= 0.4 ? "#EAB308" : "#EF4444"}25, ${composite >= 0.7 ? "#22C55E" : composite >= 0.4 ? "#EAB308" : "#EF4444"}08)`, boxShadow: `0 0 12px ${composite >= 0.7 ? "#22C55E" : composite >= 0.4 ? "#EAB308" : "#EF4444"}12` }}>
          <Target size={15} style={{ color: compositeColor }} />
        </div>
        <div className="flex-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-[var(--text)]">Confidence Decomposition</span>
            <span className="rounded-full px-2 py-0.5 text-[13px] font-bold" style={{ color: compositeColor, background: `color-mix(in srgb, ${compositeColor} 12%, transparent)` }}>
              {Math.round(composite * 100)}%
            </span>
            <ChevronDown size={12} className={`text-[var(--dim)] transition-transform ${expanded ? "rotate-180" : ""}`} />
          </div>
          <p className="text-[13px] text-[var(--muted)] mt-0.5">
            Weakest: <span className="font-semibold text-[var(--yellow)]">{(data.weakest_dimension || "").replace(/_/g, " ")}</span>
          </p>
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
            <div className="mt-3 space-y-2.5">
              {DIMENSIONS.map((dim) => {
                const val = data[dim.key] ?? 0;
                const isWeakest = dim.key === data.weakest_dimension;
                const color = barColor(val);
                return (
                  <div key={dim.key}>
                    <div className="flex items-center justify-between mb-1">
                      <div className="flex items-center gap-1.5">
                        {isWeakest && <AlertTriangle size={10} className="text-[var(--yellow)]" />}
                        <span className={`text-[13px] font-semibold ${isWeakest ? "text-[var(--yellow)]" : "text-[var(--text)]"}`}>
                          {dim.label}
                        </span>
                      </div>
                      <span className="text-[13px] font-bold" style={{ color }}>{Math.round(val * 100)}%</span>
                    </div>
                    <div className="h-2 rounded-full bg-[var(--surface2)] overflow-hidden">
                      <motion.div
                        className="h-full rounded-full"
                        style={{ background: color }}
                        initial={{ width: 0 }}
                        animate={{ width: `${Math.round(val * 100)}%` }}
                        transition={{ duration: 0.6, delay: 0.1, ease: [0.4, 0, 0.2, 1] }}
                      />
                    </div>
                    <p className="text-[11px] text-[var(--dim)] mt-0.5">{dim.description}</p>
                  </div>
                );
              })}

              {/* Composite bar */}
              <div className="mt-1 pt-2 border-t border-[var(--border-color)]">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-[13px] font-bold text-[var(--text)]">Composite Score</span>
                  <span className="text-xs font-bold" style={{ color: compositeColor }}>{Math.round(composite * 100)}%</span>
                </div>
                <div className="h-2.5 rounded-full bg-[var(--surface2)] overflow-hidden">
                  <motion.div
                    className="h-full rounded-full"
                    style={{ background: `linear-gradient(90deg, ${compositeColor}, color-mix(in srgb, ${compositeColor} 70%, white))` }}
                    initial={{ width: 0 }}
                    animate={{ width: `${Math.round(composite * 100)}%` }}
                    transition={{ duration: 0.8, delay: 0.3, ease: [0.4, 0, 0.2, 1] }}
                  />
                </div>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      </div>
    </motion.div>
  );
}
