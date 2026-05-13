"""HTTP middleware — auth, rate limiting, and Prometheus metrics.

Extracted from app/main.py to reduce module size and improve separation
of concerns. The FastAPI app registers these via add_middleware or
@app.middleware("http") in main.py.
"""

import hmac
import re
import time
import uuid
from collections.abc import Callable

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from app.config import (
    API_KEY,
    METRICS_REQUIRE_API_KEY,
    RATE_LIMIT_IDENTITY,
    # Re-exported for legacy test fixtures that patch
    # ``app.middleware.RATE_LIMIT_PER_MINUTE`` directly.
    RATE_LIMIT_PER_MINUTE,  # noqa: F401
)
from app.main_shared import _request_id_var
from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION,
    REQUESTS_IN_FLIGHT,
    status_class,
    route_label,
)
from app.rate_limit import derive_subject, get_rate_limiter
from app.sse_tickets import verify_ticket

# Path pattern for the SSE stream endpoint, matched to extract job_id and
# accept a short-lived ticket instead of the raw API key.
_SSE_STREAM_RE = re.compile(r"^/scenario/jobs/([^/]+)/stream$")


async def prometheus_metrics_middleware(
    request: Request, call_next: Callable
) -> Response:
    """Record request count, duration, and in-flight gauge for Prometheus."""
    if request.url.path.startswith("/metrics"):
        return await call_next(request)

    REQUESTS_IN_FLIGHT.inc()
    start = time.monotonic()
    try:
        response = await call_next(request)
        elapsed = time.monotonic() - start
        endpoint = route_label(request)
        sc = status_class(response.status_code)
        HTTP_REQUESTS_TOTAL.labels(endpoint=endpoint, status_class=sc).inc()
        HTTP_REQUEST_DURATION.labels(endpoint=endpoint).observe(elapsed)
        return response
    except Exception:
        elapsed = time.monotonic() - start
        endpoint = route_label(request)
        HTTP_REQUESTS_TOTAL.labels(endpoint=endpoint, status_class="5xx").inc()
        HTTP_REQUEST_DURATION.labels(endpoint=endpoint).observe(elapsed)
        raise
    finally:
        REQUESTS_IN_FLIGHT.dec()


async def auth_and_rate_limit(request: Request, call_next: Callable) -> Response:
    """Authenticate via x-api-key header and enforce per-IP rate limiting."""
    req_id = uuid.uuid4().hex[:12]
    _request_id_var.set(req_id)

    path = request.url.path

    # Skip auth/rate-limit for health, static, docs, and CORS preflight.
    # /health/ready must stay unauthenticated so K8s/ECS readiness probes can
    # reach it without carrying credentials; /health/detail stays authenticated
    # because it exposes model IDs and corpus counts.
    #
    # ``/metrics`` is bypassed by default (Prometheus scrapes don't carry an
    # API key). Deployments that expose the backend directly to the public
    # internet should set ``METRICS_REQUIRE_API_KEY=true`` AND configure the
    # scraper to send the header — see RUNBOOK §13.
    _metrics_public = path.startswith("/metrics") and not METRICS_REQUIRE_API_KEY
    if (
        path in ("/", "/health", "/health/ready", "/docs", "/openapi.json", "/redoc")
        or path.startswith("/static")
        or _metrics_public
    ):
        return await call_next(request)
    if request.method == "OPTIONS":
        return await call_next(request)

    # API Key auth (if API_KEY is set)
    if API_KEY:
        header_key = request.headers.get("x-api-key", "")
        authorized = bool(
            header_key and hmac.compare_digest(header_key, API_KEY)
        )

        # SSE streams cannot carry custom headers from EventSource. Accept a
        # short-lived HMAC ticket (scoped to a specific job_id) instead of
        # the raw API_KEY on the URL. This keeps credentials out of logs,
        # browser history, and referer headers.
        if not authorized:
            sse_match = _SSE_STREAM_RE.match(path)
            if sse_match:
                ticket = request.query_params.get("ticket", "")
                if ticket and verify_ticket(ticket, sse_match.group(1)):
                    authorized = True

        if not authorized:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "Invalid or missing API key. Set x-api-key header.",
                    "request_id": req_id,
                },
            )

    # Rate limiting — picks backend (memory | redis) per config. Subject
    # defaults to client IP but can be flipped to the hashed API key id
    # via RATE_LIMIT_IDENTITY.
    client_ip = request.client.host if request.client else "unknown"
    subject = derive_subject(
        client_ip=client_ip,
        raw_api_key=request.headers.get("x-api-key", ""),
        identity_mode=RATE_LIMIT_IDENTITY,
    )
    decision = await get_rate_limiter().check(subject)
    if not decision.allowed:
        # Conform to RFC 6585 / 7231 by emitting a Retry-After header so
        # well-behaved clients back off instead of hot-looping.
        headers = {"Retry-After": str(max(1, int(decision.retry_after_s)))}
        return JSONResponse(
            status_code=429,
            headers=headers,
            content={
                "detail": "Rate limit exceeded. Try again shortly.",
                "request_id": req_id,
                "retry_after_s": round(decision.retry_after_s, 3),
            },
        )

    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    # Expose remaining budget so clients can self-throttle instead of
    # guessing. Cheap header, bounded-cardinality value.
    response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
    response.headers["X-RateLimit-Backend"] = decision.backend
    return response
