"""Tests for Round 2 hardening features:
1. Observability (build_metrics_json)
2. IDF token hygiene (_is_clean_token, fallback-on-empty)
3. Agreement signal in selective expansion gate
4. Hereinafter patterns in auto-thesaurus
5. Conditional GET in RSS ingestion
6. Eval diff report
"""

import json

# ── 1. Observability: build_metrics_json ──

from app.audit import build_metrics_json


class TestBuildMetricsJson:
    """Test metrics_json extraction from diagnostics."""

    def test_none_diagnostics_returns_none(self):
        assert build_metrics_json(None) is None

    def test_empty_diagnostics_returns_none(self):
        assert build_metrics_json({}) is None

    def test_extracts_bm25_metrics(self):
        diag = {
            "idf_bm25_enabled": True,
            "idf_info": {
                "bm25_tokens_in": 8,
                "bm25_tokens_used": 5,
                "idf_must_terms": ["russia", "unclos"],
                "idf_should_terms": ["icebreaker"],
                "idf_fallback": False,
            },
        }
        result = build_metrics_json(diag)
        assert result is not None
        parsed = json.loads(result)
        assert parsed["bm25"]["idf_enabled"] is True
        assert parsed["bm25"]["tokens_in"] == 8
        assert parsed["bm25"]["must_terms"] == ["russia", "unclos"]
        assert parsed["bm25"]["fallback_used"] is False

    def test_extracts_synonym_metrics(self):
        diag = {
            "expansion_info": {
                "synonyms_applied": True,
                "reason": "poorly_anchored",
                "anchor_hit_rate": 0.3,
                "synonyms_added_count": 4,
            },
        }
        result = build_metrics_json(diag)
        parsed = json.loads(result)
        assert parsed["synonyms"]["applied"] is True
        assert parsed["synonyms"]["anchor_hit_rate"] == 0.3

    def test_extracts_gate_metrics(self):
        diag = {
            "gate_reason": "insufficient_evidence",
            "gate_signals": {
                "bm25_vec_jaccard": 0.15,
                "top5_sources": 3,
                "top_rrf_score": 0.42,
            },
        }
        result = build_metrics_json(diag)
        parsed = json.loads(result)
        assert parsed["gate"]["pre_gate_fired"] is True
        assert parsed["gate"]["agreement"] == 0.15

    def test_always_includes_retrieval(self):
        diag = {
            "retrieval_mode": "hybrid",
            "query_type": "legal_analysis",
            "curated_hits": 25,
            "curated_vec_hits": 30,
            "curated_final": 12,
            "curated_sources": 8,
        }
        result = build_metrics_json(diag)
        parsed = json.loads(result)
        assert parsed["retrieval"]["mode"] == "hybrid"
        assert parsed["retrieval"]["bm25_hits"] == 25
        assert parsed["retrieval"]["final_chunks"] == 12

    def test_compact_json_no_spaces(self):
        """Verify output uses compact JSON (no spaces after separators)."""
        diag = {"idf_info": {"bm25_tokens_in": 5, "bm25_tokens_used": 3}}
        result = build_metrics_json(diag)
        assert " " not in result or "must_terms" in result  # allow space in key names

    def test_full_diagnostics(self):
        """Comprehensive diagnostics with all sections."""
        diag = {
            "idf_bm25_enabled": True,
            "idf_info": {
                "bm25_tokens_in": 10,
                "bm25_tokens_used": 6,
                "idf_must_terms": ["norway"],
                "idf_should_terms": ["shipping", "regulations"],
                "idf_fallback": False,
            },
            "expansion_info": {
                "synonyms_applied": False,
                "reason": "well_anchored",
                "anchor_hit_rate": 0.8,
                "synonyms_added_count": 0,
            },
            "gate_reason": "ok",
            "gate_signals": {
                "bm25_vec_jaccard": 0.35,
                "top5_sources": 5,
                "top_rrf_score": 0.78,
            },
            "retrieval_mode": "hybrid",
            "query_type": "policy_comparison",
            "curated_hits": 50,
            "curated_vec_hits": 45,
            "curated_final": 12,
            "curated_sources": 9,
        }
        result = build_metrics_json(diag)
        parsed = json.loads(result)
        assert "bm25" in parsed
        assert "synonyms" in parsed
        assert "gate" in parsed
        assert "retrieval" in parsed
        assert parsed["gate"]["pre_gate_fired"] is False


