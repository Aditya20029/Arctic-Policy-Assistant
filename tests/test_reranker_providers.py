"""Tests for multi-provider reranker (app/retrievers/reranker.py).

Covers:
  - Score normalization with clamping
  - Cohere rerank provider (mocked API)
  - Fallback chain: Cohere → LLM → original order
  - Provider dispatch based on RERANK_PROVIDER config
  - Post-scoring features remain provider-independent
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.evidence import EvidencePack, Chunk, Source
from app.retrievers.reranker import (
    _normalize_rerank_score,
    _cohere_rerank,
    rerank_chunks,
)


# ── Test helpers ──


def _make_chunk(chunk_id: str, text: str, source_id: str = "src1") -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        source_id=source_id,
        text=text,
        location={"type": "test"},
        heading="",
        section_path="",
    )


def _make_source(source_id: str, title: str = "Test Source") -> Source:
    return Source(
        source_id=source_id,
        title=title,
        canonical_url="https://example.com",
        tier="curated",
        source_perspective="unknown",
    )


def _make_pack(n_chunks: int = 6) -> EvidencePack:
    """Create a test pack with n_chunks chunks from 2 sources."""
    chunks = [
        _make_chunk(
            f"c{i}",
            f"Arctic policy text chunk {i} about Norway and UNCLOS",
            source_id=f"src{i % 2 + 1}",
        )
        for i in range(n_chunks)
    ]
    sources = [_make_source("src1", "Source A"), _make_source("src2", "Source B")]
    return EvidencePack(sources=sources, chunks=chunks, diagnostics={})


# ── Score Normalization Tests ──


class TestScoreNormalization:
    def test_clamp_above_1(self):
        assert _normalize_rerank_score(1.5, "cohere") == 1.0

    def test_clamp_below_0(self):
        assert _normalize_rerank_score(-0.3, "cohere") == 0.0

    def test_normal_range(self):
        assert _normalize_rerank_score(0.75, "cohere") == 0.75

    def test_exact_boundaries(self):
        assert _normalize_rerank_score(0.0, "openai") == 0.0
        assert _normalize_rerank_score(1.0, "openai") == 1.0

    def test_provider_agnostic(self):
        """Same raw score normalizes identically regardless of provider."""
        assert _normalize_rerank_score(0.5, "cohere") == _normalize_rerank_score(
            0.5, "openai"
        )
        assert _normalize_rerank_score(0.5, "cohere") == _normalize_rerank_score(
            0.5, "future_provider"
        )


# ── Cohere Rerank Tests (mocked) ──


class TestCohereRerank:
    @pytest.mark.asyncio
    async def test_cohere_rerank_scores(self):
        """Test Cohere rerank returns normalized scores."""
        chunks = [_make_chunk(f"c{i}", f"text {i}") for i in range(3)]

        mock_result = MagicMock()
        mock_result.results = [
            MagicMock(index=0, relevance_score=0.95),
            MagicMock(index=1, relevance_score=0.42),
            MagicMock(index=2, relevance_score=0.78),
        ]

        with (
            patch("app.retrievers.reranker.COHERE_API_KEY", "test-key"),
            patch("app.retrievers.reranker._get_cohere_client") as mock_client,
        ):
            client = AsyncMock()
            client.rerank = AsyncMock(return_value=mock_result)
            mock_client.return_value = client

            scores = await _cohere_rerank("test query", chunks)

        assert scores[0] == 0.95
        assert scores[1] == 0.42
        assert scores[2] == 0.78

    @pytest.mark.asyncio
    async def test_cohere_rerank_clamps_scores(self):
        """Test score clamping for out-of-range Cohere scores."""
        chunks = [_make_chunk("c0", "text 0")]

        mock_result = MagicMock()
        mock_result.results = [
            MagicMock(index=0, relevance_score=1.5),  # Above 1.0
        ]

        with (
            patch("app.retrievers.reranker.COHERE_API_KEY", "test-key"),
            patch("app.retrievers.reranker._get_cohere_client") as mock_client,
        ):
            client = AsyncMock()
            client.rerank = AsyncMock(return_value=mock_result)
            mock_client.return_value = client

            scores = await _cohere_rerank("test query", chunks)

        assert scores[0] == 1.0  # Clamped

    @pytest.mark.asyncio
    async def test_cohere_rerank_no_key_raises(self):
        """Test that missing COHERE_API_KEY raises ValueError."""
        with patch("app.retrievers.reranker.COHERE_API_KEY", ""):
            with pytest.raises(ValueError, match="COHERE_API_KEY not configured"):
                await _cohere_rerank("query", [_make_chunk("c0", "text")])


# ── Fallback Chain Tests ──


class TestFallbackChain:
    @pytest.mark.asyncio
    async def test_cohere_fail_falls_back_to_llm(self):
        """When Cohere fails, should fall back to LLM reranker."""
        pack = _make_pack(6)

        # Mock LLM response
        llm_scores = {
            "scores": [{"index": i, "relevance": 0.9 - i * 0.1} for i in range(6)]
        }
        mock_resp = MagicMock()
        mock_resp.output_text = json.dumps(llm_scores)
        mock_resp.output = [
            MagicMock(type="message", content=[MagicMock(text=json.dumps(llm_scores))])
        ]
        mock_resp.usage = MagicMock(input_tokens=100, output_tokens=50)

        with (
            patch("app.retrievers.reranker.RERANK_PROVIDER", "cohere"),
            patch("app.retrievers.reranker.COHERE_API_KEY", "test-key"),
            patch(
                "app.retrievers.reranker._cohere_rerank",
                side_effect=Exception("Cohere 500"),
            ),
            patch(
                "app.retrievers.reranker.llm_call_with_retry", return_value=mock_resp
            ),
            patch("app.retrievers.reranker.get_openai_client"),
            patch("app.retrievers.reranker.record_usage"),
        ):
            result = await rerank_chunks("fake-key", "test query", pack)
            assert result.diagnostics.get("rerank_provider") == "openai"
            assert result.diagnostics.get("reranked") is True

    @pytest.mark.asyncio
    async def test_both_fail_returns_original(self):
        """When both Cohere and LLM fail, return original order."""
        pack = _make_pack(6)

        with (
            patch("app.retrievers.reranker.RERANK_PROVIDER", "cohere"),
            patch("app.retrievers.reranker.COHERE_API_KEY", "test-key"),
            patch(
                "app.retrievers.reranker._cohere_rerank",
                side_effect=Exception("Cohere down"),
            ),
            patch(
                "app.retrievers.reranker.llm_call_with_retry",
                side_effect=Exception("LLM down"),
            ),
            patch("app.retrievers.reranker.get_openai_client"),
        ):
            result = await rerank_chunks("fake-key", "test query", pack)
            # Should return original pack unchanged
            assert result.chunks == pack.chunks

    @pytest.mark.asyncio
    async def test_cohere_success_skips_llm(self):
        """When Cohere succeeds, LLM should not be called."""
        pack = _make_pack(6)

        cohere_scores = {i: 0.9 - i * 0.1 for i in range(6)}

        with (
            patch("app.retrievers.reranker.RERANK_PROVIDER", "cohere"),
            patch("app.retrievers.reranker.COHERE_API_KEY", "test-key"),
            patch("app.retrievers.reranker._cohere_rerank", return_value=cohere_scores),
            patch("app.retrievers.reranker.llm_call_with_retry") as mock_llm,
        ):
            result = await rerank_chunks("fake-key", "test query", pack)
            assert result.diagnostics.get("rerank_provider") == "cohere"
            mock_llm.assert_not_called()

    @pytest.mark.asyncio
    async def test_openai_provider_skips_cohere(self):
        """When RERANK_PROVIDER=openai, Cohere should not be attempted."""
        pack = _make_pack(6)

        llm_scores = {
            "scores": [{"index": i, "relevance": 0.9 - i * 0.1} for i in range(6)]
        }
        mock_resp = MagicMock()
        mock_resp.output_text = json.dumps(llm_scores)
        mock_resp.output = [
            MagicMock(type="message", content=[MagicMock(text=json.dumps(llm_scores))])
        ]
        mock_resp.usage = MagicMock(input_tokens=100, output_tokens=50)

        with (
            patch("app.retrievers.reranker.RERANK_PROVIDER", "openai"),
            patch("app.retrievers.reranker._cohere_rerank") as mock_cohere,
            patch(
                "app.retrievers.reranker.llm_call_with_retry", return_value=mock_resp
            ),
            patch("app.retrievers.reranker.get_openai_client"),
            patch("app.retrievers.reranker.record_usage"),
        ):
            result = await rerank_chunks("fake-key", "test query", pack)
            assert result.diagnostics.get("rerank_provider") == "openai"
            mock_cohere.assert_not_called()

    @pytest.mark.asyncio
    async def test_fallback_when_cohere_key_empty(self):
        """When RERANK_PROVIDER=cohere but no key, fall back to LLM."""
        pack = _make_pack(6)

        llm_scores = {
            "scores": [{"index": i, "relevance": 0.9 - i * 0.1} for i in range(6)]
        }
        mock_resp = MagicMock()
        mock_resp.output_text = json.dumps(llm_scores)
        mock_resp.output = [
            MagicMock(type="message", content=[MagicMock(text=json.dumps(llm_scores))])
        ]
        mock_resp.usage = MagicMock(input_tokens=100, output_tokens=50)

        with (
            patch("app.retrievers.reranker.RERANK_PROVIDER", "cohere"),
            patch("app.retrievers.reranker.COHERE_API_KEY", ""),
            patch(
                "app.retrievers.reranker.llm_call_with_retry", return_value=mock_resp
            ),
            patch("app.retrievers.reranker.get_openai_client"),
            patch("app.retrievers.reranker.record_usage"),
        ):
            result = await rerank_chunks("fake-key", "test query", pack)
            # Should fall through to LLM since COHERE_API_KEY is empty
            assert result.diagnostics.get("rerank_provider") == "openai"


# ── Post-scoring features remain provider-independent ──


class TestPostScoringProviderIndependent:
    @pytest.mark.asyncio
    async def test_dedup_applies_with_cohere(self):
        """Deduplication and source cap should work regardless of provider."""
        # Create chunks with near-duplicates
        chunks = [
            _make_chunk("c0", "Norway's Arctic policy on UNCLOS Article 76", "src1"),
            _make_chunk(
                "c1", "Norway's Arctic policy on UNCLOS Article 76 details", "src1"
            ),
            _make_chunk("c2", "Russia's Northern Sea Route regulations", "src2"),
            _make_chunk("c3", "Denmark's Greenland sovereignty position", "src2"),
            _make_chunk("c4", "Canada's Northwest Passage claims", "src1"),
            _make_chunk("c5", "US FONOP operations in the Arctic", "src2"),
        ]
        sources = [_make_source("src1"), _make_source("src2")]
        pack = EvidencePack(sources=sources, chunks=chunks, diagnostics={})

        # Cohere returns scores for deduped chunks
        cohere_scores = {0: 0.95, 1: 0.85, 2: 0.70, 3: 0.60, 4: 0.50}

        with (
            patch("app.retrievers.reranker.RERANK_PROVIDER", "cohere"),
            patch("app.retrievers.reranker.COHERE_API_KEY", "test-key"),
            patch("app.retrievers.reranker._cohere_rerank", return_value=cohere_scores),
        ):
            result = await rerank_chunks(
                "fake-key",
                "Norway Arctic policy",
                pack,
                post_rerank_max_per_src=2,
            )
            assert result.diagnostics.get("reranked") is True
            assert result.diagnostics.get("rerank_provider") == "cohere"

    @pytest.mark.asyncio
    async def test_skip_rerank_below_threshold(self):
        """Reranking should be skipped for fewer than min_chunks_to_rerank chunks."""
        pack = _make_pack(3)  # Below default threshold of 4
        result = await rerank_chunks("fake-key", "test query", pack)
        assert result is pack  # Returns unchanged
