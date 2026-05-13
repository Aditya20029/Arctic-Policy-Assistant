"""
Tests for evidence-aware risk scoring.

Validates:
- Per-dimension evidence profiling (compute_dimension_evidence_profiles)
- Evidence dampening in apply_thresholds()
- Dampened scores never exceed raw scores
- DECLINE dimensions get stronger dampening than QUALIFIED
- Backward compatibility when no assessments provided
"""

import pytest
from app.analysis.risk_scoring import (
    RiskProfile,
    RiskLevel,
    RiskDimension,
    apply_thresholds,
    calibrate_risk_result,
    compute_dimension_evidence_profiles,
    _EVIDENCE_DAMPENERS,
    _match_assessment_to_dimensions,
    _DIMENSION_KEYWORDS,
)


# ── Fixtures ──


def _make_assessment(
    country: str = "USA",
    verdict: str = "CONFLICT",
    confidence: float = 0.75,
    citations: list[str] | None = None,
    evidence_quote: str = "Evidence text here.",
    objective_text: str = "",
    reasoning: str = "",
) -> dict:
    return {
        "country": country,
        "verdict": verdict,
        "confidence": confidence,
        "citations": citations or [],
        "evidence_quote": evidence_quote,
        "objective_text": objective_text,
        "reasoning": reasoning,
    }


TIER_MAP = {"S001": 1, "S002": 1, "S003": 2, "S004": 3, "S005": 3, "W001": 3}


def _make_risk_profile(dim_scores: dict[str, float] | None = None) -> RiskProfile:
    """Create a RiskProfile with specified dimension scores."""
    defaults = {
        "sovereignty": 0.6,
        "treaty": 0.5,
        "military": 0.3,
        "maritime": 0.7,
        "environmental": 0.2,
        "diplomatic": 0.4,
        "economic": 0.35,
        "cascade": 0.25,
    }
    if dim_scores:
        defaults.update(dim_scores)
    dims = [RiskDimension(name=n, score=s) for n, s in defaults.items()]
    overall = sum(s for s in defaults.values()) / len(defaults)
    level = (
        RiskLevel.HIGH
        if overall >= 0.55
        else RiskLevel.MEDIUM
        if overall >= 0.30
        else RiskLevel.LOW
    )
    return RiskProfile(overall=level, overall_score=overall, dimensions=dims)


# ── Assessment-to-Dimension Matching ──


class TestDimensionMatching:
    def test_military_assessment_matches_military(self):
        a = _make_assessment(
            objective_text="Military deployment of warship to arctic waters",
            reasoning="Naval patrol exercises conducted near border",
        )
        matches = _match_assessment_to_dimensions(a, _DIMENSION_KEYWORDS)
        assert "military" in matches

    def test_treaty_assessment_matches_treaty(self):
        a = _make_assessment(
            objective_text="UNCLOS treaty compliance obligation",
            reasoning="Non-compliance with convention protocol",
        )
        matches = _match_assessment_to_dimensions(a, _DIMENSION_KEYWORDS)
        assert "treaty" in matches

    def test_maritime_assessment_matches_maritime(self):
        a = _make_assessment(
            objective_text="Northern Sea Route navigation through strait",
            reasoning="EEZ passage rights for commercial vessel",
        )
        matches = _match_assessment_to_dimensions(a, _DIMENSION_KEYWORDS)
        assert "maritime" in matches

    def test_empty_assessment_matches_nothing(self):
        a = _make_assessment(objective_text="", reasoning="", evidence_quote="")
        matches = _match_assessment_to_dimensions(a, _DIMENSION_KEYWORDS)
        assert matches == []

    def test_multi_dimension_match(self):
        a = _make_assessment(
            objective_text="Military sovereignty territorial defense deployment warship",
            reasoning="Armed garrison protecting sovereign border jurisdiction",
        )
        matches = _match_assessment_to_dimensions(a, _DIMENSION_KEYWORDS)
        assert "military" in matches
        assert "sovereignty" in matches


# ── Dimension Evidence Profiles ──


