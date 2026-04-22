"use client";

import { useState, useRef, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { MessageSquare, Send, X } from "lucide-react";
import { createAnnotation, type AnnotationCreatePayload } from "@/lib/api";

const SEVERITIES = [
  { value: "info", label: "Info", color: "var(--blue)" },
  { value: "warning", label: "Warning", color: "var(--yellow)" },
  { value: "correction", label: "Correction", color: "var(--orange)" },
  { value: "dispute", label: "Dispute", color: "var(--red)" },
] as const;

export default function AnnotationButton({
  targetType,
  targetId,
  runId,
  onCreated,
}: {
  targetType: string;
  targetId: string;
  runId?: string;
  onCreated?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [severity, setSeverity] = useState<AnnotationCreatePayload["severity"]>("info");
  const [tags, setTags] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const popRef = useRef<HTMLDivElement>(null);

  // Close on click outside
  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      if (popRef.current && !popRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [open]);

  const submit = async () => {
    if (!text.trim()) return;
    setSubmitting(true);
    const payload: AnnotationCreatePayload = {
      target_type: targetType,
      target_id: targetId,
      text: text.trim(),
      severity,
      run_id: runId,
      tags: tags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
    };
    await createAnnotation(payload);
    setText("");
    setTags("");
    setSeverity("info");
    setSubmitting(false);
    setOpen(false);
    onCreated?.();
  };

  return (
    <div className="relative inline-block" data-print-hide>
      <button
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        title="Add annotation"
        className="inline-flex items-center justify-center rounded-md p-1 text-[var(--dim)] transition-colors hover:bg-[var(--surface2)] hover:text-[var(--accent)]"
      >
        <MessageSquare size={13} />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            ref={popRef}
            initial={{ opacity: 0, y: -4, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -4, scale: 0.95 }}
            transition={{ duration: 0.15 }}
            className="absolute right-0 top-full z-50 mt-1 w-72 rounded-lg border border-[var(--border-color)] bg-[var(--surface)] p-3 shadow-lg"
          >
            {/* Header */}
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[13px] font-semibold text-[var(--muted)]">Add Annotation</span>
              <button onClick={() => setOpen(false)} className="text-[var(--dim)] hover:text-[var(--text)]">
                <X size={12} />
              </button>
            </div>

            {/* Text */}
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Your note or comment..."
              rows={3}
              aria-label="Annotation text"
              className="w-full rounded-md border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-1.5 text-[11px] text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none"
            />

            {/* Severity */}
            <div className="mt-2 flex items-center gap-1">
              <span className="text-[11px] text-[var(--dim)] mr-1">Severity:</span>
              {SEVERITIES.map((s) => (
                <button
                  key={s.value}
                  onClick={() => setSeverity(s.value)}
                  className="rounded-full border px-1.5 py-0.5 text-[8px] font-bold transition-all"
                  style={{
                    color: severity === s.value ? s.color : "var(--dim)",
                    borderColor: severity === s.value ? s.color : "var(--border-color)",
                    background:
                      severity === s.value
                        ? `color-mix(in srgb, ${s.color} 12%, transparent)`
                        : "transparent",
                  }}
                >
                  {s.label}
                </button>
              ))}
            </div>

            {/* Tags */}
            <input
              type="text"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="Tags (comma-separated)"
              aria-label="Annotation tags"
              className="mt-2 w-full rounded-md border border-[var(--border-color)] bg-[var(--surface2)] px-2 py-1 text-[13px] text-[var(--text)] placeholder:text-[var(--dim)] focus:border-[var(--accent)] focus:outline-none"
            />

            {/* Submit */}
            <button
              onClick={submit}
              disabled={!text.trim() || submitting}
              className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-md bg-[var(--accent)] px-3 py-1.5 text-[13px] font-semibold text-white transition-opacity hover:opacity-90 disabled:opacity-40"
            >
              <Send size={10} />
              {submitting ? "Saving..." : "Save Annotation"}
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
