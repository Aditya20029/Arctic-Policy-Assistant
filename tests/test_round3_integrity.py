"""Tests for Round 3 integrity improvements:
1. Unified URL canonicalization
2. Nordic language detection (script-based)
3. Phrase boosts for legal terms in FTS5
4. MRR + Authority@K in golden eval
"""
import pytest

# ── 1. URL Canonicalization ──

from app.text_utils import canonicalize_url, canonical_source_id


class TestCanonicalizeUrl:
    """Test unified URL canonicalization."""

    def test_strips_utm_params(self):
        url = "https://example.com/article?utm_source=twitter&utm_medium=social&id=123"
        result = canonicalize_url(url)
        assert "utm_source" not in result
        assert "utm_medium" not in result
        assert "id=123" in result

    def test_strips_fbclid(self):
        url = "https://example.com/page?fbclid=abc123&topic=arctic"
        result = canonicalize_url(url)
        assert "fbclid" not in result
        assert "topic=arctic" in result

    def test_strips_trailing_slash(self):
        assert canonicalize_url("https://example.com/path/") == "https://example.com/path"

    def test_preserves_root_slash(self):
        result = canonicalize_url("https://example.com/")
        assert result.endswith("/")

    def test_lowercases_host(self):
        result = canonicalize_url("https://EXAMPLE.COM/Path")
        assert "example.com" in result
        # Path case is preserved
        assert "/Path" in result

    def test_drops_fragment(self):
        result = canonicalize_url("https://example.com/page#section2")
        assert "#" not in result

    def test_removes_default_port_https(self):
        result = canonicalize_url("https://example.com:443/page")
        assert ":443" not in result

    def test_removes_default_port_http(self):
        result = canonicalize_url("http://example.com:80/page")
        assert ":80" not in result

    def test_preserves_non_default_port(self):
        result = canonicalize_url("https://example.com:8080/page")
        assert ":8080" in result

    def test_removes_index_html(self):
        result = canonicalize_url("https://example.com/dir/index.html")
        assert "index.html" not in result
        assert result.endswith("/dir")

    def test_removes_index_htm(self):
        result = canonicalize_url("https://example.com/dir/index.htm")
        assert "index.htm" not in result

    def test_sorts_query_params(self):
        url1 = "https://example.com/search?b=2&a=1"
        url2 = "https://example.com/search?a=1&b=2"
        assert canonicalize_url(url1) == canonicalize_url(url2)

    def test_no_query_string(self):
        result = canonicalize_url("https://example.com/article")
        assert result == "https://example.com/article"

    def test_empty_path(self):
        result = canonicalize_url("https://example.com")
        assert "example.com" in result


class TestCanonicalSourceId:
    """Test canonical source ID generation."""

    def test_deterministic(self):
        assert canonical_source_id("https://example.com/page") == canonical_source_id("https://example.com/page")

    def test_starts_with_c(self):
        assert canonical_source_id("https://example.com").startswith("C")

    def test_same_id_for_url_variants(self):
        """URL variants (trailing slash, UTM params) must produce the same source ID."""
        id1 = canonical_source_id("https://example.com/article")
        id2 = canonical_source_id("https://example.com/article/")
        id3 = canonical_source_id("https://example.com/article?utm_source=twitter")
        id4 = canonical_source_id("https://EXAMPLE.COM/article")
        assert id1 == id2 == id3 == id4

    def test_different_pages_different_ids(self):
        id1 = canonical_source_id("https://example.com/page1")
        id2 = canonical_source_id("https://example.com/page2")
        assert id1 != id2


# ── 2. Language Detection (Script-Based) ──

from app.text_utils import detect_language


