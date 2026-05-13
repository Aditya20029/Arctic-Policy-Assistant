"""FAISS index singleton and vector search functions.

Lazy-loaded, thread-safe FAISS index built from chunk_embeddings table.
Supports both flat (brute-force) and IVF (approximate) indices depending
on dataset size.  Includes source-to-vector mapping for metadata-filtered
search.
"""

import json
import logging
import os
import sqlite3
import struct
import threading
import time
from collections import OrderedDict, defaultdict

import faiss
import numpy as np

from app.config import EMBED_DIM, FAISS_NPROBE

log = logging.getLogger(__name__)


def _blob_to_array(blob: bytes) -> np.ndarray:
    """Unpack embedding blob to numpy array."""
    n = len(blob) // 4
    return np.array(struct.unpack(f"{n}f", blob), dtype=np.float32)


# ── FAISS index singleton (lazy-loaded, thread-safe) ──
_faiss_index: faiss.IndexFlatIP | None = None
_faiss_chunk_ids: list[str] = []
_faiss_cache_key: str = ""
_faiss_lock = threading.Lock()


def is_index_warm() -> bool:
    """Check if the FAISS index is already loaded (no blocking).

    Use this to skip vector search on cold start rather than blocking
    the retrieval thread for 25-30s while the index loads from SQLite.
    """
    return _faiss_index is not None


# ── Source-to-vector-ID mapping (built at index load time for metadata filtering) ──
# Maps source_id -> numpy array of FAISS vector positions (int64)
_source_to_vector_ids: dict[str, np.ndarray] = {}

# ── IDSelector cache (LRU, keyed by sorted filter tuples) ──
# The dict itself is not thread-safe under mutation (move_to_end / popitem);
# use _selector_lock around every read-then-mutate sequence. Kept separate
# from _faiss_lock because index reads (which hold _faiss_lock) do not
# always need selector cache updates.
_selector_cache: "OrderedDict[tuple, np.ndarray]" = OrderedDict()
_SELECTOR_CACHE_MAX = 64
_selector_lock = threading.Lock()


_IVF_THRESHOLD = 5000  # Use IVF index when vector count exceeds this
_DISK_CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data"
)


def _disk_cache_paths(db_path: str, emb_count: int) -> tuple[str, str, str]:
    """Return (index_path, chunk_ids_path, source_map_path) for disk cache."""
    tag = f"{os.path.basename(db_path)}_{emb_count}"
    return (
        os.path.join(_DISK_CACHE_DIR, f".faiss_cache_{tag}.index"),
        os.path.join(_DISK_CACHE_DIR, f".faiss_cache_{tag}.ids.json"),
        os.path.join(_DISK_CACHE_DIR, f".faiss_cache_{tag}.srcmap.json"),
    )


def _try_load_from_disk(db_path: str, emb_count: int):
    """Attempt to load FAISS index + metadata from disk cache. Returns None on miss."""
    idx_path, ids_path, srcmap_path = _disk_cache_paths(db_path, emb_count)
    if not (os.path.exists(idx_path) and os.path.exists(ids_path)):
        return None
    try:
        t0 = time.time()
        index = faiss.read_index(idx_path)
        with open(ids_path) as f:
            chunk_ids = json.load(f)
        src_map: dict[str, np.ndarray] = {}
        if os.path.exists(srcmap_path):
            with open(srcmap_path) as f:
                raw = json.load(f)
            src_map = {
                sid: np.array(positions, dtype=np.int64)
                for sid, positions in raw.items()
            }
        elapsed = time.time() - t0
        log.info(
            "FAISS disk cache HIT: loaded %d vectors in %.1fs (vs 25-30s rebuild)",
            index.ntotal,
            elapsed,
        )
        return index, chunk_ids, src_map
    except (OSError, RuntimeError, json.JSONDecodeError, ValueError) as e:
        log.warning("FAISS disk cache corrupted, will rebuild: %s", e)
        # Clean up corrupted cache files
        for p in (idx_path, ids_path, srcmap_path):
            try:
                os.remove(p)
            except OSError:
                pass
        return None


def _save_to_disk(
    db_path: str,
    emb_count: int,
    index,
    chunk_ids: list[str],
    src_map: dict[str, np.ndarray],
):
    """Persist FAISS index + metadata to disk for fast reload."""
    try:
        os.makedirs(_DISK_CACHE_DIR, exist_ok=True)
        idx_path, ids_path, srcmap_path = _disk_cache_paths(db_path, emb_count)
        faiss.write_index(index, idx_path)
        with open(ids_path, "w") as f:
            json.dump(chunk_ids, f)
        serializable_map = {
            sid: positions.tolist() for sid, positions in src_map.items()
        }
        with open(srcmap_path, "w") as f:
            json.dump(serializable_map, f)
        log.info("FAISS disk cache saved: %s (%d vectors)", idx_path, index.ntotal)
    except (OSError, RuntimeError) as e:
        log.warning("Failed to save FAISS disk cache (non-fatal): %s", e)


