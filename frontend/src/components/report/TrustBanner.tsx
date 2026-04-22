"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { ChevronDown, ShieldCheck, ShieldAlert, ShieldQuestion } from "lucide-react";
import { useTheme } from "next-themes";
import type { TrustSummary } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

export default function TrustBanner({ trust, idx }: { trust?: TrustSummary; idx: number }) {
  const { theme } = useTheme();
  const lt = theme === "light";
  const [showDetail, setShowDetail] = useState(false);

  if (!trust) return null;

  const level = trust.level;
  const Icon = level === "Strong" ? ShieldCheck : level === "Mixed" ? ShieldQuestion : ShieldAlert;
  const bg = level === "Strong" ? "rgba(34,197,94,0.08)" : level === "Mixed" ? "rgba(234,179,8,0.08)" : "rgba(239,68,68,0.08)";
  const border = level === "Strong" ? "rgba(34,197,94,0.25)" : level === "Mixed" ? "rgba(234,179,8,0.25)" : "rgba(239,68,68,0.25)";
  const color = level === "Strong" ? "var(--green)" : level === "Mixed" ? "var(--yellow)" : "var(--red)";
  const summary = level === "Strong"
    ? "Evidence base meets high-confidence standards for decision support."
    : level === "Mixed"
    ? "Evidence base has gaps — verify critical claims before acting."
    : "Evidence base is insufficient for confident recommendations.";

  const hex = level === "Strong" ? "#22C55E" : level === "Mixed" ? "#EAB308" : "#EF4444";

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      role="button" aria-expanded={showDetail}
      className="relative overflow-hidden rounded-2xl cursor-pointer"
      onClick={() => setShowDetail(!showDetail)}
    >
      <div className="absolute inset-0 rounded-2xl opacity-50" style={{ padding: "1px", background: `linear-gradient(135deg, ${hex}50, transparent 30%, transparent 70%, ${hex}30)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative p-4 backdrop-blur-xl" style={{ background: lt ? "#FFFFFF" : "rgba(12,14,20,0.88)", boxShadow: lt ? "0 2px 8px rgba(0,0,0,0.06)" : undefined }}>
      <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${hex}50, transparent)` }} />
      <div className="flex items-center gap-2.5">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl" style={{ background: `linear-gradient(135deg, ${hex}25, ${hex}08)`, boxShadow: `0 0 12px ${hex}12` }}>
          <Icon size={16} style={{ color: hex }} />
        </div>
        <div className="flex-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold" style={{ color: hex }}>Trust Level: {level}</span>
            <ChevronDown size={12} className={`text-[var(--dim)] transition-transform ${showDetail ? "rotate-180" : ""}`} />
          </div>
          <p className="text-[13px] text-[var(--muted)] mt-0.5">{summary}</p>
        </div>
      </div>
      {showDetail && (
        <div className="mt-2.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Authority</p>
            <p className="mt-0.5 text-xs font-bold" style={{ color: trust.authority_pct >= 0.4 ? "var(--green)" : trust.authority_pct >= 0.2 ? "var(--yellow)" : "var(--red)" }}>{Math.round(trust.authority_pct * 100)}%</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Corroboration</p>
            <p className="mt-0.5 text-[13px] font-bold text-[var(--text)]">{trust.corroboration.High}H {trust.corroboration.Medium}M {trust.corroboration.Low}L</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Freshness</p>
            <p className="mt-0.5 text-[13px] font-bold text-[var(--text)]">{trust.freshness.Fresh}F {trust.freshness.Aging}A {trust.freshness.Stale}S</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Coverage</p>
            <p className="mt-0.5 text-xs font-bold" style={{ color: trust.coverage_pct >= 0.5 ? "var(--green)" : trust.coverage_pct >= 0.3 ? "var(--yellow)" : "var(--red)" }}>{Math.round(trust.coverage_pct * 100)}%</p>
          </div>
        </div>
      )}
      </div>
    </motion.div>
  );
}
