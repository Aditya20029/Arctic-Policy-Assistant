"use client";

import { useState, useEffect, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { MessageSquare, Trash2, Tag, Clock } from "lucide-react";
import { listAnnotations, deleteAnnotation, type Annotation } from "@/lib/api";

const SEV_COLORS: Record<string, string> = {
  info: "var(--blue)",
  warning: "var(--yellow)",
  correction: "var(--orange)",
  dispute: "var(--red)",
};

export default function AnnotationList({
  targetType,
  targetId,
  runId,
  refreshKey = 0,
}: {
  targetType?: string;
  targetId?: string;
  runId?: string;
  refreshKey?: number;
}) {
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const items = await listAnnotations({ target_type: targetType, target_id: targetId, run_id: runId, limit: 50 });
      setAnnotations(items);
    } finally {
      setLoading(false);
    }
  }, [targetType, targetId, runId]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  const handleDelete = async (id: string) => {
    await deleteAnnotation(id);
    setAnnotations((prev) => prev.filter((a) => a.id !== id));
  };

  if (loading && annotations.length === 0) return null;
  if (annotations.length === 0) return null;

  return (
    <div className="mt-2 space-y-1.5" data-print-hide>
      <div className="flex items-center gap-1.5">
        <MessageSquare size={11} className="text-[var(--accent)]" />
        <span className="text-[11px] font-semibold text-[var(--muted)]">
          {annotations.length} Annotation{annotations.length !== 1 ? "s" : ""}
        </span>
      </div>
      <AnimatePresence mode="popLayout">
        {annotations.map((a) => (
          <motion.div
            key={a.id}
            layout
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            className="group rounded-md border border-[var(--border-color)] bg-[var(--surface2)] px-2.5 py-1.5"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-0.5">
                  <span
                    className="inline-block h-1.5 w-1.5 rounded-full"
                    style={{ background: SEV_COLORS[a.severity] ?? "var(--dim)" }}
                  />
                  <span className="text-[11px] font-bold capitalize" style={{ color: SEV_COLORS[a.severity] ?? "var(--dim)" }}>
                    {a.severity}
                  </span>
                  <span className="text-[8px] text-[var(--dim)]">by {a.author}</span>
                </div>
                <p className="text-[13px] text-[var(--text)] leading-relaxed">{a.text}</p>
                {a.tags && a.tags.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {a.tags.map((t, i) => (
                      <span
                        key={i}
                        className="inline-flex items-center gap-0.5 rounded-full bg-[var(--surface)] px-1.5 py-0.5 text-[8px] text-[var(--muted)]"
                      >
                        <Tag size={7} /> {t}
                      </span>
                    ))}
                  </div>
                )}
                <div className="mt-1 flex items-center gap-1 text-[8px] text-[var(--dim)]">
                  <Clock size={8} />
                  {new Date(a.created_at).toLocaleString()}
                </div>
              </div>
              <button
                onClick={() => handleDelete(a.id)}
                className="mt-0.5 rounded p-0.5 text-[var(--dim)] opacity-0 transition-all hover:bg-[var(--surface)] hover:text-[var(--red)] group-hover:opacity-100"
                title="Delete annotation"
              >
                <Trash2 size={11} />
              </button>
            </div>
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  );
}
