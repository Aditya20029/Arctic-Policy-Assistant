"""Tests for MVP #6: nDCG-lite evaluation metrics.

Tests the core metric functions (nDCG, precision, grading) independently
of the retrieval pipeline, so no DB required.
"""

import pytest

# Import directly from the eval script
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from eval_ndcg import (
    _dcg,
    _ndcg,
    _precision_at_k,
    _grade_chunk,
    _authority_weighted_ndcg,
    _AUTHORITY_TIER_FACTOR,
    aggregate,
)


# ═══════════════════════════════════════════════════════════════════════════
# DCG / nDCG
# ═══════════════════════════════════════════════════════════════════════════


class TestDCG:
    def test_empty(self):
        assert _dcg([], 5) == 0.0

    def test_single_relevant(self):
        # rel=2 at position 0 → 2/log2(2) = 2/1 = 2.0
        assert _dcg([2], 5) == pytest.approx(2.0)

    def test_known_values(self):
        # [3, 2, 1, 0, 0] at k=5
        # 3/log2(2) + 2/log2(3) + 1/log2(4) + 0 + 0
        # = 3/1 + 2/1.585 + 1/2 = 3.0 + 1.262 + 0.5 = 4.762
        result = _dcg([3, 2, 1, 0, 0], 5)
        assert result == pytest.approx(4.762, abs=0.01)

    def test_k_limits_list(self):
        # Only first 3 used when k=3
        assert _dcg([2, 2, 2, 2, 2], 3) == _dcg([2, 2, 2], 5)

    def test_all_zeros(self):
        assert _dcg([0, 0, 0, 0, 0], 5) == 0.0


class TestNDCG:
    def test_perfect_ranking(self):
        # Already in ideal order → nDCG = 1.0
        assert _ndcg([2, 2, 1, 1, 0], 5) == pytest.approx(1.0)

    def test_worst_ranking(self):
        # Reversed: relevant at bottom
        # [0, 0, 0, 1, 2] vs ideal [2, 1, 0, 0, 0]
        result = _ndcg([0, 0, 0, 1, 2], 5)
        assert result < 0.5  # significantly worse than ideal

    def test_all_relevant(self):
        # All same relevance → nDCG = 1.0 (can't improve ordering)
        assert _ndcg([2, 2, 2, 2, 2], 5) == pytest.approx(1.0)

    def test_no_relevant(self):
        # All zero → 0/0 → 0.0 by convention
        assert _ndcg([0, 0, 0, 0, 0], 5) == 0.0

    def test_single_item(self):
        assert _ndcg([2], 5) == pytest.approx(1.0)

    def test_ndcg_between_0_and_1(self):
        result = _ndcg([1, 0, 2, 0, 1], 5)
        assert 0.0 <= result <= 1.0

    def test_k_larger_than_list(self):
        # k=5 but only 3 items — should still work
        result = _ndcg([2, 1, 0], 5)
        assert 0.0 <= result <= 1.0


class TestPrecisionAtK:
    def test_all_relevant(self):
        assert _precision_at_k([2, 1, 2, 1, 1], 5) == 1.0

    def test_none_relevant(self):
        assert _precision_at_k([0, 0, 0, 0, 0], 5) == 0.0

    def test_half_relevant(self):
        assert _precision_at_k([1, 0, 1, 0, 0], 5) == 0.4

    def test_empty(self):
        assert _precision_at_k([], 5) == 0.0

    def test_k_limits(self):
        # Only first 3 count at k=3
        assert _precision_at_k([1, 1, 0, 1, 1], 3) == pytest.approx(2 / 3)

    def test_grade_2_counts_as_relevant(self):
        assert _precision_at_k([2, 0, 0, 0, 0], 5) == 0.2


# ═══════════════════════════════════════════════════════════════════════════
# Chunk grading
# ═══════════════════════════════════════════════════════════════════════════


