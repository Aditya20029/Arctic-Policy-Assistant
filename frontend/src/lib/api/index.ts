/**
 * Barrel re-export — all domain modules are accessible from "@/lib/api".
 *
 * New code should import from the specific submodule:
 *   import { parseScenario } from "@/lib/api/scenario";
 *   import { sendChat } from "@/lib/api/chat";
 */

export { API_BASE, safeJson, getHeaders } from "./base";

export type {
  ParseResponse,
  Action,
  ConfirmRequest,
  StructuredFinding,
  EvidenceAssertionSummary,
  ClaimGroundingSummary,
  EvidenceGap,
  ScenarioResult,
  PolicyTimelineEntry,
  PolicyTimeline,
  SourceManifest,
  TrustSummary,
  RunManifest,
  Authority,
  RecommendedAction,
  CrossCountryImpact,
  RiskData,
  RiskDimensionEvidenceProfile,
  RiskDimension,
  DiagnosticsData,
  ConfidenceDecompositionData,
  ConfidenceDrivers,
  Assessment,
  CountryEvidenceProfile,
  Conflict,
  PolicyGap,
  Violation,
  Relationship,
  Citation,
  DecisionRow,
  ReasoningStage,
  HealthResponse,
} from "./scenario";
export { checkHealth, parseScenario, confirmScenario } from "./scenario";

export type { HistoryListEntry } from "./history";
export { fetchHistory, fetchHistoryDetail, deleteHistoryEntry, clearServerHistory } from "./history";

export type { FeedbackPayload } from "./feedback";
export { submitFeedback } from "./feedback";

export type { DataStatusResponse, FeedbackSummaryResponse, CorpusSummaryResponse } from "./admin";
export { fetchDataStatus, fetchFeedbackSummary, fetchCorpusSummary } from "./admin";

export type { FreshnessReport, TreatyData } from "./corpus";
export { fetchCorpusFreshness, fetchCorpusLanguages, fetchTreaties } from "./corpus";

export type { Annotation, AnnotationCreatePayload } from "./annotations";
export { createAnnotation, listAnnotations, deleteAnnotation } from "./annotations";

export type { ChatResponse } from "./chat";
export { sendChat } from "./chat";
