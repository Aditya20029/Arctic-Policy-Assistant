"""
Prometheus metrics for the Arctic Policy Intelligence Engine.

Provides low-cardinality counters, histograms, and gauges for
system-level observability (request latency, LLM costs, cache
performance, retrieval quality).  Langfuse handles LLM-level
tracing; these metrics cover infra health and performance baselines.
"""

import contextvars
import logging
import subprocess
import time
from contextlib import contextmanager
from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    Info,
)

log = logging.getLogger(__name__)

# ── Histogram buckets (ms → seconds) ──
_LATENCY_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    30.0,
    60.0,
)

# ── HTTP request metrics ──

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["endpoint", "status_class"],
)

HTTP_REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["endpoint"],
    buckets=_LATENCY_BUCKETS,
)

REQUESTS_IN_FLIGHT = Gauge(
    "requests_in_flight",
    "Number of HTTP requests currently being processed",
)

# ── LLM metrics ──

LLM_CALLS_TOTAL = Counter(
    "llm_calls_total",
    "Total LLM API calls",
    ["model", "stage"],  # stage: see app.llm.cost_tracker.Stage
)

LLM_TOKENS_TOTAL = Counter(
    "llm_tokens_total",
    "Total LLM tokens consumed",
    ["model", "direction", "stage"],  # direction = "input" | "output"
)

LLM_LATENCY = Histogram(
    "llm_latency_seconds",
    "LLM call duration in seconds",
    ["model"],
    buckets=_LATENCY_BUCKETS,
)

# ── Cost observability ──

LLM_COST_USD_TOTAL = Counter(
    "llm_cost_usd_total",
    "Cumulative LLM API cost in USD (monotonic, multiply by 1e6 for micro-dollars)",
    ["model", "stage"],
)

LLM_DAILY_COST_USD = Gauge(
    "llm_daily_cost_usd",
    "LLM API cost in USD for the current UTC day (resets at midnight)",
)

LLM_COST_THRESHOLD_EXCEEDED = Counter(
    "llm_cost_threshold_exceeded_total",
    "Number of times the daily cost threshold was exceeded",
)

EVIDENCE_TRUNCATIONS_TOTAL = Counter(
    "evidence_truncations_total",
    "Number of times evidence chunks were dropped to fit token budget",
)

# ── Cache metrics ──

CACHE_HITS_TOTAL = Counter(
    "cache_hits_total",
    "Cache hits",
    ["layer"],  # layer = "response"
)

CACHE_MISSES_TOTAL = Counter(
    "cache_misses_total",
    "Cache misses",
    ["layer"],
)

# ── Retrieval metrics ──
# Labels kept deliberately low-cardinality:
#   path   ∈ {chat, scenario}
#   lane   ∈ {curated, web, rerank, total}
#   status ∈ {ok, degraded, error}
# That's 2×4×3 = 24 series per histogram at the widest — well within budget.

RETRIEVAL_LATENCY = Histogram(
    "retrieval_latency_seconds",
    "Retrieval latency by path and lane",
    ["path", "lane", "status"],
    buckets=_LATENCY_BUCKETS,
)

RETRIEVAL_CHUNKS_RETURNED = Histogram(
    "retrieval_chunks_returned",
    "Chunks returned per retrieval call",
    ["path", "lane"],
    buckets=(0, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 100),
)

RETRIEVAL_SOURCES_RETURNED = Histogram(
    "retrieval_sources_returned",
    "Unique sources returned per retrieval call",
    ["path", "lane"],
    buckets=(0, 1, 2, 3, 5, 8, 10, 15, 20, 30),
)

RETRIEVAL_EMPTY_TOTAL = Counter(
    "retrieval_empty_total",
    "Retrieval calls that returned zero chunks",
    ["path", "lane"],
)

RETRIEVAL_RESCUE_TOTAL = Counter(
    "retrieval_rescue_total",
    "Rescue or fallback events triggered during/after retrieval",
    ["path", "kind"],  # kind: web_fallback, legal_anchor, verifier, corrective, re_search
)

