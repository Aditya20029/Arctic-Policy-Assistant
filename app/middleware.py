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
    RATE_LIMIT_PER_MINUTE,
    RATE_WINDOW_S,
    RATE_PRUNE_MAX_IPS,
    RATE_PRUNE_IDLE_MULTIPLIER,
)
from app.main_shared import (
    _request_id_var,
    _rate_counters,
    _rate_lock,
    _rate_last_prune,
)
from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION,
    REQUESTS_IN_FLIGHT,
    status_class,
    route_label,
)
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

    # Skip auth/rate-limit for health, static, docs, metrics, and CORS preflight
    if (
        path in ("/", "/health", "/docs", "/openapi.json", "/redoc")
        or path.startswith("/static")
        or path.startswith("/metrics")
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

    # Rate limiting (per IP, sliding window)
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    with _rate_lock:
        if client_ip not in _rate_counters:
            _rate_counters[client_ip] = []
        _rate_counters[client_ip] = [
            t for t in _rate_counters[client_ip] if now - t < RATE_WINDOW_S
        ]
        if len(_rate_counters[client_ip]) >= RATE_LIMIT_PER_MINUTE:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": f"Rate limit exceeded ({RATE_LIMIT_PER_MINUTE}/min). Try again shortly.",
                    "request_id": req_id,
                },
            )
        _rate_counters[client_ip].append(now)

        # Prune stale IPs. Trigger on EITHER size pressure OR a periodic
        # interval — the size-only check let memory grow unbounded when an
        # attacker rotated through more than RATE_PRUNE_MAX_IPS unique IPs
        # within RATE_WINDOW_S * RATE_PRUNE_IDLE_MULTIPLIER, since none of
        # them ever became "stale" before the next batch arrived.
        _PRUNE_INTERVAL_S = 60.0
        size_pressure = len(_rate_counters) > RATE_PRUNE_MAX_IPS
        time_pressure = (now - _rate_last_prune[0]) > _PRUNE_INTERVAL_S
        if size_pressure or time_pressure:
            prune_threshold = RATE_WINDOW_S * RATE_PRUNE_IDLE_MULTIPLIER
            stale = [
                ip
                for ip, ts in _rate_counters.items()
                if not ts or (now - ts[-1]) > prune_threshold
            ]
            for ip in stale:
                del _rate_counters[ip]
            # Hard cap: if every IP is "active" and we're still over budget,
            # drop the least-recently-used entries. Better to forget some
            # rate-limit history than to OOM the process.
            if len(_rate_counters) > RATE_PRUNE_MAX_IPS:
                overflow = len(_rate_counters) - RATE_PRUNE_MAX_IPS
                lru = sorted(
                    _rate_counters.items(), key=lambda kv: kv[1][-1] if kv[1] else 0
                )
                for ip, _ in lru[:overflow]:
                    del _rate_counters[ip]
            _rate_last_prune[0] = now

    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response