class TestGradeChunk:
    """Test automated relevance grading."""

    def _entry(self, ev_kw=None, src_kw=None):
        return {
            "expected_evidence_keywords": ev_kw or [],
            "expected_source_keywords": src_kw or [],
        }

    def test_highly_relevant(self):
        """60%+ evidence match AND source match → grade 2."""
        entry = self._entry(
            ev_kw=[
                "Article 76",
                "continental shelf",
                "200 nautical miles",
                "CLCS",
                "submission",
            ],
            src_kw=["UNCLOS"],
        )
        # Chunk text matches 4/5 = 80% of evidence keywords
        chunk_text = "Article 76 of UNCLOS defines the continental shelf beyond 200 nautical miles and requires CLCS submission."
        grade = _grade_chunk(chunk_text, "UNCLOS Treaty Text", "", entry)
        assert grade == 2

    def test_partially_relevant_by_evidence(self):
        """30-60% evidence match, no source match → grade 1."""
        entry = self._entry(
            ev_kw=[
                "Article 76",
                "continental shelf",
                "200 nautical miles",
                "CLCS",
                "submission",
            ],
            src_kw=["UNCLOS"],
        )
        # 2/5 = 40% evidence match, source doesn't match
        chunk_text = (
            "The continental shelf extends beyond 200 nautical miles in some regions."
        )
        grade = _grade_chunk(chunk_text, "Some Analysis Report", "", entry)
        assert grade == 1

    def test_partially_relevant_by_source(self):
        """<30% evidence match but source matches → grade 1."""
        entry = self._entry(
            ev_kw=[
                "Article 76",
                "continental shelf",
                "200 nautical miles",
                "CLCS",
                "submission",
            ],
            src_kw=["UNCLOS"],
        )
        # 1/5 = 20% evidence, but source matches
        chunk_text = "This article discusses various provisions."
        grade = _grade_chunk(chunk_text, "UNCLOS Treaty Full Text", "", entry)
        assert grade == 1

    def test_not_relevant(self):
        """<30% evidence, no source match → grade 0."""
        entry = self._entry(
            ev_kw=["Article 76", "continental shelf", "200 nautical miles", "CLCS"],
            src_kw=["UNCLOS"],
        )
        chunk_text = (
            "The weather in the Arctic is changing rapidly due to climate factors."
        )
        grade = _grade_chunk(
            chunk_text, "Climate Report 2024", "https://climate.org", entry
        )
        assert grade == 0

    def test_empty_keywords_grade_zero(self):
        """No keywords at all → grade 0 (safe default)."""
        entry = self._entry(ev_kw=[], src_kw=[])
        grade = _grade_chunk("Some text", "Some title", "", entry)
        assert grade == 0

    def test_source_url_checked(self):
        """Source URL is also checked for keyword match."""
        entry = self._entry(
            ev_kw=["transit"],
            src_kw=["UNCLOS"],
        )
        chunk_text = "Transit passage rights are established."
        grade = _grade_chunk(
            chunk_text, "Treaty Document", "https://unclos.org/text", entry
        )
        assert grade >= 1  # URL matches "UNCLOS"

    def test_case_insensitive(self):
        """Matching is case-insensitive."""
        entry = self._entry(
            ev_kw=["Article 234", "ice-covered"],
            src_kw=["unclos"],
        )
        chunk_text = "ARTICLE 234 deals with ICE-COVERED areas."
        grade = _grade_chunk(chunk_text, "unclos text", "", entry)
        assert grade == 2  # 2/2 = 100% + source match


# ═══════════════════════════════════════════════════════════════════════════
# Edge cases
# ═══════════════════════════════════════════════════════════════════════════


class TestEdgeCases:
    def test_ndcg_with_single_grade_2(self):
        """Single highly relevant result → nDCG = 1.0."""
        assert _ndcg([2], 5) == pytest.approx(1.0)

    def test_precision_with_fewer_than_k_results(self):
        """Less than k results → denominator = actual count."""
        assert _precision_at_k([1, 1], 5) == 1.0

    def test_dcg_monotonic_with_position(self):
        """Same relevance at higher position → higher DCG."""
        # rel=2 at position 0 > rel=2 at position 4
        dcg_first = _dcg([2, 0, 0, 0, 0], 5)
        dcg_last = _dcg([0, 0, 0, 0, 2], 5)
        assert dcg_first > dcg_last


# ═══════════════════════════════════════════════════════════════════════════
# Authority-weighted nDCG
# ═══════════════════════════════════════════════════════════════════════════


