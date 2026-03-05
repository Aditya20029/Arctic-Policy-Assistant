"""
Structured risk scoring for scenario analysis.

Computes an 8-dimension risk profile from assessments and cross-country conflicts.
Each dimension is scored 0.0–1.0 using weighted keyword analysis, confidence-aware
conflict aggregation, and structural signals (conflict count, cross-country tensions).

Dimensions: sovereignty, treaty, military, maritime, environmental, diplomatic, economic, cascade.

Upgrade (Tier 1.1): weighted keywords (high-signal terms score more), confidence-weighted
conflict aggregation (low-confidence CONFLICTs contribute less), and richer per-dimension
rationale strings.

Tier 1.2: Commander's intent / risk tolerance presets (conservative/balanced/aggressive)
with per-dimension traffic-light banding (green/amber/red) and DIME-FIL grouping.

Tier 1.3: Evidence-aware risk dampening (March 2026).
Each risk dimension gets a per-dimension evidence sufficiency profile. Dimensions with
weak evidence (DECLINE) are dampened so they don't show red when there's no real evidence
behind the claim. Principle: "Strong claims require strong evidence."
"""
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RiskBand(str, Enum):
    """Traffic-light band for a risk dimension under a given tolerance."""
    GREEN = "green"
    AMBER = "amber"
    RED = "red"


# ── Commander's Intent / Risk Tolerance Presets ──────────────────
# Each preset defines (t1, t2) thresholds:
#   score < t1 → GREEN,  t1 ≤ score < t2 → AMBER,  score ≥ t2 → RED
RISK_PRESETS: dict[str, dict] = {
    "conservative": {"t1": 0.25, "t2": 0.45, "label": "Conservative", "description": "Lower thresholds — flags risk early."},
    "balanced":     {"t1": 0.35, "t2": 0.55, "label": "Balanced",     "description": "Standard thresholds for routine planning."},
    "aggressive":   {"t1": 0.45, "t2": 0.65, "label": "Aggressive",   "description": "Higher tolerance — only flags severe risk."},
}

# ── DIME-FIL Dimension Grouping ────────────────────────────────
# Maps our 8 internal dimensions to DIME-FIL categories for display.
DIME_FIL_MAP: dict[str, dict[str, str]] = {
    "diplomatic":    {"dime_fil": "D", "label": "Diplomatic"},
    "cascade":       {"dime_fil": "I", "label": "Information / Cross-domain"},
    "military":      {"dime_fil": "M", "label": "Military"},
    "economic":      {"dime_fil": "E", "label": "Economic"},
    "sovereignty":   {"dime_fil": "L", "label": "Legal / Sovereignty"},
    "treaty":        {"dime_fil": "L", "label": "Legal / Treaty"},
    "maritime":      {"dime_fil": "L", "label": "Legal / Maritime"},
    "environmental": {"dime_fil": "E", "label": "Environmental"},
}


def _band_for_score(score: float, t1: float, t2: float) -> RiskBand:
    """Classify a score into a traffic-light band given thresholds."""
    if score < t1:
        return RiskBand.GREEN
    if score < t2:
        return RiskBand.AMBER
    return RiskBand.RED


def _overall_decision(bands: list[RiskBand], overall_score: float, t2: float) -> str:
    """Derive a Go / Caution / No-Go label from dimension bands."""
    red_count = sum(1 for b in bands if b == RiskBand.RED)
    amber_count = sum(1 for b in bands if b == RiskBand.AMBER)
    if red_count >= 2 or overall_score >= t2:
        return "NO-GO"
    if red_count >= 1 or amber_count >= 2 or overall_score >= (t2 + (t2 - 0.1)) / 2:
        return "CAUTION"
    return "GO"


