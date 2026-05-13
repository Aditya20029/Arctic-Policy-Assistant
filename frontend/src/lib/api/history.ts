import { API_BASE, safeJson, getHeaders } from "./base";
import type { ScenarioResult } from "./scenario";

export interface HistoryListEntry {
  run_id: string;
  endpoint: string;
  scenario_summary: string;
  countries: string[];
  risk_level: string;
  risk_score: number;
  violations: number;
  assessments: number;
  conflicts: number;
  total_ms: number;
  cost_usd: number;
  persona: string;
  created_at: string;
}

export async function fetchHistory(limit = 50, offset = 0): Promise<HistoryListEntry[]> {
  try {
    const r = await fetch(`${API_BASE}/history?limit=${limit}&offset=${offset}`, {
      headers: getHeaders(),
    });
    const { data, jsonOk } = await safeJson(r);
    if (!r.ok || !jsonOk) return [];
    return data.entries || [];
  } catch {
    return [];
  }
}

export async function fetchHistoryDetail(runId: string): Promise<ScenarioResult> {
  const r = await fetch(`${API_BASE}/history/${encodeURIComponent(runId)}`, {
    headers: getHeaders(),
  });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(data?.detail ?? `HTTP ${r.status}`);
  return data;
}

export async function deleteHistoryEntry(runId: string): Promise<boolean> {
  try {
    const r = await fetch(`${API_BASE}/history/${encodeURIComponent(runId)}`, {
      method: "DELETE",
      headers: getHeaders(),
    });
    return r.ok;
  } catch {
    return false;
  }
}

export async function clearServerHistory(): Promise<boolean> {
  try {
    const r = await fetch(`${API_BASE}/history`, {
      method: "DELETE",
      headers: getHeaders(),
    });
    return r.ok;
  } catch {
    return false;
  }
}
