"""Tests for app.llm.chat_provenance — chat-mode evidence provenance chain."""

from unittest.mock import AsyncMock, patch

import pytest

from app.evidence import EvidencePack, Source, Chunk, ClaimGrounding
from app.llm.chat_provenance import (
    chat_answer_to_report,
    _filter_pack_to_cited,
    _build_grounding_summary,
    _has_any_supported,
    run_chat_provenance,
)


# ── Helpers ────────────────────────────────────────────────────────────


def _src(sid: str, **kwargs) -> Source:
    defaults = {
        "source_id": sid,
        "title": f"Source {sid}",
        "canonical_url": f"https://example.com/{sid}",
        "tier": "curated",
    }
    defaults.update(kwargs)
    return Source(**defaults)


def _chunk(sid: str, cid: str, text: str = "Sample text.") -> Chunk:
    return Chunk(source_id=sid, chunk_id=cid, text=text, location={"type": "html"})


def _pack(sources: list[Source], chunks: list[Chunk]) -> EvidencePack:
    return EvidencePack(sources=sources, chunks=chunks, diagnostics={})


def _grounding(
    idx: int, source_id: str, chunk_id: str, support_type: str = "SUPPORTS"
) -> ClaimGrounding:
    return ClaimGrounding(
        claim_id=f"claim_{idx}",
        claim_text=f"Claim number {idx}.",
        source_id=source_id,
        chunk_id=chunk_id,
        span_text="relevant span",
        support_type=support_type,
        confidence=0.8,
        report_section="bluf",
        report_index=idx,
    )


# ═══════════════════════════════════════════════════════════════════════
# TestChatAnswerToReport
# ═══════════════════════════════════════════════════════════════════════


class TestChatAnswerToReport:
    """Tests for the thin adapter that wraps /chat answers for claim extraction."""

    def test_wraps_answer_as_bluf(self):
        report = chat_answer_to_report("Russia claims the Northern Sea Route.")
        assert report["bluf"] == "Russia claims the Northern Sea Route."
        assert report["key_findings"] == []
        assert report["recommended_actions"] == []
        assert report["authorities_and_constraints"] == []

    def test_empty_answer(self):
        report = chat_answer_to_report("")
        assert report["bluf"] == ""

    def test_multi_sentence_answer(self):
        text = (
            "Russia has expanded its icebreaker fleet significantly. "
            "This includes the Arktika-class nuclear vessels. "
            "Norway has responded with increased patrols."
        )
        report = chat_answer_to_report(text)
        assert report["bluf"] == text
        # _extract_claims should find 3 sentences from bluf
        from app.llm.claim_audit import _extract_claims

        claims = _extract_claims(report)
        assert len(claims) == 3

    def test_claims_capped_at_max(self):
        """Long answers produce many claims; verify _extract_claims handles them."""
        sentences = [
            f"This is sentence number {i} with enough length to be a claim."
            for i in range(20)
        ]
        text = " ".join(sentences)
        report = chat_answer_to_report(text)
        from app.llm.claim_audit import _extract_claims

        claims = _extract_claims(report)
        # _extract_claims caps at 15 internally
        assert len(claims) <= 15


# ═══════════════════════════════════════════════════════════════════════
# TestFilterPackToCited
# ═══════════════════════════════════════════════════════════════════════


