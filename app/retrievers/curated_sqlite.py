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

log = logging.getLogger(__name__)

# FTS5 special chars that break MATCH syntax
_FTS_STRIP = re.compile(r'[^\w\s]', re.UNICODE)


_STOP_WORDS = {
    'a', 'an', 'the', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would', 'could',
    'should', 'may', 'might', 'shall', 'can', 'need', 'dare', 'ought',
    'used', 'to', 'of', 'in', 'for', 'on', 'with', 'at', 'by', 'from',
    'as', 'into', 'through', 'during', 'before', 'after', 'above', 'below',
    'between', 'out', 'off', 'over', 'under', 'again', 'further', 'then',
    'once', 'here', 'there', 'when', 'where', 'why', 'how', 'all', 'each',
    'every', 'both', 'few', 'more', 'most', 'other', 'some', 'such', 'no',
    'not', 'only', 'own', 'same', 'so', 'than', 'too', 'very', 'just',
    'because', 'but', 'and', 'or', 'if', 'while', 'about', 'what', 'which',
    'who', 'whom', 'this', 'that', 'these', 'those', 'am', 'it', 'its',
    'say', 'says', 'said', 'tell', 'tells', 'told', 'does',
}

# Arctic-domain thesaurus: bidirectional synonym/abbreviation expansion
_THESAURUS: dict[str, list[str]] = {
    "nsr": ["northern sea route"],
    "northern sea route": ["nsr"],
    "nwp": ["northwest passage"],
    "northwest passage": ["nwp"],
    "fonop": ["freedom of navigation", "freedom of navigation operation"],
    "freedom of navigation": ["fonop"],
    "unclos": ["united nations convention on the law of the sea", "law of the sea"],
    "law of the sea": ["unclos"],
    "eez": ["exclusive economic zone"],
    "exclusive economic zone": ["eez"],
    "imo": ["international maritime organization"],
    "sar": ["search and rescue"],
    "sloc": ["sea line of communication", "sea lines of communication"],
    "nato": ["north atlantic treaty organization"],
    "norad": ["north american aerospace defense"],
    "polar code": ["international code for ships operating in polar waters"],
    "continental shelf": ["article 76", "clcs"],
    "clcs": ["commission on the limits of the continental shelf", "continental shelf"],
    "icebreaker": ["ice breaker", "ice-breaker"],
    "sovereignty": ["territorial claim", "sovereign rights"],
    "innocent passage": ["right of innocent passage"],
}

# Country name aliases (adjectival forms, abbreviations, common variants)
_COUNTRY_ALIASES: dict[str, list[str]] = {
    "us": ["united states", "america", "american", "u.s."],
    "united states": ["us", "american", "u.s."],
    "russia": ["russian", "russian federation", "moscow"],
    "russian": ["russia", "russian federation"],
    "norway": ["norwegian", "oslo"],
    "norwegian": ["norway"],
    "canada": ["canadian", "ottawa"],
    "canadian": ["canada"],
    "denmark": ["danish", "greenland", "greenlandic", "kingdom of denmark"],
    "greenland": ["denmark", "danish"],
    "china": ["chinese", "prc", "beijing"],
    "chinese": ["china", "prc"],
    "sweden": ["swedish"],
    "finnish": ["finland"],
    "finland": ["finnish"],
    "iceland": ["icelandic"],
    "uk": ["united kingdom", "britain", "british"],
    "british": ["uk", "united kingdom"],
}


def _expand_query(query: str, max_synonyms_per_term: int = 2, max_total_expansions: int = 10) -> str:
    """
    Expand query with Arctic-domain synonyms and country aliases.

    Tier 1.3: Both thesaurus and country alias expansions are now capped per term
    (max_synonyms_per_term=2) and globally (max_total_expansions=10) to prevent
    query explosion that degrades FTS5 relevance ranking.
    """
    lower = query.lower()
    expansions: list[str] = []

    for term, synonyms in _THESAURUS.items():
        if re.search(r'\b' + re.escape(term) + r'\b', lower):
            # Cap per-term to avoid long synonym chains flooding the query
            expansions.extend(synonyms[:max_synonyms_per_term])

    for alias, variants in _COUNTRY_ALIASES.items():
        # Use word boundary check to avoid partial matches
        if re.search(r'\b' + re.escape(alias) + r'\b', lower):
            expansions.extend(variants[:max_synonyms_per_term])

    if expansions:
        # Use dict.fromkeys to deduplicate while preserving insertion order (deterministic)
        unique = list(dict.fromkeys(expansions))
        # Global cap: prevent extremely long FTS5 queries from expansion cascades
        unique = unique[:max_total_expansions]
        return query + " " + " ".join(unique)
    return query


