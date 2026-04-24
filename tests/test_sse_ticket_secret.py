"""SSE ticket-secret hard-fail in production.

Without this guard a multi-worker prod deployment silently breaks SSE
auth: each worker generates a different random secret, so a ticket
minted on worker A never verifies on worker B. The bug manifests as
"live status sometimes loads, sometimes doesn't" rather than an obvious
failure — exactly the class of silent degradation this check exists to
prevent.
"""

from __future__ import annotations

import pytest


def test_prod_without_secret_raises():
    from app.sse_tickets import _resolve_ticket_secret

    for env in ("production", "prod", "staging", "PRODUCTION"):
        with pytest.raises(RuntimeError, match="SSE_TICKET_SECRET is required"):
            _resolve_ticket_secret(None, env)


def test_prod_with_empty_secret_raises():
    """Empty string must be treated the same as missing — not as "I
    explicitly set an empty secret"."""
    from app.sse_tickets import _resolve_ticket_secret

    with pytest.raises(RuntimeError):
        _resolve_ticket_secret("", "production")


def test_prod_with_secret_accepts():
    from app.sse_tickets import _resolve_ticket_secret

    got = _resolve_ticket_secret("my-strong-secret", "production")
    assert got == b"my-strong-secret"


def test_dev_without_secret_falls_back_with_warning(caplog):
    """Dev environments get a WARNING + random per-process secret. The
    warning has to fire so a developer sees the misconfiguration before
    they deploy."""
    from app.sse_tickets import _resolve_ticket_secret

    import logging

    with caplog.at_level(logging.WARNING, logger="app.sse_tickets"):
        got = _resolve_ticket_secret(None, "development")
    assert isinstance(got, bytes) and len(got) > 10
    assert any("SSE_TICKET_SECRET not set" in r.message for r in caplog.records)


def test_dev_with_secret_accepts():
    from app.sse_tickets import _resolve_ticket_secret

    got = _resolve_ticket_secret("dev-secret", "development")
    assert got == b"dev-secret"


def test_unknown_environment_treated_as_non_prod():
    """An unrecognized ENVIRONMENT value must not bypass the guard by
    accident — but it also shouldn't hard-fail. Fall back to dev
    behaviour so a misspelled env var doesn't DOS startup."""
    from app.sse_tickets import _resolve_ticket_secret

    got = _resolve_ticket_secret(None, "preview")
    assert isinstance(got, bytes)


def test_mint_verify_still_works_after_refactor():
    """Regression guard: the ticket flow itself must not have broken
    when we extracted the secret resolver."""
    from app.sse_tickets import mint_ticket, verify_ticket

    ticket = mint_ticket("job-xyz")
    assert verify_ticket(ticket, "job-xyz") is True
    assert verify_ticket(ticket, "different-job") is False
    assert verify_ticket("bogus", "job-xyz") is False
