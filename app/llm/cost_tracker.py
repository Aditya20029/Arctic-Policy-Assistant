"""
Track OpenAI API costs per request.

Pricing (as of 2025-2026):
- gpt-5.4-nano: $0.20/M input, $1.25/M output (reranking, parsing)
- gpt-5.4-mini: $0.75/M input, $4.50/M output (answer gen, verification, evaluation, composition)
- gpt-5.4: $2.50/M input, $15.00/M output (escalation fallback)
- gpt-5-nano: $0.10/M input, $0.40/M output (reranking, verification, parsing)
- gpt-5-mini: $0.30/M input, $1.20/M output (answer gen, evaluation, composition)
- gpt-5.1-chat-latest: $2.00/M input, $8.00/M output (escalation fallback)
- gpt-4o-mini: $0.15/M input, $0.60/M output (legacy)
- text-embedding-3-small: $0.02/M tokens
"""

import contextvars
import datetime
import logging
import threading

from app.metrics import (
    LLM_CALLS_TOTAL,
    LLM_TOKENS_TOTAL,
    LLM_COST_USD_TOTAL,
    LLM_DAILY_COST_USD,
    LLM_COST_THRESHOLD_EXCEEDED,
)

_cost_log = logging.getLogger(__name__)


# ── Canonical pipeline stages ──
# Low-cardinality set used for Prometheus labels and by-stage cost rollups.
# Keep this list stable — each new value grows the metric series count
# (models × stages × directions), and we want "unknown" to be the exception.
class Stage:
    ANSWER = "answer"
    VERIFY = "verify"
    RERANK = "rerank"
    EMBEDDING = "embedding"
    RETRIEVAL_PLAN = "retrieval_plan"  # query rewrite / search planner (future)
    EVIDENCE_SYNTHESIS = "evidence_synthesis"
    EVIDENCE_SUMMARIZE = "evidence_summarize"
    REPORT_PLAN = "report_plan"
    REPORT_RENDER = "report_render"
    REPORT_COMPOSE = "report_compose"  # single-pass fallback
    STRATEGIC_OVERLAY = "strategic_overlay"
    CLAIM_AUDIT = "claim_audit"
    BLUF_REWRITE = "bluf_rewrite"
    SCENARIO_PARSE = "scenario_parse"
    OBJECTIVE_EVAL = "objective_eval"
    SELF_CRITIQUE = "self_critique"
    RISK_CORRECTION = "risk_correction"
    UNKNOWN = "unknown"


_ALLOWED_STAGES: frozenset[str] = frozenset(
    v
    for k, v in vars(Stage).items()
    if not k.startswith("_") and isinstance(v, str)
)


def _canonical_stage(stage: str | None) -> str:
    """Normalize a stage label; anything outside the canonical set becomes
    ``Stage.UNKNOWN`` so we don't explode Prometheus cardinality on typos."""
    if not stage:
        return Stage.UNKNOWN
    return stage if stage in _ALLOWED_STAGES else Stage.UNKNOWN


class BudgetExceededError(RuntimeError):
    """Raised when a per-request or daily LLM-cost cap is breached.

    Surfaces as an upstream error so callers can stop issuing new LLM calls
    in the same scenario / chat instead of silently burning through the
    monthly budget on a runaway prompt.
    """

    def __init__(self, scope: str, spent: float, limit: float):
        super().__init__(
            f"LLM budget exceeded ({scope}): spent ${spent:.4f} >= limit ${limit:.4f}"
        )
        self.scope = scope
        self.spent = spent
        self.limit = limit

# ── Daily cost accumulator (process-wide, thread-safe) ──
# Tracks cumulative spend for the current UTC day to enable threshold alerting.
_daily_lock = threading.Lock()
_daily_cost_usd: float = 0.0
_daily_date: str = ""  # "YYYY-MM-DD" of the current accumulation window
_daily_threshold_fired: bool = False  # only fire once per day


def _record_daily_cost(cost: float, model: str) -> None:
    """Add cost to today's running total. Fire alert if threshold exceeded.

    Raises BudgetExceededError if DAILY_COST_LIMIT_USD is set and crossed.
    The cost is still recorded before raising so metrics stay accurate.
    """
    global _daily_cost_usd, _daily_date, _daily_threshold_fired

    from app.config import DAILY_COST_ALERT_USD, DAILY_COST_LIMIT_USD

    today = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")

    with _daily_lock:
        if today != _daily_date:
            # New UTC day — reset accumulator
            _daily_cost_usd = 0.0
            _daily_date = today
            _daily_threshold_fired = False

        _daily_cost_usd += cost
        LLM_DAILY_COST_USD.set(_daily_cost_usd)
        snapshot = _daily_cost_usd

        if (
            DAILY_COST_ALERT_USD > 0
            and snapshot >= DAILY_COST_ALERT_USD
            and not _daily_threshold_fired
        ):
            _daily_threshold_fired = True
            LLM_COST_THRESHOLD_EXCEEDED.inc()
            _cost_log.warning(
                "COST ALERT: Daily LLM spend $%.4f has exceeded threshold $%.2f "
                "(model=%s triggered the crossing)",
                snapshot,
                DAILY_COST_ALERT_USD,
                model,
            )

    # Hard daily cap — raise OUTSIDE the lock so the exception doesn't
    # trap the global lock and deadlock retries.
    if DAILY_COST_LIMIT_USD > 0 and snapshot >= DAILY_COST_LIMIT_USD:
        raise BudgetExceededError("daily", snapshot, DAILY_COST_LIMIT_USD)