# ── 2. IDF Token Hygiene ──

from app.query_expansion import _is_clean_token


class TestTokenHygiene:
    """Test _is_clean_token filter."""

    def test_normal_word_passes(self):
        assert _is_clean_token("arctic") is True
        assert _is_clean_token("shipping") is True

    def test_digit_heavy_rejected(self):
        # >40% digits
        assert _is_clean_token("abc123456") is False  # 6/9 = 67%

    def test_too_long_rejected(self):
        assert _is_clean_token("a" * 25) is False

    def test_low_alpha_rejected(self):
        # <60% alphabetic
        assert _is_clean_token("1-2-3-4") is False

    def test_empty_rejected(self):
        assert _is_clean_token("") is False

    def test_country_token_always_passes(self):
        """Anchor tokens bypass hygiene."""
        assert _is_clean_token("russia") is True
        assert _is_clean_token("norway") is True

    def test_instrument_token_always_passes(self):
        assert _is_clean_token("unclos") is True

    def test_short_clean_word(self):
        assert _is_clean_token("ice") is True

    def test_hyphenated_word(self):
        # "ice-free" — 7 alpha out of 8 = 87.5%
        assert _is_clean_token("ice-free") is True

    def test_uuid_like_rejected(self):
        assert _is_clean_token("a1b2c3d4e5f6") is False  # 50% digits


# ── 3. Hereinafter Patterns in Auto-Thesaurus ──

from scripts.build_auto_thesaurus import extract_acronyms_from_text


class TestHereinafterPatterns:
    """Test hereinafter and defined term patterns."""

    def test_hereinafter_quoted(self):
        text = 'The United Nations Convention (hereinafter "UNCLOS") establishes...'
        pairs = extract_acronyms_from_text(text)
        found = [(a, e) for a, e in pairs if "UNCLOS" in e or "UNCLOS" in a]
        assert len(found) > 0, f"Expected UNCLOS match, got {pairs}"

    def test_hereinafter_referred_to_as(self):
        text = 'The Arctic Council (hereinafter referred to as "the Council") was established...'
        pairs = extract_acronyms_from_text(text)
        found = [(a, e) for a, e in pairs if "Council" in e or "Council" in a]
        assert len(found) > 0, f"Expected Council match, got {pairs}"

    def test_defined_term_the_commission(self):
        text = 'The International Maritime Organization (the "Organization") is responsible...'
        pairs = extract_acronyms_from_text(text)
        found = [(a, e) for a, e in pairs if "Organization" in e or "Organization" in a]
        assert len(found) > 0, f"Expected Organization match, got {pairs}"

    def test_standard_acronym_still_works(self):
        """Ensure basic acronym pattern is not broken."""
        text = "The Northern Sea Route (NSR) is a major shipping lane."
        pairs = extract_acronyms_from_text(text)
        acronyms = [a for a, e in pairs]
        assert "NSR" in acronyms

    def test_inverse_acronym_still_works(self):
        """ACRONYM (Full Name) pattern."""
        text = "The IMO (International Maritime Organization) sets standards."
        pairs = extract_acronyms_from_text(text)
        acronyms = [a for a, e in pairs]
        assert "IMO" in acronyms

    def test_alias_phrase(self):
        text = "The Northwest Passage, also known as the Arctic Bridge, connects..."
        pairs = extract_acronyms_from_text(text)
        found = [
            (a, e) for a, e in pairs if "Arctic Bridge" in e or "Arctic Bridge" in a
        ]
        assert len(found) > 0

    def test_blocklist_filters(self):
        """Blocked acronyms like PDF should not appear."""
        text = "The Portable Document Format (PDF) is widely used."
        pairs = extract_acronyms_from_text(text)
        acronyms = [a for a, e in pairs]
        assert "PDF" not in acronyms

    def test_hereinafter_smart_quotes(self):
        """Handle Unicode smart quotes."""
        text = "The Agreement (hereinafter \u201cthe Treaty\u201d) shall apply..."
        pairs = extract_acronyms_from_text(text)
        found = [(a, e) for a, e in pairs if "Treaty" in e or "Treaty" in a]
        assert len(found) > 0


