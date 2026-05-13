import { API_BASE, safeJson, getHeaders } from "./base";

export interface FreshnessReport {
  total_sources: number;
  by_freshness: Record<string, unknown>;
  by_country: Record<string, unknown>;
  by_tier: Record<string, unknown>;
  needs_recheck: number;
  stale_sources: { source_id: string; title: string; country: string; tier: string; freshness: string; days_since_check: number | null }[];
  freshness_score: number;
  checked_at: string;
}

export interface TreatyData {
  status: string;
  total_entries: number;
  treaties: Record<string, { country: string; status: string; date: string; notes: string | null }[]>;
}

export async function fetchCorpusFreshness(): Promise<FreshnessReport | null> {
  const r = await fetch(`${API_BASE}/corpus/freshness`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return null;
  return data;
}

export async function fetchCorpusLanguages(): Promise<Record<string, unknown> | null> {
  const r = await fetch(`${API_BASE}/corpus/languages`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return null;
  return data;
}

export async function fetchTreaties(): Promise<TreatyData | null> {
  const r = await fetch(`${API_BASE}/admin/treaties`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return null;
  return data;
}
