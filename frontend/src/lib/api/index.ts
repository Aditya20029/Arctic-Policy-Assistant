/**
 * Barrel re-export — all domain modules are accessible from "@/lib/api".
 *
 * New code should import from the specific submodule:
 *   import { parseScenario } from "@/lib/api/scenario";
 *   import { sendChat } from "@/lib/api/chat";
 */

/* API_BASE, safeJson, getHeaders are internal — import from "./base" directly in tests */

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
export type { ConfirmJobResponse, JobStageSnapshot } from "./scenario";
export { checkHealth, parseScenario, confirmScenario, fetchJobResult, cancelJob, downloadDocx, getStreamTicket } from "./scenario";

export type { HistoryListEntry } from "./history";
export { fetchHistoryDetail } from "./history";
/* fetchHistory, deleteHistoryEntry, clearServerHistory — test-only; import from "./history" directly */

export type { FeedbackPayload } from "./feedback";
export { submitFeedback } from "./feedback";

export type { DataStatusResponse, FeedbackSummaryResponse, CorpusSummaryResponse } from "./admin";
export { fetchDataStatus, fetchFeedbackSummary, fetchCorpusSummary } from "./admin";

export type { FreshnessReport, TreatyData } from "./corpus";
export { fetchCorpusFreshness, fetchTreaties } from "./corpus";
/* fetchCorpusLanguages — unused; import from "./corpus" directly if needed */

export type { Annotation, AnnotationCreatePayload } from "./annotations";
export { createAnnotation, listAnnotations, deleteAnnotation } from "./annotations";

export type { ChatResponse } from "./chat";
export { sendChat } from "./chat";
