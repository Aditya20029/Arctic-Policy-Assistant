"""Tests for bounded weighted RRF fusion and conditional authority multipliers.

Validates that the new fusion system:
1. Caps per-chunk contributions (prevents ubiquitous weak chunks from winning)
2. Applies lane weights (BM25 vs vector parity)
3. Applies query weights (primary > subqueries)
4. Uses query-type dependent caps
5. Produces correct diagnostics
6. Authority multipliers only apply above the RRF floor (MVP #2)
"""

import pytest

from app.retrievers.rrf_fusion import (
    RRFContribution,
    _make_rrf_contribs,
    _fuse_bounded_weighted_rrf,
    _summarize_rrf_diagnostics,
    _env_float,
    _LANE_WEIGHT_BM25,
    _LANE_WEIGHT_VEC,
    _PRIMARY_Q_WEIGHT,
    _SUB_Q_WEIGHT,
    _MAX_RRF_LISTS_BY_TYPE,
    _DEFAULT_MAX_RRF_LISTS,
)
from app.retrievers.query_pipeline import (
    _QUERY_ROUTING_PROFILES,
    _AUTHORITY_MULTIPLIER_TIER1,
    _AUTHORITY_MULTIPLIER_TIER2,
    _AUTHORITY_MULTIPLIER_TIER3,
    _AUTHORITY_MULTIPLIER_CURATED,
    _DOC_TYPE_MULTIPLIER,
    _OFFICIAL_PRIMARY_MULTIPLIER,
    _AUTHORITY_FLOOR_FRACTION,
    _AUTHORITY_FLOOR_ABSOLUTE,
)


RRF_K = 60  # standard constant


# ── Helper to build contributions quickly ──


def _contribs_for(
    chunk_id: str,
    lane: str,
    q_idx: int,
    rank: int,
    lane_w: float = 1.0,
    q_w: float = 1.0,
) -> RRFContribution:
    """Build a single RRFContribution for testing."""
    raw = 1.0 / (RRF_K + rank + 1)
    weight = lane_w * q_w
    return RRFContribution(
        chunk_id=chunk_id,
        lane=lane,
        q_idx=q_idx,
        rank=rank,
        weight=weight,
        raw=raw,
        contrib=weight * raw,
    )


class TestMakeRRFContribs:
    """Test the _make_rrf_contribs helper."""

    def test_basic_contributions(self):
        ids = ["A", "B", "C"]
        contribs = _make_rrf_contribs(ids, "bm25", 0, RRF_K, 1.0, 1.0)
        assert len(contribs) == 3
        assert contribs[0].chunk_id == "A"
        assert contribs[0].rank == 0
        assert contribs[0].lane == "bm25"
        assert contribs[0].q_idx == 0
        # rank 0: 1/(60+0+1) = 1/61
        assert abs(contribs[0].raw - 1.0 / 61) < 1e-9
        assert abs(contribs[0].contrib - 1.0 / 61) < 1e-9

    def test_lane_weight_applied(self):
        contribs = _make_rrf_contribs(["A"], "vec", 0, RRF_K, 1.5, 1.0)
        expected = 1.5 / 61
        assert abs(contribs[0].contrib - expected) < 1e-9

    def test_query_weight_applied(self):
        contribs = _make_rrf_contribs(["A"], "bm25", 1, RRF_K, 1.0, 0.4)
        expected = 0.4 / 61
        assert abs(contribs[0].contrib - expected) < 1e-9

    def test_combined_weights(self):
        contribs = _make_rrf_contribs(["A"], "vec", 2, RRF_K, 1.0, 0.4)
        expected = 1.0 * 0.4 / 61
        assert abs(contribs[0].contrib - expected) < 1e-9

    def test_max_rank_limits_output(self):
        ids = ["A", "B", "C", "D", "E"]
        contribs = _make_rrf_contribs(ids, "bm25", 0, RRF_K, 1.0, 1.0, max_rank=3)
        assert len(contribs) == 3
        assert contribs[-1].chunk_id == "C"

    def test_empty_list(self):
        contribs = _make_rrf_contribs([], "bm25", 0, RRF_K, 1.0, 1.0)
        assert contribs == []

    def test_frozen_dataclass(self):
        contribs = _make_rrf_contribs(["A"], "bm25", 0, RRF_K, 1.0, 1.0)
        with pytest.raises(AttributeError):
            contribs[0].contrib = 999.0


