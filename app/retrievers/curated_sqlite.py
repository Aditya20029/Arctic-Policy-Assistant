import logging
import os
import re
import sqlite3
import json
import struct
import threading
from collections import defaultdict

import numpy as np
import faiss

from app.evidence import EvidencePack, Source, Chunk
from app.text_utils import sanitize_chunk, is_garbled
from app.query_expansion import expand_query as _expand_query, sanitize_fts_query as _sanitize_fts_query, COUNTRY_ALIASES as _COUNTRY_ALIASES

log = logging.getLogger(__name__)


EMBED_DIM = 1536


def _blob_to_array(blob: bytes) -> np.ndarray:
    """Unpack embedding blob to numpy array."""
    n = len(blob) // 4
    return np.array(struct.unpack(f'{n}f', blob), dtype=np.float32)


# ── FAISS index singleton (lazy-loaded, thread-safe) ──
_faiss_index: faiss.IndexFlatIP | None = None
_faiss_chunk_ids: list[str] = []
_faiss_cache_key: str = ""
_faiss_lock = threading.Lock()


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
            emb_count = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0]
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
            log.info("FAISS IVF index built: %d vectors, dim=%d, nlist=%d, nprobe=%d",
                     n_vectors, EMBED_DIM, nlist, index.nprobe)
        else:
            index = faiss.IndexFlatIP(EMBED_DIM)
            index.add(matrix)
            log.info("FAISS flat index built: %d vectors, dim=%d", n_vectors, EMBED_DIM)

        _faiss_index = index
        _faiss_chunk_ids = chunk_ids
        _faiss_cache_key = cache_key

        return index, chunk_ids


def _vector_search(con: sqlite3.Connection, query_embedding: np.ndarray, db_path: str, k: int = 30) -> list[tuple[str, float]]:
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


# ── Sync OpenAI client singleton for embedding calls ──
_sync_openai_client = None
_sync_openai_lock = threading.Lock()


def _get_sync_openai_client():
    """Get or create a sync OpenAI client singleton. Thread-safe."""
    global _sync_openai_client
    if _sync_openai_client is not None:
        return _sync_openai_client
    with _sync_openai_lock:
        if _sync_openai_client is None:
            from app.config import OPENAI_API_KEY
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
                delay = (2 ** attempt) + 0.1 * attempt
                log.warning("Embedding query failed (attempt %d/%d): %s — retrying in %.1fs",
                            attempt + 1, max_retries + 1, e, delay)
                _time_mod.sleep(delay)
            else:
                log.warning("Embedding query failed: %s", e)
                return None
    log.warning("Embedding query failed after %d attempts: %s", max_retries + 1, last_exc)
    return None


# ── Legal/policy domain anchors for query rewriting ──
_LEGAL_ANCHORS: list[tuple[re.Pattern, list[str]]] = [
    (re.compile(r'\b(sea|ocean|maritime|ship|passage|navigation|shipping|vessel)\b', re.I),
     ["UNCLOS", "innocent passage", "EEZ", "territorial sea", "freedom of navigation"]),
    (re.compile(r'\b(zone|economic|continental|shelf|baseline|jurisdiction|boundary)\b', re.I),
     ["EEZ", "continental shelf", "UNCLOS", "maritime boundary", "baselines"]),
    (re.compile(r'\b(route|nsr|northeast|northwest|passage|icebreaker|shipping lane)\b', re.I),
     ["Northern Sea Route", "NSR", "Arctic shipping", "UNCLOS Article 234"]),
    (re.compile(r'\b(military|defense|nato|exercise|operation|fonop|navy|force)\b', re.I),
     ["FONOP", "freedom of navigation", "collective defense", "rules of engagement"]),
    (re.compile(r'\b(sanction|export|import|trade|economy|lng|oil|gas|energy|resource)\b', re.I),
     ["OFAC sanctions", "export control", "Arctic LNG", "energy security"]),
    (re.compile(r'\b(indigenous|sami|inuit|people|rights|land|territory|native)\b', re.I),
     ["indigenous rights", "ILO Convention 169", "UNDRIP", "self-determination"]),
    (re.compile(r'\b(environment|climate|emission|pollution|protect|conservation|ecosystem)\b', re.I),
     ["MARPOL", "Arctic Council", "environmental protection", "Paris Agreement"]),
]

