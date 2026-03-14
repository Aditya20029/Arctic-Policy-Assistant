import functools
import logging
import os
import re
import sqlite3
import json
import struct
import threading
import time as _time_module
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

import numpy as np
import faiss

from app.evidence import EvidencePack, Source, Chunk
from app.text_utils import sanitize_chunk, is_garbled
from app.query_expansion import (
    expand_query as _expand_query,
    sanitize_fts_query as _sanitize_fts_query,
    sanitize_fts_query_idf as _sanitize_fts_query_idf,
    selective_expand_query as _selective_expand_query,
    COUNTRY_ALIASES as _COUNTRY_ALIASES,
)

log = logging.getLogger(__name__)


# ── Bounded Weighted RRF ──────────────────────────────────────────────
# Each retrieval list (BM25 or vector, per query variant) produces
# contributions for each chunk it contains.  Fusion keeps only the best
# N contributions per chunk (type-dependent), preventing ubiquitous-but-
# weakly-relevant chunks from winning by appearing in many lists.

Lane = Literal["bm25", "vec"]


@dataclass(frozen=True, slots=True)
class RRFContribution:
    """One retrieval-list contribution to a chunk's fused score."""

    chunk_id: str
    lane: Lane
    q_idx: int  # 0 = primary, 1..n = subqueries, 100+ = dual-profile, 200+ = corrective
    rank: int  # 0-based rank within the list
    weight: float  # lane_weight * query_weight
    raw: float  # 1 / (K + rank + 1)
    contrib: float  # weight * raw


# Lane weights — global defaults used as fallback when no profile weight is set.
# Per-profile weights in _QUERY_ROUTING_PROFILES take precedence (see below).
# Env var overrides take highest precedence (for eval sweeps via scripts/eval_ndcg.py).
_LANE_WEIGHT_BM25 = float(os.environ.get("LANE_WEIGHT_BM25_OVERRIDE", "1.0"))
_LANE_WEIGHT_VEC = float(os.environ.get("LANE_WEIGHT_VEC_OVERRIDE", "1.2"))

# Query weights (tuned via nDCG sweep — sub_weight=0.35 won on nDCG@5)
_PRIMARY_Q_WEIGHT = 1.0
_SUB_Q_WEIGHT = float(os.environ.get("SUB_Q_WEIGHT_OVERRIDE", "0.35"))


def _env_float(name: str) -> float | None:
    """Safely parse an env var as float. Returns None if unset or invalid."""
    raw = os.environ.get(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        log.warning("Invalid env override %s=%r (not a number), ignoring", name, raw)
        return None


# Per-chunk contribution cap by query type
_MAX_RRF_LISTS_BY_TYPE: dict[str, int] = {
    "factual": 2,
    "legal_provision": 3,
    "analytical": 3,
    "comparison": 4,
}
_DEFAULT_MAX_RRF_LISTS = 3


def _make_rrf_contribs(
    chunk_ids: list[str],
    lane: Lane,
    q_idx: int,
    rrf_k: int,
    lane_weight: float,
    query_weight: float,
    max_rank: int | None = None,
) -> list[RRFContribution]:
    """Convert a ranked list of chunk IDs into RRF contributions."""
    cutoff = len(chunk_ids) if max_rank is None else min(len(chunk_ids), max_rank)
    weight = lane_weight * query_weight
    return [
        RRFContribution(
            chunk_id=chunk_ids[rank],
            lane=lane,
            q_idx=q_idx,
            rank=rank,
            weight=weight,
            raw=1.0 / (rrf_k + rank + 1),
            contrib=weight / (rrf_k + rank + 1),
        )
        for rank in range(cutoff)
    ]


def _fuse_bounded_weighted_rrf(
    all_contribs: list[RRFContribution],
    max_lists_per_chunk: int,
) -> tuple[dict[str, float], dict[str, list[RRFContribution]], int]:
    """Fuse contributions keeping only the best N per chunk.

    Returns:
        (final_scores, kept_contribs, n_capped)
        - final_scores: chunk_id → fused score
        - kept_contribs: chunk_id → list of contributions actually used
        - n_capped: number of chunks that had contributions dropped
    """
    by_chunk: dict[str, list[RRFContribution]] = defaultdict(list)
    for c in all_contribs:
        by_chunk[c.chunk_id].append(c)

    final_scores: dict[str, float] = {}
    kept_contribs: dict[str, list[RRFContribution]] = {}
    n_capped = 0

    for cid, clist in by_chunk.items():
        clist_sorted = sorted(clist, key=lambda x: x.contrib, reverse=True)
        if len(clist_sorted) > max_lists_per_chunk:
            n_capped += 1
        top = clist_sorted[:max_lists_per_chunk]
        final_scores[cid] = sum(x.contrib for x in top)
        kept_contribs[cid] = top

    return final_scores, kept_contribs, n_capped


def _summarize_rrf_diagnostics(
    contrib_trace: dict[str, list[RRFContribution]],
    rrf_scores: dict[str, float],
    topn: int = 5,
) -> list[dict]:
    """Build human-readable diagnostics for the top-N ranked chunks."""
    ranked = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
    out: list[dict] = []
    for cid, score in ranked[:topn]:
        cs = contrib_trace.get(cid, [])
        out.append(
            {
                "chunk_id": cid,
                "score": round(score, 6),
                "n_contribs": len(cs),
                "contribs": [
                    {
                        "lane": c.lane,
                        "q_idx": c.q_idx,
                        "rank": c.rank,
                        "w": round(c.weight, 3),
                        "c": round(c.contrib, 6),
                    }
                    for c in cs
                ],
            }
        )
    return out


EMBED_DIM = 1536


def _blob_to_array(blob: bytes) -> np.ndarray:
    """Unpack embedding blob to numpy array."""
    n = len(blob) // 4
    return np.array(struct.unpack(f"{n}f", blob), dtype=np.float32)


# ── FAISS index singleton (lazy-loaded, thread-safe) ──
_faiss_index: faiss.IndexFlatIP | None = None
_faiss_chunk_ids: list[str] = []
_faiss_cache_key: str = ""
_faiss_lock = threading.Lock()

# ── Source-to-vector-ID mapping (built at index load time for metadata filtering) ──
# Maps source_id → numpy array of FAISS vector positions (int64)
_source_to_vector_ids: dict[str, np.ndarray] = {}

# ── IDSelector cache (LRU, keyed by sorted filter tuples) ──
_selector_cache: dict[tuple, np.ndarray] = {}
_SELECTOR_CACHE_MAX = 64


_IVF_THRESHOLD = 5000  # Use IVF index when vector count exceeds this


def _load_faiss_index(con: sqlite3.Connection, db_path: str) -> tuple[faiss.IndexFlatIP | None, list[str]]:
    """Build or return cached FAISS index from chunk_embeddings table.

    Uses IndexIVFFlat for large datasets (>5000 vectors) for ~10x faster search,
    and IndexFlatIP for smaller datasets where brute-force is fast enough.
    """
    global _faiss_index, _faiss_chunk_ids, _faiss_cache_key

    # Always acquire lock to prevent TOCTOU race on cache key check
    with _faiss_lock:
        # Check staleness: cache key includes DB path + embedding count
        try:
            row = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()
            emb_count = row[0] if row else 0
        except Exception:
            emb_count = 0
        cache_key = f"{db_path}:{emb_count}"

        # Fast path: return cached if same DB + same embedding count
        if _faiss_index is not None and _faiss_cache_key == cache_key:
            return _faiss_index, _faiss_chunk_ids

        try:
            # Index ALL embeddings — text-embedding-3-small is multilingual,
            # and non-English chunks are discoverable via their English headings
            rows = con.execute("SELECT chunk_id, embedding FROM chunk_embeddings").fetchall()
        except Exception:
            return None, []

        if not rows:
            return None, []

        chunk_ids = []
        vectors = []
        for chunk_id, blob in rows:
            arr = _blob_to_array(blob)
            # Normalize for cosine similarity via inner product
            norm = np.linalg.norm(arr)
            if norm > 0:
                arr = arr / norm
            vectors.append(arr)
            chunk_ids.append(chunk_id)

        matrix = np.stack(vectors).astype(np.float32)
        n_vectors = len(chunk_ids)

        if n_vectors >= _IVF_THRESHOLD:
            # IVF index: sqrt(n) centroids, nprobe=10 gives ~95% recall at ~10x speed
            import math

            nlist = max(16, int(math.sqrt(n_vectors)))
            quantizer = faiss.IndexFlatIP(EMBED_DIM)
            index = faiss.IndexIVFFlat(quantizer, EMBED_DIM, nlist, faiss.METRIC_INNER_PRODUCT)
            index.train(matrix)
            index.add(matrix)
            index.nprobe = min(10, nlist)
            log.info(
                "FAISS IVF index built: %d vectors, dim=%d, nlist=%d, nprobe=%d",
                n_vectors,
                EMBED_DIM,
                nlist,
                index.nprobe,
            )
        else:
            index = faiss.IndexFlatIP(EMBED_DIM)
            index.add(matrix)
            log.info("FAISS flat index built: %d vectors, dim=%d", n_vectors, EMBED_DIM)

        _faiss_index = index
        _faiss_chunk_ids = chunk_ids
        _faiss_cache_key = cache_key

        # Build source_id → vector position mapping for metadata-filtered search
        global _source_to_vector_ids, _selector_cache
        _selector_cache = {}  # Invalidate selector cache on index rebuild
        src_map: dict[str, list[int]] = defaultdict(list)
        try:
            src_rows = con.execute(
                "SELECT ce.chunk_id, c.source_id FROM chunk_embeddings ce " "JOIN chunks c ON c.chunk_id = ce.chunk_id"
            ).fetchall()
            # Build chunk_id → position lookup
            chunk_id_to_pos = {cid: pos for pos, cid in enumerate(chunk_ids)}
            for r in src_rows:
                pos = chunk_id_to_pos.get(r[0] if isinstance(r, (tuple, list)) else r["chunk_id"])
                sid = r[1] if isinstance(r, (tuple, list)) else r["source_id"]
                if pos is not None and sid:
                    src_map[sid].append(pos)
            _source_to_vector_ids = {sid: np.array(positions, dtype=np.int64) for sid, positions in src_map.items()}
            log.info(
                "FAISS source mapping built: %d sources, %d vectors mapped",
                len(_source_to_vector_ids),
                sum(len(v) for v in _source_to_vector_ids.values()),
            )
        except Exception as exc:
            log.warning("Failed to build source-to-vector mapping: %s", exc)
            _source_to_vector_ids = {}

        return index, chunk_ids


def _vector_search(
    con: sqlite3.Connection, query_embedding: np.ndarray, db_path: str, k: int = 30
) -> list[tuple[str, float]]:
    """FAISS-accelerated cosine similarity search."""
    index, chunk_ids = _load_faiss_index(con, db_path)
    if index is None or not chunk_ids:
        return []

    # Normalize query
    q = query_embedding.copy()
    norm = np.linalg.norm(q)
    if norm > 0:
        q = q / norm
    q = q.reshape(1, -1).astype(np.float32)

    n_search = min(k, index.ntotal)
    scores, indices = index.search(q, n_search)

    results = []
    for i in range(n_search):
        idx = indices[0][i]
        if 0 <= idx < len(chunk_ids):
            results.append((chunk_ids[idx], float(scores[0][i])))
    return results


def _get_selector_ids(allowed_source_ids: frozenset[str]) -> np.ndarray | None:
    """Get or build a cached numpy array of FAISS vector positions for the given source IDs.

    Returns None if no vectors match the filter (callers should fall back to full search).
    Uses an LRU-style cache keyed by sorted source ID tuple, capped at _SELECTOR_CACHE_MAX.
    """
    global _selector_cache
    if not _source_to_vector_ids or not allowed_source_ids:
        return None

    cache_key = tuple(sorted(allowed_source_ids))

    if cache_key in _selector_cache:
        return _selector_cache[cache_key]

    # Build the ID array from source→vector mapping
    arrays = [_source_to_vector_ids[sid] for sid in allowed_source_ids if sid in _source_to_vector_ids]
    if not arrays:
        return None

    ids_array = np.concatenate(arrays).astype(np.int64)

    # LRU eviction: drop oldest entries when cache is full
    if len(_selector_cache) >= _SELECTOR_CACHE_MAX:
        # Remove first (oldest) entry
        oldest_key = next(iter(_selector_cache))
        del _selector_cache[oldest_key]

    _selector_cache[cache_key] = ids_array
    return ids_array


def _filtered_vector_search(
    con: sqlite3.Connection,
    query_embedding: np.ndarray,
    db_path: str,
    allowed_source_ids: frozenset[str],
    k: int = 30,
    min_results: int = 5,
) -> list[tuple[str, float]]:
    """FAISS vector search restricted to vectors from allowed source IDs.

    For IVF indices: uses faiss.search_with_parameters with IDSelectorArray
    for native pre-filtering (skips irrelevant inverted lists).
    For flat indices: overfetches from the full index and post-filters to
    allowed positions (optimal for brute-force search).

    Falls back to full unfiltered search if the filtered result count is
    below min_results.
    """
    index, chunk_ids = _load_faiss_index(con, db_path)
    if index is None or not chunk_ids:
        return []

    selector_ids = _get_selector_ids(allowed_source_ids)
    if selector_ids is None or len(selector_ids) == 0:
        # No vectors match the filter — fall back to full search
        return _vector_search(con, query_embedding, db_path, k)

    allowed_positions = set(selector_ids.tolist())

    # Normalize query
    q = query_embedding.copy()
    norm = np.linalg.norm(q)
    if norm > 0:
        q = q / norm
    q = q.reshape(1, -1).astype(np.float32)

    results = []

    if isinstance(index, faiss.IndexIVFFlat):
        # IVF index: use native ID selector for efficient pre-filtering
        selector = faiss.IDSelectorArray(len(selector_ids), faiss.swig_ptr(selector_ids))
        params = faiss.IVFSearchParameters()
        params.nprobe = index.nprobe
        params.sel = selector
        n_search = min(k, len(selector_ids))
        scores, indices = faiss.search_with_parameters(index, q, n_search, params)
        for i in range(n_search):
            idx = indices[0][i]
            if 0 <= idx < len(chunk_ids):
                results.append((chunk_ids[idx], float(scores[0][i])))
    else:
        # Flat index: overfetch from full index, post-filter to allowed positions
        overfetch_k = min(index.ntotal, k * 5)  # 5x overfetch for filtering headroom
        scores, indices = index.search(q, overfetch_k)
        for i in range(overfetch_k):
            idx = indices[0][i]
            if 0 <= idx < len(chunk_ids) and idx in allowed_positions:
                results.append((chunk_ids[idx], float(scores[0][i])))
                if len(results) >= k:
                    break

    # Fallback: if filtered search yielded too few results, expand to full index
    if len(results) < min_results:
        log.info(
            "filtered_vector_search: only %d results (need %d), expanding to full index", len(results), min_results
        )
        full_results = _vector_search(con, query_embedding, db_path, k)
        # Merge: filtered results first (they're more relevant), then fill from full
        seen = {cid for cid, _ in results}
        for cid, score in full_results:
            if cid not in seen:
                results.append((cid, score))
                seen.add(cid)
            if len(results) >= k:
                break

    return results


# ── Sync OpenAI client singleton for embedding calls ──
_sync_openai_client = None
_sync_openai_lock = threading.Lock()


def _get_sync_openai_client():
    """Get or create a sync OpenAI client singleton. Thread-safe.

    Raises RuntimeError if OPENAI_API_KEY is not set — this validation
    happens at call time, not at import time, so scripts that don't need
    LLM calls can import this module safely.
    """
    global _sync_openai_client
    if _sync_openai_client is not None:
        return _sync_openai_client
    with _sync_openai_lock:
        if _sync_openai_client is None:
            from app.config import OPENAI_API_KEY

            if not OPENAI_API_KEY:
                raise RuntimeError("OPENAI_API_KEY is required for LLM/embedding calls but is not set.")
            from openai import OpenAI

            _sync_openai_client = OpenAI(api_key=OPENAI_API_KEY)
        return _sync_openai_client


# ── Embedding cache (avoids redundant OpenAI API calls for repeated/similar queries) ──
_embedding_cache: dict[str, tuple[float, np.ndarray]] = {}  # query -> (timestamp, embedding)
_embedding_cache_lock = threading.Lock()
_EMBEDDING_CACHE_TTL = 3600.0  # 1 hour
_EMBEDDING_CACHE_MAX = 200


def _get_query_embedding(query: str) -> np.ndarray | None:
    """Get embedding for query using OpenAI. Results are cached for 1 hour.

    Normalizes the query text (strip + lowercase) so that trivial variations
    like casing or trailing spaces produce identical embeddings and share cache entries.
    Thread-safe: uses a lock to protect the shared cache dict.
    """
    import time as _time

    # Normalize BOTH the cache key AND the API input so they always match
    if not query:
        return None
    normalized = query[:8000].strip().lower()
    cache_key = normalized
    now = _time.time()

    # Check cache (under lock for thread-safety)
    with _embedding_cache_lock:
        if cache_key in _embedding_cache:
            ts, emb = _embedding_cache[cache_key]
            if now - ts < _EMBEDDING_CACHE_TTL:
                log.debug("Embedding cache hit for query: %s...", query[:40])
                return emb
            else:
                del _embedding_cache[cache_key]

    max_retries = 2
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            client = _get_sync_openai_client()
            # Use the same normalized text for the API call so casing doesn't change the embedding
            resp = client.embeddings.create(model="text-embedding-3-small", input=[normalized])
            result = np.array(resp.data[0].embedding, dtype=np.float32)

            # Store result (under lock for thread-safety)
            with _embedding_cache_lock:
                # Evict oldest entries if cache is full
                if len(_embedding_cache) >= _EMBEDDING_CACHE_MAX:
                    oldest_key = min(_embedding_cache, key=lambda k: _embedding_cache[k][0])
                    del _embedding_cache[oldest_key]

                _embedding_cache[cache_key] = (now, result)
            return result
        except Exception as e:
            last_exc = e
            status = getattr(e, "status_code", None) or getattr(e, "status", None)
            retryable = status in (429, 500, 502, 503) or "timeout" in type(e).__name__.lower()
            if retryable and attempt < max_retries:
                import time as _time_mod

                delay = (2**attempt) + 0.1 * attempt
                log.warning(
                    "Embedding query failed (attempt %d/%d): %s — retrying in %.1fs",
                    attempt + 1,
                    max_retries + 1,
                    e,
                    delay,
                )
                _time_mod.sleep(delay)
            else:
                log.warning("Embedding query failed: %s", e)
                return None
    log.warning("Embedding query failed after %d attempts: %s", max_retries + 1, last_exc)
    return None


# ── Legal/policy domain anchors for query rewriting ──
_LEGAL_ANCHORS: list[tuple[re.Pattern, list[str]]] = [
    (
        re.compile(r"\b(sea|ocean|maritime|ship|passage|navigation|shipping|vessel)\b", re.I),
        ["UNCLOS", "innocent passage", "EEZ", "territorial sea", "freedom of navigation"],
    ),
    (
        re.compile(r"\b(zone|economic|continental|shelf|baseline|jurisdiction|boundary)\b", re.I),
        ["EEZ", "continental shelf", "UNCLOS", "maritime boundary", "baselines"],
    ),
    (
        re.compile(r"\b(route|nsr|northeast|northwest|passage|icebreaker|shipping lane)\b", re.I),
        ["Northern Sea Route", "NSR", "Arctic shipping", "UNCLOS Article 234"],
    ),
    (
        re.compile(r"\b(military|defense|nato|exercise|operation|fonop|navy|force)\b", re.I),
        ["FONOP", "freedom of navigation", "collective defense", "rules of engagement"],
    ),
    (
        re.compile(r"\b(sanction|export|import|trade|economy|lng|oil|gas|energy|resource)\b", re.I),
        ["OFAC sanctions", "export control", "Arctic LNG", "energy security"],
    ),
    (
        re.compile(r"\b(indigenous|sami|inuit|people|rights|land|territory|native)\b", re.I),
        ["indigenous rights", "ILO Convention 169", "UNDRIP", "self-determination"],
    ),
    (
        re.compile(r"\b(environment|climate|emission|pollution|protect|conservation|ecosystem)\b", re.I),
        ["MARPOL", "Arctic Council", "environmental protection", "Paris Agreement"],
    ),
]

_KW_STOP: set[str] = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "have",
    "has",
    "had",
    "do",
    "does",
    "did",
    "will",
    "would",
    "could",
    "should",
    "may",
    "might",
    "shall",
    "can",
    "in",
    "on",
    "at",
    "to",
    "for",
    "of",
    "and",
    "or",
    "but",
    "not",
    "with",
    "by",
    "from",
    "into",
    "about",
    "if",
    "as",
    "so",
    "than",
    "that",
    "this",
    "it",
    "its",
    "which",
    "who",
    "what",
    "how",
    "when",
    "where",
    "why",
    "us",
    "we",
    "they",
    "their",
    "our",
    "my",
    "there",
    "just",
    "also",
    "such",
    "any",
    "all",
    "both",
    "each",
    "some",
    "very",
    "too",
    "now",
    "up",
}


