"""Configuration package — split into focused submodules.

All symbols are re-exported here so ``from app.config import X`` continues
to work without changing any existing import site.

Submodules:
    core           — env helpers, API keys, file paths, auth, logging
    llm            — model names, token budgets, reasoning efforts, timeouts
    retrieval      — chunk limits, BM25, web search, reranking tuning
    authority      — tier classification, sub-tier weights, TieredAllowlist
    normalization  — country names, question normalization
"""

# ── core ──
from app.config.core import (  # noqa: F401
    must_env,
    _safe_int,
    _safe_float,
    _validate_path,
    OPENAI_API_KEY,
    EXA_API_KEY,
    ALLOWLIST_PATH,
    SOURCE_REGISTRY_PATH,
    CURATED_DB_PATH,
    OPS_DB_PATH,
    DEMO_RUNS_PATH,
    API_KEY,
    METRICS_REQUIRE_API_KEY,
    ENVIRONMENT,
    RATE_LIMIT_PER_MINUTE,
    RATE_WINDOW_S,
    RATE_PRUNE_MAX_IPS,
    RATE_PRUNE_IDLE_MULTIPLIER,
    RATE_LIMIT_BACKEND,
    RATE_LIMIT_IDENTITY,
    RATE_LIMIT_REDIS_KEY_PREFIX,
    REDIS_URL,
    LOG_LEVEL,
    DEMO_MODE,
    LANGFUSE_SECRET_KEY,
    LANGFUSE_PUBLIC_KEY,
    LANGFUSE_BASE_URL,
    LANGFUSE_ENABLED,
    SESSION_TTL_S,
    MAX_SESSIONS,
    MAX_PROVENANCE_CITATIONS,
)

# ── llm ──
from app.config.llm import (  # noqa: F401
    ANSWER_MODEL,
    VERIFY_MODEL,
    ESCALATE_MODEL,
    PARSER_MODEL,
    EVALUATOR_MODEL,
    COMPOSER_MODEL,
    SYNTHESIS_MODEL,
    MAX_ANSWER_OUTPUT_TOKENS,
    MAX_VERIFY_OUTPUT_TOKENS,
    ANSWER_REASONING_EFFORT,
    VERIFY_REASONING_EFFORT,
    EVALUATOR_REASONING_EFFORT,
    COMPOSER_REASONING_EFFORT,
    ANSWER_TIMEOUT_S,
    VERIFY_TIMEOUT_S,
    SCENARIO_TIMEOUT_S,
    EVAL_TIMEOUT_S,
    EVAL_CONCURRENCY,
    EVAL_BATCH_SIZE,
    CLAIM_AUDIT_TIMEOUT_S,
    DAILY_COST_ALERT_USD,
    REQUEST_COST_LIMIT_USD,
    DAILY_COST_LIMIT_USD,
    EVIDENCE_FIRST_ENABLED,
    EVIDENCE_FIRST_TIER1A_THRESHOLD,
    EVIDENCE_FIRST_MIN_CHUNKS,
    EVIDENCE_FIRST_MIN_ASSERTIONS,
    EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN,
    LEGAL_ANCHOR_GATE_ENABLED,
    LEGAL_ANCHOR_GATE_MIN,
    WEB_RETRIEVAL_ENABLED,
    CONFLICT_SNIFF_TIMEOUT_S,
    RERANKER_TIMEOUT_S,
    EVIDENCE_SUMMARY_TIMEOUT_S,
    REPORT_REWRITE_TIMEOUT_S,
    CB_FAILURE_THRESHOLD,
    CB_RESET_TIMEOUT_S,
)

# ── retrieval ──
from app.config.retrieval import (  # noqa: F401
    CURATED_MAX_CHUNKS,
    SCENARIO_MAX_CHUNKS,
    BM25_TOP_IDF,
    BM25_MUST_TERMS,
    SYNONYM_ANCHOR_THRESHOLD,
    MAX_OBJ_PER_COUNTRY,
    MIN_CONFIDENCE,
    CURATED_TIMEOUT_S,
    WEB_TIMEOUT_S,
    MAX_WEB_QUERIES,
    EXA_MAX_RESULTS,
    EXA_MAX_CALLS_PER_SCENARIO,
    CHAT_WEB_TIMEOUT_S,
    RERANK_PROVIDER,
    COHERE_API_KEY,
    JOB_REUSE_TTL_S,
    JOB_DEDUPE_ENABLED,
    JOB_CLEANUP_TTL_S,
    RRF_K,
    EMBED_DIM,
    FAISS_NPROBE,
    DEDUP_SIMILARITY_THRESHOLD,
    CHAT_EXA_BUDGET,
    RETRIEVAL_PLAN_TIMEOUT_S,
    WEB_DILUTION_MIN_CURATED_DENSITY,
    WEB_DILUTION_MAX_DROP,
    DEDUP_TEXT_CAP,
)

# ── authority ──
from app.config.authority import (  # noqa: F401
    TIER_1A_DOC_TYPES,
    _SUB_TIER_WEIGHTS,
    TieredAllowlist,
    load_tiered_allowlist,
    load_allowlist_domains,
    classify_binding_status,
)

# ── normalization ──
from app.config.normalization import (  # noqa: F401
    VALID_COUNTRIES,
    COUNTRY_NORMALIZATION,
    normalize_country,
    normalize_question,
)

# ── Proxy for mutable module-level cache variables ──
# Tests access cfg._tiered_cache directly to force cache reloads.
# We proxy reads/writes through to the authority submodule so mutations
# propagate correctly.
import app.config.authority as _authority_mod  # noqa: E402


def __getattr__(name: str):
    if name in ("_tiered_cache", "_tiered_cache_mtime", "_allowlist_lock"):
        return getattr(_authority_mod, name)
    raise AttributeError(f"module 'app.config' has no attribute {name!r}")


def __setattr__(name: str, value):  # type: ignore[override]
    if name in ("_tiered_cache", "_tiered_cache_mtime"):
        setattr(_authority_mod, name, value)
        return
    # Fall through to normal module attribute setting
    import sys

    sys.modules[__name__].__dict__[name] = value
