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
        // Merge: backend is source of truth, BUT keep any local entries
        // that aren't in the backend response yet — those are runs the
        // user just completed in this session, and a slow backend fetch
        // returning after a fresh saveToHistory used to silently delete
        // the new entry on overwrite.
        const current = get().history;
        const currentById = new Map(current.map((e) => [e.id, e]));
        const backendIds = new Set(mapped.map((e) => e.id));
        const fromBackend = mapped.map((e) => {
          const existing = currentById.get(e.id);
          return existing?.data ? { ...e, data: existing.data } : e;
        });
        const localOnly = current.filter((e) => !backendIds.has(e.id));
        // Sort by timestamp desc so freshly-saved local entries land at top
        const merged = [...fromBackend, ...localOnly].sort(
          (a, b) => (b.timestamp || 0) - (a.timestamp || 0),
        );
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
    const MAX_CACHED_FULL = 15; // keep last N full results in localStorage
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

    // Quota-aware persistence helper. localStorage caps at ~5-10 MB and
    // ScenarioResult payloads can run hundreds of KB each — silent quota
    // failures used to lose history entries with no diagnostic. Now: on
    // QuotaExceededError, drop the oldest per-entry caches and retry once.
    const isQuotaErr = (e: unknown): boolean => {
      if (!(e instanceof Error)) return false;
      // Different browsers spell this differently; the legacy code is 22
      const name = e.name;
      return name === "QuotaExceededError" || name === "NS_ERROR_DOM_QUOTA_REACHED";
    };
    const dropOldestCached = (keepIds: Set<string>): number => {
      const candidates: string[] = [];
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (key?.startsWith("arctic_run_") && !keepIds.has(key.slice(11))) {
          candidates.push(key);
        }
      }
      candidates.forEach((k) => localStorage.removeItem(k));
      return candidates.length;
    };
    const trySetItem = (key: string, value: string, keepIds: Set<string>) => {
      try {
        localStorage.setItem(key, value);
      } catch (e) {
        if (!isQuotaErr(e)) {
          console.warn(`localStorage write failed for ${key}:`, e);
          return;
        }
        const evicted = dropOldestCached(keepIds);
        try {
          localStorage.setItem(key, value);
        } catch (e2) {
          console.warn(
            `localStorage quota still exceeded after evicting ${evicted} entry(ies); ` +
              `dropping ${key} from persistence.`,
            e2,
          );
        }
      }
    };

    const idsToKeep = new Set(updated.slice(0, MAX_CACHED_FULL).map((e) => e.id));
    // Always include the new entry's id in the keep-set for both writes
    idsToKeep.add(entry.id);

    const stripped = updated.map(({ data: _d, ...rest }) => rest);
    trySetItem("arctic_history", JSON.stringify(stripped), idsToKeep);
    trySetItem(`arctic_run_${entry.id}`, JSON.stringify(data), idsToKeep);

    // Prune old per-entry keys beyond MAX_CACHED_FULL (steady-state cleanup,
    // separate from the quota-driven eviction above)
    try {
      dropOldestCached(idsToKeep);
    } catch (e) {
      console.warn("history cleanup failed:", e);
    }
  },

  deleteHistoryEntry: (id) => {
    set({ history: get().history.filter((e) => e.id !== id) });
    // Sync localStorage
    try {
      const stripped = get().history.map(({ data: _d, ...rest }) => rest);
      localStorage.setItem("arctic_history", JSON.stringify(stripped));
    } catch { /* ignore */ }
    // Remove per-entry cache
    try { localStorage.removeItem(`arctic_run_${id}`); } catch { /* ignore */ }
    // Fire-and-forget backend delete
    apiDeleteHistory(id).catch((err) => {
      console.warn("History deletion did not sync to backend:", err);
    });
  },

  clearHistory: () => {
    set({ history: [] });
    try {
      localStorage.removeItem("arctic_history");
      // Remove all per-entry caches
      const toRemove: string[] = [];
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (key?.startsWith("arctic_run_")) toRemove.push(key);
      }
      toRemove.forEach((k) => localStorage.removeItem(k));
    } catch { /* ignore */ }
    // Fire-and-forget backend clear
    clearServerHistory().catch((err) => {
      console.warn("History clear did not sync to backend:", err);
    });
  },
  restoreHistoryEntry: async (id) => {
    const applyData = (data: ScenarioResult) => {
      // Rehydrate in-memory history with loaded data
      const history = get().history.map((e) =>
        e.id === id ? { ...e, data } : e,
      );
      set({
        scenarioData: data,
        vizBadge: (data.assessments || []).length,
        reportBadge: (data.key_findings || []).length,
        activeTab: "visualizations",
        historyOpen: false,
        scenarioRunning: false,
        history,
      });
    };

    // 1) Check in-memory history (has full data for current session entries)
    const inMemEntry = get().history.find((e) => e.id === id);
    if (inMemEntry?.data) {
      applyData(inMemEntry.data);
      return;
    }

    // 2) Check per-entry localStorage cache
    try {
      const cached = localStorage.getItem(`arctic_run_${id}`);
      if (cached) {
        const data = JSON.parse(cached) as ScenarioResult;
        applyData(data);
        return;
      }
    } catch { /* corrupt cache — fall through */ }

    // 3) Fallback: fetch full data from server using run_id
    set({ historyOpen: false, scenarioRunning: true });
    try {
      const data = await fetchHistoryDetail(id);
      if (data) {
        // Cache for next time
        try { localStorage.setItem(`arctic_run_${id}`, JSON.stringify(data)); } catch { /* ignore */ }
        applyData(data);
      } else {
        set({ scenarioRunning: false });
        alert("Could not load this analysis. The data may no longer be available on the server.");
      }
    } catch {
      set({ scenarioRunning: false });
      alert("Failed to load analysis from server. Please ensure the backend is running.");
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