# ── Canonical country names for entity extraction ──
_CANONICAL_COUNTRIES: dict[str, str] = {
    "us": "United States",
    "u.s.": "United States",
    "united states": "United States",
    "america": "United States",
    "american": "United States",
    "russia": "Russia",
    "russian": "Russia",
    "russian federation": "Russia",
    "moscow": "Russia",
    "norway": "Norway",
    "norwegian": "Norway",
    "canada": "Canada",
    "canadian": "Canada",
    "denmark": "Denmark",
    "danish": "Denmark",
    "greenland": "Greenland",
    "greenlandic": "Greenland",
    "china": "China",
    "chinese": "China",
    "prc": "China",
    "beijing": "China",
    "sweden": "Sweden",
    "swedish": "Sweden",
    "finland": "Finland",
    "finnish": "Finland",
    "iceland": "Iceland",
    "icelandic": "Iceland",
    "uk": "United Kingdom",
    "united kingdom": "United Kingdom",
    "britain": "United Kingdom",
    "british": "United Kingdom",
    "japan": "Japan",
    "south korea": "South Korea",
    "india": "India",
    "germany": "Germany",
    "france": "France",
    "italy": "Italy",
    "poland": "Poland",
    "singapore": "Singapore",
}

# Comparison keyword pattern for stripping from topic extraction
_COMPARISON_WORDS = re.compile(
    r"\b(compare|comparing|comparison|differ|differences?|contrast|versus|vs\.?|"
    r"between|similarities|distinction|distinctions)\b",
    re.I,
)


def _extract_comparison_entities(query: str) -> list[str]:
    """Extract country/entity names from a comparison query.

    Returns de-duplicated list of canonical country names found in the query,
    matched longest-first to avoid partial matches (e.g., "United States" before "us").
    """
    lower = query.lower()
    found: list[str] = []
    seen_canonical: set[str] = set()
    # Sort by length descending so "united states" matches before "us"
    for alias in sorted(_CANONICAL_COUNTRIES, key=len, reverse=True):
        if re.search(r"\b" + re.escape(alias) + r"\b", lower):
            canonical = _CANONICAL_COUNTRIES[alias]
            if canonical not in seen_canonical:
                found.append(canonical)
                seen_canonical.add(canonical)
    return found


def _extract_comparison_topic(query: str, entities: list[str]) -> str:
    """Extract the topic portion of a comparison query by stripping entity names and comparison words."""
    result = query
    for entity in entities:
        # Remove all alias forms of this entity
        for alias, canon in _CANONICAL_COUNTRIES.items():
            if canon == entity:
                result = re.sub(r"\b" + re.escape(alias) + r"\b", "", result, flags=re.I)
    # Remove comparison words
    result = _COMPARISON_WORDS.sub("", result)
    # Clean up whitespace and punctuation
    result = re.sub(r"[,;:\?\.]", " ", result)
    result = re.sub(r"\s{2,}", " ", result).strip()
    # If nothing left, use generic Arctic topic
    return result if len(result) > 5 else "Arctic policy strategy"


def _keyword_rewrite(query: str) -> str:
    """Strip stop words, keep entities and domain nouns for precise BM25."""
    tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9\-\']{1,}\b", query)
    keywords = [t for t in tokens if t.lower() not in _KW_STOP and len(t) > 2]
    return " ".join(keywords) if keywords else query


def _legal_anchor_rewrite(query: str) -> str:
    """Inject relevant legal/policy domain terms based on query content."""
    extras: list[str] = []
    for pat, terms in _LEGAL_ANCHORS:
        if pat.search(query):
            extras.extend(terms[:2])
    if not extras:
        return query
    unique = list(dict.fromkeys(extras))[:6]
    return query + " " + " ".join(unique)


def _rewrite_queries_fallback(query: str, query_type: str | None = None) -> list[str]:
    """
    Generate deterministic query variants for multi-query RRF.
    No LLM calls — all rewrites are rule-based.

    Base variants:
      1. Original (broad semantic + BM25 coverage)
      2. Keyword-only (entity extraction → precise BM25)
      3. Legal-anchor (inject domain terms → policy clause recall)

    Comparison enhancement:
      If comparison pattern detected, appends per-entity sub-queries
      to ensure all compared entities get dedicated retrieval passes.
    """
    q1 = query
    q2 = _keyword_rewrite(query)
    q3 = _legal_anchor_rewrite(query)
    seen = {q1}
    queries = [q1]
    if q2 and q2 not in seen and q2 != query:
        seen.add(q2)
        queries.append(q2)
    if q3 and q3 not in seen:
        queries.append(q3)
        seen.add(q3)

    # ── Comparison enhancement: per-entity sub-queries ──
    if _COMPARISON_PATTERN.search(query):
        entities = _extract_comparison_entities(query)
        if len(entities) >= 2:
            topic = _extract_comparison_topic(query, entities)
            for entity in entities:
                entity_q = f"{entity} Arctic {topic}"
                if entity_q not in seen:
                    seen.add(entity_q)
                    queries.append(entity_q)

    return queries


# ── Deterministic HyDE fallback (used when LLM returns empty/short HyDE) ──

_HYDE_TEMPLATES: dict[str, str] = {
    "legal_provision": (
        "Under {instrument_phrase}, the legal framework governing {jurisdiction_phrase} "
        "establishes specific provisions regarding {topic}. {actor_phrase} "
        "The relevant articles set out obligations for state parties concerning "
        "{topic} in Arctic waters, including requirements for notification, "
        "authorization, and compliance with international maritime law standards."
    ),
    "comparison": (
        "A comparative analysis of {actor_list} approaches to {topic} in the Arctic "
        "reveals significant differences in policy orientation and legal interpretation. "
        "{actor_phrase} Each state's Arctic strategy reflects distinct priorities "
        "regarding sovereignty, resource development, environmental protection, "
        "and security considerations in the {jurisdiction_phrase} context."
    ),
    "factual": (
        "According to official records and authoritative reports, {topic} "
        "in the Arctic region involves {actor_phrase_lower} "
        "Key data points include operational capacity, geographic scope, "
        "and strategic positioning within {jurisdiction_phrase}. "
        "{instrument_phrase_sentence}"
    ),
    "analytical": (
        "Analysis of {topic} in the Arctic context reveals complex interactions "
        "between geopolitical, legal, and environmental factors. {actor_phrase} "
        "Strategic implications extend across {jurisdiction_phrase}, with "
        "considerations including sovereignty claims, resource competition, "
        "military posture, and multilateral governance frameworks. "
        "{instrument_phrase_sentence}"
    ),
}


def _build_fallback_hyde(
    query: str,
    query_type: str | None = None,
    constraints: dict | None = None,
) -> tuple[str, str]:
    """Build a deterministic HyDE document from query anchors when LLM fails.

    Returns (hyde_doc, fallback_reason).
    The fallback uses extracted entities, instruments, and legal anchors
    to produce a domain-grounded paragraph that can't return empty.
    """
    # Extract entities + instruments from query (rule-based)
    actors = list(constraints.get("actors", [])) if constraints else []
    if not actors:
        actors = _extract_comparison_entities(query)
    instrument = (constraints.get("instrument") if constraints else None) or ""

    # Detect instruments from legal anchors if not in constraints
    if not instrument:
        for pat, terms in _LEGAL_ANCHORS:
            if pat.search(query):
                instrument = terms[0]  # first anchor term (e.g. "UNCLOS")
                break

    # Determine query type if not provided
    if not query_type or query_type not in _HYDE_TEMPLATES:
        query_type = _classify_query_type_fallback(query)
        if query_type not in _HYDE_TEMPLATES:
            query_type = "analytical"

    # Extract topic from query (strip stop words for concise topic phrase)
    topic = _keyword_rewrite(query)
    if len(topic) < 10:
        topic = query[:120]

    # Build template substitution values
    jurisdiction_phrase = "the Arctic region"
    if constraints and constraints.get("jurisdiction"):
        jurisdiction_phrase = constraints["jurisdiction"]

    instrument_phrase = "international Arctic governance frameworks"
    instrument_phrase_sentence = ""
    if instrument:
        instrument_phrase = instrument
        instrument_phrase_sentence = f"The provisions of {instrument} are particularly relevant " f"to this assessment."

    actor_list = " and ".join(actors) if actors else "Arctic states"
    if actors:
        actor_phrase = (
            f"{actor_list} {'have' if len(actors) > 1 else 'has'} " f"articulated distinct positions on this matter. "
        )
        actor_phrase_lower = f"{actor_list.lower()} activities and policies. "
    else:
        actor_phrase = "Arctic states have articulated distinct positions on this matter. "
        actor_phrase_lower = "Arctic state activities and policies. "

    template = _HYDE_TEMPLATES[query_type]
    hyde_doc = template.format(
        topic=topic,
        actor_list=actor_list,
        actor_phrase=actor_phrase,
        actor_phrase_lower=actor_phrase_lower,
        instrument_phrase=instrument_phrase,
        instrument_phrase_sentence=instrument_phrase_sentence,
        jurisdiction_phrase=jurisdiction_phrase,
    )

    # Safety: ensure minimum length by appending query keywords
    if len(hyde_doc) < 80:
        hyde_doc += f" {query}"

    reason = f"llm_hyde_empty|type={query_type}|actors={len(actors)}" f"|instrument={'yes' if instrument else 'no'}"
    return hyde_doc.strip(), reason


# ── LLM-powered query understanding (HyDE + decomposition in one call) ──
_QUERY_UNDERSTANDING_PROMPT = """Given this Arctic policy question, provide:
1. A hypothetical policy document paragraph (150-200 words) that would appear in an official government policy document, treaty, or report answering this question. Use formal policy language, cite specific legal frameworks where relevant. Do NOT say "I" or address the reader.
   ANCHORING RULE: The hypothetical document MUST include ALL entity names (countries, organizations) and legal instruments explicitly mentioned in the question. It MUST NOT introduce new countries, organizations, or treaties that are not referenced or directly implied by the question.
2. 3-5 focused search sub-queries targeting different aspects (legal framework, country policy, specific treaty, enforcement mechanism, historical precedent, etc.). Each sub-query should be under 100 words. IMPORTANT: For comparison queries, ensure at least one sub-query targets EACH compared entity/country separately (e.g., "Russia Arctic strategy", "Canada Arctic policy").
3. Classify the query type:
   - "legal_provision": Asks about specific legal text, treaty articles, or statutory provisions
   - "comparison": Compares policies, positions, or capabilities across countries
   - "factual": Asks for specific facts, numbers, dates, or status
   - "analytical": Asks for analysis, implications, risks, or geopolitical assessment
4. Your confidence in the type classification: "high" if clearly one type, "medium" if partially fits two, "low" if ambiguous.
5. Extract structured constraints:
   - instrument: specific legal instrument/treaty mentioned (e.g., "UNCLOS"), or null
   - actors: list of countries/organizations explicitly mentioned (e.g., ["Russia", "Norway"]), empty if none
   - timeframe: temporal scope if mentioned (e.g., "post-2022", "1996-present"), or null
   - jurisdiction: specific jurisdictional context (e.g., "Northern Sea Route", "continental shelf"), or null

Question: {query}

Return JSON matching the schema exactly."""

_QUERY_UNDERSTANDING_SCHEMA = {
    "type": "object",
    "properties": {
        "hypothetical_document": {"type": "string"},
        "sub_queries": {
            "type": "array",
            "items": {"type": "string"},
        },
        "query_type": {
            "type": "string",
            "enum": ["legal_provision", "comparison", "factual", "analytical"],
        },
        "type_confidence": {
            "type": "string",
            "enum": ["high", "medium", "low"],
        },
        "constraints": {
            "type": "object",
            "properties": {
                "instrument": {"type": ["string", "null"]},
                "actors": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "timeframe": {"type": ["string", "null"]},
                "jurisdiction": {"type": ["string", "null"]},
            },
            "required": ["instrument", "actors", "timeframe", "jurisdiction"],
            "additionalProperties": False,
        },
    },
    "required": ["hypothetical_document", "sub_queries", "query_type", "type_confidence", "constraints"],
    "additionalProperties": False,
}

_VALID_QUERY_TYPES = {"legal_provision", "comparison", "factual", "analytical"}

# Cache for query understanding results (avoids redundant LLM calls)
_query_understanding_cache: dict[str, tuple[float, dict | None]] = {}
_query_understanding_cache_lock = threading.Lock()
_QU_CACHE_TTL = 3600.0  # 1 hour
_QU_CACHE_MAX = 128
_QU_TIMEOUT = 12.0  # seconds — timeout for LLM query understanding (expanded schema needs more time)


