"""Phase 3 — retrieval observability.

These exercise the low-cardinality metric layer added around
``curated_retrieve`` / ``web_evidence`` / ``rerank_chunks`` plus the
rollup/rescue/citation-failure counters. We don't hit real OpenAI/Exa
here — the point is that the metric calls are wired correctly and the
label set stays bounded.
"""

from types import SimpleNamespace

import pytest

from app.metrics import (
    CITATION_FAILURE_TOTAL,
    RETRIEVAL_CHUNKS_RETURNED,
    RETRIEVAL_EMPTY_TOTAL,
    RETRIEVAL_LATENCY,
    RETRIEVAL_RESCUE_TOTAL,
    RETRIEVAL_SOURCES_RETURNED,
    current_retrieval_path,
    observe_lane_async,
    observe_lane_sync,
    record_citation_failure,
    record_rescue,
    record_retrieval,
    reset_retrieval_path,
    set_retrieval_path,
)


# ── Label shape ───────────────────────────────────────────────────────


def test_retrieval_metrics_have_low_cardinality_labels():
    assert set(RETRIEVAL_LATENCY._labelnames) == {"path", "lane", "status"}
    assert set(RETRIEVAL_CHUNKS_RETURNED._labelnames) == {"path", "lane"}
    assert set(RETRIEVAL_SOURCES_RETURNED._labelnames) == {"path", "lane"}
    assert set(RETRIEVAL_EMPTY_TOTAL._labelnames) == {"path", "lane"}
    assert set(RETRIEVAL_RESCUE_TOTAL._labelnames) == {"path", "kind"}
    assert set(CITATION_FAILURE_TOTAL._labelnames) == {"path", "kind"}


# ── set_retrieval_path context tag ────────────────────────────────────


def test_retrieval_path_contextvar_roundtrip():
    token = set_retrieval_path("chat")
    try:
        assert current_retrieval_path() == "chat"
    finally:
        reset_retrieval_path(token)
    # Back to default.
    assert current_retrieval_path() == "unknown"


def test_retrieval_path_coalesces_bogus_to_unknown():
    token = set_retrieval_path("nonsense")
    try:
        assert current_retrieval_path() == "unknown"
    finally:
        reset_retrieval_path(token)


# ── record_retrieval ─────────────────────────────────────────────────


class _FakePack:
    def __init__(self, chunk_source_ids):
        # Minimal shape: each chunk has a ``source_id`` attribute.
        self.chunks = [SimpleNamespace(source_id=sid) for sid in chunk_source_ids]
        self.sources = []


def test_record_retrieval_increments_chunks_and_sources():
    pack = _FakePack(["C_a", "C_a", "C_b", "C_c"])  # 4 chunks, 3 unique sources
    before = RETRIEVAL_CHUNKS_RETURNED.labels(path="chat", lane="curated")._sum.get()
    src_before = RETRIEVAL_SOURCES_RETURNED.labels(
        path="chat", lane="curated"
    )._sum.get()

    record_retrieval("curated", 0.12, pack=pack, path="chat", status="ok")

    assert (
        RETRIEVAL_CHUNKS_RETURNED.labels(path="chat", lane="curated")._sum.get()
        == before + 4
    )
    assert (
        RETRIEVAL_SOURCES_RETURNED.labels(path="chat", lane="curated")._sum.get()
        == src_before + 3
    )


def test_record_retrieval_empty_pack_increments_empty_counter():
    before = RETRIEVAL_EMPTY_TOTAL.labels(path="chat", lane="web")._value.get()
    record_retrieval("web", 0.8, pack=_FakePack([]), path="chat", status="degraded")
    after = RETRIEVAL_EMPTY_TOTAL.labels(path="chat", lane="web")._value.get()
    assert after == before + 1


def test_record_retrieval_coalesces_unknown_labels():
    """Bogus labels must collapse to known values so Prometheus cardinality
    can't explode via typos at a call site."""
    # Not raising is the main contract — and inspect that no stray label
    # series appeared for the bogus path name.
    record_retrieval("nonsense_lane", 0.1, path="nowhere", status="rainbow")
    # Sample values were actually recorded against 'unknown'/'total'/'error'.
    assert (
        RETRIEVAL_LATENCY.labels(
            path="unknown", lane="total", status="error"
        )._sum.get()
        > 0
    )


# ── record_rescue + record_citation_failure ──────────────────────────


