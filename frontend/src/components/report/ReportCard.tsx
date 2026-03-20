"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import { Copy, Check } from "lucide-react";
import { copyToClipboard } from "@/lib/utils";
import type { ScenarioResult } from "@/lib/api";

export const cardVariant = {
  hidden: { opacity: 0, y: 16 },
  visible: (i: number) => ({ opacity: 1, y: 0, transition: { delay: i * 0.06, duration: 0.35 } }),
};

export default function ReportCard({ title, idx, accentBorder, copyKey, data, headerExtra, children }: {
  title: string; idx: number; accentBorder?: string; copyKey?: string; data?: ScenarioResult; citeTitleMap?: Record<string, string>; headerExtra?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <motion.div custom={idx} variants={cardVariant} initial="hidden" animate="visible"
      className="glass-card overflow-hidden" style={accentBorder ? { borderLeft: `3px solid ${accentBorder}` } : {}}>
      <div className="flex items-center gap-2 px-4 py-3">
        <h3 className="flex-1 text-xs font-bold tracking-wider text-[var(--muted)]">{title}</h3>
        {headerExtra}
        {copyKey && data && <CopySectionButton sectionKey={copyKey} data={data} />}
      </div>
      <div className="px-4 pb-4">{children}</div>
    </motion.div>
  );
}

function CopySectionButton({ sectionKey, data }: { sectionKey: string; data: ScenarioResult }) {
  const [copied, setCopied] = useState(false);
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

    copyToClipboard(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }).catch(() => { console.warn("Clipboard copy failed"); });
  };

  return (
    <button onClick={handleCopy} className="flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-medium text-[var(--dim)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--accent)]">
      {copied ? <Check size={10} className="text-[var(--green)]" /> : <Copy size={10} />}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

export function CopyFullBriefButton({ data }: { data: ScenarioResult }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    const text = JSON.stringify(data, null, 2);
    copyToClipboard(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }).catch(() => { console.warn("Clipboard copy failed"); });
  };
  return (
    <button onClick={handleCopy} className="mt-2 rounded-md bg-white/10 px-3 py-1 text-[10px] font-bold tracking-wider uppercase backdrop-blur-sm hover:bg-white/20 transition-colors">
      {copied ? "COPIED" : "COPY FULL BRIEF"}
    </button>
  );
}