def _sanitize_fts_query(query: str, max_tokens: int = 40) -> str:
    """Strip punctuation, remove stop words, join with OR for broad FTS5 matching."""
    clean = _FTS_STRIP.sub(' ', query)
    tokens = [t for t in clean.split() if t.lower() not in _STOP_WORDS and len(t) > 1]
    if not tokens:
        return clean.strip() or 'arctic'
    # Cap token count to avoid extremely long FTS5 queries from expansion
    tokens = tokens[:max_tokens]
    return ' OR '.join(tokens)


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

    # Check staleness: cache key includes DB path + embedding count
    try:
        emb_count = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0]
    except Exception:
        emb_count = 0
    cache_key = f"{db_path}:{emb_count}"

    # Always acquire lock to prevent returning a reference that's being modified
    with _faiss_lock:
        # Fast path: return cached if same DB + same embedding count
        if _faiss_index is not None and _faiss_cache_key == cache_key:
            return _faiss_index, _faiss_chunk_ids

        try:
            # Only index English chunks — exclude non-English via parent language tag
            rows = con.execute("""
                SELECT ce.chunk_id, ce.embedding
                FROM chunk_embeddings ce
                JOIN chunks c ON c.chunk_id = ce.chunk_id
                LEFT JOIN parent_chunks pc ON pc.chunk_id = c.parent_chunk_id
                WHERE COALESCE(pc.language, 'en') = 'en'
            """).fetchall()
        except Exception:
            # Fallback: load all embeddings if parent_chunks table missing
            try:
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


_HYDE_CACHE: dict[str, str] = {}  # query -> hypothetical doc (small in-memory cache)
_HYDE_CACHE_LOCK = threading.Lock()


def _generate_hyde_document(query: str) -> str | None:
    """Generate a Hypothetical Document Embedding (HyDE) for complex queries.

    Uses gpt-5-nano to write a short hypothetical passage that would answer
    the query, then we embed THAT passage instead of the raw query.
    This dramatically improves semantic retrieval for complex scenario queries
    like 'What if Russia closes the NSR?' because the hypothetical answer
    contains domain terms the raw query lacks.
    """
    # Check cache first
    cache_key = query[:500].strip().lower()
    with _HYDE_CACHE_LOCK:
        if cache_key in _HYDE_CACHE:
            return _HYDE_CACHE[cache_key]

    try:
        client = _get_sync_openai_client()
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": (
                    "You are an Arctic policy expert. Write a short factual passage (2-3 sentences, max 150 words) "
                    "that would directly answer the following query about Arctic geopolitics, international law, "
                    "or policy. Include specific legal frameworks, treaties, country positions, and domain terminology. "
                    "Do NOT say 'I think' or hedge — write as if this is from an authoritative policy document."
                )},
                {"role": "user", "content": query},
            ],
            max_tokens=200,
            temperature=0.3,
        )
        hyde_text = resp.choices[0].message.content.strip()
        if hyde_text and len(hyde_text) > 30:
            with _HYDE_CACHE_LOCK:
                if len(_HYDE_CACHE) > 100:
                    _HYDE_CACHE.clear()
                _HYDE_CACHE[cache_key] = hyde_text
            log.info("HyDE generated: %s...", hyde_text[:80])
            return hyde_text
    except Exception as e:
        log.warning("HyDE generation failed: %s — falling back to raw query embedding", e)

    return None


