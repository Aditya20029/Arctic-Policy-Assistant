"""Sync OpenAI client singleton and embedding cache for query embedding calls."""

import logging
import threading
from collections import OrderedDict

import numpy as np

log = logging.getLogger(__name__)

# ── Sync OpenAI client singleton for embedding calls ──
_sync_openai_client = None
_sync_openai_lock = threading.Lock()


def _get_sync_openai_client():
    """Get or create a sync OpenAI client singleton. Thread-safe.

    Raises RuntimeError if OPENAI_API_KEY is not set — this validation
    happens at call time, not at import time, so scripts that don't need
    LLM calls can import this module safely.
    """
    global _sync_openai_client
    if _sync_openai_client is not None:
        return _sync_openai_client
    with _sync_openai_lock:
        if _sync_openai_client is None:
            from app.config import OPENAI_API_KEY

            if not OPENAI_API_KEY:
                raise RuntimeError(
                    "OPENAI_API_KEY is required for LLM/embedding calls but is not set."
                )
            from openai import OpenAI

            _sync_openai_client = OpenAI(api_key=OPENAI_API_KEY)
        return _sync_openai_client


# ── Embedding cache (avoids redundant OpenAI API calls for repeated/similar queries) ──
# OrderedDict preserves insertion order, and move_to_end/popitem(last=False)
# give true LRU eviction in O(1). Previous code scanned all 200 entries with
# a `min(..., key=...)` on every insertion — O(n) under cache pressure.
_embedding_cache: "OrderedDict[str, tuple[float, np.ndarray]]" = OrderedDict()
_embedding_cache_lock = threading.Lock()
_EMBEDDING_CACHE_TTL = 3600.0  # 1 hour
_EMBEDDING_CACHE_MAX = 200


def _get_query_embedding(query: str) -> np.ndarray | None:
    """Get embedding for query using OpenAI. Results are cached for 1 hour.

    Normalizes the query text (strip + lowercase) so that trivial variations
    like casing or trailing spaces produce identical embeddings and share cache entries.
    Thread-safe: uses a lock to protect the shared cache dict.
    """
    import time as _time

    # Normalize BOTH the cache key AND the API input so they always match
    if not query:
        return None
    normalized = query[:8000].strip().lower()
    cache_key = normalized
    now = _time.time()

    # Check cache (under lock for thread-safety)
    with _embedding_cache_lock:
        if cache_key in _embedding_cache:
            ts, emb = _embedding_cache[cache_key]
            if now - ts < _EMBEDDING_CACHE_TTL:
                # Mark as most-recently-used
                _embedding_cache.move_to_end(cache_key)
                log.debug("Embedding cache hit for query: %s...", query[:40])
                return emb
            else:
                del _embedding_cache[cache_key]

    max_retries = 2
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            client = _get_sync_openai_client()
            # Use the same normalized text for the API call so casing doesn't change the embedding
            resp = client.embeddings.create(
                model="text-embedding-3-small", input=[normalized]
            )
            # Track embedding spend alongside LLM spend so the by-stage cost
            # rollup reflects all OpenAI usage, not just chat completions.
            try:
                from app.llm.client import record_usage
                from app.llm.cost_tracker import Stage

                record_usage(resp, "text-embedding-3-small", stage=Stage.EMBEDDING)
            except Exception as _usage_exc:  # never block retrieval on metrics
                log.debug("embedding usage tracking skipped: %s", _usage_exc)
            result = np.array(resp.data[0].embedding, dtype=np.float32)

            # Store result (under lock for thread-safety)
            with _embedding_cache_lock:
                # O(1) LRU eviction via OrderedDict.popitem(last=False)
                while len(_embedding_cache) >= _EMBEDDING_CACHE_MAX:
                    _embedding_cache.popitem(last=False)
                _embedding_cache[cache_key] = (now, result)
                _embedding_cache.move_to_end(cache_key)
            return result
        except Exception as e:
            last_exc = e
            status = getattr(e, "status_code", None) or getattr(e, "status", None)
            retryable = (
                status in (429, 500, 502, 503) or "timeout" in type(e).__name__.lower()
            )
            if retryable and attempt < max_retries:
                import time as _time_mod

                delay = (2**attempt) + 0.1 * attempt
                log.warning(
                    "Embedding query failed (attempt %d/%d): %s — retrying in %.1fs",
                    attempt + 1,
                    max_retries + 1,
                    e,
                    delay,
                )
                _time_mod.sleep(delay)
            else:
                log.warning("Embedding query failed: %s", e)
                return None
    log.warning(
        "Embedding query failed after %d attempts: %s", max_retries + 1, last_exc
    )
    return None