def _query_understanding(query: str) -> dict | None:
    """Use gpt-5-nano to generate a HyDE document + decomposed sub-queries in one call.

    Returns dict with keys: hypothetical_document (str), sub_queries (list[str])
    Returns None on failure (caller falls back to rule-based rewriting).
    """
    normalized = query.strip().lower()[:500]
    now = _time_module.time()

    # Check cache
    with _query_understanding_cache_lock:
        if normalized in _query_understanding_cache:
            ts, result = _query_understanding_cache[normalized]
            if now - ts < _QU_CACHE_TTL:
                log.debug("Query understanding cache hit: %s...", query[:40])
                return result
            else:
                del _query_understanding_cache[normalized]

    try:
        from app.config import VERIFY_MODEL

        client = _get_sync_openai_client()
        prompt = _QUERY_UNDERSTANDING_PROMPT.format(query=query[:500])

        resp = client.responses.create(
            model=VERIFY_MODEL,
            input=[
                {"role": "user", "content": prompt},
            ],
            reasoning={"effort": "minimal"},
            max_output_tokens=1200,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "query_understanding",
                    "strict": True,
                    "schema": _QUERY_UNDERSTANDING_SCHEMA,
                }
            },
            timeout=_QU_TIMEOUT,
        )

        raw = getattr(resp, "output_text", None)
        if not raw:
            output = getattr(resp, "output", None) or []
            if output:
                content = getattr(output[0], "content", None) or []
                if content:
                    raw = getattr(content[0], "text", None)

        if not raw:
            log.warning("Query understanding returned no text")
            result = None
        else:
            parsed = json.loads(raw)
            hyde_doc = parsed.get("hypothetical_document", "")
            parsed.get("sub_queries", [])

            # ── Extract structured fields first (needed for fallback) ──
            query_type = parsed.get("query_type", "analytical")
            if query_type not in _VALID_QUERY_TYPES:
                query_type = "analytical"

            type_confidence = parsed.get("type_confidence", "medium")
            if type_confidence not in ("high", "medium", "low"):
                type_confidence = "medium"

            raw_constraints = parsed.get("constraints", {})
            constraints = {
                "instrument": raw_constraints.get("instrument") or None,
                "actors": [a.strip() for a in (raw_constraints.get("actors") or []) if a and a.strip()],
                "timeframe": raw_constraints.get("timeframe") or None,
                "jurisdiction": raw_constraints.get("jurisdiction") or None,
            }

            # ── HyDE: always use deterministic fallback for embedding ──
            # LLM HyDE produces richer text but drifts from corpus terminology,
            # hurting nDCG even with quality gating (tested: token-overlap gate
            # at 0.35 threshold still yielded -6pp nDCG).  Deterministic HyDE
            # is tightly aligned with the corpus while LLM still provides
            # superior query_type + constraints for routing.
            hyde_fallback_used = True
            llm_hyde_len = len(hyde_doc) if hyde_doc else 0
            hyde_doc, hyde_fallback_reason = _build_fallback_hyde(query, query_type, constraints)
            if llm_hyde_len == 0:
                hyde_fallback_reason = (hyde_fallback_reason or "") + "|llm_empty"

            # ── Sub-queries: always use rule-based for retrieval stability ──
            # LLM sub-queries are diverse but introduce vocabulary mismatch
            # with the corpus.  Rule-based rewrites are tightly corpus-aligned
            # and produce higher nDCG.  LLM query_type + constraints still
            # improve routing.
            sub_queries_fallback_used = True
            valid_sub_queries = _rewrite_queries_fallback(query, query_type)

            result = {
                "hypothetical_document": hyde_doc,
                "sub_queries": valid_sub_queries,
                "query_type": query_type,
                "type_confidence": type_confidence,
                "constraints": constraints,
                "hyde_fallback_used": hyde_fallback_used,
                "hyde_fallback_reason": (
                    (hyde_fallback_reason or "") + ("|sub_queries=rule_based" if sub_queries_fallback_used else "")
                ).lstrip("|")
                or None,
                "hyde_llm_len": llm_hyde_len,
                "sub_queries_fallback_used": sub_queries_fallback_used,
            }
            log.info(
                "Query understanding: HyDE=%d chars%s, %d sub-queries%s, "
                "type=%s (confidence=%s), actors=%s, instrument=%s",
                len(hyde_doc),
                " [FALLBACK]" if hyde_fallback_used else "",
                len(valid_sub_queries),
                " [RULE-BASED]" if sub_queries_fallback_used else "",
                query_type,
                type_confidence,
                constraints.get("actors", []),
                constraints.get("instrument"),
            )

    except Exception as e:
        log.info("Query understanding failed (%s: %s) — falling back to rule-based", type(e).__name__, e)
        result = None

    # Cache result (even None to avoid repeated failures)
    with _query_understanding_cache_lock:
        if len(_query_understanding_cache) >= _QU_CACHE_MAX:
            oldest_key = min(_query_understanding_cache, key=lambda k: _query_understanding_cache[k][0])
            del _query_understanding_cache[oldest_key]
        _query_understanding_cache[normalized] = (now, result)

    return result


