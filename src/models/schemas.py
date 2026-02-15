"""
Data Models — All pipeline dataclasses.
Every dataclass has a to_dict() method.
Uses uuid4 for IDs and datetime.now(timezone.utc).isoformat() for timestamps.
"""

import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


# ─── Helpers ──────────────────────────────────────────────────────────

def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ─── Enums (str, Enum so they JSON-serialize) ────────────────────────

class JurisdictionScope(str, Enum):
    EEZ = "EEZ"
    international_waters = "international_waters"
    airspace = "airspace"
    territorial_sea = "territorial_sea"
    continental_shelf = "continental_shelf"
    unspecified = "unspecified"


class PolicyEvaluation(str, Enum):
    violation = "violation"
    support = "support"
    uncertain = "uncertain"
    not_applicable = "not_applicable"


class Modality(str, Enum):
    shall = "shall"
    should = "should"
    may = "may"
    must = "must"
    prohibit = "prohibit"
    recommend = "recommend"


class ViolationType(str, Enum):
    sovereignty_violation = "sovereignty_violation"
    treaty_breach = "treaty_breach"
    regulatory_non_compliance = "regulatory_non_compliance"
    environmental_non_compliance = "environmental_non_compliance"
    military_overstep = "military_overstep"
    maritime_jurisdiction_dispute = "maritime_jurisdiction_dispute"


class PrecedentOutcome(str, Enum):
    resolved_bilaterally = "resolved_bilaterally"
    escalated_to_court = "escalated_to_court"
    diplomatic_incident = "diplomatic_incident"
    military_response = "military_response"
    no_resolution = "no_resolution"
    sanctions_imposed = "sanctions_imposed"


# ─── 1. DocumentMetadata ─────────────────────────────────────────────

@dataclass
class DocumentMetadata:
    filename: str
    source_type: str
    country: str
    department: str
    title: str
    document_class: str
    doc_id: str = field(default_factory=_uuid)
    date_published: Optional[str] = None
    date_ingested: str = field(default_factory=_now)
    language: str = "en"
    version: int = 1
    treaty_name: Optional[str] = None
    signatories: List[str] = field(default_factory=list)
    classification: str = "unclassified"
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 2. TextChunk ────────────────────────────────────────────────────

@dataclass
class TextChunk:
    doc_id: str
    text: str
    chunk_id: str = field(default_factory=_uuid)
    page_number: Optional[int] = None
    section_title: Optional[str] = None
    char_start: int = 0
    char_end: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 3. PolicyStatement ──────────────────────────────────────────────

@dataclass
class PolicyStatement:
    doc_id: str = ""
    chunk_id: str = ""
    subject: str = ""
    modality: str = ""
    action: str = ""
    conditions: str = ""
    exceptions: str = ""
    jurisdiction_scope: str = ""
    evidence_quote: str = ""
    page_section_link: str = ""
    country: str = ""
    department: str = ""
    agency: str = ""
    policy_type: str = ""
    binding_level: str = ""
    enforcement_mechanism: str = ""
    statement_id: str = field(default_factory=_uuid)
    confidence_score: float = 0.0
    entities: List[str] = field(default_factory=list)
    effective_date: Optional[str] = None
    expiry_date: Optional[str] = None
    supersedes: Optional[str] = None
    treaty_reference: Optional[str] = None
    applicable_countries: List[str] = field(default_factory=list)
    related_precedents: List[str] = field(default_factory=list)
    version: int = 1
    created_at: str = field(default_factory=_now)
    updated_at: Optional[str] = None
    superseded_by: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 4. HistoricalPrecedent ──────────────────────────────────────────

@dataclass
class HistoricalPrecedent:
    title: str
    actor_country: str
    action_taken: str
    outcome: str
    resolution_mechanism: str
    summary: str
    precedent_id: str = field(default_factory=_uuid)
    year: int = 0
    affected_countries: List[str] = field(default_factory=list)
    policies_invoked: List[str] = field(default_factory=list)
    timeline_months: int = 0
    escalation_level: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 5. ScenarioFact ─────────────────────────────────────────────────

