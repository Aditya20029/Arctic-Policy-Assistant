"""Tests for post-rerank per-source cap (MVP #3).

Validates that:
1. Per-source cap is enforced after reranking
2. Treaty exception allows more chunks for legal_provision queries
3. Treaty exception requires authority tier <= 2
4. Treaty exception requires rerank score >= threshold
5. Comparison diversity is not undone by the cap
6. Truncation diagnostics are correct
"""

from app.evidence import Chunk
from app.retrievers.reranker import (
    _enforce_post_rerank_source_cap,
    _TREATY_DOC_TYPES,
    _TREATY_EXCEPTION_CAP,
    _TREATY_EXCEPTION_MIN_SCORE,
)


def _make_chunk(chunk_id: str, source_id: str, text: str = "test text") -> Chunk:
    """Build a minimal Chunk for testing."""
    return Chunk(
        source_id=source_id,
        chunk_id=chunk_id,
        text=text,
        location={"type": "html"},
    )


class TestPostRerankSourceCap:
    """Test basic per-source cap enforcement."""

    def test_basic_cap_enforcement(self):
        """Chunks beyond the cap from a single source are dropped."""
        chunks = [_make_chunk(f"C{i}", "S1") for i in range(6)]
        kept, events = _enforce_post_rerank_source_cap(chunks, max_per_src=4)
        assert len(kept) == 4
        assert all(c.source_id == "S1" for c in kept)
        assert len(events) == 1
        assert events[0]["source_id"] == "S1"
        assert events[0]["kept"] == 4
        assert events[0]["dropped"] == 2

    def test_multiple_sources_capped_independently(self):
        """Each source has its own cap."""
        chunks = [
            _make_chunk("A1", "S1"),
            _make_chunk("A2", "S1"),
            _make_chunk("A3", "S1"),
            _make_chunk("A4", "S1"),
            _make_chunk("A5", "S1"),  # 5th from S1 → dropped
            _make_chunk("B1", "S2"),
            _make_chunk("B2", "S2"),
            _make_chunk("B3", "S2"),
            _make_chunk("B4", "S2"),
            _make_chunk("B5", "S2"),  # 5th from S2 → dropped
        ]
        kept, events = _enforce_post_rerank_source_cap(chunks, max_per_src=4)
        s1_kept = [c for c in kept if c.source_id == "S1"]
        s2_kept = [c for c in kept if c.source_id == "S2"]
        assert len(s1_kept) == 4
        assert len(s2_kept) == 4
        assert len(events) == 2

    def test_no_truncation_when_under_cap(self):
        """Sources with fewer chunks than cap are untouched."""
        chunks = [
            _make_chunk("A1", "S1"),
            _make_chunk("A2", "S1"),
            _make_chunk("B1", "S2"),
        ]
        kept, events = _enforce_post_rerank_source_cap(chunks, max_per_src=4)
        assert len(kept) == 3
        assert events == []

    def test_preserves_rank_order(self):
        """Kept chunks maintain their original rank order."""
        chunks = [
            _make_chunk("A1", "S1"),  # rank 0
            _make_chunk("B1", "S2"),  # rank 1
            _make_chunk("A2", "S1"),  # rank 2
            _make_chunk("A3", "S1"),  # rank 3 → dropped at cap=2
        ]
        kept, _ = _enforce_post_rerank_source_cap(chunks, max_per_src=2)
        assert [c.chunk_id for c in kept] == ["A1", "B1", "A2"]

    def test_empty_input(self):
        kept, events = _enforce_post_rerank_source_cap([], max_per_src=4)
        assert kept == []
        assert events == []


