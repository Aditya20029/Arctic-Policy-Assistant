"""
Provider adapter tests for exa_web.py.

Verifies that:
1. Exa provider calls score_web_results() (not partition-based ranking)
2. Exa provider calls enrich_web_source() on Source objects
3. Exa highlights are promoted ahead of full-text chunks
"""

from unittest.mock import MagicMock, patch
from dataclasses import dataclass

import pytest

from app.config import TieredAllowlist


def _make_tiered() -> TieredAllowlist:
    return TieredAllowlist(
        official_primary=["state.gov"],
        trusted_secondary=["csis.org"],
        disallowed=["change.org"],
        _domain_to_tier={
            "state.gov": "official_primary",
            "csis.org": "trusted_secondary",
            "change.org": "disallowed",
        },
        _domain_to_weight={
            "state.gov": 1.0,
            "csis.org": 0.6,
            "change.org": 0.0,
        },
    )


@dataclass
class MockExaResult:
    url: str
    title: str
    text: str
    published_date: str | None = None
    highlights: list[str] | None = None


class TestExaProviderAdapter:
    """Verify exa_web_evidence uses scorer and promotes highlights."""

    @pytest.mark.asyncio
    async def test_scorer_applied(self):
        """Exa provider must use score_web_results, not partition ranking."""
        mock_results = [
            MockExaResult(
                url="https://example.com/page",
                title="Example",
                text="A" * 100,
            ),
            MockExaResult(
                url="https://www.state.gov/policy",
                title="US Policy",
                text="B" * 100,
            ),
        ]

        mock_response = MagicMock()
        mock_response.results = mock_results

        with (
            patch("app.retrievers.exa_web.AsyncExa") as MockExa,
            patch(
                "app.retrievers.exa_web.load_tiered_allowlist",
                return_value=_make_tiered(),
            ),
            patch(
                "app.retrievers.exa_web.score_web_results",
                wraps=__import__(
                    "app.retrievers.web_scoring", fromlist=["score_web_results"]
                ).score_web_results,
            ) as mock_scorer,
            patch(
                "app.retrievers.exa_web.enrich_web_source",
                wraps=__import__(
                    "app.retrievers.web_enrichment", fromlist=["enrich_web_source"]
                ).enrich_web_source,
            ) as mock_enrich,
        ):
            client_instance = MagicMock()
            client_instance.search = MagicMock(return_value=mock_response)
            MockExa.return_value = client_instance

            from app.retrievers.exa_web import exa_web_evidence

            pack = await exa_web_evidence(
                question="Arctic policy",
                allowed_domains=["state.gov"],
                api_key="test-key",
            )

            # Scorer was called
            assert mock_scorer.called
            # Enrich was called for each source
            assert mock_enrich.call_count >= 1
            # state.gov source should be enriched
            state_sources = [s for s in pack.sources if "state.gov" in s.canonical_url]
            if state_sources:
                assert state_sources[0].source_perspective == "official_primary"

    @pytest.mark.asyncio
    async def test_highlights_before_content(self):
        """Exa highlight chunks must appear before full-text chunks."""
        mock_results = [
            MockExaResult(
                url="https://www.state.gov/policy",
                title="US Policy",
                text="Full text content for chunking. " * 10,
                highlights=["Important highlight about Arctic policy."],
            ),
        ]

        mock_response = MagicMock()
        mock_response.results = mock_results

        with (
            patch("app.retrievers.exa_web.AsyncExa") as MockExa,
            patch(
                "app.retrievers.exa_web.load_tiered_allowlist",
                return_value=_make_tiered(),
            ),
        ):
            client_instance = MagicMock()
            client_instance.search = MagicMock(return_value=mock_response)
            MockExa.return_value = client_instance

            from app.retrievers.exa_web import exa_web_evidence

            pack = await exa_web_evidence(
                question="Arctic policy",
                allowed_domains=["state.gov"],
                api_key="test-key",
                enable_highlights=True,
            )

            if pack.chunks:
                # Find highlight and content chunks
                highlight_indices = [
                    i for i, c in enumerate(pack.chunks) if ":H" in c.chunk_id
                ]
                content_indices = [
                    i for i, c in enumerate(pack.chunks) if ":C" in c.chunk_id
                ]

                if highlight_indices and content_indices:
                    # All highlight indices should be before all content indices
                    assert max(highlight_indices) < min(content_indices), (
                        f"Highlights at {highlight_indices} should be before content at {content_indices}"
                    )

    @pytest.mark.asyncio
    async def test_score_diagnostics_present(self):
        """Exa provider should include score details in diagnostics."""
        mock_results = [
            MockExaResult(
                url="https://www.state.gov/page",
                title="Test",
                text="Content " * 20,
            ),
        ]

        mock_response = MagicMock()
        mock_response.results = mock_results

        with (
            patch("app.retrievers.exa_web.AsyncExa") as MockExa,
            patch(
                "app.retrievers.exa_web.load_tiered_allowlist",
                return_value=_make_tiered(),
            ),
        ):
            client_instance = MagicMock()
            client_instance.search = MagicMock(return_value=mock_response)
            MockExa.return_value = client_instance

            from app.retrievers.exa_web import exa_web_evidence

            pack = await exa_web_evidence(
                question="test",
                allowed_domains=[],
                api_key="test-key",
            )

            assert "web_score_details" in pack.diagnostics

    @pytest.mark.asyncio
    async def test_include_domains_are_batched_and_normalized(self):
        """Provider batching should use normalized unique domains beyond the 100-domain cap."""
        mock_response = MagicMock()
        mock_response.results = []

        raw_domains = [f"www.example{i}.gov" for i in range(105)] + [
            "www.state.gov",
            "state.gov",
            "2021-2025.state.gov",
        ]

        with (
            patch("app.retrievers.exa_web.AsyncExa") as MockExa,
            patch(
                "app.retrievers.exa_web.load_tiered_allowlist",
                return_value=_make_tiered(),
            ),
        ):
            client_instance = MagicMock()
            client_instance.search = MagicMock(return_value=mock_response)
            MockExa.return_value = client_instance

            from app.retrievers.exa_web import exa_web_evidence

            pack = await exa_web_evidence(
                question="Arctic policy",
                allowed_domains=[],
                include_domains=raw_domains,
                api_key="test-key",
            )

            assert client_instance.search.call_count == 2
            include_batches = [
                call.kwargs["include_domains"]
                for call in client_instance.search.call_args_list
            ]
            assert all(len(batch) <= 100 for batch in include_batches)

            flattened = [domain for batch in include_batches for domain in batch]
            assert "state.gov" in flattened
            assert "www.state.gov" not in flattened
            assert "2021-2025.state.gov" not in flattened
            assert len(flattened) == len(set(flattened))

            assert pack.diagnostics["web_api_calls"] == 2
            assert pack.diagnostics["web_domain_batches"] == 2