class TestDetectLanguage:
    """Test Unicode script-based language detection."""

    def test_english_text(self):
        assert detect_language("The Arctic Council promotes cooperation among Arctic nations.") == "en"

    def test_norwegian_text_classified_as_en(self):
        """Norwegian text with ø/å should be classified as 'en' (Latin-script, BM25-safe)."""
        text = "Regjeringen ønsker å styrke Norges posisjon i Arktis. Svalbard og Barentsregionen er viktige områder."
        assert detect_language(text) == "en"

    def test_swedish_text_classified_as_en(self):
        text = "Arktiska rådet är ett mellanstatligt forum. Sverige deltar aktivt i arbetet för hållbar utveckling."
        assert detect_language(text) == "en"

    def test_finnish_text_classified_as_en(self):
        text = "Arktinen neuvosto edistää yhteistyötä arktisella alueella. Suomi on aktiivinen jäsen."
        assert detect_language(text) == "en"

    def test_russian_text_detected(self):
        text = "Арктический совет является ведущим межправительственным форумом содействия сотрудничеству в Арктике."
        assert detect_language(text) == "ru"

    def test_chinese_text_detected(self):
        text = "北极理事会是促进北极地区合作的主要政府间论坛。中国作为观察员国参与其中。"
        assert detect_language(text) == "zh"

    def test_mixed_english_nordic_classified_as_en(self):
        """A document mixing English with Norwegian names/terms should still be 'en'."""
        text = "The Tromsø Declaration (2009) outlined Norwegian Arctic policy. Regjeringen emphasized Svalbard."
        assert detect_language(text) == "en"

    def test_short_text_defaults_to_en(self):
        assert detect_language("Short") == "en"

    def test_empty_text_defaults_to_en(self):
        assert detect_language("") == "en"

    def test_accented_french_classified_as_en(self):
        """French text with accents (é, è, ê, ç) is Latin-script."""
        text = "Le Conseil de l'Arctique est un forum intergouvernemental. La France participe en tant qu'observateur."
        assert detect_language(text) == "en"


# ── 3. Phrase Detection for Legal Terms ──

from app.query_expansion import extract_phrases, build_idf_fts_query, _sanitize_fts_phrase


class TestExtractPhrases:
    """Test legal/policy phrase extraction from queries."""

    def test_user_quoted_phrase(self):
        phrases = extract_phrases('What does "innocent passage" mean under UNCLOS?')
        assert "innocent passage" in phrases

    def test_article_reference(self):
        phrases = extract_phrases("Does Article 234 of UNCLOS apply to the Northern Sea Route?")
        assert any("article 234" in p for p in phrases)

    def test_section_reference(self):
        phrases = extract_phrases("Section 5 of the Polar Code requires ice navigation training.")
        assert any("section 5" in p for p in phrases)

    def test_known_domain_phrase(self):
        phrases = extract_phrases("What are the continental shelf claims in the Arctic?")
        assert "continental shelf" in phrases

    def test_multiple_phrases(self):
        phrases = extract_phrases("How does innocent passage differ from transit passage in territorial seas?")
        assert "innocent passage" in phrases
        assert "transit passage" in phrases

    def test_northern_sea_route(self):
        phrases = extract_phrases("What regulations apply to the Northern Sea Route?")
        assert "northern sea route" in phrases

    def test_no_phrases_in_simple_query(self):
        phrases = extract_phrases("What is Russia's Arctic policy?")
        # No multi-word legal phrases in this query
        assert "continental shelf" not in phrases

    def test_deduplication(self):
        """Phrases should not be duplicated."""
        phrases = extract_phrases('"innocent passage" and innocent passage rights')
        assert phrases.count("innocent passage") == 1

    def test_freedom_of_navigation(self):
        phrases = extract_phrases("Does freedom of navigation apply in the Arctic?")
        assert "freedom of navigation" in phrases


class TestBuildIdfFtsQueryWithPhrases:
    """Test that phrase boosts are injected into the FTS5 query."""

    def test_phrases_in_should_group(self):
        fts = build_idf_fts_query(
            must=["russia"],
            should=["shipping"],
            phrases=["northern sea route"],
        )
        assert '"russia"' in fts
        assert '"shipping"' in fts
        assert '"northern sea route"' in fts

    def test_phrases_only(self):
        fts = build_idf_fts_query(must=[], should=[], phrases=["innocent passage"])
        assert '"innocent passage"' in fts

    def test_no_phrases(self):
        fts = build_idf_fts_query(must=["russia"], should=["policy"], phrases=[])
        assert '"russia"' in fts
        assert '"policy"' in fts

    def test_phrases_none(self):
        """Backward compatible: phrases=None should work like before."""
        fts = build_idf_fts_query(must=["russia"], should=["policy"])
        assert '"russia"' in fts


# ── 4. Eval Metrics: MRR + Authority@K ──

from scripts.eval_labeled_retrieval import _diff_report


