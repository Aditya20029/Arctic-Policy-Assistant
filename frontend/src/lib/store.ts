import { create } from "zustand";
import type { ScenarioResult, ParseResponse, ChatResponse } from "./api";
import { fetchHistoryDetail } from "./api";
import {
  fetchHistory,
  deleteHistoryEntry as apiDeleteHistory,
  clearServerHistory,
} from "./api/history";
import type { HistoryListEntry } from "./api/history";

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
  /** Full data kept in-memory for current session entries only. */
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

  loadHistory: () => {
    // Synchronously load from localStorage first (keeps tests + offline working)
    try {
      const raw = localStorage.getItem("arctic_history");
      if (raw) {
        const parsed: HistoryEntry[] = JSON.parse(raw);
        set({ history: parsed });
      }
    } catch { /* ignore corrupt localStorage */ }

    // Then async-fetch from backend and merge (fire-and-forget)
    fetchHistory(50, 0)
      .then((entries: HistoryListEntry[]) => {
        if (!entries || entries.length === 0) return;
        const mapped: HistoryEntry[] = entries.map((e) => ({
          id: e.run_id,
          timestamp: new Date(e.created_at).getTime(),
          scenario_summary: e.scenario_summary,
          countries: e.countries,
          risk_level: e.risk_level,
          risk_score: e.risk_score,
          violations_count: e.violations,
        }));
        // Merge: backend is source of truth; keep in-memory `data` for current-session entries
        const current = get().history;
        const currentById = new Map(current.map((e) => [e.id, e]));
        const merged = mapped.map((e) => {
          const existing = currentById.get(e.id);
          return existing?.data ? { ...e, data: existing.data } : e;
        });
        set({ history: merged });
        // Sync localStorage
        try {
          const stripped = merged.map(({ data: _d, ...rest }) => rest);
          localStorage.setItem("arctic_history", JSON.stringify(stripped));
        } catch { /* quota exceeded — non-fatal */ }
      })
      .catch(() => { /* backend unavailable — localStorage state is fine */ });
  },

  saveToHistory: (data) => {
    const MAX_HISTORY = 50;
    const entry: HistoryEntry = {
      id: data.run_manifest?.run_id ?? crypto.randomUUID().replace(/-/g, "").slice(0, 16),
      timestamp: Date.now(),
      scenario_summary: data.scenario_summary || "",
      countries: data.diagnostics?.countries || [],
      risk_level: data.risk?.overall || "unknown",
      risk_score: data.risk?.overall_score || 0,
      violations_count: data.diagnostics?.violations_count || 0,
      data,
    };
    const updated = [entry, ...get().history].slice(0, MAX_HISTORY);
    set({ history: updated });
    // Persist to localStorage (strip full data to cap size)
    try {
      const stripped = updated.map(({ data: _d, ...rest }) => rest);
      localStorage.setItem("arctic_history", JSON.stringify(stripped));
    } catch { /* quota exceeded — non-fatal */ }
  },

  deleteHistoryEntry: (id) => {
    set({ history: get().history.filter((e) => e.id !== id) });
    // Sync localStorage
    try {
      const stripped = get().history.map(({ data: _d, ...rest }) => rest);
      localStorage.setItem("arctic_history", JSON.stringify(stripped));
    } catch { /* ignore */ }
    // Fire-and-forget backend delete
    apiDeleteHistory(id).catch(() => {});
  },

  clearHistory: () => {
    set({ history: [] });
    try { localStorage.removeItem("arctic_history"); } catch { /* ignore */ }
    // Fire-and-forget backend clear
    clearServerHistory().catch(() => {});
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
