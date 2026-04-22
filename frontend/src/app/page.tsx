"use client";

import { Component, type ReactNode, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import dynamic from "next/dynamic";
import TopBar from "@/components/TopBar";
import TabNavigation from "@/components/TabNavigation";
import HistoryPanel from "@/components/HistoryPanel";
import ComparisonDrawer from "@/components/ComparisonDrawer";
import { useAppStore } from "@/lib/store";
import TabGuide from "@/components/TabGuide";
import {
  scenarioGuide,
  visualizationsGuide,
  arcticMapGuide,
  reportGuide,
  technicalGuide,
  chatGuide,
  systemHealthGuide,
} from "@/lib/guideData";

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
    document.title = `${tabNames[activeTab] || "Home"} — Arctic Policy Assistant`;
  }, [activeTab]);

  return (
    <div className="flex min-h-screen flex-col">
      {/* Mobile viewport notice — desktop recommended for full functionality */}
      <div className="block sm:hidden bg-[var(--accent)]/10 border-b border-[var(--accent)]/30 px-4 py-2 text-center text-xs text-[var(--accent)]" role="alert">
        Desktop recommended for full analysis capabilities
      </div>
      <div data-print-hide><TopBar /></div>
      <div data-print-hide><TabNavigation /></div>

      <main className="flex-1">
        <div className="mx-auto max-w-[1600px] px-4 py-6 md:px-8">
          <AnimatePresence mode="wait">
            {Object.entries(tabComponents).map(([id, TabComp]) => {
              if (activeTab !== id) return null;
              return (
                <motion.div
                  key={id}
                  initial={{ opacity: 0, y: 20, filter: "blur(8px)", scale: 0.98 }}
                  animate={{ opacity: 1, y: 0, filter: "blur(0px)", scale: 1 }}
                  exit={{ opacity: 0, y: -12, filter: "blur(4px)", scale: 0.99 }}
                  transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
                >
                  <TabErrorBoundary tabKey={id}>
                    <TabComp />
                  </TabErrorBoundary>
                </motion.div>
              );
            })}
          </AnimatePresence>
        </div>
      </main>

      {/* Classification Banner */}
      <footer data-print-hide className="border-t border-[var(--border-color)] bg-[var(--bg)]/80 backdrop-blur-xl px-4 py-1.5 text-center">
        <p className="text-[11px] font-bold tracking-[3px] text-[var(--dim)] uppercase">
          Unclassified // For Demonstration Purposes Only
        </p>
      </footer>

      {/* Per-tab floating guide */}
      {activeTab === "scenario" && (
        <TabGuide
          storageKey="scenario"
          title="Scenario Analysis Guide"
          subtitle="How to use the scenario pipeline"
          intro={<>Describe an international scenario in plain English. The system parses actors, actions, and locations, then runs a 7-stage legal analysis pipeline. Expand any section below for details.</>}
          sections={scenarioGuide}
          defaultExpanded="scenario-input"
          footerTip={<><b>Tip:</b> After analysis completes, switch to the Visualizations, Map, or Legal Brief tabs to explore the results in depth.</>}
        />
      )}
      {activeTab === "visualizations" && (
        <TabGuide
          storageKey="visualizations"
          title="Visualization Guide"
          subtitle="What does each section mean?"
          intro={<>This page shows <b>15+ visualizations</b> plus a summary strip. Every chart is computed deterministically from the legal assessments — hover any item for raw values.</>}
          sections={visualizationsGuide}
          defaultExpanded="decision"
          footerTip={<><b>Tip:</b> The raw numbers, citations and rule definitions live in the <i>Technical Details</i> tab. The <i>Legal Brief</i> tab is the same analysis written as a JAG-style memo.</>}
        />
      )}
      {activeTab === "arcticmap" && (
        <TabGuide
          storageKey="arcticmap"
          title="Arctic Map Guide"
          subtitle="Navigate the geopolitical map"
          intro={<>An interactive Arctic map plotting every country, action, and conflict from your scenario. Use the side panel tabs and filters to explore.</>}
          sections={arcticMapGuide}
          defaultExpanded="map-view"
          footerTip={<><b>Tip:</b> Click a country marker on the map to highlight it in the side panel. Use domain filter chips to declutter the view.</>}
        />
      )}
      {activeTab === "report" && (
        <TabGuide
          storageKey="report"
          title="Legal Brief Guide"
          subtitle="Reading the JAG decision support brief"
          intro={<>A structured legal brief in JAG memo format. Sections include the Bottom Line, Legal Analysis, Key Findings, Recommended Actions, and full source citations.</>}
          sections={reportGuide}
          defaultExpanded="report-bluf"
          footerTip={<><b>Tip:</b> Use the section jump links in the purple banner to navigate quickly. Download as DOCX for offline distribution.</>}
        />
      )}
      {activeTab === "technical" && (
        <TabGuide
          storageKey="technical"
          title="Technical Details Guide"
          subtitle="Deep-dive into the analysis internals"
          intro={<>This tab exposes the raw assessment data, evidence chains, quality metrics, and diagnostics behind the legal brief. Expand any section group to explore.</>}
          sections={technicalGuide}
          defaultExpanded="tech-trust-banner"
          footerTip={<><b>Tip:</b> Use the filter bar to narrow assessments by country, verdict, or confidence threshold. The Evidence Chain panel traces every claim to its source.</>}
        />
      )}
      {activeTab === "chat" && (
        <TabGuide
          storageKey="chat"
          title="Chat Guide"
          subtitle="How to use the legal research assistant"
          intro={<>Ask any question about Arctic international law, treaties, or policy. The AI searches the legal corpus and (optionally) the web to produce cited answers.</>}
          sections={chatGuide}
          defaultExpanded="chat-input"
          footerTip={<><b>Tip:</b> Toggle Web Search off for faster, corpus-only answers. Open the Detail Panel for full source diagnostics on the last response.</>}
        />
      )}
      {activeTab === "health" && (
        <TabGuide
          storageKey="health"
          title="System Health Guide"
          subtitle="Monitoring the platform"
          intro={<>This dashboard shows the operational status of all backend services, the legal corpus composition, and user feedback analytics. Hit Refresh All to update.</>}
          sections={systemHealthGuide}
          defaultExpanded="health-uptime"
          footerTip={<><b>Tip:</b> If any service shows Offline, check your API keys and backend server. The Treaty Browser lets you explore the full corpus interactively.</>}
        />
      )}
      <div data-print-hide><HistoryPanel /></div>
      <div data-print-hide><ComparisonDrawer /></div>
    </div>
  );
}
