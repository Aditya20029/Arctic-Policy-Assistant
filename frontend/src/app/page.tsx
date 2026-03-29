"use client";

import { Component, type ReactNode, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import dynamic from "next/dynamic";
import TopBar from "@/components/TopBar";
import TabNavigation from "@/components/TabNavigation";
import HistoryPanel from "@/components/HistoryPanel";
import ComparisonDrawer from "@/components/ComparisonDrawer";
import { useAppStore } from "@/lib/store";

const ScenarioTab = dynamic(() => import("@/components/tabs/ScenarioTab"), { ssr: false });
const VisualizationsTab = dynamic(() => import("@/components/tabs/VisualizationsTab"), { ssr: false });
const ArcticMapTab = dynamic(() => import("@/components/tabs/ArcticMapTab"), { ssr: false });
const ReportTab = dynamic(() => import("@/components/tabs/ReportTab"), { ssr: false });
const TechnicalDetailsTab = dynamic(() => import("@/components/tabs/TechnicalDetailsTab"), { ssr: false });
const ChatTab = dynamic(() => import("@/components/tabs/ChatTab"), { ssr: false });
const SystemHealthTab = dynamic(() => import("@/components/tabs/SystemHealthTab"), { ssr: false });

const tabComponents: Record<string, React.ComponentType> = {
  scenario: ScenarioTab,
  visualizations: VisualizationsTab,
  arcticmap: ArcticMapTab,
  report: ReportTab,
  technical: TechnicalDetailsTab,
  chat: ChatTab,
  health: SystemHealthTab,
};

class TabErrorBoundary extends Component<
  { children: ReactNode; tabKey: string },
  { hasError: boolean; error: Error | null }
> {
  constructor(props: { children: ReactNode; tabKey: string }) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidUpdate(prevProps: { tabKey: string }) {
    if (prevProps.tabKey !== this.props.tabKey && this.state.hasError) {
      this.setState({ hasError: false, error: null });
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex flex-col items-center justify-center py-20 text-center">
          <div className="mb-4 text-4xl">&#9888;</div>
          <h2 className="mb-2 text-lg font-bold text-[var(--text)]">Something went wrong</h2>
          <p className="mb-4 max-w-md text-sm text-[var(--muted)]">
            {this.state.error?.message || "An unexpected error occurred in this tab."}
          </p>
          <button
            onClick={() => this.setState({ hasError: false, error: null })}
            className="rounded-lg bg-[var(--accent)] px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90"
          >
            Try Again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function Home() {
  const { activeTab } = useAppStore();
  const ActiveComponent = tabComponents[activeTab];

  useEffect(() => {
    const tabNames: Record<string, string> = {
      scenario: "Scenario Analysis",
      visualizations: "Visualizations",
      arcticmap: "Arctic Map",
      report: "Report",
      technical: "Technical Details",
      chat: "Chat",
      health: "System Health",
    };
    document.title = `${tabNames[activeTab] || "Home"} — Arctic Policy Intelligence Engine`;
  }, [activeTab]);

  if (!ActiveComponent) {
    return (
      <div className="flex min-h-screen flex-col">
        <div data-print-hide><TopBar /></div>
        <div data-print-hide><TabNavigation /></div>
        <main className="flex-1"><div className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">Tab not found</div></main>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col">
      {/* Mobile viewport notice — desktop recommended for full functionality */}
      <div className="block sm:hidden bg-[var(--accent)]/10 border-b border-[var(--accent)]/30 px-4 py-2 text-center text-xs text-[var(--accent)]" role="alert">
        Desktop recommended for full analysis capabilities
      </div>
      <div data-print-hide><TopBar /></div>
      <div data-print-hide><TabNavigation /></div>

      <main className="flex-1">
        <div className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">
          <AnimatePresence mode="wait">
            <motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 12, filter: "blur(4px)" }}
              animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
              exit={{ opacity: 0, y: -8, filter: "blur(4px)" }}
              transition={{ duration: 0.25, ease: [0.4, 0, 0.2, 1] }}
            >
              <TabErrorBoundary tabKey={activeTab}>
                <ActiveComponent />
              </TabErrorBoundary>
            </motion.div>
          </AnimatePresence>
        </div>
      </main>

      {/* Classification Banner */}
      <footer data-print-hide className="border-t border-[var(--border-color)] bg-[var(--bg)]/60 backdrop-blur-xl px-4 py-1.5 text-center">
        <p className="text-[9px] font-bold tracking-[3px] text-[var(--dim)] uppercase">
          Unclassified // For Demonstration Purposes Only
        </p>
      </footer>

      <div data-print-hide><HistoryPanel /></div>
      <div data-print-hide><ComparisonDrawer /></div>
    </div>
  );
}