class TestFuseBoundedWeightedRRF:
    """Test the core bounded fusion function."""

    def test_single_contribution(self):
        contribs = [_contribs_for("A", "bm25", 0, 0)]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, 3)
        assert "A" in scores
        assert abs(scores["A"] - 1.0 / 61) < 1e-9
        assert len(trace["A"]) == 1
        assert n_capped == 0

    def test_two_lanes_same_chunk(self):
        """BM25 + vector for same chunk should both contribute."""
        contribs = [
            _contribs_for("A", "bm25", 0, 0),
            _contribs_for("A", "vec", 0, 0),
        ]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, 3)
        expected = 2.0 / 61  # both rank 0
        assert abs(scores["A"] - expected) < 1e-9
        assert len(trace["A"]) == 2
        assert n_capped == 0

    def test_ubiquitous_weak_chunk_capped(self):
        """A chunk appearing in 6 sub-query lists (all low rank, low weight)
        should be capped, and lose to a single strong primary hit.

        With cap=3 and sub-query weight 0.4, the capped ubiquitous chunk
        can't accumulate enough score to beat a rank-0 primary hit.
        """
        # Chunk B: rank 0 in primary BM25 (strong single hit)
        strong = [_contribs_for("B", "bm25", 0, 0)]

        # Chunk A: rank 25-30 in 6 sub-query lists (all weight 0.4)
        weak_many = [
            _contribs_for("A", "bm25", 1, 25, q_w=0.4),
            _contribs_for("A", "vec", 1, 28, q_w=0.4),
            _contribs_for("A", "bm25", 2, 30, q_w=0.4),
            _contribs_for("A", "vec", 2, 27, q_w=0.4),
            _contribs_for("A", "bm25", 3, 26, q_w=0.4),
            _contribs_for("A", "vec", 3, 29, q_w=0.4),
        ]

        all_contribs = strong + weak_many
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(all_contribs, 3)

        # B should beat A: B has 1/61 ≈ 0.01639
        # A's top 3 sub-query contribs: ~0.4/86 + 0.4/87 + 0.4/88 ≈ 0.0139
        assert scores["B"] > scores["A"], (
            f"Strong single hit ({scores['B']:.6f}) should beat "
            f"ubiquitous weak chunk ({scores['A']:.6f})"
        )
        assert len(trace["A"]) == 3  # capped from 6 to 3
        assert len(trace["B"]) == 1
        assert n_capped == 1  # only A was capped

    def test_cap_reduces_score(self):
        """Verify the cap actually reduces the score vs uncapped fusion."""
        contribs = [
            _contribs_for("A", "bm25", 0, 10),
            _contribs_for("A", "vec", 0, 12),
            _contribs_for("A", "bm25", 1, 15, q_w=0.4),
            _contribs_for("A", "vec", 1, 14, q_w=0.4),
            _contribs_for("A", "bm25", 2, 18, q_w=0.4),
        ]
        # Uncapped: all 5 contribute
        scores_uncapped, _, _ = _fuse_bounded_weighted_rrf(contribs, 10)
        # Capped at 2
        scores_capped, _, _ = _fuse_bounded_weighted_rrf(contribs, 2)

        assert scores_capped["A"] < scores_uncapped["A"], (
            f"Capped ({scores_capped['A']:.6f}) should be less than "
            f"uncapped ({scores_uncapped['A']:.6f})"
        )

    def test_cap_enforced(self):
        """Chunk in 6 lists with cap=3 should only keep 3 contributions."""
        contribs = [
            _contribs_for("A", "bm25", 0, 5),
            _contribs_for("A", "vec", 0, 3),
            _contribs_for("A", "bm25", 1, 10, q_w=0.4),
            _contribs_for("A", "vec", 1, 8, q_w=0.4),
            _contribs_for("A", "bm25", 2, 15, q_w=0.4),
            _contribs_for("A", "vec", 2, 12, q_w=0.4),
        ]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, 3)
        assert len(trace["A"]) == 3
        assert n_capped == 1

        # The kept contributions should be the 3 highest-contrib ones
        all_sorted = sorted(contribs, key=lambda x: x.contrib, reverse=True)
        expected_score = sum(c.contrib for c in all_sorted[:3])
        assert abs(scores["A"] - expected_score) < 1e-9

    def test_type_dependent_cap_factual(self):
        """Factual queries use cap=2."""
        cap = _MAX_RRF_LISTS_BY_TYPE["factual"]
        assert cap == 2

        contribs = [
            _contribs_for("A", "bm25", 0, 0),
            _contribs_for("A", "vec", 0, 0),
            _contribs_for("A", "bm25", 1, 5, q_w=0.4),
        ]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, cap)
        assert len(trace["A"]) == 2
        assert n_capped == 1

    def test_type_dependent_cap_comparison(self):
        """Comparison queries use cap=4 (allows more contributions)."""
        cap = _MAX_RRF_LISTS_BY_TYPE["comparison"]
        assert cap == 4

        contribs = [
            _contribs_for("A", "bm25", 0, 0),
            _contribs_for("A", "vec", 0, 0),
            _contribs_for("A", "bm25", 1, 5, q_w=0.4),
            _contribs_for("A", "vec", 1, 3, q_w=0.4),
        ]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, cap)
        assert len(trace["A"]) == 4  # all kept
        assert n_capped == 0

    def test_query_weight_affects_ranking(self):
        """Primary query contribution should outweigh sub-query contribution."""
        # A: rank 5 in primary (weight 1.0)
        # B: rank 0 in sub-query (weight 0.4)
        contribs = [
            _contribs_for("A", "bm25", 0, 5, q_w=1.0),
            _contribs_for("B", "bm25", 1, 0, q_w=0.4),
        ]
        scores, _, _ = _fuse_bounded_weighted_rrf(contribs, 3)

        # A: 1.0/(60+5+1) = 1/66 ≈ 0.01515
        # B: 0.4/(60+0+1) = 0.4/61 ≈ 0.00656
        assert scores["A"] > scores["B"]

    def test_lane_parity(self):
        """At lane weight 1.0/1.0, same-rank BM25 and vector contribute equally."""
        bm25 = _contribs_for("A", "bm25", 0, 0, lane_w=1.0)
        vec = _contribs_for("B", "vec", 0, 0, lane_w=1.0)
        assert abs(bm25.contrib - vec.contrib) < 1e-9

    def test_empty_input(self):
        scores, trace, n_capped = _fuse_bounded_weighted_rrf([], 3)
        assert scores == {}
        assert trace == {}
        assert n_capped == 0

    def test_multiple_chunks_ranked_correctly(self):
        """Multiple chunks should be ranked by their fused scores."""
        contribs = [
            _contribs_for("A", "bm25", 0, 0),  # rank 0 → highest
            _contribs_for("B", "bm25", 0, 5),  # rank 5
            _contribs_for("C", "bm25", 0, 10),  # rank 10 → lowest
        ]
        scores, _, _ = _fuse_bounded_weighted_rrf(contribs, 3)
        assert scores["A"] > scores["B"] > scores["C"]

    def test_cap_keeps_best_contributions(self):
        """When capping, the highest-value contributions are kept."""
        contribs = [
            _contribs_for("A", "bm25", 0, 0),  # 1.0/61 ≈ 0.01639 (best)
            _contribs_for("A", "vec", 0, 2),  # 1.0/63 ≈ 0.01587
            _contribs_for("A", "bm25", 1, 20, q_w=0.4),  # 0.4/81 ≈ 0.00494 (worst)
        ]
        scores, trace, _ = _fuse_bounded_weighted_rrf(contribs, 2)
        # Should keep bm25-q0-rank0 and vec-q0-rank2 (the two highest)
        kept_contribs = trace["A"]
        assert len(kept_contribs) == 2
        assert kept_contribs[0].lane == "bm25" and kept_contribs[0].q_idx == 0
        assert kept_contribs[1].lane == "vec" and kept_contribs[1].q_idx == 0


