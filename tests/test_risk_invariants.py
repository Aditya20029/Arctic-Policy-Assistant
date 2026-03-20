"""Risk scoring structural invariants.

Tests mathematical guarantees that must hold regardless of input:
- Dimension weights always sum to 1.0
- All scores bounded [0, 1]
- Evidence dampening never increases a score
- Decision thresholds are monotonic
- Conflict dampener is bounded [0.3, 1.0]
- Structured boosts are capped

These are *invariants*, not functional tests — they test properties
that must hold across ALL inputs, not specific scenario outcomes.
"""

import math
import pytest
from app.analysis.risk_scoring import (
    RiskProfile,
    RiskLevel,
    RiskDimension,
    RiskBand,
    compute_risk,
    apply_thresholds,
    _derive_weights,
    _DEFAULT_WEIGHTS,
    _DOMAIN_WEIGHTS,
    _EVIDENCE_DAMPENERS,
    _band_for_score,
    _overall_decision,
    _weighted_keyword_score,
    _extract_structured_boosts,
    _extract_contradiction_boosts,
    RISK_PRESETS,
)


# ── Weight invariants ───────────────────────────────────────────


class TestWeightInvariants:
    """All weight vectors must sum to 1.0 (probability distribution)."""

    def test_default_weights_sum_to_one(self):
        assert math.isclose(sum(_DEFAULT_WEIGHTS), 1.0, abs_tol=1e-9)

    def test_default_weights_has_eight_elements(self):
        assert len(_DEFAULT_WEIGHTS) == 8

    @pytest.mark.parametrize("domain", list(_DOMAIN_WEIGHTS.keys()))
    def test_domain_weights_sum_to_one(self, domain):
        w = _DOMAIN_WEIGHTS[domain]
        assert len(w) == 8, f"{domain} weights have {len(w)} elements, expected 8"
        assert math.isclose(sum(w), 1.0, abs_tol=1e-9), (
            f"{domain} weights sum to {sum(w)}, expected 1.0"
        )

    @pytest.mark.parametrize("domain", list(_DOMAIN_WEIGHTS.keys()))
    def test_domain_weights_all_nonnegative(self, domain):
        for i, w in enumerate(_DOMAIN_WEIGHTS[domain]):
            assert w >= 0, f"{domain}[{i}] = {w}, expected >= 0"

    def test_derive_weights_no_actions_returns_default(self):
        assert _derive_weights(None) == _DEFAULT_WEIGHTS
        assert _derive_weights([]) == _DEFAULT_WEIGHTS

    def test_derive_weights_always_sums_to_one(self):
        """Any domain keyword in actions must produce weights summing to 1."""
        for domain in _DOMAIN_WEIGHTS:
            actions = [{"domain": domain}]
            w = _derive_weights(actions)
            assert math.isclose(sum(w), 1.0, abs_tol=1e-9), (
                f"_derive_weights({domain}) sums to {sum(w)}"
            )


# ── Score bound invariants ──────────────────────────────────────


