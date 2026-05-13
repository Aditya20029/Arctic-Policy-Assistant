"""Phase 2 — readiness endpoint.

Tests the three overall states (ok / degraded / error) without hitting any
real external API. Each component probe is exercised via temp SQLite DBs
and env patches.
"""

import os
import sqlite3
import tempfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    # Import late so module-level config reads respect any env patches the
    # test wraps the fixture in.
    from app.main import app

    return TestClient(app)


# ── Shape tests ───────────────────────────────────────────────────────


def test_readiness_returns_structured_components(client):
    r = client.get("/health/ready")
    assert r.status_code in (200, 503)
    body = r.json()
    assert set(body.keys()) == {"status", "components"}
    # Every required component probe must be present in every response.
    for key in (
        "curated_db",
        "vector_index",
        "ops_db",
        "openai_api",
        "web_provider",
    ):
        assert key in body["components"], f"missing component: {key}"
        assert "status" in body["components"][key]


def test_readiness_does_not_ping_openai(client):
    """Readiness must never make a live API call — it just checks key shape.
    A surprise network call on a K8s readiness probe would burn quota at
    several-per-second frequencies.

    We enforce this structurally: patch ``get_openai_client`` to raise on
    call. A compliant readiness probe never touches it.
    """
    from unittest.mock import MagicMock

    raising = MagicMock(side_effect=RuntimeError("readiness should not ping openai"))
    with patch("app.llm.client.get_openai_client", raising):
        r = client.get("/health/ready")
    # Probe must complete (200 or 503) without triggering the sentinel.
    assert r.status_code in (200, 503)
    raising.assert_not_called()


# ── Error-state tests (503) ───────────────────────────────────────────


def test_readiness_error_when_openai_key_missing(client):
    with patch("app.routers.health.OPENAI_API_KEY", ""):
        r = client.get("/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "error"
    assert body["components"]["openai_api"]["status"] == "error"
    assert body["components"]["openai_api"]["reason"] == "missing"


def test_readiness_error_when_openai_key_malformed(client):
    with patch("app.routers.health.OPENAI_API_KEY", "not-a-real-key"):
        r = client.get("/health/ready")
    assert r.status_code == 503
    assert r.json()["components"]["openai_api"]["reason"] == "malformed"


def test_readiness_error_when_curated_db_missing(client):
    with patch("app.routers.health.CURATED_DB_PATH", "/tmp/does-not-exist.db"):
        r = client.get("/health/ready")
    body = r.json()
    assert body["components"]["curated_db"]["status"] == "error"
    assert body["components"]["curated_db"]["reason"] == "missing_file"


# ── Degraded-state tests (still 200) ──────────────────────────────────


def test_readiness_degraded_when_embeddings_empty(client):
    """Empty chunk_embeddings table → BM25-only retrieval → degraded, not error."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        db_path = tf.name
    try:
        con = sqlite3.connect(db_path)
        con.executescript(
            """
            CREATE TABLE sources (source_id TEXT PRIMARY KEY);
            INSERT INTO sources VALUES ('C0000000001');
            CREATE TABLE chunk_embeddings (chunk_id TEXT PRIMARY KEY);
            """
        )
        con.commit()
        con.close()

        with patch("app.routers.health.CURATED_DB_PATH", db_path):
            r = client.get("/health/ready")
        body = r.json()
        assert r.status_code == 200
        assert body["status"] == "degraded"
        assert body["components"]["vector_index"]["status"] == "degraded"
        assert body["components"]["vector_index"]["reason"] == "empty_embeddings"
        assert body["components"]["curated_db"]["status"] == "ok"
    finally:
        os.unlink(db_path)


def test_readiness_degraded_when_web_enabled_but_no_key(client):
    with patch("app.routers.health.WEB_RETRIEVAL_ENABLED", True):
        with patch("app.routers.health.EXA_API_KEY", ""):
            r = client.get("/health/ready")
    body = r.json()
    wp = body["components"]["web_provider"]
    assert wp["status"] == "degraded"
    assert wp["reason"] == "missing_key"


def test_readiness_marks_web_disabled_when_flag_off(client):
    with patch("app.routers.health.WEB_RETRIEVAL_ENABLED", False):
        r = client.get("/health/ready")
    wp = r.json()["components"]["web_provider"]
    assert wp["status"] == "disabled"


# ── Happy path ────────────────────────────────────────────────────────


def test_readiness_ok_when_all_green(client):
    """Smoke test with the real dev DB + the dev OPENAI_API_KEY. Skipped if
    the key is missing or starts with 'test-' (CI-smoke environments)."""
    from app.config import OPENAI_API_KEY, CURATED_DB_PATH

    if not OPENAI_API_KEY or not OPENAI_API_KEY.startswith("sk-"):
        pytest.skip("no real OPENAI_API_KEY in env — dev-only smoke")
    if not os.path.exists(CURATED_DB_PATH):
        pytest.skip("curated.db not present in this environment")

    r = client.get("/health/ready")
    body = r.json()
    # Allow degraded if embeddings or web key isn't configured — we're just
    # asserting the probe doesn't crash or error in a normal dev setup.
    assert body["status"] in ("ok", "degraded")
    assert body["components"]["curated_db"]["status"] in ("ok", "degraded")
    assert body["components"]["openai_api"]["status"] == "ok"


# ── Light-touch check on /health unaffected ──────────────────────────


def test_health_still_lightweight(client):
    """/health must stay fast and not run the readiness probes."""
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    # /health returns only ``status`` (plus ``degraded`` flag if key missing).
    # It must NOT include component detail — that's /health/ready's job.
    assert "components" not in body