class TestSummarizeRRFDiagnostics:
    """Test the diagnostics summary function."""

    def test_basic_summary(self):
        contribs = [
            _contribs_for("A", "bm25", 0, 0),
            _contribs_for("A", "vec", 0, 1),
            _contribs_for("B", "bm25", 0, 5),
        ]
        scores, trace, _ = _fuse_bounded_weighted_rrf(contribs, 3)
        summary = _summarize_rrf_diagnostics(trace, scores, topn=2)

        assert len(summary) == 2
        # A should be first (higher score)
        assert summary[0]["chunk_id"] == "A"
        assert summary[0]["n_contribs"] == 2
        assert len(summary[0]["contribs"]) == 2
        assert summary[1]["chunk_id"] == "B"

    def test_empty_diagnostics(self):
        summary = _summarize_rrf_diagnostics({}, {}, topn=5)
        assert summary == []


class TestDefaultConstants:
    """Verify the constant values match the design spec."""

    def test_lane_weights_tuned(self):
        assert _LANE_WEIGHT_BM25 == 1.0
        assert _LANE_WEIGHT_VEC == 1.2  # tuned via nDCG sweep

    def test_query_weights_tuned(self):
        assert _PRIMARY_Q_WEIGHT == 1.0
        assert _SUB_Q_WEIGHT == 0.35  # tuned via nDCG sweep

    def test_type_caps(self):
        assert _MAX_RRF_LISTS_BY_TYPE["factual"] == 2
        assert _MAX_RRF_LISTS_BY_TYPE["legal_provision"] == 3
        assert _MAX_RRF_LISTS_BY_TYPE["analytical"] == 3
        assert _MAX_RRF_LISTS_BY_TYPE["comparison"] == 4

    def test_default_cap(self):
        assert _DEFAULT_MAX_RRF_LISTS == 3