def _evidence_pre_gate(
    rrf_scores: dict[str, float],
    primary_bm25_ids: list[str],
    primary_vec_ids: list[str],
    sorted_merged: list[dict],
    top_rrf_threshold: float = 0.030,
    min_sources: int = 2,
    jaccard_threshold: float = 0.18,
    chunk_data: dict[str, dict] | None = None,
    source_metadata: dict[str, dict] | None = None,
) -> dict:
    """
    3-signal pre-gate: detect weak/narrow evidence before LLM evaluation.

    Signals:
      1. Score    — top RRF score below threshold (weak retrieval overall)
      2. Diversity — top-5 results from fewer than min_sources (narrow evidence)
      3. Agreement — Blended Jaccard (0.5*chunk + 0.5*source) below threshold

    Short-circuits to insufficient when: signal_1 AND (signal_2 OR signal_3)
    This avoids false positives when one strong single source dominates (e.g. a treaty article).
    """
    if not rrf_scores:
        return {"insufficient": True, "signals": {}, "reason": "no_results"}

    top_score = max(rrf_scores.values())
    score_weak = top_score < top_rrf_threshold

    top5_sources = {r["source_id"] for r in sorted_merged[:5]} if sorted_merged else set()
    diversity_weak = len(top5_sources) < min_sources

    bm25_set = set(primary_bm25_ids[:10])
    vec_set = set(primary_vec_ids[:10])

    # ── Blended agreement: chunk-level + source-level Jaccard (MVP #4) ──
    # Source-level agreement catches cases where both lanes hit the SAME source
    # but different child chunks (sibling expansion, dedup, parent-child splits).
    chunk_data = chunk_data or {}

    def _jaccard(a: set, b: set) -> float:
        u = len(a | b)
        return len(a & b) / u if u else 0.0

    j_chunk = _jaccard(bm25_set, vec_set)

    # Resolve chunk_ids → source_ids for source-level agreement
    def _to_source_ids(chunk_ids: list[str], n: int = 10) -> set[str]:
        sids: set[str] = set()
        for cid in chunk_ids[:n]:
            cd = chunk_data.get(cid)
            if cd:
                sids.add(cd["source_id"])
        return sids

    bm25_src_set = _to_source_ids(primary_bm25_ids)
    vec_src_set = _to_source_ids(primary_vec_ids)
    j_source = _jaccard(bm25_src_set, vec_src_set)

    # Blended: equal weight chunk + source (source rescues sibling-expansion disagreement)
    _chunk_available = bool(vec_set)
    _source_available = bool(chunk_data) and (bool(bm25_src_set) or bool(vec_src_set))
    jaccard = 0.5 * j_chunk + 0.5 * j_source if _chunk_available else 0.0

    # When vector search returned nothing (no embeddings, no API key, etc.),
    # agreement is undefined — don't penalize.  This makes BM25-only mode viable.
    agreement_weak = jaccard < jaccard_threshold if _chunk_available else False

    # ── Authority diversity signal (Phase 4) ──
    # Check if top-5 sources include at least one authoritative publisher type.
    # Conjunctive with score_weak — only matters when scores are already low.
    source_metadata = source_metadata or {}
    top5_publisher_types: set[str] = set()
    for r in sorted_merged[:5]:
        sid = r.get("source_id", "")
        meta = source_metadata.get(sid, {})
        pt = meta.get("publisher_type", "")
        if pt:
            top5_publisher_types.add(pt)
    authority_diversity_weak = (
        bool(source_metadata) and not (top5_publisher_types & _AUTHORITATIVE_PUBLISHER_TYPES)
    )

    insufficient = score_weak and (diversity_weak or agreement_weak or authority_diversity_weak)
    # Only report reasons when gate actually fires — prevents eval misreporting
    # gate failures when individual signals are weak but insufficient=False.
    if insufficient:
        reasons = (
            (["low_score"] if score_weak else [])
            + (["low_diversity"] if diversity_weak else [])
            + (["low_agreement"] if agreement_weak else [])
            + (["low_authority_diversity"] if authority_diversity_weak else [])
        )
    else:
        reasons = []

    # ── Gate calibration metrics: score distribution stats ──
    all_scores = sorted(rrf_scores.values(), reverse=True)
    n = len(all_scores)
    p25 = all_scores[n // 4] if n >= 4 else (all_scores[-1] if all_scores else 0)
    p50 = all_scores[n // 2] if n >= 2 else (all_scores[0] if all_scores else 0)
    p75 = all_scores[n * 3 // 4] if n >= 4 else (all_scores[0] if all_scores else 0)
    score_distribution = {
        "count": n,
        "max": round(all_scores[0], 4) if all_scores else 0,
        "p75": round(p75, 4),
        "p50_median": round(p50, 4),
        "p25": round(p25, 4),
        "min": round(all_scores[-1], 4) if all_scores else 0,
        "mean": round(sum(all_scores) / n, 4) if n else 0,
    }

    # ── Failure mode cataloging ──
    if insufficient:
        if score_weak and diversity_weak and agreement_weak:
            failure_mode = "NO_RELEVANT_CONTENT"
            remediation = "Topic may not exist in corpus. Try web search or broader query terms."
        elif score_weak and agreement_weak:
            failure_mode = "AMBIGUOUS_QUERY"
            remediation = "BM25 and vector retrievers disagree. Query may be too vague — try more specific legal terms."
        elif score_weak and diversity_weak:
            failure_mode = "NARROW_CORPUS"
            remediation = "Only one source matches weakly. Corpus may lack coverage for this topic."
        elif score_weak:
            failure_mode = "WEAK_MATCH"
            remediation = "Scores are below threshold. Try alternative search terms or check corpus coverage."
        else:
            failure_mode = "MIXED_SIGNALS"
            remediation = "Multiple weak signals detected. Consider query reformulation."
    else:
        failure_mode = None
        remediation = None

    return {
        "insufficient": insufficient,
        "reason": "+".join(reasons) if reasons else "ok",
        "failure_mode": failure_mode,
        "remediation": remediation,
        "signals": {
            "top_rrf_score": round(top_score, 4),
            "score_weak": score_weak,
            "top5_sources": len(top5_sources),
            "diversity_weak": diversity_weak,
            "bm25_vec_jaccard": round(jaccard, 3),
            "agreement_chunk": round(j_chunk, 3),
            "agreement_source": round(j_source, 3),
            "agreement_blended": round(jaccard, 3),
            "agreement_chunk_available": _chunk_available,
            "agreement_source_available": _source_available,
            "agreement_available": _chunk_available,  # legacy compat
            "agreement_weak": agreement_weak,
            "agreement_chunk_set_sizes": {"bm25": len(bm25_set), "vec": len(vec_set)},
            "agreement_source_set_sizes": {"bm25": len(bm25_src_set), "vec": len(vec_src_set)},
            "authority_diversity_weak": authority_diversity_weak,
            "top5_publisher_types": len(top5_publisher_types),
        },
        "score_distribution": score_distribution,
    }


# ── Type-aware acceptance bands (derived from observed distributions) ──
# These define what "healthy" retrieval looks like per query type.
# Used for diagnostics: is this retrieval within the expected range?
_TYPE_ACCEPTANCE_BANDS: dict[str, dict] = {
    "legal_provision": {
        "min_top_score": 0.03,  # Higher — anchors should be strong matches
        "min_jaccard": 0.20,  # BM25 and vector should agree on legal text
        "min_diversity": 2,  # At least 2 sources (treaty + commentary)
        "expected_median": 0.025,  # Median score typically around here
    },
    "comparison": {
        "min_top_score": 0.02,  # Lower — comparison is inherently scattered
        "min_jaccard": 0.10,  # Looser — different countries hit different chunks
        "min_diversity": 3,  # More sources needed for balanced coverage
        "expected_median": 0.020,
    },
    "factual": {
        "min_top_score": 0.04,  # Highest — factual needs confident top hits
        "min_jaccard": 0.15,
        "min_diversity": 2,
        "expected_median": 0.030,
    },
    "analytical": {
        "min_top_score": 0.03,  # Standard
        "min_jaccard": 0.12,
        "min_diversity": 2,
        "expected_median": 0.025,
    },
}


def _gate_quality_assessment(gate: dict, query_type: str | None) -> dict:
    """Compare gate signals against type-aware acceptance bands.

    Returns a quality assessment: within_band (bool), deviations list.
    """
    bands = _TYPE_ACCEPTANCE_BANDS.get(query_type or "analytical", _TYPE_ACCEPTANCE_BANDS["analytical"])
    signals = gate.get("signals", {})
    dist = gate.get("score_distribution", {})

    deviations: list[str] = []
    top_score = signals.get("top_rrf_score", 0)
    jaccard = signals.get("bm25_vec_jaccard", 0)
    diversity = signals.get("top5_sources", 0)
    median = dist.get("p50_median", 0)

    if top_score < bands["min_top_score"]:
        deviations.append(f"top_score={top_score:.4f} < expected {bands['min_top_score']}")
    if jaccard < bands["min_jaccard"]:
        deviations.append(f"jaccard={jaccard:.3f} < expected {bands['min_jaccard']}")
    if diversity < bands["min_diversity"]:
        deviations.append(f"diversity={diversity} < expected {bands['min_diversity']}")
    if median < bands["expected_median"] * 0.5:
        deviations.append(f"median={median:.4f} < expected_min {bands['expected_median'] * 0.5:.4f}")

    return {
        "within_band": len(deviations) == 0,
        "query_type": query_type or "analytical",
        "deviations": deviations,
        "bands_used": bands,
    }


def _resolve_country_source_ids(con, country_filter: list[str]) -> set[str]:
    """Return source_ids whose sources.country column matches any of the requested countries.

    Builds a broad alias set (lower-cased) so 'US' matches 'united states', etc.
    Returns empty set if the sources table has no country data.
    """
    if not country_filter:
        return set()
    variants: set[str] = set()
    for c in country_filter:
        variants.add(c.lower())
        for alias, aliases in _COUNTRY_ALIASES.items():
            if alias == c.lower():
                variants.update(v.lower() for v in aliases)
    if not variants:
        return set()
    try:
        ph = ",".join("?" for _ in variants)
        rows = con.execute(
            f"SELECT source_id FROM sources WHERE LOWER(country) IN ({ph})",
            list(variants),
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception as exc:
        log.warning("_resolve_country_source_ids failed (country_filter=%s): %s", country_filter, exc)
        return set()


def _apply_country_filter(
    merged: dict[str, dict],
    country_source_ids: set[str],
    pass1_min_k: int = 5,
    fallback_penalty: float = 0.35,
) -> tuple[dict[str, dict], str]:
    """Hard country filter with automatic Pass-2 fallback.

    Pass 1 (strict): keep only chunks from country-tagged sources.
    Pass 2 (fallback): if Pass 1 has < pass1_min_k chunks, keep everything
    but apply a score penalty to non-country chunks so they rank lower.

    Returns (filtered_merged, pass_label) where pass_label is 'pass1' or 'pass2'.
    """
    if not country_source_ids:
        return merged, "no_filter"

    pass1 = {cid: e for cid, e in merged.items() if e["source_id"] in country_source_ids}
    if len(pass1) >= pass1_min_k:
        return pass1, "pass1"

    # Pass 2: penalise non-country chunks
    result: dict[str, dict] = {}
    for cid, e in merged.items():
        entry = {**e}
        if e["source_id"] not in country_source_ids:
            entry["hybrid_score"] = max(0.0, entry["hybrid_score"] - fallback_penalty)
        result[cid] = entry
    return result, "pass2"


# ── Instrument/treaty detection for metadata-first filtering ──
_QUERY_INSTRUMENT_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bunclos\b|law\s+of\s+the\s+sea|montego\s+bay|article\s+\d+.*unclos", re.I), "UNCLOS"),
    (re.compile(r"\bnato\b|north\s+atlantic|collective\s+defense", re.I), "NATO"),
    (re.compile(r"\barctic\s+council\b|caff|eppr|pame|sdwg|amap", re.I), "Arctic Council"),
    (re.compile(r"\bimo\b|polar\s+code|marpol|solas", re.I), "IMO"),
    (re.compile(r"\bsvalbard\b|spitsbergen", re.I), "Svalbard Treaty"),
    (re.compile(r"\bilo\s*(convention)?\s*169\b|indigenous.*convention", re.I), "ILO 169"),
    (re.compile(r"\bun\s+charter\b|united\s+nations\s+charter", re.I), "UN Charter"),
    (re.compile(r"\bparis\s+agreement\b|unfccc|climate\s+convention", re.I), "Paris Agreement"),
    (re.compile(r"\bsar\s+agreement\b|search\s+and\s+rescue", re.I), "SAR Agreement"),
]

_INSTRUMENT_BOOST = 1.3  # 30% RRF score boost for chunks from matching instrument (legacy, now in profile)

# ── Conditional authority multipliers (MVP #2) ──────────────────────────
# Authority only amplifies chunks that are already minimally relevant
# (above the RRF floor).  This prevents weakly-related treaty paragraphs
# from floating above the best topical match.
_AUTHORITY_MULTIPLIER_TIER1 = 1.10  # top-tier official sources
_AUTHORITY_MULTIPLIER_TIER2 = 1.05  # secondary official sources
_AUTHORITY_MULTIPLIER_TIER3 = 1.00  # no boost (baseline)
_AUTHORITY_MULTIPLIER_CURATED = 1.03  # small curated-corpus bonus
_DOC_TYPE_MULTIPLIER = 1.06  # preferred doc-type for query type
_OFFICIAL_PRIMARY_MULTIPLIER = 1.04  # nation-authored official sources

# Floor: chunks below this RRF score get NO authority/metadata boosts.
# Two-pronged: absolute minimum (never boost true junk) plus a query-type-
# relative floor (adapts to profile).  Authority gate = max of both.
_AUTHORITY_FLOOR_ABSOLUTE = 0.008  # hard minimum — below this is always junk
_AUTHORITY_FLOOR_FRACTION = 0.50  # relative floor = pre_gate_threshold * this


# ── Query-type classification (rule-based fallback) ──
_LEGAL_PROVISION_PATTERN = re.compile(
    r"\b(article\s+\d+|section\s+\d+|paragraph\s+\d+|provision|clause|"
    r"what\s+does\s+.*\s+say|text\s+of|exact\s+wording|stipulate[sd]?|prescribe[sd]?)\b",
    re.I,
)

_COMPARISON_PATTERN = re.compile(
    r"\b(compar[ei]|differ|contrast|versus|vs\.?|between\s+\w+\s+and|"
    r"similarities|distinction|"
    r"(?:US|Russia|Norway|Canada|Denmark|China|Sweden|Finland|Iceland)"
    r"\s+(?:and|vs\.?)\s+"
    r"(?:US|Russia|Norway|Canada|Denmark|China|Sweden|Finland|Iceland))\b",
    re.I,
)

_FACTUAL_PATTERN = re.compile(
    r"\b(how\s+many|how\s+much|when\s+(?:did|was|is|were)|where\s+is|"
    r"what\s+(?:is|are|was|were)\s+the\s+(?:number|count|date|status|name|list|size|total)|"
    r"does\s+\w+\s+have|is\s+there\s+a|how\s+large)\b",
    re.I,
)


def _classify_query_type_fallback(query: str) -> str:
    """Rule-based query type classification when LLM is unavailable.

    Returns one of: 'legal_provision', 'comparison', 'factual', 'analytical'.
    Defaults to 'analytical' (broadest retrieval) when uncertain.
    """
    if _LEGAL_PROVISION_PATTERN.search(query):
        return "legal_provision"
    if _COMPARISON_PATTERN.search(query):
        return "comparison"
    if _FACTUAL_PATTERN.search(query):
        return "factual"
    return "analytical"


# ── Rule-based constraint extraction fallback ──
_TIMEFRAME_PATTERN = re.compile(
    r"(?:(?:post|pre|since|before|after|from|until)[\s\-]*)(\d{4})"
    r"|(\d{4})\s*[-–]\s*(\d{4}|present|today|now)"
    r"|(\d{4})",
    re.I,
)
_JURISDICTION_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bnorthern\s+sea\s+route\b|\bnsr\b", re.I), "Northern Sea Route"),
    (re.compile(r"\bnorthwest\s+passage\b|\bnwp\b", re.I), "Northwest Passage"),
    (re.compile(r"\bcontinental\s+shelf\b", re.I), "continental shelf"),
    (re.compile(r"\beez\b|\bexclusive\s+economic\s+zone\b", re.I), "EEZ"),
    (re.compile(r"\bhigh\s+seas\b", re.I), "high seas"),
    (re.compile(r"\bsvalbard\b|\bspitsbergen\b", re.I), "Svalbard"),
    (re.compile(r"\bbarents\b", re.I), "Barents Sea"),
    (re.compile(r"\bbering\b", re.I), "Bering Strait"),
    (re.compile(r"\bbeaufort\b", re.I), "Beaufort Sea"),
    (re.compile(r"\blomonosov\b", re.I), "Lomonosov Ridge"),
    (re.compile(r"\bgiuk\b", re.I), "GIUK Gap"),
]


def _extract_constraints_fallback(query: str) -> dict:
    """Rule-based constraint extraction when LLM query understanding fails.

    Reuses existing helpers:
    - _QUERY_INSTRUMENT_PATTERNS for instrument detection
    - _extract_comparison_entities() for actors (canonical country names)
    - _TIMEFRAME_PATTERN for temporal scope
    - _JURISDICTION_PATTERNS for jurisdictional context

    Returns dict with keys: instrument, actors, timeframe, jurisdiction.
    """
    # Instrument: reuse existing 9-pattern detection
    instrument = None
    for pat, inst_name in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(query):
            instrument = inst_name
            break

    # Actors: reuse comparison entity extraction (handles all countries + aliases)
    actors = _extract_comparison_entities(query)

    # Timeframe: extract year ranges or relative temporal markers
    timeframe = None
    tf_match = _TIMEFRAME_PATTERN.search(query)
    if tf_match:
        if tf_match.group(2) and tf_match.group(3):
            # Range: "1996-present", "2014-2022"
            timeframe = f"{tf_match.group(2)}-{tf_match.group(3)}"
        elif tf_match.group(1):
            # Relative: "post-2022", "since 2014"
            prefix = (
                query[max(0, tf_match.start() - 10) : tf_match.start()].strip().split()[-1]
                if tf_match.start() > 0
                else ""
            )
            if prefix.lower() in ("post", "since", "after", "from"):
                timeframe = f"post-{tf_match.group(1)}"
            elif prefix.lower() in ("pre", "before", "until"):
                timeframe = f"pre-{tf_match.group(1)}"
            else:
                timeframe = tf_match.group(1)
        elif tf_match.group(4):
            timeframe = tf_match.group(4)

    # Jurisdiction: match known Arctic jurisdictional areas
    jurisdiction = None
    for pat, jur_name in _JURISDICTION_PATTERNS:
        if pat.search(query):
            jurisdiction = jur_name
            break

    return {
        "instrument": instrument,
        "actors": actors,
        "timeframe": timeframe,
        "jurisdiction": jurisdiction,
    }


# ── HyDE drift detection ──
def _check_hyde_drift(hyde_doc: str, query: str, query_constraints: dict) -> tuple[bool, list[str]]:
    """Deterministic post-check for HyDE document drift.

    Compares entities/instruments in the HyDE document against those in the query
    and query_constraints. If HyDE introduces NEW countries, organizations, or
    treaties not present in the query, drift is detected.

    Returns:
        (drift_detected: bool, new_entities: list[str])
    """
    if not hyde_doc:
        return False, []

    # Extract entities from the query
    query_actors = set(a.lower() for a in _extract_comparison_entities(query))
    # Include LLM-extracted actors too (already normalized)
    constraint_actors = set(a.lower() for a in (query_constraints.get("actors") or []))
    all_query_actors = query_actors | constraint_actors

    # Extract instruments from the query
    query_instruments: set[str] = set()
    for pat, inst_name in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(query):
            query_instruments.add(inst_name.lower())

    # Also add LLM-extracted instrument
    qi = query_constraints.get("instrument")
    if qi:
        query_instruments.add(qi.lower())

    # Extract entities from the HyDE document
    hyde_actors = set(a.lower() for a in _extract_comparison_entities(hyde_doc))

    # Extract instruments from HyDE
    hyde_instruments: set[str] = set()
    for pat, inst_name in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(hyde_doc):
            hyde_instruments.add(inst_name.lower())

    # Check for NEW entities/instruments in HyDE not in query
    new_actors = hyde_actors - all_query_actors
    new_instruments = hyde_instruments - query_instruments

    # Filter out "Arctic Council" as it's a domain-generic term that often appears
    new_actors.discard("arctic council")

    new_entities = sorted(new_actors | new_instruments)

    if new_entities:
        return True, new_entities
    return False, []


# ── Query-type routing profiles ──
# Each profile adjusts retrieval behavior for optimal results per query type.
_QUERY_ROUTING_PROFILES: dict[str, dict] = {
    "legal_provision": {
        "k_multiplier": 0.75,  # fewer chunks (precise text)
        "fetch_k_multiplier": 2,  # but search deeper for exact match
        "instrument_boost": 1.5,  # 50% boost — instrument match critical
        "pre_gate_threshold": 0.025,  # slightly lower — legal text may be sparse
        "max_per_source": 4,  # legacy (unused after MVP #3, kept for compat)
        "pre_rerank_max_per_src": 10,  # broad pool — treaties have many relevant articles
        "post_rerank_max_per_src": 4,  # final diversity cap (treaty exception can raise to 5)
        "lane_weight_bm25": 1.4,  # favor lexical for exact article text
        "lane_weight_vec": 0.9,  # de-emphasize semantic drift on legal provisions
        "sub_q_weight": 0.25,  # sub-queries less useful for precise provisions
    },
    "comparison": {
        "k_multiplier": 1.5,  # need chunks from multiple countries
        "fetch_k_multiplier": 4,  # search broadly across sources
        "instrument_boost": 1.0,  # no instrument boost (cross-cutting)
        "pre_gate_threshold": 0.020,  # lower — comparison is inherently scattered
        "max_per_source": 3,  # legacy
        "pre_rerank_max_per_src": 10,  # broad for cross-country evidence
        "post_rerank_max_per_src": 3,  # tight — source diversity critical for comparisons
        "lane_weight_bm25": 0.9,  # slightly lower lexical; country names still need BM25
        "lane_weight_vec": 1.3,  # favor semantic for cross-country matching
        "sub_q_weight": 0.40,  # sub-queries help multi-country coverage
    },
    "factual": {
        "k_multiplier": 0.5,  # fewer chunks needed
        "fetch_k_multiplier": 2,
        "instrument_boost": 1.3,  # standard
        "pre_gate_threshold": 0.035,  # higher — factual needs confident retrieval
        "max_per_source": 4,  # legacy
        "pre_rerank_max_per_src": 8,  # moderate
        "post_rerank_max_per_src": 4,
        "lane_weight_bm25": 1.1,  # slightly favor lexical for named entities/dates
        "lane_weight_vec": 1.1,  # balanced semantic
        "sub_q_weight": 0.35,  # standard sub-query weight
    },
    "analytical": {
        "k_multiplier": 1.0,  # standard (default / current behavior)
        "fetch_k_multiplier": 3,
        "instrument_boost": 1.3,  # standard
        "pre_gate_threshold": 0.030,  # standard
        "max_per_source": 4,  # legacy
        "pre_rerank_max_per_src": 8,  # moderate
        "post_rerank_max_per_src": 4,
        "lane_weight_bm25": 1.0,  # matches current global default
        "lane_weight_vec": 1.2,  # matches current global default
        "sub_q_weight": 0.35,  # matches current global default
    },
}

# ── Dual-profile routing: secondary type for low-confidence classifications ──
_SECONDARY_TYPE: dict[str, str] = {
    "legal_provision": "analytical",
    "analytical": "factual",
    "comparison": "analytical",
    "factual": "analytical",
}
_SECONDARY_RRF_WEIGHT = 0.5  # secondary profile contributes at 50% weight


def _extract_query_constraints(query: str) -> dict:
    """Extract metadata constraints (instrument/treaty) from query text.

    Returns dict with optional 'instrument' key if a specific legal framework
    is detected in the query.
    """
    constraints = {}
    for pat, instrument in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(query):
            constraints["instrument"] = instrument
            break
    return constraints


def _resolve_instrument_source_ids(con, instrument: str) -> set[str]:
    """Return source_ids whose instrument column matches the target.

    Case-insensitive matching. Returns empty set if instrument column
    doesn't exist or has no matching data.
    """
    try:
        rows = con.execute(
            "SELECT source_id FROM sources WHERE LOWER(instrument) = LOWER(?)",
            (instrument,),
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception:
        return set()


def _resolve_doc_type_source_ids(con, doc_types: list[str]) -> set[str]:
    """Return source_ids whose doc_type matches any of the given canonical types."""
    if not doc_types:
        return set()
    try:
        ph = ",".join("?" for _ in doc_types)
        rows = con.execute(
            f"SELECT source_id FROM sources WHERE LOWER(doc_type) IN ({ph})",
            [dt.lower() for dt in doc_types],
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception:
        return set()


def _resolve_expression_type_source_ids(con, expression_types: list[str]) -> set[str]:
    """Return source_ids matching any of the given policy_expression_type values."""
    if not expression_types:
        return set()
    try:
        ph = ",".join("?" for _ in expression_types)
        rows = con.execute(
            f"SELECT source_id FROM sources WHERE LOWER(policy_expression_type) IN ({ph})",
            [et.lower() for et in expression_types],
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception:
        return set()


def _resolve_authority_tier_source_ids(con, max_tier: int) -> set[str]:
    """Return source_ids with authority_tier <= max_tier (lower = more authoritative)."""
    try:
        rows = con.execute(
            "SELECT source_id FROM sources WHERE authority_tier IS NOT NULL AND authority_tier <= ?",
            (max_tier,),
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception:
        return set()


# ── Doc_type preference per query type (uses canonical values from backfill) ──
_DOC_TYPE_PREFERENCE: dict[str, list[str]] = {
    "legal_provision": ["treaty_text", "statute_regulation"],
    "comparison": [],  # all doc_types equally relevant for cross-country comparison
    "factual": ["official_policy_strategy", "treaty_text", "statute_regulation"],
    "analytical": ["official_policy_strategy", "analysis_report"],
}

# ── Policy expression type preference per query type (Phase 4) ──
_EXPRESSION_TYPE_MULTIPLIER = 1.05
_EXPRESSION_TYPE_PREFERENCE: dict[str, list[str]] = {
    "legal_provision": ["legal_instrument", "official_policy_text"],
    "factual": ["official_policy_text", "official_statement", "legal_instrument"],
    "comparison": ["official_policy_text", "official_statement"],
    "analytical": ["analysis", "official_statement"],
}

# ── Query-type-specific tier-1 override (Phase 4) ──
# Legal provision queries deserve stronger tier-1 boost (treaties/statutes ARE the answer)
_AUTHORITY_TIER1_OVERRIDE: dict[str, float] = {
    "legal_provision": 1.15,
}

# ── Authoritative publisher types for pre-gate diversity (Phase 4) ──
_AUTHORITATIVE_PUBLISHER_TYPES = frozenset({"government_ministry", "military", "parliament", "io"})

# RRF constant for floor calculations (must match curated_retrieve)
_RRF_K = 60
# Legacy additive rank credits — replaced by conditional multipliers (MVP #2).
# Kept for reference; no longer used in scoring.
# _RANK_CREDIT_DOC_TYPE = 3
# _RANK_CREDIT_TIER1 = 4
# _RANK_CREDIT_TIER2 = 2
# _RANK_CREDIT_OFFICIAL_PRIMARY = 2
_OP_BOOST_QUERY_TYPES = frozenset({"legal_provision", "factual"})

# ── Freshness-aware scoring ──
# For recency-intent queries, stale sources are downweighted even if Tier-1,
# UNLESS they are foundational law (treaties/statutes which don't expire).
_FRESHNESS_WEIGHTS = {"current": 1.0, "aging": 0.85, "stale": 0.55, "outdated": 0.30, "unknown": 0.75}
_FRESHNESS_FOUNDATIONAL_TYPES = frozenset({"treaty_text", "statute_regulation"})
_FRESHNESS_FLOOR = 0.30  # never downweight below this (even outdated Tier-1)
_RECENCY_QUERY_SIGNALS = re.compile(
    r"\b(current|currently|latest|recent|recently|ongoing|as\s+of\s+now|"
    r"at\s+present|today|newest|modern|up\s+to\s+date|20(?:2[3-9]|3\d))\b",
    re.IGNORECASE,
)

# ── Cached official_primary source_ids ──
_official_primary_cache: set | None = None
_official_primary_cache_ts: float = 0.0
_PERSPECTIVE_CACHE_TTL = 300.0  # seconds


def _get_official_primary_ids(con) -> set:
    """Return cached set of source_ids with source_perspective='official_primary'."""
    global _official_primary_cache, _official_primary_cache_ts
    now = _time_module.monotonic()
    if _official_primary_cache is not None and (now - _official_primary_cache_ts) < _PERSPECTIVE_CACHE_TTL:
        return _official_primary_cache
    try:
        rows = con.execute("SELECT source_id FROM sources WHERE source_perspective = 'official_primary'").fetchall()
        _official_primary_cache = {r["source_id"] for r in rows}
    except Exception:
        _official_primary_cache = set()
    _official_primary_cache_ts = now
    return _official_primary_cache


# ── Authority-first retrieval mode ──
# For legal_provision queries with explicit instrument mentions, require primary
# legal authority sources (tier ≤ 2 + primary doc_types) before falling back to
# commentary/analysis.  Phase-2 fallback restores the full merged set if the
# authority set yields fewer than _AUTHORITY_FIRST_MIN_K chunks.
_AUTHORITY_FIRST_MIN_K = 5
_AUTHORITY_FIRST_DOC_TYPES = frozenset(
    {
        "treaty_text",
        "statute_regulation",
        "doctrine_manual",
        "guidance_memo",
    }
)


# ── Conditional expansion heuristics ──
_EXPANSION_TRIGGERS = re.compile(
    r"\b(it|its|they|them|their|this|these|those|such|said|the\s+above|aforementioned"
    r"|herein|thereof|therein|pursuant|provided\s+that|subject\s+to|notwithstanding"
    r"|paragraph\s+\d+|article\s+\d+|section\s+\d+)\b",
    re.I,
)

_TRUNCATION_SIGNALS = re.compile(
    r"^[a-z]|^\d+\)|^\([a-z]\)|^and\b|^or\b|^but\b|^however\b|^provided\b|^unless\b",
)


def _needs_expansion(chunk_text: str) -> bool:
    """Check if a chunk has unresolved references or truncated boundaries
    that would benefit from sibling context.

    Returns True if expansion is recommended (default-safe: expands when in doubt).
    """
    if not chunk_text or len(chunk_text) < 50:
        return True  # Too short — needs context

    # Check for unresolved references (pronouns, legal cross-refs)
    if _EXPANSION_TRIGGERS.search(chunk_text):
        return True

    # Check if chunk starts mid-sentence (truncated at boundary)
    first_line = chunk_text.strip().split("\n")[0].strip()
    if _TRUNCATION_SIGNALS.match(first_line):
        return True

    return False


# ── Legal anchor detection for legal_provision queries ──
_LEGAL_REF_PATTERN = re.compile(
    r"\b(?:articles?|art\.?)\s+(\d+(?:\s*[\(\)a-z0-9,]+)*)"
    r"|\b(?:sections?|sec\.?)\s+(\d+(?:\.\d+)*(?:\s*[\(\)a-z0-9,]+)*)"
    r"|\b(?:paragraphs?|para\.?)\s+(\d+(?:\.\d+)*)",
    re.I,
)
_LEGAL_REF_MULTI = re.compile(
    r"\b(?:articles?|art\.?)\s+(\d+)\s+(?:and|,)\s+(\d+)",
    re.I,
)
# Flexible matching: "article 234" matches "Art. 234", "Article 234", etc.
_LEGAL_REF_FLEXIBLE = re.compile(
    r"(?:articles?|art\.?)\s*\.?\s*{ref}|(?:sections?|sec\.?)\s*\.?\s*{ref}|(?:paragraphs?|para\.?)\s*\.?\s*{ref}",
    re.I,
)


def _extract_legal_references(text: str) -> list[str]:
    """Extract legal article/section/paragraph references from text.

    Normalizes to base refs: "article 234(1)(a)" → "article 234".
    Handles "Articles 56 and 58" → ["article 56", "article 58"].
    Returns de-duplicated list of normalized reference strings.
    """
    refs: list[str] = []
    seen: set[str] = set()

    # Handle "Articles X and Y" patterns first
    for m in _LEGAL_REF_MULTI.finditer(text):
        for num in (m.group(1), m.group(2)):
            ref = f"article {num}"
            if ref not in seen:
                refs.append(ref)
                seen.add(ref)

    # Handle individual references
    for m in _LEGAL_REF_PATTERN.finditer(text):
        if m.group(1):
            # Article reference — extract base number
            base_num = re.match(r"(\d+)", m.group(1))
            if base_num:
                ref = f"article {base_num.group(1)}"
        elif m.group(2):
            base_num = re.match(r"(\d+(?:\.\d+)*)", m.group(2))
            if base_num:
                ref = f"section {base_num.group(1)}"
        elif m.group(3):
            base_num = re.match(r"(\d+(?:\.\d+)*)", m.group(3))
            if base_num:
                ref = f"paragraph {base_num.group(1)}"
        else:
            continue
        if ref not in seen:
            refs.append(ref)
            seen.add(ref)

    return refs


def _chunk_has_legal_ref(chunk_text: str, ref: str) -> bool:
    """Check if a chunk text contains a legal reference using flexible matching.

    "article 234" matches "Art. 234", "Article 234", "art 234", etc.
    """
    # Parse ref into type + number
    parts = ref.split(maxsplit=1)
    if len(parts) != 2:
        return False
    ref_num = re.escape(parts[1])
    # Build flexible pattern
    pat = re.compile(
        (
            rf"\b(?:articles?|art\.?)\s*\.?\s*{ref_num}\b"
            if parts[0].startswith("article")
            else (
                rf"\b(?:sections?|sec\.?)\s*\.?\s*{ref_num}\b"
                if parts[0].startswith("section")
                else rf"\b(?:paragraphs?|para\.?)\s*\.?\s*{ref_num}\b"
            )
        ),
        re.I,
    )
    return bool(pat.search(chunk_text))


_PRIMARY_SOURCE_DOC_TYPES = frozenset({"treaty_text", "statute_regulation", "official_policy_strategy"})


def _has_legal_anchor(
    query: str,
    sorted_merged: list[dict],
    con,
    top_k: int = 10,
) -> dict:
    """Check if top-k retrieved chunks contain the actual legal text for referenced articles.

    Returns structured result:
        {
            "applicable": bool,       # False if no legal refs in query
            "refs_found": [...],       # refs with at least one primary-source hit
            "refs_missing": [...],     # refs without primary-source hit
            "anchor_found": bool,      # True if ALL refs have at least one hit
        }
    """
    legal_refs = _extract_legal_references(query)
    if not legal_refs:
        return {
            "applicable": False,
            "refs_found": [],
            "refs_missing": [],
            "anchor_found": True,  # Not applicable = pass
        }

    # Resolve primary source IDs (treaty_text, statute_regulation)
    primary_source_ids = _resolve_doc_type_source_ids(con, list(_PRIMARY_SOURCE_DOC_TYPES))

    top_chunks = sorted_merged[:top_k]
    refs_found: list[str] = []
    refs_missing: list[str] = []
    anchor_chunk_ids: list[str] = []  # chunk_ids containing primary-source legal text

    for ref in legal_refs:
        found = False
        for chunk in top_chunks:
            if chunk.get("source_id") in primary_source_ids:
                if _chunk_has_legal_ref(chunk.get("text", ""), ref):
                    found = True
                    cid = chunk.get("chunk_id", "")
                    if cid and cid not in anchor_chunk_ids:
                        anchor_chunk_ids.append(cid)
                    break
        if found:
            refs_found.append(ref)
        else:
            refs_missing.append(ref)

    return {
        "applicable": True,
        "refs_found": refs_found,
        "refs_missing": refs_missing,
        "anchor_found": len(refs_missing) == 0,
        "anchor_chunk_ids": anchor_chunk_ids,
    }


def _build_anchor_corrective_query(instrument: str | None, missed_refs: list[str]) -> str:
    """Build targeted BM25 query for missing legal references.

    Examples:
        ("UNCLOS", ["article 234", "article 76"]) → "UNCLOS article 234 article 76 text"
        (None, ["article 234"]) → "article 234 text"
    """
    parts: list[str] = []
    if instrument:
        parts.append(instrument)
    parts.extend(missed_refs)
    parts.append("text")
    return " ".join(parts)


_VEC_RRF_WEIGHT = 1.5  # Vector results weighted 1.5x in RRF fusion (Anthropic research validated)


def _corrective_reformulate(query: str, gate: dict) -> str | None:
    """Generate a broader/simpler query when retrieval fails the pre-gate.

    Uses gate signals to pick the reformulation strategy:
    - agreement_weak → BM25 and vector disagree → broaden with domain keywords
    - score_weak → weak scores overall → inject legal anchors for better recall
    - default → append Arctic policy context

    No LLM call — pure rule-based broadening for zero latency.
    Returns None if no useful reformulation is possible.
    """
    signals = gate.get("signals", {})

    if signals.get("agreement_weak"):
        # BM25 and vector disagree — try broader keyword query with domain context
        broadened = _keyword_rewrite(query)
        if broadened and broadened != query:
            return broadened + " Arctic policy international"
        return query + " Arctic policy"

    if signals.get("score_weak"):
        # Weak scores overall — inject legal anchors for better recall
        anchored = _legal_anchor_rewrite(_keyword_rewrite(query))
        if anchored and anchored != query:
            return anchored
        return _keyword_rewrite(query) + " Arctic international law"

    # Default: broaden with domain context
    return query + " Arctic international law policy"


def _row_to_chunk_data(r, cid: str) -> dict:
    """Convert a DB row to the chunk_data dict, including Phase 1.1 fields."""
    d = {
        "source_id": r["source_id"],
        "title": r["title"],
        "canonical_url": r["canonical_url"],
        "chunk_id": cid,
        "text": r["text"],
        "location": r["location"],
        "parent_chunk_id": r["parent_chunk_id"],
        "published_year": r["published_year"],
        "fetched_at": r["fetched_at"],
        "source_perspective": r["source_perspective"],
        "country": r["country"],
    }
    # Phase 1.1 fields (gracefully handle missing columns in older DBs)
    for col in (
        "publisher_country",
        "publisher_entity",
        "publisher_type",
        "subject_countries",
        "authorship_role",
        "policy_expression_type",
        "nation_position_strength",
        "nation_position_confidence",
        "evidence_class",
        "is_policy_attributable",
        "effective_date",
        "supersedes_source_id",
        "policy_state",
    ):
        try:
            d[col] = r[col]
        except (IndexError, KeyError):
            pass
    return d


_SOURCE_SELECT_COLS = (
    "s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, "
    "c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country, "
    "s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries, "
    "s.authorship_role, s.policy_expression_type, s.nation_position_strength, "
    "s.nation_position_confidence, s.evidence_class, s.is_policy_attributable, "
    "s.effective_date, s.supersedes_source_id, s.policy_state"
)

_FTS_SOURCE_SELECT_COLS = (
    "s.source_id, s.title, s.canonical_url, "
    "c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, "
    "s.source_perspective, s.country, "
    "s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries, "
    "s.authorship_role, s.policy_expression_type, s.nation_position_strength, "
    "s.nation_position_confidence, s.evidence_class, s.is_policy_attributable, "
    "s.effective_date, s.supersedes_source_id, s.policy_state"
)


def curated_retrieve(db_path: str, query: str, k: int = 20, country_filter: list[str] | None = None) -> EvidencePack:
    """
    Multi-query hybrid BM25 + vector retrieval with structure-aware ranking.

    Uses LLM-powered query understanding (HyDE + decomposition) when available,
    falling back to rule-based rewrites. All ranked lists are fused via RRF with
    vector results weighted 1.5x. A 3-signal pre-gate flags INSUFFICIENT_EVIDENCE
    before expensive LLM evaluation, with one corrective retrieval retry.
    Falls back to BM25-only if embeddings are not available.
    """
    if not os.path.exists(db_path):
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "db_missing"})

    # Normalize query: strip trailing punctuation so "US policy?" == "US policy." == "US policy"
    query = re.sub(r"[\s?.!,;:]+$", "", query.strip())
    query = re.sub(r"\s{2,}", " ", query).strip()
    if not query:
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "empty_query"})

    # ── LLM query understanding (HyDE + decomposition + type classification) or rule-based fallback ──
    from app.config import QUERY_UNDERSTANDING_ENABLED

    qu_result = _query_understanding(query) if QUERY_UNDERSTANDING_ENABLED else None
    hyde_doc = None
    type_confidence = "medium"
    qu_constraints = {"instrument": None, "actors": [], "timeframe": None, "jurisdiction": None}
    hyde_fallback_used = False
    hyde_fallback_reason: str | None = None
    hyde_llm_len = 0
    sub_queries_fallback_used = False
    if qu_result:
        query_variants = qu_result["sub_queries"]
        hyde_doc = qu_result.get("hypothetical_document")
        query_type = qu_result.get("query_type", "analytical")
        type_confidence = qu_result.get("type_confidence", "medium")
        qu_constraints = qu_result.get("constraints", qu_constraints)
        hyde_fallback_used = qu_result.get("hyde_fallback_used", False)
        hyde_fallback_reason = qu_result.get("hyde_fallback_reason")
        hyde_llm_len = qu_result.get("hyde_llm_len", len(hyde_doc) if hyde_doc else 0)
        sub_queries_fallback_used = qu_result.get("sub_queries_fallback_used", False)
        # Classify mode: "llm" if LLM provided useful output, "llm_degraded" if both
        # HyDE and sub-queries fell back, "rule_based" if QU returned None
        if hyde_fallback_used and sub_queries_fallback_used:
            qu_mode = "llm_degraded"
        else:
            qu_mode = "llm"
    else:
        query_type = _classify_query_type_fallback(query)
        query_variants = _rewrite_queries_fallback(query, query_type)
        qu_mode = "rule_based"

    # ── Constraint extraction: UNION LLM + rule-based actors, merge other fields ──
    regex_constraints = _extract_constraints_fallback(query)
    full_constraints = {
        # LLM takes precedence for instrument/timeframe/jurisdiction; regex as fallback
        "instrument": qu_constraints.get("instrument") or regex_constraints.get("instrument"),
        "timeframe": qu_constraints.get("timeframe") or regex_constraints.get("timeframe"),
        "jurisdiction": qu_constraints.get("jurisdiction") or regex_constraints.get("jurisdiction"),
        # Actors: UNION of LLM + regex, deduplicated
        "actors": sorted(
            set(a.strip() for a in (qu_constraints.get("actors") or []) if a and a.strip())
            | set(regex_constraints.get("actors") or [])
        ),
    }

    if type_confidence == "low":
        log.info("type_confidence=low for query_type=%s — query=%r", query_type, query[:60])

    # ── Apply query-type routing profile ──
    from app.config import QUERY_ROUTING_ENABLED, DUAL_PROFILE_ENABLED

    if QUERY_ROUTING_ENABLED:
        profile = _QUERY_ROUTING_PROFILES.get(query_type, _QUERY_ROUTING_PROFILES["analytical"])
    else:
        profile = _QUERY_ROUTING_PROFILES["analytical"]  # standard behavior

    effective_k = max(4, int(k * profile["k_multiplier"]))
    fetch_k = min(effective_k * profile["fetch_k_multiplier"], 80)

    # ── Per-profile RRF lane weights (precedence: env override > profile > global) ──
    _bm25_env = _env_float("LANE_WEIGHT_BM25_OVERRIDE")
    _vec_env = _env_float("LANE_WEIGHT_VEC_OVERRIDE")
    _subq_env = _env_float("SUB_Q_WEIGHT_OVERRIDE")

    eff_lane_bm25 = _bm25_env if _bm25_env is not None else profile.get("lane_weight_bm25", _LANE_WEIGHT_BM25)
    eff_lane_vec = _vec_env if _vec_env is not None else profile.get("lane_weight_vec", _LANE_WEIGHT_VEC)
    eff_sub_q_weight = _subq_env if _subq_env is not None else profile.get("sub_q_weight", _SUB_Q_WEIGHT)

    # Clamp to safe bounds (prevents runaway overrides)
    eff_lane_bm25 = max(0.1, min(2.0, eff_lane_bm25))
    eff_lane_vec = max(0.1, min(2.0, eff_lane_vec))
    eff_sub_q_weight = max(0.1, min(0.6, eff_sub_q_weight))

    # Determine weight origin for diagnostics
    _used_env = (_bm25_env is not None) or (_vec_env is not None) or (_subq_env is not None)
    _rrf_weights_origin = "env_override" if _used_env else "profile"

    log.debug(
        "query_type=%s k=%d->%d fetch_k=%d lane_bm25=%.2f lane_vec=%.2f sub_q=%.2f origin=%s",
        query_type,
        k,
        effective_k,
        fetch_k,
        eff_lane_bm25,
        eff_lane_vec,
        eff_sub_q_weight,
        _rrf_weights_origin,
    )

    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)

        # ── Check embeddings availability once ──
        from app.config import VECTOR_SEARCH_ENABLED

        has_embeddings = False
        if VECTOR_SEARCH_ENABLED:
            try:
                _emb_row = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()
                has_embeddings = (_emb_row[0] if _emb_row else 0) > 0
            except Exception:
                pass

        # ── Resolve country source IDs early (for pre-filtered vector search) ──
        country_source_ids: set[str] = set()
        _vec_filter_source_ids: frozenset[str] | None = None
        if country_filter:
            country_source_ids = _resolve_country_source_ids(con, country_filter)
            if country_source_ids:
                _vec_filter_source_ids = frozenset(country_source_ids)

        # ── Multi-query retrieval: BM25 + vector per query variant ──
        RRF_K = 60
        all_contribs: list[RRFContribution] = []
        rrf_scores: dict[str, float] = {}  # populated by fusion
        contrib_trace: dict[str, list[RRFContribution]] = {}  # populated by fusion
        n_rrf_capped = 0
        chunk_data: dict[str, dict] = {}
        total_bm25_hits = 0
        total_vec_hits = 0
        primary_bm25_ids: list[str] = []
        primary_vec_ids: list[str] = []
        hyde_drift_detected = False
        hyde_drift_entities: list[str] = []

        # ── Feature flags for IDF + selective expansion ──
        from app.config import (
            IDF_BM25_ENABLED,
            SELECTIVE_SYNONYM_EXPANSION_ENABLED,
            BM25_TOP_IDF,
            BM25_MUST_TERMS,
            BM25_FORCE_COUNTRY,
            BM25_FORCE_INSTRUMENT,
            SYNONYM_ANCHOR_THRESHOLD,
        )

        idf_info_primary: dict = {}
        expansion_info_primary: dict = {}

        for q_idx, q_variant in enumerate(query_variants):
            # ── Selective synonym expansion (gate behind BM25 probe) ──
            if SELECTIVE_SYNONYM_EXPANSION_ENABLED and q_idx == 0:
                expanded, expansion_info_primary = _selective_expand_query(
                    q_variant,
                    db_path,
                    anchor_threshold=SYNONYM_ANCHOR_THRESHOLD,
                )
            else:
                expanded = _expand_query(q_variant)

            # ── IDF-weighted BM25 token selection ──
            if IDF_BM25_ENABLED:
                fts_q, _idf_info = _sanitize_fts_query_idf(
                    expanded,
                    db_path,
                    top_idf=BM25_TOP_IDF,
                    must_terms=BM25_MUST_TERMS,
                    force_country=BM25_FORCE_COUNTRY,
                    force_instrument=BM25_FORCE_INSTRUMENT,
                )
                if q_idx == 0:
                    idf_info_primary = _idf_info
            else:
                fts_q = _sanitize_fts_query(expanded)

            # BM25 retrieval
            try:
                bm25_rows = con.execute(
                    """
                    SELECT s.source_id, s.title, s.canonical_url,
                           c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                    FROM chunks_fts f
                    JOIN chunks c ON c.rowid = f.rowid
                    JOIN sources s ON s.source_id = c.source_id
                    WHERE chunks_fts MATCH ?
                    ORDER BY bm25(chunks_fts)
                    LIMIT ?
                    """,
                    (fts_q, fetch_k),
                ).fetchall()
            except Exception:
                bm25_rows = []

            total_bm25_hits += len(bm25_rows)
            bm25_chunk_ids: list[str] = []
            for r in bm25_rows:
                cid = r["chunk_id"]
                bm25_chunk_ids.append(cid)
                if cid not in chunk_data:
                    chunk_data[cid] = _row_to_chunk_data(r, cid)
            qw = _PRIMARY_Q_WEIGHT if q_idx == 0 else eff_sub_q_weight
            all_contribs += _make_rrf_contribs(bm25_chunk_ids, "bm25", q_idx, RRF_K, eff_lane_bm25, qw)
            if q_idx == 0:
                primary_bm25_ids = bm25_chunk_ids

            # ── HyDE drift check (first variant only, before vector embedding) ──
            if q_idx == 0 and hyde_doc:
                hyde_drift_detected, hyde_drift_entities = _check_hyde_drift(hyde_doc, query, full_constraints)
                if hyde_drift_detected:
                    log.warning("hyde_drift: new entities %s — falling back to query embedding", hyde_drift_entities)
                    hyde_doc = None  # Fall back to embedding the original question

            # Vector retrieval — use HyDE embedding when available (first variant only)
            if has_embeddings:
                if q_idx == 0 and hyde_doc:
                    # HyDE: embed the hypothetical document for better semantic matching
                    q_emb = _get_query_embedding(hyde_doc)
                else:
                    q_emb = _get_query_embedding(q_variant)
                if q_emb is not None:
                    saved_factory = con.row_factory
                    try:
                        con.row_factory = None
                        if _vec_filter_source_ids:
                            vec_results = _filtered_vector_search(
                                con, q_emb, db_path, _vec_filter_source_ids, k=fetch_k
                            )
                        else:
                            vec_results = _vector_search(con, q_emb, db_path, k=fetch_k)
                    finally:
                        con.row_factory = saved_factory
                    total_vec_hits += len(vec_results)
                    vec_sorted = sorted(vec_results, key=lambda x: -x[1])
                    vec_chunk_ids = [cid for cid, _ in vec_sorted]
                    all_contribs += _make_rrf_contribs(vec_chunk_ids, "vec", q_idx, RRF_K, eff_lane_vec, qw)
                    if q_idx == 0:
                        primary_vec_ids = vec_chunk_ids

        # Batch-fetch any vector-only results not already in chunk_data
        _primary_cids = {c.chunk_id for c in all_contribs}
        missing_ids = [cid for cid in _primary_cids if cid not in chunk_data]
        if missing_ids:
            placeholders = ",".join("?" for _ in missing_ids)
            rows = con.execute(
                f"""SELECT {_SOURCE_SELECT_COLS}
                    FROM chunks c JOIN sources s ON s.source_id = c.source_id
                    WHERE c.chunk_id IN ({placeholders})""",
                missing_ids,
            ).fetchall()
            for row in rows:
                cid = row["chunk_id"]
                chunk_data[cid] = _row_to_chunk_data(row, cid)

        # ── Dual-profile secondary retrieval (low confidence → try secondary type) ──
        dual_profile_used = False
        secondary_type = None
        secondary_added_candidates = 0

        if (
            DUAL_PROFILE_ENABLED
            and QUERY_ROUTING_ENABLED
            and type_confidence == "low"
            and query_type in _SECONDARY_TYPE
        ):
            secondary_type = _SECONDARY_TYPE[query_type]
            sec_profile = _QUERY_ROUTING_PROFILES.get(secondary_type, _QUERY_ROUTING_PROFILES["analytical"])
            sec_fetch_k = min(max(4, int(k * sec_profile["fetch_k_multiplier"])), 80)
            log.info(
                "dual_profile: confidence=%s, primary=%s, secondary=%s, sec_fetch_k=%d",
                type_confidence,
                query_type,
                secondary_type,
                sec_fetch_k,
            )

            # Run BM25 + vector with secondary profile's fetch_k, 0.5x RRF weight
            for sq_idx, sq_variant in enumerate(query_variants[:3]):  # cap at 3 variants
                s_expanded = _expand_query(sq_variant)
                s_fts_q = _sanitize_fts_query(s_expanded)
                try:
                    s_bm25_rows = con.execute(
                        """SELECT s.source_id, s.title, s.canonical_url,
                                  c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                           FROM chunks_fts f
                           JOIN chunks c ON c.rowid = f.rowid
                           JOIN sources s ON s.source_id = c.source_id
                           WHERE chunks_fts MATCH ?
                           ORDER BY bm25(chunks_fts)
                           LIMIT ?""",
                        (s_fts_q, sec_fetch_k),
                    ).fetchall()
                except Exception:
                    s_bm25_rows = []

                s_bm25_ids: list[str] = []
                for r in s_bm25_rows:
                    cid = r["chunk_id"]
                    s_bm25_ids.append(cid)
                    if cid not in chunk_data:
                        chunk_data[cid] = _row_to_chunk_data(r, cid)
                        secondary_added_candidates += 1
                all_contribs += _make_rrf_contribs(
                    s_bm25_ids, "bm25", 100 + sq_idx, RRF_K, eff_lane_bm25, _SECONDARY_RRF_WEIGHT
                )

                if has_embeddings:
                    s_emb = _get_query_embedding(sq_variant)
                    if s_emb is not None:
                        saved_factory = con.row_factory
                        try:
                            con.row_factory = None
                            if _vec_filter_source_ids:
                                s_vec_results = _filtered_vector_search(
                                    con, s_emb, db_path, _vec_filter_source_ids, k=sec_fetch_k
                                )
                            else:
                                s_vec_results = _vector_search(con, s_emb, db_path, k=sec_fetch_k)
                        finally:
                            con.row_factory = saved_factory
                        s_vec_sorted = sorted(s_vec_results, key=lambda x: -x[1])
                        s_vec_ids = [cid for cid, _ in s_vec_sorted]
                        all_contribs += _make_rrf_contribs(
                            s_vec_ids, "vec", 100 + sq_idx, RRF_K, eff_lane_vec, _SECONDARY_RRF_WEIGHT
                        )

            # Re-fetch any new chunk_data from secondary retrieval
            _all_cids = {c.chunk_id for c in all_contribs}
            s_missing = [cid for cid in _all_cids if cid not in chunk_data]
            if s_missing:
                s_ph = ",".join("?" for _ in s_missing)
                s_rows = con.execute(
                    f"""SELECT s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                        FROM chunks c JOIN sources s ON s.source_id = c.source_id
                        WHERE c.chunk_id IN ({s_ph})""",
                    s_missing,
                ).fetchall()
                for row in s_rows:
                    cid = row["chunk_id"]
                    chunk_data[cid] = _row_to_chunk_data(row, cid)
                    secondary_added_candidates += 1

            # Use max(primary_k, secondary_k) for final effective_k
            sec_effective_k = max(4, int(k * sec_profile["k_multiplier"]))
            effective_k = max(effective_k, sec_effective_k)
            dual_profile_used = True
            log.info("dual_profile: added %d new candidates, effective_k=%d", secondary_added_candidates, effective_k)

        # ── Bounded weighted RRF fusion ──
        max_lists = _MAX_RRF_LISTS_BY_TYPE.get(query_type, _DEFAULT_MAX_RRF_LISTS)
        rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)

        # Build merged dict with RRF hybrid scores
        merged: dict[str, dict] = {}
        for cid, score in rrf_scores.items():
            if cid in chunk_data:
                merged[cid] = {**chunk_data[cid], "hybrid_score": score}

        # Use full_constraints (LLM + regex union) — backward-compatible "instrument" key
        from app.config import AUTHORITY_FIRST_ENABLED, METADATA_FILTER_ENABLED

        query_constraints = full_constraints

        # Initialize authority-first diagnostics
        authority_first_mode = False
        authority_first_pass = 0  # 0=not eligible, 1=applied, 2=fallback
        authority_first_reason = "not_eligible"

        # ── Hard country filter (Pass 1 strict / Pass 2 fallback) ──
        # country_source_ids was resolved earlier (before retrieval loop) for pre-filtered vector search
        country_pass = "no_filter"
        if country_filter and country_source_ids:
            merged, country_pass = _apply_country_filter(merged, country_source_ids)
            log.debug("country_filter=%s pass=%s chunks=%d", country_filter, country_pass, len(merged))

        # ── Authority-first hard filter (AFTER country filter) ──
        # For legal_provision queries with explicit instrument mention, restrict to
        # primary legal authority sources (tier ≤ 2 + primary doc_types).
        # Falls back to full post-country set if authority-only < _AUTHORITY_FIRST_MIN_K.
        # Placed after country filter so min_k reflects the actual country-scoped pool.
        _af_instrument = query_constraints.get("instrument")

        if AUTHORITY_FIRST_ENABLED and METADATA_FILTER_ENABLED and query_type == "legal_provision" and _af_instrument:
            authority_first_mode = True
            # Resolve authority sets
            af_tier1_ids = _resolve_authority_tier_source_ids(con, 1)
            af_tier2_ids = _resolve_authority_tier_source_ids(con, 2)
            af_authority_ids = af_tier1_ids | af_tier2_ids  # tier ≤ 2
            af_doctype_ids = _resolve_doc_type_source_ids(con, list(_AUTHORITY_FIRST_DOC_TYPES))
            af_primary_ids = af_authority_ids & af_doctype_ids  # must be BOTH authority AND primary doc_type

            # Further restrict by instrument if detected
            af_instrument_ids = _resolve_instrument_source_ids(con, _af_instrument)
            if af_instrument_ids:
                af_primary_ids = af_primary_ids & af_instrument_ids

            # Phase 1: filter post-country merged to authority-only
            af_filtered = {cid: e for cid, e in merged.items() if e["source_id"] in af_primary_ids}

            if len(af_filtered) >= _AUTHORITY_FIRST_MIN_K:
                merged = af_filtered
                authority_first_pass = 1
                authority_first_reason = "applied"
                log.info(
                    "authority_first: APPLIED — %d chunks from %d primary sources (post-country)",
                    len(af_filtered),
                    len({e["source_id"] for e in af_filtered.values()}),
                )
            else:
                # Phase 2: insufficient authority hits — keep post-country merged intact
                authority_first_pass = 2
                authority_first_reason = "insufficient_hits"
                log.info(
                    "authority_first: FALLBACK — only %d authority chunks post-country (need %d)",
                    len(af_filtered),
                    _AUTHORITY_FIRST_MIN_K,
                )

        # ── Timeframe-aware soft weighting (Phase 3) ──
        # When a timeframe constraint is present (e.g., "post-2022"), apply a
        # soft score penalty to sources outside the year range.  Foundational
        # law (treaties, statutes) is explicitly exempt — a 1982 UNCLOS text
        # is foundational law, not stale evidence.
        from app.retrievers.temporal_filter import parse_timeframe, resolve_timeframe_source_ids

        _tf_timeframe = query_constraints.get("timeframe")
        _tf_year_range = parse_timeframe(_tf_timeframe) if _tf_timeframe else None
        _tf_source_ids: set[str] = set()
        _tf_penalty_count = 0

        if _tf_year_range and METADATA_FILTER_ENABLED:
            _tf_min_yr, _tf_max_yr = _tf_year_range
            _tf_source_ids = resolve_timeframe_source_ids(con, _tf_min_yr, _tf_max_yr)
            # Resolve doc_types for foundational law exemption
            _tf_foundational_ids = _resolve_doc_type_source_ids(con, list(_FRESHNESS_FOUNDATIONAL_TYPES))
            # Collect source_ids with NULL published_year (don't penalize unknowns)
            _tf_null_year_rows = con.execute(
                "SELECT source_id FROM sources WHERE published_year IS NULL"
            ).fetchall()
            _tf_null_year_ids = {r["source_id"] if hasattr(r, "keys") else r[0] for r in _tf_null_year_rows}

            for cid, entry in merged.items():
                sid = entry["source_id"]
                # Exempt foundational law
                if sid in _tf_foundational_ids:
                    continue
                # Don't penalize sources with unknown publication year
                if sid in _tf_null_year_ids:
                    continue
                # Soft penalty for out-of-range sources
                if sid not in _tf_source_ids:
                    entry["hybrid_score"] *= 0.6
                    _tf_penalty_count += 1

            log.debug(
                "timeframe_weighting: range=%d-%d in_range=%d penalized=%d foundational_exempt=%d",
                _tf_min_yr,
                _tf_max_yr,
                len(_tf_source_ids),
                _tf_penalty_count,
                len(_tf_foundational_ids),
            )

        # ── Conditional authority multipliers (MVP #2) ──────────────────────
        # All metadata boosts are now multiplicative and gated behind an
        # RRF floor: chunks below the floor get NO authority/metadata boost.
        # This prevents weakly-related high-authority chunks from floating
        # above genuinely relevant lower-tier chunks.
        #
        # Order: instrument boost → hard instrument filter → floor gate →
        #        doc-type × authority × perspective multipliers.

        # Compute floor from query-type profile (max of absolute + relative)
        _authority_floor = max(
            _AUTHORITY_FLOOR_ABSOLUTE,
            profile["pre_gate_threshold"] * _AUTHORITY_FLOOR_FRACTION,
        )

        # ── Instrument boost (multiplicative, applied before floor) ──
        # Instrument match is a relevance signal, not an authority signal,
        # so it's applied unconditionally (same as before).
        instrument_boosted = False
        instrument_source_ids: set[str] = set()
        if query_constraints.get("instrument"):
            target_instrument = query_constraints["instrument"]
            instrument_source_ids = _resolve_instrument_source_ids(con, target_instrument)
            if instrument_source_ids:
                for cid, entry in merged.items():
                    if entry["source_id"] in instrument_source_ids:
                        entry["hybrid_score"] *= profile["instrument_boost"]
                instrument_boosted = True
                log.debug("instrument_boost=%s sources=%d", target_instrument, len(instrument_source_ids))

        # ── Hard instrument filter (legal_provision + explicit mention only) ──
        instrument_hard_filter = False
        instrument_hard_filter_reason = "no_instrument"
        if METADATA_FILTER_ENABLED:
            if not query_constraints.get("instrument"):
                instrument_hard_filter_reason = "no_instrument"
            elif query_type != "legal_provision":
                instrument_hard_filter_reason = "not_legal_provision"
            elif instrument_boosted and instrument_source_ids:
                inst_matching = {cid: e for cid, e in merged.items() if e["source_id"] in instrument_source_ids}
                if len(inst_matching) >= 3:
                    merged = inst_matching
                    instrument_hard_filter = True
                    instrument_hard_filter_reason = "applied"
                    log.debug("instrument_hard_filter: kept %d chunks", len(merged))
                else:
                    instrument_hard_filter_reason = "insufficient_hits"

        # ── Resolve authority metadata (used by all multiplier layers) ──
        doc_type_boosted = False
        authority_boosted = False
        perspective_boosted = False
        authority_floor_dropped = 0
        authority_multiplier_counts: dict[str, int] = {
            "tier1": 0,
            "tier2": 0,
            "tier3": 0,
            "doc_type": 0,
            "perspective": 0,
            "curated": 0,
            "expression_type": 0,
            "below_floor": 0,
        }
        authority_examples: list[dict] = []  # top-3 examples of applied multipliers
        _tier1_override_applied = query_type in _AUTHORITY_TIER1_OVERRIDE

        if METADATA_FILTER_ENABLED:
            # Resolve source sets once
            tier1_source_ids = _resolve_authority_tier_source_ids(con, 1)
            tier2_source_ids = _resolve_authority_tier_source_ids(con, 2) - tier1_source_ids
            preferred_doc_types = _DOC_TYPE_PREFERENCE.get(query_type, [])
            doc_type_source_ids = (
                _resolve_doc_type_source_ids(con, preferred_doc_types) if preferred_doc_types else set()
            )

            # Official primary (only for legal_provision/factual + single country)
            nation_authored_ids: set[str] = set()
            if query_type in _OP_BOOST_QUERY_TYPES and country_filter and "," not in (country_filter or ""):
                op_ids = _get_official_primary_ids(con)
                _cs_ids = country_source_ids if country_source_ids else set()
                nation_authored_ids = op_ids & _cs_ids

            # Phase 4: Curated corpus source IDs
            try:
                _curated_rows = con.execute(
                    "SELECT source_id FROM sources WHERE tier = 'curated'"
                ).fetchall()
                curated_source_ids = {r["source_id"] for r in _curated_rows}
            except Exception:
                curated_source_ids = set()

            # Phase 4: Expression type preference
            preferred_expr_types = _EXPRESSION_TYPE_PREFERENCE.get(query_type, [])
            expression_type_source_ids = (
                _resolve_expression_type_source_ids(con, preferred_expr_types) if preferred_expr_types else set()
            )

            # Phase 4: Query-type-specific tier-1 multiplier
            _tier1_mult = _AUTHORITY_TIER1_OVERRIDE.get(query_type, _AUTHORITY_MULTIPLIER_TIER1)

            # ── Apply conditional multipliers per chunk ──
            for cid, entry in merged.items():
                base_score = entry["hybrid_score"]

                # Floor gate: skip metadata boost for junk
                if base_score < _authority_floor:
                    authority_multiplier_counts["below_floor"] += 1
                    authority_floor_dropped += 1
                    continue

                sid = entry["source_id"]
                multiplier = 1.0

                # Authority tier multiplier (with legal_provision override)
                if sid in tier1_source_ids:
                    multiplier *= _tier1_mult
                    authority_multiplier_counts["tier1"] += 1
                elif sid in tier2_source_ids:
                    multiplier *= _AUTHORITY_MULTIPLIER_TIER2
                    authority_multiplier_counts["tier2"] += 1
                else:
                    authority_multiplier_counts["tier3"] += 1

                # Doc-type preference multiplier
                if doc_type_source_ids and sid in doc_type_source_ids:
                    multiplier *= _DOC_TYPE_MULTIPLIER
                    authority_multiplier_counts["doc_type"] += 1

                # Nation-authored official_primary multiplier
                if nation_authored_ids and sid in nation_authored_ids:
                    multiplier *= _OFFICIAL_PRIMARY_MULTIPLIER
                    authority_multiplier_counts["perspective"] += 1

                # Phase 4: Curated corpus bonus
                if curated_source_ids and sid in curated_source_ids:
                    multiplier *= _AUTHORITY_MULTIPLIER_CURATED
                    authority_multiplier_counts["curated"] += 1

                # Phase 4: Expression type preference
                if expression_type_source_ids and sid in expression_type_source_ids:
                    multiplier *= _EXPRESSION_TYPE_MULTIPLIER
                    authority_multiplier_counts["expression_type"] += 1

                entry["hybrid_score"] = base_score * multiplier

                # Collect top-3 multiplier examples (sorted by base_score desc later)
                if multiplier > 1.0 and len(authority_examples) < 10:
                    authority_examples.append(
                        {
                            "chunk_id": cid,
                            "base": round(base_score, 6),
                            "multiplier": round(multiplier, 4),
                            "post": round(base_score * multiplier, 6),
                            "components": {
                                "tier": round(
                                    (
                                        _tier1_mult
                                        if sid in tier1_source_ids
                                        else (
                                            _AUTHORITY_MULTIPLIER_TIER2
                                            if sid in tier2_source_ids
                                            else _AUTHORITY_MULTIPLIER_TIER3
                                        )
                                    ),
                                    2,
                                ),
                                "doc_type": round(_DOC_TYPE_MULTIPLIER if sid in doc_type_source_ids else 1.0, 2),
                                "perspective": round(
                                    _OFFICIAL_PRIMARY_MULTIPLIER if sid in nation_authored_ids else 1.0, 2
                                ),
                                "curated": round(
                                    _AUTHORITY_MULTIPLIER_CURATED if sid in curated_source_ids else 1.0, 2
                                ),
                                "expression_type": round(
                                    _EXPRESSION_TYPE_MULTIPLIER if sid in expression_type_source_ids else 1.0, 2
                                ),
                                "tier1_override": _tier1_override_applied,
                            },
                        }
                    )

            # Keep only top-3 by base score (most interesting for debugging)
            authority_examples.sort(key=lambda x: x["base"], reverse=True)
            authority_examples = authority_examples[:3]

            authority_boosted = bool(tier1_source_ids or tier2_source_ids)
            doc_type_boosted = bool(doc_type_source_ids)
            perspective_boosted = bool(nation_authored_ids)

            log.debug(
                "authority_multipliers: floor=%.4f, counts=%s",
                _authority_floor,
                authority_multiplier_counts,
            )

        # ── Freshness-aware scoring (recency-intent queries) ──
        from app.config import FRESHNESS_SCORING_ENABLED

        _has_recency_intent = (
            bool(_RECENCY_QUERY_SIGNALS.search(query))
            or bool(query_constraints.get("timeframe"))
        )
        _src_freshness: dict[str, tuple[str, str]] = {}  # source_id -> (freshness_tier, doc_type)
        if FRESHNESS_SCORING_ENABLED and _has_recency_intent:
            try:
                _src_ids = {e["source_id"] for e in merged.values()}
                if _src_ids:
                    placeholders = ",".join("?" * len(_src_ids))
                    rows = con.execute(
                        f"SELECT source_id, published_year, doc_type FROM sources WHERE source_id IN ({placeholders})",
                        list(_src_ids),
                    ).fetchall()
                    from datetime import datetime, timezone

                    _now = datetime.now(timezone.utc)
                    _current_year = _now.year
                    for row in rows:
                        sid = row["source_id"]
                        pub_year = row["published_year"]
                        doc_type = row["doc_type"]
                        if pub_year:
                            try:
                                _age_years = _current_year - int(pub_year)
                                if _age_years < 1:
                                    tier = "current"
                                elif _age_years < 3:
                                    tier = "aging"
                                elif _age_years < 7:
                                    tier = "stale"
                                else:
                                    tier = "outdated"
                            except (ValueError, TypeError):
                                tier = "unknown"
                        else:
                            tier = "unknown"
                        _src_freshness[sid] = (tier, doc_type or "")

                    for cid, entry in merged.items():
                        freshness_info = _src_freshness.get(entry["source_id"])
                        if freshness_info:
                            tier, doc_type = freshness_info
                            weight = _FRESHNESS_WEIGHTS.get(tier, 0.75)
                            # Don't downweight foundational law (treaties/statutes)
                            if doc_type in _FRESHNESS_FOUNDATIONAL_TYPES:
                                weight = max(weight, 0.70)
                            weight = max(weight, _FRESHNESS_FLOOR)
                            entry["hybrid_score"] *= weight
                    log.debug("freshness_scoring: applied to %d sources for recency query", len(_src_freshness))
            except Exception as e:
                log.warning("freshness_scoring: failed — %s", e)

        # ── 3-signal evidence pre-gate ──
        # After country filter, restrict rrf_scores to surviving chunk_ids so the
        # top-score signal reflects the *filtered* result set, not a removed chunk.
        filtered_rrf = {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
        sorted_for_gate = sorted(merged.values(), key=lambda x: -x["hybrid_score"])

        # Build source_metadata for pre-gate authority diversity signal (Phase 4)
        _gate_source_meta: dict[str, dict] = {}
        for _entry in sorted_for_gate[:10]:
            _sid = _entry.get("source_id", "")
            if _sid and _sid not in _gate_source_meta:
                _gate_source_meta[_sid] = {"publisher_type": _entry.get("publisher_type", "")}

        gate = _evidence_pre_gate(
            filtered_rrf,
            primary_bm25_ids,
            primary_vec_ids,
            sorted_for_gate,
            top_rrf_threshold=profile["pre_gate_threshold"],
            chunk_data=chunk_data,
            source_metadata=_gate_source_meta,
        )

        # ── Agreement-aware expansion signal: detect anchored-but-disagree ──
        # If selective expansion was skipped ("well_anchored") but BM25/vector
        # agreement is weak, flag it — expansion would have helped.
        _agreement_threshold = 0.18
        if (
            expansion_info_primary.get("reason") == "well_anchored"
            and gate["signals"].get("bm25_vec_jaccard", 1.0) < _agreement_threshold
        ):
            expansion_info_primary["agreement_override"] = True
            expansion_info_primary["reason"] = "anchored_but_disagree"
            log.info(
                "selective_expand: anchored but agreement=%.2f < %.2f — expansion would have helped",
                gate["signals"]["bm25_vec_jaccard"],
                _agreement_threshold,
            )

        if gate["insufficient"]:
            log.info("pre_gate: INSUFFICIENT_EVIDENCE reason=%s signals=%s", gate["reason"], gate["signals"])

            # ── Corrective retrieval (CRAG): reformulate and retry once ──
            corrective_query = _corrective_reformulate(query, gate)
            corrective_succeeded = False

            if corrective_query and corrective_query.strip().lower() != query.strip().lower():
                log.info("pre_gate: trying corrective retrieval with: %s", corrective_query[:80])
                corrective_variants = _rewrite_queries_fallback(corrective_query)

                for cq_idx, cq_variant in enumerate(corrective_variants):
                    c_expanded = _expand_query(cq_variant)
                    c_fts_q = _sanitize_fts_query(c_expanded)

                    # Corrective BM25
                    try:
                        c_bm25_rows = con.execute(
                            """
                            SELECT s.source_id, s.title, s.canonical_url,
                                   c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                            FROM chunks_fts f
                            JOIN chunks c ON c.rowid = f.rowid
                            JOIN sources s ON s.source_id = c.source_id
                            WHERE chunks_fts MATCH ?
                            ORDER BY bm25(chunks_fts)
                            LIMIT ?
                            """,
                            (c_fts_q, fetch_k),
                        ).fetchall()
                    except Exception:
                        c_bm25_rows = []

                    c_bm25_ids: list[str] = []
                    for r in c_bm25_rows:
                        cid = r["chunk_id"]
                        c_bm25_ids.append(cid)
                        if cid not in chunk_data:
                            chunk_data[cid] = _row_to_chunk_data(r, cid)
                    c_qw = _PRIMARY_Q_WEIGHT if cq_idx == 0 else eff_sub_q_weight
                    all_contribs += _make_rrf_contribs(c_bm25_ids, "bm25", 200 + cq_idx, RRF_K, eff_lane_bm25, c_qw)

                    # Corrective vector search
                    if has_embeddings:
                        cq_emb = _get_query_embedding(cq_variant)
                        if cq_emb is not None:
                            saved_factory = con.row_factory
                            try:
                                con.row_factory = None
                                if _vec_filter_source_ids:
                                    c_vec_results = _filtered_vector_search(
                                        con, cq_emb, db_path, _vec_filter_source_ids, k=fetch_k
                                    )
                                else:
                                    c_vec_results = _vector_search(con, cq_emb, db_path, k=fetch_k)
                            finally:
                                con.row_factory = saved_factory
                            c_vec_sorted = sorted(c_vec_results, key=lambda x: -x[1])
                            c_vec_ids = [cid for cid, _ in c_vec_sorted]
                            all_contribs += _make_rrf_contribs(
                                c_vec_ids, "vec", 200 + cq_idx, RRF_K, eff_lane_vec, c_qw
                            )

                # Re-fetch missing chunk data after corrective retrieval
                _corr_cids = {c.chunk_id for c in all_contribs}
                c_missing = [cid for cid in _corr_cids if cid not in chunk_data]
                if c_missing:
                    c_ph = ",".join("?" for _ in c_missing)
                    c_rows = con.execute(
                        f"""SELECT s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                            FROM chunks c JOIN sources s ON s.source_id = c.source_id
                            WHERE c.chunk_id IN ({c_ph})""",
                        c_missing,
                    ).fetchall()
                    for row in c_rows:
                        cid = row["chunk_id"]
                        chunk_data[cid] = _row_to_chunk_data(row, cid)

                # Re-fuse with corrective contributions
                rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)
                # Rebuild merged with updated RRF scores
                merged = {}
                for cid, score in rrf_scores.items():
                    if cid in chunk_data:
                        merged[cid] = {**chunk_data[cid], "hybrid_score": score}

                # Re-apply country filter if needed
                if country_filter:
                    merged, country_pass = _apply_country_filter(merged, country_source_ids)

                # Re-check pre-gate
                c_filtered_rrf = (
                    {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
                )
                c_sorted_for_gate = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
                gate2 = _evidence_pre_gate(
                    c_filtered_rrf,
                    primary_bm25_ids,
                    primary_vec_ids,
                    c_sorted_for_gate,
                    top_rrf_threshold=profile["pre_gate_threshold"],
                    chunk_data=chunk_data,
                )

                if not gate2["insufficient"]:
                    gate = gate2
                    corrective_succeeded = True
                    log.info("pre_gate: corrective retrieval SUCCEEDED — continuing with merged results")
                else:
                    log.info("pre_gate: corrective retrieval still insufficient")

            # ── Place 1: Anchor corrective rescue (last chance before insufficient_evidence) ──
            if not corrective_succeeded and query_type == "legal_provision":
                anchor_refs = _extract_legal_references(query)
                if anchor_refs:
                    anchor_instrument = full_constraints.get("instrument")
                    anchor_query = _build_anchor_corrective_query(anchor_instrument, anchor_refs)
                    anchor_fts = _sanitize_fts_query(anchor_query)
                    log.info("anchor_rescue: trying BM25 corrective with: %s", anchor_query[:80])
                    try:
                        anchor_rows = con.execute(
                            """SELECT s.source_id, s.title, s.canonical_url,
                                      c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                               FROM chunks_fts f
                               JOIN chunks c ON c.rowid = f.rowid
                               JOIN sources s ON s.source_id = c.source_id
                               WHERE chunks_fts MATCH ?
                               ORDER BY bm25(chunks_fts)
                               LIMIT ?""",
                            (anchor_fts, fetch_k),
                        ).fetchall()
                    except Exception:
                        anchor_rows = []

                    if anchor_rows:
                        anch_ids: list[str] = []
                        for r in anchor_rows:
                            cid = r["chunk_id"]
                            anch_ids.append(cid)
                            if cid not in chunk_data:
                                chunk_data[cid] = _row_to_chunk_data(r, cid)
                        all_contribs += _make_rrf_contribs(
                            anch_ids, "bm25", 300, RRF_K, eff_lane_bm25, _PRIMARY_Q_WEIGHT
                        )
                        # Re-fuse with anchor contributions
                        rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)
                        # Rebuild merged
                        merged = {}
                        for cid, score in rrf_scores.items():
                            if cid in chunk_data:
                                merged[cid] = {**chunk_data[cid], "hybrid_score": score}
                        if country_filter:
                            merged, country_pass = _apply_country_filter(merged, country_source_ids)
                        # Re-check pre-gate
                        a_filtered_rrf = (
                            {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
                        )
                        a_sorted = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
                        gate3 = _evidence_pre_gate(
                            a_filtered_rrf,
                            primary_bm25_ids,
                            primary_vec_ids,
                            a_sorted,
                            top_rrf_threshold=profile["pre_gate_threshold"],
                            chunk_data=chunk_data,
                        )
                        if not gate3["insufficient"]:
                            gate = gate3
                            corrective_succeeded = True
                            log.info("anchor_rescue: SUCCEEDED — continuing with merged results")
                        else:
                            log.info("anchor_rescue: still insufficient after anchor corrective")

            if not corrective_succeeded:
                return EvidencePack(
                    sources=[],
                    chunks=[],
                    diagnostics={
                        "insufficient_evidence": True,
                        "gate_reason": gate["reason"],
                        "gate_signals": gate["signals"],
                        "query_variants": len(query_variants),
                        "corrective_attempted": bool(
                            corrective_query and corrective_query.strip().lower() != query.strip().lower()
                        ),
                    },
                )

        # ── Place 2: Anchor post-gate quality check (legal_provision with article refs) ──
        legal_anchor_result = {"applicable": False, "refs_found": [], "refs_missing": [], "anchor_found": True}
        legal_anchor_corrective = False
        if query_type == "legal_provision":
            sorted_for_anchor = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
            legal_anchor_result = _has_legal_anchor(query, sorted_for_anchor, con, top_k=10)
            if legal_anchor_result["applicable"] and not legal_anchor_result["anchor_found"]:
                # Missing anchor: run targeted BM25 corrective for missing refs
                missed_refs = legal_anchor_result["refs_missing"]
                anchor_instrument = full_constraints.get("instrument")
                anchor_q = _build_anchor_corrective_query(anchor_instrument, missed_refs)
                anchor_fts = _sanitize_fts_query(anchor_q)
                log.info("anchor_postgate: missing refs=%s, corrective query=%s", missed_refs, anchor_q[:80])
                try:
                    a2_rows = con.execute(
                        """SELECT s.source_id, s.title, s.canonical_url,
                                  c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                           FROM chunks_fts f
                           JOIN chunks c ON c.rowid = f.rowid
                           JOIN sources s ON s.source_id = c.source_id
                           WHERE chunks_fts MATCH ?
                           ORDER BY bm25(chunks_fts)
                           LIMIT ?""",
                        (anchor_fts, fetch_k),
                    ).fetchall()
                except Exception:
                    a2_rows = []

                if a2_rows:
                    a2_ids: list[str] = []
                    for r in a2_rows:
                        cid = r["chunk_id"]
                        a2_ids.append(cid)
                        if cid not in chunk_data:
                            chunk_data[cid] = _row_to_chunk_data(r, cid)
                    all_contribs += _make_rrf_contribs(a2_ids, "bm25", 400, RRF_K, eff_lane_bm25, _PRIMARY_Q_WEIGHT)
                    # Re-fuse with post-gate anchor contributions
                    rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)
                    # Rebuild merged
                    merged = {}
                    for cid, score in rrf_scores.items():
                        if cid in chunk_data:
                            merged[cid] = {**chunk_data[cid], "hybrid_score": score}
                    if country_filter:
                        merged, country_pass = _apply_country_filter(merged, country_source_ids)
                    legal_anchor_corrective = True
                    log.info("anchor_postgate: added %d corrective chunks", len(a2_rows))

        # ── Parent-child expansion: windowed context (heading + best child ± 2 siblings) ──
        # Better than full parent: stays in the same legal section, avoids importing
        # unrelated clauses that cause the LLM to misapply adjacent provisions.
        SIBLING_WINDOW = 2  # chunks either side of the best hit

        parent_best: dict[str, dict] = {}
        # Also track which child_id was the best hit, for windowing
        parent_best_child: dict[str, str] = {}
        for cid, entry in merged.items():
            pid = entry.get("parent_chunk_id") or cid
            if pid not in parent_best or entry["hybrid_score"] > parent_best[pid]["hybrid_score"]:
                parent_best[pid] = {**entry, "_parent_id": pid}
                parent_best_child[pid] = cid

        pids_to_fetch = list(parent_best.keys())
        if pids_to_fetch:
            ph = ",".join("?" for _ in pids_to_fetch)
            try:
                # ── Step 1: fetch heading/section_path from parent_chunks ──
                p_rows = con.execute(
                    f"SELECT chunk_id, section_path, heading FROM parent_chunks WHERE chunk_id IN ({ph})",
                    pids_to_fetch,
                ).fetchall()
                p_meta = {r["chunk_id"]: r for r in p_rows}

                # ── Step 2: fetch all sibling chunks ordered by ordinal_in_section ──
                sib_rows = con.execute(
                    f"""SELECT chunk_id, text, ordinal_in_section, parent_chunk_id
                        FROM chunks WHERE parent_chunk_id IN ({ph})
                        ORDER BY parent_chunk_id, ordinal_in_section""",
                    pids_to_fetch,
                ).fetchall()

                # Group siblings by parent
                siblings_by_parent: dict[str, list] = {}
                for row in sib_rows:
                    pid_key = row["parent_chunk_id"]
                    siblings_by_parent.setdefault(pid_key, []).append(row)

                for pid, entry in parent_best.items():
                    # Get heading from parent metadata
                    pmeta = p_meta.get(pid)
                    if pmeta:
                        entry["section_path"] = pmeta["section_path"] or None
                        entry["heading"] = pmeta["heading"] or None

                    sibs = siblings_by_parent.get(pid, [])
                    best_child_id = parent_best_child.get(pid)

                    # Get best child text for conditional expansion check
                    best_child_text = ""
                    if best_child_id:
                        best_child_data = chunk_data.get(best_child_id, {})
                        best_child_text = best_child_data.get("text", "")

                    # Conditional expansion: only expand if chunk has unresolved references
                    # or truncated boundaries; self-contained chunks keep their precise text
                    windowed = False
                    if sibs and best_child_id and _needs_expansion(best_child_text):
                        # Check ordinals are available (not all docs have structure-aware chunking)
                        has_ordinals = any(r["ordinal_in_section"] is not None for r in sibs)
                        if has_ordinals:
                            # Sort by ordinal, find best child index
                            sibs_sorted = sorted(sibs, key=lambda r: (r["ordinal_in_section"] or 0))
                            idx = next((i for i, r in enumerate(sibs_sorted) if r["chunk_id"] == best_child_id), None)
                            if idx is not None:
                                lo = max(0, idx - SIBLING_WINDOW)
                                hi = min(len(sibs_sorted), idx + SIBLING_WINDOW + 1)
                                window = sibs_sorted[lo:hi]
                                texts = [sanitize_chunk(r["text"]) for r in window if r["text"]]
                                texts = [t for t in texts if t]
                                if texts:
                                    heading_prefix = f"[{entry['heading']}]\n" if entry.get("heading") else ""
                                    entry["text"] = heading_prefix + " [...] ".join(texts)
                                    entry["chunk_id"] = pid
                                    windowed = True
                    elif sibs and best_child_id and not _needs_expansion(best_child_text):
                        # Self-contained chunk — use as-is with heading prefix only
                        heading_prefix = f"[{entry['heading']}]\n" if entry.get("heading") else ""
                        entry["text"] = heading_prefix + best_child_text
                        windowed = True  # Skip fallback to full parent

                    if not windowed:
                        # Fallback: use full parent text (original behavior)
                        full_p_rows = con.execute(
                            "SELECT chunk_id, text FROM parent_chunks WHERE chunk_id = ?", (pid,)
                        ).fetchall()
                        if full_p_rows:
                            row = full_p_rows[0]
                            entry["text"] = row["text"]
                            entry["chunk_id"] = pid

            except Exception:
                pass  # Graceful fallback: use child text if tables missing

        # Replace merged with parent-level entries
        merged = {}
        for entry in parent_best.values():
            entry.pop("_parent_id", None)
            entry.pop("parent_chunk_id", None)
            merged[entry["chunk_id"]] = entry

    except Exception as e:
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated_error": str(e)})

    # Sort by hybrid score descending
    sorted_results = sorted(merged.values(), key=lambda x: x["hybrid_score"], reverse=True)

    # ── Build source authority metadata for the reranker (treaty exception) ──
    _source_authority_meta: dict[str, dict] = {}
    _final_sids = {r["source_id"] for r in sorted_results}
    if _final_sids:
        try:
            _sa_ph = ",".join("?" for _ in _final_sids)
            _sa_rows = con.execute(
                f"SELECT source_id, authority_tier, doc_type FROM sources WHERE source_id IN ({_sa_ph})",
                list(_final_sids),
            ).fetchall()
            for _sa_r in _sa_rows:
                _source_authority_meta[_sa_r["source_id"]] = {
                    "authority_tier": _sa_r["authority_tier"],
                    "doc_type": (_sa_r["doc_type"] or "").lower().strip(),
                }
        except Exception:
            pass  # graceful degradation — reranker just won't use treaty exception

    # Source diversity: pre-rerank cap allows a broad candidate pool;
    # the reranker will enforce a tighter post-rerank cap after LLM scoring.
    MAX_PER_SOURCE = profile.get("pre_rerank_max_per_src", profile.get("max_per_source", 4))
    source_counts: dict[str, int] = defaultdict(int)
    sources_map: dict[str, Source] = {}
    chunks: list[Chunk] = []
    seen_chunks: set[str] = set()

    for r in sorted_results:
        if len(chunks) >= effective_k:
            break
        sid = r["source_id"]
        cid = r["chunk_id"]
        if cid in seen_chunks:
            continue
        if source_counts[sid] >= MAX_PER_SOURCE:
            continue

        # Sanitize chunk text coming out of the DB (defense-in-depth for pre-existing data)
        clean_text = sanitize_chunk(r["text"])
        if not clean_text or len(clean_text) < 20 or is_garbled(clean_text):
            continue  # Skip garbled or empty chunks

        seen_chunks.add(cid)
        source_counts[sid] += 1
        # Build publish_date from published_year (integer) → "YYYY-07-01" (mid-year estimate)
        _pub_year = r.get("published_year")
        _pub_date = f"{_pub_year}-07-01" if _pub_year else None
        _fetched = r.get("fetched_at")
        sources_map.setdefault(
            sid,
            Source(
                source_id=sid,
                title=r["title"],
                canonical_url=r["canonical_url"],
                tier="curated",
                publish_date=_pub_date,
                fetched_at=_fetched,
                source_perspective=r.get("source_perspective") or "unknown",
                source_country=r.get("country"),
                published_year=_pub_year,
                # Phase 1.1: Source authorship fields
                publisher_country=r.get("publisher_country"),
                publisher_entity=r.get("publisher_entity"),
                publisher_type=r.get("publisher_type"),
                subject_countries=r.get("subject_countries"),
                authorship_role=r.get("authorship_role"),
                policy_expression_type=r.get("policy_expression_type"),
                nation_position_strength=r.get("nation_position_strength"),
                nation_position_confidence=r.get("nation_position_confidence"),
                # Phase 1.2: Evidence classification
                evidence_class=r.get("evidence_class"),
                is_policy_attributable=bool(r.get("is_policy_attributable")),
                # Phase 1.6: Policy timeline
                effective_date=r.get("effective_date"),
                supersedes_source_id=r.get("supersedes_source_id"),
                policy_state=r.get("policy_state"),
            ),
        )
        try:
            loc = json.loads(r["location"]) if r["location"] else {"type": "html"}
        except (ValueError, json.JSONDecodeError):
            loc = {"type": "html"}
        chunks.append(
            Chunk(
                source_id=sid,
                chunk_id=cid,
                text=clean_text,
                location=loc,
                section_path=r.get("section_path"),
                heading=r.get("heading"),
            )
        )

    retrieval_mode = "multi_query_rrf" if has_embeddings else "multi_query_bm25"

    top5 = sorted_results[:5]
    top5_info = [
        {
            "chunk_id": r["chunk_id"],
            "source_id": r["source_id"],
            "score": round(r["hybrid_score"], 4),
            "title": r["title"][:50],
        }
        for r in top5
    ]
    source_contrib = {sid: cnt for sid, cnt in source_counts.items() if cnt > 0}
    primary_expansion = _expand_query(query)
    expansion_terms = primary_expansion[len(query) :].strip() if primary_expansion != query else ""

    log.info(
        "curated_retrieve [%s/%s/%s] | query=%r | variants=%d bm25=%d vec=%d final=%d sources=%d | "
        "gate=%s | hyde=%s | top5=%s",
        retrieval_mode,
        qu_mode,
        query_type,
        query[:80],
        len(query_variants),
        total_bm25_hits,
        total_vec_hits,
        len(chunks),
        len(sources_map),
        gate["reason"],
        "yes" if hyde_doc else "no",
        top5_info,
    )

    return EvidencePack(
        sources=list(sources_map.values()),
        chunks=chunks,
        diagnostics={
            "curated_hits": total_bm25_hits,
            "curated_vec_hits": total_vec_hits,
            "curated_final": len(chunks),
            "curated_sources": len(sources_map),
            "retrieval_mode": retrieval_mode,
            "query_understanding": qu_mode,
            "query_type": query_type,
            "type_confidence": type_confidence,
            "instrument_detected": query_constraints.get("instrument"),
            "instrument_hard_filter": instrument_hard_filter,
            "instrument_hard_filter_reason": instrument_hard_filter_reason,
            "doc_type_boosted": doc_type_boosted,
            "authority_boosted": authority_boosted,
            "perspective_boosted": perspective_boosted,
            "authority_floor": round(_authority_floor, 6),
            "authority_floor_dropped": authority_floor_dropped,
            "authority_multiplier_counts": authority_multiplier_counts,
            "authority_multiplier_examples": authority_examples,
            "curated_boosted_count": authority_multiplier_counts.get("curated", 0),
            "expression_type_boosted_count": authority_multiplier_counts.get("expression_type", 0),
            "tier1_override_applied": _tier1_override_applied,
            "authority_first_mode": authority_first_mode,
            "authority_first_pass": authority_first_pass,
            "authority_first_reason": authority_first_reason,
            "query_constraints": query_constraints,
            "hyde_used": bool(hyde_doc),
            "hyde_available": bool(hyde_doc),
            "hyde_len": len(hyde_doc) if hyde_doc else 0,
            "hyde_llm_len": hyde_llm_len,
            "hyde_fallback_used": hyde_fallback_used,
            "hyde_fallback_reason": hyde_fallback_reason,
            "hyde_status": (
                "llm" if (hyde_doc and not hyde_fallback_used) else "fallback" if hyde_fallback_used else "unavailable"
            ),
            "sub_queries_fallback_used": sub_queries_fallback_used,
            "hyde_drift_detected": hyde_drift_detected,
            "hyde_drift_entities": hyde_drift_entities,
            "rrf_lane_weights": {"bm25": eff_lane_bm25, "vec": eff_lane_vec},
            "rrf_query_weights": {"primary": _PRIMARY_Q_WEIGHT, "sub": eff_sub_q_weight},
            "rrf_weights_origin": _rrf_weights_origin,
            "rrf_max_lists_per_chunk": max_lists,
            "rrf_chunks_capped": n_rrf_capped,
            "rrf_contrib_count_primary": (_n_primary := sum(1 for c in all_contribs if c.q_idx < 100)),
            "rrf_contrib_count_dual_profile": sum(1 for c in all_contribs if 100 <= c.q_idx < 200),
            "rrf_contrib_count_corrective": (_n_corrective := sum(1 for c in all_contribs if c.q_idx >= 200)),
            "rrf_corrective_dominance_risk": _n_primary > 0 and _n_corrective / _n_primary > 2.0,
            "rrf_top_contribs": _summarize_rrf_diagnostics(contrib_trace, rrf_scores, topn=5),
            "query_variants": len(query_variants),
            "expansion_terms": expansion_terms[:200] if expansion_terms else "",
            "top_chunks": top5_info,
            "source_contribution": source_contrib,
            "gate_reason": gate["reason"],
            "gate_signals": gate["signals"],
            "gate_score_distribution": gate.get("score_distribution", {}),
            "gate_quality": _gate_quality_assessment(gate, query_type),
            "country_filter_pass": country_pass,
            "vector_pre_filter": bool(_vec_filter_source_ids),
            "vector_pre_filter_sources": len(_vec_filter_source_ids) if _vec_filter_source_ids else 0,
            "dual_profile_used": dual_profile_used,
            "secondary_type": secondary_type,
            "secondary_added_candidates": secondary_added_candidates,
            "secondary_weight": _SECONDARY_RRF_WEIGHT if dual_profile_used else None,
            "legal_anchor_applicable": legal_anchor_result.get("applicable", False),
            "legal_anchor_found": legal_anchor_result.get("anchor_found", True),
            "legal_anchor_refs_found": legal_anchor_result.get("refs_found", []),
            "legal_anchor_refs_missing": legal_anchor_result.get("refs_missing", []),
            "legal_anchor_anchor_chunk_ids": legal_anchor_result.get("anchor_chunk_ids", []),
            "legal_anchor_corrective": legal_anchor_corrective,
            "idf_bm25_enabled": IDF_BM25_ENABLED,
            "idf_info": idf_info_primary,
            "selective_expansion_enabled": SELECTIVE_SYNONYM_EXPANSION_ENABLED,
            "expansion_info": expansion_info_primary,
            "pre_rerank_max_per_src": MAX_PER_SOURCE,
            "post_rerank_max_per_src": profile.get("post_rerank_max_per_src", profile.get("max_per_source", 4)),
            "source_authority_meta": _source_authority_meta,
            # Phase 3: Temporal diagnostics
            "timeframe_applied": _tf_timeframe if _tf_year_range else None,
            "timeframe_range": list(_tf_year_range) if _tf_year_range else None,
            "timeframe_in_range_count": len(_tf_source_ids) if _tf_year_range else 0,
            "timeframe_penalty_count": _tf_penalty_count,
            "freshness_tiers": {sid: tier for sid, (tier, _) in _src_freshness.items()},
        },
    )
