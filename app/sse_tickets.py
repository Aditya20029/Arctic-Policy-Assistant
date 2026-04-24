"""Short-lived HMAC-signed tickets for SSE streams.

EventSource in the browser cannot attach custom headers, which would normally
force the API key into the URL as a query parameter. URL query params leak
into browser history, HAR files, proxy logs, and referer headers — so exposing
the raw API_KEY there is unsafe.

Instead: a client with valid API_KEY calls POST /scenario/jobs/{job_id}/stream-ticket
(normal header auth), gets back a short-lived HMAC token scoped to that job_id,
and passes the ticket — not the API key — on the SSE URL.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import time

TICKET_TTL_SECONDS = 300  # 5 minutes is plenty for an SSE handshake

_PRODLIKE_ENVIRONMENTS = frozenset({"production", "prod", "staging"})


def _resolve_ticket_secret(
    env_secret: str | None, environment: str
) -> bytes:
    """Resolve the SSE ticket signing secret.

    * Prod/staging without an explicit secret raises — matches the
      ``API_KEY`` guard in ``app/config/core.py``. A random per-process
      fallback silently breaks SSE auth across replicas.
    * Dev/test falls back to a process-local random secret with a
      WARNING so operators still see the misconfiguration.

    Extracted into a pure function so tests can exercise both branches
    without re-importing the module.
    """
    if env_secret:
        return env_secret.encode("utf-8")

    if environment.lower() in _PRODLIKE_ENVIRONMENTS:
        raise RuntimeError(
            "SSE_TICKET_SECRET is required in production/staging. "
            "A per-process random fallback would break SSE auth across "
            "replicas. Generate a value and set the env var: "
            "python -c 'import secrets; print(secrets.token_urlsafe(32))'"
        )

    logging.getLogger(__name__).warning(
        "SSE_TICKET_SECRET not set — using a random per-process secret. "
        "Tickets will not verify across workers/restarts. "
        "Set SSE_TICKET_SECRET in production."
    )
    return secrets.token_urlsafe(32).encode("utf-8")


# The signing secret is intentionally decoupled from API_KEY: rotating one
# should not invalidate the other, and a leaked API_KEY must not let an
# attacker forge SSE tickets.
_TICKET_SECRET = _resolve_ticket_secret(
    os.getenv("SSE_TICKET_SECRET"),
    os.getenv("ENVIRONMENT", "development"),
)


def mint_ticket(job_id: str) -> str:
    """Return a base64url-encoded `<exp>.<sig>` ticket tied to job_id."""
    expires_at = int(time.time()) + TICKET_TTL_SECONDS
    payload = f"{job_id}.{expires_at}".encode("utf-8")
    sig = hmac.new(_TICKET_SECRET, payload, hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{expires_at}.{sig_b64}"


def verify_ticket(ticket: str, job_id: str) -> bool:
    """True iff ticket was minted for job_id and has not expired."""
    if not ticket or "." not in ticket:
        return False
    try:
        exp_str, sig_b64 = ticket.split(".", 1)
        expires_at = int(exp_str)
    except (ValueError, TypeError):
        return False
    if expires_at < int(time.time()):
        return False
    payload = f"{job_id}.{expires_at}".encode("utf-8")
    expected = hmac.new(_TICKET_SECRET, payload, hashlib.sha256).digest()
    pad = "=" * (-len(sig_b64) % 4)
    try:
        provided = base64.urlsafe_b64decode(sig_b64 + pad)
    except Exception:
        return False
    return hmac.compare_digest(expected, provided)
