import { create } from "zustand";
import type { ScenarioResult, ParseResponse, ChatResponse } from "./api";

export type TabId = "scenario" | "visualizations" | "arcticmap" | "report" | "chat";

interface HistoryEntry {
  id: string;
  timestamp: number;
  scenario_summary: string;
  countries: string[];
  risk_level: string;
  risk_score: number;
  violations_count: number;
  data: ScenarioResult;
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
  restoreHistoryEntry: (id: string) => void;

  chatMessages: ChatMessage[];
  addChatMessage: (msg: ChatMessage) => void;
  clearChatMessages: () => void;

  lastChatResponse: ChatResponse | null;
  setLastChatResponse: (r: ChatResponse | null) => void;

  detailPanelOpen: boolean;
  setDetailPanelOpen: (open: boolean) => void;

  healthStatus: { ok: boolean; indexed?: number } | null;
  setHealthStatus: (s: { ok: boolean; indexed?: number } | null) => void;
}

export interface ChatMessage {
  id: string;
  role: "user" | "bot";
  html: string;
  meta?: { status?: string; latency?: number; model?: string };
  data?: ChatResponse;
}

const HISTORY_KEY = "arctic_history";

function getStoredHistory(): HistoryEntry[] {
  if (typeof window === "undefined") return [];
  try {
    return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
  } catch {
    return [];
  }
}

function setStoredHistory(entries: HistoryEntry[]) {
  if (typeof window === "undefined") return;
  localStorage.setItem(HISTORY_KEY, JSON.stringify(entries));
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
    const entry: HistoryEntry = {
      id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
      timestamp: Date.now(),
      scenario_summary: data.scenario_summary || data.executive_summary?.substring(0, 120) || "Analysis",
      countries: data.diagnostics?.countries || [],
      risk_level: data.risk?.overall || "unknown",
      risk_score: data.risk?.overall_score || 0,
      violations_count: data.diagnostics?.violations_count || 0,
      data,
    };
    const entries = [entry, ...getStoredHistory()].slice(0, 50);
    setStoredHistory(entries);
    set({ history: entries });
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
  restoreHistoryEntry: (id) => {
    const entry = getStoredHistory().find((e) => e.id === id);
    if (!entry) return;
    const data = entry.data;
    set({
      scenarioData: data,
      vizBadge: (data.assessments || []).length,
      reportBadge: (data.key_findings || []).length,
      activeTab: "report",
      historyOpen: false,
    });
  },

  chatMessages: [],
  addChatMessage: (msg) => set((s) => ({ chatMessages: [...s.chatMessages, msg] })),
  clearChatMessages: () => set({ chatMessages: [] }),

  lastChatResponse: null,
  setLastChatResponse: (r) => set({ lastChatResponse: r }),

  detailPanelOpen: false,
  setDetailPanelOpen: (open) => set({ detailPanelOpen: open }),

  healthStatus: null,
  setHealthStatus: (s) => set({ healthStatus: s }),
}));
