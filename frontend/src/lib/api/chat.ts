import { API_BASE, safeJson, getHeaders } from "./base";
import { ChatResponseSchema } from "./schemas";
import type { Citation, ReasoningStage } from "./scenario";

export interface ChatResponse {
  answer: string;
  status: string;
  verified?: boolean;
  citations?: string[];
  citation_details?: Citation[];
  reasoning_trace?: ReasoningStage[];
  verifier_warnings?: string[];
  diagnostics?: {
    curated_hits?: number;
    web_extracted?: number;
    web_error?: string;
    curated?: boolean;
    verifier?: { ok: boolean; issues?: { severity: string; description: string }[] };
    total_ms?: number;
    cost?: Record<string, unknown>;
    request_id?: string;
    escalated?: boolean;
    timeout?: boolean;
  };
}

export async function sendChat(question: string, useWeb: boolean): Promise<{ data: ChatResponse; requestId: string; latency: number }> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 60_000); // 60s hard limit
  try {
    const t0 = performance.now();
    const r = await fetch(`${API_BASE}/chat`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({ question, use_web: useWeb }),
      signal: controller.signal,
    });
    const { data } = await safeJson(r);
    const latency = Math.round(performance.now() - t0);
    const requestId = r.headers.get("x-request-id") || "";
    if (!r.ok) {
      const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      throw new Error(msg);
    }
    return { data: ChatResponseSchema.parse(data) as ChatResponse, requestId, latency };
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Chat request timed out after 60 seconds. Please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}
