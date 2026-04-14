"""Regression tests for evidence-first synthesis budget handling."""

import asyncio

import pytest

from app.evidence import Chunk, EvidenceAssertion, EvidencePack, Source


def _make_source(source_id: str, sub_tier: str) -> Source:
    return Source(
        source_id=source_id,
        title=f"Source {source_id}",
        canonical_url=f"https://example.com/{source_id}",
        tier="curated",
        authority_sub_tier=sub_tier,
    )


def _make_chunk(source_id: str, chunk_id: str, text: str) -> Chunk:
    return Chunk(
        source_id=source_id,
        chunk_id=chunk_id,
        text=text,
        location={"type": "html"},
    )


@pytest.mark.asyncio
async def test_synthesis_returns_partial_bundle_on_budget_timeout(monkeypatch):
    import app.llm.evidence_synthesis as es

    pack = EvidencePack(
        sources=[
            _make_source("SFAST", "1A"),
            _make_source("SSLOW", "1A"),
        ],
        chunks=[
            _make_chunk("SFAST", "fast-1", "Fast cluster evidence text."),
            _make_chunk("SFAST", "fast-2", "Fast cluster evidence text two."),
            _make_chunk("SSLOW", "slow-1", "Slow cluster evidence text."),
            _make_chunk("SSLOW", "slow-2", "Slow cluster evidence text two."),
        ],
        diagnostics={},
    )

    monkeypatch.setattr(es, "get_openai_client", lambda _: object())

    async def fake_cluster_topics(
        client, model, chunks, scenario_summary, actions, timeout_s=45.0
    ):
        return (
            {
                "fast-1": "fast_topic",
                "fast-2": "fast_topic",
                "slow-1": "slow_topic",
                "slow-2": "slow_topic",
            },
            {"fast-1": 0.9, "fast-2": 0.9, "slow-1": 0.9, "slow-2": 0.9},
            [],
        )

    async def fake_extract_cluster_assertions(
        client,
        model,
        cluster_chunks,
        topic,
        assertion_id_start,
        timeout_s=30.0,
        cluster_chunk_cap=None,
    ):
        if topic == "slow_topic":
            await asyncio.sleep(1.0)
        else:
            await asyncio.sleep(0.05)
        return [
            EvidenceAssertion(
                assertion_id=f"ea_{assertion_id_start}",
                assertion_text=f"{topic} assertion text",
                assertion_mode="near_paraphrase",
                evidence_spans=[
                    {
                        "chunk_id": cluster_chunks[0]["chunk_id"],
                        "source_id": cluster_chunks[0]["source_id"],
                        "text": f"{topic} assertion text",
                        "authority_sub_tier": cluster_chunks[0]["authority_sub_tier"],
                    }
                ],
                best_authority_sub_tier=cluster_chunks[0]["authority_sub_tier"],
                authority_mix={cluster_chunks[0]["authority_sub_tier"]: 1},
                support_type="direct",
                confidence=0.8,
                raw_confidence=0.8,
                topic_cluster=topic,
                reasoning_note="test",
            )
        ]

    monkeypatch.setattr(es, "_cluster_topics", fake_cluster_topics)
    monkeypatch.setattr(
        es, "_extract_cluster_assertions", fake_extract_cluster_assertions
    )

    bundle = await es.synthesize_evidence_bundle(
        "test-key",
        pack,
        "Scenario summary",
        [],
        time_budget_s=1.0,
    )

    assert len(bundle.assertions) == 1
    assert bundle.assertions[0].topic_cluster == "fast_topic"
    assert bundle.diagnostics["partial_extraction"] is True
    assert bundle.diagnostics["cancelled_clusters"] == 1


@pytest.mark.asyncio
async def test_synthesis_caps_total_chunks_even_when_tier1_exceeds_budget(monkeypatch):
    import app.llm.evidence_synthesis as es

    sources = []
    chunks = []
    for i in range(50):
        sid = f"S{i:02d}"
        sources.append(_make_source(sid, "1A"))
        chunks.append(_make_chunk(sid, f"{sid}-chunk", f"Primary text {i}"))

    pack = EvidencePack(sources=sources, chunks=chunks, diagnostics={})
    monkeypatch.setattr(es, "get_openai_client", lambda _: object())

    seen_chunk_count = {"value": None}

    async def fake_cluster_topics(
        client, model, chunks, scenario_summary, actions, timeout_s=45.0
    ):
        seen_chunk_count["value"] = len(chunks)
        return ({c["chunk_id"]: "all_evidence" for c in chunks}, {}, [])

    async def fake_extract_cluster_assertions(
        client,
        model,
        cluster_chunks,
        topic,
        assertion_id_start,
        timeout_s=30.0,
        cluster_chunk_cap=None,
    ):
        return []

    monkeypatch.setattr(es, "_cluster_topics", fake_cluster_topics)
    monkeypatch.setattr(
        es, "_extract_cluster_assertions", fake_extract_cluster_assertions
    )

    bundle = await es.synthesize_evidence_bundle(
        "test-key",
        pack,
        "Scenario summary",
        [],
        time_budget_s=40.0,
    )

    assert seen_chunk_count["value"] == 40  # All 40 synthesis-capped chunks go to clustering (_MAX_CLUSTER_INPUT=50)
    assert bundle.diagnostics["total_chunks"] == 40  # Full chunk set still tracked
    assert bundle.diagnostics["extraction_cluster_cap"] == 5
    assert bundle.diagnostics["cluster_chunk_cap"] == 8