def apply_thresholds(
    risk: "RiskProfile",
    preset: str = "balanced",
    custom_thresholds: dict[str, tuple[float, float]] | None = None,
    assessments: list[dict] | None = None,
    source_tiers: dict[str, int] | None = None,
) -> dict:
    """
    Apply commander's intent thresholds to a RiskProfile.

    Returns an enriched dict with:
    - All original risk fields
    - Per-dimension: band (green/amber/red), dime_fil group, top drivers
    - Per-dimension: evidence_sufficiency (FULL/QUALIFIED/DECLINE) + dampened_score
    - Overall: decision (GO/CAUTION/NO-GO), preset info, threshold values

    Evidence-Aware Dampening (Tier 1.3):
    If assessments are provided, per-dimension evidence profiles are computed.
    Dimensions with weak evidence (DECLINE) are dampened so they don't show red
    when there's no real evidence behind the claim.
    """
    p = RISK_PRESETS.get(preset, RISK_PRESETS["balanced"])
    default_t1, default_t2 = p["t1"], p["t2"]

    # Compute per-dimension evidence profiles if assessments provided
    dim_evidence: dict[str, dict] | None = None
    if assessments is not None:
        dim_evidence = compute_dimension_evidence_profiles(assessments, source_tiers)

    base = risk.to_dict()
    bands: list[RiskBand] = []

    for dim_dict in base["dimensions"]:
        name = dim_dict["name"]
        raw_score = dim_dict["score"]

        # ── Evidence-aware dampening ──
        if dim_evidence and name in dim_evidence:
            ev = dim_evidence[name]
            sufficiency = ev["sufficiency_state"]
            dampener = _EVIDENCE_DAMPENERS.get(sufficiency, 1.0)
            dampened_score = round(raw_score * dampener, 3)

            dim_dict["evidence_sufficiency"] = sufficiency
            dim_dict["evidence_dampener"] = dampener
            dim_dict["raw_score"] = raw_score
            dim_dict["score"] = dampened_score
            dim_dict["evidence_profile"] = {
                "relevant_assessments": ev["relevant_assessments"],
                "avg_confidence": ev["avg_confidence"],
                "tier1_citations": ev["tier1_citations"],
                "tier2_citations": ev["tier2_citations"],
                "unique_sources": ev["unique_sources"],
                "primary_authority_present": ev["primary_authority_present"],
            }
            score = dampened_score
        else:
            score = raw_score
            dim_dict["evidence_sufficiency"] = None
            dim_dict["evidence_dampener"] = 1.0
            dim_dict["raw_score"] = raw_score

        # Per-dimension custom thresholds or preset defaults
        if custom_thresholds and name in custom_thresholds:
            t1, t2 = custom_thresholds[name]
        else:
            t1, t2 = default_t1, default_t2

        band = _band_for_score(score, t1, t2)
        bands.append(band)

        dim_dict["band"] = band.value
        dim_dict["thresholds"] = {"t1": t1, "t2": t2}

        # DIME-FIL mapping
        mapping = DIME_FIL_MAP.get(name, {"dime_fil": "?", "label": name.capitalize()})
        dim_dict["dime_fil"] = mapping["dime_fil"]
        dim_dict["dime_fil_label"] = mapping["label"]

    # Recompute overall score if dampening was applied
    if dim_evidence:
        weights = _derive_weights(None)  # Use default weights for dampened recalc
        dampened_overall = sum(
            d["score"] * w for d, w in zip(base["dimensions"], weights)
        )
        base["overall_score"] = round(min(1.0, dampened_overall), 3)
        base["raw_overall_score"] = risk.overall_score

    # Overall decision
    overall_for_decision = base["overall_score"] if dim_evidence else risk.overall_score
    decision = _overall_decision(bands, overall_for_decision, default_t2)
    base["decision"] = decision
    base["risk_preset"] = {
        "name": preset,
        "label": p["label"],
        "description": p["description"],
        "t1": default_t1,
        "t2": default_t2,
    }

    # Top 2 risk drivers (highest scoring dimensions)
    sorted_dims = sorted(base["dimensions"], key=lambda d: d["score"], reverse=True)
    base["top_drivers"] = [
        {"name": d["name"], "score": d["score"], "band": d["band"]}
        for d in sorted_dims[:2]
    ]

    return base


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


