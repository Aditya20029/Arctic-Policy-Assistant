"""Shared module-level state for FastAPI routers.

Extracted from app/main.py to avoid circular imports when routers
need access to cross-cutting state (latency tracking, request context,
rate limiting).  Import from here instead of app.main.
"""

import collections
import contextvars
import threading

# ── Latency tracking (legacy ring-buffer, supplements Prometheus) ──
_LATENCY_BUFFER_SIZE = 200
_latency_buffer: collections.deque[float] = collections.deque(
    maxlen=_LATENCY_BUFFER_SIZE
)
_latency_lock = threading.Lock()


def _record_latency(ms: float) -> dict:
    """Record latency to legacy buffer. Returns p50/p95 snapshot."""
    with _latency_lock:
        _latency_buffer.append(ms)
        if len(_latency_buffer) < 5:
            return {
                "p50_ms": round(ms),
                "p95_ms": round(ms),
                "sample_size": len(_latency_buffer),
            }
        sorted_buf = sorted(_latency_buffer)
        n = len(sorted_buf)
        p50 = sorted_buf[n // 2]
        p95 = sorted_buf[int(n * 0.95)]
        return {"p50_ms": round(p50), "p95_ms": round(p95), "sample_size": n}


# ── Per-request context ──
_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default=""
)

# ── Rate limiting state ──
_rate_counters: dict[str, list[float]] = {}  # IP -> list of request timestamps
_rate_lock = threading.Lock()  # Protects _rate_counters from concurrent access
