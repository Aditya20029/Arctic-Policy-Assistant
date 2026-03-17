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
    // Use sessionStorage instead of localStorage to limit API key exposure
    const apiKey = sessionStorage.getItem("arctic_api_key") || "";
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
  risk_profile: "conservative" | "balanced" | "aggressive";
}

export interface StructuredFinding {
  claim_id: string;
  claim_text: string;
  claim_type: string;
  draft_label: string;
  support_type: string;
  authority_requirement: string;
  evidence_ids: string[];
}

export interface EvidenceAssertionSummary {
  assertion_id: string;
  assertion_text: string;
  assertion_mode: string;
  confidence: number;
  best_authority_sub_tier: string;
  support_type: string;
  eligible_labels: string[];
  topic_cluster: string;
}

export interface ClaimGroundingSummary {
  claim_id: string;
  claim_text: string;
  source_id: string;
  chunk_id: string;
  span_text?: string;
  support_type: string;
  confidence: number;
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
  source_manifest?: SourceManifest;
  trust_summary?: TrustSummary;
  run_manifest?: RunManifest;
  structured_findings?: StructuredFinding[];
  evidence_assertions?: EvidenceAssertionSummary[];
  claim_groundings?: ClaimGroundingSummary[];
  confidence_decomposition?: ConfidenceDecompositionData;
  policy_timelines?: Record<string, PolicyTimeline>;
}

export interface PolicyTimelineEntry {
  source_id: string;
  title: string;
  effective_date: string | null;
  published_year: number | null;
  policy_state: "current" | "historical" | "transitional" | "unclear";
  supersedes_source_id: string | null;
  superseded_by?: string | null;
  domain: string;
  is_current: boolean;
}

export interface PolicyTimeline {
  country: string;
  entries: PolicyTimelineEntry[];
  current_policy_source_ids: string[];
  historical_source_ids: string[];
  has_supersession: boolean;
  staleness_warnings: string[];
}

export interface SourceManifest {
  total_sources: number;
  total_chunks: number;
  tier_mix: Record<string, number>;
  max_evidence_year: number | null;
  country_coverage: Record<string, { count: number; tiers: Record<string, number>; max_year: number | null }>;
  sources: { source_id: string; title: string; tier: string; country: string; perspective: string; last_checked: string | null }[];
}

export interface TrustSummary {
  level: "Strong" | "Mixed" | "Weak";
  authority_pct: number;
  corroboration: { High: number; Medium: number; Low: number };
  freshness: { Fresh: number; Aging: number; Stale: number };
  coverage_pct: number;
  tooltip: string;
}

export interface RunManifest {
  run_id: string;
  timestamp: string;
  git_sha: string;
  models: Record<string, string>;
  config: Record<string, unknown>;
  evidence: {
    source_ids: string[];
    chunk_ids: string[];
    total_sources: number;
    total_chunks: number;
  };
  trust_summary: string;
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
  raw_overall_score?: number;
  calibration_note?: string;
  dimensions: RiskDimension[];
  decision?: "GO" | "CAUTION" | "NO-GO";
  risk_preset?: { name: string; label: string; description: string; t1: number; t2: number };
  top_drivers?: { name: string; score: number; band: string }[];
}

export interface RiskDimensionEvidenceProfile {
  relevant_assessments: number;
  avg_confidence: number;
  tier1_citations: number;
  tier2_citations: number;
  unique_sources: number;
  primary_authority_present: boolean;
}

export interface RiskDimension {
  name: string;
  score: number;
  raw_score?: number;
  rationale?: string;
  band?: "green" | "amber" | "red";
  dime_fil?: string;
  dime_fil_label?: string;
  thresholds?: { t1: number; t2: number };
  evidence_sufficiency?: "FULL" | "QUALIFIED" | "DECLINE" | null;
  evidence_dampener?: number;
  evidence_profile?: RiskDimensionEvidenceProfile;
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
  verify_ok?: boolean;
  audit_summary?: string;
  recency_score?: number;
  staleness_warnings_count?: number;
  numerical_issues?: { claim: string; issue: string; severity: string }[];
  temporal_issues?: { claim: string; issue: string; severity: string }[];
}

export interface ConfidenceDecompositionData {
  retrieval: number;
  attribution: number;
  temporal: number;
  diversity: number;
  legal_anchor: number;
  composite: number;
  weakest_dimension: string;
}

export interface ConfidenceDrivers {
  label: "High" | "Medium" | "Low";
  strength: "Strong" | "Mixed" | "Weak";
  authority: boolean;
  agreement: "High" | "Medium" | "Low";
  freshness: "Fresh" | "Aging" | "Stale";
  coverage: boolean;
  tooltip: string;
}

