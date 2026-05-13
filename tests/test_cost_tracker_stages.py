"""Phase 1 — cost caps + stage attribution.

These cover behavior that has to hold for production cost governance:
  1. ``record_usage`` attributes spend to a pipeline stage, and the
     by-stage rollup in ``CostTracker.summary()`` aggregates correctly.
  2. Non-canonical stage names get coalesced to ``unknown`` so Prometheus
     label cardinality stays bounded.
  3. ``REQUEST_COST_LIMIT_USD`` raises ``BudgetExceededError`` when the
     per-request accumulator crosses the configured cap.
  4. ``DAILY_COST_LIMIT_USD`` raises ``BudgetExceededError`` when the
     process-wide daily accumulator crosses the cap, and the cost is
     recorded before raising (so metrics match reality).
  5. Caps default to ``0.0`` (disabled) to preserve local dev behaviour.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.llm import cost_tracker as ct
from app.llm.client import record_usage
from app.llm.cost_tracker import (
    BudgetExceededError,
    CostTracker,
    Stage,
    _canonical_stage,
    reset_tracker,
)


def _usage(inp: int, out: int):
    """Build a minimal object matching the OpenAI Responses API shape."""
    return SimpleNamespace(usage=SimpleNamespace(input_tokens=inp, output_tokens=out))


# ── Stage canonicalization ────────────────────────────────────────────


def test_canonical_stage_passes_known_values():
    assert _canonical_stage("answer") == "answer"
    assert _canonical_stage(Stage.REPORT_PLAN) == "report_plan"


def test_canonical_stage_coalesces_unknown_to_bounded_label():
    assert _canonical_stage("") == "unknown"
    assert _canonical_stage(None) == "unknown"
    assert _canonical_stage("bogus_stage_name") == "unknown"


# ── Stage attribution in tracker ──────────────────────────────────────


def test_record_attributes_stage_in_summary():
    t = CostTracker()
    t.record("gpt-5-mini", 1000, 500, stage=Stage.ANSWER)
    t.record("gpt-5-nano", 800, 200, stage=Stage.VERIFY)
    t.record("gpt-5-mini", 500, 100, stage=Stage.ANSWER)

    summary = t.summary()
    by_stage = summary["by_stage"]

    assert set(by_stage.keys()) == {"answer", "verify"}
    assert by_stage["answer"]["calls"] == 2
    assert by_stage["answer"]["input_tokens"] == 1500
    assert by_stage["answer"]["output_tokens"] == 600
    assert by_stage["verify"]["calls"] == 1


def test_record_usage_propagates_stage():
    """The public record_usage() wrapper must forward the stage kwarg."""
    t = reset_tracker()
    record_usage(_usage(100, 50), "gpt-5-mini", stage=Stage.RERANK)
    assert t.summary()["by_stage"]["rerank"]["calls"] == 1


def test_record_usage_without_stage_falls_back_to_unknown():
    t = reset_tracker()
    record_usage(_usage(100, 50), "gpt-5-mini")
    assert "unknown" in t.summary()["by_stage"]


# ── Budget enforcement ────────────────────────────────────────────────


def test_request_cap_raises_and_records_cost():
    """Per-request cap must raise AFTER the call is recorded, so the
    tracker reflects the true spend and subsequent calls trip the same
    check instead of compounding the overrun."""
    with patch("app.config.llm.REQUEST_COST_LIMIT_USD", 0.001):
        # Also re-export under app.config since cost_tracker imports from there.
        with patch("app.config.REQUEST_COST_LIMIT_USD", 0.001):
            t = CostTracker()
            with pytest.raises(BudgetExceededError) as exc:
                # gpt-5-mini: $0.30/$1.20 per M — 10k/5k tokens = $0.009
                # easily clears the $0.001 cap.
                t.record("gpt-5-mini", 10_000, 5_000, stage=Stage.ANSWER)
    assert exc.value.scope == "request"
    assert exc.value.limit == 0.001
    assert t.summary()["total_cost_usd"] > 0


def test_request_cap_disabled_when_zero():
    """The default (0.0) must never raise — local dev safety."""
    with patch("app.config.REQUEST_COST_LIMIT_USD", 0.0):
        t = CostTracker()
        # Large spend, no cap.
        t.record("gpt-5-mini", 100_000, 50_000, stage=Stage.ANSWER)
    assert t.summary()["llm_calls"] == 1


def test_daily_cap_raises_on_cumulative_spend():
    """Daily cap aggregates across CostTracker instances (process-wide)."""
    # Reset the module-level daily accumulator to a known state.
    with ct._daily_lock:
        ct._daily_cost_usd = 0.0
        ct._daily_date = ""
        ct._daily_threshold_fired = False
    with patch("app.config.DAILY_COST_LIMIT_USD", 0.005):
        with patch("app.config.DAILY_COST_ALERT_USD", 0.0):
            t1 = CostTracker()
            t1.record("gpt-5-mini", 5_000, 2_000, stage=Stage.ANSWER)  # ~$0.0039
            t2 = CostTracker()
            with pytest.raises(BudgetExceededError) as exc:
                t2.record("gpt-5-mini", 5_000, 2_000, stage=Stage.VERIFY)
    assert exc.value.scope == "daily"


def test_daily_cap_disabled_when_zero():
    with ct._daily_lock:
        ct._daily_cost_usd = 0.0
        ct._daily_date = ""
        ct._daily_threshold_fired = False
    with patch("app.config.DAILY_COST_LIMIT_USD", 0.0):
        with patch("app.config.DAILY_COST_ALERT_USD", 0.0):
            t = CostTracker()
            t.record("gpt-5-mini", 100_000, 50_000, stage=Stage.ANSWER)
    # No raise expected — still recorded.
    assert t.summary()["llm_calls"] == 1


# ── Prometheus labels ─────────────────────────────────────────────────


def test_prometheus_metrics_expose_stage_label():
    """Confirm the metric definitions include the ``stage`` label so the
    by-stage rollup can be queried from Prometheus without re-parsing
    diagnostics."""
    from app.metrics import LLM_CALLS_TOTAL, LLM_COST_USD_TOTAL, LLM_TOKENS_TOTAL

    assert "stage" in LLM_CALLS_TOTAL._labelnames
    assert "stage" in LLM_COST_USD_TOTAL._labelnames
    assert "stage" in LLM_TOKENS_TOTAL._labelnames


# ── Embedding usage tracking ──────────────────────────────────────────


def test_record_usage_handles_embeddings_prompt_tokens_shape():
    """Embeddings return usage.prompt_tokens, not input_tokens.
    record_usage must accept both shapes."""
    t = reset_tracker()
    embed_resp = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=42, total_tokens=42)
    )
    record_usage(embed_resp, "text-embedding-3-small", stage=Stage.EMBEDDING)
    by_stage = t.summary()["by_stage"]
    assert by_stage["embedding"]["input_tokens"] == 42
    assert by_stage["embedding"]["output_tokens"] == 0


# ── FastAPI budget-exceeded handler ───────────────────────────────────


def test_budget_exceeded_returns_429_with_structured_body():
    """BudgetExceededError raised inside a request must surface as a 429
    with scope/spent/limit so callers can back off programmatically."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.llm.cost_tracker import BudgetExceededError
    from app.main import _budget_exceeded_handler

    test_app = FastAPI()
    test_app.add_exception_handler(BudgetExceededError, _budget_exceeded_handler)

    @test_app.get("/boom")
    def boom():
        raise BudgetExceededError("request", spent=1.23, limit=1.0)

    client = TestClient(test_app)
    r = client.get("/boom")
    assert r.status_code == 429
    body = r.json()
    assert body["error"] == "budget_exceeded"
    assert body["scope"] == "request"
    assert body["spent_usd"] == 1.23
    assert body["limit_usd"] == 1.0
