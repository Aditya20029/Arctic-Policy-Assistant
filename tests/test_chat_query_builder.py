"""Tests for app.retrievers.chat_query_builder — rule-based query classification."""

from app.retrievers.chat_query_builder import (
    build_chat_queries,
    ChatQueryType,
    RECENCY_WEIGHTS,
    _extract_countries_from_text,
    merge_chat_and_curated_queries,
)


class TestLegalQueries:
    """Precise legal queries → 1 query, recency_weight=0.0."""

    def test_unclos_article(self):
        qt, queries, rw = build_chat_queries(
            "What is Russia's continental shelf claim under UNCLOS Article 76?"
        )
        assert qt == ChatQueryType.PRECISE_LEGAL
        assert len(queries) == 1
        assert rw == 0.0

    def test_svalbard_treaty(self):
        qt, queries, rw = build_chat_queries(
            "Does the Svalbard Treaty grant equal access to fisheries?"
        )
        assert qt == ChatQueryType.PRECISE_LEGAL
        assert rw == 0.0

    def test_polar_code(self):
        qt, queries, rw = build_chat_queries(
            "How does the Polar Code affect shipping in the Northern Sea Route?"
        )
        assert qt == ChatQueryType.PRECISE_LEGAL
        assert rw == 0.0

    def test_eez(self):
        qt, queries, rw = build_chat_queries(
            "What are Norway's exclusive economic zone boundaries in the Arctic?"
        )
        assert qt == ChatQueryType.PRECISE_LEGAL

    def test_ilo_169(self):
        qt, queries, rw = build_chat_queries(
            "How does ILO 169 apply to Sámi land rights?"
        )
        assert qt == ChatQueryType.PRECISE_LEGAL

    def test_continental_shelf(self):
        qt, queries, rw = build_chat_queries(
            "What is the continental shelf submission process for Denmark?"
        )
        assert qt == ChatQueryType.PRECISE_LEGAL


class TestComparisonQueries:
    """Comparison queries with ≥2 countries → per-entity expansion."""

    def test_compare_with_country_filter(self):
        qt, queries, rw = build_chat_queries(
            "Compare Arctic military strategies",
            country_filter=["US", "Russia", "Norway"],
        )
        assert qt == ChatQueryType.COMPARISON
        assert len(queries) >= 2  # original + per-country
        assert len(queries) <= 4
        assert rw == RECENCY_WEIGHTS[ChatQueryType.COMPARISON]

    def test_compare_with_countries_in_text(self):
        qt, queries, rw = build_chat_queries(
            "How do US and Russia differ in their Arctic shipping policies?"
        )
        assert qt == ChatQueryType.COMPARISON
        assert len(queries) >= 2

    def test_vs_with_countries(self):
        qt, queries, rw = build_chat_queries(
            "Norway vs Denmark on Svalbard fishing rights"
        )
        # Should detect comparison + countries
        # Note: "fishing rights" might also trigger legal
        # Legal takes priority in the cascade, which is correct
        assert qt in (ChatQueryType.COMPARISON, ChatQueryType.PRECISE_LEGAL)

    def test_compare_without_countries_falls_through(self):
        """Comparison keyword but <2 countries → not comparison type."""
        qt, queries, rw = build_chat_queries("Compare the benefits of Arctic shipping")
        # No countries detected → falls through to broad_policy
        assert qt != ChatQueryType.COMPARISON


class TestFactualQueries:
    """Factual questions → 1 query, default recency."""

    def test_how_many(self):
        qt, queries, rw = build_chat_queries(
            "How many icebreakers does Russia operate?"
        )
        assert qt == ChatQueryType.FACTUAL
        assert len(queries) == 1

    def test_when_did(self):
        qt, queries, rw = build_chat_queries(
            "When did Canada submit its continental shelf claim?"
        )
        # Could match legal or factual depending on cascade order
        # "continental shelf" triggers legal first
        assert qt in (ChatQueryType.PRECISE_LEGAL, ChatQueryType.FACTUAL)

    def test_who_is(self):
        qt, queries, rw = build_chat_queries(
            "Who is the current chair of the Arctic Council?"
        )
        assert qt == ChatQueryType.FACTUAL

    def test_how_long(self):
        qt, queries, rw = build_chat_queries(
            "How long is the Northern Sea Route compared to the Suez Canal route?"
        )
        assert qt == ChatQueryType.FACTUAL


class TestBroadPolicyQueries:
    """Broad policy questions → expand with country_filter."""

    def test_broad_no_filter(self):
        qt, queries, rw = build_chat_queries(
            "What are the main challenges for Arctic governance?"
        )
        assert qt == ChatQueryType.BROAD_POLICY
        assert len(queries) == 1
        assert rw == 0.15

    def test_broad_with_country_filter(self):
        qt, queries, rw = build_chat_queries(
            "What are the main challenges for Arctic governance?",
            country_filter=["Norway", "Russia"],
        )
        assert qt == ChatQueryType.BROAD_POLICY
        assert len(queries) >= 2  # original + country-specific
        assert len(queries) <= 4
        # Country-specific queries should mention countries
        assert any("Norway" in q for q in queries[1:])

    def test_max_4_queries(self):
        qt, queries, rw = build_chat_queries(
            "What are the main challenges?",
            country_filter=["US", "Russia", "Norway", "Denmark", "Sweden"],
        )
        assert len(queries) <= 4


