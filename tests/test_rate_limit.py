"""Phase 6 — rate-limit backend abstraction.

Coverage:
  * MemoryRateLimiter — allows under limit, blocks over, sliding window,
    prune policy.
  * Identity helper — IP vs api-key-id vs combined; raw key never leaks.
  * Factory — picks memory by default; Redis path degrades cleanly when
    the library is missing or ``REDIS_URL`` is empty.
  * RedisRateLimiter — check() never raises when Redis throws; falls back
    to the memory limiter attached to it.
  * Middleware headers — on 429, ``Retry-After`` is set; on 200, the
    ``X-RateLimit-Remaining`` + ``X-RateLimit-Backend`` headers are set.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.rate_limit import (
    MemoryRateLimiter,
    RedisRateLimiter,
    api_key_id,
    derive_subject,
    get_rate_limiter,
    reset_rate_limiter,
)


# ── MemoryRateLimiter behaviour ────────────────────────────────────────


@pytest.mark.asyncio
async def test_memory_limiter_allows_under_budget():
    rl = MemoryRateLimiter(limit=3, window_s=60.0, max_subjects=10, idle_multiplier=2.0)
    for _ in range(3):
        d = await rl.check("ip:1.2.3.4")
        assert d.allowed is True
    d = await rl.check("ip:1.2.3.4")
    assert d.allowed is False
    # Fresh subject is independent of the blocked one.
    d2 = await rl.check("ip:9.9.9.9")
    assert d2.allowed is True


@pytest.mark.asyncio
async def test_memory_limiter_reports_retry_after_positive():
    rl = MemoryRateLimiter(limit=1, window_s=60.0, max_subjects=10, idle_multiplier=2.0)
    await rl.check("s")
    denied = await rl.check("s")
    assert denied.allowed is False
    assert denied.retry_after_s > 0.0
    assert denied.remaining == 0


@pytest.mark.asyncio
async def test_memory_limiter_expires_stale_hits_via_window(monkeypatch):
    """Monkey-patch ``time.time`` so we don't actually sleep for the
    window to roll over."""
    rl = MemoryRateLimiter(limit=1, window_s=1.0, max_subjects=10, idle_multiplier=2.0)

    t = [1000.0]

    def fake_time():
        return t[0]

    monkeypatch.setattr("app.rate_limit.time.time", fake_time)

    d1 = await rl.check("s")
    assert d1.allowed
    d2 = await rl.check("s")
    assert not d2.allowed

    # Advance the clock past the window — the old hit should roll off.
    t[0] += 5.0
    d3 = await rl.check("s")
    assert d3.allowed


@pytest.mark.asyncio
async def test_memory_limiter_prune_caps_subject_count(monkeypatch):
    """A steady churn of unique subjects must not leak memory — once we
    exceed ``max_subjects`` the limiter must drop LRU entries."""
    rl = MemoryRateLimiter(
        limit=10, window_s=60.0, max_subjects=5, idle_multiplier=0.001
    )
    # Force the pruner onto a fresh clock so the time-pressure branch
    # engages immediately.
    monkeypatch.setattr("app.rate_limit.time.time", lambda: 1_000_000.0)
    for i in range(20):
        await rl.check(f"s{i}")
    # After a round of pruning with idle_multiplier≈0, every subject is
    # "stale" on the next call — so we expect well under the 20 we fed in.
    assert len(rl._counters) <= 5


# ── Identity helper ────────────────────────────────────────────────────


def test_api_key_id_is_stable_and_hides_raw_key():
    k = "sk-sometopsecret"
    a = api_key_id(k)
    b = api_key_id(k)
    assert a == b
    assert len(a) == 16
    # Raw key must not be recoverable from the id.
    assert k not in a
    # Different keys → different ids.
    assert api_key_id("sk-otherkey") != a


def test_api_key_id_empty_for_empty_input():
    assert api_key_id("") == ""
    assert api_key_id(None) == ""


def test_derive_subject_modes():
    # ip (default)
    assert derive_subject(
        client_ip="1.1.1.1", raw_api_key="sk-abc", identity_mode="ip"
    ) == "ip:1.1.1.1"
    # api_key — present
    sub = derive_subject(
        client_ip="1.1.1.1", raw_api_key="sk-abc", identity_mode="api_key"
    )
    assert sub.startswith("k:")
    # api_key — absent falls back to anon:ip (so anonymous traffic shares
    # a bucket that can't swamp a real key)
    assert derive_subject(
        client_ip="1.1.1.1", raw_api_key="", identity_mode="api_key"
    ) == "anon:1.1.1.1"
    # api_key_or_ip — present
    assert derive_subject(
        client_ip="1.1.1.1", raw_api_key="sk-abc", identity_mode="api_key_or_ip"
    ).startswith("k:")
    # api_key_or_ip — absent
    assert derive_subject(
        client_ip="1.1.1.1", raw_api_key="", identity_mode="api_key_or_ip"
    ) == "ip:1.1.1.1"


# ── Factory defaults + fallback ────────────────────────────────────────


def test_factory_defaults_to_memory():
    reset_rate_limiter()
    with patch("app.config.RATE_LIMIT_BACKEND", "memory"):
        rl = get_rate_limiter()
    assert rl.backend == "memory"


def test_factory_redis_without_url_falls_back_to_memory():
    reset_rate_limiter()
    with patch("app.config.RATE_LIMIT_BACKEND", "redis"):
        with patch("app.config.REDIS_URL", ""):
            rl = get_rate_limiter()
    assert rl.backend == "memory"


def test_factory_redis_missing_library_falls_back_to_memory():
    """If ``redis`` isn't installed, the factory must degrade rather than
    ImportError at startup. We simulate by forcing the import to raise."""
    reset_rate_limiter()
    import builtins

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "redis.asyncio" or name == "redis":
            raise ImportError("simulated missing redis lib")
        return real_import(name, *args, **kwargs)

    with patch("app.config.RATE_LIMIT_BACKEND", "redis"):
        with patch("app.config.REDIS_URL", "redis://does-not-matter"):
            with patch.object(builtins, "__import__", blocked):
                rl = get_rate_limiter()
    assert rl.backend == "memory"


# ── RedisRateLimiter — degrade-to-memory on pipeline error ────────────


class _ExplodingPipeline:
    def __init__(self):
        self._calls = []

    def zremrangebyscore(self, *a, **kw):
        self._calls.append(("zrem", a))
        return self

    def zadd(self, *a, **kw):
        self._calls.append(("zadd", a))
        return self

    def zcard(self, *a, **kw):
        self._calls.append(("zcard", a))
        return self

    def expire(self, *a, **kw):
        self._calls.append(("expire", a))
        return self

    async def execute(self):
        raise ConnectionError("redis is down")


class _ExplodingRedis:
    def pipeline(self):
        return _ExplodingPipeline()

    async def zrem(self, *a, **kw):
        return 0


@pytest.mark.asyncio
async def test_redis_limiter_falls_back_to_memory_on_error():
    fallback = MemoryRateLimiter(
        limit=2, window_s=60.0, max_subjects=10, idle_multiplier=2.0
    )
    rl = RedisRateLimiter(
        redis_client=_ExplodingRedis(),
        limit=2,
        window_s=60.0,
        key_prefix="t:",
        fallback=fallback,
    )
    d = await rl.check("sub-1")
    assert d.allowed
    assert d.backend == "memory_fallback"


@pytest.mark.asyncio
async def test_redis_limiter_without_fallback_never_raises():
    rl = RedisRateLimiter(
        redis_client=_ExplodingRedis(),
        limit=2,
        window_s=60.0,
        key_prefix="t:",
        fallback=None,
    )
    d = await rl.check("sub-1")
    # Degraded-but-allowed signal; the middleware treats it as "let
    # traffic through while observability alerts fire".
    assert d.allowed
    assert d.backend == "redis_degraded"


# ── Middleware integration: headers ────────────────────────────────────


def _make_rate_limited_app(limit: int = 2) -> FastAPI:
    """Minimal app that reuses the real middleware + a tiny handler."""
    from app.middleware import auth_and_rate_limit

    app = FastAPI()
    # Tight limits so the test hits the 429 branch quickly.
    reset_rate_limiter()
    with patch("app.config.RATE_LIMIT_PER_MINUTE", limit):
        with patch("app.config.RATE_WINDOW_S", 60.0):
            get_rate_limiter()

    app.middleware("http")(auth_and_rate_limit)

    @app.get("/echo")
    async def echo():
        return {"ok": True}

    return app


def test_middleware_sets_rate_limit_headers_on_success():
    app = _make_rate_limited_app(limit=3)
    with patch("app.middleware.API_KEY", ""):  # disable auth for the test
        with TestClient(app) as client:
            r = client.get("/echo")
            assert r.status_code == 200
            assert "X-RateLimit-Remaining" in r.headers
            assert r.headers.get("X-RateLimit-Backend") in (
                "memory",
                "memory_fallback",
            )
            assert "X-Request-ID" in r.headers


def test_middleware_returns_429_with_retry_after_when_over_limit():
    app = _make_rate_limited_app(limit=2)
    with patch("app.middleware.API_KEY", ""):
        with TestClient(app) as client:
            client.get("/echo")
            client.get("/echo")
            r = client.get("/echo")
    assert r.status_code == 429
    assert "Retry-After" in r.headers
    body = r.json()
    assert body["detail"].startswith("Rate limit exceeded")
    assert "retry_after_s" in body