# ── Weighted keyword sets per dimension ───────────────────────
# Each entry is (keyword, weight) where weight >= 1.0.
# High-signal / unambiguous terms get higher weights.
_SOVEREIGNTY_KW: list[tuple[str, float]] = [
    ("annexation", 2.0), ("occupation", 2.0), ("claim", 1.5),
    ("sovereignty", 1.5), ("sovereign", 1.5), ("jurisdiction", 1.5),
    ("territorial", 1.2), ("territory", 1.2), ("continental shelf", 1.2),
    ("baseline", 1.0), ("internal waters", 1.0), ("border", 1.0),
]
_TREATY_KW: list[tuple[str, float]] = [
    ("breach", 2.0), ("violat", 2.0), ("non-compliance", 2.0),
    ("unclos", 1.5), ("obligation", 1.5), ("binding", 1.5),
    ("treaty", 1.2), ("convention", 1.2), ("compliance", 1.2),
    ("protocol", 1.0), ("ratif", 1.0), ("signatory", 1.0),
    ("accession", 1.0), ("article", 0.8), ("agreement", 0.8),
]
_MILITARY_KW: list[tuple[str, float]] = [
    ("missile", 2.0), ("warship", 2.0), ("submarine", 2.0), ("weapon", 2.0),
    ("armed", 1.8), ("garrison", 1.5), ("deployment", 1.5),
    ("fonop", 1.5), ("freedom of navigation", 1.5),
    ("military", 1.2), ("naval", 1.2), ("navy", 1.2),
    ("defense", 1.0), ("defence", 1.0), ("exercise", 1.0),
    ("patrol", 1.0), ("icebreaker", 0.8), ("base", 0.8),
]
_MARITIME_KW: list[tuple[str, float]] = [
    ("strait", 2.0), ("exclusive economic zone", 1.8), ("eez", 1.8),
    ("nsr", 1.5), ("nwp", 1.5), ("sea route", 1.5),
    ("maritime", 1.2), ("navigation", 1.2), ("passage", 1.2),
    ("shipping", 1.0), ("vessel", 1.0), ("waterway", 1.0),
    ("port", 0.8), ("fishing", 0.8), ("continental shelf", 0.8),
]
_ENVIRONMENTAL_KW: list[tuple[str, float]] = [
    ("oil spill", 2.0), ("pollution", 1.8), ("methane", 1.5),
    ("permafrost", 1.5), ("emission", 1.2), ("climate", 1.2),
    ("conservation", 1.0), ("ecosystem", 1.0), ("biodiversity", 1.0),
    ("polar code", 1.0), ("protected area", 1.0),
    ("environment", 0.8), ("ice", 0.8),
]
_DIPLOMATIC_KW: list[tuple[str, float]] = [
    ("sanction", 2.0), ("expulsion", 2.0), ("protest", 1.5),
    ("tension", 1.5), ("ambassador", 1.5),
    ("diplomatic", 1.2), ("diplomacy", 1.2), ("alliance", 1.2),
    ("nato", 1.2), ("arctic council", 1.2), ("negotiation", 1.0),
    ("bilateral", 0.8), ("multilateral", 0.8), ("relationship", 0.8),
    ("cooperation", 0.6),
]
_ECONOMIC_KW: list[tuple[str, float]] = [
    ("embargo", 2.0), ("tariff", 1.8), ("supply chain", 1.5),
    ("investment", 1.2), ("trade", 1.2), ("revenue", 1.2),
    ("resource", 1.0), ("oil", 1.0), ("gas", 1.0), ("mineral", 1.0),
    ("economic", 0.8), ("infrastructure", 0.8), ("shipping lane", 0.8),
]
_CASCADE_KW: list[tuple[str, float]] = [
    ("chain reaction", 2.0), ("domino", 2.0), ("spillover", 1.8),
    ("retaliat", 1.8), ("destabili", 1.8), ("provocat", 1.5),
    ("escalat", 1.5), ("ripple", 1.2), ("precedent", 1.2),
    ("respond", 0.8), ("counter", 0.8), ("consequence", 0.8),
]


# ── Dimension keyword map (used by both scoring and evidence profiling) ──
_DIMENSION_KEYWORDS: dict[str, list[tuple[str, float]]] = {
    "sovereignty": _SOVEREIGNTY_KW,
    "treaty": _TREATY_KW,
    "military": _MILITARY_KW,
    "maritime": _MARITIME_KW,
    "environmental": _ENVIRONMENTAL_KW,
    "diplomatic": _DIPLOMATIC_KW,
    "economic": _ECONOMIC_KW,
    "cascade": _CASCADE_KW,
}


def _init_dimension_keywords() -> None:
    """Re-initialize dimension keywords if needed (e.g., after hot-reload)."""
    _DIMENSION_KEYWORDS.update({
        "sovereignty": _SOVEREIGNTY_KW,
        "treaty": _TREATY_KW,
        "military": _MILITARY_KW,
        "maritime": _MARITIME_KW,
        "environmental": _ENVIRONMENTAL_KW,
        "diplomatic": _DIPLOMATIC_KW,
        "economic": _ECONOMIC_KW,
        "cascade": _CASCADE_KW,
    })


