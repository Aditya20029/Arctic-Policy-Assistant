import { create } from "zustand";
import type { ScenarioResult, ParseResponse, ChatResponse } from "./api";
import { fetchHistoryDetail } from "./api";

export type TabId = "scenario" | "visualizations" | "arcticmap" | "report" | "technical" | "chat" | "health";

/** Summary-only history entry stored in localStorage (no full ScenarioResult). */
export interface HistoryEntry {
  id: string;
  timestamp: number;
  scenario_summary: string;
  countries: string[];
  risk_level: string;
  risk_score: number;
  violations_count: number;
  /** @deprecated Full data no longer stored in localStorage — kept only in-memory for current session entries. */
  data?: ScenarioResult;
}

interface AppState {
  activeTab: TabId;
  setActiveTab: (tab: TabId) => void;

  scenarioData: ScenarioResult | null;
  setScenarioData: (data: ScenarioResult | null) => void;

  pendingSession: ParseResponse | null;
  setPendingSession: (session: ParseResponse | null) => void;

  scenarioRunning: boolean;
  setScenarioRunning: (running: boolean) => void;

  vizBadge: number;
  setVizBadge: (n: number) => void;

  reportBadge: number;
  setReportBadge: (n: number) => void;

  mapBadge: number;
  setMapBadge: (n: number) => void;

  historyOpen: boolean;
  setHistoryOpen: (open: boolean) => void;

  history: HistoryEntry[];
  loadHistory: () => void;
  saveToHistory: (data: ScenarioResult) => void;
  deleteHistoryEntry: (id: string) => void;
  clearHistory: () => void;
  restoreHistoryEntry: (id: string) => void | Promise<void>;

  chatMessages: ChatMessage[];
  addChatMessage: (msg: ChatMessage) => void;
  clearChatMessages: () => void;

  lastChatResponse: ChatResponse | null;
  setLastChatResponse: (r: ChatResponse | null) => void;

  detailPanelOpen: boolean;
  setDetailPanelOpen: (open: boolean) => void;

  healthStatus: {
    ok: boolean;
    status?: "healthy" | "degraded" | "offline";
    indexed?: number;
    demoMode?: boolean;
  } | null;
  setHealthStatus: (
    s: {
      ok: boolean;
      status?: "healthy" | "degraded" | "offline";
      indexed?: number;
      demoMode?: boolean;
    } | null
  ) => void;

  // Comparison mode
  compareIds: [string, string] | null;
  setCompareIds: (ids: [string, string] | null) => void;
  compareData: [ScenarioResult | null, ScenarioResult | null];
  setCompareData: (data: [ScenarioResult | null, ScenarioResult | null]) => void;
  compareOpen: boolean;
  setCompareOpen: (open: boolean) => void;
}

export interface ChatMessage {
  id: string;
  role: "user" | "bot";
  html: string;
  text?: string;
  errorLabel?: string;
  meta?: { status?: string; latency?: number; model?: string };
  data?: ChatResponse;
}

const HISTORY_KEY = "arctic_history";

function getStoredHistory(): HistoryEntry[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(HISTORY_KEY) || "[]";
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item: unknown) => item && typeof item === 'object' && item !== null && 'id' in item && typeof (item as Record<string, unknown>).id === 'string');
  } catch {
    return [];
  }
}

function setStoredHistory(entries: HistoryEntry[]) {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(entries));
  } catch {
    // localStorage quota exceeded — trim oldest entries and retry
    const trimmed = entries.slice(0, Math.max(10, Math.floor(entries.length / 2)));
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(trimmed));
    } catch {
      // Still too large — clear entirely
      localStorage.removeItem(HISTORY_KEY);
    }
  }
}

