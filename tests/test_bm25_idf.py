"""Tests for IDF-weighted BM25 token selection."""

from app.query_expansion import (
    idf_select_tokens,
    build_idf_fts_query,
    sanitize_fts_query,
    sanitize_fts_query_idf,
    get_idf_scores,
)


class TestIdfSelectTokens:
    """Test IDF-weighted token selection logic."""

    def _mock_idf(self, tokens: list[str], rare: set[str]) -> dict[str, float]:
        """Helper: rare tokens get high IDF, common tokens get low IDF."""
        return {t: 10.0 if t.lower() in rare else 1.0 for t in tokens}

    def test_prefers_rare_terms(self):
        tokens = ["arctic", "policy", "icebreaker", "program", "russia", "fleet"]
        idf = self._mock_idf(tokens, rare={"icebreaker", "fleet"})
        must, should = idf_select_tokens(tokens, idf, top_k=4, must_terms=2)
        # "russia" is a country token — forced into must
        assert "russia" in must
        selected = [t.lower() for t in must + should]
        assert "icebreaker" in selected
        assert "fleet" in selected

    def test_forced_country_tokens_in_must(self):
        tokens = ["shipping", "regulations", "norway", "passage"]
        idf = self._mock_idf(tokens, rare={"passage"})
        must, should = idf_select_tokens(
            tokens,
            idf,
            top_k=4,
            must_terms=2,
            force_country=True,
            force_instrument=False,
        )
        assert "norway" in must

    def test_forced_instrument_tokens_in_must(self):
        tokens = ["requirements", "unclos", "article", "compliance"]
        idf = self._mock_idf(tokens, rare={"compliance"})
        must, should = idf_select_tokens(
            tokens,
            idf,
            top_k=4,
            must_terms=2,
            force_country=False,
            force_instrument=True,
        )
        must_lower = [t.lower() for t in must]
        assert "unclos" in must_lower or "article" in must_lower

    def test_empty_idf_returns_all_as_should(self):
        tokens = ["arctic", "shipping"]
        must, should = idf_select_tokens(tokens, {}, top_k=10, must_terms=2)
        assert must == []
        assert should == tokens

    def test_respects_top_k_limit(self):
        tokens = [f"term{i}" for i in range(20)]
        idf = {t: float(i) for i, t in enumerate(tokens)}
        must, should = idf_select_tokens(tokens, idf, top_k=5, must_terms=1)
        assert len(must) + len(should) <= 5


class TestBuildIdfFtsQuery:
    """Test FTS5 MATCH expression builder."""

    def test_must_and_should(self):
        result = build_idf_fts_query(["russia", "nsr"], ["shipping", "route"])
        assert '("russia" AND "nsr")' in result
        assert '("shipping" OR "route")' in result
        assert "AND" in result

    def test_must_only(self):
        result = build_idf_fts_query(["russia"], [])
        assert result == '"russia"'

    def test_should_only(self):
        result = build_idf_fts_query([], ["arctic", "shipping"])
        assert '"arctic" OR "shipping"' in result

    def test_empty_returns_fallback(self):
        result = build_idf_fts_query([], [])
        assert result == '"arctic"'

    def test_output_is_valid_fts5(self):
        """Ensure no empty groups or invalid syntax."""
        result = build_idf_fts_query(["a", "b"], ["c", "d", "e"])
        # Should not have empty parens or double operators
        assert "()" not in result
        assert "AND AND" not in result
        assert "OR OR" not in result


class TestSanitizeFtsQuery:
    """Test that the original sanitize_fts_query still works correctly."""

    def test_basic_query(self):
        result = sanitize_fts_query("Russia Arctic shipping routes")
        assert '"Russia"' in result
        assert '"Arctic"' in result
        assert '"shipping"' in result
        assert "OR" in result

    def test_stopwords_removed(self):
        result = sanitize_fts_query("what is the Arctic policy of Russia")
        assert '"what"' not in result
        assert '"the"' not in result
        assert '"Arctic"' in result
        assert '"Russia"' in result

    def test_empty_query_fallback(self):
        result = sanitize_fts_query("the is a")
        # When all tokens are stopwords, falls back to quoting the stripped input
        assert result.startswith('"') and result.endswith('"')

    def test_max_tokens_respected(self):
        long_query = " ".join(f"term{i}" for i in range(100))
        result = sanitize_fts_query(long_query, max_tokens=10)
        assert result.count('"') == 20  # 10 tokens × 2 quotes each


class TestGetIdfScores:
    """Test IDF score computation (requires DB, so tests graceful fallback)."""

    def test_missing_db_returns_empty(self):
        result = get_idf_scores("/nonexistent/path.db", ["arctic", "shipping"])
        assert result == {}

    def test_empty_tokens_returns_empty(self):
        result = get_idf_scores("/any/path.db", [])
        assert result == {}


class TestSanitizeFtsQueryIdf:
    """Test IDF-weighted FTS query builder with fallback."""

    def test_fallback_when_no_db(self):
        fts, info = sanitize_fts_query_idf(
            "Russia Arctic shipping",
            "/nonexistent.db",
        )
        # Should fall back to regular OR join
        assert "OR" in fts
        assert info["bm25_tokens_in"] > 0
        assert info.get("idf_fallback", False) is True

    def test_empty_query(self):
        fts, info = sanitize_fts_query_idf("the is a", "/nonexistent.db")
        assert info["bm25_tokens_in"] == 0
