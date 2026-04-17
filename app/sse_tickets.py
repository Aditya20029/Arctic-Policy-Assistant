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

# The signing secret is intentionally decoupled from API_KEY: rotating one
# should not invalidate the other, and a leaked API_KEY must not let an
# attacker forge SSE tickets. Operators running multiple workers MUST set
# SSE_TICKET_SECRET explicitly so tickets minted by one worker verify in
# another; the random fallback is per-process.
_env_secret = os.getenv("SSE_TICKET_SECRET")
if not _env_secret:
    logging.getLogger(__name__).warning(
        "SSE_TICKET_SECRET not set — using a random per-process secret. "
        "Tickets will not verify across workers/restarts. "
        "Set SSE_TICKET_SECRET in production."
    )
_TICKET_SECRET = (_env_secret or secrets.token_urlsafe(32)).encode("utf-8")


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