class TestDimensionEvidenceProfiles:
    def test_empty_assessments(self):
        profiles = compute_dimension_evidence_profiles([], TIER_MAP)
        assert len(profiles) == 8
        for name, p in profiles.items():
            assert p["sufficiency_state"] == "DECLINE"
            assert p["relevant_assessments"] == 0

    def test_strong_military_evidence(self):
        assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.85,
                citations=["S001", "S003"],
                objective_text="Military deployment warship patrol",
                reasoning="Armed naval exercise near border defense",
            ),
            _make_assessment(
                verdict="SATISFIED",
                confidence=0.80,
                citations=["S002"],
                objective_text="Military defense garrison base",
                reasoning="Patrol operations in military zone",
            ),
        ]
        profiles = compute_dimension_evidence_profiles(assessments, TIER_MAP)
        mil = profiles["military"]
        assert mil["sufficiency_state"] == "FULL"
        assert mil["primary_authority_present"] is True
        assert mil["relevant_assessments"] == 2

    def test_weak_dimension_declines(self):
        assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.30,
                citations=["S005"],
                objective_text="Economic tariff investment trade",
                reasoning="Supply chain impact on revenue",
                evidence_quote="",
            ),
        ]
        profiles = compute_dimension_evidence_profiles(assessments, TIER_MAP)
        econ = profiles["economic"]
        assert econ["sufficiency_state"] == "DECLINE"

    def test_qualified_with_tier2(self):
        assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.45,
                citations=["S003"],
                objective_text="Treaty compliance obligation binding",
                reasoning="Non-compliance with convention protocol",
            ),
        ]
        profiles = compute_dimension_evidence_profiles(assessments, TIER_MAP)
        treaty = profiles["treaty"]
        assert treaty["sufficiency_state"] == "QUALIFIED"
        assert treaty["primary_authority_present"] is True  # S003 is tier 2

    def test_only_satisfied_conflict_counted(self):
        """INSUFFICIENT_EVIDENCE verdicts don't count in dimension profiling."""
        assessments = [
            _make_assessment(
                verdict="INSUFFICIENT_EVIDENCE",
                confidence=0.20,
                objective_text="Sovereignty territorial jurisdiction",
            ),
        ]
        profiles = compute_dimension_evidence_profiles(assessments, TIER_MAP)
        sov = profiles["sovereignty"]
        assert sov["relevant_assessments"] == 0
        assert sov["sufficiency_state"] == "DECLINE"


# ── Evidence Dampening in apply_thresholds ──


