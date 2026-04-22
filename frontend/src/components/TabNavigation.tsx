"use client";

import { useRef } from "react";
import { useTheme } from "next-themes";
import { motion } from "framer-motion";
import { Crosshair, BarChart3, Globe2, FileText, MessageSquare, Activity, Settings2 } from "lucide-react";
import { useAppStore, type TabId } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";

const tabs: { id: TabId; label: string; icon: React.ReactNode; badgeKey?: "vizBadge" | "reportBadge" | "mapBadge" }[] = [
  { id: "scenario", label: "Scenario Analysis", icon: <Crosshair size={15} /> },
  { id: "visualizations", label: "Situation Awareness", icon: <BarChart3 size={15} />, badgeKey: "vizBadge" },
  { id: "arcticmap", label: "Arctic Map", icon: <Globe2 size={15} />, badgeKey: "mapBadge" },
  { id: "report", label: "Legal Brief", icon: <FileText size={15} />, badgeKey: "reportBadge" },
  { id: "technical", label: "Technical Details", icon: <Settings2 size={15} /> },
  { id: "chat", label: "Legal Research", icon: <MessageSquare size={15} /> },
  { id: "health", label: "System Health", icon: <Activity size={15} /> },
];

export default function TabNavigation() {
  const { activeTab, setActiveTab, vizBadge, reportBadge, mapBadge } = useAppStore(useShallow((s) => ({
    activeTab: s.activeTab, setActiveTab: s.setActiveTab, vizBadge: s.vizBadge, reportBadge: s.reportBadge, mapBadge: s.mapBadge,
  })));
  const { theme } = useTheme();
  const isLight = theme === "light";
  const tablistRef = useRef<HTMLDivElement>(null);

  const badges: Record<string, number> = { vizBadge, reportBadge, mapBadge };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();

    const currentIndex = tabs.findIndex((t) => t.id === activeTab);
    let nextIndex: number;
    if (e.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % tabs.length;
    } else {
      nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
    }

    setActiveTab(tabs[nextIndex].id);

    // Move focus to the newly active tab button
    const buttons = tablistRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
    buttons?.[nextIndex]?.focus();
  };

  return (
    <nav aria-label="Main navigation" className="sticky top-14 z-40 bg-[var(--bg)] backdrop-blur-2xl backdrop-saturate-150 border-b border-[var(--border-color)]">
      <div ref={tablistRef} role="tablist" onKeyDown={handleKeyDown} className="mx-auto flex max-w-[1440px] gap-0 overflow-x-auto px-4 md:px-6">
        {tabs.map((tab) => {
          const isActive = activeTab === tab.id;
          const badgeVal = tab.badgeKey ? badges[tab.badgeKey] : 0;

          return (
            <motion.button
              key={tab.id}
              onClick={() => setActiveTab(tab.id)}
              whileHover={{ y: -1 }}
              whileTap={{ scale: 0.97 }}
              className="group relative flex items-center gap-2 whitespace-nowrap px-4 py-3 text-sm font-medium transition-colors"
              style={{
                color: isActive ? "var(--accent)" : "var(--muted)",
              }}
              aria-selected={isActive}
              role="tab"
              tabIndex={isActive ? 0 : -1}
            >
              <motion.span
                animate={{ scale: isActive ? 1.15 : 1, rotate: isActive ? 0 : 0 }}
                whileHover={{ scale: 1.2 }}
                transition={{ type: "spring", stiffness: 400, damping: 20 }}
              >
                {tab.icon}
              </motion.span>
              <span className="hidden sm:inline">{tab.label}</span>

              {badgeVal > 0 && (
                <motion.span
                  initial={{ scale: 0 }}
                  animate={{ scale: 1 }}
                  transition={{ type: "spring", stiffness: 500, damping: 20 }}
                  className="flex h-4 min-w-4 items-center justify-center rounded-full bg-gradient-to-r from-[var(--accent)] to-[#8B5CF6] px-1 text-[13px] font-bold text-white shadow-sm shadow-[var(--accent)]/30"
                >
                  {badgeVal}
                </motion.span>
              )}

              {isActive && (
                <motion.div
                  layoutId="activeTabIndicator"
                  className={`absolute bottom-0 left-2 right-2 h-[2.5px] rounded-full ${isLight ? "bg-[var(--accent)]" : "bg-gradient-to-r from-[var(--accent)] to-[#8B5CF6]"}`}
                  style={{ boxShadow: "0 0 12px var(--accent-glow)" }}
                  transition={{ type: "spring", stiffness: 400, damping: 30 }}
                />
              )}
            </motion.button>
          );
        })}
      </div>
    </nav>
  );
}
