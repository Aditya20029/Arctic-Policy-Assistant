import { API_BASE, safeJson, getHeaders } from "./base";
import { HealthResponseSchema, ParseResponseSchema, ScenarioResultSchema } from "./schemas";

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

export interface PolicyAttributionSummary {
  country: string;
  attribution_level:
    | "DIRECT_POLICY_EVIDENCE_PRESENT"
    | "ONLY_SECONDARY_EVIDENCE"
    | "MIXED_ATTRIBUTION"
    | "STALE_PRIMARY_POLICY_ONLY"
    | "NO_POLICY_BASIS";
  attribution_label: string;
  required_wording: string;
  strength_cap: string;
  basis_note: string;
  primary_source_count: number;
  nation_authored_source_count: number;
  secondary_source_count: number;
  attribution_confidence: number;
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

export interface ContestedActorPosition {
  actor: string;
  position: string;
  legal_basis: string[];
  weakness: string;
  evidence_ids: string[];
}

export interface ContestedPosition {
  issue: string;
  actor_positions: ContestedActorPosition[];
  decision_triggers: string[];
  operational_effect: string;
}

export interface RecommendedAction {
  action: string;
  trigger?: string;
  legal_basis: string;
  risk_level: "low" | "medium" | "high";
  benefit?: string;
  downside?: string;
  escalation_risk?: string;
  switch_trigger?: string;
  considerations?: string;
  confidence_flag?: string;
  risk_note?: string;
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
  composition_mode?: string;
  evidence_first_attempted?: boolean;
  evidence_first_fallback?: boolean;
  law_pack?: LawPackSummary;
  law_pack_validation?: LawPackValidation;
  web_policy?: {
    web_requested?: boolean;
    web_gated_out?: boolean;
    web_used?: boolean;
    web_source_count?: number;
    web_chunk_count?: number;
    quality_guard_suppressed?: boolean;
    quality_guard_reason?: string | null;
    curated_chunks?: number;
    curated_sources?: number;
    merged_tier1_density?: number;
    exa_calls_used?: number;
    exa_circuit_open?: boolean;
  };
  web_cascade?: {
    passes_executed?: string[];
    pass_a_results?: number;
    pass_b_results?: number;
    pass_c_results?: number;
    total_api_calls?: number;
    cascade_reason?: string;
    query_type?: string;
  };
  numerical_issues?: { claim: string; issue: string; severity: string }[];
  temporal_issues?: { claim: string; issue: string; severity: string }[];
  /** Source IDs the report cites that are NOT in the evidence pack.
   *  Should always be empty when the enum-constrained schema is active;
   *  non-empty means a fallback path (oversized pack or API rejection) was hit. */
  phantom_citations?: string[];
  /** True if the composer returned JSON the pipeline couldn't parse
   *  (e.g. truncated at token limit). Surfaces the Layer-3 parse-failure
   *  signal that used to be silent. */
  composer_parse_error?: boolean;
  composer_stop_reason?: string | null;
  /** Same signal for the chat `generate_answer` path. */
  answer_parse_error?: boolean;
  answer_stop_reason?: string | null;
  /** Counts from the composer-output sanitizer (dropped findings, retagged
   *  meta-commentary, etc.). Non-zero = composer prompt disobedience. */
  composer_sanitize_stats?: {
    dropped?: number;
    retagged?: number;
    citation_noise?: number;
  };
}

export interface LawPackSummary {
  source_ids: string[];
  chunk_ids: string[];
  instruments_found: string[];
  articles_found: string[];
  primary_authority_present: boolean;
}

export interface LawPackValidationIssue {
  index: number;
  reason: string;
  cited?: string[];
}

export interface LawPackValidation {
  law_findings_total: number;
  law_findings_in_pack: number;
  law_findings_outside_pack: LawPackValidationIssue[];
  law_pack_coverage: number;
}

export interface SupportMapLink {
  sentence_index?: number;
  claim_id?: string;
  assertion_ids: string[];
}

export interface SupportMap {
  bluf_supports?: SupportMapLink[];
  finding_supports?: SupportMapLink[];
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
  verdict: "SATISFIED" | "CONFLICT" | "NOT_RELEVANT" | "INSUFFICIENT_EVIDENCE" | "CONSISTENT_WITH";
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
  contradiction_type?: string;
  legal_instruments_involved?: string[];
  affected_domains?: string[];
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
  source_perspective?: string;
  authority_tier?: number;
  doc_type?: string;
  publisher_type?: string;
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

export interface ScenarioResult {
  status?: string;
  bluf?: string;
  executive_summary?: string;
  authorities_and_constraints?: Authority[];
  contested_positions?: ContestedPosition[];
  recommended_actions?: RecommendedAction[];
  key_findings?: string[];
  decision_matrix?: DecisionRow[];
  legal_caveats?: string[];
  evidence_gaps?: EvidenceGap[];
  cross_country_impacts?: CrossCountryImpact[];
  strategic_implications?: {
    posture_impact?: string;
    escalation_pathway?: string;
    precedent_effect?: string;
    alliance_impact?: string;
  };
  decision_urgency?: {
    timeline?: string;
    reason?: string;
    agencies?: string[];
  };
  second_order_effects?: string[];
  historical_precedent?: {
    precedent?: string;
    outcome?: string;
    relevance?: string;
  };
  talking_points?: string[];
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
  law_pack?: LawPackSummary;
  law_pack_validation?: LawPackValidation;
  support_map?: SupportMap;
  structured_findings?: StructuredFinding[];
  /** Authoritative per-finding / per-bluf citation map derived deterministically
   *  from the plan's assertion→source mapping. When present, inline `[Cxxx]` in
   *  prose is decorative; this is ground truth. */
  citation_map?: {
    findings?: { claim_id: string; source_ids: string[] }[];
    bluf_sentences?: { sentence_index: number | null; source_ids: string[] }[];
    all_cited_source_ids?: string[];
  };
  evidence_assertions?: EvidenceAssertionSummary[];
  claim_groundings?: ClaimGroundingSummary[];
  confidence_decomposition?: ConfidenceDecompositionData;
  policy_timelines?: Record<string, PolicyTimeline>;
  policy_attribution_summary?: PolicyAttributionSummary[];
  defensibility_scorecard?: {
    authority_mix?: { tier1?: number; tier2?: number; tier3?: number; tier1a?: number; tier1b?: number };
    source_perspective_mix?: Record<string, number>;
    primary_authority_present?: boolean;
    has_official_primary?: boolean;
    law_findings_before?: number;
    law_findings_after?: number;
    law_tag_downgrades?: number;
    [key: string]: unknown;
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
  // Use the authenticated detail endpoint for full diagnostics.
  // Falls back to the public /health liveness probe if auth fails.
  const r = await fetch(`${API_BASE}/health/detail`, { headers: getHeaders() });
  if (r.status === 401 || r.status === 403) {
    const fallback = await fetch(`${API_BASE}/health`);
    const { data, jsonOk } = await safeJson(fallback);
    if (!fallback.ok || !jsonOk) throw new Error(`Health check failed: ${fallback.status}`);
    return HealthResponseSchema.parse(data);
  }
  const { data, jsonOk } = await safeJson(r);
  if (!r.ok || !jsonOk) throw new Error(`Health check failed: ${r.status}`);
  return HealthResponseSchema.parse(data);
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
    return ParseResponseSchema.parse(data);
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Scenario parsing timed out after 30 seconds. Please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

/** Job submission response from the non-blocking /scenario/confirm endpoint. */
export interface ConfirmJobResponse {
  job_id: string;
  status: string;
  deduped: boolean;
  stream_url: string;
}

/** SSE stage snapshot pushed by /scenario/jobs/{job_id}/stream. */
export interface JobStageSnapshot {
  job_id: string;
  status: string;
  current_stage: string | null;
  progress_pct: number;
  stage_index: number | null;
  stage_count: number;
  elapsed_ms: number;
  error: string | null;
  stages: { name: string; label: string; start_ms: number | null; end_ms: number | null; detail: string | null }[];
}

/**
 * Submit the scenario for evaluation (non-blocking).
 * Returns a job_id; use streamJobProgress + fetchJobResult for the actual data.
 *
 * If the backend returns a full result (deduped cache hit), this will
 * return it wrapped as a ConfirmJobResponse with status="completed".
 */
export async function confirmScenario(req: ConfirmRequest, options?: { signal?: AbortSignal }): Promise<{ jobResponse?: ConfirmJobResponse; cachedResult?: { data: ScenarioResult; requestId: string } }> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 300_000); // 5 min hard limit