CITATION_FAILURE_TOTAL = Counter(
    "citation_failure_total",
    "Citation-validation failures downstream of retrieval",
    ["path", "kind"],  # kind: phantom, schema_rejection, parse_error
)

# ── Job metrics ──

ACTIVE_JOBS = Gauge(
    "active_jobs",
    "Number of currently running scenario jobs",
)

# ── Corpus metrics ──

CORPUS_CHUNKS_TOTAL = Gauge(
    "corpus_chunks_total",
    "Total number of chunks in the corpus",
)

CORPUS_SOURCES_TOTAL = Gauge(
    "corpus_sources_total",
    "Total number of sources in the corpus",
)

CACHE_ENTRIES = Gauge(
    "cache_entries",
    "Number of entries in the response cache",
)

# ── Build info ──

BUILD_INFO = Info(
    "build",
    "Build metadata",
)


def init_build_info(version: str = "1.0.0"):
    """Set build info gauge once at startup."""
    git_sha = "unknown"
    try:
        git_sha = (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            .decode()
            .strip()
        )
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        # Not in a git checkout, git not installed, or timed out — build info
        # just loses the SHA; not worth failing startup over.
        log.debug("build_info: git sha lookup skipped: %s", exc)
    BUILD_INFO.info({"version": version, "git_sha": git_sha})


# ── Helpers ──


def status_class(status_code: int) -> str:
    """Map HTTP status code to bucket label."""
    if status_code < 200:
        return "1xx"
    elif status_code < 300:
        return "2xx"
    elif status_code < 400:
        return "3xx"
    elif status_code < 500:
        return "4xx"
    return "5xx"


def route_label(request) -> str:
    """Extract the templated route path, or '__unknown__' for unmatched routes."""
    route = request.scope.get("route")
    if route and hasattr(route, "path"):
        return route.path
    return "__unknown__"


# ── Retrieval observability helpers ───────────────────────────────────
# Thin wrappers so individual retriever call sites don't need to carry
# Prometheus imports or worry about labelling discipline.

# Per-request path tag. Chat/scenario handlers set it at entry so any
# retriever invoked downstream inherits the correct label without every
# signature growing a ``path`` kwarg. Default ``unknown`` means we see
# unambiguous data when a caller forgets to set it.
_PATH_CONTEXT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "retrieval_path", default="unknown"
)

_ALLOWED_PATHS = frozenset({"chat", "scenario", "unknown"})
_ALLOWED_LANES = frozenset({"curated", "web", "rerank", "total"})


def set_retrieval_path(path: str) -> object:
    """Set the per-request retrieval path tag. Returns a token the caller
    can pass to ``reset_retrieval_path`` to restore the previous value."""
    if path not in _ALLOWED_PATHS:
        path = "unknown"
    return _PATH_CONTEXT.set(path)


def reset_retrieval_path(token) -> None:
    try:
        _PATH_CONTEXT.reset(token)
    except (ValueError, LookupError):
        pass


def current_retrieval_path() -> str:
    return _PATH_CONTEXT.get()


def _chunks_and_sources(pack) -> tuple[int, int]:
    try:
        chunks = len(getattr(pack, "chunks", []) or [])
        src_ids = {
            getattr(c, "source_id", None)
            for c in (getattr(pack, "chunks", []) or [])
        }
        src_ids.discard(None)
        return chunks, len(src_ids)
    except (AttributeError, TypeError):
        return 0, 0


