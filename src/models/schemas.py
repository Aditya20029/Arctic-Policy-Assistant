"""
Data Models — 12 dataclasses
Shared data structures used across all pipeline layers.
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from enum import Enum


# ── Enums ─────────────────────────────────────────────────────────────

class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DocumentFormat(str, Enum):
    PDF = "pdf"
    DOCX = "docx"
    TXT = "txt"
    MD = "md"
    HTML = "html"
    CSV = "csv"
    JSON = "json"
    XLSX = "xlsx"


class ConflictType(str, Enum):
    CONTRADICTION = "contradiction"
    AMBIGUITY = "ambiguity"
    GAP = "gap"
    OVERLAP = "overlap"


# ── 1. Document ───────────────────────────────────────────────────────

@dataclass
class Document:
    """A single ingested document."""
    id: str
    filename: str
    format: DocumentFormat
    text: str
    page_count: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)


# ── 2. DocumentVersion ────────────────────────────────────────────────

@dataclass
class DocumentVersion:
    """A version record for a document."""
    filename: str
    sha256: str
    version: int
    is_new: bool
    ingested_at: float = 0.0


# ── 3. ValidationResult ──────────────────────────────────────────────

@dataclass
class ValidationResult:
    """Result of document validation checks."""
    valid: bool
    checks: Dict[str, bool] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)


# ── 4. PolicyStatement ────────────────────────────────────────────────

@dataclass
class PolicyStatement:
    """An extracted policy statement."""
    id: str
    document_id: str
    text: str
    jurisdiction: str = ""
    category: str = ""
    confidence: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


# ── 5. Precedent ──────────────────────────────────────────────────────

@dataclass
class Precedent:
    """A historical precedent record."""
    id: str
    description: str
    date: str = ""
    jurisdiction: str = ""
    relevance_score: float = 0.0
    source: str = ""


# ── 6. SearchResult ───────────────────────────────────────────────────

@dataclass
class SearchResult:
    """A single retrieval result."""
    id: str
    text: str
    score: float
    source: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


# ── 7. Conflict ───────────────────────────────────────────────────────

@dataclass
class Conflict:
    """A detected policy conflict."""
    policy_a_id: str
    policy_b_id: str
    conflict_type: ConflictType
    severity: RiskLevel
    description: str
    recommendation: str = ""


# ── 8. RiskScore ──────────────────────────────────────────────────────

@dataclass
class RiskScore:
    """Composite risk score with per-dimension breakdown."""
    composite_score: float
    risk_level: RiskLevel
    dimensions: Dict[str, float] = field(default_factory=dict)


# ── 9. ComplianceDetermination ────────────────────────────────────────

@dataclass
class ComplianceDetermination:
    """Final compliance determination."""
    compliant: Optional[bool] = None
    confidence: float = 0.0
    findings: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)


# ── 10. EvaluationResult ──────────────────────────────────────────────

@dataclass
class EvaluationResult:
    """GPT-4o evaluation result."""
    query: str
    summary: str = ""
    risk: Optional[RiskScore] = None
    compliance: Optional[ComplianceDetermination] = None
    conflicts: List[Conflict] = field(default_factory=list)
    precedents: List[Precedent] = field(default_factory=list)
    reasoning: Dict[str, Any] = field(default_factory=dict)


# ── 11. AuditEntry ────────────────────────────────────────────────────

@dataclass
class AuditEntry:
    """A structured audit log entry."""
    timestamp: float
    action: str
    layer: str
    user: str = ""
    details: Dict[str, Any] = field(default_factory=dict)


# ── 12. PipelineRunResult ─────────────────────────────────────────────

@dataclass
class PipelineRunResult:
    """Complete result of a single pipeline run."""
    query: str
    evaluation: Optional[EvaluationResult] = None
    documents_retrieved: int = 0
    layers_executed: List[str] = field(default_factory=list)
    cost_usd: float = 0.0
    duration_ms: float = 0.0
    status: str = "pending"
