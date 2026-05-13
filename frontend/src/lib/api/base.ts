export const API_BASE = "/api";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function safeJson(r: Response): Promise<{ data: any; jsonOk: boolean }> {
  const text = await r.text();
  try {
    return { data: JSON.parse(text), jsonOk: true };
  } catch {
    return { data: { detail: text || `HTTP ${r.status}` }, jsonOk: false };
  }
}

export function getHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (typeof window !== "undefined") {
    // API key is set by the user via the Settings dialog (stored in sessionStorage).
    // Never bake secrets into build-time env vars — NEXT_PUBLIC_* is visible in
    // the browser bundle source.
    const apiKey = sessionStorage.getItem("arctic_api_key") || "";
    if (apiKey) headers["x-api-key"] = apiKey;
  }
  return headers;
}
