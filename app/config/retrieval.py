"""Retrieval configuration: chunking, BM25, web search, reranking tuning.

Tuning methodology (March 2026 baseline):
  - RRF weights tuned via nDCG@5 sweep on 25-scenario eval corpus
  - Pre-gate thresholds validated by false-positive/negative rate on 100 scenarios
  - Chunk limits and timeouts set empirically for 95th-percentile latency targets
  - FAISS nprobe=10 gives ~95% recall at ~10x speedup over exhaustive search

Sensitivity notes (impact of ±20% change from default):
  - RRF_K: Minimal sensitivity — values 40-80 produce near-identical nDCG@5
  - BM25_TOP_IDF: Moderate — below 8 loses long-tail terms, above 16 adds noise
  - SYNONYM_ANCHOR_THRESHOLD: High — below 0.4 triggers too many expansions, above 0.8 misses valid synonyms
  - DEDUP_SIMILARITY_THRESHOLD: Moderate — below 0.60 risks deduping complementary chunks, above 0.85 misses true duplicates
  - FAISS_NPROBE: Low for recall, moderate for latency — 10→20 adds ~15ms but catches 2-3% more relevant chunks
"""

import os

from app.config.core import _safe_int, _safe_float

# Retrieval chunk limits
# 12 chunks balances context quality vs. token budget (~6K tokens at 500 chars/chunk).
# Tested range: 8-20. Below 10 misses relevant context; above 15 dilutes signal.
CURATED_MAX_CHUNKS = _safe_int("CURATED_MAX_CHUNKS", "12")
SCENARIO_MAX_CHUNKS = _safe_int("SCENARIO_MAX_CHUNKS", "50")

# IDF-weighted BM25 tuning
# TOP_IDF=12: keep top 12 terms by IDF weight for BM25 query construction.
# MUST_TERMS=2: require at least 2 high-IDF terms to match (prevents empty-query fallthrough).
BM25_TOP_IDF = _safe_int("BM25_TOP_IDF", "12")
BM25_MUST_TERMS = _safe_int("BM25_MUST_TERMS", "2")

# Selective synonym expansion
# 0.6 = expand synonyms only when anchor term hit rate < 60% (evidence of vocabulary mismatch).
# Tested: 0.4 (too aggressive, adds noise), 0.8 (too conservative, misses "UNCLOS"→"law of the sea").
SYNONYM_ANCHOR_THRESHOLD = _safe_float("SYNONYM_ANCHOR_THRESHOLD", "0.6")

# Objective evaluation limits
MAX_OBJ_PER_COUNTRY = _safe_int("MAX_OBJ_PER_COUNTRY", "15")
MIN_CONFIDENCE = _safe_float("MIN_CONFIDENCE", "0.4")

# Retrieval timeouts
CURATED_TIMEOUT_S = _safe_float("CURATED_TIMEOUT_S", "4.0")
WEB_TIMEOUT_S = _safe_float("WEB_TIMEOUT_S", "6.0")

# Web search tuning
MAX_WEB_QUERIES = _safe_int("MAX_WEB_QUERIES", "10")
EXA_MAX_RESULTS = _safe_int("EXA_MAX_RESULTS", "12")
CHAT_WEB_TIMEOUT_S = _safe_float("CHAT_WEB_TIMEOUT_S", "9.0")

# Exa API budget per scenario — hard cap on total search() calls.
# Prevents credit exhaustion during benchmark runs.
# Budget 12 = cascade main (1-3) + supplementary (1-3) + objective-aware (0-2)
#            + corrective legal (0-1) + content enrichment (0-2) + re-search (0-2).
# Raised from 18→24 to accommodate strategic context, precedent search,
# and expanded content enrichment domains.
EXA_MAX_CALLS_PER_SCENARIO = _safe_int("EXA_MAX_CALLS_PER_SCENARIO", "24")

# ── Hybrid retrieval fusion ──
# RRF_K: Reciprocal Rank Fusion dampening constant.
# CRITICAL: This value must be consistent across all retrieval lanes.
# Standard value is 60; higher values reduce the impact of rank differences.
RRF_K = _safe_int("RRF_K", "60")

# Embedding dimensions (must match the OpenAI embedding model: text-embedding-3-small = 1536)
EMBED_DIM = _safe_int("EMBED_DIM", "1536")

# FAISS IVF nprobe: number of clusters to search. Higher = better recall, slower.
# Default 10 gives ~95% recall; increase to 20-50 for higher recall at cost of latency.
FAISS_NPROBE = _safe_int("FAISS_NPROBE", "10")

# Near-duplicate detection threshold for semantic dedup after reranking.
# 0.70 = 70% character n-gram overlap triggers dedup.
DEDUP_SIMILARITY_THRESHOLD = _safe_float("DEDUP_SIMILARITY_THRESHOLD", "0.70")

# Chat web search budget (max Exa API calls per chat request)
CHAT_EXA_BUDGET = _safe_int("CHAT_EXA_BUDGET", "4")

# Retrieval plan timeout (LLM-based query classification + routing)
# 4s accommodates cold LLM calls; too tight (2s) causes duplicate work.
RETRIEVAL_PLAN_TIMEOUT_S = _safe_float("RETRIEVAL_PLAN_TIMEOUT_S", "4.0")

# Web dilution guard thresholds — suppress web results when they dilute
# high-quality curated results beyond acceptable levels.
# MIN_CURATED_DENSITY: minimum tier-1 density to trigger dilution check
# MAX_DILUTION: maximum acceptable density drop after merging web results
WEB_DILUTION_MIN_CURATED_DENSITY = _safe_float(
    "WEB_DILUTION_MIN_CURATED_DENSITY", "0.5"
)
WEB_DILUTION_MAX_DROP = _safe_float("WEB_DILUTION_MAX_DROP", "0.20")

# Dedup text cap — number of characters considered for n-gram similarity in dedup
DEDUP_TEXT_CAP = _safe_int("DEDUP_TEXT_CAP", "500")

# Reranking provider
RERANK_PROVIDER = os.getenv("RERANK_PROVIDER", "openai").lower().strip()
COHERE_API_KEY = os.getenv("COHERE_API_KEY", "")

# Job orchestration
JOB_REUSE_TTL_S = _safe_float("JOB_REUSE_TTL_S", "3600")
JOB_CLEANUP_TTL_S = _safe_float("JOB_CLEANUP_TTL_S", "604800")  # 7 days

# Dedupe: when true, submitting the same ``request_hash`` while a prior
# job is pending/running OR within ``JOB_REUSE_TTL_S`` of completion
# returns the existing ``job_id`` instead of starting a new run.
#
# Product note: earlier commit ``89e6378`` explicitly disabled dedupe
# ("every scenario run must be fresh"); the atomic dedupe was later
# re-enabled. This flag preserves the option to go back without editing
# code. Default ``true`` matches the current branch behaviour; set
# ``JOB_DEDUPE_ENABLED=false`` to force a fresh run per submission.
JOB_DEDUPE_ENABLED = os.getenv(
    "JOB_DEDUPE_ENABLED", "true"
).strip().lower() in ("true", "1", "yes")
