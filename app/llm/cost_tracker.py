"""
Track OpenAI API costs per request.

Pricing (as of 2025):
- gpt-5-mini: $0.40/M input, $1.60/M output
- gpt-5-nano: $0.10/M input, $0.40/M output
- gpt-5.1-chat-latest: $2.00/M input, $8.00/M output
- text-embedding-3-small: $0.02/M tokens
"""
import contextvars

# Pricing per million tokens (input, output)
_PRICING = {
    "gpt-5-mini": (0.40, 1.60),
    "gpt-5-nano": (0.10, 0.40),
    "gpt-5.1-chat-latest": (2.00, 8.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "text-embedding-3-small": (0.02, 0.0),
}


class CostTracker:
    """Per-request cost accumulator. Safe for async concurrency via contextvars."""

    def __init__(self):
        self._total_input_tokens = 0
        self._total_output_tokens = 0
        self._total_cost = 0.0
        self._calls: list[dict] = []

    def record(self, model: str, input_tokens: int, output_tokens: int):
        in_price, out_price = _PRICING.get(model, (1.0, 4.0))
        cost = (input_tokens * in_price + output_tokens * out_price) / 1_000_000
        self._total_input_tokens += input_tokens
        self._total_output_tokens += output_tokens
        self._total_cost += cost
        self._calls.append({
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": round(cost, 6),
        })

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