class TestScoreBounds:
    """All dimension scores and overall score must be in [0, 1]."""

    @pytest.fixture
    def conflict_assessments(self):
        return [
            {
                "country": "Russia",
                "verdict": "CONFLICT",
                "confidence": 0.9,
                "agency": "MoD",
                "objective_text": "Arctic sovereignty claim with military buildup near disputed waters",
                "reasoning": "High tension",
                "citations": ["src1"],
                "evidence_quote": "Deployed icebreakers",
            }
        ]

    @pytest.fixture
    def satisfied_assessments(self):
        return [
            {
                "country": "Norway",
                "verdict": "SATISFIED",
                "confidence": 0.8,
                "agency": "MFA",
                "objective_text": "Cooperative Arctic policy",
                "reasoning": "Aligned",
                "citations": ["src2"],
                "evidence_quote": "Agreement signed",
            }
        ]

    def test_compute_risk_scores_bounded(self, conflict_assessments):
        profile = compute_risk(
            conflict_assessments, [], scenario_text="Arctic sovereignty dispute"
        )
        assert 0.0 <= profile.overall_score <= 1.0
        for dim in profile.dimensions:
            assert 0.0 <= dim.score <= 1.0, (
                f"{dim.name} score {dim.score} out of bounds"
            )

    def test_compute_risk_empty_inputs(self):
        profile = compute_risk([], [], scenario_text="")
        assert 0.0 <= profile.overall_score <= 1.0
        for dim in profile.dimensions:
            assert 0.0 <= dim.score <= 1.0

    def test_compute_risk_all_satisfied_low_risk(self, satisfied_assessments):
        """Purely satisfied assessments should produce low risk (dampener floors at 0.3)."""
        profile = compute_risk(satisfied_assessments * 5, [], scenario_text="")
        # No conflict keywords, dampened by satisfied ratio → should be low
        assert profile.overall_score < 0.5

    def test_compute_risk_high_conflict_bounded(self, conflict_assessments):
        """Even extreme conflict doesn't push scores above 1.0."""
        many_conflicts = conflict_assessments * 20
        cross = [{"country": "Russia", "description": "x"} for _ in range(5)]
        profile = compute_risk(
            many_conflicts, cross, scenario_text="annexation breach missile war"
        )
        assert profile.overall_score <= 1.0
        for dim in profile.dimensions:
            assert dim.score <= 1.0, f"{dim.name} score {dim.score} > 1.0"

    def test_eight_dimensions_always_produced(self, conflict_assessments):
        profile = compute_risk(conflict_assessments, [])
        assert len(profile.dimensions) == 8
        dim_names = {d.name for d in profile.dimensions}
        expected = {
            "sovereignty",
            "treaty",
            "military",
            "maritime",
            "environmental",
            "diplomatic",
            "economic",
            "cascade",
        }
        assert dim_names == expected

    def test_risk_level_assignment(self):
        """RiskLevel is assigned based on score and dimension pattern."""
        profile = compute_risk([], [], scenario_text="")
        assert profile.overall in (
            RiskLevel.LOW,
            RiskLevel.MEDIUM,
            RiskLevel.HIGH,
            RiskLevel.CRITICAL,
        )


# ── Evidence dampening invariants ───────────────────────────────


class TestEvidenceDampening:
    """Dampened scores must never exceed raw scores."""

    def test_dampener_values_bounded(self):
        """All dampeners are in (0, 1]."""
        for state, d in _EVIDENCE_DAMPENERS.items():
            assert 0 < d <= 1.0, f"Dampener {state}={d} out of (0, 1]"

    def test_full_dampener_is_identity(self):
        assert _EVIDENCE_DAMPENERS["FULL"] == 1.0

    def test_decline_less_than_qualified(self):
        assert _EVIDENCE_DAMPENERS["DECLINE"] < _EVIDENCE_DAMPENERS["QUALIFIED"]

    def test_dampened_score_leq_raw(self):
        """For any raw score, dampened_score = raw * dampener <= raw."""
        for raw in [0.0, 0.25, 0.5, 0.75, 1.0]:
            for state, dampener in _EVIDENCE_DAMPENERS.items():
                dampened = raw * dampener
                assert dampened <= raw + 1e-9, (
                    f"raw={raw}, state={state}: dampened={dampened} > raw"
                )

    def test_apply_thresholds_dampening(self):
        """apply_thresholds with assessments must produce dampened_score <= raw_score."""
        dims = [
            RiskDimension(name=n, score=0.6)
            for n in [
                "sovereignty",
                "treaty",
                "military",
                "maritime",
                "environmental",
                "diplomatic",
                "economic",
                "cascade",
            ]
        ]
        profile = RiskProfile(
            overall=RiskLevel.MEDIUM,
            overall_score=0.6,
            dimensions=dims,
        )
        # Provide weak assessments so DECLINE dampening kicks in
        weak_assessments = [
            {
                "country": "X",
                "verdict": "INSUFFICIENT_EVIDENCE",
                "confidence": 0.2,
                "citations": [],
                "evidence_quote": "",
                "objective_text": "test",
                "reasoning": "weak",
            }
        ]
        result = apply_thresholds(profile, assessments=weak_assessments)
        for dim in result["dimensions"]:
            if dim.get("raw_score") is not None:
                assert dim["score"] <= dim["raw_score"] + 1e-9, (
                    f"{dim['name']}: dampened {dim['score']} > raw {dim['raw_score']}"
                )


# ── Decision threshold invariants ───────────────────────────────