export interface Assessment {
  country: string;
  agency: string;
  objective_text: string;
  verdict: "SATISFIED" | "CONFLICT" | "NOT_RELEVANT" | "INSUFFICIENT_EVIDENCE";
  confidence: number;
  confidence_label?: "High" | "Medium" | "Low";
  confidence_drivers?: ConfidenceDrivers;
  reasoning?: string;
  evidence_quote?: string;
  citations?: string[];
}

export interface CountryEvidenceProfile {
  country: string;
  assessment_count: number;
  conflict_count: number;
  satisfied_count: number;
  insufficient_count: number;
  avg_confidence: number;
  tier1_citations: number;
  tier2_citations: number;
  tier3_citations: number;
  primary_authority_present: boolean;
  evidence_quote_coverage: number;
  unique_sources: number;
  sufficiency_state: "FULL" | "QUALIFIED" | "DECLINE";
}

export interface Conflict {
  country_a: string;
  country_b: string;
  tension_type: string;
  severity: string;
  description: string;
  citations?: string[];
  evidence_balance?: "symmetric" | "asymmetric" | "weak";
  conflict_confidence?: number;
  conflict_confidence_label?: "Confirmed" | "Tentative" | "Insufficient";
  evidence_explanation?: string;
  country_a_evidence?: CountryEvidenceProfile;
  country_b_evidence?: CountryEvidenceProfile;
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
  demo_mode?: boolean;
}

export async function checkHealth(): Promise<HealthResponse> {
  const r = await fetch(`${API_BASE}/health`);
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(`Health check failed: ${r.status}`);
  return data;
}

export async function parseScenario(scenarioText: string): Promise<ParseResponse> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 30_000); // 30s hard limit
  try {
    const r = await fetch(`${API_BASE}/scenario/parse`, {
      method: "POST",
      headers: getHeaders(),
      body: JSON.stringify({ scenario_text: scenarioText }),
      signal: controller.signal,
    });
    const { data } = await safeJson(r);
    if (!r.ok) {
      const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      throw new Error(msg);
    }
    return data;
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Scenario parsing timed out after 30 seconds. Please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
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

// ── Server-side History API ──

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
  const r = await fetch(`${API_BASE}/history?limit=${limit}&offset=${offset}`, {
    headers: getHeaders(),
  });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return [];
  return data.entries || [];
}

export async function fetchHistoryDetail(runId: string): Promise<ScenarioResult | null> {
  const r = await fetch(`${API_BASE}/history/${encodeURIComponent(runId)}`, {
    headers: getHeaders(),
  });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return null;
  return data;
}

export async function deleteHistoryEntry(runId: string): Promise<boolean> {
  const r = await fetch(`${API_BASE}/history/${encodeURIComponent(runId)}`, {
    method: "DELETE",
    headers: getHeaders(),
  });
  return r.ok;
}

export async function clearServerHistory(): Promise<boolean> {
  const r = await fetch(`${API_BASE}/history`, {
    method: "DELETE",
    headers: getHeaders(),
  });
  return r.ok;
}

// ── Feedback API ──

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

// ── System Health / Admin APIs ──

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
  if (!r.ok || !jsonOk) return { status: "error" };
  return data;
}

export async function fetchFeedbackSummary(): Promise<FeedbackSummaryResponse> {
  const r = await fetch(`${API_BASE}/feedback/summary`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return { total: 0, avg_rating: 0, by_endpoint: {} };
  return data;
}

export async function fetchCorpusSummary(): Promise<CorpusSummaryResponse> {
  const r = await fetch(`${API_BASE}/admin/corpus`, { headers: getHeaders() });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return { status: "error" };
  return data;
}

// ── Corpus Intelligence APIs ──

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

/* ── Annotation Types & CRUD ──────────────────────────────── */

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

export async function createAnnotation(payload: AnnotationCreatePayload): Promise<Annotation | null> {
  const r = await fetch(`${API_BASE}/annotations`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify(payload),
  });
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) return null;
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
  if (!r.ok || !jsonOk) return [];
  return data.annotations ?? [];
}

export async function deleteAnnotation(id: string): Promise<boolean> {
  const r = await fetch(`${API_BASE}/annotations/${id}`, {
    method: "DELETE",
    headers: getHeaders(),
  });
  return r.ok;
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
    return { data, requestId, latency };
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Chat request timed out after 60 seconds. Please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}