class TestIntegrationScenarios:
    """Higher-level integration tests for realistic retrieval scenarios."""

    def test_treaty_article_dual_lane_beats_scattered_subqueries(self):
        """A treaty article found at rank 0 in both BM25 and vector (primary)
        should rank above commentary scattered across sub-query lists."""
        # Treaty chunk: rank 0 in primary BM25 and primary vector
        treaty = [
            _contribs_for("TREATY", "bm25", 0, 0),
            _contribs_for("TREATY", "vec", 0, 1),
        ]

        # Commentary chunk: spread across sub-query lists at moderate ranks
        commentary = [
            _contribs_for("COMMENT", "bm25", 1, 8, q_w=0.4),
            _contribs_for("COMMENT", "vec", 1, 10, q_w=0.4),
            _contribs_for("COMMENT", "bm25", 2, 12, q_w=0.4),
            _contribs_for("COMMENT", "vec", 2, 15, q_w=0.4),
        ]

        all_c = treaty + commentary
        scores, trace, _ = _fuse_bounded_weighted_rrf(all_c, 3)

        # Treaty: 1/61 + 1/62 ≈ 0.03252
        # Commentary (capped to 3): 0.4/69 + 0.4/71 + 0.4/73 ≈ 0.01679
        assert scores["TREATY"] > scores["COMMENT"], (
            f"Treaty ({scores['TREATY']:.6f}) should beat "
            f"commentary ({scores['COMMENT']:.6f})"
        )

    def test_comparison_query_allows_broad_evidence(self):
        """With comparison cap=4, a chunk relevant to both countries
        can accumulate from more lists."""
        cap = _MAX_RRF_LISTS_BY_TYPE["comparison"]

        contribs = [
            _contribs_for("A", "bm25", 0, 2),  # primary BM25
            _contribs_for("A", "vec", 0, 1),  # primary vector
            _contribs_for("A", "bm25", 1, 3, q_w=0.4),  # sub-query 1
            _contribs_for("A", "vec", 1, 4, q_w=0.4),  # sub-query 2
        ]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, cap)

        # All 4 should be kept
        assert len(trace["A"]) == 4
        assert n_capped == 0
        # Score should be sum of all 4
        expected = sum(c.contrib for c in contribs)
        assert abs(scores["A"] - expected) < 1e-9

    def test_factual_query_tight_cap(self):
        """With factual cap=2, only the 2 strongest signals count."""
        cap = _MAX_RRF_LISTS_BY_TYPE["factual"]

        contribs = [
            _contribs_for("A", "bm25", 0, 0),  # strong
            _contribs_for("A", "vec", 0, 0),  # strong
            _contribs_for("A", "bm25", 1, 20, q_w=0.4),  # weak
        ]
        scores, trace, n_capped = _fuse_bounded_weighted_rrf(contribs, cap)

        assert len(trace["A"]) == 2
        assert n_capped == 1
        # Only the two rank-0 contribs should be kept
        expected = 2.0 / (RRF_K + 1)
        assert abs(scores["A"] - expected) < 1e-9


# ═══════════════════════════════════════════════════════════════════════
# MVP #2: Conditional Authority Multiplier Tests
# ═══════════════════════════════════════════════════════════════════════


