"""Tests for web RRF fusion (app.retrievers.web_rrf)."""

from app.evidence import Chunk, Source
from app.retrievers.web_rrf import (
    BranchResult,
    fuse_web_rrf,
    _canonicalize_source_id,
)


# ── Helpers ────────────────────────────────────────────────────────────


def _src(sid: str, title: str = "", url: str = "") -> Source:
    return Source(
        source_id=sid,
        title=title or f"Source {sid}",
        canonical_url=url or f"https://example.com/{sid}",
        tier="web",
    )


def _chunk(sid: str, cid: str, text: str = "Sample text") -> Chunk:
    return Chunk(source_id=sid, chunk_id=cid, text=text, location={"type": "html"})


def _branch(
    q_idx: int, sources: list[Source], chunks: list[Chunk], query: str = ""
) -> BranchResult:
    """Build a successful BranchResult with positional chunk scores."""
    scores = {c.chunk_id: 1.0 / (1 + i) for i, c in enumerate(chunks)}
    return BranchResult(
        q_idx=q_idx,
        query=query or f"query_{q_idx}",
        ok=True,
        chunks=chunks,
        sources=sources,
        chunk_scores=scores,
    )


def _failed_branch(q_idx: int, query: str = "", error: str = "timeout") -> BranchResult:
    return BranchResult(
        q_idx=q_idx, query=query or f"query_{q_idx}", ok=False, error=error
    )


# ── Tests ──────────────────────────────────────────────────────────────


class TestSingleQueryPassthrough:
    """Single successful branch → passthrough with metadata attached."""

    def test_returns_chunks_in_score_order(self):
        s1, s2 = _src("W1"), _src("W2")
        c1, c2 = _chunk("W1", "W1:C1"), _chunk("W2", "W2:C1")
        branch = _branch(0, [s1, s2], [c1, c2])

        chunks, sources, diag = fuse_web_rrf([branch])

        assert len(chunks) == 2
        assert chunks[0].chunk_id == "W1:C1"  # higher positional score
        assert len(sources) == 2

    def test_attaches_metadata(self):
        s1 = _src("W1")
        c1 = _chunk("W1", "W1:C1")
        branch = _branch(0, [s1], [c1])

        chunks, _, _ = fuse_web_rrf([branch])

        loc = chunks[0].location
        assert loc["web_query_ids"] == [0]
        assert loc["web_query_count"] == 1
        assert isinstance(loc["web_fused_score"], float)


class TestMultiQueryAgreement:
    """Source appearing in multiple branches gets agreement boost."""

    def test_shared_source_scores_higher(self):
        # Source W1 appears in both branches; W2 only in branch 0; W3 only in branch 1
        s1a, s2 = _src("W1"), _src("W2")
        s1b, s3 = _src("W1"), _src("W3")

        c1a = _chunk("W1", "W1:C1", "Text from branch 0")
        c2 = _chunk("W2", "W2:C1")
        c1b = _chunk(
            "W1", "W1:C2", "Text from branch 1"
        )  # different chunk, same source
        c3 = _chunk("W3", "W3:C1")

        b0 = _branch(0, [s1a, s2], [c1a, c2])
        b1 = _branch(1, [s1b, s3], [c1b, c3])

        chunks, sources, diag = fuse_web_rrf([b0, b1])

        # W1 should be ranked first (agreement boost)
        assert chunks[0].source_id == "W1"
        assert diag["web_rrf_multi_query_sources"] >= 1

    def test_agreement_metadata_on_shared_source(self):
        s1a = _src("W1")
        s1b = _src("W1")
        c1a = _chunk("W1", "W1:C1")
        c1b = _chunk("W1", "W1:C2")

        b0 = _branch(0, [s1a], [c1a])
        b1 = _branch(1, [s1b], [c1b])

        chunks, _, diag = fuse_web_rrf([b0, b1])

        # Check chunk metadata
        w1_chunk = next(c for c in chunks if c.source_id == "W1")
        assert sorted(w1_chunk.location["web_query_ids"]) == [0, 1]
        assert w1_chunk.location["web_query_count"] == 2

        # Check agreement diagnostics
        assert "W1" in diag["web_rrf_agreement_top5"]
        assert diag["web_rrf_agreement_top5"]["W1"]["matched_subqueries"] == 2


