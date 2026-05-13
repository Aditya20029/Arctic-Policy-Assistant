import { API_BASE, safeJson, getHeaders } from "./base";

export interface DataStatusResponse {
  status: string;
  chunks?: number;
  sources?: number;
  objectives?: number;
  embeddings?: number;
  ingestion_meta?: Record<string, string>;
  needs_reingest?: boolean;
  needs_objectives?: boolean;
  needs_embeddings?: boolean;
  recommendations?: string[];
}

export interface FeedbackSummaryResponse {
  total: number;
  avg_rating: number;
  by_endpoint: Record<string, { count: number; avg_rating: number }>;
  low_ratings?: Array<Record<string, unknown>>;
}

export interface CorpusSummaryResponse {
  status: string;
  summary?: {
    total_sources: number;
    total_chunks: number;
    countries: string[];
    instruments: string[];
  };
}

export async function fetchDataStatus(): Promise<DataStatusResponse> {
  const r = await fetch(`${API_BASE}/admin/data-status`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(`data-status failed: ${r.status} ${data?.detail || ""}`);
  return data;
}

export async function fetchFeedbackSummary(): Promise<FeedbackSummaryResponse> {
  const r = await fetch(`${API_BASE}/feedback/summary`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(`feedback-summary failed: ${r.status} ${data?.detail || ""}`);
  return data;
}

export async function fetchCorpusSummary(): Promise<CorpusSummaryResponse> {
  const r = await fetch(`${API_BASE}/admin/corpus`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return { status: "error" };
  return data;
}
