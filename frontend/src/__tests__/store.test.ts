import { describe, it, expect, beforeEach, vi } from "vitest";
import { useAppStore } from "@/lib/store";
import type { ScenarioResult } from "@/lib/api";

// Mock localStorage
const localStore: Record<string, string> = {};
const localStorageMock = {
  getItem: vi.fn((key: string) => localStore[key] ?? null),
  setItem: vi.fn((key: string, value: string) => { localStore[key] = value; }),
  removeItem: vi.fn((key: string) => { delete localStore[key]; }),
  clear: vi.fn(() => { Object.keys(localStore).forEach((k) => delete localStore[k]); }),
  length: 0,
  key: vi.fn(() => null),
};
Object.defineProperty(globalThis, "localStorage", { value: localStorageMock, writable: true });

function makeResult(overrides: Partial<ScenarioResult> = {}): ScenarioResult {
  return {
    status: "complete",
    bluf: "Test BLUF",
    executive_summary: "Test summary",
    scenario_summary: "Test scenario",
    key_findings: ["Finding 1"],
    assessments: [],
    risk: { overall: "medium", overall_score: 0.5, dimensions: [] },
    diagnostics: {
      countries: ["Norway"],
      violations_count: 0,
      conflicts_count: 0,
      assessments_total: 1,
      assessments_relevant: 1,
      total_ms: 1000,
    },
    citations: [],
    ...overrides,
  };
}

describe("AppStore", () => {
  beforeEach(() => {
    localStorageMock.clear();
    // Reset zustand store
    useAppStore.setState({
      activeTab: "scenario",
      scenarioData: null,
      pendingSession: null,
      scenarioRunning: false,
      history: [],
      historyOpen: false,
      chatMessages: [],
      lastChatResponse: null,
      detailPanelOpen: false,
      healthStatus: null,
      vizBadge: 0,
      reportBadge: 0,
      mapBadge: 0,
    });
  });

  describe("Tab Management", () => {
    it("defaults to scenario tab", () => {
      expect(useAppStore.getState().activeTab).toBe("scenario");
    });

    it("switches tabs", () => {
      useAppStore.getState().setActiveTab("report");
      expect(useAppStore.getState().activeTab).toBe("report");
    });
  });

  describe("Scenario Data", () => {
    it("sets scenario data", () => {
      const result = makeResult();
      useAppStore.getState().setScenarioData(result);
      expect(useAppStore.getState().scenarioData?.bluf).toBe("Test BLUF");
    });

    it("clears scenario data", () => {
      useAppStore.getState().setScenarioData(makeResult());
      useAppStore.getState().setScenarioData(null);
      expect(useAppStore.getState().scenarioData).toBeNull();
    });
  });

  describe("History", () => {
    it("saves to history", () => {
      useAppStore.getState().saveToHistory(makeResult());
      expect(useAppStore.getState().history).toHaveLength(1);
      expect(useAppStore.getState().history[0].scenario_summary).toBe("Test scenario");
    });

    it("saves multiple entries in order (newest first)", () => {
      useAppStore.getState().saveToHistory(makeResult({ scenario_summary: "First" }));
      useAppStore.getState().saveToHistory(makeResult({ scenario_summary: "Second" }));
      const history = useAppStore.getState().history;
      expect(history).toHaveLength(2);
      expect(history[0].scenario_summary).toBe("Second");
      expect(history[1].scenario_summary).toBe("First");
    });

    it("strips full data from localStorage to cap size", () => {
      useAppStore.getState().saveToHistory(makeResult());
      const stored = JSON.parse(localStore["arctic_history"] || "[]");
      expect(stored).toHaveLength(1);
      // localStorage entries should NOT have `data` field
      expect(stored[0].data).toBeUndefined();
      expect(stored[0].scenario_summary).toBe("Test scenario");
    });

    it("keeps full data in-memory for current session", () => {
      useAppStore.getState().saveToHistory(makeResult());
      const entry = useAppStore.getState().history[0];
      // In-memory entries DO have `data` field
      expect(entry.data).toBeDefined();
      expect(entry.data?.bluf).toBe("Test BLUF");
    });

    it("loads history from localStorage", () => {
      // Pre-populate localStorage with summary-only entry
      localStore["arctic_history"] = JSON.stringify([{
        id: "test-1",
        timestamp: 1709500000000,
        scenario_summary: "Stored scenario",
        countries: ["Norway"],
        risk_level: "high",
        risk_score: 0.8,
        violations_count: 2,
      }]);
      useAppStore.getState().loadHistory();
      expect(useAppStore.getState().history).toHaveLength(1);
      expect(useAppStore.getState().history[0].scenario_summary).toBe("Stored scenario");
    });

    it("deletes history entry", () => {
      useAppStore.getState().saveToHistory(makeResult());
      const id = useAppStore.getState().history[0].id;
      useAppStore.getState().deleteHistoryEntry(id);
      expect(useAppStore.getState().history).toHaveLength(0);
    });

    it("clears all history", () => {
      useAppStore.getState().saveToHistory(makeResult({ scenario_summary: "A" }));
      useAppStore.getState().saveToHistory(makeResult({ scenario_summary: "B" }));
      useAppStore.getState().clearHistory();
      expect(useAppStore.getState().history).toHaveLength(0);
    });

    it("restores in-memory entry", () => {
      const result = makeResult();
      useAppStore.getState().saveToHistory(result);
      const id = useAppStore.getState().history[0].id;
      useAppStore.getState().restoreHistoryEntry(id);
      expect(useAppStore.getState().scenarioData?.bluf).toBe("Test BLUF");
      expect(useAppStore.getState().activeTab).toBe("report");
    });

    it("caps history at 50 entries", () => {
      for (let i = 0; i < 55; i++) {
        useAppStore.getState().saveToHistory(makeResult({ scenario_summary: `Scenario ${i}` }));
      }
      expect(useAppStore.getState().history.length).toBeLessThanOrEqual(50);
    });
  });

  describe("Chat Messages", () => {
    it("adds chat message", () => {
      useAppStore.getState().addChatMessage({
        id: "msg-1",
        role: "user",
        html: "Hello",
        text: "Hello",
      });
      expect(useAppStore.getState().chatMessages).toHaveLength(1);
    });

    it("clears chat messages", () => {
      useAppStore.getState().addChatMessage({ id: "msg-1", role: "user", html: "Hello" });
      useAppStore.getState().clearChatMessages();
      expect(useAppStore.getState().chatMessages).toHaveLength(0);
    });
  });

  describe("Badges", () => {
    it("sets viz badge", () => {
      useAppStore.getState().setVizBadge(5);
      expect(useAppStore.getState().vizBadge).toBe(5);
    });

    it("sets report badge", () => {
      useAppStore.getState().setReportBadge(3);
      expect(useAppStore.getState().reportBadge).toBe(3);
    });
  });
});