def curated_retrieve(db_path: str, query: str, k: int = 20, country_filter: list[str] | None = None) -> EvidencePack:
    """
    Hybrid BM25 + vector retrieval with query expansion and source diversity.

    Uses BM25 (FTS5) as primary retrieval, and cosine similarity over embeddings
    as secondary. Results are merged with weighted scoring (0.6 BM25 + 0.4 vector).
    Falls back to BM25-only if embeddings are not available.

    If country_filter is provided, boosts chunks mentioning those countries by 0.15.
    """
    if not os.path.exists(db_path):
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "db_missing"})

    # Normalize query: strip trailing punctuation so "US policy?" == "US policy." == "US policy"
    query = re.sub(r'[\s?.!,;:]+$', '', query.strip())
    query = re.sub(r'\s{2,}', ' ', query).strip()
    if not query:
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "empty_query"})

    # Run expanded query to get more candidates, then deduplicate
    expanded = _expand_query(query)
    fts_q = _sanitize_fts_query(expanded)
    fetch_k = min(k * 3, 60)  # over-fetch for diversity filtering

    try:
        from app.db_pool import get_connection
        con = get_connection(db_path)

        # ── BM25 retrieval (searches child chunks) ──
        bm25_rows = con.execute(
            """
            SELECT s.source_id, s.title, s.canonical_url,
                   c.chunk_id, c.text, c.location, c.parent_chunk_id,
                   bm25(chunks_fts) AS score
            FROM chunks_fts f
            JOIN chunks c ON c.rowid = f.rowid
            JOIN sources s ON s.source_id = c.source_id
            WHERE chunks_fts MATCH ?
            ORDER BY bm25(chunks_fts)
            LIMIT ?
            """,
            (fts_q, fetch_k),
        ).fetchall()

        # ── Vector retrieval (if embeddings exist) ──
        has_embeddings = False
        vector_scores: dict[str, float] = {}
        hyde_scores: dict[str, float] = {}
        try:
            emb_count = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0]
            has_embeddings = emb_count > 0
        except Exception:
            pass

        if has_embeddings:
            q_emb = _get_query_embedding(query)
            if q_emb is not None:
                saved_factory = con.row_factory
                try:
                    con.row_factory = None
                    vec_results = _vector_search(con, q_emb, db_path, k=fetch_k)
                    vector_scores = {cid: score for cid, score in vec_results}
                finally:
                    con.row_factory = saved_factory

            # ── HyDE: Hypothetical Document Embeddings ──
            # For complex queries (>40 chars), generate a hypothetical answer and
            # embed that for a second vector search pass. Gives a third RRF signal.
            if len(query) > 40:
                hyde_doc = _generate_hyde_document(query)
                if hyde_doc:
                    hyde_emb = _get_query_embedding(hyde_doc)
                    if hyde_emb is not None:
                        saved_factory = con.row_factory
                        try:
                            con.row_factory = None
                            hyde_results = _vector_search(con, hyde_emb, db_path, k=fetch_k)
                            hyde_scores = {cid: score for cid, score in hyde_results}
                        finally:
                            con.row_factory = saved_factory

        # ── Reciprocal Rank Fusion (RRF) ──
        # RRF merges multiple ranked lists without fragile weight tuning.
        # Score = Σ 1/(k + rank) across each list. k=60 is the standard constant.
        RRF_K = 60
        rrf_scores: dict[str, float] = {}
        chunk_data: dict[str, dict] = {}

        # BM25 ranked list (already sorted by FTS5 bm25() — lower = better)
        for rank, r in enumerate(bm25_rows):
            cid = r["chunk_id"]
            rrf_scores[cid] = rrf_scores.get(cid, 0) + 1.0 / (RRF_K + rank + 1)
            chunk_data[cid] = {
                "source_id": r["source_id"], "title": r["title"],
                "canonical_url": r["canonical_url"], "chunk_id": cid,
                "text": r["text"], "location": r["location"],
                "parent_chunk_id": r["parent_chunk_id"],
            }

        # Vector ranked list (sorted by cosine similarity — higher = better)
        if vector_scores:
            vec_sorted = sorted(vector_scores.items(), key=lambda x: -x[1])
            for rank, (cid, _) in enumerate(vec_sorted[:fetch_k]):
                rrf_scores[cid] = rrf_scores.get(cid, 0) + 1.0 / (RRF_K + rank + 1)

        # HyDE ranked list (third RRF signal from hypothetical document embedding)
        if hyde_scores:
            hyde_sorted = sorted(hyde_scores.items(), key=lambda x: -x[1])
            for rank, (cid, _) in enumerate(hyde_sorted[:fetch_k]):
                rrf_scores[cid] = rrf_scores.get(cid, 0) + 1.0 / (RRF_K + rank + 1)

        # Batch-fetch any vec-only or hyde-only results not already in chunk_data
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

        # ── Parent-child expansion: deduplicate by parent, fetch parent text ──
        # Multiple child chunks from the same parent collapse into one entry
        # with the highest child score. The LLM gets the full parent context.
        parent_best: dict[str, dict] = {}
        for cid, entry in merged.items():
            pid = entry.get("parent_chunk_id") or cid
            if pid not in parent_best or entry["hybrid_score"] > parent_best[pid]["hybrid_score"]:
                parent_best[pid] = {**entry, "_parent_id": pid}

        # Batch-fetch parent texts
        pids_to_fetch = [pid for pid in parent_best]
        if pids_to_fetch:
            ph = ','.join('?' for _ in pids_to_fetch)
            try:
                p_rows = con.execute(
                    f"SELECT chunk_id, text FROM parent_chunks WHERE chunk_id IN ({ph})",
                    pids_to_fetch,
                ).fetchall()
                p_texts = {r["chunk_id"]: r["text"] for r in p_rows}
                for pid, entry in parent_best.items():
                    if pid in p_texts:
                        entry["text"] = p_texts[pid]
                        entry["chunk_id"] = pid
            except Exception:
                pass  # Graceful fallback: use child text if parent_chunks table missing

        # Replace merged with parent-level entries
        merged = {}
        for entry in parent_best.values():
            entry.pop("_parent_id", None)
            entry.pop("parent_chunk_id", None)
            merged[entry["chunk_id"]] = entry

    except Exception as e:
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated_error": str(e)})

    # Country metadata boost: if country_filter provided, boost chunks mentioning those countries
    if country_filter:
        country_aliases_flat = set()
        for c in country_filter:
            country_aliases_flat.add(c.lower())
            for alias, variants in _COUNTRY_ALIASES.items():
                if alias == c.lower():
                    country_aliases_flat.update(v.lower() for v in variants)
        for cid, entry in merged.items():
            text_lower = entry["text"].lower()
            if any(re.search(r'\b' + re.escape(alias) + r'\b', text_lower) for alias in country_aliases_flat if len(alias) > 2):
                entry["hybrid_score"] = min(1.0, entry["hybrid_score"] + 0.15)
            elif any(alias in text_lower for alias in country_aliases_flat if len(alias) <= 2):
                # Short aliases (us, uk) — only boost if surrounded by non-alpha
                if any(re.search(r'(?<![a-z])' + re.escape(alias) + r'(?![a-z])', text_lower) for alias in country_aliases_flat if len(alias) <= 2):
                    entry["hybrid_score"] = min(1.0, entry["hybrid_score"] + 0.15)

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
        chunks.append(Chunk(source_id=sid, chunk_id=cid, text=clean_text, location=loc))

    retrieval_mode = "hybrid_rrf"
    if hyde_scores:
        retrieval_mode = "hybrid_rrf_hyde"
    elif not vector_scores:
        retrieval_mode = "bm25_only"

    top5 = sorted_results[:5]
    top5_info = [
        {"chunk_id": r["chunk_id"], "source_id": r["source_id"],
         "score": round(r["hybrid_score"], 4), "title": r["title"][:50]}
        for r in top5
    ]
    source_contrib = {sid: cnt for sid, cnt in source_counts.items() if cnt > 0}
    expansion_terms = expanded[len(query):].strip() if expanded != query else ""

    log.info(
        "curated_retrieve [%s] | query=%r | bm25=%d vec=%d hyde=%d final=%d sources=%d | "
        "expansion=%r | top5=%s",
        retrieval_mode,
        query[:80],
        len(bm25_rows),
        len(vector_scores),
        len(hyde_scores),
        len(chunks),
        len(sources_map),
        expansion_terms[:120] if expansion_terms else "(none)",
        top5_info,
    )

    return EvidencePack(
        sources=list(sources_map.values()),
        chunks=chunks,
        diagnostics={
            "curated_hits": len(bm25_rows),
            "curated_vec_hits": len(vector_scores),
            "curated_hyde_hits": len(hyde_scores),
            "curated_final": len(chunks),
            "curated_sources": len(sources_map),
            "retrieval_mode": retrieval_mode,
            "expansion_terms": expansion_terms[:200] if expansion_terms else "",
            "top_chunks": top5_info,
            "source_contribution": source_contrib,
        },
    )