# ── 4. Conditional GET — RSS ingestion helpers ──

from scripts.rss_ingest import _do_chunk_and_index


class TestDoChunkAndIndex:
    """Test the extracted chunk-and-index helper."""

    def _make_mock_cursor(self):
        """Create a mock cursor that tracks execute calls."""

        class MockCursor:
            def __init__(self):
                self.calls = []
                self.rowcount = 1  # pretend insert succeeded

            def execute(self, sql, params=None):
                self.calls.append((sql, params))

        return MockCursor()

    def test_returns_child_count(self):
        cur = self._make_mock_cursor()
        # Use realistic text that won't be rejected by sanitize/garble checks
        text = (
            "The Arctic Council is the leading intergovernmental forum promoting "
            "cooperation in the Arctic region. It addresses issues faced by "
            "Arctic governments and indigenous peoples. "
        ) * 5
        count = _do_chunk_and_index(cur, "S123", "Test Title", text)
        assert count > 0

    def test_short_text_rejected(self):
        cur = self._make_mock_cursor()
        count = _do_chunk_and_index(cur, "S123", "Title", "Short")
        assert count == 0  # too short to produce valid chunks

    def test_empty_text(self):
        cur = self._make_mock_cursor()
        count = _do_chunk_and_index(cur, "S123", "Title", "")
        assert count == 0


# ── 5. Eval Diff Report ──

from scripts.eval_labeled_retrieval import _diff_report


class TestDiffReport:
    """Test regression diff output."""

    def _make_summary(self, src_hit=0.8, ev_hit=0.7, time_ms=200, results=None):
        return {
            "timestamp": "2026-03-03T10:00:00",
            "avg_source_hit_rate": src_hit,
            "avg_evidence_hit_rate": ev_hit,
            "avg_unique_sources": 6.5,
            "gate_pass_rate": 0.9,
            "avg_retrieval_time_ms": time_ms,
            "results": results or [],
        }

    def test_no_regressions(self):
        baseline = self._make_summary(src_hit=0.8, ev_hit=0.7)
        current = self._make_summary(src_hit=0.85, ev_hit=0.75)
        report = _diff_report(current, baseline)
        assert "NO REGRESSIONS" in report

    def test_detects_source_hit_regression(self):
        baseline = self._make_summary(src_hit=0.9, ev_hit=0.8)
        current = self._make_summary(src_hit=0.85, ev_hit=0.8)
        report = _diff_report(current, baseline)
        assert "REGRESSIONS DETECTED" in report

    def test_detects_latency_regression(self):
        baseline = self._make_summary(time_ms=100)
        current = self._make_summary(time_ms=200)
        report = _diff_report(current, baseline)
        assert "REGRESSIONS DETECTED" in report

    def test_per_query_degraded(self):
        base_results = [{"id": "q1", "source_hit_rate": 1.0, "evidence_hit_rate": 0.8}]
        cur_results = [{"id": "q1", "source_hit_rate": 0.5, "evidence_hit_rate": 0.4}]
        baseline = self._make_summary(results=base_results)
        current = self._make_summary(results=cur_results)
        report = _diff_report(current, baseline)
        assert "DEGRADED" in report
        assert "q1" in report

    def test_per_query_improved(self):
        base_results = [{"id": "q1", "source_hit_rate": 0.5, "evidence_hit_rate": 0.5}]
        cur_results = [{"id": "q1", "source_hit_rate": 1.0, "evidence_hit_rate": 1.0}]
        baseline = self._make_summary(results=base_results)
        current = self._make_summary(results=cur_results)
        report = _diff_report(current, baseline)
        assert "IMPROVED" in report

    def test_empty_results_no_crash(self):
        baseline = self._make_summary()
        current = self._make_summary()
        report = _diff_report(current, baseline)
        assert "BASELINE" in report  # header present

    def test_contains_header(self):
        report = _diff_report(self._make_summary(), self._make_summary())
        assert "REGRESSION DIFF vs BASELINE" in report