class TestAuthorityMultiplierConstants:
    """Verify authority multiplier constants match the design spec."""

    def test_tier_multipliers(self):
        assert _AUTHORITY_MULTIPLIER_TIER1 == 1.25
        assert _AUTHORITY_MULTIPLIER_TIER2 == 1.05
        assert _AUTHORITY_MULTIPLIER_TIER3 == 1.00  # baseline, no boost

    def test_curated_multiplier(self):
        assert _AUTHORITY_MULTIPLIER_CURATED == 1.03

    def test_doc_type_multiplier(self):
        assert _DOC_TYPE_MULTIPLIER == 1.06

    def test_official_primary_multiplier(self):
        assert _OFFICIAL_PRIMARY_MULTIPLIER == 1.04

    def test_floor_fraction(self):
        assert _AUTHORITY_FLOOR_FRACTION == 0.50

    def test_floor_absolute(self):
        assert _AUTHORITY_FLOOR_ABSOLUTE == 0.008

    def test_multiplier_ordering(self):
        """Tier1 > Tier2 > Tier3 (monotonic)."""
        assert _AUTHORITY_MULTIPLIER_TIER1 > _AUTHORITY_MULTIPLIER_TIER2
        assert _AUTHORITY_MULTIPLIER_TIER2 >= _AUTHORITY_MULTIPLIER_TIER3

    def test_multipliers_are_bounded(self):
        """All individual multipliers should be < 1.50 (strong but bounded authority boost)."""
        for m in [
            _AUTHORITY_MULTIPLIER_TIER1,
            _AUTHORITY_MULTIPLIER_TIER2,
            _AUTHORITY_MULTIPLIER_CURATED,
            _DOC_TYPE_MULTIPLIER,
            _OFFICIAL_PRIMARY_MULTIPLIER,
        ]:
            assert 1.0 <= m < 1.50, f"Multiplier {m} is too aggressive"

    def test_max_compound_multiplier(self):
        """Worst-case compound: tier1 × doc_type × perspective should stay < 1.50."""
        compound = (
            _AUTHORITY_MULTIPLIER_TIER1
            * _DOC_TYPE_MULTIPLIER
            * _OFFICIAL_PRIMARY_MULTIPLIER
        )
        assert compound < 1.50, (
            f"Max compound multiplier {compound:.4f} exceeds 1.50 — "
            f"authority could overpower relevance"
        )


