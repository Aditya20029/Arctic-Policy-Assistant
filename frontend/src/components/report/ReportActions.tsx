"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Download, Printer, MessageSquare, Check, Star } from "lucide-react";
import { submitFeedback } from "@/lib/api";
import type { ScenarioResult, Citation } from "@/lib/api";
import { useAppStore } from "@/lib/store";
import { cardVariant } from "./ReportCard";

export function ReasoningTrace({ stages }: { stages: { stage: string; model?: string; thoughts: string[] }[] }) {
  const [openIds, setOpenIds] = useState<Set<number>>(new Set());
  const toggle = (i: number) => setOpenIds((prev) => { const n = new Set(prev); if (n.has(i)) { n.delete(i); } else { n.add(i); } return n; });

  const stageIcons: Record<string, string> = {
    "Answer Generation": "\uD83E\uDD16", "Answer Generation (Escalated)": "\uD83D\uDE80", "Verification": "\u2705",
    "Scenario Parsing": "\uD83D\uDD0D", "Evidence Reranking": "\uD83D\uDCC8", "Evidence Summarization": "\uD83D\uDCCB",
    "Objective Evaluation": "\u2696", "Report Composition": "\uD83D\uDCDD",
  };

  return (
    <div className="space-y-2">
      {stages.map((stage, i) => (
        <div key={i}>
          <button aria-expanded={openIds.has(i)} onClick={() => toggle(i)} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs hover:bg-[var(--surface2)] transition-colors">
            <span>{openIds.has(i) ? "\u25BC" : "\u25B6"}</span>
            <span>{stageIcons[stage.stage] || "\uD83E\uDDE0"}</span>
            <span className="font-semibold text-[var(--text)]">{stage.stage}</span>
            {stage.model && <span className="text-[var(--dim)]">({stage.model})</span>}
          </button>
          <AnimatePresence>
            {openIds.has(i) && (
              <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }}
                className="overflow-hidden pl-10">
                {stage.thoughts.length === 0 ? (
                  <p className="py-2 text-[13px] italic text-[var(--dim)]">No reasoning captured</p>
                ) : stage.thoughts.map((t, j) => (
                  <p key={j} className="border-l-2 border-[var(--accent-glow)] py-1 pl-3 text-[13px] leading-relaxed text-[var(--muted)]">{t}</p>
                ))}
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      ))}
    </div>
  );
}

