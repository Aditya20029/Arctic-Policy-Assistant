import { API_BASE, safeJson, getHeaders } from "./base";

export interface Annotation {
  id: string;
  target_type: string;
  target_id: string;
  text: string;
  run_id: string | null;
  author: string;
  tags: string[];
  severity: "info" | "warning" | "correction" | "dispute";
  created_at: string;
}

export interface AnnotationCreatePayload {
  target_type: string;
  target_id: string;
  text: string;
  run_id?: string;
  author?: string;
  tags?: string[];
  severity?: "info" | "warning" | "correction" | "dispute";
}

export async function createAnnotation(payload: AnnotationCreatePayload): Promise<Annotation> {
  const r = await fetch(`${API_BASE}/annotations`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify(payload),
  });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(data?.detail ?? `HTTP ${r.status}`);
  return data;
}

export async function listAnnotations(params: {
  target_type?: string;
  target_id?: string;
  run_id?: string;
  limit?: number;
}): Promise<Annotation[]> {
  const qs = new URLSearchParams();
  if (params.target_type) qs.set("target_type", params.target_type);
  if (params.target_id) qs.set("target_id", params.target_id);
  if (params.run_id) qs.set("run_id", params.run_id);
  if (params.limit) qs.set("limit", String(params.limit));
  const r = await fetch(`${API_BASE}/annotations?${qs}`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(data?.detail ?? `HTTP ${r.status}`);
  return data.annotations ?? [];
}

export async function deleteAnnotation(id: string): Promise<boolean> {
  const r = await fetch(`${API_BASE}/annotations/${id}`, {
    method: "DELETE",
    headers: getHeaders(),
  });
  if (!r.ok) throw new Error(`Failed to delete annotation: HTTP ${r.status}`);
  return true;
}
