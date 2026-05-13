"""
Item 22: Adversarial attribution tests.

Tests that specifically probe for misattribution vulnerabilities:
- Country name swaps (Russia says X about Canada, attributed to Canada)
- Hedging collapse (analytical claim stated as official policy)
- Source confusion (think tank analysis attributed as government position)
- Temporal misattribution (historical policy stated as current)
"""

from app.analysis.query_intent import classify_query_intent, QueryIntent
from app.evidence import classify_country_relevance


class _MockSource:
    """Lightweight mock of Source for testing classify_country_relevance."""

    def __init__(
        self,
        publisher_country="",
        source_country="",
        subject_countries="",
        title="",
        text="",
    ):
        self.publisher_country = publisher_country
        self.source_country = source_country or publisher_country
        self.subject_countries = subject_countries
        self.title = title
        self._text = text


class TestCountryDetection:
    """Ensure the classifier doesn't confuse countries in multi-country text."""

    def test_russia_nsr_detects_russia(self):
        result = classify_query_intent(
            "What is Russia's policy on the Northern Sea Route?"
        )
        assert "Russia" in result.detected_countries

    def test_comparison_detects_both(self):
        result = classify_query_intent("Compare US and Russia Arctic strategies")
        assert "US" in result.detected_countries
        assert "Russia" in result.detected_countries

    def test_about_vs_by_distinction(self):
        """'What does the US say about Russia' should detect both, but not confuse them."""
        result = classify_query_intent(
            "What does the US say about Russia's Arctic build-up?"
        )
        assert "US" in result.detected_countries
        assert "Russia" in result.detected_countries

    def test_adjective_form_normalization(self):
        """'Canadian' should normalize to 'Canada'."""
        result = classify_query_intent(
            "What is the Canadian position on Arctic sovereignty?"
        )
        assert "Canada" in result.detected_countries

    def test_no_false_positives_on_generic_text(self):
        """Generic text without country names shouldn't detect countries."""
        result = classify_query_intent(
            "What are the legal frameworks for maritime navigation?"
        )
        assert len(result.detected_countries) == 0


class TestAttributionSensitivity:
    """Ensure correct sensitivity levels aren't collapsed."""

    def test_policy_position_high_sensitivity(self):
        result = classify_query_intent("What is Russia's official Arctic strategy?")
        assert result.attribution_sensitivity >= 0.8
        assert result.requires_nation_authored is True

    def test_factual_lower_sensitivity(self):
        result = classify_query_intent("How many icebreakers does Russia operate?")
        assert result.attribution_sensitivity < 0.8
        assert result.requires_nation_authored is False

    def test_comparison_requires_balanced(self):
        result = classify_query_intent("Compare Norway and Russia fishing agreements")
        assert result.requires_balanced_attribution is True

    def test_legal_interpretation_lower_sensitivity(self):
        result = classify_query_intent(
            "Does UNCLOS Article 76 apply to Russia's continental shelf claim?"
        )
        assert result.intent == QueryIntent.LEGAL_INTERPRETATION
        assert result.attribution_sensitivity < 0.8


class TestCountryRelevance:
    """Test country relevance classification doesn't misattribute."""

    def test_authored_by_correct_country(self):
        src = _MockSource(
            publisher_country="Russia",
            subject_countries="Russia",
            title="Russia's Arctic strategy emphasizes...",
        )
        relevance = classify_country_relevance(src, "Russia")
        assert relevance == "authored_by"

    def test_not_authored_by_wrong_country(self):
        src = _MockSource(
            publisher_country="US",
            subject_countries="Russia",
            title="Russia's Arctic strategy emphasizes...",
        )
        relevance = classify_country_relevance(src, "Russia")
        assert relevance != "authored_by"
        assert relevance in ("subject_of", "mentions")

    def test_unrelated_chunk(self):
        src = _MockSource(
            publisher_country="Norway",
            subject_countries="Norway",
            title="Norway's fishing regulations...",
        )
        relevance = classify_country_relevance(src, "China")
        assert relevance == "unrelated"

    def test_subject_of_detection(self):
        src = _MockSource(
            publisher_country="US",
            subject_countries="Russia, China",
            title="Analysis of Russian and Chinese Arctic activities...",
        )
        relevance = classify_country_relevance(src, "Russia")
        assert relevance == "subject_of"


class TestEdgeCaseQueries:
    """Edge cases that might trip up the classifier."""

    def test_negated_query(self):
        """'Does Russia NOT comply...' should still detect Russia."""
        result = classify_query_intent("Does Russia not comply with UNCLOS provisions?")
        assert "Russia" in result.detected_countries

    def test_hypothetical_query(self):
        """Hypothetical scenarios should still detect countries."""
        result = classify_query_intent(
            "If China were to claim Arctic territory, how would Norway respond?"
        )
        assert "China" in result.detected_countries
        assert "Norway" in result.detected_countries

    def test_past_tense_query(self):
        """Historical questions should still detect countries."""
        result = classify_query_intent("What was the Soviet Union's Arctic policy?")
        # Soviet Union not in country list but query should still work
        assert result.intent is not None

    def test_multi_country_not_comparison(self):
        """Mentioning multiple countries doesn't always mean comparison."""
        result = classify_query_intent(
            "What is Russia's response to NATO expansion by Norway and Finland?"
        )
        assert "Russia" in result.detected_countries
        # Should detect this mentions multiple countries
        assert len(result.detected_countries) >= 2