_KW_STOP: set[str] = {
    "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could",
    "should", "may", "might", "shall", "can", "in", "on", "at", "to",
    "for", "of", "and", "or", "but", "not", "with", "by", "from", "into",
    "about", "if", "as", "so", "than", "that", "this", "it", "its",
    "which", "who", "what", "how", "when", "where", "why", "us", "we",
    "they", "their", "our", "my", "there", "just", "also", "such",
    "any", "all", "both", "each", "some", "very", "too", "now", "up",
}


def _keyword_rewrite(query: str) -> str:
    """Strip stop words, keep entities and domain nouns for precise BM25."""
    tokens = re.findall(r'\b[a-zA-Z][a-zA-Z0-9\-\']{1,}\b', query)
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


def _rewrite_queries(query: str) -> list[str]:
    """
    Generate up to 3 deterministic query variants for multi-query RRF.
    No LLM calls — all rewrites are rule-based.

    1. Original (broad semantic + BM25 coverage)
    2. Keyword-only (entity extraction → precise BM25)
    3. Legal-anchor (inject domain terms → policy clause recall)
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
    return queries


def _evidence_pre_gate(
    rrf_scores: dict[str, float],
    primary_bm25_ids: list[str],
    primary_vec_ids: list[str],
    sorted_merged: list[dict],
    top_rrf_threshold: float = 0.015,
    min_sources: int = 2,
    jaccard_threshold: float = 0.1,
) -> dict:
    """
    3-signal pre-gate: detect weak/narrow evidence before LLM evaluation.

    Signals:
      1. Score    — top RRF score below threshold (weak retrieval overall)
      2. Diversity — top-5 results from fewer than min_sources (narrow evidence)
      3. Agreement — Jaccard(BM25 top-10, vector top-10) below threshold (retrievers disagree)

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
    union = len(bm25_set | vec_set)
    jaccard = len(bm25_set & vec_set) / union if union else 0.0
    agreement_weak = jaccard < jaccard_threshold

    insufficient = score_weak and (diversity_weak or agreement_weak)
    reasons = (["low_score"] if score_weak else []) + \
              (["low_diversity"] if diversity_weak else []) + \
              (["low_agreement"] if agreement_weak else [])

    return {
        "insufficient": insufficient,
        "reason": "+".join(reasons) if reasons else "ok",
        "signals": {
            "top_rrf_score": round(top_score, 4),
            "score_weak": score_weak,
            "top5_sources": len(top5_sources),
            "diversity_weak": diversity_weak,
            "bm25_vec_jaccard": round(jaccard, 3),
            "agreement_weak": agreement_weak,
        },
    }


def _resolve_country_source_ids(
    con, country_filter: list[str]
) -> set[str]:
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
        ph = ','.join('?' for _ in variants)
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
    fallback_penalty: float = 0.20,
) -> tuple[dict[str, dict], str]:
    """Hard country filter with automatic Pass-2 fallback.

    Pass 1 (strict): keep only chunks from country-tagged sources.
    Pass 2 (fallback): if Pass 1 has < pass1_min_k chunks, keep everything
    but apply a score penalty to non-country chunks so they rank lower.

    Returns (filtered_merged, pass_label) where pass_label is 'pass1' or 'pass2'.
    """
    if not country_source_ids:
        return merged, 'no_filter'

    pass1 = {cid: e for cid, e in merged.items() if e["source_id"] in country_source_ids}
    if len(pass1) >= pass1_min_k:
        return pass1, 'pass1'

    # Pass 2: penalise non-country chunks
    result: dict[str, dict] = {}
    for cid, e in merged.items():
        entry = {**e}
        if e["source_id"] not in country_source_ids:
            entry["hybrid_score"] = max(0.0, entry["hybrid_score"] - fallback_penalty)
        result[cid] = entry
    return result, 'pass2'


