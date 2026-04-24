"""Rate-limiter abstraction — Phase 6.

Two backends, picked at startup:

* ``MemoryRateLimiter`` — per-process sliding window. Preserves the
  existing in-memory behaviour so local dev and single-replica deploys
  keep working unchanged.
* ``RedisRateLimiter`` — shared sliding window backed by a Redis
  sorted set (``ZADD`` + ``ZREMRANGEBYSCORE`` + ``ZCARD``). Used when
  ``RATE_LIMIT_BACKEND=redis`` and ``REDIS_URL`` is set.

Design notes:

* The Redis backend is **optional at import time**. We import ``redis``
  lazily so the test suite and in-memory installs don't need the lib
  pinned.
* ``check()`` never raises in the hot path: a Redis outage degrades to
  "allowed" + a logged warning so a Redis hiccup can't take the whole
  API offline. Callers see slightly more traffic for a few seconds, not
  a wall of 429s.
* Subjects are opaque strings. The middleware picks them per the
  ``RATE_LIMIT_IDENTITY`` config (ip / api_key / api_key_or_ip) so the
  limiter doesn't have to know about requests.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger(__name__)


@dataclass
class RateDecision:
    allowed: bool
    remaining: int
    retry_after_s: float
    subject: str
    backend: str


class RateLimiter(Protocol):
    backend: str

    async def check(self, subject: str) -> RateDecision: ...


# ── Memory backend ─────────────────────────────────────────────────────


class MemoryRateLimiter:
    """Per-process sliding-window counter, thread-safe.

    Mirrors the behaviour of the inline counters in ``middleware.py`` so
    swapping backends is a drop-in change. Prune policy mirrors the
    existing logic too (size + time pressure).
    """

    backend = "memory"

    def __init__(
        self,
        *,
        limit: int,
        window_s: float,
        max_subjects: int,
        idle_multiplier: float,
    ):
        self.limit = limit
        self.window_s = window_s
        self.max_subjects = max_subjects
        self.idle_multiplier = idle_multiplier
        self._counters: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._last_prune = 0.0

    async def check(self, subject: str) -> RateDecision:
        now = time.time()
        with self._lock:
            bucket = self._counters.setdefault(subject, [])
            bucket[:] = [t for t in bucket if now - t < self.window_s]
            if len(bucket) >= self.limit:
                oldest = bucket[0] if bucket else now
                retry_after = max(0.0, self.window_s - (now - oldest))
                return RateDecision(
                    allowed=False,
                    remaining=0,
                    retry_after_s=retry_after,
                    subject=subject,
                    backend=self.backend,
                )
            bucket.append(now)
            self._maybe_prune(now)
            return RateDecision(
                allowed=True,
                remaining=self.limit - len(bucket),
                retry_after_s=0.0,
                subject=subject,
                backend=self.backend,
            )

    def _maybe_prune(self, now: float) -> None:
        """Drop stale subjects so a steady churn of unique identities
        can't leak memory."""
        _PRUNE_INTERVAL_S = 60.0
        if (
            len(self._counters) <= self.max_subjects
            and (now - self._last_prune) <= _PRUNE_INTERVAL_S
        ):
            return
        threshold = self.window_s * self.idle_multiplier
        stale = [
            s for s, ts in self._counters.items() if not ts or (now - ts[-1]) > threshold
        ]
        for s in stale:
            del self._counters[s]
        if len(self._counters) > self.max_subjects:
            overflow = len(self._counters) - self.max_subjects
            lru = sorted(
                self._counters.items(), key=lambda kv: kv[1][-1] if kv[1] else 0
            )
            for s, _ in lru[:overflow]:
                del self._counters[s]
        self._last_prune = now


# ── Redis backend ──────────────────────────────────────────────────────


class RedisRateLimiter:
    """Shared sliding window via a Redis sorted set per subject.

    Implementation is standard:

    1. ``ZREMRANGEBYSCORE`` drops entries outside the window.
    2. ``ZADD`` inserts the current timestamp under a unique member.
    3. ``ZCARD`` gives the number of hits inside the window.
    4. ``EXPIRE`` keeps the key itself bounded if the subject goes
       quiet.

    All four commands run in a single pipeline so concurrent replicas
    don't race on the count.
    """

    backend = "redis"

    def __init__(
        self,
        *,
        redis_client,
        limit: int,
        window_s: float,
        key_prefix: str,
        fallback: MemoryRateLimiter | None = None,
    ):
        self._r = redis_client
        self.limit = limit
        self.window_s = window_s
        self.key_prefix = key_prefix
        # The memory fallback kicks in if Redis becomes unreachable
        # after startup; without it, a flaky Redis turns into a
        # 5xx storm.
        self._fallback = fallback

    def _key(self, subject: str) -> str:
        return f"{self.key_prefix}{subject}"

    async def check(self, subject: str) -> RateDecision:
        now = time.time()
        window_start = now - self.window_s
        key = self._key(subject)
        # Unique member so concurrent writes in the same millisecond
        # don't collapse — ZADD NX with a salt.
        member = f"{now:.6f}:{threading.get_ident()}"

        try:
            pipe = self._r.pipeline()
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zadd(key, {member: now})
            pipe.zcard(key)
            # Refresh TTL so a subject that stops hitting us eventually
            # disappears from Redis memory. 2× window is conservative.
            pipe.expire(key, int(self.window_s * 2) + 1)
            results = await pipe.execute()
        except Exception as exc:  # noqa: BLE001 — we absolutely must not raise
            # Treat Redis trouble as a degraded signal: fall through
            # to the memory fallback, warn once per minute.
            log.warning(
                "rate limit redis check failed (%s: %s) — falling back to memory",
                type(exc).__name__,
                exc,
            )
            if self._fallback is not None:
                decision = await self._fallback.check(subject)
                decision.backend = "memory_fallback"
                return decision
            return RateDecision(
                allowed=True,
                remaining=self.limit,
                retry_after_s=0.0,
                subject=subject,
                backend="redis_degraded",
            )

        count = int(results[2])
        if count > self.limit:
            # We already added — remove the offender so we don't cap
            # the bucket at limit+1 and so the window reflects real
            # allowed traffic.
            try:
                await self._r.zrem(key, member)
            except Exception:  # noqa: BLE001
                pass
            retry_after = self.window_s  # conservative
            return RateDecision(
                allowed=False,
                remaining=0,
                retry_after_s=retry_after,
                subject=subject,
                backend=self.backend,
            )
        return RateDecision(
            allowed=True,
            remaining=max(0, self.limit - count),
            retry_after_s=0.0,
            subject=subject,
            backend=self.backend,
        )


