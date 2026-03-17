"""
Prometheus metrics for the Arctic Policy Intelligence Engine.

Provides low-cardinality counters, histograms, and gauges for
system-level observability (request latency, LLM costs, cache
performance, retrieval quality).  Langfuse handles LLM-level
tracing; these metrics cover infra health and performance baselines.
"""

import subprocess
from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    Info,
)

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
    ["model"],
)

LLM_TOKENS_TOTAL = Counter(
    "llm_tokens_total",
    "Total LLM tokens consumed",
    ["model", "direction"],  # direction = "input" | "output"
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
    ["model"],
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

RETRIEVAL_LATENCY = Histogram(
    "retrieval_latency_seconds",
    "Retrieval latency by lane",
    ["lane"],  # lane = "bm25" | "vector" | "web"
    buckets=_LATENCY_BUCKETS,
)

RETRIEVAL_K_RETURNED = Histogram(
    "retrieval_k_returned",
    "Number of chunks returned per retrieval call",
    ["lane"],
    buckets=(0, 1, 2, 3, 5, 8, 10, 12, 15, 20, 25, 50),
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
    except Exception:
        pass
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
