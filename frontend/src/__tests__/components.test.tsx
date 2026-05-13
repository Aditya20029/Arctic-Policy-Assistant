import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import React from "react";

// ── Mocks ──

vi.mock("framer-motion", async () => await import("./__mocks__/framer-motion"));

vi.mock("next-themes", () => ({ useTheme: () => ({ theme: "dark", setTheme: vi.fn() }) }));

// Mock each lucide icon — factory must be self-contained (hoisted)
vi.mock("lucide-react", async () => {
  const React = await import("react");
  const I = (p: Record<string, unknown>) => React.createElement("svg", p);
  return {
    Crosshair: I, BarChart3: I, Globe2: I, FileText: I, MessageSquare: I,
    Activity: I, Settings2: I, ChevronDown: I, ShieldCheck: I, ShieldAlert: I,
    ShieldQuestion: I, History: I, Moon: I, Sun: I, Shield: I, X: I,
    Trash2: I, Check: I, Send: I, RotateCcw: I, ChevronRight: I, ChevronUp: I,
    AlertTriangle: I, Info: I, ExternalLink: I, Copy: I, Download: I,
    Loader2: I, Search: I, Filter: I, RefreshCw: I, Zap: I, Database: I,
    Cpu: I, Clock: I, ArrowUpRight: I, ArrowDownRight: I, Minus: I,
    Eye: I, EyeOff: I, Plus: I, Tag: I, BookOpen: I, Scale: I, Gavel: I,
    MapPin: I, Anchor: I, Maximize2: I, Minimize2: I, Layers: I,
  };
});

const mockState: Record<string, unknown> = {
  activeTab: "scenario", setActiveTab: vi.fn(),
  vizBadge: 0, reportBadge: 0, mapBadge: 0,
  scenarioData: null, setScenarioData: vi.fn(),
  scenarioRunning: false, historyOpen: false, setHistoryOpen: vi.fn(),
  history: [], compareOpen: false, setCompareOpen: vi.fn(), healthStatus: null,
};

vi.mock("@/lib/store", () => ({
  useAppStore: (sel: unknown) => (typeof sel === "function" ? (sel as (s: Record<string, unknown>) => unknown)(mockState) : mockState),
  default: { getState: () => mockState },
}));
vi.mock("zustand/react/shallow", () => ({ useShallow: (fn: unknown) => fn }));

import TabNavigation from "@/components/TabNavigation";
import TrustBanner from "@/components/report/TrustBanner";
import ReportCard from "@/components/report/ReportCard";
import { useFocusTrap } from "@/lib/useFocusTrap";
import type { TrustSummary } from "@/lib/api";

beforeEach(() => { vi.clearAllMocks(); mockState.activeTab = "scenario"; });

describe("TabNavigation", () => {
  it("renders 7 tabs with proper ARIA", () => {
    render(<TabNavigation />);
    expect(screen.getAllByRole("tab")).toHaveLength(7);
    expect(screen.getByRole("tablist")).toBeInTheDocument();
    expect(screen.getByRole("navigation")).toHaveAttribute("aria-label", "Main navigation");
  });

  it("marks active tab selected", () => {
    mockState.activeTab = "report";
    render(<TabNavigation />);
    const active = screen.getAllByRole("tab").find(t => t.textContent?.includes("Legal Brief"));
    expect(active).toHaveAttribute("aria-selected", "true");
  });

  it("active tab has tabIndex 0", () => {
    mockState.activeTab = "chat";
    render(<TabNavigation />);
    const tabs = screen.getAllByRole("tab");
    tabs.forEach(t => {
      const expected = t.textContent?.includes("Legal Research") ? "0" : "-1";
      expect(t).toHaveAttribute("tabIndex", expected);
    });
  });

  it("arrow key navigates", () => {
    render(<TabNavigation />);
    fireEvent.keyDown(screen.getByRole("tablist"), { key: "ArrowRight" });
    expect(mockState.setActiveTab).toHaveBeenCalledWith("visualizations");
  });

  it("exactly one tab selected at a time", () => {
    render(<TabNavigation />);
    const selected = screen.getAllByRole("tab").filter(t => t.getAttribute("aria-selected") === "true");
    expect(selected).toHaveLength(1);
  });
});

describe("TrustBanner", () => {
  const trust = {
    level: "Strong", authority_pct: 0.6,
    corroboration: { High: 3, Medium: 2, Low: 1 },
    freshness: { Fresh: 4, Aging: 1, Stale: 0 }, coverage_pct: 0.7,
  };

  it("renders nothing when undefined", () => {
    const { container } = render(<TrustBanner trust={undefined} idx={0} />);
    expect(container.firstChild).toBeNull();
  });

  it("shows trust level", () => {
    render(<TrustBanner trust={trust as unknown as TrustSummary} idx={0} />);
    expect(screen.getByText("Trust Level: Strong")).toBeInTheDocument();
  });

  it("expands on click", () => {
    render(<TrustBanner trust={trust as unknown as TrustSummary} idx={0} />);
    expect(screen.queryByText("Authority")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Trust Level: Strong").closest("div")!);
    expect(screen.getByText("Authority")).toBeInTheDocument();
  });
});

describe("ReportCard", () => {
  it("renders title and children", () => {
    render(<ReportCard title="SECTION" idx={0} citeTitleMap={{}}><p>Content</p></ReportCard>);
    expect(screen.getByText("SECTION")).toBeInTheDocument();
    expect(screen.getByText("Content")).toBeInTheDocument();
  });
});

describe("useFocusTrap", () => {
  function Trap({ active }: { active: boolean }) {
    const ref = useFocusTrap(active);
    return (<div ref={ref as React.Ref<HTMLDivElement>}><button>First</button><button>Last</button></div>);
  }

  it("focuses first element when active", () => {
    render(<Trap active={true} />);
    expect(document.activeElement?.textContent).toBe("First");
  });

  it("does not focus when inactive", () => {
    render(<Trap active={false} />);
    expect(document.activeElement?.textContent).not.toBe("First");
  });
});
