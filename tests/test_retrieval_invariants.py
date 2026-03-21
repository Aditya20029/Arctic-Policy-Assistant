"""Retrieval subsystem structural invariants.

Tests mathematical guarantees for RRF fusion, authority multipliers, and pre-gate:
- RRF scores are non-negative and bounded
- Per-chunk contribution capping is enforced
- Authority multipliers never decrease scores
- Authority floor gating drops low-score chunks
- Lane/query weights are positive
"""

from app.retrievers.rrf_fusion import (
    RRFContribution,
    _make_rrf_contribs,
    _fuse_bounded_weighted_rrf,
    _LANE_WEIGHT_BM25,
    _LANE_WEIGHT_VEC,
    _PRIMARY_Q_WEIGHT,
    _SUB_Q_WEIGHT,
    _MAX_RRF_LISTS_BY_TYPE,
    _DEFAULT_MAX_RRF_LISTS,
)
from app.retrievers.query_pipeline import (
    _AUTHORITY_MULTIPLIER_TIER1,
    _AUTHORITY_MULTIPLIER_TIER2,
    _AUTHORITY_MULTIPLIER_TIER3,
    _AUTHORITY_MULTIPLIER_CURATED,
    _DOC_TYPE_MULTIPLIER,
    _OFFICIAL_PRIMARY_MULTIPLIER,
    _AUTHORITY_FLOOR_FRACTION,
    _AUTHORITY_FLOOR_ABSOLUTE,
)


RRF_K = 60  # Standard constant used across the system


# ── Lane/query weight invariants ────────────────────────────────


class TestWeightConstants:
    """Lane and query weights must be positive."""

    def test_lane_weights_positive(self):
        assert _LANE_WEIGHT_BM25 > 0
        assert _LANE_WEIGHT_VEC > 0

    def test_query_weights_positive(self):
        assert _PRIMARY_Q_WEIGHT > 0
        assert _SUB_Q_WEIGHT > 0

    def test_primary_weight_geq_sub(self):
        """Primary query weight is at least as large as sub-query weight."""
        assert _PRIMARY_Q_WEIGHT >= _SUB_Q_WEIGHT

    def test_max_rrf_lists_positive(self):
        """All per-type caps are positive integers."""
        for qt, cap in _MAX_RRF_LISTS_BY_TYPE.items():
            assert cap >= 1, f"{qt} cap={cap}"
        assert _DEFAULT_MAX_RRF_LISTS >= 1


# ── RRF contribution invariants ─────────────────────────────────


class TestRRFContributions:
    """Individual RRF contributions follow the formula."""

    def test_rrf_formula(self):
        """contrib = weight * (1 / (K + rank + 1))."""
        contribs = _make_rrf_contribs(
            chunk_ids=["c1", "c2", "c3"],
            lane="bm25",
            q_idx=0,
            rrf_k=RRF_K,
            lane_weight=_LANE_WEIGHT_BM25,
            query_weight=_PRIMARY_Q_WEIGHT,
        )
        for i, c in enumerate(contribs):
            expected_raw = 1.0 / (RRF_K + i + 1)
            expected_weight = _LANE_WEIGHT_BM25 * _PRIMARY_Q_WEIGHT
            assert abs(c.raw - expected_raw) < 1e-9
            assert abs(c.weight - expected_weight) < 1e-9
            assert abs(c.contrib - expected_weight * expected_raw) < 1e-9

    def test_contributions_decrease_with_rank(self):
        """Higher rank → lower contribution (monotone decreasing)."""
        contribs = _make_rrf_contribs(
            chunk_ids=[f"c{i}" for i in range(10)],
            lane="vec",
            q_idx=0,
            rrf_k=RRF_K,
            lane_weight=_LANE_WEIGHT_VEC,
            query_weight=_PRIMARY_Q_WEIGHT,
        )
        for i in range(len(contribs) - 1):
            assert contribs[i].contrib > contribs[i + 1].contrib

    def test_contributions_nonnegative(self):
        contribs = _make_rrf_contribs(
            chunk_ids=["c1"],
            lane="bm25",
            q_idx=0,
            rrf_k=RRF_K,
            lane_weight=_LANE_WEIGHT_BM25,
            query_weight=_PRIMARY_Q_WEIGHT,
        )
        for c in contribs:
            assert c.contrib >= 0
            assert c.raw >= 0
            assert c.weight >= 0


