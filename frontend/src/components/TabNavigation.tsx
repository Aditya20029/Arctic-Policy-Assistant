"use client";

import { useRef } from "react";
import { motion } from "framer-motion";
import { Crosshair, BarChart3, Globe2, FileText, MessageSquare, Activity } from "lucide-react";
import { useAppStore, type TabId } from "@/lib/store";
import { useShallow } from "zustand/react/shallow";

const tabs: { id: TabId; label: string; icon: React.ReactNode; badgeKey?: "vizBadge" | "reportBadge" | "mapBadge" }[] = [
  { id: "scenario", label: "Scenario Analysis", icon: <Crosshair size={15} /> },
  { id: "visualizations", label: "Situation Awareness", icon: <BarChart3 size={15} />, badgeKey: "vizBadge" },
  { id: "arcticmap", label: "Arctic Map", icon: <Globe2 size={15} />, badgeKey: "mapBadge" },
  { id: "report", label: "Legal Brief", icon: <FileText size={15} />, badgeKey: "reportBadge" },
  { id: "chat", label: "Legal Research", icon: <MessageSquare size={15} /> },
  { id: "health", label: "System Health", icon: <Activity size={15} /> },
];

export default function TabNavigation() {
  const { activeTab, setActiveTab, vizBadge, reportBadge, mapBadge } = useAppStore(useShallow((s) => ({
    activeTab: s.activeTab, setActiveTab: s.setActiveTab, vizBadge: s.vizBadge, reportBadge: s.reportBadge, mapBadge: s.mapBadge,
  })));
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
    <nav className="sticky top-14 z-40 border-b border-[var(--border-color)] bg-[var(--bg)]/90 backdrop-blur-lg">
      <div ref={tablistRef} role="tablist" onKeyDown={handleKeyDown} className="mx-auto flex max-w-[1440px] gap-0 overflow-x-auto px-4 md:px-6">
        {tabs.map((tab) => {
          const isActive = activeTab === tab.id;
          const badgeVal = tab.badgeKey ? badges[tab.badgeKey] : 0;

          return (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id)}
              className="group relative flex items-center gap-2 whitespace-nowrap px-4 py-3 text-sm font-medium transition-colors"
              style={{
                color: isActive ? "var(--accent)" : "var(--muted)",
              }}
              aria-selected={isActive}
              role="tab"
              tabIndex={isActive ? 0 : -1}
            >
              <span className="transition-transform group-hover:scale-110">
                {tab.icon}
              </span>
              <span className="hidden sm:inline">{tab.label}</span>

              {badgeVal > 0 && (
                <motion.span
                  initial={{ scale: 0 }}
                  animate={{ scale: 1 }}
                  className="flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-[9px] font-bold text-white"
                >
                  {badgeVal}
                </motion.span>
              )}

              {isActive && (
                <motion.div
                  layoutId="activeTabIndicator"
                  className="absolute bottom-0 left-0 right-0 h-0.5 rounded-full bg-[var(--accent)]"
                  transition={{ type: "spring", stiffness: 400, damping: 30 }}
                />
              )}
            </button>
          );
        })}
      </div>
    </nav>
  );
}
