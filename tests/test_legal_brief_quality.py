"""Tests for legal brief quality improvements.

Covers:
- Legal scenario classification (NSR, NWP, sovereignty scenarios → legal_provision)
- Instrument detection (NSR/NWP → UNCLOS, Svalbard zone → Svalbard Treaty)
- Trust summary reasoning field is always present
- Existing analytical queries are NOT over-classified as legal_provision
"""

from __future__ import annotations

import pytest

from app.retrievers.query_pipeline import (
    _classify_query_type_fallback,
    _LEGAL_SCENARIO_PATTERN,
    _LEGAL_PROVISION_PATTERN,
    _QUERY_INSTRUMENT_PATTERNS,
)
from app.analysis.confidence_labels import compute_trust_summary


# ── Fix 1: Legal scenario classification ──


class TestLegalScenarioClassification:
    """Scenario descriptions raising legal questions should classify as legal_provision."""

    @pytest.mark.parametrize(
        "query",
        [
            "Russian icebreaker escorts Chinese vessel through Northern Sea Route",
            "Chinese warship transits Northwest Passage without notifying Canada",
            "Norway extends sovereignty claim over continental shelf near Svalbard",
            "Vessel exercises innocent passage through territorial sea of coastal state",
            "Transit passage through international strait blocked by coastal state",
            "Freedom of navigation operation in disputed exclusive economic zone",
            "State claims jurisdiction over ice-covered waters under Article 234",
        ],
        ids=[
            "nsr_escort",
            "nwp_transit",
            "sovereignty_claim",
            "innocent_passage",
            "transit_passage",
            "fonop",
            "article_234",
        ],
    )
    def test_legal_scenarios_classified_as_legal_provision(self, query: str):
        result = _classify_query_type_fallback(query)
        assert result == "legal_provision", (
            f"Expected 'legal_provision' for scenario: {query!r}, got {result!r}"
        )

    def test_legal_scenario_pattern_matches_nsr(self):
        assert _LEGAL_SCENARIO_PATTERN.search("northern sea route")

    def test_legal_scenario_pattern_matches_nwp(self):
        assert _LEGAL_SCENARIO_PATTERN.search("Northwest Passage")

    def test_legal_scenario_pattern_matches_sovereignty(self):
        assert _LEGAL_SCENARIO_PATTERN.search("sovereignty over Arctic waters")

    def test_legal_scenario_pattern_matches_innocent_passage(self):
        assert _LEGAL_SCENARIO_PATTERN.search("innocent passage through strait")


# ── Fix 1 (cont): No over-classification ──


class TestNoOverClassification:
    """Analytical queries should NOT be classified as legal_provision."""

    @pytest.mark.parametrize(
        "query,expected",
        [
            ("Compare Russian and Canadian Arctic strategies", "comparison"),
            ("How does climate change affect Arctic shipping routes?", "analytical"),
            ("What is the population of Svalbard?", "factual"),
            ("List NATO member states with Arctic territory", "factual"),
        ],
        ids=["comparison", "analytical", "factual_svalbard", "factual_nato"],
    )
    def test_non_legal_queries_not_legal_provision(self, query: str, expected: str):
        result = _classify_query_type_fallback(query)
        assert result != "legal_provision", (
            f"Query {query!r} should NOT be legal_provision, got {result!r}"
        )


# ── Fix 2: Instrument detection ──


class TestInstrumentDetection:
    """Maritime concepts should trigger correct instrument detection."""

    def _detect_instruments(self, text: str) -> list[str]:
        """Return list of instrument names matched in text."""
        found = []
        for pattern, name in _QUERY_INSTRUMENT_PATTERNS:
            if pattern.search(text):
                found.append(name)
        return found

    @pytest.mark.parametrize(
        "query",
        [
            "Northern Sea Route transit rights",
            "Northwest Passage legal status",
            "innocent passage territorial sea",
            "transit passage international strait",
            "freedom of navigation operation",
            "Article 234 ice-covered waters",
            "internal waters straight baselines",
        ],
        ids=[
            "nsr",
            "nwp",
            "innocent_passage",
            "transit_passage",
            "fonop",
            "article_234",
            "internal_waters",
        ],
    )
    def test_unclos_detected(self, query: str):
        instruments = self._detect_instruments(query)
        assert "UNCLOS" in instruments, (
            f"Expected UNCLOS for {query!r}, got {instruments}"
        )

    def test_svalbard_treaty_detected_for_zone(self):
        instruments = self._detect_instruments("Svalbard zone fishing rights")
        assert "Svalbard Treaty" in instruments

    def test_svalbard_treaty_detected_for_equal_enjoyment(self):
        instruments = self._detect_instruments("equal enjoyment of resources")
        assert "Svalbard Treaty" in instruments


# ── Fix 4: Trust summary reasoning ──


class TestTrustSummaryReasoning:
    """compute_trust_summary must always return a non-None reasoning field."""

    def test_empty_assessments_has_reasoning(self):
        result = compute_trust_summary([])
        assert "reasoning" in result
        assert result["reasoning"]

    def test_strong_trust_has_reasoning(self):
        assessments = [
            {
                "confidence": 0.9,
                "confidence_drivers": {
                    "authority": True,
                    "agreement": "High",
                    "freshness": "Fresh",
                    "coverage": True,
                },
            }
            for _ in range(5)
        ]
        result = compute_trust_summary(assessments)
        assert result["reasoning"]
        assert result["level"] == "Strong"

    def test_weak_trust_has_reasoning(self):
        assessments = [
            {
                "confidence": 0.3,
                "confidence_drivers": {
                    "authority": False,
                    "agreement": "Low",
                    "freshness": "Stale",
                    "coverage": False,
                },
            }
            for _ in range(3)
        ]
        result = compute_trust_summary(assessments)
        assert result["reasoning"]
        assert result["level"] == "Weak"

    def test_mixed_trust_has_reasoning(self):
        assessments = [
            {
                "confidence": 0.7,
                "confidence_drivers": {
                    "authority": True,
                    "agreement": "Medium",
                    "freshness": "Aging",
                    "coverage": True,
                },
            },
            {
                "confidence": 0.4,
                "confidence_drivers": {
                    "authority": False,
                    "agreement": "Low",
                    "freshness": "Stale",
                    "coverage": False,
                },
            },
        ]
        result = compute_trust_summary(assessments)
        assert result["reasoning"]

    def test_no_drivers_assessments(self):
        """Assessments without confidence_drivers should still produce reasoning."""
        assessments = [{"confidence": 0.5}, {"confidence": 0.6}]
        result = compute_trust_summary(assessments)
        assert "reasoning" in result
        assert result["reasoning"]