class TestDiffReportWithNewMetrics:
    """Test regression diff includes MRR and Authority@K."""

    def _make_summary(self, mrr=0.5, authority=0.7, **kwargs):
        return {
            "timestamp": "2026-03-03T10:00:00",
            "avg_source_hit_rate": kwargs.get("src_hit", 0.8),
            "avg_evidence_hit_rate": kwargs.get("ev_hit", 0.7),
            "avg_unique_sources": 6.5,
            "gate_pass_rate": 0.9,
            "avg_retrieval_time_ms": 200,
            "avg_mrr": mrr,
            "avg_authority_at_k": authority,
            "results": kwargs.get("results", []),
        }

    def test_diff_includes_mrr(self):
        report = _diff_report(self._make_summary(mrr=0.6), self._make_summary(mrr=0.5))
        assert "MRR" in report

    def test_diff_includes_authority(self):
        report = _diff_report(self._make_summary(authority=0.8), self._make_summary(authority=0.7))
        assert "Authority" in report

    def test_mrr_regression_detected(self):
        """MRR dropping by >2pp should trigger regression."""
        baseline = self._make_summary(mrr=0.6)
        current = self._make_summary(mrr=0.5)
        report = _diff_report(current, baseline)
        # MRR is in the "other" category with arrow notation
        assert "↓" in report


# ── 5. FTS5 Phrase Escaping Safety ──


class TestSanitizeFtsPhrase:
    """Test _sanitize_fts_phrase strips FTS5 metacharacters."""

    def test_clean_phrase_unchanged(self):
        assert _sanitize_fts_phrase("innocent passage") == "innocent passage"

    def test_strips_double_quotes(self):
        result = _sanitize_fts_phrase('innocent "passage"')
        assert '"' not in result
        assert "innocent" in result
        assert "passage" in result

    def test_strips_parentheses(self):
        result = _sanitize_fts_phrase("article 234(1)")
        assert "(" not in result
        assert ")" not in result
        assert "article" in result
        assert "234" in result

    def test_strips_asterisk(self):
        result = _sanitize_fts_phrase("arctic*policy")
        assert "*" not in result

    def test_strips_caret(self):
        result = _sanitize_fts_phrase("^initial token")
        assert "^" not in result

    def test_strips_brackets(self):
        result = _sanitize_fts_phrase("term [note]")
        assert "[" not in result
        assert "]" not in result

    def test_collapses_whitespace(self):
        result = _sanitize_fts_phrase("  innocent   passage  ")
        assert result == "innocent passage"

    def test_empty_after_strip(self):
        result = _sanitize_fts_phrase('"()*^')
        assert result == ""


class TestPhraseEscapingIntegration:
    """Test that phrase extraction + query building is injection-safe."""

    def test_quoted_phrase_with_embedded_quotes(self):
        """A user query with nested quotes should not break FTS5."""
        phrases = extract_phrases('What does "right of \\"innocent\\" passage" mean?')
        for p in phrases:
            assert '"' not in p

    def test_article_ref_with_parens_sanitized(self):
        """Article 234(1) should have parens stripped in extracted phrase."""
        phrases = extract_phrases("Does Article 234(1) apply here?")
        for p in phrases:
            assert "(" not in p
            assert ")" not in p

    def test_build_query_strips_residual_quotes(self):
        """build_idf_fts_query should handle phrases with residual quotes."""
        fts = build_idf_fts_query(
            must=["russia"],
            should=[],
            phrases=['innocent "passage"'],
        )
        # Should not have triple quotes (which would break FTS5)
        assert '"""' not in fts
        # The phrase content should still be present
        assert "innocent" in fts

    def test_build_query_empty_phrase_after_strip(self):
        """A phrase that becomes empty after sanitization should be skipped."""
        fts = build_idf_fts_query(
            must=["russia"],
            should=["policy"],
            phrases=['""', '()', ''],
        )
        # Should still produce a valid query with must+should
        assert '"russia"' in fts
        assert '"policy"' in fts

    def test_fts_operators_in_phrase_harmless(self):
        """FTS5 operator words inside a quoted phrase are not interpreted as operators."""
        phrases = extract_phrases('What about "passage NOT allowed" in law?')
        for p in phrases:
            # The word NOT inside a phrase is fine—it's inside quotes
            # Just verify no metacharacters leaked
            assert '"' not in p

    def test_legal_phrases_are_safe(self):
        """All hardcoded legal phrases should pass sanitization cleanly."""
        from app.query_expansion import _LEGAL_PHRASES
        for phrase in _LEGAL_PHRASES:
            sanitized = _sanitize_fts_phrase(phrase)
            assert sanitized == phrase, f"Legal phrase '{phrase}' was modified by sanitization"


# ── 6. Pre-gate Agreement Signal with Empty Vector Results ──

from app.retrievers.curated_sqlite import _evidence_pre_gate