def test_record_rescue_uses_path_from_contextvar():
    token = set_retrieval_path("scenario")
    try:
        before = RETRIEVAL_RESCUE_TOTAL.labels(
            path="scenario", kind="legal_anchor"
        )._value.get()
        record_rescue("legal_anchor")
        after = RETRIEVAL_RESCUE_TOTAL.labels(
            path="scenario", kind="legal_anchor"
        )._value.get()
        assert after == before + 1
    finally:
        reset_retrieval_path(token)


def test_record_citation_failure_for_each_kind():
    for kind in ("phantom", "schema_rejection", "parse_error"):
        before = CITATION_FAILURE_TOTAL.labels(path="chat", kind=kind)._value.get()
        record_citation_failure(kind, path="chat")
        after = CITATION_FAILURE_TOTAL.labels(path="chat", kind=kind)._value.get()
        assert after == before + 1


# ── Decorator wraps sync + async retrievers ──────────────────────────


def test_observe_lane_sync_records_on_success():
    @observe_lane_sync("curated")
    def fake_retrieve():
        return _FakePack(["C_x", "C_y"])

    token = set_retrieval_path("chat")
    try:
        before = RETRIEVAL_LATENCY.labels(
            path="chat", lane="curated", status="ok"
        )._sum.get()
        pack = fake_retrieve()
        assert len(pack.chunks) == 2
        assert (
            RETRIEVAL_LATENCY.labels(
                path="chat", lane="curated", status="ok"
            )._sum.get()
            > before
        )
    finally:
        reset_retrieval_path(token)


def _hist_count(hist_child) -> float:
    """Extract the ``_count`` sample from a prometheus_client histogram child.

    prometheus_client doesn't expose count as a public attribute, but it
    appears in ``collect()`` samples as ``<metric>_count``.
    """
    for metric in hist_child.collect():
        for sample in metric.samples:
            if sample.name.endswith("_count") and sample.labels == {
                k: v for k, v in sample.labels.items()
            }:
                return sample.value
    return 0.0


def _hist_child_count(hist, **label_values) -> float:
    """Return the ``<name>_count`` sample for a specific label combination.

    More reliable than ``_sum.get() > 0`` for short-lived work: a sub-
    microsecond raise legitimately observes ``0.0``, which moves count
    forward but leaves sum unchanged.
    """
    expected = {k: str(v) for k, v in label_values.items()}
    for metric in hist.collect():
        for sample in metric.samples:
            if sample.name.endswith("_count") and sample.labels == expected:
                return sample.value
    return 0.0


def test_observe_lane_sync_records_status_error_on_exception():
    @observe_lane_sync("curated")
    def explodes():
        raise RuntimeError("boom")

    labels = dict(path="chat", lane="curated", status="error")
    token = set_retrieval_path("chat")
    try:
        before = _hist_child_count(RETRIEVAL_LATENCY, **labels)
        with pytest.raises(RuntimeError):
            explodes()
        after = _hist_child_count(RETRIEVAL_LATENCY, **labels)
        # Count reliably moves forward on any ``.observe(x)``, including
        # the ``x = 0.0`` case a very fast raise can produce.
        assert after == before + 1
    finally:
        reset_retrieval_path(token)


@pytest.mark.asyncio
async def test_observe_lane_async_records_on_success():
    @observe_lane_async("rerank")
    async def fake_rerank():
        return _FakePack(["C_a"])

    token = set_retrieval_path("scenario")
    try:
        before = RETRIEVAL_LATENCY.labels(
            path="scenario", lane="rerank", status="ok"
        )._sum.get()
        pack = await fake_rerank()
        assert len(pack.chunks) == 1
        after = RETRIEVAL_LATENCY.labels(
            path="scenario", lane="rerank", status="ok"
        )._sum.get()
        assert after > before
    finally:
        reset_retrieval_path(token)


# ── Wiring check: the real retriever functions use the decorator ──


def test_curated_retrieve_is_observed():
    """Regression guard: ``curated_retrieve`` must keep the observe wrapper
    so production traffic actually populates the histograms."""
    from app.retrievers.curated_sqlite import curated_retrieve

    assert hasattr(curated_retrieve, "__wrapped__"), (
        "curated_retrieve should be wrapped by observe_lane_sync"
    )


def test_rerank_chunks_is_observed():
    from app.retrievers.reranker import rerank_chunks

    assert hasattr(rerank_chunks, "__wrapped__"), (
        "rerank_chunks should be wrapped by observe_lane_async"
    )
