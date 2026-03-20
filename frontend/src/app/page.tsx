"use client";

import { Component, type ReactNode } from "react";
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
const ChatTab = dynamic(() => import("@/components/tabs/ChatTab"), { ssr: false });
const SystemHealthTab = dynamic(() => import("@/components/tabs/SystemHealthTab"), { ssr: false });

const tabComponents: Record<string, React.ComponentType> = {
  scenario: ScenarioTab,
  visualizations: VisualizationsTab,
  arcticmap: ArcticMapTab,
  report: ReportTab,
  chat: ChatTab,
  health: SystemHealthTab,
};

// Error boundary to catch rendering crashes in tab components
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

  if (!ActiveComponent) {
    return (
      <div className="flex min-h-screen flex-col bg-[var(--bg)]">
        <div data-print-hide><TopBar /></div>
        <div data-print-hide><TabNavigation /></div>
        <main className="flex-1"><div className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">Tab not found</div></main>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-[var(--bg)]">
      <div data-print-hide><TopBar /></div>
      <div data-print-hide><TabNavigation /></div>

      <main className="flex-1">
        <div className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">
          <TabErrorBoundary tabKey={activeTab}>
            <ActiveComponent />
          </TabErrorBoundary>
        </div>
      </main>

      {/* Classification Banner */}
      <footer data-print-hide className="border-t border-[var(--border-color)] bg-[var(--surface)] px-4 py-1.5 text-center">
        <p className="text-[9px] font-bold tracking-[3px] text-[var(--dim)] uppercase">
          Unclassified // For Demonstration Purposes Only
        </p>
      </footer>

      <div data-print-hide><HistoryPanel /></div>
      <div data-print-hide><ComparisonDrawer /></div>
    </div>
  );
}