def record_retrieval(
    lane: str,
    latency_s: float,
    pack=None,
    *,
    path: str | None = None,
    status: str = "ok",
) -> None:
    """Record a single retrieval lane's outcome.

    ``path`` defaults to the contextvar set by ``set_retrieval_path`` so
    retrievers don't need the label threaded through their signatures.
    ``status`` ∈ {ok, degraded, error}; ``degraded`` is for partial
    failures (e.g. web returned empty but didn't raise) so the latency
    histogram still captures the time we spent trying.
    """
    p = path or current_retrieval_path()
    if p not in _ALLOWED_PATHS:
        p = "unknown"
    if lane not in _ALLOWED_LANES:
        lane = "total"
    if status not in {"ok", "degraded", "error"}:
        status = "error"

    RETRIEVAL_LATENCY.labels(path=p, lane=lane, status=status).observe(
        max(0.0, float(latency_s))
    )

    if pack is not None:
        chunks, sources = _chunks_and_sources(pack)
        RETRIEVAL_CHUNKS_RETURNED.labels(path=p, lane=lane).observe(chunks)
        RETRIEVAL_SOURCES_RETURNED.labels(path=p, lane=lane).observe(sources)
        if chunks == 0:
            RETRIEVAL_EMPTY_TOTAL.labels(path=p, lane=lane).inc()


def record_rescue(kind: str, *, path: str | None = None) -> None:
    """Count a rescue/fallback event. Keep ``kind`` values in a small set."""
    p = path or current_retrieval_path()
    if p not in _ALLOWED_PATHS:
        p = "unknown"
    RETRIEVAL_RESCUE_TOTAL.labels(path=p, kind=kind).inc()


def record_citation_failure(kind: str, *, path: str | None = None) -> None:
    p = path or current_retrieval_path()
    if p not in _ALLOWED_PATHS:
        p = "unknown"
    CITATION_FAILURE_TOTAL.labels(path=p, kind=kind).inc()


def observe_lane_sync(lane: str):
    """Decorator — time a sync retrieval function and record metrics.

    The wrapped function must return an EvidencePack-like object (has
    ``chunks`` iterable) so chunks/sources counts can be read.
    Exceptions are re-raised after latency is recorded with status=error.
    """
    def _decorator(fn):
        def _wrapper(*args, **kwargs):
            t0 = time.time()
            try:
                pack = fn(*args, **kwargs)
            except Exception:
                record_retrieval(lane, time.time() - t0, pack=None, status="error")
                raise
            record_retrieval(lane, time.time() - t0, pack=pack, status="ok")
            return pack

        _wrapper.__name__ = getattr(fn, "__name__", "wrapped")
        _wrapper.__doc__ = fn.__doc__
        _wrapper.__wrapped__ = fn
        return _wrapper

    return _decorator


def observe_lane_async(lane: str):
    """Async counterpart of ``observe_lane_sync``."""
    def _decorator(fn):
        async def _wrapper(*args, **kwargs):
            t0 = time.time()
            try:
                pack = await fn(*args, **kwargs)
            except Exception:
                record_retrieval(lane, time.time() - t0, pack=None, status="error")
                raise
            record_retrieval(lane, time.time() - t0, pack=pack, status="ok")
            return pack

        _wrapper.__name__ = getattr(fn, "__name__", "wrapped")
        _wrapper.__doc__ = fn.__doc__
        _wrapper.__wrapped__ = fn
        return _wrapper

    return _decorator


@contextmanager
def observe_retrieval_lane(lane: str, *, path: str | None = None):
    """Context manager that times a block and records the result.

    Usage::

        with observe_retrieval_lane("curated") as obs:
            pack = curated_retrieve(...)
            obs["pack"] = pack

    Status becomes "error" on exception, "ok" otherwise — callers can
    override via ``obs["status"] = "degraded"``.
    """
    state = {"pack": None, "status": "ok"}
    t0 = time.time()
    try:
        yield state
    except Exception:
        elapsed = time.time() - t0
        record_retrieval(lane, elapsed, pack=state.get("pack"), path=path, status="error")
        raise
    else:
        elapsed = time.time() - t0
        record_retrieval(
            lane,
            elapsed,
            pack=state.get("pack"),
            path=path,
            status=state.get("status", "ok"),
        )
