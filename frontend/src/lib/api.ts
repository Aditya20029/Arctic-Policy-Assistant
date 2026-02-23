const API_BASE = "/api";

async function safeJson(r: Response): Promise<{ data: any; jsonOk: boolean }> {
  const text = await r.text();
  try {
    return { data: JSON.parse(text), jsonOk: true };
  } catch {
    return { data: { detail: text || `HTTP ${r.status}` }, jsonOk: false };
  }
}

function getHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (typeof window !== "undefined") {
    const apiKey = localStorage.getItem("arctic_api_key") || "";
    if (apiKey) headers["x-api-key"] = apiKey;
  }
  return headers;
}

export interface ParseResponse {
  session_id: string;
  scenario_summary: string;
  actions: Action[];
  countries: string[];
  available_countries: string[];
  parse_ms: number;
}

export interface Action {
  actor: string;
  action: string;
  domain: string;
  location: string;
}

export interface ConfirmRequest {
  session_id: string;
  countries: string[];
  actions: Action[];
  scenario_summary: string;
  use_web: boolean;
  include_evidence: boolean;
}

export interface EvidenceGap {
  gap_statement: string;
  significance: string;
  resolution_hint: string;
  source: string;
  gap_type: string;
  related_finding_index?: number;
}

export interface ScenarioResult {
  status?: string;
  bluf?: string;
  executive_summary?: string;
  authorities_and_constraints?: Authority[];
  recommended_actions?: RecommendedAction[];
  key_findings?: string[];
  decision_matrix?: DecisionRow[];
  legal_caveats?: string[];
  evidence_gaps?: EvidenceGap[];
  cross_country_impacts?: CrossCountryImpact[];
  risk?: RiskData;
  diagnostics?: DiagnosticsData;
  assessments?: Assessment[];
  structured_conflicts?: Conflict[];
  policy_gaps?: PolicyGap[];
  violations_by_country?: Record<string, Violation[]>;
  stakeholders?: { allies: Relationship[]; opponents: Relationship[] };
  citation_details?: Citation[];
  citations?: string[];
  parsed_actions?: Action[];
  reasoning_trace?: ReasoningStage[];
  scenario_summary?: string;
  mode?: string;
  evidence_sources?: { source_id: string; title: string; url: string; tier: string }[];
  evidence_chunks?: { source_id: string; chunk_id: string; text: string }[];
}

export interface Authority {
  authority: string;
  applies_because: string;
  constraint: string;
  status: "established" | "contested" | "emerging";
}

export interface RecommendedAction {
  action: string;
  legal_basis: string;
  risk_level: "low" | "medium" | "high";
  considerations: string;
}

export interface CrossCountryImpact {
  description: string;
  countries_affected: string[];
  citations: string[];
}

export interface RiskData {
  overall: string;
  overall_score: number;
  calibration_note?: string;
  dimensions: RiskDimension[];
}

export interface RiskDimension {
  name: string;
  score: number;
  rationale?: string;
}

export interface DiagnosticsData {
  countries?: string[];
  objectives_retrieved?: number;
  evidence_chunks?: number;
  assessments_total?: number;
  assessments_relevant?: number;
  violations_count?: number;
  conflicts_count?: number;
  risk_level?: string;
  risk_score?: number;
  total_ms?: number;
  parse_ms?: number;
  retrieval_ms?: number;
  evaluation_ms?: number;
  composition_ms?: number;
  analysis_ms?: number;
  re_search?: boolean;
  cost?: Record<string, unknown>;
  cached?: boolean;
  request_id?: string;
  gaps_count?: number;
  escalated?: boolean;
  timeout?: boolean;
}

export interface Assessment {
  country: string;
  agency: string;
  objective_text: string;
  verdict: "SATISFIED" | "CONFLICT" | "NOT_RELEVANT" | "INSUFFICIENT_EVIDENCE";
  confidence: number;
  reasoning?: string;
  evidence_quote?: string;
  citations?: string[];
}

export interface Conflict {
  country_a: string;
  country_b: string;
  tension_type: string;
  severity: string;
  description: string;
  citations?: string[];
}

export interface PolicyGap {
  description: string;
  countries_affected?: string[];
  domain?: string;
}

export interface Violation {
  agency: string;
  objective_text: string;
  evidence_quote?: string;
}

export interface Relationship {
  country_a: string;
  country_b: string;
  relationship_type: string;
  basis_text?: string;
  citations?: string[];
}

export interface Citation {
  source_id: string;
  title: string;
  url?: string;
  tier: string;
}

export interface DecisionRow {
  condition: string;
  legal_regime: string;
  action_required: string;
  risk_if_violated: string;
}

export interface ReasoningStage {
  stage: string;
  model?: string;
  thoughts: string[];
}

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

export interface HealthResponse {
  status: string;
  answer_model?: string;
  verify_model?: string;
  web_search_provider?: string;
  openai_key?: string;
  exa_key?: string;
  curated_chunks?: number;
  curated_sources?: number;
  objectives?: number;
  relationships?: number;
  embeddings?: number;
  ingestion_meta?: Record<string, string>;
  curated_error?: string;
}

export async function checkHealth(): Promise<HealthResponse> {
  const r = await fetch(`${API_BASE}/health`);
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(`Health check failed: ${r.status}`);
  return data;
}

export async function parseScenario(scenarioText: string): Promise<ParseResponse> {
  const r = await fetch(`${API_BASE}/scenario/parse`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify({ scenario_text: scenarioText }),
  });
  const { data } = await safeJson(r);
  if (!r.ok) {
    const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    throw new Error(msg);
  }
  return data;
}

export async function confirmScenario(req: ConfirmRequest): Promise<{ data: ScenarioResult; requestId: string }> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 300_000); // 5 min hard limit
  try {
    const r = await fetch(`${API_BASE}/scenario/confirm`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify(req),
      signal: controller.signal,
    });
    const { data } = await safeJson(r);
    const requestId = r.headers.get("x-request-id") || "";
    if (!r.ok) {
      const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      throw new Error(msg);
    }
    return { data, requestId };
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Evaluation timed out after 5 minutes. The backend may be overloaded — please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

export async function sendChat(question: string, useWeb: boolean): Promise<{ data: ChatResponse; requestId: string; latency: number }> {
  const t0 = performance.now();
  const r = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify({ question, use_web: useWeb }),
  });
  const { data } = await safeJson(r);
  const latency = Math.round(performance.now() - t0);
  const requestId = r.headers.get("x-request-id") || "";
  if (!r.ok) {
    const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    throw new Error(msg);
  }
  return { data, requestId, latency };
}
