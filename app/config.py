import os
import yaml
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


OPENAI_API_KEY = must_env("OPENAI_API_KEY")

# Web search provider selection: "exa" (default) or "tavily"
WEB_SEARCH_PROVIDER = os.getenv("WEB_SEARCH_PROVIDER", "exa").lower().strip()

# Exa.ai (required if WEB_SEARCH_PROVIDER=exa)
EXA_API_KEY = os.getenv("EXA_API_KEY", "")

# Tavily (required if WEB_SEARCH_PROVIDER=tavily)
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")

if WEB_SEARCH_PROVIDER == "exa" and not EXA_API_KEY:
    raise RuntimeError("WEB_SEARCH_PROVIDER=exa but EXA_API_KEY is not set")
if WEB_SEARCH_PROVIDER == "tavily" and not TAVILY_API_KEY:
    raise RuntimeError("WEB_SEARCH_PROVIDER=tavily but TAVILY_API_KEY is not set")

ALLOWLIST_PATH = os.getenv("ALLOWLIST_PATH", "data/allowlist_domains.yaml")
SOURCE_REGISTRY_PATH = os.getenv("SOURCE_REGISTRY_PATH", "data/source_registry.csv")
CURATED_DB_PATH = os.getenv("CURATED_DB_PATH", "data/curated.db")

ANSWER_MODEL = os.getenv("ANSWER_MODEL", "gpt-5-mini")
VERIFY_MODEL = os.getenv("VERIFY_MODEL", "gpt-5-nano")
ESCALATE_MODEL = os.getenv("ESCALATE_MODEL", "gpt-5.1-chat-latest")

# Scenario pipeline models
PARSER_MODEL = os.getenv("PARSER_MODEL", "gpt-5-nano")
EVALUATOR_MODEL = os.getenv("EVALUATOR_MODEL", "gpt-5-mini")
COMPOSER_MODEL = os.getenv("COMPOSER_MODEL", "gpt-5-mini")

MAX_ANSWER_OUTPUT_TOKENS = _safe_int("MAX_ANSWER_OUTPUT_TOKENS", "1200")
MAX_VERIFY_OUTPUT_TOKENS = _safe_int("MAX_VERIFY_OUTPUT_TOKENS", "600")

ANSWER_REASONING_EFFORT = os.getenv("ANSWER_REASONING_EFFORT", "medium")
VERIFY_REASONING_EFFORT = os.getenv("VERIFY_REASONING_EFFORT", "minimal")
EVALUATOR_REASONING_EFFORT = os.getenv("EVALUATOR_REASONING_EFFORT", "medium")
COMPOSER_REASONING_EFFORT = os.getenv("COMPOSER_REASONING_EFFORT", "medium")

CURATED_TIMEOUT_S = _safe_float("CURATED_TIMEOUT_S", "2.0")
WEB_TIMEOUT_S = _safe_float("WEB_TIMEOUT_S", "6.0")
ANSWER_TIMEOUT_S = _safe_float("ANSWER_TIMEOUT_S", "30.0")
VERIFY_TIMEOUT_S = _safe_float("VERIFY_TIMEOUT_S", "10.0")
SCENARIO_TIMEOUT_S = _safe_float("SCENARIO_TIMEOUT_S", "300.0")
EVAL_TIMEOUT_S = _safe_float("EVAL_TIMEOUT_S", "180.0")
EVAL_CONCURRENCY = _safe_int("EVAL_CONCURRENCY", "3")

# Auth & rate limiting
API_KEY = os.getenv("API_KEY", "")  # Empty = no auth required (dev mode)
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
if not API_KEY:
    import logging as _cfg_log
    if ENVIRONMENT in ("production", "prod", "staging"):
        raise RuntimeError(
            "API_KEY is required in production/staging. "
            "Set API_KEY env var to a strong secret before deploying."
        )
    _cfg_log.getLogger(__name__).warning(
        "API_KEY not set — authentication is disabled. Set API_KEY env var for production."
    )
RATE_LIMIT_PER_MINUTE = _safe_int("RATE_LIMIT_PER_MINUTE", "30")

# Feature flags (operational toggles)
RERANK_ENABLED = os.getenv("RERANK_ENABLED", "true").lower() in ("true", "1", "yes")
QUERY_ROUTING_ENABLED = os.getenv("QUERY_ROUTING_ENABLED", "true").lower() in ("true", "1", "yes")
METADATA_FILTER_ENABLED = os.getenv("METADATA_FILTER_ENABLED", "true").lower() in ("true", "1", "yes")
AUTHORITY_FIRST_ENABLED = os.getenv("AUTHORITY_FIRST_ENABLED", "true").lower() in ("true", "1", "yes")
DUAL_PROFILE_ENABLED = os.getenv("DUAL_PROFILE_ENABLED", "true").lower() in ("true", "1", "yes")
CLAIM_AUDIT_ENABLED = os.getenv("CLAIM_AUDIT_ENABLED", "true").lower() in ("true", "1", "yes")
CLAIM_AUDIT_TIMEOUT_S = _safe_float("CLAIM_AUDIT_TIMEOUT_S", "12.0")
EVAL_BATCH_SIZE = _safe_int("EVAL_BATCH_SIZE", "4")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Retrieval tuning
CURATED_MAX_CHUNKS = _safe_int("CURATED_MAX_CHUNKS", "12")
SCENARIO_MAX_CHUNKS = _safe_int("SCENARIO_MAX_CHUNKS", "20")
MAX_OBJ_PER_COUNTRY = _safe_int("MAX_OBJ_PER_COUNTRY", "10")
MIN_CONFIDENCE = _safe_float("MIN_CONFIDENCE", "0.4")

