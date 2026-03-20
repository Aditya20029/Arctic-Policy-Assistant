import { API_BASE, getHeaders } from "./base";

export interface FeedbackPayload {
  endpoint: "chat" | "scenario";
  request_text: string;
  response_json?: string;
  rating: number;
  comment: string;
}

export async function submitFeedback(payload: FeedbackPayload): Promise<boolean> {
  const r = await fetch(`${API_BASE}/feedback`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify(payload),
  });
  return r.ok;
}
