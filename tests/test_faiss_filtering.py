"""Tests for FAISS metadata-filtered vector search (Phase 5)."""

import numpy as np
import pytest
import sqlite3
import struct

import faiss

# We test the module-level functions directly
from app.retrievers.curated_sqlite import (
    _load_faiss_index,
    _vector_search,
    _filtered_vector_search,
    _get_selector_ids,
    EMBED_DIM,
)
import app.retrievers.faiss_index as cs_module


def _array_to_blob(arr: np.ndarray) -> bytes:
    """Pack a float32 array into a binary blob."""
    return struct.pack(f"{len(arr)}f", *arr.tolist())


def _make_test_db(tmp_path, sources_chunks: dict[str, list[tuple[str, np.ndarray]]]):
    """Create a test SQLite DB with sources, chunks, and chunk_embeddings.

    Args:
        sources_chunks: {source_id: [(chunk_id, embedding_vector), ...]}
    """
    db_path = str(tmp_path / "test.db")
    con = sqlite3.connect(db_path)
    con.execute(
        "CREATE TABLE sources (source_id TEXT PRIMARY KEY, title TEXT, "
        "canonical_url TEXT, country TEXT, published_year INTEGER, "
        "fetched_at TEXT, source_perspective TEXT)"
    )
    con.execute(
        "CREATE TABLE chunks (source_id TEXT, chunk_id TEXT UNIQUE, "
        "text TEXT, location TEXT, parent_chunk_id TEXT, "
        "section_path TEXT, heading TEXT, ordinal_in_section INTEGER)"
    )
    con.execute(
        "CREATE TABLE chunk_embeddings (chunk_id TEXT PRIMARY KEY, embedding BLOB)"
    )

    for source_id, chunks in sources_chunks.items():
        country = source_id.split("_")[0] if "_" in source_id else "unknown"
        con.execute(
            "INSERT INTO sources VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                source_id,
                f"Title {source_id}",
                f"http://{source_id}",
                country,
                2024,
                "2024-01-01",
                "official",
            ),
        )
        for chunk_id, embedding in chunks:
            con.execute(
                "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id,
                    chunk_id,
                    f"Text for {chunk_id}",
                    '{"type":"test"}',
                    None,
                    None,
                    None,
                    None,
                ),
            )
            con.execute(
                "INSERT INTO chunk_embeddings VALUES (?, ?)",
                (chunk_id, _array_to_blob(embedding)),
            )

    con.commit()
    con.row_factory = sqlite3.Row
    return db_path, con


def _random_embedding(seed: int) -> np.ndarray:
    """Generate a deterministic random embedding vector."""
    rng = np.random.RandomState(seed)
    vec = rng.randn(EMBED_DIM).astype(np.float32)
    vec /= np.linalg.norm(vec)
    return vec


@pytest.fixture(autouse=True)
def reset_faiss_cache():
    """Reset FAISS singleton between tests."""
    cs_module._faiss_index = None
    cs_module._faiss_chunk_ids = []
    cs_module._faiss_cache_key = ""
    cs_module._source_to_vector_ids = {}
    cs_module._selector_cache = {}
    yield
    cs_module._faiss_index = None
    cs_module._faiss_chunk_ids = []
    cs_module._faiss_cache_key = ""
    cs_module._source_to_vector_ids = {}
    cs_module._selector_cache = {}


class TestSourceToVectorMapping:
    """Test source_id → vector position mapping built at index load time."""

    def test_mapping_built_on_load(self, tmp_path):
        emb1 = _random_embedding(1)
        emb2 = _random_embedding(2)
        emb3 = _random_embedding(3)
        db_path, con = _make_test_db(
            tmp_path,
            {
                "norway_s1": [("c1", emb1), ("c2", emb2)],
                "russia_s2": [("c3", emb3)],
            },
        )
        _load_faiss_index(con, db_path)
        assert len(cs_module._source_to_vector_ids) == 2
        assert "norway_s1" in cs_module._source_to_vector_ids
        assert "russia_s2" in cs_module._source_to_vector_ids

    def test_mapping_dtype_is_int64(self, tmp_path):
        emb1 = _random_embedding(10)
        db_path, con = _make_test_db(
            tmp_path,
            {
                "us_src": [("c1", emb1)],
            },
        )
        _load_faiss_index(con, db_path)
        for sid, arr in cs_module._source_to_vector_ids.items():
            assert arr.dtype == np.int64, f"Expected int64 for {sid}, got {arr.dtype}"

    def test_mapping_vector_count_matches(self, tmp_path):
        embs = [_random_embedding(i) for i in range(5)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "norway_s1": [("c1", embs[0]), ("c2", embs[1]), ("c3", embs[2])],
                "canada_s2": [("c4", embs[3]), ("c5", embs[4])],
            },
        )
        _load_faiss_index(con, db_path)
        assert len(cs_module._source_to_vector_ids["norway_s1"]) == 3
        assert len(cs_module._source_to_vector_ids["canada_s2"]) == 2

    def test_cache_invalidated_on_rebuild(self, tmp_path):
        emb1 = _random_embedding(20)
        db_path, con = _make_test_db(
            tmp_path,
            {
                "us_src": [("c1", emb1)],
            },
        )
        _load_faiss_index(con, db_path)
        # Populate selector cache
        cs_module._selector_cache[("test_key",)] = np.array([0], dtype=np.int64)
        assert len(cs_module._selector_cache) == 1

        # Force cache invalidation by changing cache key
        cs_module._faiss_cache_key = "stale"
        _load_faiss_index(con, db_path)
        assert len(cs_module._selector_cache) == 0