# ── Factory + identity helper ──────────────────────────────────────────


def _build_memory_limiter() -> MemoryRateLimiter:
    from app.config import (
        RATE_LIMIT_PER_MINUTE,
        RATE_WINDOW_S,
        RATE_PRUNE_MAX_IPS,
        RATE_PRUNE_IDLE_MULTIPLIER,
    )

    return MemoryRateLimiter(
        limit=RATE_LIMIT_PER_MINUTE,
        window_s=RATE_WINDOW_S,
        max_subjects=RATE_PRUNE_MAX_IPS,
        idle_multiplier=RATE_PRUNE_IDLE_MULTIPLIER,
    )


_SINGLETON: RateLimiter | None = None
_SINGLETON_LOCK = threading.Lock()


def get_rate_limiter() -> RateLimiter:
    """Return a process-wide rate limiter, created on first call.

    The limiter is cached. Tests that need a clean limiter call
    :func:`reset_rate_limiter` first.
    """
    global _SINGLETON
    if _SINGLETON is not None:
        return _SINGLETON

    from app.config import (
        RATE_LIMIT_BACKEND,
        RATE_LIMIT_REDIS_KEY_PREFIX,
        REDIS_URL,
        RATE_LIMIT_PER_MINUTE,
        RATE_WINDOW_S,
    )

    with _SINGLETON_LOCK:
        if _SINGLETON is not None:
            return _SINGLETON

        backend = (RATE_LIMIT_BACKEND or "memory").lower()

        if backend == "redis":
            if not REDIS_URL:
                log.warning(
                    "RATE_LIMIT_BACKEND=redis but REDIS_URL is unset — "
                    "falling back to memory"
                )
                _SINGLETON = _build_memory_limiter()
                return _SINGLETON
            try:
                # Import lazily so ``redis`` is only required when
                # actually selected — keeps local dev and the test
                # matrix slim.
                import redis.asyncio as aioredis  # type: ignore
            except ImportError:
                log.warning(
                    "RATE_LIMIT_BACKEND=redis but redis library is not "
                    "installed — falling back to memory. Install with "
                    "`pip install redis>=5`."
                )
                _SINGLETON = _build_memory_limiter()
                return _SINGLETON

            client = aioredis.from_url(
                REDIS_URL, encoding="utf-8", decode_responses=True
            )
            fallback = _build_memory_limiter()
            _SINGLETON = RedisRateLimiter(
                redis_client=client,
                limit=RATE_LIMIT_PER_MINUTE,
                window_s=RATE_WINDOW_S,
                key_prefix=RATE_LIMIT_REDIS_KEY_PREFIX,
                fallback=fallback,
            )
            log.info(
                "Rate limiter: redis backend @ %s (prefix=%r)",
                REDIS_URL,
                RATE_LIMIT_REDIS_KEY_PREFIX,
            )
        else:
            _SINGLETON = _build_memory_limiter()
            log.info(
                "Rate limiter: memory backend "
                "(limit=%d/win=%.0fs)",
                RATE_LIMIT_PER_MINUTE,
                RATE_WINDOW_S,
            )
        return _SINGLETON


def reset_rate_limiter() -> None:
    """Drop the cached singleton. Used by tests and config hot-reloads."""
    global _SINGLETON
    with _SINGLETON_LOCK:
        _SINGLETON = None


def api_key_id(api_key: str) -> str:
    """Opaque, stable, low-entropy-safe id derived from the raw key.

    We never want to log or label-metric the raw key. A truncated
    SHA-256 gives a stable per-key bucket while keeping the actual
    secret out of Redis/Prometheus/logs. ``hmac`` isn't strictly
    needed here — a plain digest is fine for identity — but using it
    keeps the ``hmac`` module as the only place we touch the raw key.
    """
    if not api_key:
        return ""
    digest = hmac.new(b"rate-limit-id", api_key.encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:16]


def derive_subject(
    *,
    client_ip: str,
    raw_api_key: str | None,
    identity_mode: str,
) -> str:
    """Pick the rate-limit subject for a single request.

    See ``RATE_LIMIT_IDENTITY`` in config for the modes.
    """
    ip = (client_ip or "unknown").strip() or "unknown"
    key = raw_api_key or ""
    mode = (identity_mode or "ip").lower()
    if mode == "api_key":
        return f"k:{api_key_id(key)}" if key else f"anon:{ip}"
    if mode == "api_key_or_ip":
        return f"k:{api_key_id(key)}" if key else f"ip:{ip}"
    # Default: ip
    return f"ip:{ip}"