class TestFilterPackToCited:
    """Tests for _filter_pack_to_cited()."""

    def test_filters_to_cited_only(self):
        s1, s2, s3 = _src("C1"), _src("C2"), _src("C3")
        c1 = _chunk("C1", "C1:0")
        c2 = _chunk("C2", "C2:0")
        c3 = _chunk("C3", "C3:0")
        pack = _pack([s1, s2, s3], [c1, c2, c3])

        filtered = _filter_pack_to_cited(pack, ["C1", "C3"])

        assert len(filtered.chunks) == 2
        assert {c.source_id for c in filtered.chunks} == {"C1", "C3"}
        assert len(filtered.sources) == 2
        assert {s.source_id for s in filtered.sources} == {"C1", "C3"}

    def test_empty_citations(self):
        s1 = _src("C1")
        c1 = _chunk("C1", "C1:0")
        pack = _pack([s1], [c1])

        filtered = _filter_pack_to_cited(pack, [])

        assert filtered.chunks == []
        assert filtered.sources == []

    def test_preserves_diagnostics(self):
        diag = {"query_type": "legal_provision", "instrument_detected": "UNCLOS"}
        pack = EvidencePack(sources=[], chunks=[], diagnostics=diag)

        filtered = _filter_pack_to_cited(pack, [])

        assert filtered.diagnostics == diag


# ═══════════════════════════════════════════════════════════════════════
# TestGroundingSummary
# ═══════════════════════════════════════════════════════════════════════


class TestGroundingSummary:
    """Tests for _build_grounding_summary and _has_any_supported."""

    def test_counts_support_types(self):
        groundings = [
            _grounding(0, "C1", "C1:0", "SUPPORTS"),
            _grounding(1, "C2", "C2:0", "PARTIALLY_SUPPORTS"),
            _grounding(2, "C3", "C3:0", "UNRELATED"),
            _grounding(3, "C4", "C4:0", "SKIPPED"),
        ]
        summary = _build_grounding_summary(groundings)
        assert summary == {"supported": 1, "partial": 1, "unsupported": 1, "skipped": 1}

    def test_has_any_supported_true(self):
        groundings = [
            _grounding(0, "C1", "C1:0", "UNRELATED"),
            _grounding(1, "C2", "C2:0", "SUPPORTS"),
        ]
        assert _has_any_supported(groundings) is True

    def test_has_any_supported_false(self):
        groundings = [
            _grounding(0, "C1", "C1:0", "UNRELATED"),
            _grounding(1, "C2", "C2:0", "SKIPPED"),
        ]
        assert _has_any_supported(groundings) is False

    def test_empty_groundings(self):
        assert _has_any_supported([]) is False
        summary = _build_grounding_summary([])
        assert summary == {"supported": 0, "partial": 0, "unsupported": 0, "skipped": 0}


# ═══════════════════════════════════════════════════════════════════════
# TestRunChatProvenance
# ═══════════════════════════════════════════════════════════════════════