def curated_retrieve(db_path: str, query: str, k: int = 20, country_filter: list[str] | None = None) -> EvidencePack:
    """
    Multi-query hybrid BM25 + vector retrieval with structure-aware ranking.

    Generates 3 deterministic query rewrites (original, keyword-only, legal-anchor)
    and retrieves BM25 + vector results for each. All ranked lists are fused via RRF.
    A 3-signal pre-gate (score + diversity + BM25/vector agreement) flags
    INSUFFICIENT_EVIDENCE before expensive LLM evaluation.
    Falls back to BM25-only if embeddings are not available.
    """
    if not os.path.exists(db_path):
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "db_missing"})

    # Normalize query: strip trailing punctuation so "US policy?" == "US policy." == "US policy"
    query = re.sub(r'[\s?.!,;:]+$', '', query.strip())
    query = re.sub(r'\s{2,}', ' ', query).strip()
    if not query:
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "empty_query"})

    # Generate 3 deterministic query rewrites for multi-query RRF
    query_variants = _rewrite_queries(query)
    fetch_k = min(k * 3, 60)

    try:
        from app.db_pool import get_connection
        con = get_connection(db_path)

        # ── Check embeddings availability once ──
        has_embeddings = False
        try:
            has_embeddings = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0] > 0
        except Exception:
            pass

        # ── Multi-query retrieval: BM25 + vector per query variant ──
        RRF_K = 60
        rrf_scores: dict[str, float] = {}
        chunk_data: dict[str, dict] = {}
        total_bm25_hits = 0
        total_vec_hits = 0
        primary_bm25_ids: list[str] = []
        primary_vec_ids: list[str] = []

        for q_idx, q_variant in enumerate(query_variants):
            expanded = _expand_query(q_variant)
            fts_q = _sanitize_fts_query(expanded)

            # BM25 retrieval
            try:
                bm25_rows = con.execute(
                    """
                    SELECT s.source_id, s.title, s.canonical_url,
                           c.chunk_id, c.text, c.location, c.parent_chunk_id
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
            for rank, r in enumerate(bm25_rows):
                cid = r["chunk_id"]
                rrf_scores[cid] = rrf_scores.get(cid, 0) + 1.0 / (RRF_K + rank + 1)
                if cid not in chunk_data:
                    chunk_data[cid] = {
                        "source_id": r["source_id"], "title": r["title"],
                        "canonical_url": r["canonical_url"], "chunk_id": cid,
                        "text": r["text"], "location": r["location"],
                        "parent_chunk_id": r["parent_chunk_id"],
                    }
            if q_idx == 0:
                primary_bm25_ids = [r["chunk_id"] for r in bm25_rows]

            # Vector retrieval
            if has_embeddings:
                q_emb = _get_query_embedding(q_variant)
                if q_emb is not None:
                    saved_factory = con.row_factory
                    try:
                        con.row_factory = None
                        vec_results = _vector_search(con, q_emb, db_path, k=fetch_k)
                    finally:
                        con.row_factory = saved_factory
                    total_vec_hits += len(vec_results)
                    vec_sorted = sorted(vec_results, key=lambda x: -x[1])
                    for rank, (cid, _) in enumerate(vec_sorted):
                        rrf_scores[cid] = rrf_scores.get(cid, 0) + 1.0 / (RRF_K + rank + 1)
                    if q_idx == 0:
                        primary_vec_ids = [cid for cid, _ in vec_sorted]

        # Batch-fetch any vector-only results not already in chunk_data
        missing_ids = [cid for cid in rrf_scores if cid not in chunk_data]
        if missing_ids:
            placeholders = ','.join('?' for _ in missing_ids)
            rows = con.execute(
                f"""SELECT s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, c.parent_chunk_id
                    FROM chunks c JOIN sources s ON s.source_id = c.source_id
                    WHERE c.chunk_id IN ({placeholders})""",
                missing_ids,
            ).fetchall()
            for row in rows:
                cid = row["chunk_id"]
                chunk_data[cid] = {
                    "source_id": row["source_id"], "title": row["title"],
                    "canonical_url": row["canonical_url"], "chunk_id": cid,
                    "text": row["text"], "location": row["location"],
                    "parent_chunk_id": row["parent_chunk_id"],
                }

        # Build merged dict with RRF hybrid scores
        merged: dict[str, dict] = {}
        for cid, score in rrf_scores.items():
            if cid in chunk_data:
                merged[cid] = {**chunk_data[cid], "hybrid_score": score}

        # ── Hard country filter (Pass 1 strict / Pass 2 fallback) ──
        country_pass = 'no_filter'
        if country_filter:
            country_source_ids = _resolve_country_source_ids(con, country_filter)
            merged, country_pass = _apply_country_filter(merged, country_source_ids)
            log.debug("country_filter=%s pass=%s chunks=%d", country_filter, country_pass, len(merged))

        # ── 3-signal evidence pre-gate ──
        # After country filter, restrict rrf_scores to surviving chunk_ids so the
        # top-score signal reflects the *filtered* result set, not a removed chunk.
        filtered_rrf = {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
        sorted_for_gate = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
        gate = _evidence_pre_gate(
            filtered_rrf, primary_bm25_ids, primary_vec_ids, sorted_for_gate
        )
        if gate["insufficient"]:
            log.info("pre_gate: INSUFFICIENT_EVIDENCE reason=%s signals=%s", gate["reason"], gate["signals"])
            return EvidencePack(
                sources=[], chunks=[],
                diagnostics={
                    "insufficient_evidence": True,
                    "gate_reason": gate["reason"],
                    "gate_signals": gate["signals"],
                    "query_variants": len(query_variants),
                },
            )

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
            ph = ','.join('?' for _ in pids_to_fetch)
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

                    # Windowed expansion: find best child position, take ±SIBLING_WINDOW
                    windowed = False
                    if sibs and best_child_id:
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

    # Source diversity: max 4 chunks per source to avoid single-source dominance
    MAX_PER_SOURCE = 4
    source_counts: dict[str, int] = defaultdict(int)
    sources_map: dict[str, Source] = {}
    chunks: list[Chunk] = []
    seen_chunks: set[str] = set()

    for r in sorted_results:
        if len(chunks) >= k:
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
        sources_map.setdefault(
            sid,
            Source(source_id=sid, title=r["title"], canonical_url=r["canonical_url"], tier="curated"),
        )
        try:
            loc = json.loads(r["location"]) if r["location"] else {"type": "html"}
        except (ValueError, json.JSONDecodeError):
            loc = {"type": "html"}
        chunks.append(Chunk(
            source_id=sid, chunk_id=cid, text=clean_text, location=loc,
            section_path=r.get("section_path"),
            heading=r.get("heading"),
        ))

    retrieval_mode = "multi_query_rrf" if has_embeddings else "multi_query_bm25"

    top5 = sorted_results[:5]
    top5_info = [
        {"chunk_id": r["chunk_id"], "source_id": r["source_id"],
         "score": round(r["hybrid_score"], 4), "title": r["title"][:50]}
        for r in top5
    ]
    source_contrib = {sid: cnt for sid, cnt in source_counts.items() if cnt > 0}
    primary_expansion = _expand_query(query)
    expansion_terms = primary_expansion[len(query):].strip() if primary_expansion != query else ""

    log.info(
        "curated_retrieve [%s] | query=%r | variants=%d bm25=%d vec=%d final=%d sources=%d | "
        "gate=%s | top5=%s",
        retrieval_mode, query[:80],
        len(query_variants), total_bm25_hits, total_vec_hits,
        len(chunks), len(sources_map),
        gate["reason"],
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
            "query_variants": len(query_variants),
            "expansion_terms": expansion_terms[:200] if expansion_terms else "",
            "top_chunks": top5_info,
            "source_contribution": source_contrib,
            "gate_signals": gate["signals"],
            "country_filter_pass": country_pass,
        },
    )
