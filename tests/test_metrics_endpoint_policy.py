"""Phase 5 — /metrics endpoint auth is controlled by METRICS_REQUIRE_API_KEY.

Default (false) matches Prometheus scraping conventions: the backend
trusts its private network. Set ``METRICS_REQUIRE_API_KEY=true`` when
exposing the backend directly to the public internet; the scraper then
has to carry ``x-api-key``.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def middleware_app():
    """Minimal FastAPI app that uses the real auth+rate-limit middleware.

    We mount a stub for /metrics (the prometheus_client ASGI app is an
    unrelated dep to test; we just want to observe the gate).
    """
    from app.middleware import auth_and_rate_limit

    app = FastAPI()

    @app.get("/metrics")
    async def _metrics():
        return {"ok": True}

    @app.get("/chat")
    async def _chat():
        return {"ok": True}

    app.middleware("http")(auth_and_rate_limit)
    return app


def test_metrics_public_by_default(middleware_app):
    from app.rate_limit import reset_rate_limiter

    reset_rate_limiter()
    with patch("app.middleware.API_KEY", "secret"):
        with patch("app.middleware.METRICS_REQUIRE_API_KEY", False):
            with TestClient(middleware_app) as c:
                r = c.get("/metrics")  # no x-api-key
    assert r.status_code == 200, (
        f"/metrics must stay unauthenticated by default — Prometheus "
        f"scrapers don't carry the header. Got {r.status_code}: {r.text!r}"
    )


def test_metrics_authed_when_flag_is_true(middleware_app):
    from app.rate_limit import reset_rate_limiter

    reset_rate_limiter()
    with patch("app.middleware.API_KEY", "secret"):
        with patch("app.middleware.METRICS_REQUIRE_API_KEY", True):
            with TestClient(middleware_app) as c:
                unauth = c.get("/metrics")  # no x-api-key
                authed = c.get("/metrics", headers={"x-api-key": "secret"})
    assert unauth.status_code == 401, (
        f"With METRICS_REQUIRE_API_KEY=true, /metrics must require the key; "
        f"got {unauth.status_code}"
    )
    assert authed.status_code == 200


def test_other_auth_endpoints_unaffected(middleware_app):
    """Flipping the metrics flag must not relax auth anywhere else."""
    from app.rate_limit import reset_rate_limiter

    reset_rate_limiter()
    with patch("app.middleware.API_KEY", "secret"):
        with patch("app.middleware.METRICS_REQUIRE_API_KEY", False):
            with TestClient(middleware_app) as c:
                r = c.get("/chat")  # still needs API key
    assert r.status_code == 401


def test_config_surface_is_stable():
    """Regression guard: the config symbol + env var name are the
    contract documented in RUNBOOK §13. A rename would silently break
    ops runbooks."""
    from app.config import METRICS_REQUIRE_API_KEY  # noqa: F401
    import app.middleware as mw

    assert hasattr(mw, "METRICS_REQUIRE_API_KEY")