class TestBoundedContributions:
    """Utility supports bounding generally (tested with 4 inputs, cap 3)."""

    def test_caps_contributions(self):
        # Same source appears in 4 branches
        branches = []
        for i in range(4):
            branches.append(_branch(i, [_src("W1")], [_chunk("W1", f"W1:C{i}")]))

        chunks, _, diag = fuse_web_rrf(branches, max_lists_per_source=3)

        assert diag["web_rrf_capped"] >= 1
        # Source still appears, just with bounded score
        assert len(chunks) >= 1
        assert chunks[0].source_id == "W1"


class TestSourceLevelDedup:
    """Same source_id from multiple queries appears once in output."""

    def test_one_representative_per_source(self):
        s1a, s1b = _src("W1"), _src("W1")
        c1a = _chunk("W1", "W1:C1", "First branch text")
        c1b = _chunk("W1", "W1:C2", "Second branch text")

        b0 = _branch(0, [s1a], [c1a])
        b1 = _branch(1, [s1b], [c1b])

        chunks, sources, _ = fuse_web_rrf([b0, b1])

        # Only one representative chunk for W1
        w1_chunks = [c for c in chunks if c.source_id == "W1"]
        assert len(w1_chunks) == 1

        # Only one source entry for W1
        w1_sources = [s for s in sources if s.source_id == "W1"]
        assert len(w1_sources) == 1

    def test_different_chunk_ids_same_source_recognized(self):
        """Different chunk_ids but same source_id → agreement."""
        s1a, s1b = _src("W1"), _src("W1")
        c1a = _chunk("W1", "W1:H1", "Highlight text")
        c1b = _chunk("W1", "W1:C1", "Content text")

        b0 = _branch(0, [s1a], [c1a])
        b1 = _branch(1, [s1b], [c1b])

        chunks, _, diag = fuse_web_rrf([b0, b1])

        assert diag["web_rrf_multi_query_sources"] >= 1
        w1 = next(c for c in chunks if c.source_id == "W1")
        assert w1.location["web_query_count"] == 2


class TestEmptyInput:
    """Graceful handling of empty/all-failed inputs."""

    def test_no_branches(self):
        chunks, sources, diag = fuse_web_rrf([])
        assert chunks == []
        assert sources == []
        assert diag["web_rrf_queries"] == 0

    def test_all_branches_failed(self):
        b0 = _failed_branch(0, error="timeout")
        b1 = _failed_branch(1, error="api_error")

        chunks, sources, diag = fuse_web_rrf([b0, b1])

        assert chunks == []
        assert sources == []
        assert diag["web_rrf_queries"] == 2
        assert diag["web_rrf_sources_after"] == 0


class TestDiagnosticsCompleteness:
    """All expected diagnostic keys are present."""

    REQUIRED_KEYS = {
        "web_rrf_queries",
        "web_rrf_sources_before",
        "web_rrf_sources_after",
        "web_rrf_chunks_before",
        "web_rrf_chunks_after",
        "web_rrf_multi_query_sources",
        "web_rrf_capped",
        "web_query_branches",
        "web_rrf_agreement_top5",
    }

    def test_all_keys_present_multi_branch(self):
        b0 = _branch(0, [_src("W1")], [_chunk("W1", "W1:C1")])
        b1 = _branch(1, [_src("W2")], [_chunk("W2", "W2:C1")])

        _, _, diag = fuse_web_rrf([b0, b1])

        assert self.REQUIRED_KEYS.issubset(set(diag.keys()))

    def test_all_keys_present_empty(self):
        _, _, diag = fuse_web_rrf([])
        assert self.REQUIRED_KEYS.issubset(set(diag.keys()))

    def test_all_keys_present_all_failed(self):
        _, _, diag = fuse_web_rrf([_failed_branch(0), _failed_branch(1)])
        assert self.REQUIRED_KEYS.issubset(set(diag.keys()))


class TestChunkMetadata:
    """web_query_ids, web_query_count, web_fused_score on every output chunk."""

    def test_metadata_fields_present(self):
        b0 = _branch(
            0, [_src("W1"), _src("W2")], [_chunk("W1", "W1:C1"), _chunk("W2", "W2:C1")]
        )

        chunks, _, _ = fuse_web_rrf([b0])

        for c in chunks:
            assert "web_query_ids" in c.location
            assert "web_query_count" in c.location
            assert "web_fused_score" in c.location
            assert isinstance(c.location["web_query_ids"], list)
            assert isinstance(c.location["web_query_count"], int)
            assert isinstance(c.location["web_fused_score"], float)