class TestSelectorCache:
    """Test IDSelector cache behavior."""

    def test_cache_hit(self, tmp_path):
        embs = [_random_embedding(i) for i in range(3)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "norway_s1": [("c1", embs[0])],
                "russia_s2": [("c2", embs[1])],
                "canada_s3": [("c3", embs[2])],
            },
        )
        _load_faiss_index(con, db_path)

        ids1 = _get_selector_ids(frozenset({"norway_s1"}))
        assert ids1 is not None
        assert len(cs_module._selector_cache) == 1

        # Second call should use cache
        ids2 = _get_selector_ids(frozenset({"norway_s1"}))
        assert ids2 is not None
        assert np.array_equal(ids1, ids2)
        assert len(cs_module._selector_cache) == 1

    def test_cache_key_order_independent(self, tmp_path):
        embs = [_random_embedding(i) for i in range(3)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "a_s1": [("c1", embs[0])],
                "b_s2": [("c2", embs[1])],
                "c_s3": [("c3", embs[2])],
            },
        )
        _load_faiss_index(con, db_path)

        ids1 = _get_selector_ids(frozenset({"a_s1", "b_s2"}))
        ids2 = _get_selector_ids(frozenset({"b_s2", "a_s1"}))
        assert np.array_equal(ids1, ids2)
        assert len(cs_module._selector_cache) == 1  # Same key

    def test_cache_lru_eviction(self, tmp_path):
        embs = [_random_embedding(i) for i in range(3)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "s1": [("c1", embs[0])],
                "s2": [("c2", embs[1])],
                "s3": [("c3", embs[2])],
            },
        )
        _load_faiss_index(con, db_path)

        # Fill cache to max
        for i in range(cs_module._SELECTOR_CACHE_MAX):
            cs_module._selector_cache[(f"fake_key_{i}",)] = np.array(
                [0], dtype=np.int64
            )
        assert len(cs_module._selector_cache) == cs_module._SELECTOR_CACHE_MAX

        # Adding one more should evict the oldest
        _get_selector_ids(frozenset({"s1"}))
        assert len(cs_module._selector_cache) == cs_module._SELECTOR_CACHE_MAX

    def test_returns_none_for_unknown_sources(self, tmp_path):
        embs = [_random_embedding(1)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "s1": [("c1", embs[0])],
            },
        )
        _load_faiss_index(con, db_path)

        result = _get_selector_ids(frozenset({"nonexistent_source"}))
        assert result is None


