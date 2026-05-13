"""
Shared AsyncOpenAI client singleton — avoids creating a new HTTP connection pool per request.
Includes retry helper for transient API failures (429, 5xx, timeouts).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import random
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langfuse.openai import AsyncOpenAI

from app.config import OPENAI_API_KEY

log = logging.getLogger(__name__)

_client: AsyncOpenAI | None = None
_client_key: str = ""
_client_lock = threading.Lock()


# ── Circuit breaker for LLM failures ──
# After N consecutive failures, short-circuit new calls for a cooldown period
# to avoid hammering a degraded API and burning timeout budget.
from app.config import CB_FAILURE_THRESHOLD as _CB_THRESHOLD, CB_RESET_TIMEOUT_S as _CB_COOLDOWN_S


@dataclass
class _CircuitBreakerState:
    consecutive_failures: int = 0
    tripped_at: float = 0.0


_cb_states: dict[str, _CircuitBreakerState] = {}
_cb_lock = threading.Lock()


def _cb_scope_key(breaker_key: str | None = None) -> str:
    if breaker_key:
        return breaker_key

    frame = inspect.currentframe()
    llm_frame = frame.f_back if frame else None
    caller_frame = llm_frame.f_back if llm_frame else None
    try:
        if caller_frame is None:
            return "default"
        module = caller_frame.f_globals.get("__name__", "unknown")
        func = caller_frame.f_code.co_name
        return f"{module}:{func}"
    finally:
        del frame
        del llm_frame
        del caller_frame


def _cb_record_success(scope_key: str):
    with _cb_lock:
        state = _cb_states.setdefault(scope_key, _CircuitBreakerState())
        state.consecutive_failures = 0
        state.tripped_at = 0.0


def _cb_record_failure(scope_key: str):
    import time as _t

    with _cb_lock:
        state = _cb_states.setdefault(scope_key, _CircuitBreakerState())
        state.consecutive_failures += 1
        if state.consecutive_failures >= _CB_THRESHOLD:
            state.tripped_at = _t.time()
            log.warning(
                "LLM circuit breaker TRIPPED for %s after %d consecutive failures — "
                "short-circuiting for %.0fs",
                scope_key,
                state.consecutive_failures,
                _CB_COOLDOWN_S,
            )


def _cb_is_open(scope_key: str) -> tuple[bool, int]:
    import time as _t

    with _cb_lock:
        state = _cb_states.get(scope_key)
        failures = state.consecutive_failures if state else 0
        if state is None or failures < _CB_THRESHOLD:
            return False, failures
        if _t.time() - state.tripped_at > _CB_COOLDOWN_S:
            # Half-open: reset counter to allow a probe request through.
            # If it fails, _cb_record_failure will re-trip immediately.
            state.consecutive_failures = 0
            state.tripped_at = 0.0
            return False, 0
        return True, failures


def _reset_circuit_breakers(scope_key: str | None = None):
    with _cb_lock:
        if scope_key is None:
            _cb_states.clear()
            return
        _cb_states.pop(scope_key, None)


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


async def llm_call_with_retry(
    coro_factory: "Callable[[], Awaitable[Any]]",
    *,
    max_retries: int = 2,
    base_delay: float = 1.0,
    timeout: float = 120.0,
    breaker_key: str | None = None,
) -> Any:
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
    # Circuit breaker check — fail fast if API is down
    scope_key = _cb_scope_key(breaker_key)
    is_open, failure_count = _cb_is_open(scope_key)
    if is_open:
        raise RuntimeError(
            f"LLM circuit breaker is OPEN for {scope_key} "
            f"({failure_count} consecutive failures). "
            f"Waiting {_CB_COOLDOWN_S}s cooldown before retrying."
        )

    # The circuit breaker should count each *call* (a full exhausted retry
    # chain) as one failure, not each attempt — otherwise three retried
    # timeouts on one call eat three slots of a five-failure budget and
    # trip the breaker almost instantly.
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            result = await asyncio.wait_for(coro_factory(), timeout=timeout)
            _cb_record_success(scope_key)
            return result
        except asyncio.TimeoutError as exc:
            last_exc = exc
            log.warning(
                "LLM call timed out after %.0fs (attempt %d/%d)",
                timeout,
                attempt + 1,
                max_retries + 1,
            )
            if attempt >= max_retries:
                _cb_record_failure(scope_key)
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

            if not retryable:
                # Auth errors, validation errors, etc. — raise immediately
                # without polluting the circuit breaker: a 401 doesn't mean
                # the upstream API is degraded, and tripping the breaker
                # would mask the fact that the fix is a credential update.
                raise
            if attempt >= max_retries:
                _cb_record_failure(scope_key)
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


def get_model_fallbacks(model: str) -> list[str]:
    """Return fallback model chain for a given model.

    If the primary model fails with a non-retryable error (404, deprecated),
    callers can try fallbacks in order.
    """
    from app.config.llm import MODEL_FALLBACKS

    return MODEL_FALLBACKS.get(model, [])


def looks_like_schema_rejection(exc: BaseException) -> bool:
    """True if the error looks like OpenAI rejected the structured-output schema.

    Used by callers to decide whether a dynamic/enum-constrained schema should
    be retried with a relaxed (enum-less) base schema. Only triggers on 400
    errors whose message mentions schema/enum/response_format, so unrelated
    validation errors (auth, missing params, etc.) still raise.
    """
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status != 400:
        return False
    msg = str(exc).lower()
    return (
        "schema" in msg
        or "enum" in msg
        or "invalid_schema" in msg
        or "response_format" in msg
    )


def _looks_like_model_unavailable(exc: BaseException) -> bool:
    """True if the error suggests the requested model name is the problem.

    Matches OpenAI 404 ``model_not_found``/``model_deprecated`` shapes plus the
    ``BadRequestError`` the API sometimes returns for retired aliases. Keeps
    the check conservative — we want false negatives (raise) over false
    positives (silently swap models when the real bug is elsewhere).
    """
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    msg = str(exc).lower()
    if status == 404:
        return True
    code = getattr(exc, "code", None) or ""
    if isinstance(code, str) and code.lower() in {
        "model_not_found",
        "model_deprecated",
        "invalid_model",
    }:
        return True
    # Last-resort substring match for providers that don't set a code.
    return "model" in msg and (
        "not found" in msg or "does not exist" in msg or "deprecated" in msg
    )


async def llm_call_with_model_fallback(
    factory_for_model: "Callable[[str], Awaitable[Any]]",
    primary_model: str,
    *,
    max_retries: int = 2,
    base_delay: float = 1.0,
    timeout: float = 120.0,
    breaker_key: str | None = None,
) -> Any:
    """Run an LLM call against ``primary_model``, falling back through
    ``MODEL_FALLBACKS[primary_model]`` if the primary is unavailable.

    ``factory_for_model(model)`` must return a fresh awaitable each call so
    per-attempt retry/fallback can rebuild the request with the substituted
    model.

    Only fails over on errors that look like the model itself being gone
    (404 / model_not_found / deprecated). Transient failures, auth errors,
    schema errors, etc. propagate out of ``llm_call_with_retry`` unchanged.
    """
    chain = [primary_model, *get_model_fallbacks(primary_model)]
    last_exc: BaseException | None = None
    for idx, model in enumerate(chain):
        try:
            return await llm_call_with_retry(
                lambda m=model: factory_for_model(m),
                max_retries=max_retries,
                base_delay=base_delay,
                timeout=timeout,
                breaker_key=breaker_key,
            )
        except Exception as exc:
            last_exc = exc
            if not _looks_like_model_unavailable(exc):
                raise
            remaining = chain[idx + 1 :]
            if not remaining:
                log.error(
                    "LLM fallback chain exhausted for %s (tried %s): %s",
                    primary_model,
                    chain,
                    exc,
                )
                raise
            log.warning(
                "Model %s unavailable (%s) — falling back to %s",
                model,
                type(exc).__name__,
                remaining[0],
            )
    # Unreachable: loop either returns or re-raises, but satisfies type checkers.
    raise last_exc if last_exc else RuntimeError("empty model fallback chain")


def extract_response_text(resp: object) -> str:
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


def extract_reasoning(resp: object) -> list[str]:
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


def record_usage(resp: object, model: str, stage: str = "") -> None:
    """Extract usage from an OpenAI response and record it in the cost tracker.

    ``stage`` attributes the spend to a pipeline stage
    (see ``app.llm.cost_tracker.Stage`` for canonical values). Stages land in
    the by-stage cost rollup and as a Prometheus label. Non-canonical values
    are coalesced to ``Stage.UNKNOWN`` to bound metric cardinality.

    BudgetExceededError is intentionally NOT caught here — it must propagate
    so the caller stops issuing new LLM calls inside the same context.
    """
    from app.llm.cost_tracker import get_tracker, BudgetExceededError

    try:
        usage = getattr(resp, "usage", None)
        if usage:
            # Responses API returns ``input_tokens`` / ``output_tokens``;
            # the embeddings endpoint returns ``prompt_tokens`` / no output.
            inp = (
                getattr(usage, "input_tokens", None)
                or getattr(usage, "prompt_tokens", 0)
                or 0
            )
            out = getattr(usage, "output_tokens", 0) or 0
            get_tracker().record(model, inp, out, stage=stage)
    except BudgetExceededError:
        raise
    except (ImportError, AttributeError, TypeError, ValueError) as e:
        log.warning("Failed to record usage for model=%s: %s", model, e)
