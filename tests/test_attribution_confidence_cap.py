"""Tests for _apply_attribution_confidence_caps in scenario_pipeline.py."""

import pytest
from types import SimpleNamespace
from enum import Enum


# Import the function under test
from app.scenario_pipeline import _apply_attribution_confidence_caps


# Lightweight mock for PolicyAttributionLevel
class MockLevel(str, Enum):
    DIRECT_POLICY_EVIDENCE = "DIRECT_POLICY_EVIDENCE"
    MIXED_ATTRIBUTION = "MIXED_ATTRIBUTION"
    ONLY_SECONDARY_EVIDENCE = "ONLY_SECONDARY_EVIDENCE"
    NO_POLICY_BASIS = "NO_POLICY_BASIS"


def _make_par(level: MockLevel):
    return SimpleNamespace(level=level, signals={})


def _make_assessment(country, confidence, label="High"):
    return {
        "country": country,
        "confidence": confidence,
        "confidence_label": label,
        "confidence_drivers": {"label": label, "strength": "Strong"},
        "reasoning": "[POLICY] Some reasoning",
    }


def _make_intent(requires_nation_authored=True):
    return SimpleNamespace(requires_nation_authored=requires_nation_authored)


class TestAttributionConfidenceCaps:
    def test_caps_confidence_when_only_secondary(self):
        assessments = [_make_assessment("Norway", 0.82, "High")]
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}
        intent = _make_intent(requires_nation_authored=True)

        result = _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.50
        assert result["nation_authored_cap_applied"]["Norway"] == 1

    def test_caps_confidence_when_no_policy_basis(self):
        assessments = [_make_assessment("Norway", 0.75, "High")]
        policy = {"Norway": _make_par(MockLevel.NO_POLICY_BASIS)}
        intent = _make_intent(requires_nation_authored=True)

        _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.50

    def test_no_cap_when_direct_policy_evidence(self):
        assessments = [_make_assessment("China", 0.87, "High")]
        policy = {"China": _make_par(MockLevel.DIRECT_POLICY_EVIDENCE)}
        intent = _make_intent(requires_nation_authored=True)

        result = _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.87
        assert result["nation_authored_cap_applied"] == {}

    def test_no_cap_when_mixed_attribution(self):
        assessments = [_make_assessment("Norway", 0.65, "Medium")]
        policy = {"Norway": _make_par(MockLevel.MIXED_ATTRIBUTION)}
        intent = _make_intent(requires_nation_authored=True)

        _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.65

    def test_no_cap_when_requires_nation_authored_false(self):
        assessments = [_make_assessment("Norway", 0.82, "High")]
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}
        intent = _make_intent(requires_nation_authored=False)

        result = _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.82
        assert result["nation_authored_cap_applied"] == {}

    def test_no_cap_when_intent_is_none(self):
        assessments = [_make_assessment("Norway", 0.82, "High")]
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}

        _apply_attribution_confidence_caps(assessments, policy, None)

        assert assessments[0]["confidence"] == 0.82

    def test_cap_updates_label_to_low(self):
        assessments = [_make_assessment("Norway", 0.82, "High")]
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}
        intent = _make_intent(requires_nation_authored=True)

        _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence_label"] == "Low"
        assert assessments[0]["confidence_drivers"]["label"] == "Low"

    def test_cap_adds_reasoning_note(self):
        assessments = [_make_assessment("Norway", 0.82, "High")]
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}
        intent = _make_intent(requires_nation_authored=True)

        _apply_attribution_confidence_caps(assessments, policy, intent)

        assert "No Norway primary sources" in assessments[0]["reasoning"]

    def test_skips_already_below_cap(self):
        assessments = [_make_assessment("Norway", 0.35, "Low")]
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}
        intent = _make_intent(requires_nation_authored=True)

        result = _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.35
        assert result["nation_authored_cap_applied"] == {}

    def test_caps_multiple_countries_selectively(self):
        assessments = [
            _make_assessment("Norway", 0.82, "High"),
            _make_assessment("China", 0.87, "High"),
            _make_assessment("Norway", 0.62, "Medium"),
        ]
        policy = {
            "Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE),
            "China": _make_par(MockLevel.DIRECT_POLICY_EVIDENCE),
        }
        intent = _make_intent(requires_nation_authored=True)

        result = _apply_attribution_confidence_caps(assessments, policy, intent)

        assert assessments[0]["confidence"] == 0.50  # Norway capped
        assert assessments[1]["confidence"] == 0.87  # China untouched
        assert assessments[2]["confidence"] == 0.50  # Norway capped
        assert result["nation_authored_cap_applied"]["Norway"] == 2
        assert "China" not in result["nation_authored_cap_applied"]