def _load_faiss_index(
    con: sqlite3.Connection, db_path: str
) -> tuple[faiss.IndexFlatIP | None, list[str]]:
    """Build or return cached FAISS index from chunk_embeddings table.

    Uses IndexIVFFlat for large datasets (>5000 vectors) for ~10x faster search,
    and IndexFlatIP for smaller datasets where brute-force is fast enough.
    """
    global \
        _faiss_index, \
        _faiss_chunk_ids, \
        _faiss_cache_key, \
        _source_to_vector_ids, \
        _selector_cache

    # Always acquire lock to prevent TOCTOU race on cache key check
    with _faiss_lock:
        # Check staleness: cache key includes DB path + embedding count
        try:
            row = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()
            emb_count = row[0] if row else 0
        except Exception:
            emb_count = 0
        # Embedding version check. A dim mismatch means the stored vectors
        # and the query-time vectors live in different spaces — FAISS won't
        # error on load, but every inner-product is meaningless, so retrieval
        # silently returns garbage chunks. Fail hard instead of warning.
        _stored_model = None
        _stored_dim = None
        try:
            _meta = dict(
                con.execute(
                    "SELECT key, value FROM ingestion_meta WHERE key IN ('embedding_model', 'embedding_dim')"
                ).fetchall()
            )
            _stored_model = _meta.get("embedding_model")
            _stored_dim = _meta.get("embedding_dim")
        except sqlite3.OperationalError as exc:
            # ingestion_meta table may not exist in test DBs or pre-migration
            # deployments — that's expected; the dim-mismatch check below still
            # runs against whatever we could read, and the index loader is
            # defensive elsewhere. Any *other* sqlite error should surface.
            log.debug("ingestion_meta read skipped: %s", exc)

        if _stored_dim and int(_stored_dim) != EMBED_DIM:
            raise RuntimeError(
                f"FAISS refusing to load: embedding dim mismatch "
                f"(stored={_stored_dim}, expected={EMBED_DIM}). "
                f"Run `python scripts/build_embeddings.py --force` to rebuild."
            )
        if _stored_model and _stored_model != "text-embedding-3-small":
            log.warning(
                "Embedding model mismatch: stored=%s, expected=text-embedding-3-small. "
                "Run build_embeddings.py --force to rebuild.",
                _stored_model,
            )

        # Cache key MUST include the embedding model + dim so an upgrade
        # that keeps emb_count the same still invalidates the cached index
        # instead of reusing stale vectors.
        cache_key = f"{db_path}:{emb_count}:{_stored_model or 'unknown'}:{_stored_dim or EMBED_DIM}"

        # Fast path: return cached if same DB + same embedding count
        if _faiss_index is not None and _faiss_cache_key == cache_key:
            return _faiss_index, _faiss_chunk_ids

        # Disk cache path: load serialized index (~1-2s vs 25-30s rebuild)
        # Skip disk cache for test/temp databases (pytest uses tmp_path)
        _skip_disk = (
            "/tmp" in db_path
            or "pytest" in db_path
            or not os.path.isabs(db_path)
            or db_path.startswith("/private/")
        )
        disk_result = None if _skip_disk else _try_load_from_disk(db_path, emb_count)
        if disk_result is not None:
            _faiss_index, _faiss_chunk_ids, _source_to_vector_ids = disk_result
            _faiss_cache_key = cache_key
            with _selector_lock:
                _selector_cache = OrderedDict()
            if isinstance(_faiss_index, faiss.IndexIVFFlat):
                _faiss_index.nprobe = min(FAISS_NPROBE, _faiss_index.nlist)
            return _faiss_index, _faiss_chunk_ids

        try:
            # Index ALL embeddings — text-embedding-3-small is multilingual,
            # and non-English chunks are discoverable via their English headings
            rows = con.execute(
                "SELECT chunk_id, embedding FROM chunk_embeddings"
            ).fetchall()
        except Exception:
            return None, []

        if not rows:
            return None, []

        chunk_ids = []
        vectors = []
        skipped_zero = 0
        skipped_bad = 0
        for chunk_id, blob in rows:
            arr = _blob_to_array(blob)
            # Drop NaN / inf vectors before they pollute the IVF training set:
            # FAISS will happily accept them and then return random results,
            # or crash during training, with no obvious cause to debug.
            if not np.isfinite(arr).all():
                skipped_bad += 1
                continue
            norm = np.linalg.norm(arr)
            # Zero-norm vectors are meaningless for cosine similarity (every
            # query scores 0 against them) and waste an index slot. Skip
            # rather than indexing a zero placeholder.
            if norm <= 0:
                skipped_zero += 1
                continue
            arr = arr / norm
            vectors.append(arr)
            chunk_ids.append(chunk_id)

        if skipped_zero or skipped_bad:
            log.warning(
                "FAISS index build: skipped %d zero-norm and %d non-finite "
                "embedding(s) out of %d total",
                skipped_zero,
                skipped_bad,
                len(rows),
            )

        if not vectors:
            log.warning("FAISS index build: no usable embeddings after filtering")
            return None, []

        matrix = np.stack(vectors).astype(np.float32)
        n_vectors = len(chunk_ids)

        if n_vectors >= _IVF_THRESHOLD:
            # IVF index: sqrt(n) centroids, nprobe=10 gives ~95% recall at ~10x speed
            import math

            nlist = max(16, int(math.sqrt(n_vectors)))
            quantizer = faiss.IndexFlatIP(EMBED_DIM)
            index = faiss.IndexIVFFlat(
                quantizer, EMBED_DIM, nlist, faiss.METRIC_INNER_PRODUCT
            )
            index.train(matrix)
            index.add(matrix)
            index.nprobe = min(FAISS_NPROBE, nlist)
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

        # Build source_id -> vector position mapping for metadata-filtered search
        with _selector_lock:  # Invalidate selector cache on index rebuild
            _selector_cache = OrderedDict()
        src_map: dict[str, list[int]] = defaultdict(list)
        try:
            src_rows = con.execute(
                "SELECT ce.chunk_id, c.source_id FROM chunk_embeddings ce "
                "JOIN chunks c ON c.chunk_id = ce.chunk_id"
            ).fetchall()
            # Build chunk_id -> position lookup
            chunk_id_to_pos = {cid: pos for pos, cid in enumerate(chunk_ids)}
            for r in src_rows:
                pos = chunk_id_to_pos.get(
                    r[0] if isinstance(r, (tuple, list)) else r["chunk_id"]
                )
                sid = r[1] if isinstance(r, (tuple, list)) else r["source_id"]
                if pos is not None and sid:
                    src_map[sid].append(pos)
            _source_to_vector_ids = {
                sid: np.array(positions, dtype=np.int64)
                for sid, positions in src_map.items()
            }
            log.info(
                "FAISS source mapping built: %d sources, %d vectors mapped",
                len(_source_to_vector_ids),
                sum(len(v) for v in _source_to_vector_ids.values()),
            )
        except Exception as exc:
            log.warning("Failed to build source-to-vector mapping: %s", exc)
            _source_to_vector_ids = {}

        # Save to disk cache for fast reload on next restart (skip temp/test DBs)
        if not _skip_disk:
            _save_to_disk(db_path, emb_count, index, chunk_ids, _source_to_vector_ids)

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

    All cache reads and mutations (move_to_end, popitem, __setitem__) are
    serialized via _selector_lock. OrderedDict mutation under concurrent
    retrieval requests was not thread-safe and could corrupt the LRU chain.
    """
    global _selector_cache
    if not _source_to_vector_ids or not allowed_source_ids:
        return None

    cache_key = tuple(sorted(allowed_source_ids))

    with _selector_lock:
        cached = _selector_cache.get(cache_key)
        if cached is not None:
            # Move to end on hit so this becomes the most-recently-used.
            _selector_cache.move_to_end(cache_key)
            return cached

    # Build the ID array from source->vector mapping (read-only access to
    # _source_to_vector_ids — only mutated inside _faiss_lock on index load).
    arrays = [
        _source_to_vector_ids[sid]
        for sid in allowed_source_ids
        if sid in _source_to_vector_ids
    ]
    if not arrays:
        return None

    ids_array = np.concatenate(arrays).astype(np.int64)

    with _selector_lock:
        # Another thread may have populated the same key while we were
        # building; prefer the existing entry to keep LRU order stable.
        existing = _selector_cache.get(cache_key)
        if existing is not None:
            _selector_cache.move_to_end(cache_key)
            return existing
        while len(_selector_cache) >= _SELECTOR_CACHE_MAX:
            _selector_cache.popitem(last=False)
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
        selector = faiss.IDSelectorArray(
            len(selector_ids), faiss.swig_ptr(selector_ids)
        )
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
            "filtered_vector_search: only %d results (need %d), expanding to full index",
            len(results),
            min_results,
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