class TestRunChatProvenance:
    """Tests for run_chat_provenance() — the main orchestrator."""

    @pytest.mark.asyncio
    async def test_empty_answer_returns_completed_empty(self):
        pack = _pack([], [])
        result = await run_chat_provenance("key", "", [], pack)
        assert result["status"] == "completed_empty"
        assert result["claim_groundings"] == []
        assert result["grounding_summary"]["supported"] == 0

    @pytest.mark.asyncio
    async def test_short_answer_no_claims(self):
        """Very short answer → no claims extracted."""
        pack = _pack([_src("C1")], [_chunk("C1", "C1:0")])
        result = await run_chat_provenance("key", "Yes.", [], pack)
        assert result["status"] == "completed_empty"

    @pytest.mark.asyncio
    async def test_grounds_against_cited_subset_first(self):
        """Grounding should use cited evidence, not full pack."""
        s1, s2 = _src("C1"), _src("C2")
        c1 = _chunk("C1", "C1:0", "Russia operates icebreakers in the Arctic.")
        c2 = _chunk("C2", "C2:0", "Norway patrols the Barents Sea regularly.")
        pack = _pack([s1, s2], [c1, c2])

        supported_grounding = [_grounding(0, "C1", "C1:0", "SUPPORTS")]

        with patch(
            "app.llm.chat_provenance.ground_claims", new_callable=AsyncMock
        ) as mock_gc:
            mock_gc.return_value = supported_grounding
            result = await run_chat_provenance(
                "key",
                "Russia operates many icebreakers in Arctic waters.",
                ["C1"],  # Only C1 cited
                pack,
            )

            # Should have been called with filtered pack (C1 only)
            call_pack = mock_gc.call_args[0][2]
            assert len(call_pack.chunks) == 1
            assert call_pack.chunks[0].source_id == "C1"

        assert result["status"] == "completed"
        assert len(result["claim_groundings"]) == 1

    @pytest.mark.asyncio
    async def test_fallback_to_full_pack_when_cited_yields_nothing(self):
        """Falls back to full pack if cited subset yields zero supported."""
        s1, s2 = _src("C1"), _src("C2")
        c1 = _chunk("C1", "C1:0", "Unrelated content.")
        c2 = _chunk("C2", "C2:0", "Russia Arctic icebreaker fleet details.")
        pack = _pack([s1, s2], [c1, c2])

        unsupported = [_grounding(0, "C1", "C1:0", "UNRELATED")]
        supported = [_grounding(0, "C2", "C2:0", "SUPPORTS")]

        call_count = 0

        async def mock_ground(key, report, p, model="gpt-5-nano"):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return unsupported  # First call (cited subset) → no support
            return supported  # Second call (full pack) → supported

        with patch("app.llm.chat_provenance.ground_claims", side_effect=mock_ground):
            result = await run_chat_provenance(
                "key",
                "Russia operates many icebreakers in Arctic waters.",
                ["C1"],
                pack,
            )

        assert call_count == 2  # Called twice: cited then fallback
        assert result["status"] == "completed"
        assert result["grounding_summary"]["supported"] == 1

    @pytest.mark.asyncio
    async def test_no_fallback_when_cited_has_support(self):
        """No fallback if cited subset has supported groundings."""
        s1, s2 = _src("C1"), _src("C2")
        c1 = _chunk("C1", "C1:0", "Russia icebreakers details.")
        c2 = _chunk("C2", "C2:0", "More details here.")
        pack = _pack([s1, s2], [c1, c2])

        supported = [_grounding(0, "C1", "C1:0", "SUPPORTS")]

        with patch(
            "app.llm.chat_provenance.ground_claims", new_callable=AsyncMock
        ) as mock_gc:
            mock_gc.return_value = supported
            result = await run_chat_provenance(
                "key",
                "Russia operates many icebreakers in Arctic waters.",
                ["C1"],
                pack,
            )
            assert mock_gc.call_count == 1  # Only called once (cited subset)

        assert result["status"] == "completed"

    @pytest.mark.asyncio
    async def test_grounding_restricted_to_cited_sources(self):
        """If answer cites only C1, grounding should NOT anchor to uncited C2
        even if C2 has stronger evidence — unless fallback triggers."""
        s1, s2 = _src("C1"), _src("C2")
        c1 = _chunk("C1", "C1:0", "Brief mention of Arctic policy.")
        c2 = _chunk(
            "C2",
            "C2:0",
            "Comprehensive analysis of Russian icebreaker fleet operations.",
        )
        pack = _pack([s1, s2], [c1, c2])

        # Cited subset finds partial support
        partial_grounding = [_grounding(0, "C1", "C1:0", "PARTIALLY_SUPPORTS")]

        with patch(
            "app.llm.chat_provenance.ground_claims", new_callable=AsyncMock
        ) as mock_gc:
            mock_gc.return_value = partial_grounding
            result = await run_chat_provenance(
                "key",
                "Russia operates many icebreakers in Arctic waters.",
                ["C1"],  # Only C1 cited
                pack,
            )
            # Should NOT fall back because PARTIALLY_SUPPORTS counts
            assert mock_gc.call_count == 1
            # The grounding should be to C1, not C2
            assert result["claim_groundings"][0]["source_id"] == "C1"

    @pytest.mark.asyncio
    async def test_includes_deterministic_validators(self):
        """Result includes numerical_issues and temporal_issues."""
        pack = _pack([_src("C1")], [_chunk("C1", "C1:0", "There are 40 icebreakers.")])

        with patch(
            "app.llm.chat_provenance.ground_claims", new_callable=AsyncMock
        ) as mock_gc:
            mock_gc.return_value = [_grounding(0, "C1", "C1:0")]
            result = await run_chat_provenance(
                "key",
                "Russia operates 40 icebreakers in the Arctic region today.",
                ["C1"],
                pack,
            )

        assert "numerical_issues" in result
        assert "temporal_issues" in result
        assert isinstance(result["numerical_issues"], list)
        assert isinstance(result["temporal_issues"], list)