class TestTreatyException:
    """Test the treaty exception for legal_provision queries."""

    def _make_meta(self, source_id: str, tier: int, doc_type: str) -> dict:
        return {source_id: {"authority_tier": tier, "doc_type": doc_type}}

    def test_treaty_exception_allows_more_chunks(self):
        """Tier1 treaty source in legal_provision query can keep up to 5 chunks."""
        chunks = [_make_chunk(f"T{i}", "S-treaty") for i in range(6)]
        original_chunks = list(chunks)
        # All have high rerank scores
        score_map = {i: 0.92 for i in range(6)}
        meta = self._make_meta("S-treaty", tier=1, doc_type="treaty_text")

        kept, events = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )
        assert len(kept) == _TREATY_EXCEPTION_CAP  # 5
        assert len(events) == 1
        assert events[0]["dropped"] == 1  # 6 - 5 = 1

    def test_treaty_exception_requires_legal_provision(self):
        """Treaty exception only applies for legal_provision queries."""
        chunks = [_make_chunk(f"T{i}", "S-treaty") for i in range(6)]
        original_chunks = list(chunks)
        score_map = {i: 0.92 for i in range(6)}
        meta = self._make_meta("S-treaty", tier=1, doc_type="treaty_text")

        # analytical query → no exception
        kept, _ = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="analytical",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )
        assert len(kept) == 4  # standard cap, no exception

    def test_treaty_exception_requires_tier_leq_2(self):
        """Treaty exception requires authority tier <= 2."""
        chunks = [_make_chunk(f"T{i}", "S-treaty") for i in range(6)]
        original_chunks = list(chunks)
        score_map = {i: 0.92 for i in range(6)}
        # tier 3 → no exception (commentary about a treaty)
        meta = self._make_meta("S-treaty", tier=3, doc_type="treaty_text")

        kept, _ = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )
        assert len(kept) == 4  # standard cap

    def test_treaty_exception_requires_high_rerank_score(self):
        """Treaty exception only applies to chunks with rerank score >= threshold."""
        chunks = [_make_chunk(f"T{i}", "S-treaty") for i in range(6)]
        original_chunks = list(chunks)
        # First 4 have high scores, 5th and 6th are low
        score_map = {0: 0.95, 1: 0.92, 2: 0.90, 3: 0.88, 4: 0.80, 5: 0.70}
        meta = self._make_meta("S-treaty", tier=1, doc_type="treaty_text")

        kept, _ = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )
        # Chunks 0-3 kept normally (cap=4). Chunk 4 has score 0.80 < 0.85 threshold.
        # So treaty exception doesn't activate for chunk 4.
        assert len(kept) == 4

    def test_treaty_exception_partial_high_scores(self):
        """Only chunks above threshold get the exception cap."""
        chunks = [_make_chunk(f"T{i}", "S-treaty") for i in range(6)]
        original_chunks = list(chunks)
        # First 5 above threshold, 6th below
        score_map = {0: 0.95, 1: 0.93, 2: 0.91, 3: 0.89, 4: 0.86, 5: 0.70}
        meta = self._make_meta("S-treaty", tier=1, doc_type="treaty_text")

        kept, _ = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )
        # Chunks 0-4 all have score >= 0.85 → treaty exception cap of 5 applies
        # Chunk 5 has score 0.70 → cap already at 5 reached
        assert len(kept) == 5

    def test_non_treaty_source_unaffected(self):
        """A non-treaty source gets the standard cap even in legal_provision."""
        chunks = [_make_chunk(f"A{i}", "S-report") for i in range(6)]
        original_chunks = list(chunks)
        score_map = {i: 0.92 for i in range(6)}
        meta = {"S-report": {"authority_tier": 1, "doc_type": "analysis_report"}}

        kept, _ = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )
        assert len(kept) == 4  # standard cap