@dataclass
class ScenarioFact:
    action: str
    actor: str
    asset: str
    location: str
    intent: str
    step_number: int = 1
    timestamp: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 6. EvidencePack ─────────────────────────────────────────────────

@dataclass
class EvidencePack:
    scenario_facts: List[Dict[str, Any]] = field(default_factory=list)
    matched_policies: List[Dict[str, Any]] = field(default_factory=list)
    matched_precedents: List[Dict[str, Any]] = field(default_factory=list)
    web_context: List[Dict[str, Any]] = field(default_factory=list)
    retrieval_scores: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 7. PolicyEvaluationResult ───────────────────────────────────────

@dataclass
class PolicyEvaluationResult:
    statement_id: str = ""
    evaluation: str = ""
    rationale: str = ""
    nsar_objective: str = ""
    target_audience: str = ""
    ownership_authority: str = ""
    department: str = ""
    country: str = ""
    step_number: int = 1
    confidence: float = 0.0
    us_stance: str = ""  # backward compatibility: "self" | "supports_us" | "opposes_us" | "neutral"
    actor_role: str = ""  # actor-agnostic: "actor_internal" | "impacted_country"
    stance_to_actor: str = ""  # actor-agnostic: "self" | "supports" | "opposes" | "neutral"
    aligned_with: List[str] = field(default_factory=list)
    violation_types: List[str] = field(default_factory=list)
    citations: List[str] = field(default_factory=list)
    cross_border_impacts: List[str] = field(default_factory=list)
    cascading_effects: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 8. ConflictRecord ───────────────────────────────────────────────

@dataclass
class ConflictRecord:
    policy_a_id: str = ""
    policy_b_id: str = ""
    policy_a_country: str = ""
    policy_b_country: str = ""
    conflict_type: str = ""
    severity: str = ""
    explanation: str = ""
    conflict_id: str = field(default_factory=_uuid)
    cascading_effects: List[str] = field(default_factory=list)
    resolution_options: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 9. ComplianceReport ─────────────────────────────────────────────

@dataclass
class ComplianceReport:
    run_id: str = ""
    risk_level: str = ""
    executive_summary: str = ""
    risk_score: float = 0.0
    total_violations: int = 0
    total_supports: int = 0
    us_departments_affected: List[str] = field(default_factory=list)
    dimensions: List[Dict[str, Any]] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    evaluations: List[Dict[str, Any]] = field(default_factory=list)
    conflicts: List[Dict[str, Any]] = field(default_factory=list)
    precedents: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─── 10. ScenarioRunResult ───────────────────────────────────────────

@dataclass
class ScenarioRunResult:
    scenario_prompt: str
    run_id: str = field(default_factory=_uuid)
    countries_analyzed: List[str] = field(default_factory=list)
    timestamp: str = field(default_factory=_now)
    evaluations: List[Dict[str, Any]] = field(default_factory=list)
    compliance_report: Optional[ComplianceReport] = None
    policy_conflicts: List[Dict[str, Any]] = field(default_factory=list)
    precedents_matched: List[Dict[str, Any]] = field(default_factory=list)
    web_references: List[Dict[str, Any]] = field(default_factory=list)
    stage_latencies: Dict[str, float] = field(default_factory=dict)
    cost_breakdown: Dict[str, float] = field(default_factory=dict)
    audit_events: List[Dict[str, Any]] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        """Return violation / support / uncertain counts."""
        violations = 0
        supports = 0
        uncertain = 0
        for ev in self.evaluations:
            val = ev.get("evaluation", "")
            if val == PolicyEvaluation.violation:
                violations += 1
            elif val == PolicyEvaluation.support:
                supports += 1
            elif val == PolicyEvaluation.uncertain:
                uncertain += 1
        return {
            "run_id": self.run_id,
            "violations": violations,
            "supports": supports,
            "uncertain": uncertain,
            "total_evaluations": len(self.evaluations),
        }

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        if self.compliance_report is not None:
            d["compliance_report"] = self.compliance_report.to_dict()
        return d


# ─── 11. CountryProfile ──────────────────────────────────────────────

@dataclass
class CountryProfile:
    code: str
    name: str
    military_posture: str
    environmental_stance: str
    arctic_claims: List[str] = field(default_factory=list)
    key_policies: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
