"""Retrieval configuration: chunking, BM25, web search, reranking tuning."""

import os

from app.config.core import _safe_int, _safe_float

# Retrieval chunk limits
CURATED_MAX_CHUNKS = _safe_int("CURATED_MAX_CHUNKS", "12")
SCENARIO_MAX_CHUNKS = _safe_int("SCENARIO_MAX_CHUNKS", "50")

# IDF-weighted BM25 tuning
BM25_TOP_IDF = _safe_int("BM25_TOP_IDF", "12")
BM25_MUST_TERMS = _safe_int("BM25_MUST_TERMS", "2")

# Selective synonym expansion
SYNONYM_ANCHOR_THRESHOLD = _safe_float("SYNONYM_ANCHOR_THRESHOLD", "0.6")

# Objective evaluation limits
MAX_OBJ_PER_COUNTRY = _safe_int("MAX_OBJ_PER_COUNTRY", "15")
MIN_CONFIDENCE = _safe_float("MIN_CONFIDENCE", "0.4")

# Retrieval timeouts
CURATED_TIMEOUT_S = _safe_float("CURATED_TIMEOUT_S", "4.0")
WEB_TIMEOUT_S = _safe_float("WEB_TIMEOUT_S", "6.0")

# Web search tuning
MAX_WEB_QUERIES = _safe_int("MAX_WEB_QUERIES", "5")
EXA_MAX_RESULTS = _safe_int("EXA_MAX_RESULTS", "12")
CHAT_WEB_TIMEOUT_S = _safe_float("CHAT_WEB_TIMEOUT_S", "9.0")

# Exa API budget per scenario — hard cap on total search() calls.
# Prevents credit exhaustion during benchmark runs.
# Default 6 = cascade main (1-3) + 2-3 supplementary. No objective-aware overflow.
EXA_MAX_CALLS_PER_SCENARIO = _safe_int("EXA_MAX_CALLS_PER_SCENARIO", "6")

# Reranking provider
RERANK_PROVIDER = os.getenv("RERANK_PROVIDER", "openai").lower().strip()
COHERE_API_KEY = os.getenv("COHERE_API_KEY", "")

# Job orchestration
JOB_REUSE_TTL_S = _safe_float("JOB_REUSE_TTL_S", "3600")
JOB_CLEANUP_TTL_S = _safe_float("JOB_CLEANUP_TTL_S", "604800")  # 7 days