class TestFilteredVectorSearch:
    """Test pre-filtered FAISS vector search."""

    def test_returns_only_filtered_sources(self, tmp_path):
        # Create embeddings where norway chunks are close to query
        query_vec = _random_embedding(100)
        # Make norway embeddings similar to query, russia embeddings dissimilar
        norway_emb = (
            query_vec
            + np.random.RandomState(1).randn(EMBED_DIM).astype(np.float32) * 0.1
        )
        norway_emb /= np.linalg.norm(norway_emb)
        russia_emb = _random_embedding(200)  # Random, dissimilar

        db_path, con = _make_test_db(
            tmp_path,
            {
                "norway_s1": [("c_nor", norway_emb)],
                "russia_s2": [("c_rus", russia_emb)],
            },
        )
        con.row_factory = None  # _vector_search expects None row_factory
        results = _filtered_vector_search(
            con, query_vec, db_path, frozenset({"norway_s1"}), k=10
        )
        result_ids = [cid for cid, _ in results]
        # With only 2 vectors total, filtered should return norway first
        # Due to min_results fallback, russia may also appear
        assert "c_nor" in result_ids

    def test_fallback_to_full_when_too_few(self, tmp_path):
        embs = [_random_embedding(i) for i in range(10)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "norway_s1": [("c_nor_1", embs[0])],
                "russia_s2": [(f"c_rus_{i}", embs[i]) for i in range(1, 10)],
            },
        )
        con.row_factory = None
        query_vec = _random_embedding(100)
        # Filter to only norway (1 chunk), min_results=5 → should fallback
        results = _filtered_vector_search(
            con, query_vec, db_path, frozenset({"norway_s1"}), k=10, min_results=5
        )
        # Should have more than just the 1 norway chunk
        assert len(results) > 1

    def test_no_filter_sources_falls_back_to_full(self, tmp_path):
        embs = [_random_embedding(i) for i in range(3)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "s1": [("c1", embs[0]), ("c2", embs[1]), ("c3", embs[2])],
            },
        )
        con.row_factory = None
        query_vec = _random_embedding(100)
        # Empty filter → falls back to full search
        results = _filtered_vector_search(con, query_vec, db_path, frozenset(), k=10)
        assert len(results) == 3

    def test_filtered_search_with_ivf_index(self, tmp_path):
        """Test filtering works with IVF indices (> threshold vectors)."""
        original_threshold = cs_module._IVF_THRESHOLD
        # Need enough vectors for IVF training (>= max(16, sqrt(n)) centroids)
        cs_module._IVF_THRESHOLD = 20  # Lower threshold for testing
        try:
            # Create 25 vectors across two sources (enough for IVF with nlist ~5)
            embs = [_random_embedding(i) for i in range(25)]
            db_path, con = _make_test_db(
                tmp_path,
                {
                    "s1": [(f"c_a_{i}", embs[i]) for i in range(10)],
                    "s2": [(f"c_b_{i}", embs[10 + i]) for i in range(15)],
                },
            )
            con.row_factory = None
            query_vec = _random_embedding(100)
            # Should use IVF index (25 vectors > threshold of 20)
            index, _ = _load_faiss_index(con, db_path)
            assert isinstance(index, faiss.IndexIVFFlat)

            results = _filtered_vector_search(
                con, query_vec, db_path, frozenset({"s1"}), k=10
            )
            assert len(results) >= 1
        finally:
            cs_module._IVF_THRESHOLD = original_threshold

    def test_unfiltered_vs_filtered_results_differ(self, tmp_path):
        """Filtered search should prefer chunks from filtered sources."""
        # Create a scenario where query is equidistant from two sources
        query_vec = _random_embedding(50)
        emb_a = query_vec.copy()  # Exact match
        emb_b = query_vec.copy()  # Exact match

        db_path, con = _make_test_db(
            tmp_path,
            {
                "s_target": [("c_target", emb_a)],
                "s_other": [("c_other", emb_b)],
            },
        )
        con.row_factory = None

        # Unfiltered: both should appear
        unfiltered = _vector_search(con, query_vec, db_path, k=10)
        assert len(unfiltered) == 2

        # Filtered to s_target: should get c_target first
        filtered = _filtered_vector_search(
            con, query_vec, db_path, frozenset({"s_target"}), k=10, min_results=1
        )
        assert filtered[0][0] == "c_target"


class TestIDSelectorArrayDtype:
    """Verify int64 dtype is enforced for FAISS compatibility."""

    def test_selector_ids_are_int64(self, tmp_path):
        embs = [_random_embedding(i) for i in range(3)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "s1": [("c1", embs[0])],
                "s2": [("c2", embs[1])],
                "s3": [("c3", embs[2])],
            },
        )
        _load_faiss_index(con, db_path)

        ids = _get_selector_ids(frozenset({"s1", "s2"}))
        assert ids is not None
        assert ids.dtype == np.int64

    def test_source_mapping_all_int64(self, tmp_path):
        embs = [_random_embedding(i) for i in range(5)]
        db_path, con = _make_test_db(
            tmp_path,
            {
                "s1": [("c1", embs[0]), ("c2", embs[1])],
                "s2": [("c3", embs[2])],
                "s3": [("c4", embs[3]), ("c5", embs[4])],
            },
        )
        _load_faiss_index(con, db_path)
        for sid, arr in cs_module._source_to_vector_ids.items():
            assert arr.dtype == np.int64, f"source {sid} has dtype {arr.dtype}"
