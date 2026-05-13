"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { Copy, Check } from "lucide-react";
import { copyToClipboard } from "@/lib/utils";
import { stripEaIds } from "@/components/report/CitationUtils";
import type { ScenarioResult } from "@/lib/api";

export const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

export default function ReportCard({ title, idx, accentBorder, copyKey, data, headerExtra, children }: {
  title: string; idx: number; accentBorder?: string; copyKey?: string; data?: ScenarioResult; citeTitleMap?: Record<string, string>; headerExtra?: React.ReactNode; children: React.ReactNode;
}) {
  const borderHex = accentBorder === "var(--accent)" ? "#6366F1" : accentBorder === "var(--yellow)" ? "#F59E0B" : accentBorder || "#6366F1";
  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="group/rc relative overflow-hidden rounded-2xl">
      {/* Gradient border */}
      <div className="absolute inset-0 rounded-2xl opacity-40 group-hover/rc:opacity-70 transition-opacity duration-500" style={{ padding: "1px", background: `linear-gradient(135deg, ${borderHex}50, transparent 30%, transparent 70%, ${borderHex}30)`, WebkitMask: "linear-gradient(#fff 0 0) content-box, linear-gradient(#fff 0 0)", WebkitMaskComposite: "xor", maskComposite: "exclude" }} />
      <div className="relative backdrop-blur-xl" style={{ background: "rgba(12,14,20,0.65)" }}>
        {/* Top accent line */}
        <div className="absolute top-0 left-0 right-0 h-[2px]" style={{ background: `linear-gradient(90deg, transparent, ${borderHex}50, transparent)` }} />
        {accentBorder && <div className="absolute top-0 left-0 bottom-0 w-[3px]" style={{ background: `linear-gradient(180deg, ${borderHex}, ${borderHex}40)` }} />}
        <div className="flex items-center gap-2 px-6 py-4">
          <h3 className="flex-1 text-[11px] font-bold tracking-[0.15em] text-[var(--muted)]">{title}</h3>
          {headerExtra}
          {copyKey && data && <CopySectionButton sectionKey={copyKey} data={data} />}
        </div>
        <div className="px-6 pb-6">{children}</div>
      </div>
    </motion.div>
  );
}

function CopySectionButton({ sectionKey, data }: { sectionKey: string; data: ScenarioResult }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const handleCopy = () => {
    let text = "";
    if (sectionKey === "bluf") text = data.bluf || "";
    else if (sectionKey === "executive_summary") text = data.executive_summary || "";
    else if (sectionKey === "key_findings") text = (data.key_findings || []).join("\n");
    else if (sectionKey === "risk") text = JSON.stringify(data.risk, null, 2);
    else if (sectionKey === "actions") text = (data.parsed_actions || []).map((a) => `${a.actor}: ${a.action} (${a.domain}, ${a.location})`).join("\n");
    else if (sectionKey === "conflicts") text = (data.structured_conflicts || []).map((c) => `${c.country_a} vs ${c.country_b}: ${c.description}`).join("\n");
    else if (sectionKey === "gaps") text = (data.policy_gaps || []).map((g) => `${g.description}${g.countries_affected?.length ? ` (${g.countries_affected.join(", ")})` : ""}`).join("\n");
    else if (sectionKey === "violations") text = Object.entries(data.violations_by_country || {}).map(([country, vs]) => `${country}:\n${vs.map((v) => `  - ${v.agency}: ${v.objective_text}`).join("\n")}`).join("\n\n");
    else if (sectionKey === "stakeholders") text = [
      ...(data.stakeholders?.allies || []).map((r) => `ALLY: ${r.country_a} -- ${r.country_b} (${r.relationship_type})`),
      ...(data.stakeholders?.opponents || []).map((r) => `ADVERSARY: ${r.country_a} -- ${r.country_b} (${r.relationship_type})`),
    ].join("\n");
    else text = JSON.stringify(data, null, 2);

    copyToClipboard(text)
      .then(() => {
        setFailed(false);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      })
      .catch((err) => {
        console.warn("Copy failed:", err);
        setCopied(false);
        setFailed(true);
        setTimeout(() => setFailed(false), 2500);
      });
  };

  return (
    <button onClick={handleCopy} className="flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-medium text-[var(--dim)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--accent)]">
      {copied ? <Check size={10} className="text-[var(--green)]" /> : <Copy size={10} />}
      {failed ? "Copy failed" : copied ? "Copied" : "Copy"}
    </button>
  );
}

function buildBriefText(data: ScenarioResult): string {
  // Render the brief as plain text mirroring what the user sees on screen.
  // Previously copied JSON.stringify(data) — clipboard got the whole API
  // payload (assertion ids, internal flags, raw structures) instead of the
  // human-readable brief.
  const sections: string[] = [];

  sections.push(`JAG DECISION SUPPORT BRIEF — ${new Date().toLocaleString()}`);

  if (data.scenario_summary) {
    sections.push(`\nSCENARIO\n${stripEaIds(data.scenario_summary)}`);
  }

  if (data.bluf) {
    sections.push(`\nBOTTOM LINE\n${stripEaIds(data.bluf)}`);
  }

  if (data.executive_summary) {
    sections.push(`\nANALYSIS\n${stripEaIds(data.executive_summary)}`);
  }

  const findings = data.key_findings || [];
  if (findings.length) {
    sections.push(
      `\nKEY FINDINGS\n${findings.map((f) => `- ${stripEaIds(f)}`).join("\n")}`,
    );
  }

  const actions = data.recommended_actions || [];
  if (actions.length) {
    const lines = actions.map((coa, i) => {
      if (typeof coa === "string") return `${i + 1}. ${stripEaIds(coa)}`;
      const head = stripEaIds(coa.action || "");
      const trigger = coa.trigger ? `\n   ⟶ ${stripEaIds(coa.trigger)}` : "";
      return `${i + 1}. ${head}${trigger}`;
    });
    sections.push(`\nRECOMMENDED ACTIONS\n${lines.join("\n")}`);
  }

  const caveats = data.legal_caveats || [];
  if (caveats.length) {
    sections.push(
      `\nUNRESOLVED QUESTIONS\n${caveats.map((c) => `- ${stripEaIds(c)}`).join("\n")}`,
    );
  }

  if (data.risk?.decision || data.risk?.overall_score != null) {
    const dec = data.risk?.decision || "n/a";
    const score = data.risk?.overall_score != null
      ? ` (overall risk ${(data.risk.overall_score * 100).toFixed(0)}%)`
      : "";
    sections.push(`\nDECISION\n${dec}${score}`);
  }

  return sections.filter(Boolean).join("\n");
}

export function CopyFullBriefButton({ data }: { data: ScenarioResult }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const handleCopy = () => {
    const text = buildBriefText(data);
    copyToClipboard(text)
      .then(() => {
        setFailed(false);
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      })
      .catch((err) => {
        console.warn("Copy failed:", err);
        setCopied(false);
        setFailed(true);
        setTimeout(() => setFailed(false), 2500);
      });
  };
  return (
    <button onClick={handleCopy} className="mt-2 rounded-md bg-white/10 px-3 py-1 text-[10px] font-bold tracking-wider uppercase backdrop-blur-sm hover:bg-white/20 transition-colors">
      {failed ? "COPY FAILED" : copied ? "COPIED" : "COPY FULL BRIEF"}
    </button>
  );
}
