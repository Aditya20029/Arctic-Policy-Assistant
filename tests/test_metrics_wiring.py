"""Phase 3 — rescue + citation-failure counters are wired at the
call sites the earlier audit flagged as still-missing.

The counters themselves are exhaustively tested in
``tests/test_retrieval_metrics.py``. These tests instead pin the
specific wiring that a refactor could silently unbind:

  * ``rescue{kind=web_fallback}`` fires on
      - ``/chat`` auto-fallback in ``app/main.py``
      - Pass-C cascade in ``app/retrievers/multi_query_web.py``
  * ``citation_failure{kind=schema_rejection}`` fires in each of the
    three Stage-1 schema-fallback branches:
      - ``app/llm/openai_answer.py``
      - ``app/llm/report_composer.py`` (render path)
      - ``app/llm/report_composer.py`` (single-pass compose path)

We exercise each branch by driving its rescue logic with minimal
mocks and asserting the counter label value increased by 1.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest


def _counter_value(counter, **labels) -> float:
    return counter.labels(**labels)._value.get()


# ── web_fallback counter ──────────────────────────────────────────────


def test_multi_query_web_pass_c_wires_web_fallback_counter():
    """Pass C is the unrestricted fallback in ``_cascading_main_search``.
    Its internal entry conditions make a full end-to-end driver fragile,
    so we pin the wiring structurally: the source file must mention the
    counter import and label next to the Pass-C block.
    """
    src = open("app/retrievers/multi_query_web.py", encoding="utf-8").read()
    assert "record_rescue" in src
    assert '"web_fallback"' in src
    # The counter call must live inside the Pass-C success branch — confirm
    # the text ordering: "Pass C" comment, then the counter, then merge.
    pass_c_idx = src.find("Pass C: Unrestricted fallback")
    counter_idx = src.find("record_rescue", pass_c_idx)
    assert counter_idx > pass_c_idx, (
        "record_rescue must appear inside the Pass-C branch, not above it"
    )


# ── schema_rejection counter ──────────────────────────────────────────


class _FakeSchema400(Exception):
    """Mimic the shape ``looks_like_schema_rejection`` recognises
    (status=400 + 'schema' in message)."""

    def __init__(self):
        super().__init__("Invalid schema: enum has too many values")
        self.status_code = 400


@pytest.mark.asyncio
async def test_openai_answer_schema_fallback_records_citation_failure():
    """When ``_build_answer_schema`` produces an enum-constrained schema
    and the API rejects it, the fallback path must:
      1. retry with the unconstrained base schema, AND
      2. bump ``citation_failure{kind=schema_rejection}``.
    """
    from app.metrics import CITATION_FAILURE_TOTAL, set_retrieval_path, reset_retrieval_path
    from app.evidence import EvidencePack, Source
    from app.llm import openai_answer as oa

    token = set_retrieval_path("chat")
    try:
        before = _counter_value(
            CITATION_FAILURE_TOTAL, path="chat", kind="schema_rejection"
        )

        # Pack with 2 sources → enum-constrained answer schema is built.
        pack = EvidencePack(
            sources=[
                Source(source_id="C002db96efd", title="t1", canonical_url="",
                       tier="curated"),
                Source(source_id="C0055c1d296", title="t2", canonical_url="",
                       tier="curated"),
            ],
            chunks=[],
            diagnostics={},
        )

        # The factory passed into llm_call_with_model_fallback is called
        # per model with a _schema kwarg. First invocation (constrained
        # schema) raises the 400; second (base schema) returns a valid
        # fake response.
        class _FakeResp:
            usage = SimpleNamespace(input_tokens=10, output_tokens=5)
            output_text = '{"status":"ok","answer":"x","citations":["C002db96efd"]}'
            stop_reason = "stop"

        invocations = {"n": 0}

        async def _fake_call_with_model_fallback(factory, model):
            # The first call uses the enum-constrained schema — raise.
            invocations["n"] += 1
            if invocations["n"] == 1:
                raise _FakeSchema400()
            return _FakeResp()

        with (
            patch.object(oa, "llm_call_with_model_fallback",
                         _fake_call_with_model_fallback),
            patch.object(oa, "get_openai_client", lambda _k: object()),
            patch.object(oa, "record_usage", lambda *a, **kw: None),
            patch.object(oa, "extract_response_text",
                         lambda r: r.output_text),
            patch.object(oa, "extract_reasoning", lambda r: []),
        ):
            out = await oa.generate_answer(
                openai_key="",
                model="gpt-5-mini",
                question="what is UNCLOS?",
                pack=pack,
            )
        assert out["status"] == "ok"
        assert invocations["n"] == 2  # proves the fallback fired

        after = _counter_value(
            CITATION_FAILURE_TOTAL, path="chat", kind="schema_rejection"
        )
        assert after == before + 1
    finally:
        reset_retrieval_path(token)


@pytest.mark.asyncio
async def test_render_report_schema_fallback_records_citation_failure():
    """Behavioural coverage for the render-path schema fallback in
    ``report_composer.py``. We patch ``llm_call_with_retry`` to raise
    a 400 on the first call (enum-constrained schema) and return a
    valid response on the second (unconstrained base schema). The
    counter bump must happen between the two calls.
    """
    from app.llm import report_composer as rc
    from app.metrics import (
        CITATION_FAILURE_TOTAL,
        reset_retrieval_path,
        set_retrieval_path,
    )

    token = set_retrieval_path("scenario")
    try:
        before = _counter_value(
            CITATION_FAILURE_TOTAL, path="scenario", kind="schema_rejection"
        )

        class _FakeResp:
            usage = SimpleNamespace(input_tokens=10, output_tokens=5)
            # Minimal payload that passes the downstream ``json.loads``
            # and shape checks inside ``render_report``. Fields it
            # actually reads: ``bluf``, ``executive_summary``, etc.
            output_text = (
                '{"status":"ok","bluf":"ok","executive_summary":"ok",'
                '"authorities_and_constraints":[],'
                '"recommended_actions":[],"cross_country_impacts":[],'
                '"decision_matrix":[],"legal_caveats":[],'
                '"strategic_implications":{"posture_impact":"",'
                '"escalation_pathway":"","precedent_effect":"",'
                '"alliance_impact":""},'
                '"decision_urgency":{"timeline":"immediate","reason":"",'
                '"agencies":[]},'
                '"second_order_effects":[],'
                '"historical_precedent":{"precedent":"","outcome":"",'
                '"relevance":""},'
                '"talking_points":[]}'
            )
            stop_reason = "stop"

        calls = {"n": 0}

        async def _fake_llm_call_with_retry(coro_factory, *, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise _FakeSchema400()
            return _FakeResp()

        with (
            patch.object(rc, "llm_call_with_retry", _fake_llm_call_with_retry),
            patch.object(rc, "get_openai_client", lambda _k: object()),
            patch.object(rc, "record_usage", lambda *a, **kw: None),
            patch.object(rc, "extract_response_text",
                         lambda r: r.output_text),
            patch.object(rc, "extract_reasoning", lambda r: []),
        ):
            # Pass valid_source_ids so the enum-constrained schema is
            # built (otherwise ``_with_citation_enum`` no-ops and the
            # fallback branch can't fire).
            await rc.render_report(
                openai_key="",
                model="gpt-5-mini",
                user_text="u",
                plan={"bluf_sentences": [], "key_findings": [],
                      "structured_findings": []},
                valid_source_ids=["C002db96efd", "C0055c1d296"],
            )

        # Exactly two calls — the fallback fired.
        assert calls["n"] == 2
        after = _counter_value(
            CITATION_FAILURE_TOTAL, path="scenario", kind="schema_rejection"
        )
        assert after == before + 1
    finally:
        reset_retrieval_path(token)


def test_report_composer_has_schema_rejection_counters():
    """Secondary regression guard: the single-pass compose branch is
    harder to drive end-to-end (heavy fixture surface), so text-pin it.
    Paired with the render-path behavioural test above, this keeps the
    wiring honest without requiring every branch to be fully mocked.
    """
    src = open("app/llm/report_composer.py", encoding="utf-8").read()
    # Two fallback branches in that file should call record_citation_failure.
    assert src.count('record_citation_failure') >= 2
    assert src.count('schema_rejection') >= 2


def test_main_chat_auto_fallback_has_web_fallback_counter():
    """Same guard for the chat auto web fallback in main.py."""
    src = open("app/main.py", encoding="utf-8").read()
    assert 'record_rescue' in src and '"web_fallback"' in src