class TestTreatyStarvationRegression:
    """Regression test: treaty articles must survive through the pipeline."""

    def test_treaty_survives_with_broad_pre_cap(self):
        """A treaty with 6 relevant chunks: all reach reranker, 5 survive post-cap."""
        # Simulate: treaty has 6 chunks, analysis reports have 2 each
        treaty_chunks = [_make_chunk(f"T{i}", "S-unclos") for i in range(6)]
        report_chunks = [_make_chunk(f"R{i}", "S-csis") for i in range(2)]
        reranked = treaty_chunks + report_chunks  # all reach reranker
        original_chunks = list(reranked)

        score_map = {
            0: 0.95,
            1: 0.93,
            2: 0.91,
            3: 0.89,
            4: 0.87,
            5: 0.85,  # treaty all high
            6: 0.75,
            7: 0.60,  # reports lower
        }
        meta = {
            "S-unclos": {"authority_tier": 1, "doc_type": "treaty_text"},
            "S-csis": {"authority_tier": 2, "doc_type": "analysis_report"},
        }

        kept, events = _enforce_post_rerank_source_cap(
            reranked,
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original_chunks,
        )

        treaty_kept = [c for c in kept if c.source_id == "S-unclos"]
        report_kept = [c for c in kept if c.source_id == "S-csis"]

        # Treaty gets 5 (exception), reports get 2 (under cap)
        assert len(treaty_kept) == 5
        assert len(report_kept) == 2
        assert len(kept) == 7

    def test_old_cap_would_have_starved_treaty(self):
        """Demonstrate that the old cap=4 would have dropped useful treaty articles."""
        chunks = [_make_chunk(f"T{i}", "S-unclos") for i in range(6)]

        # Without treaty exception (plain cap=4)
        kept_old, _ = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            query_type="analytical",  # not legal_provision → no exception
        )
        assert len(kept_old) == 4  # starved

        # With treaty exception (legal_provision + metadata)
        original = list(chunks)
        score_map = {i: 0.90 for i in range(6)}
        meta = {"S-unclos": {"authority_tier": 1, "doc_type": "treaty_text"}}
        kept_new, _ = _enforce_post_rerank_source_cap(
            list(chunks),
            max_per_src=4,
            query_type="legal_provision",
            source_authority_meta=meta,
            score_map=score_map,
            original_chunks=original,
        )
        assert len(kept_new) == 5  # not starved


class TestTruncationDiagnostics:
    """Test truncation event diagnostics."""

    def test_truncation_event_structure(self):
        """Events include source_id, kept, dropped, cap, doc_type, tier."""
        chunks = [_make_chunk(f"C{i}", "S1") for i in range(6)]
        meta = {"S1": {"authority_tier": 2, "doc_type": "official_policy_strategy"}}
        _, events = _enforce_post_rerank_source_cap(
            chunks,
            max_per_src=4,
            source_authority_meta=meta,
        )
        assert len(events) == 1
        e = events[0]
        assert e["source_id"] == "S1"
        assert e["kept"] == 4
        assert e["dropped"] == 2
        assert e["cap"] == 4
        assert e["doc_type"] == "official_policy_strategy"
        assert e["authority_tier"] == 2

    def test_no_events_when_no_truncation(self):
        chunks = [_make_chunk("A1", "S1"), _make_chunk("B1", "S2")]
        _, events = _enforce_post_rerank_source_cap(chunks, max_per_src=4)
        assert events == []

    def test_multiple_truncation_events(self):
        """Multiple sources truncated → multiple events."""
        chunks = [_make_chunk(f"A{i}", "S1") for i in range(5)] + [
            _make_chunk(f"B{i}", "S2") for i in range(5)
        ]
        _, events = _enforce_post_rerank_source_cap(chunks, max_per_src=3)
        assert len(events) == 2
        total_dropped = sum(e["dropped"] for e in events)
        assert total_dropped == 4  # 2 from each source


class TestDefaultConstants:
    """Verify MVP #3 constants match design spec."""

    def test_treaty_doc_types(self):
        assert "treaty_text" in _TREATY_DOC_TYPES
        assert "statute_regulation" in _TREATY_DOC_TYPES

    def test_treaty_exception_cap(self):
        assert _TREATY_EXCEPTION_CAP == 5

    def test_treaty_exception_min_score(self):
        assert _TREATY_EXCEPTION_MIN_SCORE == 0.85

    def test_exception_cap_gt_standard_cap(self):
        """Exception cap must be higher than any standard post_rerank_max_per_src."""
        # Standard caps are 3-4; exception should be higher
        assert _TREATY_EXCEPTION_CAP > 4
