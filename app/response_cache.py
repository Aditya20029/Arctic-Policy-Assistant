"""Thread-safe, TTL-based response cache for scenario analysis results.

Cache key delegates to ``cache_keys.make_cache_key`` — the single source of
truth for request signatures.  This ensures the response cache, job dedup,
and any future consumers all share the same key space.
"""

import json
import logging
import threading
import time
from collections import OrderedDict

from app.cache_keys import make_cache_key

log = logging.getLogger(__name__)

_cache: OrderedDict[str, tuple[float, str]] = (
    OrderedDict()
)  # value is JSON-serialized string
_lock = threading.Lock()

# Defaults — override via environment or config
_MAX_ENTRIES = 64
_TTL_SECONDS = 1800.0  # 30 minutes


def configure(max_entries: int = 64, ttl_seconds: float = 1800.0):
    """Override cache settings (call at startup)."""
    global _MAX_ENTRIES, _TTL_SECONDS
    _MAX_ENTRIES = max_entries
    _TTL_SECONDS = ttl_seconds


def _get_corpus_version() -> int:
    """Best-effort corpus version for cache key (0 if unavailable)."""
    try:
        from app.config import CURATED_DB_PATH
        import os

        return (
            int(os.path.getmtime(CURATED_DB_PATH))
            if os.path.exists(CURATED_DB_PATH)
            else 0
        )
    except Exception:
        return 0


def get(
    scenario_text: str,
    countries: list[str],
    use_web: bool,
    include_evidence: bool = False,
    risk_profile: str = "balanced",
) -> dict | None:
    """Return cached response or None. Thread-safe."""
    key = make_cache_key(
        scenario_text=scenario_text,
        countries=countries,
        use_web=use_web,
        risk_profile=risk_profile,
        corpus_version=_get_corpus_version(),
        include_evidence=include_evidence,
    )
    now = time.time()
    with _lock:
        if key not in _cache:
            return None
        ts, response_json = _cache[key]
        if now - ts > _TTL_SECONDS:
            del _cache[key]
            log.debug("response_cache: expired key=%s", key[:8])
            return None
        # Move to end (most recently used)
        _cache.move_to_end(key)
        log.info("response_cache: HIT key=%s age=%.0fs", key[:8], now - ts)
    # Deserialize outside lock to minimize contention
    return json.loads(response_json)


def put(
    scenario_text: str,
    countries: list[str],
    use_web: bool,
    response: dict,
    include_evidence: bool = False,
    risk_profile: str = "balanced",
):
    """Store a response. Evicts oldest if full. Thread-safe."""
    key = make_cache_key(
        scenario_text=scenario_text,
        countries=countries,
        use_web=use_web,
        risk_profile=risk_profile,
        corpus_version=_get_corpus_version(),
        include_evidence=include_evidence,
    )
    now = time.time()
    # Serialize outside lock to minimize contention
    response_json = json.dumps(response, default=str)
    with _lock:
        # Evict expired entries first
        expired = [k for k, (ts, _) in _cache.items() if now - ts > _TTL_SECONDS]
        for k in expired:
            del _cache[k]
        # Evict oldest if still full
        while len(_cache) >= _MAX_ENTRIES:
            _cache.popitem(last=False)
        _cache[key] = (now, response_json)
    log.info("response_cache: STORE key=%s entries=%d", key[:8], len(_cache))


def invalidate_all():
    """Clear the entire cache (e.g., after DB rebuild)."""
    with _lock:
        _cache.clear()
    log.info("response_cache: invalidated all entries")


def stats() -> dict:
    """Return cache statistics for diagnostics."""
    with _lock:
        now = time.time()
        active = sum(1 for ts, _ in _cache.values() if now - ts <= _TTL_SECONDS)
        return {
            "entries": len(_cache),
            "active": active,
            "max": _MAX_ENTRIES,
            "ttl_seconds": _TTL_SECONDS,
        }
