"""
Track OpenAI API costs per request.

Pricing (as of 2025-2026):
- gpt-5-nano: $0.10/M input, $0.40/M output (reranking, verification, parsing)
- gpt-5-mini: $0.30/M input, $1.20/M output (answer gen, evaluation, composition)
- gpt-5.1-chat-latest: $2.00/M input, $8.00/M output (escalation fallback)
- gpt-4o-mini: $0.15/M input, $0.60/M output (legacy)
- text-embedding-3-small: $0.02/M tokens
"""

import contextvars
import logging

from app.metrics import LLM_CALLS_TOTAL, LLM_TOKENS_TOTAL

_cost_log = logging.getLogger(__name__)

# Pricing per million tokens (input, output)
_PRICING = {
    # Active models for this project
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

    def record(self, model: str, input_tokens: int, output_tokens: int):
        if model not in _PRICING:
            _cost_log.warning("Unknown model '%s' for cost tracking, using default pricing", model)
        in_price, out_price = _PRICING.get(model, (1.0, 4.0))
        cost = (input_tokens * in_price + output_tokens * out_price) / 1_000_000
        self._total_input_tokens += input_tokens
        self._total_output_tokens += output_tokens
        self._total_cost += cost
        self._calls.append(
            {
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": round(cost, 6),
            }
        )
        # Record to Prometheus
        LLM_CALLS_TOTAL.labels(model=model).inc()
        LLM_TOKENS_TOTAL.labels(model=model, direction="input").inc(input_tokens)
        LLM_TOKENS_TOTAL.labels(model=model, direction="output").inc(output_tokens)

    def summary(self) -> dict:
        return {
            "total_input_tokens": self._total_input_tokens,
            "total_output_tokens": self._total_output_tokens,
            "total_cost_usd": round(self._total_cost, 6),
            "llm_calls": len(self._calls),
            "breakdown": list(self._calls),
        }


# Per-request tracker using contextvars (async-safe, unlike threading.local)
_tracker_var: contextvars.ContextVar[CostTracker] = contextvars.ContextVar("cost_tracker")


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