export const useAppStore = create<AppState>((set, get) => ({
  activeTab: "scenario",
  setActiveTab: (tab) => set({ activeTab: tab }),

  scenarioData: null,
  setScenarioData: (data) => set({ scenarioData: data }),

  pendingSession: null,
  setPendingSession: (session) => set({ pendingSession: session }),

  scenarioRunning: false,
  setScenarioRunning: (running) => set({ scenarioRunning: running }),

  vizBadge: 0,
  setVizBadge: (n) => set({ vizBadge: n }),

  reportBadge: 0,
  setReportBadge: (n) => set({ reportBadge: n }),

  mapBadge: 0,
  setMapBadge: (n) => set({ mapBadge: n }),

  historyOpen: false,
  setHistoryOpen: (open) => set({ historyOpen: open }),

  history: [],
  loadHistory: () => set({ history: getStoredHistory() }),
  saveToHistory: (data) => {
    // Prefer backend run_id for stable cross-session identity
    const runId = data.run_manifest?.run_id || data.diagnostics?.request_id || "";
    const entry: HistoryEntry = {
      id: runId || `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
      timestamp: Date.now(),
      scenario_summary: data.scenario_summary || data.executive_summary?.substring(0, 120) || "Analysis",
      countries: data.diagnostics?.countries || [],
      risk_level: data.risk?.overall || "unknown",
      risk_score: data.risk?.overall_score || 0,
      violations_count: data.diagnostics?.violations_count || 0,
      data, // kept in-memory for current session
    };
    // In-memory list keeps full data for restore in current session
    const inMemory = [entry, ...get().history].slice(0, 50);
    // localStorage list strips full ScenarioResult to cap size (~1KB/entry vs ~500KB)
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
const forStorage = inMemory.map(({ data: _omitted, ...rest }) => rest);
    setStoredHistory(forStorage as HistoryEntry[]);
    set({ history: inMemory });
  },
  deleteHistoryEntry: (id) => {
    const entries = getStoredHistory().filter((e) => e.id !== id);
    setStoredHistory(entries);
    set({ history: entries });
  },
  clearHistory: () => {
    setStoredHistory([]);
    set({ history: [] });
  },
  restoreHistoryEntry: async (id) => {
    // First check in-memory history (has full data for current session entries)
    const inMemEntry = get().history.find((e) => e.id === id);
    if (inMemEntry?.data) {
      const data = inMemEntry.data;
      set({
        scenarioData: data,
        vizBadge: (data.assessments || []).length,
        reportBadge: (data.key_findings || []).length,
        activeTab: "report",
        historyOpen: false,
      });
      return;
    }
    // Fallback: fetch full data from server using run_id.
    // This only works if the backend history endpoint is reachable and stores
    // this run.  localStorage is the primary history source; the server fetch
    // is a best-effort recovery for cross-tab / post-reload restores.
    set({ historyOpen: false, scenarioRunning: true });
    try {
      const data = await fetchHistoryDetail(id);
      if (data) {
        // Rehydrate in-memory history with fetched data
        const history = get().history.map((e) =>
          e.id === id ? { ...e, data } : e,
        );
        set({
          scenarioData: data,
          vizBadge: (data.assessments || []).length,
          reportBadge: (data.key_findings || []).length,
          activeTab: "report",
          history,
          scenarioRunning: false,
        });
      } else {
        // Server doesn't have this entry — show stale metadata only
        const entry = get().history.find((e) => e.id === id);
        if (entry) {
          set({
            activeTab: "report",
            scenarioRunning: false,
            historyOpen: false,
          });
        } else {
          set({ scenarioRunning: false });
        }
      }
    } catch {
      set({ scenarioRunning: false });
    }
  },

  chatMessages: [],
  addChatMessage: (msg) =>
    set((s) => {
      const MAX_CHAT_MESSAGES = 200;
      const updated = [...s.chatMessages, msg];
      return { chatMessages: updated.length > MAX_CHAT_MESSAGES ? updated.slice(updated.length - MAX_CHAT_MESSAGES) : updated };
    }),
  clearChatMessages: () => set({ chatMessages: [] }),

  lastChatResponse: null,
  setLastChatResponse: (r) => set({ lastChatResponse: r }),

  detailPanelOpen: false,
  setDetailPanelOpen: (open) => set({ detailPanelOpen: open }),

  healthStatus: null,
  setHealthStatus: (s) => set({ healthStatus: s }),

  compareIds: null,
  setCompareIds: (ids) => set({ compareIds: ids }),
  compareData: [null, null],
  setCompareData: (data) => set({ compareData: data }),
  compareOpen: false,
  setCompareOpen: (open) => set({ compareOpen: open }),
}));