class TestDecisionThresholds:
    """Decision logic must be monotonic and consistent with preset ordering."""

    def test_preset_ordering(self):
        """Conservative has lower thresholds than balanced, which is lower than aggressive."""
        c = RISK_PRESETS["conservative"]
        b = RISK_PRESETS["balanced"]
        a = RISK_PRESETS["aggressive"]
        assert c["t1"] < b["t1"] < a["t1"]
        assert c["t2"] < b["t2"] < a["t2"]

    def test_t1_less_than_t2(self):
        """For every preset, t1 < t2."""
        for name, p in RISK_PRESETS.items():
            assert p["t1"] < p["t2"], f"{name}: t1={p['t1']} >= t2={p['t2']}"

    @pytest.mark.parametrize("preset", list(RISK_PRESETS.keys()))
    def test_band_boundary_green_amber_red(self, preset):
        """Score just below t1 → GREEN, at t1 → AMBER, at t2 → RED."""
        p = RISK_PRESETS[preset]
        t1, t2 = p["t1"], p["t2"]
        assert _band_for_score(t1 - 0.001, t1, t2) == RiskBand.GREEN
        assert _band_for_score(t1, t1, t2) == RiskBand.AMBER
        assert _band_for_score(t2, t1, t2) == RiskBand.RED

    def test_nogo_with_two_red_bands(self):
        """Two RED bands → NO-GO regardless of overall score."""
        bands = [RiskBand.RED, RiskBand.RED] + [RiskBand.GREEN] * 6
        assert _overall_decision(bands, overall_score=0.2, t2=0.55) == "NO-GO"

    def test_nogo_with_high_overall(self):
        """Overall score >= t2 → NO-GO even with all GREEN bands."""
        bands = [RiskBand.GREEN] * 8
        assert _overall_decision(bands, overall_score=0.55, t2=0.55) == "NO-GO"

    def test_go_with_all_green_low_score(self):
        """All GREEN bands + low score → GO."""
        bands = [RiskBand.GREEN] * 8
        assert _overall_decision(bands, overall_score=0.1, t2=0.55) == "GO"

    def test_conditional_go_with_evidence_gaps(self):
        """GO + evidence gaps → CONDITIONAL GO."""
        bands = [RiskBand.GREEN] * 8
        assert (
            _overall_decision(bands, overall_score=0.1, t2=0.55, has_evidence_gaps=True)
            == "CONDITIONAL GO"
        )


# ── Structured boost invariants ─────────────────────────────────


class TestStructuredBoosts:
    """Structured boosts from actions/contradictions must be capped."""

    def test_structured_boost_cap(self):
        """No single dimension's structured boost exceeds 0.25."""
        actions = [
            {
                "action": "deploy",
                "domain": "military",
                "instrument": "unclos nato arctic council",
            }
        ]
        boosts = _extract_structured_boosts(actions)
        for dim, val in boosts.items():
            assert val <= 0.15 + 1e-9, f"action boost for {dim}={val} > 0.15"

    def test_contradiction_boost_cap(self):
        """Contradiction boosts per dimension capped at 0.20."""
        impacts = [
            {"contradiction_type": "territorial_claim"},
            {"contradiction_type": "military_posture"},
            {"contradiction_type": "sovereignty_dispute"},
        ] * 5  # lots of contradictions
        boosts = _extract_contradiction_boosts(impacts)
        for dim, val in boosts.items():
            assert val <= 0.20 + 1e-9, f"contradiction boost for {dim}={val} > 0.20"


# ── Keyword scoring invariants ──────────────────────────────────


class TestKeywordScoring:
    """Weighted keyword score is bounded and monotonic."""

    def test_empty_text_returns_zero(self):
        assert _weighted_keyword_score("", [("test", 1.0)]) == 0.0

    def test_score_bounded_zero_one(self):
        kws = [("test", 2.0), ("word", 1.5)]
        for text in ["", "test", "test word", "test word test word test"]:
            score = _weighted_keyword_score(text, kws)
            assert 0.0 <= score <= 1.0, f"score={score} for '{text}'"

    def test_more_keywords_higher_score(self):
        """Matching more keywords should not decrease the score."""
        kws = [("sovereignty", 2.0), ("claim", 1.5), ("territory", 1.0)]
        s1 = _weighted_keyword_score("sovereignty", kws)
        s2 = _weighted_keyword_score("sovereignty claim", kws)
        s3 = _weighted_keyword_score("sovereignty claim territory", kws)
        assert s1 <= s2 + 1e-9
        assert s2 <= s3 + 1e-9