# ═══════════════════════════════════════════════════════════════════════
# TestProvenanceStatus
# ═══════════════════════════════════════════════════════════════════════


class TestProvenanceStatus:
    """Tests for provenance status values."""

    @pytest.mark.asyncio
    async def test_completed_on_success(self):
        pack = _pack([_src("C1")], [_chunk("C1", "C1:0", "Russia icebreakers.")])

        with patch(
            "app.llm.chat_provenance.ground_claims", new_callable=AsyncMock
        ) as mock_gc:
            mock_gc.return_value = [_grounding(0, "C1", "C1:0")]
            result = await run_chat_provenance(
                "key",
                "Russia operates icebreakers in the Arctic ocean area.",
                ["C1"],
                pack,
            )
        assert result["status"] == "completed"

    @pytest.mark.asyncio
    async def test_completed_empty_on_no_claims(self):
        pack = _pack([], [])
        result = await run_chat_provenance("key", "Ok.", [], pack)
        assert result["status"] == "completed_empty"

    @pytest.mark.asyncio
    async def test_status_is_string_not_bool(self):
        pack = _pack([], [])
        result = await run_chat_provenance("key", "", [], pack)
        assert isinstance(result["status"], str)


# ═══════════════════════════════════════════════════════════════════════
# TestRenderCitationDetailsProvenance
# ═══════════════════════════════════════════════════════════════════════


class TestRenderCitationDetailsProvenance:
    """Tests for extended render_citation_details() with provenance fields."""

    def test_includes_provenance_fields(self):
        from app.main import render_citation_details

        s = _src(
            "C1",
            source_perspective="official_primary",
            authority_sub_tier="1B",
            evidence_class="primary",
            policy_expression_type="legal_instrument",
            publisher_entity="UN",
            publisher_type="io",
            effective_date="1994-11-16",
            nation_position_strength="direct",
        )
        pack = _pack([s], [])

        details = render_citation_details(pack, ["C1"])

        assert len(details) == 1
        d = details[0]
        assert d["source_id"] == "C1"
        assert d["source_perspective"] == "official_primary"
        assert d["authority_tier"] == 1
        assert d["evidence_class"] == "primary"
        assert d["policy_expression_type"] == "legal_instrument"
        assert d["publisher_entity"] == "UN"
        assert d["publisher_type"] == "io"
        assert d["effective_date"] == "1994-11-16"
        assert d["nation_position_strength"] == "direct"

    def test_strips_none_fields(self):
        from app.main import render_citation_details

        s = _src("C1")
        # Default Source has None for all provenance fields
        pack = _pack([s], [])

        details = render_citation_details(pack, ["C1"])

        d = details[0]
        assert "evidence_class" not in d
        assert "policy_expression_type" not in d
        assert "publisher_entity" not in d
        # Original fields still present
        assert d["source_id"] == "C1"
        assert d["title"] == "Source C1"
        assert d["tier"] == "curated"

    def test_backward_compatible(self):
        """Sources without new fields return the original 4 fields."""
        from app.main import render_citation_details

        s = _src("C1")
        pack = _pack([s], [])

        details = render_citation_details(pack, ["C1"])

        d = details[0]
        # Only the original 4 fields present
        expected_keys = {"source_id", "title", "url", "tier"}
        assert set(d.keys()) == expected_keys
