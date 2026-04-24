"""`/chat` error body must redact raw exception text in prod.

``str(e)[:200]`` on an uncaught crash can surface file paths, DB paths,
or other internal state. In prod we downgrade to ``error_type`` +
``request_id`` only; the full trace still goes to the server log.
"""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient


def _auth_headers() -> dict:
    """Match the TEST_API_KEY conftest patches so the request clears the
    auth middleware."""
    from tests.conftest import TEST_API_KEY

    return {"x-api-key": TEST_API_KEY}


def _send_broken_chat(client: TestClient) -> dict:
    return client.post(
        "/chat",
        json={"question": "trigger", "use_web": False},
        headers=_auth_headers(),
    ).json()


def test_chat_error_body_omits_raw_exception_in_prod():
    """Patch ``_chat_inner`` to raise a message containing a secret-ish
    path and confirm it never reaches the response."""
    import app.main as main_mod

    async def _exploding_inner(req, t_start):
        raise RuntimeError("DB at /var/lib/secret/curated.db is locked")

    # The module reads ``_is_production`` as a closure at request time,
    # so patching in-place flips behaviour for a single test cleanly.
    with (
        patch.object(main_mod, "_is_production", True),
        patch.object(main_mod, "_chat_inner", _exploding_inner),
    ):
        with TestClient(main_mod.app) as client:
            body = _send_broken_chat(client)

    assert body["status"] == "error"
    diag = body["diagnostics"]
    # Redacted: no raw exception text in the prod branch.
    assert "error" not in diag
    assert diag["error_type"] == "RuntimeError"
    # The sensitive-looking path must not have leaked anywhere.
    assert "/var/lib/secret" not in str(body)


def test_chat_error_body_keeps_raw_exception_in_dev():
    """Dev/local needs the error string to debug. Make sure we still
    provide it when ``_is_production`` is False."""
    import app.main as main_mod

    async def _exploding_inner(req, t_start):
        raise RuntimeError("this is the dev-visible message")

    with (
        patch.object(main_mod, "_is_production", False),
        patch.object(main_mod, "_chat_inner", _exploding_inner),
    ):
        with TestClient(main_mod.app) as client:
            resp = client.post(
                "/chat",
                json={"question": "trigger", "use_web": False},
                headers=_auth_headers(),
            )
    body = resp.json()
    assert "diagnostics" in body, f"unexpected shape (status={resp.status_code}): {body}"
    diag = body["diagnostics"]
    assert diag["error_type"] == "RuntimeError"
    assert "this is the dev-visible message" in diag["error"]