def get_daily_cost() -> float:
    """Return current daily cost accumulator value (for testing/admin)."""
    today = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")
    with _daily_lock:
        if today != _daily_date:
            return 0.0
        return _daily_cost_usd


# Conservative default pricing for unrecognised models — sized to err high
# (gpt-4o-class) so an unknown model doesn't silently undercount spend below
# the hard caps in REQUEST_COST_LIMIT_USD / DAILY_COST_LIMIT_USD.
_DEFAULT_UNKNOWN_PRICING = (2.50, 10.00)

# Track which unknown models we've already warned about so the log doesn't
# fill with the same message every call. Module-global is fine — pricing
# coverage is process-wide.
_unknown_models_warned: set[str] = set()


# Pricing per million tokens (input, output)
_PRICING = {
    # Active models for this project
    "gpt-5.4-nano": (0.20, 1.25),
    "gpt-5.4-mini": (0.75, 4.50),
    "gpt-5.4": (2.50, 15.00),
    # Legacy / previous project defaults
    "gpt-5-nano": (0.10, 0.40),
    "gpt-5-mini": (0.30, 1.20),
    "gpt-5.1-chat-latest": (2.00, 8.00),
    # Legacy / fallback
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.5-preview": (75.00, 150.00),
    "o1-mini": (1.10, 4.40),
    "o1": (15.00, 60.00),
    "o3-mini": (1.10, 4.40),
    # Embeddings
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.0),
}


class CostTracker:
    """Per-request cost accumulator. Safe for async concurrency via contextvars."""

    def __init__(self):
        self._total_input_tokens = 0
        self._total_output_tokens = 0
        self._total_cost = 0.0
        self._calls: list[dict] = []

    def record(
        self, model: str, input_tokens: int, output_tokens: int, stage: str = ""
    ):
        if model not in _PRICING:
            if model not in _unknown_models_warned:
                _unknown_models_warned.add(model)
                _cost_log.warning(
                    "Unknown model %r for cost tracking — applying conservative "
                    "default pricing $%.2f/$%.2f per million tokens. Add it to "
                    "_PRICING in cost_tracker.py for accurate accounting.",
                    model,
                    _DEFAULT_UNKNOWN_PRICING[0],
                    _DEFAULT_UNKNOWN_PRICING[1],
                )
        in_price, out_price = _PRICING.get(model, _DEFAULT_UNKNOWN_PRICING)
        cost = (input_tokens * in_price + output_tokens * out_price) / 1_000_000
        stage_label = _canonical_stage(stage)
        self._total_input_tokens += input_tokens
        self._total_output_tokens += output_tokens
        self._total_cost += cost
        self._calls.append(
            {
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": round(cost, 6),
                "stage": stage_label,
            }
        )
        # Record to Prometheus — stage is low-cardinality (~15 known values +
        # "unknown"); combined with model this stays well under 200 series per
        # counter, which is safe for a single-process deployment.
        LLM_CALLS_TOTAL.labels(model=model, stage=stage_label).inc()
        LLM_TOKENS_TOTAL.labels(
            model=model, direction="input", stage=stage_label
        ).inc(input_tokens)
        LLM_TOKENS_TOTAL.labels(
            model=model, direction="output", stage=stage_label
        ).inc(output_tokens)
        LLM_COST_USD_TOTAL.labels(model=model, stage=stage_label).inc(cost)

        # Daily cost accumulation + threshold alerting (may raise on daily cap)
        _record_daily_cost(cost, model)

        # Per-request hard cap — checked after the call is recorded so the
        # tracker reflects the true spend even when we abort. Subsequent
        # calls inside this scenario / chat will trip the same check and
        # fail fast instead of compounding the overrun.
        from app.config import REQUEST_COST_LIMIT_USD

        if REQUEST_COST_LIMIT_USD > 0 and self._total_cost >= REQUEST_COST_LIMIT_USD:
            raise BudgetExceededError(
                "request", self._total_cost, REQUEST_COST_LIMIT_USD
            )

    def summary(self) -> dict:
        return {
            "total_input_tokens": self._total_input_tokens,
            "total_output_tokens": self._total_output_tokens,
            "total_cost_usd": round(self._total_cost, 6),
            "llm_calls": len(self._calls),
            "breakdown": list(self._calls),
            "by_stage": self._stage_summary(),
        }

    def _stage_summary(self) -> dict:
        """Aggregate token usage and cost by pipeline stage."""
        stages: dict[str, dict] = {}
        for call in self._calls:
            stage = call.get("stage") or "unknown"
            if stage not in stages:
                stages[stage] = {
                    "calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                }
            s = stages[stage]
            s["calls"] += 1
            s["input_tokens"] += call["input_tokens"]
            s["output_tokens"] += call["output_tokens"]
            s["cost_usd"] = round(s["cost_usd"] + call["cost_usd"], 6)
        return stages


# Per-request tracker using contextvars (async-safe, unlike threading.local)
_tracker_var: contextvars.ContextVar[CostTracker] = contextvars.ContextVar(
    "cost_tracker"
)


def get_tracker() -> CostTracker:
    """Get or create a CostTracker for the current async context."""
    try:
        return _tracker_var.get()
    except LookupError:
        t = CostTracker()
        _tracker_var.set(t)
        return t


def reset_tracker() -> CostTracker:
    """Reset tracker for a new request. Returns the new tracker."""
    t = CostTracker()
    _tracker_var.set(t)
    return t