class TestAuthorityFloorGate:
    """Test that authority multipliers are gated behind the RRF floor.

    These tests simulate the floor-gate logic from curated_retrieve()
    to verify the design invariants without needing a full DB.
    """

    def _apply_authority_multipliers(
        self,
        chunks: list[dict],
        floor: float,
        tier1_ids: set[str],
        tier2_ids: set[str],
        doc_type_ids: set[str] | None = None,
        nation_authored_ids: set[str] | None = None,
    ) -> tuple[list[dict], dict[str, int]]:
        """Call the real postprocess.apply_authority_multipliers.

        Adapts the list[dict] test interface to the merged-dict interface
        used by the production code. Exercises the real scoring path.
        """
        from app.retrievers.postprocess import apply_authority_multipliers

        doc_type_ids = doc_type_ids or set()
        nation_authored_ids = nation_authored_ids or set()

        # Build merged dict from chunk list (production shape)
        merged = {c["chunk_id"]: c for c in chunks}

        counts, _examples, _floor_dropped = apply_authority_multipliers(
            merged,
            tier1_ids,
            tier2_ids,
            doc_type_ids,
            set(),  # expr_type_source_ids — not used in these tests
            nation_authored_ids,
            floor,
            tier1_mult=_AUTHORITY_MULTIPLIER_TIER1,
            tier2_mult=_AUTHORITY_MULTIPLIER_TIER2,
            tier3_mult=_AUTHORITY_MULTIPLIER_TIER3,
            doc_type_mult=_DOC_TYPE_MULTIPLIER,
            expr_type_mult=1.0,
            official_primary_mult=_OFFICIAL_PRIMARY_MULTIPLIER,
        )

        return chunks, counts

    def test_below_floor_gets_no_boost(self):
        """Chunks below the floor receive NO authority multiplier."""
        floor = 0.010
        chunks = [
            {"chunk_id": "C1", "source_id": "S-tier1", "hybrid_score": 0.005},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks, floor, tier1_ids={"S-tier1"}, tier2_ids=set()
        )
        # Score unchanged — tier1 source below floor gets nothing
        assert result[0]["hybrid_score"] == 0.005
        assert counts["below_floor"] == 1
        assert counts["tier1"] == 0

    def test_above_floor_gets_tier1_boost(self):
        """Chunks above the floor from a tier1 source get the multiplier."""
        floor = 0.010
        chunks = [
            {"chunk_id": "C1", "source_id": "S-tier1", "hybrid_score": 0.020},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks, floor, tier1_ids={"S-tier1"}, tier2_ids=set()
        )
        expected = 0.020 * _AUTHORITY_MULTIPLIER_TIER1
        assert abs(result[0]["hybrid_score"] - expected) < 1e-9
        assert counts["tier1"] == 1
        assert counts["below_floor"] == 0

    def test_tier1_below_floor_loses_to_tier3_above_floor(self):
        """Core invariant: tier1 source below floor should NOT beat
        a tier3 source above floor. Authority never rescues junk.
        """
        floor = 0.010
        chunks = [
            {"chunk_id": "TIER1_JUNK", "source_id": "S-tier1", "hybrid_score": 0.005},
            {"chunk_id": "TIER3_GOOD", "source_id": "S-generic", "hybrid_score": 0.015},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks, floor, tier1_ids={"S-tier1"}, tier2_ids=set()
        )
        tier1_score = next(
            c["hybrid_score"] for c in result if c["chunk_id"] == "TIER1_JUNK"
        )
        tier3_score = next(
            c["hybrid_score"] for c in result if c["chunk_id"] == "TIER3_GOOD"
        )

        # Tier1 stays at 0.005 (below floor, no boost)
        # Tier3 stays at 0.015 (above floor, ×1.00 multiplier)
        assert tier1_score == 0.005
        assert tier3_score == 0.015
        assert tier3_score > tier1_score, (
            "Tier1 irrelevant chunk should NOT beat tier3 relevant chunk"
        )
        assert counts["below_floor"] == 1

    def test_tier1_beats_tier3_at_same_base_score(self):
        """When both are above the floor with the same base score,
        tier1 should rank above tier3 (authority as tiebreaker).
        """
        floor = 0.010
        base = 0.020
        chunks = [
            {"chunk_id": "TIER1_GOOD", "source_id": "S-tier1", "hybrid_score": base},
            {"chunk_id": "TIER3_GOOD", "source_id": "S-generic", "hybrid_score": base},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks, floor, tier1_ids={"S-tier1"}, tier2_ids=set()
        )
        tier1_score = next(
            c["hybrid_score"] for c in result if c["chunk_id"] == "TIER1_GOOD"
        )
        tier3_score = next(
            c["hybrid_score"] for c in result if c["chunk_id"] == "TIER3_GOOD"
        )

        assert tier1_score > tier3_score, (
            f"Tier1 ({tier1_score:.6f}) should beat tier3 ({tier3_score:.6f}) "
            f"at same base score"
        )
        expected_tier1 = base * _AUTHORITY_MULTIPLIER_TIER1
        assert abs(tier1_score - expected_tier1) < 1e-9

    def test_tier2_beats_tier3_at_same_base_score(self):
        """Tier2 also gets a mild boost over tier3 at the same base score."""
        floor = 0.010
        base = 0.020
        chunks = [
            {"chunk_id": "TIER2", "source_id": "S-tier2", "hybrid_score": base},
            {"chunk_id": "TIER3", "source_id": "S-generic", "hybrid_score": base},
        ]
        result, _ = self._apply_authority_multipliers(
            chunks, floor, tier1_ids=set(), tier2_ids={"S-tier2"}
        )
        tier2_score = next(
            c["hybrid_score"] for c in result if c["chunk_id"] == "TIER2"
        )
        tier3_score = next(
            c["hybrid_score"] for c in result if c["chunk_id"] == "TIER3"
        )
        assert tier2_score > tier3_score

    def test_compound_multiplier_tier1_doctype_perspective(self):
        """Tier1 + doc_type + official_primary all compound multiplicatively."""
        floor = 0.010
        base = 0.020
        chunks = [
            {"chunk_id": "FULL_BOOST", "source_id": "S-best", "hybrid_score": base},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks,
            floor,
            tier1_ids={"S-best"},
            tier2_ids=set(),
            doc_type_ids={"S-best"},
            nation_authored_ids={"S-best"},
        )
        expected = (
            base
            * _AUTHORITY_MULTIPLIER_TIER1
            * _DOC_TYPE_MULTIPLIER
            * _OFFICIAL_PRIMARY_MULTIPLIER
        )
        assert abs(result[0]["hybrid_score"] - expected) < 1e-9
        assert counts["tier1"] == 1
        assert counts["doc_type"] == 1
        assert counts["perspective"] == 1

    def test_floor_exactly_at_boundary(self):
        """Chunk exactly at the floor value should pass the gate (not strictly less)."""
        floor = 0.010
        chunks = [
            {"chunk_id": "EDGE", "source_id": "S-tier1", "hybrid_score": 0.010},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks, floor, tier1_ids={"S-tier1"}, tier2_ids=set()
        )
        # hybrid_score == floor → NOT below floor → should get boost
        expected = 0.010 * _AUTHORITY_MULTIPLIER_TIER1
        assert abs(result[0]["hybrid_score"] - expected) < 1e-9
        assert counts["below_floor"] == 0
        assert counts["tier1"] == 1

    def test_no_rescue_below_floor(self):
        """Even with all multipliers stacked, a below-floor chunk stays untouched.
        This is the authority_pre_floor_rescue_attempts == 0 assertion.
        """
        floor = 0.010
        chunks = [
            {"chunk_id": "JUNK", "source_id": "S-best", "hybrid_score": 0.003},
        ]
        result, counts = self._apply_authority_multipliers(
            chunks,
            floor,
            tier1_ids={"S-best"},
            tier2_ids=set(),
            doc_type_ids={"S-best"},
            nation_authored_ids={"S-best"},
        )
        # Score MUST be unchanged — no rescue
        assert result[0]["hybrid_score"] == 0.003
        assert counts["below_floor"] == 1
        assert counts["tier1"] == 0
        assert counts["doc_type"] == 0
        assert counts["perspective"] == 0

    def test_mixed_chunks_correct_counts(self):
        """Multiple chunks, some above and below floor, correct counting."""
        floor = 0.010
        chunks = [
            {"chunk_id": "A", "source_id": "S1", "hybrid_score": 0.020},  # above, tier1
            {"chunk_id": "B", "source_id": "S2", "hybrid_score": 0.015},  # above, tier2
            {"chunk_id": "C", "source_id": "S3", "hybrid_score": 0.012},  # above, tier3
            {
                "chunk_id": "D",
                "source_id": "S1",
                "hybrid_score": 0.005,
            },  # below, tier1 src
            {
                "chunk_id": "E",
                "source_id": "S4",
                "hybrid_score": 0.003,
            },  # below, tier3 src
        ]
        _, counts = self._apply_authority_multipliers(
            chunks, floor, tier1_ids={"S1"}, tier2_ids={"S2"}
        )
        assert counts["tier1"] == 1  # only A (D is below floor)
        assert counts["tier2"] == 1  # B
        assert counts["tier3"] == 1  # C
        assert counts["below_floor"] == 2  # D, E

    def test_floor_fraction_math(self):
        """Verify floor = max(absolute, pre_gate_threshold × fraction)."""
        # Normal case: relative floor > absolute floor
        pre_gate = 0.020
        floor = max(_AUTHORITY_FLOOR_ABSOLUTE, pre_gate * _AUTHORITY_FLOOR_FRACTION)
        assert abs(floor - 0.010) < 1e-9

    def test_floor_absolute_kicks_in_for_low_threshold(self):
        """If pre_gate_threshold is very low, absolute floor protects us."""
        pre_gate = 0.010  # hypothetical low threshold
        relative = pre_gate * _AUTHORITY_FLOOR_FRACTION  # 0.005
        floor = max(_AUTHORITY_FLOOR_ABSOLUTE, relative)
        # Absolute (0.008) > relative (0.005) — absolute wins
        assert floor == _AUTHORITY_FLOOR_ABSOLUTE

    def test_authority_gate_never_below_rrf_floor(self):
        """Authority gate stays at or above the absolute RRF floor
        regardless of query-type profile threshold."""
        for threshold in [0.010, 0.015, 0.020, 0.025, 0.030, 0.035]:
            floor = max(
                _AUTHORITY_FLOOR_ABSOLUTE, threshold * _AUTHORITY_FLOOR_FRACTION
            )
            assert floor >= _AUTHORITY_FLOOR_ABSOLUTE, (
                f"Authority floor {floor} dropped below absolute {_AUTHORITY_FLOOR_ABSOLUTE} "
                f"for threshold {threshold}"
            )

    def test_multiplier_never_decreases_score(self):
        """All multipliers are >= 1.0, so scores never decrease."""
        floor = 0.010
        base = 0.020
        # Every combination of tier × doc × perspective
        for tier_set, tier_name in [({"S"}, "tier1"), (set(), "tier2_or_3")]:
            for doc in [{"S"}, set()]:
                for nat in [{"S"}, set()]:
                    chunks = [{"chunk_id": "X", "source_id": "S", "hybrid_score": base}]
                    result, _ = self._apply_authority_multipliers(
                        chunks,
                        floor,
                        tier1_ids=tier_set,
                        tier2_ids=set(),
                        doc_type_ids=doc,
                        nation_authored_ids=nat,
                    )
                    assert result[0]["hybrid_score"] >= base, (
                        f"Multiplier decreased score: {result[0]['hybrid_score']} < {base}"
                    )