class TestAuthorityWeightedNDCG:
    """Test authority-weighted nDCG metric."""

    def test_all_tier1_equals_regular_ndcg(self):
        """All tier-1 sources → AW-nDCG equals regular nDCG (factor=1.0)."""
        rels = [2, 1, 0, 1, 0]
        tiers = [1, 1, 1, 1, 1]
        assert _authority_weighted_ndcg(rels, tiers, 5) == pytest.approx(_ndcg(rels, 5))

    def test_tier3_above_tier1_penalized(self):
        """Tier-3 chunk ranked above tier-1 chunk (same relevance) → AW-nDCG < 1.0."""
        # Two equally relevant chunks, but tier-3 is ranked first
        rels = [1, 1]
        bad_order = [3, 1]  # tier-3 first → suboptimal
        good_order = [1, 3]  # tier-1 first → ideal

        aw_bad = _authority_weighted_ndcg(rels, bad_order, 5)
        aw_good = _authority_weighted_ndcg(rels, good_order, 5)
        assert aw_good == pytest.approx(1.0)  # ideal order
        assert aw_bad < 1.0  # penalized for putting tier-3 first

    def test_tier_factors_match_spec(self):
        """Tier factors: 1→1.0, 2→0.9, 3→0.75."""
        assert _AUTHORITY_TIER_FACTOR[1] == 1.0
        assert _AUTHORITY_TIER_FACTOR[2] == 0.9
        assert _AUTHORITY_TIER_FACTOR[3] == 0.75

    def test_empty(self):
        assert _authority_weighted_ndcg([], [], 5) == 0.0

    def test_single_tier1(self):
        """Single tier-1 item → AW-nDCG = 1.0."""
        assert _authority_weighted_ndcg([2], [1], 5) == pytest.approx(1.0)

    def test_single_tier3(self):
        """Single tier-3 item → AW-nDCG = 1.0 (only one item, ideal=itself)."""
        assert _authority_weighted_ndcg([2], [3], 5) == pytest.approx(1.0)

    def test_detects_authority_erosion(self):
        """Equal-relevance chunks with tier-3 ranked above tier-1 → AW-nDCG drops.

        AW-nDCG detects authority erosion when the ranking puts less authoritative
        chunks above equally relevant but more authoritative ones.
        """
        # 4 chunks, all relevance 1, but different tiers
        # Good ranking: tier-1 first, then tier-3
        good_rels = [1, 1, 1, 1]
        good_tiers = [1, 1, 3, 3]
        # Bad ranking: tier-3 first, then tier-1
        bad_rels = [1, 1, 1, 1]
        bad_tiers = [3, 3, 1, 1]

        aw_good = _authority_weighted_ndcg(good_rels, good_tiers, 5)
        aw_bad = _authority_weighted_ndcg(bad_rels, bad_tiers, 5)
        # Regular nDCG can't tell the difference (all same relevance)
        assert _ndcg(good_rels, 5) == _ndcg(bad_rels, 5)
        # But AW-nDCG can
        assert aw_good > aw_bad

    def test_between_0_and_1(self):
        rels = [1, 0, 2, 0, 1]
        tiers = [3, 1, 2, 3, 1]
        result = _authority_weighted_ndcg(rels, tiers, 5)
        assert 0.0 <= result <= 1.0


# ═══════════════════════════════════════════════════════════════════════════
# Primary authority rate aggregation
# ═══════════════════════════════════════════════════════════════════════════


class TestPrimaryAuthorityAggregation:
    """Test that primary authority rate only counts applicable queries."""

    def test_none_excluded_from_rate(self):
        """Queries with None primary_authority_present are excluded from rate."""
        results = [
            {
                "query_type": "legal_provision",
                "ndcg_5": 0.9,
                "aw_ndcg_5": 0.85,
                "precision_5": 1.0,
                "authority_5": 0.5,
                "truncation_pressure": 0.0,
                "primary_authority_present": True,
                "gate_status": "ok",
                "retrieval_time_ms": 100,
            },
            {
                "query_type": "legal_provision",
                "ndcg_5": 0.8,
                "aw_ndcg_5": 0.75,
                "precision_5": 0.8,
                "authority_5": 0.3,
                "truncation_pressure": 0.0,
                "primary_authority_present": False,
                "gate_status": "ok",
                "retrieval_time_ms": 100,
            },
            {
                "query_type": "factual",
                "ndcg_5": 0.7,
                "aw_ndcg_5": 0.65,
                "precision_5": 0.6,
                "authority_5": 0.0,
                "truncation_pressure": 0.0,
                "primary_authority_present": None,
                "gate_status": "ok",
                "retrieval_time_ms": 100,
            },
        ]
        agg = aggregate(results)
        # Only 2 applicable queries: 1 True, 1 False → rate = 0.5
        assert agg["primary_authority_rate"] == 0.5

    def test_all_none_gives_none(self):
        """All queries with None → rate is None."""
        results = [
            {
                "query_type": "factual",
                "ndcg_5": 0.7,
                "aw_ndcg_5": 0.65,
                "precision_5": 0.6,
                "authority_5": 0.0,
                "truncation_pressure": 0.0,
                "primary_authority_present": None,
                "gate_status": "ok",
                "retrieval_time_ms": 100,
            },
        ]
        agg = aggregate(results)
        assert agg["primary_authority_rate"] is None

    def test_per_type_rate(self):
        """Per-type aggregation also excludes None."""
        results = [
            {
                "query_type": "legal_provision",
                "ndcg_5": 0.9,
                "aw_ndcg_5": 0.85,
                "precision_5": 1.0,
                "authority_5": 0.5,
                "truncation_pressure": 0.0,
                "primary_authority_present": True,
                "gate_status": "ok",
                "retrieval_time_ms": 100,
            },
            {
                "query_type": "analytical",
                "ndcg_5": 0.8,
                "aw_ndcg_5": 0.75,
                "precision_5": 0.8,
                "authority_5": 0.0,
                "truncation_pressure": 0.0,
                "primary_authority_present": None,
                "gate_status": "ok",
                "retrieval_time_ms": 100,
            },
        ]
        agg = aggregate(results)
        assert agg["by_type"]["legal_provision"]["primary_authority_rate"] == 1.0
        assert agg["by_type"]["analytical"]["primary_authority_rate"] is None