# ── Per-dimension evidence sufficiency ──────────────────────

DimSufficiency = Literal["FULL", "QUALIFIED", "DECLINE"]

# Dampener multipliers per sufficiency state
_EVIDENCE_DAMPENERS: dict[str, float] = {
    "FULL": 1.0,       # No dampening — strong evidence
    "QUALIFIED": 0.85,  # Mild dampening — partial evidence
    "DECLINE": 0.60,    # Strong dampening — insufficient evidence
}


def _match_assessment_to_dimensions(
    assessment: dict,
    dim_keywords: dict[str, list[tuple[str, float]]],
) -> list[str]:
    """Return which dimensions an assessment is relevant to based on keyword overlap."""
    text = " ".join(
        str(assessment.get(k, "")) for k in ("objective_text", "reasoning", "evidence_quote")
    ).lower()
    if not text.strip():
        return []

    matches = []
    for dim_name, kw_list in dim_keywords.items():
        hits = sum(1 for kw, _ in kw_list if kw in text)
        if hits >= 2:  # Need at least 2 keyword hits to be considered relevant
            matches.append(dim_name)
    return matches


def compute_dimension_evidence_profiles(
    assessments: list[dict],
    source_tiers: dict[str, int] | None = None,
) -> dict[str, dict]:
    """
    Compute per-dimension evidence sufficiency profiles.

    For each of the 8 risk dimensions, aggregates:
    - relevant_assessments: count of SATISFIED/CONFLICT assessments matching that dimension
    - avg_confidence: mean confidence of relevant assessments
    - tier1_citations, tier2_citations: from cited sources
    - primary_authority_present: bool
    - sufficiency_state: FULL / QUALIFIED / DECLINE

    Returns: {dim_name: {relevant_assessments, avg_confidence, tier1, tier2, tier3,
              primary_authority, sufficiency_state, unique_sources}}
    """
    if not _DIMENSION_KEYWORDS:
        _init_dimension_keywords()

    source_tiers = source_tiers or {}
    profiles: dict[str, dict] = {}

    for dim_name in _DIMENSION_KEYWORDS:
        profiles[dim_name] = {
            "relevant_assessments": 0,
            "avg_confidence": 0.0,
            "tier1_citations": 0,
            "tier2_citations": 0,
            "tier3_citations": 0,
            "primary_authority_present": False,
            "unique_sources": 0,
            "evidence_quote_coverage": 0.0,
            "sufficiency_state": "DECLINE",
        }

    # Match each assessment to dimensions
    relevant = [a for a in assessments if a.get("verdict") in ("SATISFIED", "CONFLICT")]

    dim_assessments: dict[str, list[dict]] = {d: [] for d in _DIMENSION_KEYWORDS}
    for a in relevant:
        matched_dims = _match_assessment_to_dimensions(a, _DIMENSION_KEYWORDS)
        for d in matched_dims:
            dim_assessments[d].append(a)

    # Aggregate per dimension
    for dim_name, dim_asmts in dim_assessments.items():
        p = profiles[dim_name]
        p["relevant_assessments"] = len(dim_asmts)

        if not dim_asmts:
            continue

        # Average confidence
        confidences = [float(a.get("confidence", 0)) for a in dim_asmts]
        p["avg_confidence"] = round(sum(confidences) / len(confidences), 3)

        # Tier breakdown
        cited: set[str] = set()
        for a in dim_asmts:
            for sid in (a.get("citations") or []):
                cited.add(sid)
                tier = source_tiers.get(sid, 3)
                if tier <= 1:
                    p["tier1_citations"] += 1
                elif tier <= 2:
                    p["tier2_citations"] += 1
                else:
                    p["tier3_citations"] += 1

        p["unique_sources"] = len(cited)
        p["primary_authority_present"] = (p["tier1_citations"] + p["tier2_citations"]) > 0

        # Quote coverage
        with_quotes = sum(1 for a in dim_asmts if (a.get("evidence_quote") or "").strip())
        p["evidence_quote_coverage"] = round(with_quotes / len(dim_asmts), 2)

        # Derive sufficiency state
        if (p["primary_authority_present"]
                and p["avg_confidence"] >= 0.55
                and p["evidence_quote_coverage"] >= 0.5):
            p["sufficiency_state"] = "FULL"
        elif (p["avg_confidence"] >= 0.40
              or p["tier1_citations"] + p["tier2_citations"] >= 1):
            p["sufficiency_state"] = "QUALIFIED"
        else:
            p["sufficiency_state"] = "DECLINE"

    return profiles


