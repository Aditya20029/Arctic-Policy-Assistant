"""
Structured risk scoring for scenario analysis.

Computes an 8-dimension risk profile from assessments and cross-country conflicts.
Each dimension is scored 0.0–1.0 using weighted keyword analysis, confidence-aware
conflict aggregation, and structural signals (conflict count, cross-country tensions).

Dimensions: sovereignty, treaty, military, maritime, environmental, diplomatic, economic, cascade.

Upgrade (Tier 1.1): weighted keywords (high-signal terms score more), confidence-weighted
conflict aggregation (low-confidence CONFLICTs contribute less), and richer per-dimension
rationale strings.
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