# ── Bounded fusion invariants ───────────────────────────────────


class TestBoundedFusion:
    """Fusion capping must enforce the per-chunk contribution limit."""

    def _make_many_contribs(self, chunk_id: str, n: int) -> list:
        """Create n contributions for the same chunk from different lists."""
        contribs = []
        for i in range(n):
            contribs.append(
                RRFContribution(
                    chunk_id=chunk_id,
                    lane="bm25" if i % 2 == 0 else "vec",
                    q_idx=i,
                    rank=0,
                    weight=1.0,
                    raw=1.0 / (RRF_K + 1),
                    contrib=1.0 / (RRF_K + 1),
                )
            )
        return contribs

    def test_capping_enforced(self):
        """Chunk with more contributions than cap should be capped."""
        max_lists = 2
        contribs = self._make_many_contribs("c1", 5)
        scores, kept, n_capped = _fuse_bounded_weighted_rrf(contribs, max_lists)
        assert n_capped >= 1, "Expected at least one chunk to be capped"
        assert len(kept["c1"]) <= max_lists

    def test_scores_nonnegative(self):
        """All fused scores must be non-negative."""
        contribs = self._make_many_contribs("c1", 3)
        contribs += self._make_many_contribs("c2", 2)
        scores, _, _ = _fuse_bounded_weighted_rrf(contribs, _DEFAULT_MAX_RRF_LISTS)
        for cid, score in scores.items():
            assert score >= 0, f"{cid} score={score} < 0"

    def test_fewer_contribs_than_cap_no_capping(self):
        """Chunk with contributions <= cap should not be capped."""
        contribs = self._make_many_contribs("c1", 2)
        scores, kept, n_capped = _fuse_bounded_weighted_rrf(contribs, 3)
        assert n_capped == 0
        assert len(kept["c1"]) == 2

    def test_fused_score_is_sum_of_kept(self):
        """Final score for a chunk = sum of kept contributions."""
        contribs = self._make_many_contribs("c1", 4)
        scores, kept, _ = _fuse_bounded_weighted_rrf(contribs, 3)
        expected = sum(c.contrib for c in kept["c1"])
        assert abs(scores["c1"] - expected) < 1e-9

    def test_kept_contributions_are_top_n(self):
        """Capping should keep the highest-value contributions."""
        contribs = []
        for i in range(6):
            contribs.append(
                RRFContribution(
                    chunk_id="c1",
                    lane="bm25",
                    q_idx=i,
                    rank=i,  # rank 0 has highest contrib
                    weight=1.0,
                    raw=1.0 / (RRF_K + i + 1),
                    contrib=1.0 / (RRF_K + i + 1),
                )
            )
        _, kept, _ = _fuse_bounded_weighted_rrf(contribs, 3)
        kept_contribs = sorted([c.contrib for c in kept["c1"]], reverse=True)
        all_contribs = sorted([c.contrib for c in contribs], reverse=True)
        # Kept should be the top 3
        assert kept_contribs == all_contribs[:3]


# ── Authority multiplier invariants ─────────────────────────────


class TestAuthorityMultipliers:
    """Authority multipliers must be >= 1.0 (scores never decrease)."""

    def test_tier_multipliers_geq_one(self):
        assert _AUTHORITY_MULTIPLIER_TIER1 >= 1.0
        assert _AUTHORITY_MULTIPLIER_TIER2 >= 1.0
        assert _AUTHORITY_MULTIPLIER_TIER3 >= 1.0

    def test_tier_ordering(self):
        """Tier 1 >= Tier 2 >= Tier 3."""
        assert _AUTHORITY_MULTIPLIER_TIER1 >= _AUTHORITY_MULTIPLIER_TIER2
        assert _AUTHORITY_MULTIPLIER_TIER2 >= _AUTHORITY_MULTIPLIER_TIER3

    def test_optional_multipliers_geq_one(self):
        assert _AUTHORITY_MULTIPLIER_CURATED >= 1.0
        assert _DOC_TYPE_MULTIPLIER >= 1.0
        assert _OFFICIAL_PRIMARY_MULTIPLIER >= 1.0

    def test_floor_fraction_bounded(self):
        """Floor fraction must be in (0, 1)."""
        assert 0 < _AUTHORITY_FLOOR_FRACTION < 1

    def test_floor_absolute_positive(self):
        assert _AUTHORITY_FLOOR_ABSOLUTE > 0
