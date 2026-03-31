"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Download, Printer, MessageSquare, Check, Star } from "lucide-react";
import { submitFeedback } from "@/lib/api";
import type { ScenarioResult } from "@/lib/api";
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
                  <p className="py-2 text-[10px] italic text-[var(--dim)]">No reasoning captured</p>
                ) : stage.thoughts.map((t, j) => (
                  <p key={j} className="border-l-2 border-[var(--accent-glow)] py-1 pl-3 text-[10px] leading-relaxed text-[var(--muted)]">{t}</p>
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
      className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[10px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
    >
      <Download size={12} />
      Download Run Receipt
    </motion.button>
  );
}

export function PrintReportButton() {
  const handlePrint = () => {
    window.print();
  };

  return (
    <motion.button
      custom={0.75}
      variants={cardVariant}
      initial="hidden"
      animate="visible"
      onClick={handlePrint}
      className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[10px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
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
        className="flex items-center gap-1.5 rounded-lg border border-[var(--green)]/30 bg-[var(--green)]/5 px-3 py-1.5 text-[10px] font-semibold text-[var(--green)]">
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
        className="flex items-center gap-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] px-3 py-1.5 text-[10px] font-semibold text-[var(--muted)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--text)]"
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
            <p className="mb-2 text-[10px] font-bold uppercase tracking-wider text-[var(--dim)]">Rate Analysis Quality</p>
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
                className="rounded bg-[var(--accent)] px-3 py-1 text-[10px] font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-40"
              >
                {submitting ? "Sending..." : "Submit"}
              </button>
              <button
                onClick={() => setOpen(false)}
                className="rounded border border-[var(--border-color)] px-3 py-1 text-[10px] text-[var(--muted)] hover:bg-[var(--surface2)]"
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