class TestOriginalAlwaysIncluded:
    """The original question should always be in the query list."""

    def test_legal_includes_original(self):
        q = "What does UNCLOS say about the Arctic?"
        _, queries, _ = build_chat_queries(q)
        assert any(q[:50] in sq for sq in queries)

    def test_comparison_includes_original(self):
        q = "Compare US and Russia Arctic strategies"
        _, queries, _ = build_chat_queries(q)
        assert queries[0] == q

    def test_broad_includes_original(self):
        q = "What is the Arctic Council doing about climate change?"
        _, queries, _ = build_chat_queries(q)
        assert queries[0] == q


class TestCountryExtraction:
    """Test the _extract_countries_from_text helper."""

    def test_two_countries(self):
        countries = _extract_countries_from_text("how do US and Russia differ?")
        assert "US" in countries
        assert "Russia" in countries

    def test_demonyms(self):
        countries = _extract_countries_from_text("Norwegian and Finnish approaches")
        assert "Norway" in countries
        assert "Finland" in countries

    def test_dedup(self):
        countries = _extract_countries_from_text("US strategy, the US also, and USA")
        assert countries.count("US") == 1

    def test_greenland_maps_to_greenland(self):
        countries = _extract_countries_from_text("Greenland mineral rights")
        assert "Greenland" in countries

    def test_no_countries(self):
        countries = _extract_countries_from_text("Arctic shipping routes")
        assert countries == []


# ── merge_chat_and_curated_queries tests ──


class TestMergeChatAndCuratedQueries:
    """Tests for merge_chat_and_curated_queries()."""

    def test_no_curated_returns_chat_queries(self):
        result = merge_chat_and_curated_queries(
            ["raw query", "chat sub 1"], None, max_total=3
        )
        assert result[0] == "raw query"
        assert "chat sub 1" in result
        assert len(result) <= 3

    def test_no_curated_empty_list(self):
        result = merge_chat_and_curated_queries(["raw query"], [], max_total=3)
        assert result == ["raw query"]

    def test_novel_curated_queries_added(self):
        result = merge_chat_and_curated_queries(
            ["Arctic shipping policy"],
            [
                "Russia icebreaker fleet capabilities",
                "Norway maritime boundary disputes",
            ],
            max_total=3,
        )
        assert result[0] == "Arctic shipping policy"
        assert len(result) >= 2
        assert len(result) <= 3

    def test_duplicate_curated_filtered(self):
        """High-similarity curated sub-query should be filtered out."""
        result = merge_chat_and_curated_queries(
            ["Arctic shipping policy overview"],
            ["Arctic shipping policy overview details"],  # very similar
            max_total=3,
        )
        # Should not add the near-duplicate
        assert len(result) <= 2

    def test_entity_aware_prefers_new_countries(self):
        """Sub-queries with new country names should be preferred."""
        result = merge_chat_and_curated_queries(
            ["Arctic shipping routes"],
            [
                "Russia Arctic shipping Northern Sea Route",  # adds Russia
                "Arctic maritime transportation logistics",  # no new entities
            ],
            max_total=2,
        )
        assert result[0] == "Arctic shipping routes"
        # Should prefer Russia sub-query over the generic one
        assert len(result) == 2
        assert any("Russia" in q for q in result)

    def test_max_cap_respected(self):
        result = merge_chat_and_curated_queries(
            ["raw query"],
            [
                "sub 1 Norway policy",
                "sub 2 Russia defense",
                "sub 3 Canada Arctic",
                "sub 4 Denmark Greenland",
            ],
            max_total=3,
        )
        assert len(result) <= 3

    def test_raw_query_always_first(self):
        result = merge_chat_and_curated_queries(
            ["my raw question about Arctic"],
            ["Russia Arctic policy developments", "Norway defense strategy Arctic"],
            max_total=3,
        )
        assert result[0] == "my raw question about Arctic"

    def test_empty_chat_queries(self):
        result = merge_chat_and_curated_queries([], ["sub 1"], max_total=3)
        assert result == []

    def test_fills_with_chat_queries_if_curated_too_similar(self):
        """If all curated are too similar, fall back to chat queries."""
        result = merge_chat_and_curated_queries(
            ["Arctic policy overview", "Norway Arctic policy overview"],
            ["Arctic policy overview analysis"],  # too similar to raw
            max_total=3,
        )
        assert result[0] == "Arctic policy overview"
        # Should include the chat sub-query since curated was filtered
        assert len(result) >= 2
