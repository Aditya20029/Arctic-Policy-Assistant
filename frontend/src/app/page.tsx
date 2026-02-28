"use client";

import dynamic from "next/dynamic";
import { AnimatePresence, motion } from "framer-motion";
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
  const ActiveComponent = tabComponents[activeTab] || ScenarioTab;

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg)]">
      <TopBar />
      <TabNavigation />

      <main className="flex-1">
        <div className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">
          <AnimatePresence mode="wait">
            <motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              transition={{ duration: 0.2 }}
            >
              <ActiveComponent />
            </motion.div>
          </AnimatePresence>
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
