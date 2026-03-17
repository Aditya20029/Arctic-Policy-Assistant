"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { ChevronDown, ShieldCheck, ShieldAlert, ShieldQuestion } from "lucide-react";
import type { TrustSummary } from "@/lib/api";

const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

export default function TrustBanner({ trust, idx }: { trust?: TrustSummary; idx: number }) {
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

  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="rounded-lg border p-3 cursor-pointer"
      style={{ background: bg, borderColor: border }}
      onClick={() => setShowDetail(!showDetail)}
    >
      <div className="flex items-center gap-2.5">
        <Icon size={18} style={{ color }} />
        <div className="flex-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold" style={{ color }}>Trust Level: {level}</span>
            <ChevronDown size={12} className={`text-[var(--dim)] transition-transform ${showDetail ? "rotate-180" : ""}`} />
          </div>
          <p className="text-[10px] text-[var(--muted)] mt-0.5">{summary}</p>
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
            <p className="mt-0.5 text-[10px] font-bold text-[var(--text)]">{trust.corroboration.High}H {trust.corroboration.Medium}M {trust.corroboration.Low}L</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Freshness</p>
            <p className="mt-0.5 text-[10px] font-bold text-[var(--text)]">{trust.freshness.Fresh}F {trust.freshness.Aging}A {trust.freshness.Stale}S</p>
          </div>
          <div className="rounded bg-[var(--surface)] p-2">
            <p className="text-[8px] font-bold uppercase tracking-wider text-[var(--dim)]">Coverage</p>
            <p className="mt-0.5 text-xs font-bold" style={{ color: trust.coverage_pct >= 0.5 ? "var(--green)" : trust.coverage_pct >= 0.3 ? "var(--yellow)" : "var(--red)" }}>{Math.round(trust.coverage_pct * 100)}%</p>
          </div>
        </div>
      )}
    </motion.div>
  );
}
