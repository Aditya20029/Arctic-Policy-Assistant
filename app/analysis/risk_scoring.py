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

Phase 3.5: Structured signal integration (March 2026).
Incorporates structured action fields (target, instrument, timeframe) from Phase 3.1 parser,
contradiction types from Phase 3.2 conflict detection, and legal instrument citations from
conflicts to produce more nuanced per-dimension risk boosts.
"""

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal

log = logging.getLogger(__name__)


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
# Each preset controls THREE aspects of risk analysis:
#
# 1. BANDING THRESHOLDS (t1, t2):
#    score < t1 → GREEN,  t1 ≤ score < t2 → AMBER,  score ≥ t2 → RED
#
# 2. CONFLICT AMPLIFIER (conflict_weight):
#    Multiplier on the conflict-ratio dampener. Higher values amplify
#    conflict signals — conservative analysts see conflicts as more significant.
#    Range: 0.8 (aggressive) to 1.3 (conservative). Default: 1.0 (balanced).
#
# 3. EVIDENCE DAMPENING POLICY (evidence_dampening):
#    How much to reduce scores when evidence is weak.
#    Conservative: dampen LESS (assume risk until proven safe — "absence of
#    evidence is not evidence of absence").
#    Aggressive: dampen MORE (only flag risk with strong evidence backing).
#
# WHEN TO USE EACH PRESET:
#   Conservative — Use when advising a cautious commander, during crisis
#     escalation, for high-stakes operations (FONOP, enforcement), or when
#     consequences of underestimating risk are severe. Flags more amber/red.
#   Balanced — Standard for routine strategic planning, policy analysis,
#     and most capstone evaluation scenarios. Default.
#   Aggressive — Use for permissive operations, when commander has high
#     risk appetite, or when filtering noise to focus on genuinely severe
#     threats. Fewer amber/red flags, higher bar for concern.
#
RISK_PRESETS: dict[str, dict] = {
    "conservative": {
        "t1": 0.25,
        "t2": 0.45,
        "label": "Conservative",
        "description": "Flags risk early. Use for high-stakes operations or cautious commanders. Assumes risk when evidence is thin.",
        "conflict_weight": 1.3,  # Amplify conflict signals — 30% louder
        "evidence_dampening": {  # Dampen LESS — thin evidence still flags risk ("absence of evidence ≠ evidence of absence")
            "FULL": 1.0,  # Strong evidence: full score
            "QUALIFIED": 0.85,  # Partial evidence: 15% reduction (was 8% — too lenient, allowed noise through)
            "DECLINE": 0.65,  # Insufficient evidence: 35% reduction (was 20% — strengthened to reduce weak-evidence noise)
        },
    },
    "balanced": {
        "t1": 0.35,
        "t2": 0.60,
        "label": "Balanced",
        "description": "Standard thresholds for routine planning. Balances signal strength with evidence quality.",
        "conflict_weight": 1.0,  # Standard — no amplification or suppression
        "evidence_dampening": {  # Moderate — balances signal strength with evidence quality
            "FULL": 1.0,  # Strong evidence: full score
            "QUALIFIED": 0.85,  # Partial evidence: 15% reduction
            "DECLINE": 0.60,  # Insufficient evidence: 40% reduction (significant but doesn't zero out)
        },
    },
    "aggressive": {
        "t1": 0.45,
        "t2": 0.65,
        "label": "Aggressive",
        "description": "High false-negative tolerance. Only flags severe risk with strong evidence. "
        "Use for permissive operations or when filtering noise to focus on genuinely severe threats. "
        "WARNING: may understate emerging disputes or diplomatic escalation with thin evidence.",
        "conflict_weight": 0.9,  # Mild reduction — 0.8 was too forgiving per reviewer feedback
        "evidence_dampening": {  # Dampen MORE — weak evidence → lower scores
            "FULL": 1.0,  # Strong evidence: full score (no dampening)
            "QUALIFIED": 0.75,  # Partial evidence: 25% reduction (dimension has some support but gaps)
            "DECLINE": 0.45,  # Insufficient evidence: 55% reduction (score based on keywords, not real evidence)
        },
    },
}

# ── DIME-FIL Dimension Grouping ────────────────────────────────
# Maps our 8 internal dimensions to DIME-FIL categories for display.
DIME_FIL_MAP: dict[str, dict[str, str]] = {
    "diplomatic": {"dime_fil": "D", "label": "Diplomatic"},
    "cascade": {"dime_fil": "I", "label": "Information / Cross-domain"},
    "military": {"dime_fil": "M", "label": "Military"},
    "economic": {"dime_fil": "E", "label": "Economic"},
    "sovereignty": {"dime_fil": "L", "label": "Legal / Sovereignty"},
    "treaty": {"dime_fil": "L", "label": "Legal / Treaty"},
    "maritime": {"dime_fil": "L", "label": "Legal / Maritime"},
    "environmental": {"dime_fil": "E", "label": "Environmental"},
}


def _band_for_score(score: float, t1: float, t2: float) -> RiskBand:
    """Classify a score into a traffic-light band given thresholds."""
    if score < t1:
        return RiskBand.GREEN
    if score < t2:
        return RiskBand.AMBER
    return RiskBand.RED


def _overall_decision(
    bands: list[RiskBand],
    overall_score: float,
    t2: float,
    has_evidence_gaps: bool = False,
) -> str:
    """Derive a Go / Caution / No-Go label from dimension bands.

    When evidence gaps exist, a plain GO is upgraded to CONDITIONAL GO
    to signal that the green-light depends on unverified predicates.
    """
    red_count = sum(1 for b in bands if b == RiskBand.RED)
    amber_count = sum(1 for b in bands if b == RiskBand.AMBER)
    if red_count >= 2 or overall_score >= t2:
        return "NO-GO"
    if red_count >= 1 or amber_count >= 1 or overall_score >= (t2 + (t2 - 0.1)) / 2:
        return "CAUTION"
    if has_evidence_gaps:
        return "CONDITIONAL GO"
    return "GO"


def _level_for_score_and_bands(
    overall_score: float,
    bands: list[RiskBand],
    t1: float,
    t2: float,
) -> RiskLevel:
    """Translate visible score/bands into the public low/medium/high label."""
    red_count = sum(1 for b in bands if b == RiskBand.RED)
    amber_count = sum(1 for b in bands if b == RiskBand.AMBER)
    if overall_score >= 0.65 and red_count >= 2:
        return RiskLevel.CRITICAL
    if red_count >= 2 or overall_score >= t2:
        return RiskLevel.HIGH
    if red_count >= 1 or amber_count >= 1 or overall_score >= t1:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def calibrate_risk_result(risk_result: dict) -> dict:
    """Keep risk label, bands, decision, and top drivers mutually consistent.

    The scoring pipeline can dampen weakly evidenced dimensions and the optional
    LLM correction can further adjust dimension scores. This pass makes the
    user-facing label follow the displayed score/bands while preserving raw
    signal fields for auditability.
    """
    dims = risk_result.get("dimensions") or []
    preset = risk_result.get("risk_preset") or {}
    default_t1 = float(preset.get("t1", RISK_PRESETS["balanced"]["t1"]))
    default_t2 = float(preset.get("t2", RISK_PRESETS["balanced"]["t2"]))

    bands: list[RiskBand] = []
    raw_bands: list[RiskBand] = []
    for dim in dims:
        thresholds = dim.get("thresholds") or {}
        t1 = float(thresholds.get("t1", default_t1))
        t2 = float(thresholds.get("t2", default_t2))
        score = float(dim.get("score", 0.0) or 0.0)
        raw_score = float(dim.get("raw_score", score) or 0.0)
        band = _band_for_score(score, t1, t2)
        raw_band = _band_for_score(raw_score, t1, t2)
        dim["band"] = band.value
        bands.append(band)
        raw_bands.append(raw_band)

    score = float(risk_result.get("overall_score", 0.0) or 0.0)
    raw_score = float(risk_result.get("raw_overall_score", score) or 0.0)
    prior_overall = str(risk_result.get("overall") or "")
    prior_decision = str(risk_result.get("decision") or "")
    level = _level_for_score_and_bands(score, bands, default_t1, default_t2)
    raw_level = _level_for_score_and_bands(raw_score, raw_bands, default_t1, default_t2)

    risk_result["overall"] = level.value
    if "raw_overall_score" in risk_result:
        risk_result["raw_overall_level"] = raw_level.value

    has_evidence_gaps = prior_decision == "CONDITIONAL GO"
    risk_result["decision"] = _overall_decision(
        bands, score, default_t2, has_evidence_gaps=has_evidence_gaps
    )

    if dims:
        sorted_dims = sorted(dims, key=lambda d: d.get("score", 0.0), reverse=True)
        risk_result["top_drivers"] = [
            {
                "name": d["name"],
                "score": d["score"],
                "band": d.get("band", "green"),
            }
            for d in sorted_dims[:2]
        ]

    if "raw_overall_score" in risk_result and raw_level != level:
        note = (
            f"Displayed label follows the evidence-adjusted score and dimension bands; "
            f"raw signal was {raw_level.value} ({raw_score:.3f})."
        )
        existing = (risk_result.get("calibration_note") or "").strip()
        if note not in existing:
            risk_result["calibration_note"] = (
                f"{existing} {note}".strip() if existing else note
            )
    elif prior_overall and prior_overall in {r.value for r in RiskLevel} and prior_overall != level.value:
        note = (
            f"Risk label recalibrated from {prior_overall} to {level.value} "
            "to match the corrected score and dimension bands."
        )
        existing = (risk_result.get("calibration_note") or "").strip()
        if note not in existing:
            risk_result["calibration_note"] = (
                f"{existing} {note}".strip() if existing else note
            )

    return risk_result


def apply_thresholds(
    risk: "RiskProfile",
    preset: str = "balanced",
    custom_thresholds: dict[str, tuple[float, float]] | None = None,
    assessments: list[dict] | None = None,
    source_tiers: dict[str, int] | None = None,
    actions: list[dict] | None = None,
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

    # Use preset-specific evidence dampening (not static _EVIDENCE_DAMPENERS)
    _preset_dampeners = p.get("evidence_dampening", _EVIDENCE_DAMPENERS)

    # Compute per-dimension evidence profiles if assessments provided
    dim_evidence: dict[str, dict] | None = None
    if assessments is not None:
        dim_evidence = compute_dimension_evidence_profiles(assessments, source_tiers)

    base = risk.to_dict()
    bands: list[RiskBand] = []
    # Raw-score bands used for decision logic so bands and overall_score
    # are consistent (both from raw scores) in _overall_decision().
    raw_bands: list[RiskBand] = []

    for dim_dict in base["dimensions"]:
        name = dim_dict["name"]
        raw_score = dim_dict["score"]

        # Per-dimension custom thresholds or preset defaults
        if custom_thresholds and name in custom_thresholds:
            t1, t2 = custom_thresholds[name]
        else:
            t1, t2 = default_t1, default_t2

        # Always compute the raw-score band for decision consistency
        raw_bands.append(_band_for_score(raw_score, t1, t2))

        # ── Evidence-aware dampening (preset-sensitive) ──
        if dim_evidence and name in dim_evidence:
            ev = dim_evidence[name]
            sufficiency = ev["sufficiency_state"]
            dampener = _preset_dampeners.get(sufficiency, 1.0)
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

        band = _band_for_score(score, t1, t2)
        bands.append(band)

        dim_dict["band"] = band.value
        dim_dict["thresholds"] = {"t1": t1, "t2": t2}

        # DIME-FIL mapping
        mapping = DIME_FIL_MAP.get(name, {"dime_fil": "?", "label": name.capitalize()})
        dim_dict["dime_fil"] = mapping["dime_fil"]
        dim_dict["dime_fil_label"] = mapping["label"]

    # Recompute overall score AND label if dampening was applied
    if dim_evidence:
        weights = _derive_weights(actions)  # Preserve action-adaptive weights
        dampened_overall = sum(
            d["score"] * w for d, w in zip(base["dimensions"], weights)
        )

        # ── Dampening floor ──
        # Prevent overcorrection: dampened score can't drop below 50% of raw.
        # Without this, scenarios with 4-5 DECLINE dimensions collapse to green
        # even when 2-3 dimensions have real signal (e.g., raw=0.60 → dampened=0.15).
        _raw = risk.overall_score
        _floor = _raw * 0.50
        if dampened_overall < _floor and _raw > 0.0:
            log.info(
                "Risk dampening floor applied: dampened=%.3f < floor=%.3f (50%% of raw=%.3f)",
                dampened_overall,
                _floor,
                _raw,
            )
            dampened_overall = _floor

        base["overall_score"] = round(min(1.0, dampened_overall), 3)
        base["raw_overall_score"] = risk.overall_score

        # Preserve the raw signal for auditability, but keep the public label
        # aligned with the evidence-adjusted score and displayed dimensions.
        base["raw_overall_level"] = _level_for_score_and_bands(
            risk.overall_score, raw_bands, default_t1, default_t2
        ).value
        base["overall"] = _level_for_score_and_bands(
            base["overall_score"], bands, default_t1, default_t2
        ).value

        # Evidence confidence: how much of the raw score is backed by strong evidence
        _full_count = sum(
            1 for d in base["dimensions"] if d.get("evidence_sufficiency") == "FULL"
        )
        _total_dims = len(base["dimensions"])
        _confidence_ratio = _full_count / _total_dims if _total_dims > 0 else 0

        base["evidence_confidence"] = {
            "level": "HIGH"
            if _confidence_ratio >= 0.75
            else ("MODERATE" if _confidence_ratio >= 0.5 else "LOW"),
            "full_evidence_dimensions": _full_count,
            "total_dimensions": _total_dims,
            "dampened_score": base["overall_score"],
            "note": (
                f"Risk assessment based on raw evidence signal. "
                f"{_full_count}/{_total_dims} dimensions have full evidence support. "
                f"Dampened score ({base['overall_score']}) reflects evidence-weighted adjustment."
            ),
        }

        if (
            base["overall"]
            != _band_for_score(base["overall_score"], default_t1, default_t2).value
        ):
            base["calibration_note"] = (
                f"Overall label reflects raw risk signal ({round(risk.overall_score, 3)}). "
                f"Evidence-dampened score is {base['overall_score']} "
                f"({_full_count}/{_total_dims} dimensions fully evidenced)."
            )

    # Overall decision — detect evidence gaps from DECLINE sufficiency or high INSUFFICIENT rate.
    # Detect genuine evidence gaps (not timeout/placeholder artifacts).
    # A gap exists when a dimension that SCORED above green has DECLINE
    # evidence — i.e., the system is claiming risk it can't back up.
    # Dimensions with zero raw score are uninvolved, not gapped.
    _has_gaps = False
    if dim_evidence:
        # Only flag gaps for dimensions that actually have risk signal
        # (raw_score > 0) but lack evidence backing (DECLINE).
        _active_decline_count = sum(
            1
            for dim_dict in base["dimensions"]
            if dim_dict.get("raw_score", 0) > 0.05
            and dim_evidence.get(dim_dict["name"], {}).get("sufficiency_state")
            == "DECLINE"
        )
        _has_gaps = _active_decline_count >= 1
    if assessments:
        insuf_count = sum(
            1
            for a in assessments
            if a.get("verdict") == "INSUFFICIENT_EVIDENCE"
            and not a.get("_timeout")
            and not a.get("_floor_placeholder")
        )
        _has_gaps = _has_gaps or (insuf_count >= 3)

    # Decision follows the same evidence-adjusted bands/score shown to users.
    # Raw signal remains visible through raw_overall_score/raw_overall_level.
    overall_for_decision = base.get("overall_score", risk.overall_score)
    decision = _overall_decision(
        bands, overall_for_decision, default_t2, has_evidence_gaps=_has_gaps
    )
    base["decision"] = decision
    base["risk_preset"] = {
        "name": preset,
        "label": p["label"],
        "description": p["description"],
        "t1": default_t1,
        "t2": default_t2,
    }

    # ── Contested issue badge ──
    # Persists even when overall decision is GO/green (especially important in aggressive mode).
    # Detects: conflicts exist, diplomatic/treaty/sovereignty dimensions have signal, or cross-impacts present.
    _has_conflicts = assessments and any(
        a.get("verdict") == "CONFLICT" for a in assessments
    )
    _disputed_dims = [
        d
        for d in base["dimensions"]
        if d["name"] in ("diplomatic", "treaty", "sovereignty")
        and d.get("raw_score", d["score"]) > 0.15
    ]
    _is_contested = bool(_has_conflicts or _disputed_dims)
    base["contested_issues"] = {
        "has_contested_issues": _is_contested,
        "conflict_count": sum(
            1 for a in (assessments or []) if a.get("verdict") == "CONFLICT"
        ),
        "disputed_dimensions": [d["name"] for d in _disputed_dims],
        "note": (
            "Active legal/diplomatic dispute detected. Even if overall risk is rated low, "
            "contested issues require attention and should not be dismissed based on risk score alone."
            if _is_contested
            else ""
        ),
    }

    # ── Contested-issue risk floor ──
    # When the assessment identifies active disputes (CONFLICT verdicts or
    # elevated sovereignty/diplomatic/treaty dimensions), the overall score
    # should not be so low that it reads as dismissive. A GREEN 8% label
    # alongside prose describing real sovereignty tension is not credible.
    if _is_contested:
        _contested_floor = 0.25
        if base["overall_score"] < _contested_floor:
            log.info(
                "Contested-issue floor: overall_score %.3f → %.3f (contested issues present)",
                base["overall_score"],
                _contested_floor,
            )
            base["overall_score"] = _contested_floor
        if "raw_overall_score" in base and base.get("raw_overall_score", 0) < _contested_floor:
            base["raw_overall_score"] = _contested_floor

    # Top 2 risk drivers (highest scoring dimensions)
    sorted_dims = sorted(base["dimensions"], key=lambda d: d["score"], reverse=True)
    base["top_drivers"] = [
        {"name": d["name"], "score": d["score"], "band": d["band"]}
        for d in sorted_dims[:2]
    ]

    # ── Three-component risk decomposition ──
    # Separates the risk signal into legal merits, escalation risk, and evidence
    # confidence so that the label matches the prose. A legally contestable but
    # operationally manageable scenario should not get the same label as a clear
    # treaty violation with high escalation risk.
    _legal_dims = ["sovereignty", "treaty", "maritime"]
    _escalation_dims = ["military", "diplomatic", "cascade"]
    _legal_scores = [
        d["score"] for d in base["dimensions"] if d["name"] in _legal_dims
    ]
    _escalation_scores = [
        d["score"] for d in base["dimensions"] if d["name"] in _escalation_dims
    ]
    _legal_avg = (
        round(sum(_legal_scores) / len(_legal_scores), 3) if _legal_scores else 0.0
    )
    _escalation_avg = (
        round(sum(_escalation_scores) / len(_escalation_scores), 3)
        if _escalation_scores
        else 0.0
    )
    # Evidence confidence already computed above; extract the level
    _ev_conf_level = (
        base.get("evidence_confidence", {}).get("level", "MODERATE")
        if dim_evidence
        else "MODERATE"
    )
    base["risk_decomposition"] = {
        "legal_merits": {
            "score": _legal_avg,
            "band": _band_for_score(_legal_avg, default_t1, default_t2).value,
            "dimensions": _legal_dims,
            "note": "Strength of the legal case — how clearly the law favors or disfavors the action.",
        },
        "escalation_risk": {
            "score": _escalation_avg,
            "band": _band_for_score(_escalation_avg, default_t1, default_t2).value,
            "dimensions": _escalation_dims,
            "note": "Likelihood and severity of military, diplomatic, or cascade escalation.",
        },
        "evidence_confidence": {
            "level": _ev_conf_level,
            "note": "How well-evidenced the risk assessment is. LOW means the label may shift with better information.",
        },
    }

    return calibrate_risk_result(base)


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
    ("annexation", 2.0),
    ("occupation", 2.0),
    ("claim", 1.5),
    ("sovereignty", 1.5),
    ("sovereign", 1.5),
    ("jurisdiction", 1.5),
    ("disputed", 1.5),
    ("dispute", 1.5),
    ("contested", 1.5),
    ("interference", 1.5),
    ("encroachment", 1.5),
    ("assertion", 1.2),
    ("territorial", 1.2),
    ("territory", 1.2),
    ("continental shelf", 1.2),
    ("rights", 1.2),
    ("control", 1.2),
    ("authority", 1.0),
    ("baseline", 1.0),
    ("internal waters", 1.0),
    ("border", 1.0),
    ("consent", 1.0),
    ("permit", 1.0),
]
_TREATY_KW: list[tuple[str, float]] = [
    ("breach", 2.0),
    ("violat", 2.0),
    ("non-compliance", 2.0),
    ("unclos", 1.5),
    ("obligation", 1.5),
    ("binding", 1.5),
    ("interpretation", 1.5),
    ("provision", 1.2),
    ("treaty", 1.2),
    ("convention", 1.2),
    ("compliance", 1.2),
    ("claim", 1.2),
    ("assertion", 1.2),
    ("framework", 1.0),
    ("protocol", 1.0),
    ("ratif", 1.0),
    ("signatory", 1.0),
    ("accession", 1.0),
    ("legal basis", 1.0),
    ("article", 0.8),
    ("agreement", 0.8),
]
_MILITARY_KW: list[tuple[str, float]] = [
    ("missile", 2.0),
    ("warship", 2.0),
    ("submarine", 2.0),
    ("weapon", 2.0),
    ("armed", 1.8),
    ("garrison", 1.5),
    ("deployment", 1.5),
    ("fonop", 1.5),
    ("freedom of navigation", 1.5),
    ("force projection", 1.5),
    ("military", 1.2),
    ("naval", 1.2),
    ("navy", 1.2),
    ("posture", 1.2),
    ("presence", 1.2),
    ("capability", 1.2),
    ("operation", 1.0),
    ("defense", 1.0),
    ("defence", 1.0),
    ("exercise", 1.0),
    ("patrol", 1.0),
    ("surveillance", 1.0),
    ("reconnaissance", 1.0),
    ("icebreaker", 0.8),
    ("base", 0.8),
]
_MARITIME_KW: list[tuple[str, float]] = [
    ("strait", 2.0),
    ("exclusive economic zone", 1.8),
    ("eez", 1.8),
    ("nsr", 1.5),
    ("nwp", 1.5),
    ("sea route", 1.5),
    ("maritime", 1.2),
    ("navigation", 1.2),
    ("passage", 1.2),
    ("shipping", 1.0),
    ("vessel", 1.0),
    ("waterway", 1.0),
    ("port", 0.8),
    ("fishing", 0.8),
    ("continental shelf", 0.8),
]
_ENVIRONMENTAL_KW: list[tuple[str, float]] = [
    ("oil spill", 2.0),
    ("pollution", 1.8),
    ("methane", 1.5),
    ("permafrost", 1.5),
    ("emission", 1.2),
    ("climate", 1.2),
    ("conservation", 1.0),
    ("ecosystem", 1.0),
    ("biodiversity", 1.0),
    ("polar code", 1.0),
    ("protected area", 1.0),
    ("environment", 0.8),
    ("ice", 0.8),
]
_DIPLOMATIC_KW: list[tuple[str, float]] = [
    ("sanction", 2.0),
    ("expulsion", 2.0),
    ("protest", 1.5),
    ("tension", 1.5),
    ("ambassador", 1.5),
    ("objection", 1.5),
    ("complaint", 1.5),
    ("sensitivity", 1.5),
    ("concern", 1.2),
    ("diplomatic", 1.2),
    ("diplomacy", 1.2),
    ("alliance", 1.2),
    ("nato", 1.2),
    ("arctic council", 1.2),
    ("formal note", 1.2),
    ("statement", 1.0),
    ("position", 1.0),
    ("negotiation", 1.0),
    ("bilateral", 0.8),
    ("multilateral", 0.8),
    ("relationship", 0.8),
    ("cooperation", 0.6),
]
_ECONOMIC_KW: list[tuple[str, float]] = [
    ("embargo", 2.0),
    ("tariff", 1.8),
    ("supply chain", 1.5),
    ("investment", 1.2),
    ("trade", 1.2),
    ("revenue", 1.2),
    ("resource", 1.0),
    ("oil", 1.0),
    ("gas", 1.0),
    ("mineral", 1.0),
    ("economic", 0.8),
    ("infrastructure", 0.8),
    ("shipping lane", 0.8),
]
_CASCADE_KW: list[tuple[str, float]] = [
    ("chain reaction", 2.0),
    ("domino", 2.0),
    ("spillover", 1.8),
    ("retaliat", 1.8),
    ("destabili", 1.8),
    ("provocat", 1.5),
    ("escalat", 1.5),
    ("ripple", 1.2),
    ("precedent", 1.2),
    ("respond", 0.8),
    ("counter", 0.8),
    ("consequence", 0.8),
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
    _DIMENSION_KEYWORDS.update(
        {
            "sovereignty": _SOVEREIGNTY_KW,
            "treaty": _TREATY_KW,
            "military": _MILITARY_KW,
            "maritime": _MARITIME_KW,
            "environmental": _ENVIRONMENTAL_KW,
            "diplomatic": _DIPLOMATIC_KW,
            "economic": _ECONOMIC_KW,
            "cascade": _CASCADE_KW,
        }
    )


# ── Per-dimension evidence sufficiency ──────────────────────

DimSufficiency = Literal["FULL", "QUALIFIED", "DECLINE"]

# Dampener multipliers per sufficiency state
_EVIDENCE_DAMPENERS: dict[str, float] = {
    "FULL": 1.0,  # No dampening — strong evidence
    "QUALIFIED": 0.85,  # Mild dampening — partial evidence
    "DECLINE": 0.60,  # Strong dampening — insufficient evidence
}


def _match_assessment_to_dimensions(
    assessment: dict,
    dim_keywords: dict[str, list[tuple[str, float]]],
) -> list[str]:
    """Return which dimensions an assessment is relevant to based on keyword overlap."""
    text = " ".join(
        str(assessment.get(k, ""))
        for k in ("objective_text", "reasoning", "evidence_quote")
    ).lower()
    if not text.strip():
        return []

    matches = []
    for dim_name, kw_list in dim_keywords.items():
        # Use weighted hit count: domain-specific keywords (weight ≥ 1.2)
        # count as a full hit on their own; generic keywords (weight < 1.0)
        # need a second hit to confirm relevance. Threshold of 1.2
        # accommodates the evaluator's 1-sentence reasoning constraint while
        # preventing false matches from low-signal keywords like "agreement"
        # (0.8) or "base" (0.8) appearing incidentally.
        weighted_hits = sum(w for kw, w in kw_list if kw in text)
        if weighted_hits >= 1.2:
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
    relevant = [
        a
        for a in assessments
        if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT")
    ]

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

        # Tier breakdown — count unique sources per tier, not citation references
        cited: set[str] = set()
        for a in dim_asmts:
            for sid in a.get("citations") or []:
                cited.add(sid)

        p["unique_sources"] = len(cited)
        for sid in cited:
            tier = source_tiers.get(sid, 3)
            if tier <= 1:
                p["tier1_citations"] += 1
            elif tier <= 2:
                p["tier2_citations"] += 1
            else:
                p["tier3_citations"] += 1
        p["primary_authority_present"] = (
            p["tier1_citations"] + p["tier2_citations"]
        ) > 0

        # Quote coverage
        with_quotes = sum(
            1 for a in dim_asmts if (a.get("evidence_quote") or "").strip()
        )
        p["evidence_quote_coverage"] = round(with_quotes / len(dim_asmts), 2)

        # Derive sufficiency state
        if (
            p["primary_authority_present"]
            and p["avg_confidence"] >= 0.55
            and p["evidence_quote_coverage"] >= 0.5
        ):
            p["sufficiency_state"] = "FULL"
        elif (
            p["avg_confidence"] >= 0.50
            or (
                p["tier1_citations"] + p["tier2_citations"] >= 1
                and p["avg_confidence"] >= 0.35
            )
            # Multiple sources with moderate confidence = QUALIFIED even without
            # tier1/tier2 — policy-based conflicts often lack binding treaty text
            # but have corroborating analytical sources.
            or (p["unique_sources"] >= 2 and p["avg_confidence"] >= 0.40)
        ):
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
        matched = bool(re.search(r"\b" + re.escape(kw) + r"\b", lower))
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


def _dim_rationale(
    name: str,
    final_score: float,
    hits_text: str,
    n_conflicts: int,
    n_satisfied: int,
) -> str:
    """Build a human-readable rationale string for a risk dimension.

    Uses the final (dampened + boosted) score for level classification
    so the rationale matches what the user sees.
    """
    level = "low"
    if final_score >= 0.7:
        level = "high"
    elif final_score >= 0.4:
        level = "moderate"
    return (
        f"{level.capitalize()} {name} risk signal "
        f"(score={final_score:.2f}, "
        f"{n_conflicts} conflict{'s' if n_conflicts != 1 else ''}, "
        f"{n_satisfied} satisfied). {hits_text}"
    ).strip()


# Default dimension order: [sovereignty, treaty, military, maritime, environmental, diplomatic, economic, cascade]
_DEFAULT_WEIGHTS = [0.20, 0.15, 0.15, 0.10, 0.05, 0.15, 0.10, 0.10]

_DOMAIN_WEIGHTS: dict[str, list[float]] = {
    # maritime / naval: maritime + treaty dominate
    "maritime": [0.15, 0.15, 0.12, 0.28, 0.05, 0.10, 0.05, 0.10],
    "naval": [0.15, 0.15, 0.15, 0.25, 0.05, 0.10, 0.05, 0.10],
    # military / defense: military + sovereignty dominate
    "military": [0.22, 0.12, 0.28, 0.10, 0.03, 0.12, 0.05, 0.08],
    "defense": [0.22, 0.12, 0.28, 0.10, 0.03, 0.12, 0.05, 0.08],
    # economic / sanctions / trade: economic + diplomatic dominate
    "economic": [0.10, 0.12, 0.05, 0.08, 0.03, 0.22, 0.30, 0.10],
    "sanctions": [0.10, 0.12, 0.05, 0.08, 0.03, 0.22, 0.30, 0.10],
    "trade": [0.10, 0.12, 0.05, 0.08, 0.03, 0.20, 0.32, 0.10],
    # environmental: environmental + treaty dominate
    "environmental": [0.10, 0.18, 0.05, 0.10, 0.37, 0.10, 0.05, 0.05],
    "climate": [0.10, 0.18, 0.05, 0.08, 0.37, 0.10, 0.07, 0.05],
    # indigenous / cultural: diplomatic + sovereignty dominate
    "indigenous": [0.22, 0.10, 0.04, 0.05, 0.12, 0.28, 0.12, 0.07],
    "cultural": [0.22, 0.10, 0.04, 0.05, 0.10, 0.30, 0.12, 0.07],
    # legal / jurisdiction: treaty + sovereignty dominate
    "legal": [0.25, 0.28, 0.08, 0.12, 0.05, 0.10, 0.07, 0.05],
    "jurisdiction": [0.25, 0.28, 0.08, 0.12, 0.05, 0.10, 0.07, 0.05],
    # diplomatic / political: diplomatic + cascade dominate
    "diplomatic": [0.12, 0.12, 0.10, 0.08, 0.05, 0.32, 0.08, 0.13],
}


def _derive_weights(actions: list[dict] | None) -> list[float]:
    """Return dimension weights adapted to the dominant action domain.

    Deterministic: sorts domains alphabetically, tries exact match first,
    then substring match. For multi-domain scenarios, the first alphabetical
    domain with a weight profile wins.
    """
    if not actions:
        return _DEFAULT_WEIGHTS
    # Collect all domains from actions, lower-cased, sorted for determinism
    domains = sorted(
        {
            (a.get("domain") or "").lower().strip()
            for a in actions
            if (a.get("domain") or "").strip()
        }
    )
    if not domains:
        return _DEFAULT_WEIGHTS
    # Pass 1: exact match (most specific)
    for d in domains:
        if d in _DOMAIN_WEIGHTS:
            return _DOMAIN_WEIGHTS[d]
    # Pass 2: substring match (domain string contains a weight key)
    for d in domains:
        for key, w in _DOMAIN_WEIGHTS.items():
            if key in d:
                return w
    return _DEFAULT_WEIGHTS


# ── Phase 3.5: Structured signal helpers ──────────────────────

# Contradiction type → dimension boost mapping
# Each contradiction type primarily affects specific risk dimensions.
_CONTRADICTION_DIM_BOOST: dict[str, dict[str, float]] = {
    "territorial_claim": {"sovereignty": 0.12, "diplomatic": 0.06},
    "treaty_interpretation": {"treaty": 0.12, "diplomatic": 0.06},
    "policy_divergence": {"diplomatic": 0.10, "cascade": 0.06},
    "resource_competition": {"economic": 0.10, "maritime": 0.06, "environmental": 0.04},
    "military_posture": {"military": 0.12, "cascade": 0.08},
    "legal_framework": {"treaty": 0.10, "sovereignty": 0.06},
    "sovereignty_dispute": {"sovereignty": 0.14, "military": 0.06, "diplomatic": 0.06},
    "environmental_standard": {"environmental": 0.12, "treaty": 0.04},
    "navigation_rights": {"maritime": 0.12, "treaty": 0.06},
    "temporal_policy_shift": {"diplomatic": 0.08, "cascade": 0.06},
    "unclassified": {},
}

# Legal instrument keywords → dimension they affect
_INSTRUMENT_DIM_MAP: dict[str, str] = {
    "unclos": "treaty",
    "article": "treaty",
    "convention": "treaty",
    "treaty": "treaty",
    "protocol": "treaty",
    "agreement": "treaty",
    "arctic council": "diplomatic",
    "nato": "military",
    "bilateral": "diplomatic",
    "multilateral": "diplomatic",
    "polar code": "environmental",
    "imo": "maritime",
}

# Action instrument patterns → dimension boost
_INSTRUMENT_BOOST: dict[str, dict[str, float]] = {
    "unclos": {"treaty": 0.08, "maritime": 0.06},
    "arctic council": {"diplomatic": 0.08},
    "nato": {"military": 0.08, "diplomatic": 0.05},
    "polar code": {"environmental": 0.08, "maritime": 0.04},
    "bilateral": {"diplomatic": 0.05},
    "imo": {"maritime": 0.06},
}

# Domain from actions → affected risk dimensions (for target/timeframe enrichment)
_ACTION_DOMAIN_DIM: dict[str, list[str]] = {
    "military": ["military", "cascade"],
    "diplomatic": ["diplomatic"],
    "economic": ["economic"],
    "environmental": ["environmental"],
    "legal": ["treaty", "sovereignty"],
    "scientific": ["environmental"],
    "infrastructure": ["economic", "maritime"],
}


def _extract_structured_boosts(actions: list[dict] | None) -> dict[str, float]:
    """Extract per-dimension boosts from Phase 3.1 structured action fields.

    Analyzes action `instrument`, `target`, and `timeframe` to provide
    targeted risk dimension adjustments beyond what keyword scoring alone captures.

    Returns: dict mapping dimension name → cumulative boost (0.0+).
    """
    boosts: dict[str, float] = {}
    if not actions:
        return boosts

    for action in actions:
        instrument = (action.get("instrument") or "").strip().lower()
        target = (action.get("target") or "").strip().lower()
        timeframe = (action.get("timeframe") or "").strip().lower()
        domain = (action.get("domain") or "").strip().lower()

        # 1. Instrument-based boost: specific legal instruments signal treaty/legal risk
        if instrument:
            for pattern, dim_boosts in _INSTRUMENT_BOOST.items():
                if pattern in instrument:
                    for dim, val in dim_boosts.items():
                        boosts[dim] = boosts.get(dim, 0.0) + val

        # 2. Target-based boost: actions targeting a country imply diplomatic/sovereignty risk
        if target:
            # If the action targets another country (not just a geographic area),
            # it signals inter-state friction → diplomatic dimension
            # We check for country-like targets (capitalized proper nouns)
            if any(
                kw in target
                for kw in (
                    "russia",
                    "china",
                    "us",
                    "canada",
                    "norway",
                    "denmark",
                    "finland",
                    "sweden",
                    "iceland",
                    "japan",
                    "korea",
                    "uk",
                    "france",
                    "germany",
                )
            ):
                boosts["diplomatic"] = boosts.get("diplomatic", 0.0) + 0.04
                # Military domain targeting a country → sovereignty risk
                if domain in ("military", "legal"):
                    boosts["sovereignty"] = boosts.get("sovereignty", 0.0) + 0.04

        # 3. Timeframe-based boost: near-term actions carry more urgency
        if timeframe:
            urgency_boost = 0.0
            if any(
                kw in timeframe
                for kw in (
                    "immediate",
                    "now",
                    "2025",
                    "2026",
                    "this year",
                    "next month",
                    "this month",
                )
            ):
                urgency_boost = 0.03  # Near-term → slight cascade boost
            elif any(kw in timeframe for kw in ("next year", "2027", "2028")):
                urgency_boost = 0.01
            if urgency_boost > 0:
                # Apply urgency to the domain's primary risk dimensions
                dim_targets = _ACTION_DOMAIN_DIM.get(domain, ["cascade"])
                for dim in dim_targets:
                    boosts[dim] = boosts.get(dim, 0.0) + urgency_boost

    # Cap each dimension's structured boost at 0.15 to prevent inflation
    return {dim: min(0.15, val) for dim, val in boosts.items()}


def _extract_contradiction_boosts(
    cross_country_impacts: list[dict],
) -> dict[str, float]:
    """Extract per-dimension boosts from Phase 3.2 contradiction types and legal instruments.

    Analyzes each cross-country impact's contradiction_type, legal_instruments_involved,
    and affected_domains to produce targeted risk dimension boosts.

    Returns: dict mapping dimension name → cumulative boost (0.0+).
    """
    boosts: dict[str, float] = {}
    if not cross_country_impacts:
        return boosts

    for impact in cross_country_impacts:
        # 1. Contradiction type → targeted dimension boosts
        ctype = (impact.get("contradiction_type") or "unclassified").strip().lower()
        severity = (impact.get("severity") or "medium").strip().lower()
        severity_mult = {"high": 1.0, "medium": 0.7, "low": 0.4}.get(severity, 0.7)

        dim_boosts = _CONTRADICTION_DIM_BOOST.get(ctype, {})
        for dim, val in dim_boosts.items():
            boosts[dim] = boosts.get(dim, 0.0) + val * severity_mult

        # 2. Legal instruments cited in the conflict → treaty/legal boost
        instruments = impact.get("legal_instruments_involved") or []
        for instr in instruments:
            instr_lower = instr.lower()
            for pattern, dim in _INSTRUMENT_DIM_MAP.items():
                if pattern in instr_lower:
                    boosts[dim] = boosts.get(dim, 0.0) + 0.04
                    break  # One boost per instrument

        # 3. Affected domains → targeted dimension boost
        affected = impact.get("affected_domains") or []
        for ad in affected:
            ad_lower = ad.strip().lower()
            dim_targets = _ACTION_DOMAIN_DIM.get(ad_lower, [])
            for dim in dim_targets:
                boosts[dim] = boosts.get(dim, 0.0) + 0.03

    # Cap each dimension boost at 0.20 (contradiction signals can be strong)
    return {dim: min(0.20, val) for dim, val in boosts.items()}


def compute_risk(
    assessments: list[dict],
    cross_country_impacts: list[dict],
    scenario_text: str = "",
    actions: list[dict] | None = None,
    risk_preset: str = "balanced",
) -> RiskProfile:
    """
    Compute structured risk profile from assessments and cross-country impacts.

    Args:
        assessments: list of assessment dicts (with verdict, confidence, etc.)
        cross_country_impacts: list of cross-country impact dicts
        scenario_text: original scenario for keyword scanning
        actions: parsed actions from scenario parser (with target, instrument, timeframe)

    Tier 1.1 upgrades:
    - Weighted keywords: high-signal terms score more than generic terms
    - Confidence-weighted text corpus: high-confidence CONFLICTs dominate signal
    - Per-dimension rationale strings describing what drove the score
    - Structural conflict-count boost capped more conservatively

    Phase 3.5 upgrades:
    - Structured action boosts from parser fields (instrument, target, timeframe)
    - Contradiction-type dimension boosts from Phase 3.2 typed conflicts
    - Legal instrument citation boosts for treaty/sovereignty dimensions
    """
    # Separate by verdict
    conflicts = [a for a in assessments if a.get("verdict") == "CONFLICT"]
    satisfied = [
        a for a in assessments if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH")
    ]
    uncertain = [
        a
        for a in assessments
        if a.get("verdict") in ("UNCERTAIN", "INSUFFICIENT_EVIDENCE")
        # Exclude timeout artifacts and floor placeholders — their reasoning
        # text contains zero risk keywords and only dilutes the signal.
        and not a.get("_timeout")
        and not a.get("_floor_placeholder")
    ]

    # Confidence-weighted text corpus for conflict + uncertain assessments
    # SATISFIED assessments indicate alignment, not risk — excluded from risk_text
    conflict_risk_text = _confidence_weighted_text(conflicts)
    uncertain_risk_text = _confidence_weighted_text(uncertain)
    conflict_only_text = _confidence_weighted_text(conflicts)  # for economic dim

    # Risk text from assessment outcomes only — scenario_text excluded to prevent
    # user-authored descriptions from inflating risk scores via keyword matching.
    risk_text = " ".join([conflict_risk_text, uncertain_risk_text])

    # ── Preset-sensitive conflict amplification ──
    _preset = RISK_PRESETS.get(risk_preset, RISK_PRESETS["balanced"])
    _conflict_weight = _preset.get("conflict_weight", 1.0)

    # De-escalation signal: high satisfied count relative to conflicts.
    # Floor depends on whether we have real assessments or only keyword signal.
    # With assessments: floor=0.3 + conflict amplification up to 1.0.
    # Without assessments: floor=0.15 — keyword-only signal should register
    # but not drive amber/NO-GO decisions on its own (since the "honest risk"
    # approach uses raw scores for decisions).
    total_assessed = len(conflicts) + len(satisfied)
    if total_assessed == 0:
        conflict_dampener = 0.15
    else:
        conflict_ratio = len(conflicts) / total_assessed
        # Apply preset weight to conflict signal
        weighted_ratio = min(1.0, conflict_ratio * _conflict_weight)
        conflict_dampener = 0.3 + 0.7 * weighted_ratio

    # Average confidence of conflicts (0 if none) — used to calibrate structural boost
    avg_conflict_conf = (
        sum(float(a.get("confidence", 0.5)) for a in conflicts) / len(conflicts)
        if conflicts
        else 0.0
    )

    n_conflicts = len(conflicts)
    n_satisfied = len(satisfied)
    n_cross = len(cross_country_impacts)
    dims: list[RiskDimension] = []

    # Phase 3.5: Extract structured boosts from action fields + contradiction types
    struct_boosts = _extract_structured_boosts(actions)
    contra_boosts = _extract_contradiction_boosts(cross_country_impacts)

    def _get_structured_boost(dim_name: str) -> float:
        """Sum structured action + contradiction boosts for a dimension, capped at 0.25."""
        return min(
            0.25, struct_boosts.get(dim_name, 0.0) + contra_boosts.get(dim_name, 0.0)
        )

    def _score(kw_set, text, extra_boost=0.0):
        raw = _weighted_keyword_score(text, kw_set) * conflict_dampener
        return min(1.0, raw + extra_boost)

    def _struct_note(dim_name: str) -> str:
        """Build a note describing structured signal contribution for a dimension."""
        sb = struct_boosts.get(dim_name, 0.0)
        cb = contra_boosts.get(dim_name, 0.0)
        parts = []
        if sb > 0:
            parts.append(f"+{sb:.2f} from action instruments/targets")
        if cb > 0:
            parts.append(f"+{cb:.2f} from contradiction signals")
        return "; ".join(parts)

    # Enforcement-action detection (reused across sovereignty/treaty/diplomatic)
    _enforcement_re = re.compile(
        r"\b(?:detain|detention|seize|seizure|arrest|boarding|intercept|"
        r"protest|note.verbale|diplomatic protest|expel|sanction|retaliat)",
        re.IGNORECASE,
    )
    _combined_for_enforcement = risk_text + " " + scenario_text
    _n_enforcement_hits = len(_enforcement_re.findall(_combined_for_enforcement))
    _base_enforcement_boost = min(0.15, 0.05 * _n_enforcement_hits)

    # 1. Sovereignty — enforcement actions are sovereignty assertions
    sov_struct = _get_structured_boost("sovereignty")
    sov = _score(
        _SOVEREIGNTY_KW,
        risk_text,
        extra_boost=sov_struct + _base_enforcement_boost * 0.5,
    )
    dims.append(
        RiskDimension(
            name="sovereignty",
            score=sov,
            rationale=_dim_rationale(
                "sovereignty",
                sov,
                _struct_note("sovereignty"),
                n_conflicts,
                n_satisfied,
            ),
        )
    )

    # 2. Treaty — boosted when scenario involves treaty disputes + enforcement
    treaty_struct = _get_structured_boost("treaty")
    _lower_scenario = scenario_text.lower()
    _treaty_enforcement_boost = 0.0
    if (
        any(t in _lower_scenario for t in ("treaty", "convention", "svalbard"))
        and _n_enforcement_hits > 0
    ):
        _treaty_enforcement_boost = 0.10
    treaty = _score(
        _TREATY_KW, risk_text, extra_boost=treaty_struct + _treaty_enforcement_boost
    )
    dims.append(
        RiskDimension(
            name="treaty",
            score=treaty,
            rationale=_dim_rationale(
                "treaty", treaty, _struct_note("treaty"), n_conflicts, n_satisfied
            ),
        )
    )

    # 3. Military
    mil_struct = _get_structured_boost("military")
    mil = _score(_MILITARY_KW, risk_text, extra_boost=mil_struct)
    dims.append(
        RiskDimension(
            name="military",
            score=mil,
            rationale=_dim_rationale(
                "military", mil, _struct_note("military"), n_conflicts, n_satisfied
            ),
        )
    )

    # 4. Maritime
    mar_struct = _get_structured_boost("maritime")
    mar = _score(_MARITIME_KW, risk_text, extra_boost=mar_struct)
    dims.append(
        RiskDimension(
            name="maritime",
            score=mar,
            rationale=_dim_rationale(
                "maritime", mar, _struct_note("maritime"), n_conflicts, n_satisfied
            ),
        )
    )

    # 5. Environmental
    env_struct = _get_structured_boost("environmental")
    env = _score(_ENVIRONMENTAL_KW, risk_text, extra_boost=env_struct)
    dims.append(
        RiskDimension(
            name="environmental",
            score=env,
            rationale=_dim_rationale(
                "environmental",
                env,
                _struct_note("environmental"),
                n_conflicts,
                n_satisfied,
            ),
        )
    )

    # 6. Diplomatic — additionally boosted by cross-country tension count + structured signals
    cross_boost = min(0.30, 0.10 * n_cross)  # cap cross-country boost at +0.30
    dip_struct = _get_structured_boost("diplomatic")

    # Enforcement escalation for diplomatic dimension (reuses _base_enforcement_boost from above)
    _treaty_dispute_boost = 0.0
    _lower_combined = (risk_text + " " + scenario_text).lower()
    if any(
        t in _lower_combined for t in ("treaty", "convention", "svalbard", "unclos")
    ) and any(
        d in _lower_combined
        for d in ("dispute", "contested", "violat", "protest", "challenge")
    ):
        _treaty_dispute_boost = 0.08

    dip = _score(
        _DIPLOMATIC_KW,
        risk_text,
        extra_boost=cross_boost
        + dip_struct
        + _base_enforcement_boost
        + _treaty_dispute_boost,
    )
    cross_note = f"{n_cross} cross-country tension(s) detected." if n_cross else ""
    dip_extra = _struct_note("diplomatic")
    _enforcement_note = (
        f"+{_base_enforcement_boost:.2f} enforcement escalation"
        if _base_enforcement_boost > 0
        else ""
    )
    _treaty_note = (
        f"+{_treaty_dispute_boost:.2f} treaty-dispute sensitivity"
        if _treaty_dispute_boost > 0
        else ""
    )
    dip_note = "; ".join(
        filter(None, [cross_note, dip_extra, _enforcement_note, _treaty_note])
    )
    dims.append(
        RiskDimension(
            name="diplomatic",
            score=dip,
            rationale=_dim_rationale(
                "diplomatic", dip, dip_note, n_conflicts, n_satisfied
            ),
        )
    )

    # 7. Economic — only from confidence-weighted conflict/uncertain text (not scenario freetext)
    econ_raw = _weighted_keyword_score(
        conflict_only_text + " " + _confidence_weighted_text(uncertain),
        _ECONOMIC_KW,
    )
    econ_struct = _get_structured_boost("economic")
    econ = min(1.0, econ_raw * conflict_dampener + econ_struct)
    dims.append(
        RiskDimension(
            name="economic",
            score=econ,
            rationale=_dim_rationale(
                "economic", econ, _struct_note("economic"), n_conflicts, n_satisfied
            ),
        )
    )

    # 8. Cascade — boosted when multiple cross-country conflicts present + structured signals
    cascade_boost = 0.25 if n_cross >= 2 else (0.10 if n_cross == 1 else 0.0)
    cas_struct = _get_structured_boost("cascade")
    cascade = _score(_CASCADE_KW, risk_text, extra_boost=cascade_boost + cas_struct)
    cas_cross_note = (
        f"Multi-country cascade risk: {n_cross} cross-country impact(s)."
        if n_cross
        else ""
    )
    cas_extra = _struct_note("cascade")
    cas_note = "; ".join(filter(None, [cas_cross_note, cas_extra]))
    dims.append(
        RiskDimension(
            name="cascade",
            score=cascade,
            rationale=_dim_rationale(
                "cascade", cascade, cas_note, n_conflicts, n_satisfied
            ),
        )
    )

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
        note = "No conflicts detected; risk scores are minimal (driven by structural signals only)."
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