class TestPreGateBm25Only:
    """Test that the pre-gate works correctly in BM25-only mode (no vector results)."""

    def test_no_vector_results_agreement_not_penalized(self):
        """When vec_ids is empty, agreement_weak should be False (not penalized)."""
        rrf = {"c1": 0.04, "c2": 0.03, "c3": 0.02}
        sorted_merged = [
            {"source_id": "S1", "hybrid_score": 0.04},
            {"source_id": "S2", "hybrid_score": 0.03},
            {"source_id": "S3", "hybrid_score": 0.02},
        ]
        gate = _evidence_pre_gate(
            rrf,
            primary_bm25_ids=["c1", "c2", "c3"],
            primary_vec_ids=[],  # no vector search
            sorted_merged=sorted_merged,
            top_rrf_threshold=0.030,
        )
        # Score is above threshold, diversity is OK (3 sources) → should pass
        assert not gate["insufficient"], f"Gate fired unexpectedly: {gate}"

    def test_bm25_only_borderline_score_passes_without_agreement_penalty(self):
        """BM25-only with decent score should pass even without vector agreement."""
        rrf = {"c1": 0.035, "c2": 0.020}
        sorted_merged = [
            {"source_id": "S1", "hybrid_score": 0.035},
            {"source_id": "S2", "hybrid_score": 0.020},
        ]
        gate = _evidence_pre_gate(
            rrf,
            primary_bm25_ids=["c1", "c2"],
            primary_vec_ids=[],
            sorted_merged=sorted_merged,
            top_rrf_threshold=0.030,
        )
        assert not gate["insufficient"]

    def test_bm25_only_weak_score_still_fires(self):
        """BM25-only with genuinely weak score + low diversity should still fire."""
        rrf = {"c1": 0.015}
        sorted_merged = [{"source_id": "S1", "hybrid_score": 0.015}]
        gate = _evidence_pre_gate(
            rrf,
            primary_bm25_ids=["c1"],
            primary_vec_ids=[],
            sorted_merged=sorted_merged,
            top_rrf_threshold=0.030,
        )
        # Score weak + diversity weak → insufficient (agreement not counted)
        assert gate["insufficient"]

    def test_empty_rrf_returns_insufficient(self):
        """Empty rrf_scores should always return insufficient."""
        gate = _evidence_pre_gate({}, [], [], [])
        assert gate["insufficient"]
        assert gate["reason"] == "no_results"

    def test_with_vector_results_agreement_still_checked(self):
        """When vector results exist, agreement should still be checked normally."""
        rrf = {"c1": 0.04, "c2": 0.035}
        sorted_merged = [
            {"source_id": "S1", "hybrid_score": 0.04},
            {"source_id": "S2", "hybrid_score": 0.035},
        ]
        gate = _evidence_pre_gate(
            rrf,
            primary_bm25_ids=["c1", "c2", "c3", "c4", "c5"],
            primary_vec_ids=["c10", "c11", "c12", "c13", "c14"],  # completely different
            sorted_merged=sorted_merged,
            top_rrf_threshold=0.030,
        )
        # Score is OK but agreement is 0 (no overlap) → not insufficient
        # because score_weak is False (0.04 > 0.030)
        assert not gate["insufficient"]


# ── 7. Offline Eval Configuration ──


class TestOfflineEvalConfig:
    """Test that offline eval env var configuration works."""

    def test_query_understanding_disabled_flag(self):
        """QUERY_UNDERSTANDING_ENABLED=false should be recognized by config."""
        import os
        old = os.environ.get("QUERY_UNDERSTANDING_ENABLED")
        try:
            os.environ["QUERY_UNDERSTANDING_ENABLED"] = "false"
            # Force reimport to pick up new env
            import importlib
            import app.config
            importlib.reload(app.config)
            assert app.config.QUERY_UNDERSTANDING_ENABLED is False
        finally:
            if old is not None:
                os.environ["QUERY_UNDERSTANDING_ENABLED"] = old
            else:
                os.environ.pop("QUERY_UNDERSTANDING_ENABLED", None)
            import importlib
            import app.config
            importlib.reload(app.config)

    def test_openai_key_optional_at_import(self):
        """Config should import without raising even if OPENAI_API_KEY is empty."""
        # This test verifies config.py no longer uses must_env for OPENAI_API_KEY
        import app.config
        # Just importing should not crash — the key is validated at call time
        assert hasattr(app.config, "OPENAI_API_KEY")
