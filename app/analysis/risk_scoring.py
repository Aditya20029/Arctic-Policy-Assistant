"""
Structured risk scoring for scenario analysis.

Computes an 8-dimension risk profile from assessments and cross-country conflicts.
Each dimension is scored 0.0–1.0 based on keyword analysis of conflict assessments
plus structural signals (conflict count, cross-country tensions).

Dimensions: sovereignty, treaty, military, maritime, environmental, diplomatic, economic, cascade.
"""
import re
from dataclasses import dataclass, field
from enum import Enum


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass
class RiskDimension:
    name: str
    score: float  # 0.0–1.0
    rationale: str = ""


@dataclass
class RiskProfile:
    overall: RiskLevel
    overall_score: float
    dimensions: list[RiskDimension] = field(default_factory=list)
    calibration_note: str = ""

    def to_dict(self) -> dict:
        return {
            "overall": self.overall.value,
            "overall_score": round(self.overall_score, 3),
            "dimensions": [
                {"name": d.name, "score": round(d.score, 3), "rationale": d.rationale}
                for d in self.dimensions
            ],
            "calibration_note": self.calibration_note,
        }


# ── Keyword sets per dimension ────────────────────────────────
_SOVEREIGNTY_KW = [
    "sovereignty", "sovereign", "territorial", "territory", "border",
    "claim", "jurisdiction", "annexation", "occupation", "continental shelf",
    "baseline", "internal waters",
]
_TREATY_KW = [
    "treaty", "convention", "unclos", "agreement", "protocol", "ratif",
    "signatory", "accession", "article", "obligation", "binding",
    "compliance", "breach", "violat",
]
_MILITARY_KW = [
    "military", "naval", "navy", "defense", "defence", "armed",
    "weapon", "missile", "submarine", "warship", "deployment",
    "exercise", "patrol", "icebreaker", "base", "garrison",
    "fonop", "freedom of navigation",
]
_MARITIME_KW = [
    "maritime", "shipping", "vessel", "navigation", "passage",
    "sea route", "nsr", "nwp", "port", "strait", "waterway",
    "exclusive economic zone", "eez", "fishing", "continental shelf",
]
_ENVIRONMENTAL_KW = [
    "environment", "climate", "emission", "pollution", "oil spill",
    "conservation", "ecosystem", "biodiversity", "protected area",
    "polar code", "ice", "permafrost", "methane",
]
_DIPLOMATIC_KW = [
    "diplomatic", "diplomacy", "sanction", "bilateral", "multilateral",
    "alliance", "nato", "arctic council", "negotiation", "tension",
    "protest", "ambassador", "relationship", "cooperation",
]
_ECONOMIC_KW = [
    "economic", "trade", "resource", "oil", "gas", "mineral",
    "investment", "infrastructure", "supply chain", "shipping lane",
    "tariff", "embargo", "revenue",
]
_CASCADE_KW = [
    "escalat", "retaliat", "respond", "counter", "consequence",
    "chain reaction", "spillover", "domino", "ripple", "precedent",
    "provocat", "destabili",
]


def _word_boundary_score(text: str, keywords: list[str]) -> float:
    """Score based on word-boundary keyword matches. Returns 0.0–1.0."""
    if not text:
        return 0.0
    lower = text.lower()
    hits = 0
    for kw in keywords:
        # Use word boundary for single words, substring for multi-word phrases
        if " " in kw:
            if kw in lower:
                hits += 1
        else:
            if re.search(r'\b' + re.escape(kw), lower):
                hits += 1
    # Sigmoid-like scaling: diminishing returns after ~4 hits
    if hits == 0:
        return 0.0
    return min(1.0, hits / (hits + 3.0))


def _assessment_text(a: dict) -> str:
    """Extract searchable text from an assessment dict."""
    parts = []
    for key in ("objective_text", "reasoning", "evidence_quote"):
        v = a.get(key, "")
        if v:
            parts.append(str(v))
    return " ".join(parts)


