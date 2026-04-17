"use client";

import { useEffect, useRef, useState } from "react";
import { Info, X } from "lucide-react";

/**
 * Small click-to-open info popover. No external popover lib so the bundle
 * stays light. Closes on outside click and on Esc.
 *
 * Use next to a metric or label that needs an inline definition (e.g. the
 * GO / CAUTION / NO-GO decision banner — users couldn't tell what the
 * label meant or what triggered it).
 */
export default function InfoPopover({
  title,
  children,
  align = "left",
  iconSize = 14,
  ariaLabel,
}: {
  title?: string;
  children: React.ReactNode;
  align?: "left" | "right";
  iconSize?: number;
  ariaLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!containerRef.current) return;
      if (!containerRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={containerRef} className="relative inline-block">
      <button
        type="button"
        aria-label={ariaLabel || "More info"}
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        className="inline-flex items-center justify-center rounded-full p-0.5 text-[var(--dim)] transition-colors hover:bg-white/10 hover:text-[var(--accent)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)]"
      >
        <Info size={iconSize} strokeWidth={2} />
      </button>
      {open && (
        <div
          role="dialog"
          className={`absolute top-full z-50 mt-2 w-80 max-w-[90vw] rounded-lg border border-white/10 bg-[#0c0e14] p-4 text-[12px] leading-relaxed text-[var(--text)] shadow-xl shadow-black/50 backdrop-blur-xl ${
            align === "right" ? "right-0" : "left-0"
          }`}
          style={{ background: "rgba(12, 14, 20, 0.97)" }}
        >
          <div className="mb-2 flex items-start justify-between gap-2">
            {title && (
              <div className="text-[10px] font-bold uppercase tracking-[0.15em] text-[var(--accent)]">
                {title}
              </div>
            )}
            <button
              type="button"
              aria-label="Close"
              onClick={() => setOpen(false)}
              className="ml-auto -mr-1 -mt-1 rounded p-1 text-[var(--dim)] hover:bg-white/10 hover:text-[var(--text)]"
            >
              <X size={12} />
            </button>
          </div>
          <div className="space-y-2">{children}</div>
        </div>
      )}
    </div>
  );
}
