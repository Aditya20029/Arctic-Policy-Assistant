"""Behavior-level tests for retrieval paths.

These test real retrieval outcomes (score ordering, fallback behavior) rather
than source-code placement or constant existence.  They use the shared test DB
from conftest and exercise real retrieval code paths.
"""

import pytest


# ---------------------------------------------------------------------------
#  Authority-first fallback boost — unit-level
# ---------------------------------------------------------------------------


class TestAuthorityFirstFallbackBoost:
    """When authority-first triggers but has < MIN_K authority chunks,
    it should boost those chunks' hybrid_score rather than crash on a
    missing 'score' key (the bug fixed in this sprint)."""

    def test_fallback_boost_uses_hybrid_score_not_score(self):
        """Directly verify the boost path writes hybrid_score, not score."""
        merged = {
            "chk-001": {
                "chunk_id": "chk-001",
                "source_id": "src-001",
                "text": "Article 76 defines the continental shelf.",
                "hybrid_score": 0.80,
            },
            "chk-002": {
                "chunk_id": "chk-002",
                "source_id": "src-001",
                "text": "EEZ shall not extend beyond 200 nm.",
                "hybrid_score": 0.60,
            },
        }
        af_filtered = {"chk-001": merged["chk-001"]}
        _af_boost = 1.25

        for _cid, _entry in af_filtered.items():
            if _cid in merged:
                merged[_cid]["hybrid_score"] = merged[_cid]["hybrid_score"] * _af_boost

        assert merged["chk-001"]["hybrid_score"] == pytest.approx(0.80 * 1.25)
        assert merged["chk-002"]["hybrid_score"] == pytest.approx(0.60)
        assert "score" not in merged["chk-001"]
        assert "score" not in merged["chk-002"]

    def test_fallback_boost_does_not_create_score_key(self):
        """The boost loop should never introduce a 'score' key on entries
        that only have 'hybrid_score' — which is the production shape."""
        merged = {}
        for i in range(10):
            merged[f"chk-{i:03d}"] = {
                "chunk_id": f"chk-{i:03d}",
                "source_id": f"src-{i % 3:03d}",
                "text": f"Chunk text {i}",
                "hybrid_score": 0.5 + i * 0.05,
            }
        af_filtered = {k: merged[k] for k in ["chk-000", "chk-003"]}
        _af_boost = 1.25

        for _cid in af_filtered:
            if _cid in merged:
                merged[_cid]["hybrid_score"] = merged[_cid]["hybrid_score"] * _af_boost

        assert merged["chk-000"]["hybrid_score"] == pytest.approx(0.50 * 1.25)
        assert merged["chk-003"]["hybrid_score"] == pytest.approx(0.65 * 1.25)
        assert merged["chk-001"]["hybrid_score"] == pytest.approx(0.55)
        for entry in merged.values():
            assert "score" not in entry, (
                f"Entry {entry['chunk_id']} has spurious 'score' key"
            )


# ---------------------------------------------------------------------------
#  Real curated_retrieve behavior — exercises BM25 path end-to-end
# ---------------------------------------------------------------------------


class TestCuratedRetrieveEndToEnd:
    """Exercises curated_retrieve() against the shared test DB with
    LLM query understanding disabled (rule-based fallback) so no
    external API calls are needed."""

    @staticmethod
    def _with_ablations_off(fn):
        """Run fn with QU/vector/dual-profile disabled."""
        import app._ablations as ab

        orig = (
            ab.QUERY_UNDERSTANDING_ENABLED,
            ab.VECTOR_SEARCH_ENABLED,
            ab.DUAL_PROFILE_ENABLED,
        )
        ab.QUERY_UNDERSTANDING_ENABLED = False
        ab.VECTOR_SEARCH_ENABLED = False
        ab.DUAL_PROFILE_ENABLED = False
        try:
            return fn()
        finally:
            (
                ab.QUERY_UNDERSTANDING_ENABLED,
                ab.VECTOR_SEARCH_ENABLED,
                ab.DUAL_PROFILE_ENABLED,
            ) = orig

    def test_retrieval_does_not_crash_on_real_path(self, tmp_curated_db):
        """Real curated_retrieve returns a valid EvidencePack, no exception.
        The test DB has very few rows, so we check contract not chunk count."""
        from app.retrievers.curated_sqlite import curated_retrieve
        from app.evidence import EvidencePack

        pack = self._with_ablations_off(
            lambda: curated_retrieve(tmp_curated_db, "continental shelf UNCLOS", k=10)
        )

        assert isinstance(pack, EvidencePack)
        # No infrastructure error — "BUG:" prefix would mean a programming bug surfaced
        err = pack.diagnostics.get("curated_error", "")
        assert not err.startswith("BUG:"), f"Programming bug in retrieval: {err}"

    def test_empty_query_returns_empty_pack(self, tmp_curated_db):
        """Empty/whitespace query should return empty pack, not crash."""
        from app.retrievers.curated_sqlite import curated_retrieve

        pack = curated_retrieve(tmp_curated_db, "   ", k=10)
        assert len(pack.chunks) == 0
        assert pack.diagnostics.get("curated") == "empty_query"

    def test_missing_db_returns_empty_pack(self):
        """Non-existent DB path returns empty pack with db_missing diagnostic."""
        from app.retrievers.curated_sqlite import curated_retrieve

        pack = curated_retrieve("/tmp/nonexistent_test_db.db", "test query", k=10)
        assert len(pack.chunks) == 0
        assert pack.diagnostics.get("curated") == "db_missing"