# ═══════════════════════════════════════════════════════════════════════
# Phase 6: Query-Adaptive RRF Lane Weights
# ═══════════════════════════════════════════════════════════════════════


class TestAdaptiveLaneWeights:
    """Verify per-profile lane weights and env override safety."""

    REQUIRED_KEYS = ("lane_weight_bm25", "lane_weight_vec", "sub_q_weight")

    def test_all_profiles_have_weight_keys(self):
        for name, profile in _QUERY_ROUTING_PROFILES.items():
            for key in self.REQUIRED_KEYS:
                assert key in profile, f"Profile '{name}' missing '{key}'"

    def test_analytical_matches_global_defaults(self):
        """analytical profile must match the global constants (backward compat)."""
        p = _QUERY_ROUTING_PROFILES["analytical"]
        assert p["lane_weight_bm25"] == _LANE_WEIGHT_BM25
        assert p["lane_weight_vec"] == _LANE_WEIGHT_VEC
        assert p["sub_q_weight"] == _SUB_Q_WEIGHT

    def test_legal_provision_favors_bm25(self):
        p = _QUERY_ROUTING_PROFILES["legal_provision"]
        assert p["lane_weight_bm25"] > p["lane_weight_vec"]

    def test_comparison_favors_vector(self):
        p = _QUERY_ROUTING_PROFILES["comparison"]
        assert p["lane_weight_vec"] > p["lane_weight_bm25"]

    def test_weights_within_bounds(self):
        for name, profile in _QUERY_ROUTING_PROFILES.items():
            bm25 = profile["lane_weight_bm25"]
            vec = profile["lane_weight_vec"]
            subq = profile["sub_q_weight"]
            assert 0.1 <= bm25 <= 2.0, f"{name} bm25={bm25} out of [0.1, 2.0]"
            assert 0.1 <= vec <= 2.0, f"{name} vec={vec} out of [0.1, 2.0]"
            assert 0.1 <= subq <= 0.6, f"{name} sub_q={subq} out of [0.1, 0.6]"

    def test_sub_q_weight_below_primary(self):
        for name, profile in _QUERY_ROUTING_PROFILES.items():
            assert profile["sub_q_weight"] < _PRIMARY_Q_WEIGHT, (
                f"{name}: sub_q_weight ({profile['sub_q_weight']}) >= "
                f"_PRIMARY_Q_WEIGHT ({_PRIMARY_Q_WEIGHT})"
            )

    def test_weights_are_positive(self):
        for name, profile in _QUERY_ROUTING_PROFILES.items():
            for key in self.REQUIRED_KEYS:
                assert profile[key] > 0, f"{name}.{key} is not positive"


class TestEnvFloatHelper:
    """Test the _env_float safe-parsing helper."""

    def test_valid_float(self, monkeypatch):
        monkeypatch.setenv("_TEST_FLOAT", "1.5")
        assert _env_float("_TEST_FLOAT") == 1.5

    def test_unset_returns_none(self, monkeypatch):
        monkeypatch.delenv("_TEST_FLOAT", raising=False)
        assert _env_float("_TEST_FLOAT") is None

    def test_invalid_returns_none(self, monkeypatch):
        monkeypatch.setenv("_TEST_FLOAT", "abc")
        assert _env_float("_TEST_FLOAT") is None

    def test_empty_string_returns_none(self, monkeypatch):
        monkeypatch.setenv("_TEST_FLOAT", "")
        assert _env_float("_TEST_FLOAT") is None

    def test_negative_float(self, monkeypatch):
        monkeypatch.setenv("_TEST_FLOAT", "-0.5")
        assert _env_float("_TEST_FLOAT") == -0.5
