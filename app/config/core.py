"""Core configuration: env helpers, API keys, paths, auth, environment."""

import os
import logging as _cfg_log

from dotenv import load_dotenv

load_dotenv()


def must_env(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing env var: {name}")
    return v


def _safe_int(name: str, default: str) -> int:
    raw = os.getenv(name, default)
    try:
        return int(raw)
    except (ValueError, TypeError):
        raise RuntimeError(f"Invalid integer for {name}: {raw!r}")


def _safe_float(name: str, default: str) -> float:
    raw = os.getenv(name, default)
    try:
        return float(raw)
    except (ValueError, TypeError):
        raise RuntimeError(f"Invalid float for {name}: {raw!r}")


def _validate_path(name: str, path: str) -> str:
    """Validate file paths from environment are within the project directory."""
    resolved = os.path.abspath(path)
    project_root = os.path.abspath(
        os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    )
    if not resolved.startswith(project_root):
        raise RuntimeError(
            f"{name} path resolves outside project directory: {resolved!r}. "
            f"Must be within {project_root!r}"
        )
    return resolved


# Lazy: validated at first LLM/embedding call, not at import time.
# This allows scripts (eval, ingestion) to import config without requiring the key.
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# Exa.ai web search
EXA_API_KEY = os.getenv("EXA_API_KEY", "")

# Warn (don't crash) if web-search key is missing — web search is optional.
_ws_warned = False
if not EXA_API_KEY:
    _cfg_log.getLogger(__name__).warning(
        "EXA_API_KEY is not set — web search will be unavailable"
    )
    _ws_warned = True

# File paths
ALLOWLIST_PATH = _validate_path(
    "ALLOWLIST_PATH", os.getenv("ALLOWLIST_PATH", "data/allowlist_domains.yaml")
)
SOURCE_REGISTRY_PATH = _validate_path(
    "SOURCE_REGISTRY_PATH",
    os.getenv("SOURCE_REGISTRY_PATH", "data/source_registry.csv"),
)
CURATED_DB_PATH = _validate_path(
    "CURATED_DB_PATH", os.getenv("CURATED_DB_PATH", "data/curated.db")
)
OPS_DB_PATH = _validate_path("OPS_DB_PATH", os.getenv("OPS_DB_PATH", "data/ops.db"))
DEMO_RUNS_PATH = os.getenv("DEMO_RUNS_PATH", "data/demo_runs")

# Auth & rate limiting
API_KEY = os.getenv("API_KEY", "")  # Empty = no auth required (dev mode)

# ``/metrics`` defaults to unauthenticated because Prometheus scrapers
# don't carry API keys. Flip to ``true`` in deployments that expose the
# backend directly to the internet; you'll also need to configure
# Prometheus with the scrape header
# (``authorization: x-api-key <KEY>`` via ``scrape_configs.*.bearer_token``
# or ``headers``). The safer default is to keep ``/metrics`` behind a
# network policy / reverse proxy (see RUNBOOK §13).
METRICS_REQUIRE_API_KEY = os.getenv(
    "METRICS_REQUIRE_API_KEY", "false"
).strip().lower() in ("true", "1", "yes")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
if not API_KEY:
    if ENVIRONMENT in ("production", "prod", "staging"):
        raise RuntimeError(
            "API_KEY is required in production/staging. "
            "Set API_KEY env var to a strong secret before deploying."
        )
    _cfg_log.getLogger(__name__).warning(
        "API_KEY not set — authentication is disabled. Set API_KEY env var for production."
    )
RATE_LIMIT_PER_MINUTE = _safe_int("RATE_LIMIT_PER_MINUTE", "300")
RATE_WINDOW_S = _safe_float("RATE_WINDOW_S", "60.0")
RATE_PRUNE_MAX_IPS = _safe_int("RATE_PRUNE_MAX_IPS", "50")
RATE_PRUNE_IDLE_MULTIPLIER = _safe_float("RATE_PRUNE_IDLE_MULTIPLIER", "5.0")

# ── Rate-limit backend (Phase 6) ──
# ``memory``: per-process sliding window — fine for single-node dev or a
# single-replica deployment. Resets when the process restarts.
# ``redis``: shared sliding window across replicas. Requires REDIS_URL.
# If Redis is configured but unreachable, the middleware degrades to
# memory with a warning rather than dropping traffic.
RATE_LIMIT_BACKEND = os.getenv("RATE_LIMIT_BACKEND", "memory").strip().lower()
REDIS_URL = os.getenv("REDIS_URL", "")
RATE_LIMIT_REDIS_KEY_PREFIX = os.getenv("RATE_LIMIT_REDIS_KEY_PREFIX", "ratelimit:")

# ``ip`` (default) — one bucket per client IP.
# ``api_key`` — one bucket per API key id (from the x-api-key header).
#               IP-only requests with no key share a single bucket.
# ``api_key_or_ip`` — use api-key id when present, fall back to IP.
# Keeping IP as default preserves current behaviour; prod deployments
# that issue per-tenant keys should switch to ``api_key_or_ip``.
RATE_LIMIT_IDENTITY = os.getenv("RATE_LIMIT_IDENTITY", "ip").strip().lower()

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Operational toggles
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() in ("true", "1", "yes")

# ── Langfuse LLM Observability ──
LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_BASE_URL = (
    os.getenv("LANGFUSE_BASE_URL")
    or os.getenv("LANGFUSE_HOST")
    or "https://us.cloud.langfuse.com"
)
LANGFUSE_ENABLED = os.getenv("LANGFUSE_ENABLED", "false").lower() in (
    "true",
    "1",
    "yes",
)

# ── Session and cache configuration ──
SESSION_TTL_S = _safe_int("SESSION_TTL_S", "600")
MAX_SESSIONS = _safe_int("MAX_SESSIONS", "200")
MAX_PROVENANCE_CITATIONS = _safe_int("MAX_PROVENANCE_CITATIONS", "8")
