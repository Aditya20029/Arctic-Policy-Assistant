"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import TopBar from "@/components/TopBar";
import TabNavigation from "@/components/TabNavigation";
import HistoryPanel from "@/components/HistoryPanel";
import { useAppStore } from "@/lib/store";

const ScenarioTab = dynamic(() => import("@/components/tabs/ScenarioTab"), { ssr: false });
const VisualizationsTab = dynamic(() => import("@/components/tabs/VisualizationsTab"), { ssr: false });
const ArcticMapTab = dynamic(() => import("@/components/tabs/ArcticMapTab"), { ssr: false });
const ReportTab = dynamic(() => import("@/components/tabs/ReportTab"), { ssr: false });
const ChatTab = dynamic(() => import("@/components/tabs/ChatTab"), { ssr: false });

const tabComponents: Record<string, React.ComponentType> = {
  scenario: ScenarioTab,
  visualizations: VisualizationsTab,
  arcticmap: ArcticMapTab,
  report: ReportTab,
  chat: ChatTab,
};

export default function Home() {
  const { activeTab } = useAppStore();
  const [mountedTabs, setMountedTabs] = useState<Set<string>>(new Set([activeTab]));

  useEffect(() => {
    setMountedTabs((prev) => {
      if (prev.has(activeTab)) return prev;
      return new Set([...prev, activeTab]);
    });
  }, [activeTab]);

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg)]">
      <TopBar />
      <TabNavigation />

      <main className="flex-1">
        <div className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">
          {Object.entries(tabComponents).map(([id, Component]) => {
            if (!mountedTabs.has(id)) return null;
            return (
              <div key={id} style={{ display: activeTab === id ? "block" : "none" }}>
                <Component />
              </div>
            );
          })}
        </div>
      </main>

      {/* Classification Banner */}
      <footer className="border-t border-[var(--border-color)] bg-[var(--surface)] px-4 py-1.5 text-center">
        <p className="text-[9px] font-bold tracking-[3px] text-[var(--dim)] uppercase">
          Unclassified // For Demonstration Purposes Only
        </p>
      </footer>

      <HistoryPanel />
    </div>
  );
}