  if (options?.signal) {
    options.signal.addEventListener("abort", () => controller.abort());
  }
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
    // If the response has a job_id field, it's the new async pattern
    if (data.job_id && !data.assessments) {
      return { jobResponse: data as ConfirmJobResponse };
    }
    // Otherwise it's a cached/deduped full result (legacy shape)
    return { cachedResult: { data: ScenarioResultSchema.parse(data) as ScenarioResult, requestId } };
  } catch (err: unknown) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Evaluation timed out after 5 minutes. The backend may be overloaded — please try again.");
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

/**
 * Fetch the completed result for a job.
 */
/**
 * Fetch the completed result for a job.
 * Retries on 202 (still running) up to maxRetries with exponential backoff.
 */
export async function fetchJobResult(jobId: string, maxRetries = 10): Promise<{ data: ScenarioResult; requestId: string }> {
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const r = await fetch(`${API_BASE}/scenario/jobs/${jobId}/result`, {
      headers: getHeaders(),
    });
    if (r.status === 202) {
      // Still running — wait and retry
      await new Promise((res) => setTimeout(res, Math.min(1000 * (attempt + 1), 5000)));
      continue;
    }
    const { data } = await safeJson(r);
    if (!r.ok) {
      const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      throw new Error(msg);
    }
    const requestId = r.headers.get("x-request-id") || "";
    return { data: ScenarioResultSchema.parse(data) as ScenarioResult, requestId };
  }
  throw new Error("Job result not ready after maximum retries");
}

export async function downloadDocx(scenarioData: ScenarioResult): Promise<Blob> {
  const r = await fetch(`${API_BASE}/export/docx`, {
    method: "POST",
    headers: getHeaders(),
    body: JSON.stringify(scenarioData),
  });
  if (!r.ok) throw new Error(`Export failed: ${r.status}`);
  return r.blob();
}

export async function cancelJob(jobId: string): Promise<{ status: string }> {
  const r = await fetch(`${API_BASE}/scenario/jobs/${jobId}/cancel`, {
    method: "POST",
    headers: getHeaders(),
  });
  const { data } = await safeJson(r);
  if (!r.ok) {
    const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    throw new Error(msg);
  }
  return data;
}

// Exchange the user's API key for a short-lived HMAC ticket scoped to a
// single job_id. The ticket is safe to put in an SSE URL; the raw API_KEY
// is not (it would leak into logs, browser history, and referer headers).
export async function getStreamTicket(jobId: string): Promise<string> {
  const r = await fetch(`${API_BASE}/scenario/jobs/${jobId}/stream-ticket`, {
    method: "POST",
    headers: getHeaders(),
  });
  const { data } = await safeJson(r);
  if (!r.ok) {
    const msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    throw new Error(msg);
  }
  return data.ticket as string;
}
