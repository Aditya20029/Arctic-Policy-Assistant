"""Tests for HyDE deterministic fallback.

Verifies that when the LLM returns empty or short HyDE documents,
the system generates a deterministic fallback that:
  - Is always >= 80 chars
  - Contains relevant actors and instruments from the query
  - Returns a fallback reason string
  - Never returns empty
"""

import pytest

from app.retrievers.query_pipeline import (
    _build_fallback_hyde,
    _HYDE_TEMPLATES,
)


# ═══════════════════════════════════════════════════════════════════════════
# Core fallback generation
# ═══════════════════════════════════════════════════════════════════════════


class TestBuildFallbackHyde:
    """Test the deterministic HyDE fallback generator."""

    def test_minimum_length(self):
        """Fallback always produces >= 80 chars."""
        doc, reason = _build_fallback_hyde("What is UNCLOS?")
        assert len(doc) >= 80

    def test_never_empty(self):
        """Fallback never returns empty string."""
        doc, reason = _build_fallback_hyde("")
        assert doc and len(doc.strip()) > 0

    def test_short_query(self):
        """Even very short queries produce valid fallback."""
        doc, reason = _build_fallback_hyde("Arctic")
        assert len(doc) >= 80

    def test_reason_includes_type(self):
        """Fallback reason includes the detected query type."""
        _, reason = _build_fallback_hyde(
            "What does UNCLOS Article 76 say about continental shelf?",
            query_type="legal_provision",
        )
        assert "legal_provision" in reason

    def test_reason_includes_llm_hyde_empty(self):
        """Fallback reason starts with llm_hyde_empty."""
        _, reason = _build_fallback_hyde("Arctic policy")
        assert reason.startswith("llm_hyde_empty")


class TestFallbackActorInclusion:
    """Test that fallback includes actors from query/constraints."""

    def test_actors_from_constraints(self):
        """Actors provided in constraints appear in HyDE doc."""
        doc, _ = _build_fallback_hyde(
            "Compare Russia and Canada Arctic policies",
            query_type="comparison",
            constraints={
                "actors": ["Russia", "Canada"],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "Russia" in doc
        assert "Canada" in doc

    def test_actors_extracted_from_query(self):
        """If no constraints, actors are extracted from query text."""
        doc, _ = _build_fallback_hyde(
            "How does Norway approach Arctic resource development?",
        )
        assert "Norway" in doc

    def test_no_actors_uses_generic(self):
        """When no actors detected, uses 'Arctic states' generic."""
        doc, _ = _build_fallback_hyde(
            "What are the environmental challenges in the Arctic?",
            constraints={
                "actors": [],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "Arctic states" in doc


class TestFallbackInstrumentInclusion:
    """Test that fallback includes legal instruments."""

    def test_instrument_from_constraints(self):
        """Instrument in constraints appears in the doc."""
        doc, _ = _build_fallback_hyde(
            "What does UNCLOS say about continental shelf?",
            query_type="legal_provision",
            constraints={
                "actors": [],
                "instrument": "UNCLOS",
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "UNCLOS" in doc

    def test_instrument_from_anchors(self):
        """Instruments extracted via legal anchors when not in constraints."""
        doc, _ = _build_fallback_hyde(
            "What are the maritime shipping rules in the Arctic?",
        )
        # Should pick up UNCLOS from maritime/shipping anchor
        assert "UNCLOS" in doc

    def test_instrument_in_reason(self):
        """Reason records whether instrument was found."""
        _, reason = _build_fallback_hyde(
            "UNCLOS Article 76",
            constraints={
                "actors": [],
                "instrument": "UNCLOS",
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "instrument=yes" in reason

    def test_no_instrument_in_reason(self):
        """Reason records instrument=no when none found."""
        _, reason = _build_fallback_hyde(
            "What is the weather like?",
            constraints={
                "actors": [],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "instrument=no" in reason


class TestFallbackQueryTypeRouting:
    """Test that fallback uses the correct template per query type."""

    def test_legal_provision_template(self):
        """legal_provision queries use the legal template."""
        doc, _ = _build_fallback_hyde(
            "What does UNCLOS Article 234 say about ice-covered areas?",
            query_type="legal_provision",
            constraints={
                "actors": [],
                "instrument": "UNCLOS",
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "provisions" in doc.lower() or "obligations" in doc.lower()

    def test_comparison_template(self):
        """comparison queries use the comparison template."""
        doc, _ = _build_fallback_hyde(
            "Compare Russia and Norway Arctic strategies",
            query_type="comparison",
            constraints={
                "actors": ["Russia", "Norway"],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "comparative" in doc.lower() or "differences" in doc.lower()

    def test_factual_template(self):
        """factual queries use the factual template."""
        doc, _ = _build_fallback_hyde(
            "How many icebreakers does Russia operate?",
            query_type="factual",
            constraints={
                "actors": ["Russia"],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "data" in doc.lower() or "records" in doc.lower()

    def test_analytical_template(self):
        """analytical queries use the analytical template."""
        doc, _ = _build_fallback_hyde(
            "What are the strategic implications of Arctic militarization?",
            query_type="analytical",
        )
        assert "analysis" in doc.lower() or "implications" in doc.lower()

    def test_unknown_type_falls_back_to_analytical(self):
        """Unknown query type falls back to analytical template."""
        doc, _ = _build_fallback_hyde(
            "Tell me about the Arctic",
            query_type="unknown_type",
        )
        assert len(doc) >= 80  # still produces valid output

    def test_none_type_uses_classifier(self):
        """None query type triggers rule-based classification."""
        doc, reason = _build_fallback_hyde(
            "What does UNCLOS Article 76 say about continental shelf?",
            query_type=None,
        )
        assert len(doc) >= 80
        assert "type=" in reason


class TestFallbackJurisdiction:
    """Test jurisdiction inclusion in fallback."""

    def test_jurisdiction_from_constraints(self):
        """Jurisdiction in constraints appears in the doc."""
        doc, _ = _build_fallback_hyde(
            "What are the rules for the Northern Sea Route?",
            constraints={
                "actors": ["Russia"],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": "Northern Sea Route",
            },
        )
        assert "Northern Sea Route" in doc

    def test_default_jurisdiction(self):
        """When no jurisdiction, uses 'the Arctic region'."""
        doc, _ = _build_fallback_hyde(
            "General Arctic policy question",
            constraints={
                "actors": [],
                "instrument": None,
                "timeframe": None,
                "jurisdiction": None,
            },
        )
        assert "Arctic" in doc


class TestFallbackTemplateCompleteness:
    """Ensure all template types exist and produce valid output."""

    @pytest.mark.parametrize(
        "query_type", ["legal_provision", "comparison", "factual", "analytical"]
    )
    def test_all_types_have_templates(self, query_type):
        assert query_type in _HYDE_TEMPLATES

    @pytest.mark.parametrize(
        "query_type", ["legal_provision", "comparison", "factual", "analytical"]
    )
    def test_all_types_produce_output(self, query_type):
        doc, reason = _build_fallback_hyde(
            "What are Russia's Arctic policies?",
            query_type=query_type,
            constraints={
                "actors": ["Russia"],
                "instrument": "UNCLOS",
                "timeframe": None,
                "jurisdiction": "Arctic",
            },
        )
        assert len(doc) >= 80
        assert reason.startswith("llm_hyde_empty")