def compute_risk(
    assessments: list[dict],
    cross_country_impacts: list[dict],
    scenario_text: str = "",
) -> RiskProfile:
    """
    Compute structured risk profile from assessments and cross-country impacts.

    Args:
        assessments: list of assessment dicts (with verdict, confidence, etc.)
        cross_country_impacts: list of cross-country impact dicts
        scenario_text: original scenario for keyword scanning
    """
    # Separate by verdict
    conflicts = [a for a in assessments if a.get("verdict") == "CONFLICT"]
    satisfied = [a for a in assessments if a.get("verdict") == "SATISFIED"]
    uncertain = [a for a in assessments if a.get("verdict") in ("UNCERTAIN", "INSUFFICIENT_EVIDENCE")]

    # Build combined text for keyword scanning — ONLY from conflicts and uncertain
    # SATISFIED assessments indicate alignment, not risk
    conflict_texts = [_assessment_text(a) for a in conflicts]
    uncertain_texts = [_assessment_text(a) for a in uncertain]
    satisfied_texts = [_assessment_text(a) for a in satisfied]

    # Risk text: conflicts + uncertain + scenario (NOT satisfied — those reduce risk)
    risk_text = " ".join(conflict_texts + uncertain_texts + [scenario_text])
    # De-escalation signal: high satisfied count relative to conflicts
    conflict_ratio = len(conflicts) / max(len(conflicts) + len(satisfied), 1)

    dims: list[RiskDimension] = []

    # 1. Sovereignty — weighted by conflict ratio
    sov = _word_boundary_score(risk_text, _SOVEREIGNTY_KW) * (0.3 + 0.7 * conflict_ratio)
    dims.append(RiskDimension(name="sovereignty", score=min(1.0, sov),
                              rationale=f"{len(conflicts)} conflicts, {len(satisfied)} satisfied"))

    # 2. Treaty
    treaty = _word_boundary_score(risk_text, _TREATY_KW) * (0.3 + 0.7 * conflict_ratio)
    dims.append(RiskDimension(name="treaty", score=min(1.0, treaty)))

    # 3. Military
    mil = _word_boundary_score(risk_text, _MILITARY_KW) * (0.3 + 0.7 * conflict_ratio)
    dims.append(RiskDimension(name="military", score=min(1.0, mil)))

    # 4. Maritime
    mar = _word_boundary_score(risk_text, _MARITIME_KW) * (0.3 + 0.7 * conflict_ratio)
    dims.append(RiskDimension(name="maritime", score=min(1.0, mar)))

    # 5. Environmental
    env = _word_boundary_score(risk_text, _ENVIRONMENTAL_KW) * (0.3 + 0.7 * conflict_ratio)
    dims.append(RiskDimension(name="environmental", score=min(1.0, env)))

    # 6. Diplomatic — boosted by cross-country tension count
    n_cross = len(cross_country_impacts)
    dip = _word_boundary_score(risk_text, _DIPLOMATIC_KW) * (0.3 + 0.7 * conflict_ratio)
    if n_cross > 0:
        dip = min(1.0, dip + 0.15 * n_cross)
    dims.append(RiskDimension(name="diplomatic", score=min(1.0, dip)))

    # 7. Economic — only from conflict/uncertain text
    econ = _word_boundary_score(" ".join(conflict_texts + uncertain_texts), _ECONOMIC_KW)
    dims.append(RiskDimension(name="economic", score=econ))

    # 8. Cascade
    cascade = _word_boundary_score(risk_text, _CASCADE_KW) * (0.3 + 0.7 * conflict_ratio)
    if n_cross >= 2:
        cascade = min(1.0, cascade + 0.2)
    dims.append(RiskDimension(name="cascade", score=min(1.0, cascade)))

    # Weighted overall score
    weights = [0.20, 0.15, 0.15, 0.10, 0.05, 0.15, 0.10, 0.10]
    overall_score = sum(d.score * w for d, w in zip(dims, weights))

    # Conflict-count boost: structural signal beyond keywords
    n_conflicts = len(conflicts)
    if n_conflicts > 0:
        overall_score = min(1.0, overall_score + 0.05 * n_conflicts)
    if n_cross > 0:
        overall_score = min(1.0, overall_score + 0.06 * n_cross)

    # Classify
    high_dims = sum(1 for d in dims if d.score >= 0.7)
    if overall_score >= 0.65 and high_dims >= 2:
        level = RiskLevel.CRITICAL
    elif overall_score >= 0.55:
        level = RiskLevel.HIGH
    elif overall_score >= 0.30:
        level = RiskLevel.MEDIUM
    else:
        level = RiskLevel.LOW

    # Calibration note
    if n_conflicts == 0:
        note = "No conflicts detected; risk based on keyword analysis only."
    elif all(a.get("confidence", 0) < 0.5 for a in conflicts):
        note = "Low confidence across all conflict assessments."
    else:
        note = ""

    return RiskProfile(
        overall=level,
        overall_score=overall_score,
        dimensions=dims,
        calibration_note=note,
    )