export function DownloadReceiptButton({ data }: { data: ScenarioResult }) {
  const handleDownload = () => {
    const receipt = {
      run_manifest: data.run_manifest,
      trust_summary: data.trust_summary,
      risk: data.risk ? { overall: data.risk.overall, overall_score: data.risk.overall_score } : null,
      diagnostics_snapshot: {
        countries: data.diagnostics?.countries,
        assessments_total: data.diagnostics?.assessments_total,
        assessments_relevant: data.diagnostics?.assessments_relevant,
        evidence_chunks: data.diagnostics?.evidence_chunks,
        violations_count: data.diagnostics?.violations_count,
        total_ms: data.diagnostics?.total_ms,
      },
      citation_ids: data.citations || [],
    };
    const blob = new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `run-receipt-${data.run_manifest?.run_id || "unknown"}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <motion.button
      custom={0.7}
      variants={cardVariant}
      initial="hidden"
      animate="visible"
      onClick={handleDownload}
      className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[13px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
    >
      <Download size={12} />
      Download Run Receipt
    </motion.button>
  );
}

export function PrintReportButton() {
  const { scenarioData } = useAppStore();

  const handlePrint = () => {
    if (!scenarioData) return;
    const data = scenarioData;
    const ts = data.run_manifest?.timestamp;
    const reportDate = (ts ? new Date(ts) : new Date()).toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric" });
    const countries = (data.diagnostics?.countries || []).join(", ");
    const assessCount = (data.assessments || []).length;

    const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    const strip = (s: string) => esc(s.replace(/\bea_\d+\b/g, "").replace(/\((?:,?\s*)+\)/g, "").replace(/\s{2,}/g, " ").trim());
    const stripCites = (s: string) => strip(s).replace(/\[[A-Za-z0-9_]+\]/g, "");

    let sections = "";

    // BOTTOM LINE
    if (data.bluf) {
      const riskBadge = data.risk?.overall ? `<span style="display:inline-block;margin-left:12px;padding:2px 10px;border-radius:12px;font-size:10px;font-weight:700;background:${data.risk.overall === "NO-GO" ? "#FEE2E2" : data.risk.overall === "GO" ? "#DCFCE7" : "#FEF3C7"};color:${data.risk.overall === "NO-GO" ? "#DC2626" : data.risk.overall === "GO" ? "#16A34A" : "#CA8A04"}">${esc(data.risk.overall)}</span>` : "";
      sections += `<div style="margin-bottom:24px;border:1.5px solid #D1D5DB;border-radius:8px;padding:20px;border-left:4px solid #2563EB;page-break-inside:avoid"><h2 style="margin:0 0 12px 0;font-size:11px;font-weight:700;letter-spacing:2px;color:#6B7280;text-transform:uppercase">BOTTOM LINE${riskBadge}</h2><p style="margin:0;font-size:13px;line-height:1.8;color:#111827">${stripCites(data.bluf)}</p></div>`;
    }

    // ANALYSIS
    if (data.executive_summary) {
      const text = stripCites(data.executive_summary);
      const headers = ["WHAT WE KNOW:", "WHAT IS UNRESOLVED:", "WHAT CHANGES THE ANSWER:", "SITUATION:", "LEGAL ANALYSIS:", "RISK ASSESSMENT:", "APPLICABLE LAW:"];
      let formatted = text;
      headers.forEach(h => {
        const hNoColon = h.replace(/:$/, "");
        formatted = formatted.replace(new RegExp(esc(h), "g"), `</p><p style="margin:14px 0 6px 0;font-size:11px;font-weight:700;letter-spacing:2px;color:#2563EB;text-transform:uppercase">${esc(hNoColon)}</p><p style="margin:0;font-size:13px;line-height:1.8;color:#111827">`);
      });
      sections += `<div style="margin-bottom:24px;border:1.5px solid #D1D5DB;border-radius:8px;padding:20px;page-break-inside:avoid"><h2 style="margin:0 0 12px 0;font-size:11px;font-weight:700;letter-spacing:2px;color:#6B7280;text-transform:uppercase">ANALYSIS</h2><p style="margin:0;font-size:13px;line-height:1.8;color:#111827">${formatted}</p></div>`;
    }

    // OPTIONS
    const actions = data.recommended_actions || [];
    if (actions.length > 0) {
      let opts = "";
      actions.forEach((coa: string | { action?: string; risk_level?: string; considerations?: string }, i: number) => {
        const riskLevel = typeof coa === "object" ? coa.risk_level : undefined;
        const riskColor = riskLevel === "low" ? "#16A34A" : riskLevel === "high" ? "#DC2626" : "#CA8A04";
        const actionText = typeof coa === "string" ? coa : coa.action || "";
        const riskTag = typeof coa === "object" && riskLevel ? `<span style="margin-left:8px;padding:1px 8px;border-radius:12px;font-size:9px;font-weight:700;color:${riskColor};background:${riskColor}15">${esc(riskLevel)} risk</span>` : "";
        opts += `<div style="margin-bottom:12px;border-left:3px solid ${riskColor};padding:8px 0 8px 16px"><div style="margin-bottom:6px"><strong style="font-size:13px;color:#111827">Option ${i + 1}</strong>${riskTag}</div><p style="margin:0;font-size:12px;line-height:1.75;color:#111827">${stripCites(actionText)}</p>`;
        if (typeof coa === "object" && coa.considerations) {
          opts += `<p style="margin:6px 0 0;font-size:10px;line-height:1.6;color:#6B7280;font-style:italic">${stripCites(coa.considerations)}</p>`;
        }
        opts += `</div>`;
      });
      sections += `<div style="margin-bottom:24px;border:1.5px solid #D1D5DB;border-radius:8px;padding:20px;page-break-inside:avoid"><h2 style="margin:0 0 12px 0;font-size:11px;font-weight:700;letter-spacing:2px;color:#6B7280;text-transform:uppercase">OPTIONS</h2>${opts}</div>`;
    }

    // UNRESOLVED QUESTIONS
    const caveats = data.legal_caveats || [];
    if (caveats.length > 0) {
      let qs = "";
      caveats.forEach((c: string) => {
        qs += `<div style="margin-bottom:8px;border-left:3px solid #CA8A04;padding:8px 0 8px 16px;font-size:12px;line-height:1.75;color:#111827">${stripCites(c)}</div>`;
      });
      sections += `<div style="margin-bottom:24px;border:1.5px solid #D1D5DB;border-radius:8px;padding:20px;border-left:4px solid #CA8A04;page-break-inside:avoid"><h2 style="margin:0 0 12px 0;font-size:11px;font-weight:700;letter-spacing:2px;color:#6B7280;text-transform:uppercase">UNRESOLVED QUESTIONS</h2>${qs}</div>`;
    }

    // SOURCES
    const citations = data.citation_details || [];
    if (citations.length > 0) {
      let srcs = "";
      citations.forEach((c: Citation, i: number) => {
        srcs += `<div style="padding:4px 0;border-bottom:1px solid #E5E7EB;font-size:11px;line-height:1.6"><strong style="color:#2563EB">[${i + 1}]</strong> <span style="color:#111827">${esc(c.title || "Untitled")}</span>`;
        if (c.url) srcs += ` <span style="color:#6B7280;font-size:9px;word-break:break-all">${esc(c.url)}</span>`;
        srcs += `</div>`;
      });
      sections += `<div style="margin-bottom:24px;border:1.5px solid #D1D5DB;border-radius:8px;padding:20px;page-break-inside:avoid"><h2 style="margin:0 0 12px 0;font-size:11px;font-weight:700;letter-spacing:2px;color:#6B7280;text-transform:uppercase">SOURCES (${citations.length})</h2>${srcs}</div>`;
    }

    const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>JAG Legal Brief - ${esc(reportDate)}</title><style>@page{margin:2cm 1.8cm;size:letter}body{margin:0;padding:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:#111827;background:#fff;font-size:12px;line-height:1.6}*{box-sizing:border-box}</style></head><body><div style="max-width:700px;margin:0 auto;padding:20px 0"><div style="text-align:center;border-bottom:3px solid #2563EB;padding-bottom:12px;margin-bottom:24px"><h1 style="margin:0;font-size:18px;font-weight:800;letter-spacing:3px;color:#1E3A5F">ARCTIC POLICY INTELLIGENCE ENGINE</h1><p style="margin:4px 0 0;font-size:11px;color:#4B5563">JAG Decision Support Brief — ${esc(reportDate)}</p><p style="margin:2px 0 0;font-size:11px;color:#4B5563">${esc(countries)} • ${assessCount} Obligations Evaluated</p>${data.run_manifest?.run_id ? `<p style="margin:2px 0 0;font-size:9px;color:#9CA3AF">Run ID: ${esc(data.run_manifest.run_id)}</p>` : ""}</div><div style="background:#2563EB;color:#fff;padding:16px 20px;border-radius:8px;margin-bottom:24px"><h2 style="margin:0;font-size:12px;font-weight:700;letter-spacing:2px;text-transform:uppercase">JAG DECISION SUPPORT BRIEF</h2><p style="margin:4px 0 0;font-size:10px;opacity:0.8">Arctic Legal Intelligence System</p><p style="margin:4px 0 0;font-size:9px;opacity:0.6">${esc(reportDate)} • ${(data.diagnostics?.countries || []).length} Nations Assessed • ${assessCount} Obligations Evaluated</p></div>${sections}</div></body></html>`;

    const printWindow = window.open("", "_blank", "width=800,height=900");
    if (printWindow) {
      printWindow.document.write(html);
      printWindow.document.close();
      setTimeout(() => {
        printWindow.print();
        setTimeout(() => printWindow.close(), 1000);
      }, 300);
    }
  };

  return (
    <motion.button
      custom={0.75}
      variants={cardVariant}
      initial="hidden"
      animate="visible"
      onClick={handlePrint}
      className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[13px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
    >
      <Printer size={12} />
      Export PDF
    </motion.button>
  );
}

export function FeedbackButton({ data }: { data: ScenarioResult }) {
  const [open, setOpen] = useState(false);
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    if (rating < 1) return;
    setSubmitting(true);
    try {
      await submitFeedback({
        endpoint: "scenario",
        request_text: data.scenario_summary || "scenario analysis",
        rating,
        comment,
      });
      setSubmitted(true);
    } catch {
      // Silently fail -- feedback is non-critical
    } finally {
      setSubmitting(false);
    }
  };

  if (submitted) {
    return (
      <motion.div custom={0.8} variants={cardVariant} initial="hidden" animate="visible"
        className="flex items-center gap-1.5 rounded-lg border border-[var(--green)]/30 bg-[var(--green)]/5 px-3 py-1.5 text-[13px] font-semibold text-[var(--green)]">
        <Check size={12} /> Feedback submitted -- thank you!
      </motion.div>
    );
  }

  return (
    <div className="relative">
      <motion.button
        custom={0.8}
        variants={cardVariant}
        initial="hidden"
        animate="visible"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[13px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
      >
        <MessageSquare size={12} />
        Rate this Analysis
      </motion.button>
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            className="absolute left-0 top-full z-20 mt-1 w-72 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] p-3 shadow-lg"
          >
            <p className="mb-2 text-[13px] font-bold uppercase tracking-wider text-[var(--dim)]">Rate Analysis Quality</p>
            <div className="mb-2 flex gap-1">
              {[1, 2, 3, 4, 5].map((n) => (
                <button key={n} onClick={() => setRating(n)} className="transition-transform hover:scale-110">
                  <Star size={18} className={n <= rating ? "fill-[var(--yellow)] text-[var(--yellow)]" : "text-[var(--dim)]"} />
                </button>
              ))}
            </div>
            <textarea
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder="Optional comments..."
              rows={2}
              aria-label="Feedback comments"
              className="mb-2 w-full rounded border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-1 text-xs text-[var(--text)] placeholder-[var(--dim)] outline-none focus:border-[var(--accent)]"
            />
            <div className="flex gap-2">
              <button
                onClick={handleSubmit}
                disabled={rating < 1 || submitting}
                className="rounded bg-[var(--accent)] px-3 py-1 text-[13px] font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-40"
              >
                {submitting ? "Sending..." : "Submit"}
              </button>
              <button
                onClick={() => setOpen(false)}
                className="rounded border border-[var(--border-color)] px-3 py-1 text-[13px] text-[var(--muted)] hover:bg-[var(--surface2)]"
              >
                Cancel
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