MAX_WEB_QUERIES = _safe_int("MAX_WEB_QUERIES", "3")

# Web search tuning — Exa.ai
EXA_MAX_RESULTS = _safe_int("EXA_MAX_RESULTS", "12")

# Web search tuning — Tavily
TAVILY_MAX_RESULTS = _safe_int("TAVILY_MAX_RESULTS", "8")
TAVILY_EXTRACT_TIMEOUT_S = _safe_float("TAVILY_EXTRACT_TIMEOUT_S", "25.0")

# ── Langfuse LLM Observability ──
LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_BASE_URL = os.getenv("LANGFUSE_BASE_URL", os.getenv("LANGFUSE_HOST", "https://us.cloud.langfuse.com"))
LANGFUSE_ENABLED = os.getenv("LANGFUSE_ENABLED", "true").lower() in ("true", "1", "yes")


_allowlist_cache: list[str] | None = None
_allowlist_cache_mtime: float = 0.0
_allowlist_lock = __import__("threading").Lock()


def load_allowlist_domains() -> list[str]:
    """Load domain allowlist from YAML, cached until the file changes (by mtime). Thread-safe."""
    global _allowlist_cache, _allowlist_cache_mtime

    if not os.path.exists(ALLOWLIST_PATH):
        return []

    try:
        current_mtime = os.path.getmtime(ALLOWLIST_PATH)
    except OSError:
        current_mtime = 0.0

    with _allowlist_lock:
        # Return cached if file hasn't changed
        if _allowlist_cache is not None and current_mtime == _allowlist_cache_mtime:
            return _allowlist_cache

        with open(ALLOWLIST_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        domains = data.get("domains") or []
        result = [d.strip().lower() for d in domains if isinstance(d, str) and d.strip()]

        _allowlist_cache = result
        _allowlist_cache_mtime = current_mtime
        return result


# ── Shared country normalization (single source of truth) ──
VALID_COUNTRIES = {"US", "Russia", "Norway", "Denmark", "Sweden", "Finland", "Iceland", "Canada", "China", "UK"}

COUNTRY_NORMALIZATION: dict[str, str] = {
    "united states": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US",
    "america": "US", "american": "US", "us navy": "US", "us government": "US",
    "russian federation": "Russia", "russian": "Russia", "moscow": "Russia",
    "kingdom of denmark": "Denmark", "denmark (greenland)": "Denmark",
    "greenland": "Denmark", "danish": "Denmark", "greenlandic": "Denmark",
    "faroe islands": "Denmark", "faroese": "Denmark",
    "people's republic of china": "China", "prc": "China",
    "chinese": "China", "beijing": "China",
    "norwegian": "Norway", "oslo": "Norway",
    "canadian": "Canada", "ottawa": "Canada",
    "swedish": "Sweden", "stockholm": "Sweden",
    "finnish": "Finland", "helsinki": "Finland",
    "icelandic": "Iceland", "reykjavik": "Iceland",
    "united kingdom": "UK", "britain": "UK", "british": "UK",
}


def normalize_country(name: str) -> str | None:
    """Normalize a country name to its canonical form. Returns None if unrecognized."""
    stripped = name.strip()
    if stripped in VALID_COUNTRIES:
        return stripped
    key = stripped.lower()
    norm = COUNTRY_NORMALIZATION.get(key)
    if norm:
        return norm
    # Handle parenthetical variants like "Denmark (Greenland)"
    base = key.split("(")[0].strip().split("/")[0].strip()
    return COUNTRY_NORMALIZATION.get(base)


import re as _re

# Trailing punctuation/whitespace that should NOT change retrieval or LLM behavior
_TRAILING_PUNCT = _re.compile(r'[\s?.!,;:]+$')
# Collapse multiple spaces
_MULTI_SPACE = _re.compile(r'\s{2,}')


def normalize_question(text: str) -> str:
    """Normalize a user question so trivial variations produce identical retrieval+LLM behavior.

    - Strips leading/trailing whitespace
    - Removes trailing punctuation (?.!,;:) that changes FTS/embedding results
    - Collapses multiple spaces
    - Preserves original casing (important for acronyms like FONOP, NSR, UNCLOS)

    Examples:
        "What is US policy?"  -> "What is US policy"
        "What is US policy."  -> "What is US policy"
        "What is US policy"   -> "What is US policy"
        "  US  FONOP  policy??" -> "US FONOP policy"
    """
    q = text.strip()
    q = _TRAILING_PUNCT.sub('', q)
    q = _MULTI_SPACE.sub(' ', q)
    return q.strip()