def _weighted_keyword_score(text: str, keywords: list[tuple[str, float]]) -> float:
    """
    Score based on weighted word-boundary keyword matches. Returns 0.0–1.0.

    High-signal terms contribute more than generic terms.
    Sigmoid-like scaling provides diminishing returns after several hits.
    """
    if not text:
        return 0.0
    lower = text.lower()
    weight_sum = 0.0
    for kw, weight in keywords:
        matched = bool(re.search(r'\b' + re.escape(kw) + r'\b', lower))
        if matched:
            weight_sum += weight
    if weight_sum == 0.0:
        return 0.0
    # Sigmoid-like: saturates around weight_sum=6 (equivalent to ~4 unweighted hits)
    return min(1.0, weight_sum / (weight_sum + 4.0))


def _assessment_text(a: dict) -> str:
    """Extract searchable text from an assessment dict."""
    parts = []
    for key in ("objective_text", "reasoning", "evidence_quote"):
        v = a.get(key, "")
        if v:
            parts.append(str(v))
    return " ".join(parts)


def _confidence_weighted_text(assessments: list[dict]) -> str:
    """
    Build a text corpus from assessments weighted by confidence.

    High-confidence assessments repeat their text more times so that the
    keyword scorer is naturally pulled toward well-evidenced signals.
    Low-confidence assessments still contribute but with less weight.
    """
    parts = []
    for a in assessments:
        text = _assessment_text(a)
        if not text:
            continue
        confidence = float(a.get("confidence", 0.5))
        # Repeat text proportional to confidence (1×, 2×, or 3×)
        # confidence >= 0.8 → 3 repeats; 0.5–0.8 → 2 repeats; < 0.5 → 1 repeat
        repeats = 1 if confidence < 0.5 else (2 if confidence < 0.8 else 3)
        parts.extend([text] * repeats)
    return " ".join(parts)


def _dim_rationale(name: str, raw_score: float, hits_text: str, n_conflicts: int, n_satisfied: int) -> str:
    """Build a human-readable rationale string for a risk dimension."""
    level = "low"
    if raw_score >= 0.7:
        level = "high"
    elif raw_score >= 0.4:
        level = "moderate"
    return (
        f"{level.capitalize()} {name} risk signal "
        f"({n_conflicts} conflict{'s' if n_conflicts != 1 else ''}, "
        f"{n_satisfied} satisfied). {hits_text}"
    ).strip()


# Default dimension order: [sovereignty, treaty, military, maritime, environmental, diplomatic, economic, cascade]
_DEFAULT_WEIGHTS = [0.20, 0.15, 0.15, 0.10, 0.05, 0.15, 0.10, 0.10]

_DOMAIN_WEIGHTS: dict[str, list[float]] = {
    # maritime / naval: maritime + treaty dominate
    "maritime":    [0.15, 0.15, 0.12, 0.28, 0.05, 0.10, 0.05, 0.10],
    "naval":       [0.15, 0.15, 0.15, 0.25, 0.05, 0.10, 0.05, 0.10],
    # military / defense: military + sovereignty dominate
    "military":    [0.22, 0.12, 0.28, 0.10, 0.03, 0.12, 0.05, 0.08],
    "defense":     [0.22, 0.12, 0.28, 0.10, 0.03, 0.12, 0.05, 0.08],
    # economic / sanctions / trade: economic + diplomatic dominate
    "economic":    [0.10, 0.12, 0.05, 0.08, 0.03, 0.22, 0.30, 0.10],
    "sanctions":   [0.10, 0.12, 0.05, 0.08, 0.03, 0.22, 0.30, 0.10],
    "trade":       [0.10, 0.12, 0.05, 0.08, 0.03, 0.20, 0.32, 0.10],
    # environmental: environmental + treaty dominate
    "environmental": [0.10, 0.18, 0.05, 0.10, 0.37, 0.10, 0.05, 0.05],
    "climate":     [0.10, 0.18, 0.05, 0.08, 0.37, 0.10, 0.07, 0.05],
    # indigenous / cultural: diplomatic + sovereignty dominate
    "indigenous":  [0.22, 0.10, 0.04, 0.05, 0.12, 0.28, 0.12, 0.07],
    "cultural":    [0.22, 0.10, 0.04, 0.05, 0.10, 0.30, 0.12, 0.07],
    # legal / jurisdiction: treaty + sovereignty dominate
    "legal":       [0.25, 0.28, 0.08, 0.12, 0.05, 0.10, 0.07, 0.05],
    "jurisdiction":[0.25, 0.28, 0.08, 0.12, 0.05, 0.10, 0.07, 0.05],
    # diplomatic / political: diplomatic + cascade dominate
    "diplomatic":  [0.12, 0.12, 0.10, 0.08, 0.05, 0.32, 0.08, 0.13],
}


