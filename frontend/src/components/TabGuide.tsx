"use client";

import { useState, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { useTheme } from "next-themes";
import { BookOpen, X, ChevronDown, ChevronRight, HelpCircle } from "lucide-react";

/* ═══════════════════════════════════════════════════
   TabGuide — generic floating guide drawer.
   Accepts tab-specific title, intro, and sections.
   ═══════════════════════════════════════════════════ */

export type GuideEntry = {
  id: string;
  title: string;
  icon: React.ReactNode;
  short: string;
  body: React.ReactNode;
  accent?: string;
};

export type GuideSection = {
  group: string;
  entries: GuideEntry[];
};

interface TabGuideProps {
  /** Unique storage key per tab so hint state is independent */
  storageKey: string;
  /** Title shown in drawer header */
  title: string;
  /** Subtitle shown beneath the title */
  subtitle?: string;
  /** Intro paragraph at top of drawer */
  intro: React.ReactNode;
  /** Accordion sections */
  sections: GuideSection[];
  /** ID of the entry to expand by default */
  defaultExpanded?: string;
  /** Optional footer tip */
  footerTip?: React.ReactNode;
}

export default function TabGuide({
  storageKey,
  title,
  subtitle,
  intro,
  sections,
  defaultExpanded,
  footerTip,
}: TabGuideProps) {
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(defaultExpanded ?? sections[0]?.entries[0]?.id ?? null);
  const [hasSeenHint, setHasSeenHint] = useState(true);
  const { theme } = useTheme();
  const isLight = theme === "light";

  useEffect(() => {
    try {
      const seen = localStorage.getItem(`guide_hint_${storageKey}`);
      setHasSeenHint(!!seen);
    } catch {}
  }, [storageKey]);

  const dismissHint = () => {
    setHasSeenHint(true);
    try { localStorage.setItem(`guide_hint_${storageKey}`, "1"); } catch {}
  };

  const openPanel = () => {
    setOpen(true);
    dismissHint();
  };

  return (
    <>
      {/* Floating trigger button */}
      <motion.button
        onClick={openPanel}
        whileHover={{ scale: 1.05 }}
        whileTap={{ scale: 0.95 }}
        initial={{ opacity: 0, x: 20 }}
        animate={{ opacity: 1, x: 0 }}
        className="fixed right-5 bottom-6 z-[9998] flex items-center gap-2 rounded-full px-4 py-3 font-bold text-sm shadow-2xl"
        style={{
          background: isLight
            ? "linear-gradient(135deg, #0D9488, #06B6D4)"
            : "linear-gradient(135deg, #6366F1, #8B5CF6)",
          color: "#FFFFFF",
          boxShadow: isLight
            ? "0 12px 32px rgba(13,148,136,0.35), 0 0 0 1px rgba(255,255,255,0.3)"
            : "0 12px 32px rgba(99,102,241,0.45), 0 0 0 1px rgba(255,255,255,0.1)",
        }}
        aria-label="Open guide"
      >
        <HelpCircle size={18} />
        <span>Guide</span>
      </motion.button>

      {/* First-time hint bubble */}
      <AnimatePresence>
        {!hasSeenHint && !open && (
          <motion.div
            initial={{ opacity: 0, y: 8, scale: 0.9 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, scale: 0.9 }}
            className="fixed right-5 bottom-24 z-[9998] max-w-[260px] rounded-xl px-4 py-3 text-xs font-medium shadow-2xl"
            style={{
              background: isLight ? "#FFFFFF" : "#1E293B",
              color: isLight ? "#0F172A" : "#F1F5F9",
              border: isLight ? "2px solid #0D9488" : "2px solid #8B5CF6",
              boxShadow: isLight
                ? "0 8px 24px rgba(0,0,0,0.12)"
                : "0 8px 24px rgba(0,0,0,0.4)",
            }}
          >
            <div className="flex items-start gap-2">
              <BookOpen size={14} className="mt-0.5 flex-shrink-0" />
              <div>
                <b>Need help?</b>
                <div className="mt-1 opacity-80">Click <b>Guide</b> for a full explanation of every section on this page.</div>
              </div>
              <button onClick={dismissHint} className="ml-1 opacity-60 hover:opacity-100" aria-label="Dismiss hint">
                <X size={12} />
              </button>
            </div>
            <div
              className="absolute -bottom-2 right-6 h-3 w-3 rotate-45"
              style={{ background: isLight ? "#FFFFFF" : "#1E293B", borderRight: isLight ? "2px solid #0D9488" : "2px solid #8B5CF6", borderBottom: isLight ? "2px solid #0D9488" : "2px solid #8B5CF6" }}
            />
          </motion.div>
        )}
      </AnimatePresence>

      {/* Drawer */}
      <AnimatePresence>
        {open && (
          <>
            {/* Backdrop */}
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setOpen(false)}
              className="fixed inset-0 z-[9998] backdrop-blur-[2px]"
              style={{ background: "rgba(0,0,0,0.45)" }}
            />
            {/* Panel */}
            <motion.aside
              key="guide-panel"
              initial={{ x: "100%" }}
              animate={{ x: 0 }}
              exit={{ x: "100%" }}
              transition={{ type: "spring", damping: 28, stiffness: 260 }}
              className="fixed right-0 top-0 bottom-0 z-[9999] flex w-full max-w-[460px] flex-col shadow-2xl"
              style={{
                background: isLight ? "#FFFFFF" : "#0B0D12",
                borderLeft: `1px solid ${isLight ? "rgba(0,0,0,0.1)" : "rgba(255,255,255,0.08)"}`,
              }}
            >
              {/* Header */}
              <div
                className="flex items-center justify-between px-5 py-4"
                style={{
                  background: isLight
                    ? "linear-gradient(135deg, #0D9488, #06B6D4)"
                    : "linear-gradient(135deg, #6366F1, #8B5CF6)",
                  color: "#FFFFFF",
                }}
              >
                <div className="flex items-center gap-2.5">
                  <BookOpen size={18} />
                  <div>
                    <div className="text-[13px] font-extrabold uppercase tracking-[0.12em]">{title}</div>
                    {subtitle && <div className="text-[11px] font-medium opacity-80">{subtitle}</div>}
                  </div>
                </div>
                <button
                  onClick={() => setOpen(false)}
                  className="rounded-lg p-1.5 transition-colors hover:bg-white/15"
                  aria-label="Close guide"
                >
                  <X size={18} />
                </button>
              </div>

              {/* Intro */}
              <div
                className="px-5 py-3 text-[13px] leading-relaxed"
                style={{
                  background: isLight ? "#F7F4EF" : "rgba(255,255,255,0.03)",
                  color: isLight ? "#333333" : "#C7CBD4",
                  borderBottom: `1px solid ${isLight ? "rgba(0,0,0,0.08)" : "rgba(255,255,255,0.06)"}`,
                }}
              >
                {intro}
              </div>

              {/* Scrollable content */}
              <div className="flex-1 overflow-y-auto px-4 py-3">
                {sections.map((group, gi) => (
                  <div key={group.group} className={gi > 0 ? "mt-4" : ""}>
                    <div
                      className="px-1 pb-2 text-[10px] font-extrabold uppercase tracking-[0.18em]"
                      style={{ color: isLight ? "#0D9488" : "#8B5CF6" }}
                    >
                      {group.group}
                    </div>
                    <div className="space-y-1.5">
                      {group.entries.map((e) => {
                        const isOpen = expanded === e.id;
                        return (
                          <div
                            key={e.id}
                            className="overflow-hidden rounded-xl"
                            style={{
                              background: isLight ? "#FAFAF7" : "rgba(255,255,255,0.025)",
                              border: `1px solid ${isOpen ? (e.accent || "#3B82F6") + "55" : isLight ? "rgba(0,0,0,0.08)" : "rgba(255,255,255,0.06)"}`,
                              boxShadow: isOpen ? `0 0 0 2px ${(e.accent || "#3B82F6")}22` : "none",
                              transition: "border-color 0.2s, box-shadow 0.2s",
                            }}
                          >
                            <button
                              onClick={() => setExpanded(isOpen ? null : e.id)}
                              className="flex w-full items-start gap-2.5 px-3 py-2.5 text-left"
                              aria-expanded={isOpen}
                            >
                              <span
                                className="mt-0.5 flex h-6 w-6 flex-shrink-0 items-center justify-center rounded-md"
                                style={{ background: (e.accent || "#3B82F6") + "22", color: e.accent || "#3B82F6" }}
                              >
                                {e.icon}
                              </span>
                              <div className="flex-1">
                                <div className="text-[13px] font-bold" style={{ color: isLight ? "#111" : "#E6E8EE" }}>
                                  {e.title}
                                </div>
                                <div className="mt-0.5 text-[11px]" style={{ color: isLight ? "#555" : "#9AA0AC" }}>
                                  {e.short}
                                </div>
                              </div>
                              <span style={{ color: isLight ? "#777" : "#9AA0AC" }} className="mt-1">
                                {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                              </span>
                            </button>
                            <AnimatePresence initial={false}>
                              {isOpen && (
                                <motion.div
                                  initial={{ height: 0, opacity: 0 }}
                                  animate={{ height: "auto", opacity: 1 }}
                                  exit={{ height: 0, opacity: 0 }}
                                  transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                                  className="overflow-hidden"
                                >
                                  <div
                                    className="guide-body px-3 pb-3 pt-1 text-[12.5px] leading-[1.65]"
                                    style={{ color: isLight ? "#222" : "#C7CBD4" }}
                                  >
                                    {e.body}
                                  </div>
                                </motion.div>
                              )}
                            </AnimatePresence>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}

                {/* Footer note */}
                {footerTip && (
                  <div
                    className="mt-5 rounded-xl px-3 py-3 text-[11px] leading-relaxed"
                    style={{
                      background: isLight ? "rgba(13,148,136,0.06)" : "rgba(139,92,246,0.08)",
                      border: `1px dashed ${isLight ? "rgba(13,148,136,0.25)" : "rgba(139,92,246,0.3)"}`,
                      color: isLight ? "#0F766E" : "#C4B5FD",
                    }}
                  >
                    {footerTip}
                  </div>
                )}
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  );
}
