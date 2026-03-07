"""
Shared AsyncOpenAI client singleton — avoids creating a new HTTP connection pool per request.
Includes retry helper for transient API failures (429, 5xx, timeouts).
"""

import asyncio
import logging
import random
import threading

from langfuse.openai import AsyncOpenAI

from app.config import OPENAI_API_KEY

log = logging.getLogger(__name__)

_client: AsyncOpenAI | None = None
_client_key: str = ""
_client_lock = threading.Lock()


def get_openai_client(api_key: str | None = None) -> AsyncOpenAI:
    """Return a module-level AsyncOpenAI client, creating or recreating if the key changes.
    Thread-safe: uses a lock to prevent concurrent creation of duplicate clients."""
    global _client, _client_key
    key = api_key or OPENAI_API_KEY
    # Fast path: return existing client without lock
    if _client is not None and key == _client_key:
        return _client
    # Slow path: create/recreate under lock
    with _client_lock:
        if _client is None or key != _client_key:
            _client = AsyncOpenAI(api_key=key)
            _client_key = key
        return _client


async def llm_call_with_retry(coro_factory, *, max_retries: int = 2, base_delay: float = 1.0, timeout: float = 120.0):
    """Execute an async LLM call with exponential backoff on transient failures.

    Args:
        coro_factory: A zero-arg callable that returns a new awaitable each attempt
                      (e.g., ``lambda: client.responses.create(...)``).
        max_retries: Maximum number of retry attempts (default 2, so 3 total tries).
        base_delay: Base delay in seconds for exponential backoff.
        timeout: Per-attempt timeout in seconds (default 120s).

    Returns:
        The API response on success.

    Raises:
        The last exception if all retries are exhausted.
    """
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            return await asyncio.wait_for(coro_factory(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            last_exc = exc
            log.warning("LLM call timed out after %.0fs (attempt %d/%d)", timeout, attempt + 1, max_retries + 1)
            if attempt >= max_retries:
                raise
            delay = base_delay * (2**attempt) + random.uniform(0, 0.5)
            await asyncio.sleep(delay)
            continue
        except Exception as exc:
            last_exc = exc
            exc_name = type(exc).__name__

            # Check if this is a retryable error
            retryable = False
            status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
            if status in (429, 500, 502, 503, 529):
                retryable = True
            elif "timeout" in exc_name.lower() or "connection" in exc_name.lower():
                retryable = True
            elif "overloaded" in str(exc).lower() or "rate" in str(exc).lower():
                retryable = True

            if not retryable or attempt >= max_retries:
                raise

            # Exponential backoff with jitter
            delay = base_delay * (2**attempt) + random.uniform(0, 0.5)
            log.warning(
                "LLM call failed (attempt %d/%d, %s: %s), retrying in %.1fs...",
                attempt + 1,
                max_retries + 1,
                exc_name,
                str(exc)[:100],
                delay,
            )
            await asyncio.sleep(delay)

    raise last_exc  # Should not reach here, but safety net


def extract_response_text(resp) -> str:
    """Safely extract text content from an OpenAI response.

    Handles both the `output_text` shorthand and the structured
    `resp.output[0].content[0].text` path, raising a clear ValueError
    when neither is available instead of an opaque IndexError.
    """
    raw = getattr(resp, "output_text", None)
    if raw is not None:
        return raw

    output = getattr(resp, "output", None) or []
    if not output:
        raise ValueError("OpenAI response has no output_text and empty output list")

    content = getattr(output[0], "content", None) or []
    if not content:
        raise ValueError("OpenAI response output[0] has no content")

    text = getattr(content[0], "text", None)
    if text is None:
        raise ValueError("OpenAI response output[0].content[0] has no text")

    return text


def extract_reasoning(resp) -> list[str]:
    """Extract chain-of-thought reasoning summaries from an OpenAI Responses API response.

    The Responses API with reasoning enabled returns reasoning items in resp.output
    with type="reasoning". Each reasoning item has a `summary` list containing
    objects with a `text` field.

    Returns a list of reasoning text strings (may be empty if no reasoning was generated).
    """
    output = getattr(resp, "output", None) or []
    reasoning_texts = []

    for item in output:
        item_type = getattr(item, "type", None)
        if item_type == "reasoning":
            # Reasoning items have a `summary` attribute with list of summary objects
            summary_list = getattr(item, "summary", None) or []
            for summary_item in summary_list:
                text = getattr(summary_item, "text", None)
                if text:
                    reasoning_texts.append(text)

    return reasoning_texts


def record_usage(resp, model: str):
    """Extract usage from an OpenAI response and record it in the cost tracker."""
    try:
        from app.llm.cost_tracker import get_tracker

        usage = getattr(resp, "usage", None)
        if usage:
            inp = getattr(usage, "input_tokens", 0) or 0
            out = getattr(usage, "output_tokens", 0) or 0
            get_tracker().record(model, inp, out)
    except Exception as e:
        log.warning("Failed to record usage for model=%s: %s", model, e)