class TestEvidenceDampening:
    def test_dampening_reduces_scores(self):
        risk = _make_risk_profile({"military": 0.70, "maritime": 0.60})
        # All-weak assessments → DECLINE for all dims
        weak_assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.20,
                citations=[],
                objective_text="some generic text",
                evidence_quote="",
            ),
        ]
        result = apply_thresholds(
            risk, "balanced", assessments=weak_assessments, source_tiers=TIER_MAP
        )

        for dim in result["dimensions"]:
            if dim["evidence_sufficiency"] == "DECLINE":
                assert dim["score"] <= dim["raw_score"], (
                    f"{dim['name']}: dampened {dim['score']} should be <= raw {dim['raw_score']}"
                )

    def test_full_evidence_no_dampening(self):
        risk = _make_risk_profile({"military": 0.70})
        strong_assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.88,
                citations=["S001", "S002"],
                objective_text="Military deployment warship armed garrison",
                reasoning="Naval patrol defense exercise in military zone",
            ),
            _make_assessment(
                verdict="SATISFIED",
                confidence=0.82,
                citations=["S003"],
                objective_text="Military defense base patrol operations",
                reasoning="Armed exercise operations naval",
            ),
        ]
        result = apply_thresholds(
            risk, "balanced", assessments=strong_assessments, source_tiers=TIER_MAP
        )
        mil_dim = next(d for d in result["dimensions"] if d["name"] == "military")
        assert mil_dim["evidence_sufficiency"] == "FULL"
        assert mil_dim["evidence_dampener"] == 1.0
        assert mil_dim["score"] == mil_dim["raw_score"]

    def test_decline_dampener_is_060(self):
        assert _EVIDENCE_DAMPENERS["DECLINE"] == 0.60

    def test_qualified_dampener_is_085(self):
        assert _EVIDENCE_DAMPENERS["QUALIFIED"] == 0.85

    def test_backward_compatible_without_assessments(self):
        risk = _make_risk_profile()
        result = apply_thresholds(risk, "balanced")
        # All fields should still exist
        assert "decision" in result
        assert "dimensions" in result
        for dim in result["dimensions"]:
            assert "band" in dim
            assert dim["evidence_sufficiency"] is None
            assert dim["evidence_dampener"] == 1.0
            # Score unchanged
            assert dim["score"] == dim["raw_score"]

    def test_dampened_score_never_exceeds_raw(self):
        risk = _make_risk_profile()
        assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.50,
                citations=["S004"],
                objective_text="Treaty sovereignty jurisdiction maritime military",
                reasoning="Compliance obligation territorial defense",
            ),
        ]
        result = apply_thresholds(
            risk, "balanced", assessments=assessments, source_tiers=TIER_MAP
        )
        for dim in result["dimensions"]:
            assert dim["score"] <= dim["raw_score"] + 0.001, (
                f"{dim['name']}: dampened {dim['score']} exceeds raw {dim['raw_score']}"
            )

    def test_dampened_overall_score_recalculated(self):
        risk = _make_risk_profile({"sovereignty": 0.80, "treaty": 0.70})
        # Weak evidence → everything dampened
        result = apply_thresholds(
            risk, "balanced", assessments=[], source_tiers=TIER_MAP
        )
        assert result["overall_score"] <= risk.overall_score + 0.001

    def test_label_follows_evidence_adjusted_visible_bands(self):
        risk = _make_risk_profile({"sovereignty": 0.30, "treaty": 0.25, "maritime": 0.30})
        result = apply_thresholds(
            risk, "balanced", assessments=[], source_tiers=TIER_MAP
        )
        assert result["overall"] == "low"
        assert result["decision"] in ("GO", "CONDITIONAL GO")
        assert {d["band"] for d in result["dimensions"]} == {"green"}

    def test_llm_corrected_risk_recalibrates_label_and_decision(self):
        risk_result = {
            "overall": "high",
            "overall_score": 0.23,
            "raw_overall_score": 0.66,
            "decision": "NO-GO",
            "risk_preset": {"t1": 0.35, "t2": 0.55},
            "dimensions": [
                {"name": "sovereignty", "score": 0.37, "raw_score": 0.70, "thresholds": {"t1": 0.35, "t2": 0.55}},
                {"name": "maritime", "score": 0.31, "raw_score": 0.60, "thresholds": {"t1": 0.35, "t2": 0.55}},
                {"name": "military", "score": 0.10, "raw_score": 0.40, "thresholds": {"t1": 0.35, "t2": 0.55}},
            ],
        }

        result = calibrate_risk_result(risk_result)

        assert result["overall"] == "medium"
        assert result["decision"] == "CAUTION"
        assert result["raw_overall_level"] == "critical"

    def test_evidence_profile_in_output(self):
        risk = _make_risk_profile()
        assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.85,
                citations=["S001"],
                objective_text="Military warship armed deployment",
                reasoning="Naval patrol defense garrison",
            ),
        ]
        result = apply_thresholds(
            risk, "balanced", assessments=assessments, source_tiers=TIER_MAP
        )
        mil = next(d for d in result["dimensions"] if d["name"] == "military")
        assert "evidence_profile" in mil
        ep = mil["evidence_profile"]
        assert "relevant_assessments" in ep
        assert "avg_confidence" in ep
        assert "unique_sources" in ep

    def test_decision_uses_dampened_scores(self):
        """A dimension at 0.60 raw with DECLINE dampener (0.60) → 0.36, which changes band."""
        risk = _make_risk_profile({"military": 0.60})
        # No matching military assessments → DECLINE
        result = apply_thresholds(
            risk, "balanced", assessments=[], source_tiers=TIER_MAP
        )
        mil = next(d for d in result["dimensions"] if d["name"] == "military")
        # 0.60 * 0.60 = 0.36, which should be in AMBER (0.35 < 0.36 < 0.55) under balanced preset
        assert mil["score"] == pytest.approx(0.36, abs=0.01)
        assert mil["evidence_sufficiency"] == "DECLINE"

    def test_presets_still_work_with_evidence(self):
        risk = _make_risk_profile()
        assessments = [
            _make_assessment(
                verdict="CONFLICT",
                confidence=0.70,
                citations=["S003"],
                objective_text="Diplomatic sanction tension alliance nato",
                reasoning="Ambassador expulsion bilateral protest",
            ),
        ]
        for preset in ["conservative", "balanced", "aggressive"]:
            result = apply_thresholds(
                risk, preset, assessments=assessments, source_tiers=TIER_MAP
            )
            assert "decision" in result
            assert result["decision"] in ("GO", "CONDITIONAL GO", "CAUTION", "NO-GO")
            assert result["risk_preset"]["name"] == preset
