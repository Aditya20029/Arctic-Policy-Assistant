"""
Shared AsyncOpenAI client singleton — avoids creating a new HTTP connection pool per request.
"""
from openai import AsyncOpenAI

from app.config import OPENAI_API_KEY

_client: AsyncOpenAI | None = None


def get_openai_client(api_key: str | None = None) -> AsyncOpenAI:
    """Return a module-level AsyncOpenAI client, creating it once on first call."""
    global _client
    key = api_key or OPENAI_API_KEY
    if _client is None:
        _client = AsyncOpenAI(api_key=key)
    return _client


def record_usage(resp, model: str):
    """Extract usage from an OpenAI response and record it in the cost tracker."""
    try:
        from app.llm.cost_tracker import get_tracker
        usage = getattr(resp, "usage", None)
        if usage:
            inp = getattr(usage, "input_tokens", 0) or 0
            out = getattr(usage, "output_tokens", 0) or 0
            get_tracker().record(model, inp, out)
    except Exception:
        pass