class TestGracefulDegradation:
    """3→2→1 branches all produce valid output."""

    def test_three_branches(self):
        branches = [
            _branch(0, [_src("W1")], [_chunk("W1", "W1:C1")]),
            _branch(1, [_src("W2")], [_chunk("W2", "W2:C1")]),
            _branch(2, [_src("W3")], [_chunk("W3", "W3:C1")]),
        ]
        chunks, sources, diag = fuse_web_rrf(branches)
        assert len(chunks) == 3
        assert diag["web_rrf_queries"] == 3

    def test_two_branches_one_failed(self):
        branches = [
            _branch(0, [_src("W1")], [_chunk("W1", "W1:C1")]),
            _failed_branch(1, error="timeout"),
            _branch(2, [_src("W2")], [_chunk("W2", "W2:C1")]),
        ]
        chunks, sources, diag = fuse_web_rrf(branches)
        assert len(chunks) == 2
        assert diag["web_rrf_queries"] == 3

    def test_one_branch_two_failed(self):
        branches = [
            _failed_branch(0, error="timeout"),
            _branch(1, [_src("W1")], [_chunk("W1", "W1:C1")]),
            _failed_branch(2, error="api_error"),
        ]
        chunks, sources, diag = fuse_web_rrf(branches)
        assert len(chunks) == 1
        assert diag["web_rrf_queries"] == 3


class TestBranchDiagnostics:
    """web_query_branches correctly tracks success/failure per branch."""

    def test_branch_summary(self):
        branches = [
            _branch(0, [_src("W1")], [_chunk("W1", "W1:C1")], query="raw query"),
            _failed_branch(1, query="sub query", error="timeout"),
        ]
        _, _, diag = fuse_web_rrf(branches)

        bd = diag["web_query_branches"]
        assert len(bd) == 2

        assert bd[0]["q_idx"] == 0
        assert bd[0]["ok"] is True
        assert bd[0]["chunks"] == 1
        assert bd[0]["sources"] == 1

        assert bd[1]["q_idx"] == 1
        assert bd[1]["ok"] is False
        assert "timeout" in bd[1]["error"]


class TestCanonicalizeSourceId:
    """Source ID canonicalization fallback chain."""

    def test_uses_source_id_when_present(self):
        s = _src("W_abc123")
        assert _canonicalize_source_id(s) == "W_abc123"

    def test_falls_back_to_canonical_url(self):
        s = Source(
            source_id="",
            title="Test",
            canonical_url="https://state.gov/arctic",
            tier="web",
        )
        cid = _canonicalize_source_id(s)
        assert "state.gov" in cid
        assert "/arctic" in cid


class TestRRFScoreMechanics:
    """Verify the RRF score formula is applied correctly."""

    def test_primary_weight_higher_than_sub_in_fusion(self):
        """In multi-branch fusion, source ranked #1 in primary should
        contribute more than source ranked #1 in sub-query only."""
        # W1 appears only in primary (q_idx=0)
        # W2 appears only in sub-query (q_idx=1)
        # Both at rank 0 within their branch — but primary weight > sub weight
        b0 = _branch(0, [_src("W1")], [_chunk("W1", "W1:C1")])
        b1 = _branch(1, [_src("W2")], [_chunk("W2", "W2:C1")])

        chunks, _, _ = fuse_web_rrf([b0, b1])

        w1 = next(c for c in chunks if c.source_id == "W1")
        w2 = next(c for c in chunks if c.source_id == "W2")

        assert w1.location["web_fused_score"] > w2.location["web_fused_score"]

    def test_agreement_boosts_score(self):
        """Source in 2 sub-queries should score higher than source in 1 sub-query."""
        # W1 in sub-query 1 only
        # W2 in sub-queries 1 and 2 (agreement)
        b1 = _branch(
            1, [_src("W1"), _src("W2")], [_chunk("W1", "W1:C1"), _chunk("W2", "W2:C1")]
        )
        b2 = _branch(2, [_src("W2")], [_chunk("W2", "W2:C2")])

        chunks, _, _ = fuse_web_rrf([b1, b2])

        w2 = next(c for c in chunks if c.source_id == "W2")
        w1 = next(c for c in chunks if c.source_id == "W1")

        # W2 has contributions from 2 branches, W1 from only 1
        assert w2.location["web_fused_score"] > w1.location["web_fused_score"]