def _derive_weights(actions: list[dict] | None) -> list[float]:
    """Return dimension weights adapted to the dominant action domain."""
    if not actions:
        return _DEFAULT_WEIGHTS
    # Collect all domains from actions, lower-cased
    domains = set()
    for a in actions:
        d = (a.get("domain") or "").lower().strip()
        if d:
            domains.add(d)
    # Find first matching domain key (most specific wins)
    for d in domains:
        for key, w in _DOMAIN_WEIGHTS.items():
            if key in d:
                return w
    return _DEFAULT_WEIGHTS


def compute_risk(
    assessments: list[dict],
    cross_country_impacts: list[dict],
    scenario_text: str = "",
    actions: list[dict] | None = None,
) -> RiskProfile:
    """
    Compute structured risk profile from assessments and cross-country impacts.

    Args:
        assessments: list of assessment dicts (with verdict, confidence, etc.)
        cross_country_impacts: list of cross-country impact dicts
        scenario_text: original scenario for keyword scanning

    Tier 1.1 upgrades:
    - Weighted keywords: high-signal terms score more than generic terms
    - Confidence-weighted text corpus: high-confidence CONFLICTs dominate signal
    - Per-dimension rationale strings describing what drove the score
    - Structural conflict-count boost capped more conservatively
    """
    # Separate by verdict
    conflicts = [a for a in assessments if a.get("verdict") == "CONFLICT"]
    satisfied = [a for a in assessments if a.get("verdict") == "SATISFIED"]
    uncertain = [a for a in assessments if a.get("verdict") in ("UNCERTAIN", "INSUFFICIENT_EVIDENCE")]

    # Confidence-weighted text corpus for conflict + uncertain assessments
    # SATISFIED assessments indicate alignment, not risk — excluded from risk_text
    conflict_risk_text = _confidence_weighted_text(conflicts)
    uncertain_risk_text = _confidence_weighted_text(uncertain)
    conflict_only_text = _confidence_weighted_text(conflicts)  # for economic dim

    # Full risk text includes scenario for baseline signal
    risk_text = " ".join([conflict_risk_text, uncertain_risk_text, scenario_text])

    # De-escalation signal: high satisfied count relative to conflicts
    # Use a floor of 0.3 so that scenarios with only keyword signal (no assessments)
    # still register risk, while conflicts amplify toward 1.0.
    total_assessed = len(conflicts) + len(satisfied)
    if total_assessed == 0:
        # No assessments at all — rely purely on keyword signal from scenario text
        conflict_dampener = 0.5
    else:
        conflict_ratio = len(conflicts) / total_assessed
        # Floor of 0.3 (pure satisfied) up to 1.0 (all conflicts)
        conflict_dampener = 0.3 + 0.7 * conflict_ratio

    # Average confidence of conflicts (0 if none) — used to calibrate structural boost
    avg_conflict_conf = (
        sum(float(a.get("confidence", 0.5)) for a in conflicts) / len(conflicts)
        if conflicts else 0.0
    )

    n_conflicts = len(conflicts)
    n_satisfied = len(satisfied)
    n_cross = len(cross_country_impacts)
    dims: list[RiskDimension] = []

    def _score(kw_set, text, extra_boost=0.0):
        raw = _weighted_keyword_score(text, kw_set) * conflict_dampener
        return min(1.0, raw + extra_boost)

    # 1. Sovereignty
    sov_raw = _weighted_keyword_score(risk_text, _SOVEREIGNTY_KW)
    sov = _score(_SOVEREIGNTY_KW, risk_text)
    dims.append(RiskDimension(
        name="sovereignty", score=sov,
        rationale=_dim_rationale("sovereignty", sov_raw, "", n_conflicts, n_satisfied),
    ))

    # 2. Treaty
    treaty_raw = _weighted_keyword_score(risk_text, _TREATY_KW)
    treaty = _score(_TREATY_KW, risk_text)
    dims.append(RiskDimension(
        name="treaty", score=treaty,
        rationale=_dim_rationale("treaty", treaty_raw, "", n_conflicts, n_satisfied),
    ))

    # 3. Military
    mil_raw = _weighted_keyword_score(risk_text, _MILITARY_KW)
    mil = _score(_MILITARY_KW, risk_text)
    dims.append(RiskDimension(
        name="military", score=mil,
        rationale=_dim_rationale("military", mil_raw, "", n_conflicts, n_satisfied),
    ))

    # 4. Maritime
    mar_raw = _weighted_keyword_score(risk_text, _MARITIME_KW)
    mar = _score(_MARITIME_KW, risk_text)
    dims.append(RiskDimension(
        name="maritime", score=mar,
        rationale=_dim_rationale("maritime", mar_raw, "", n_conflicts, n_satisfied),
    ))

    # 5. Environmental
    env_raw = _weighted_keyword_score(risk_text, _ENVIRONMENTAL_KW)
    env = _score(_ENVIRONMENTAL_KW, risk_text)
    dims.append(RiskDimension(
        name="environmental", score=env,
        rationale=_dim_rationale("environmental", env_raw, "", n_conflicts, n_satisfied),
    ))

    # 6. Diplomatic — additionally boosted by cross-country tension count
    dip_raw = _weighted_keyword_score(risk_text, _DIPLOMATIC_KW)
    cross_boost = min(0.30, 0.10 * n_cross)  # cap cross-country boost at +0.30
    dip = _score(_DIPLOMATIC_KW, risk_text, extra_boost=cross_boost)
    cross_note = f"{n_cross} cross-country tension(s) detected." if n_cross else ""
    dims.append(RiskDimension(
        name="diplomatic", score=dip,
        rationale=_dim_rationale("diplomatic", dip_raw, cross_note, n_conflicts, n_satisfied),
    ))

    # 7. Economic — only from confidence-weighted conflict/uncertain text (not scenario freetext)
    econ_raw = _weighted_keyword_score(
        conflict_only_text + " " + _confidence_weighted_text(uncertain),
        _ECONOMIC_KW,
    )
    econ = min(1.0, econ_raw * conflict_dampener)
    dims.append(RiskDimension(
        name="economic", score=econ,
        rationale=_dim_rationale("economic", econ_raw, "", n_conflicts, n_satisfied),
    ))

    # 8. Cascade — boosted when multiple cross-country conflicts present
    cas_raw = _weighted_keyword_score(risk_text, _CASCADE_KW)
    cascade_boost = 0.25 if n_cross >= 2 else (0.10 if n_cross == 1 else 0.0)
    cascade = _score(_CASCADE_KW, risk_text, extra_boost=cascade_boost)
    cas_note = f"Multi-country cascade risk: {n_cross} cross-country impact(s)." if n_cross else ""
    dims.append(RiskDimension(
        name="cascade", score=cascade,
        rationale=_dim_rationale("cascade", cas_raw, cas_note, n_conflicts, n_satisfied),
    ))

    # Weighted overall score — adaptive to action domains
    weights = _derive_weights(actions)
    overall_score = sum(d.score * w for d, w in zip(dims, weights))

    # Structural boost: scale by average conflict confidence so low-confidence
    # conflicts contribute less to the structural signal
    if n_conflicts > 0:
        # Cap contribution: each conflict adds at most 0.04 (scaled by avg confidence)
        overall_score = min(1.0, overall_score + 0.04 * n_conflicts * avg_conflict_conf)
    if n_cross > 0:
        overall_score = min(1.0, overall_score + 0.05 * n_cross)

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
        note = "No conflicts detected; risk based on keyword analysis of scenario text only."
    elif avg_conflict_conf < 0.5:
        note = f"Low average confidence ({avg_conflict_conf:.2f}) across conflict assessments; risk may be overstated."
    elif n_conflicts >= 3 and avg_conflict_conf >= 0.8:
        note = f"{n_conflicts} high-confidence conflicts detected."
    else:
        note = ""

    return RiskProfile(
        overall=level,
        overall_score=overall_score,
        dimensions=dims,
        calibration_note=note,
    )
