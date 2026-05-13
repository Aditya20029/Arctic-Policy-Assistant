"""Regression review follow-up — ``verify_manifest(fast=True)`` must
preserve the fatal embedding-dim check while skipping the expensive
``SELECT COUNT(*)`` work that ``/health/ready`` already does in its
per-component probes.

Without this optimisation each readiness probe paid for four row
counts twice — once in ``_probe_curated_db`` / ``_probe_vector_index``
and again inside ``build_artifact_manifest``. On a 150k-chunk corpus
that's ~400 ms redundant disk per probe.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


def _tiny_db(tmp: Path, *, embedding_dim: int = 1536, rows: int = 0) -> Path:
    db = tmp / "curated.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE sources (source_id TEXT PRIMARY KEY);
        CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, source_id TEXT);
        CREATE TABLE chunk_embeddings (chunk_id TEXT PRIMARY KEY);
        CREATE TABLE objectives (objective_id TEXT PRIMARY KEY);
        CREATE TABLE ingestion_meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    if rows:
        con.executemany(
            "INSERT INTO chunks VALUES (?, 'src')",
            [(f"C{i:08x}",) for i in range(rows)],
        )
    con.executemany(
        "INSERT INTO ingestion_meta VALUES (?, ?)",
        [
            ("embedding_model", "text-embedding-3-small"),
            ("embedding_dim", str(embedding_dim)),
        ],
    )
    con.commit()
    con.close()
    return db


# ── Fatal check still runs in fast mode ───────────────────────────────


def test_fast_mode_catches_dim_mismatch(tmp_path):
    """The only check that must survive fast mode is the embedding-dim
    comparison — that's what blocks retrieval from serving garbage."""
    from app.ingestion.manifest import (
        build_artifact_manifest,
        verify_manifest,
        write_manifest,
    )

    db = _tiny_db(tmp_path, embedding_dim=768)
    write_manifest(str(db), build_artifact_manifest(str(db), include_hash=False))

    r = verify_manifest(str(db), expected_embedding_dim=1536, fast=True)
    assert r.status == "error", "fast mode must still fail on dim mismatch"


def test_fast_mode_matches_ok_when_dims_agree(tmp_path):
    from app.ingestion.manifest import (
        build_artifact_manifest,
        verify_manifest,
        write_manifest,
    )

    db = _tiny_db(tmp_path, embedding_dim=1536)
    write_manifest(str(db), build_artifact_manifest(str(db), include_hash=False))

    r = verify_manifest(str(db), expected_embedding_dim=1536, fast=True)
    assert r.status == "ok"


def test_fast_mode_degrades_on_missing_manifest(tmp_path):
    from app.ingestion.manifest import verify_manifest

    db = _tiny_db(tmp_path)  # no manifest written
    r = verify_manifest(str(db), expected_embedding_dim=1536, fast=True)
    assert r.status == "degraded"


# ── Fast mode actually skips row-count work ───────────────────────────


def test_fast_mode_skips_row_counts(tmp_path):
    """``live`` dict returned in fast mode must not carry row counts —
    proves we didn't run the ``SELECT COUNT(*)`` queries."""
    from app.ingestion.manifest import (
        build_artifact_manifest,
        verify_manifest,
        write_manifest,
    )

    db = _tiny_db(tmp_path, embedding_dim=1536, rows=100)
    write_manifest(str(db), build_artifact_manifest(str(db), include_hash=False))

    r = verify_manifest(str(db), expected_embedding_dim=1536, fast=True)
    # Non-fast mode would include sources/chunks/embeddings counts. Fast
    # mode's live payload is the lightweight subset.
    assert "sources" not in r.live
    assert "chunks" not in r.live
    assert "embeddings" not in r.live


def test_lightweight_manifest_skips_count_queries(tmp_path):
    """Semantic proof that the fast-path helper avoids the expensive
    SELECT COUNT(*) work. Timing-based tests are flaky on tiny DBs
    where both paths are sub-millisecond, so we assert the shape
    instead: ``_lightweight_live_manifest`` returns only the keys that
    don't require a COUNT.
    """
    from app.ingestion.manifest import (
        _lightweight_live_manifest,
        build_artifact_manifest,
    )

    db = _tiny_db(tmp_path, embedding_dim=1536, rows=1000)
    light = _lightweight_live_manifest(str(db))
    full = build_artifact_manifest(str(db), include_hash=False)

    # Expensive fields in the full manifest.
    for expensive in ("sources", "chunks", "embeddings", "objectives"):
        assert expensive in full
        assert expensive not in light, (
            f"fast path leaked {expensive} — would still pay COUNT(*)"
        )
    # Cheap fields that both paths carry (used by the dim-mismatch check).
    assert light["ingestion_meta"]["embedding_dim"] == "1536"
    assert light["status"] == "ok"


# ── Readiness probe uses fast mode ────────────────────────────────────


def test_readiness_probe_calls_verify_manifest_fast_mode():
    """Pin the wiring: ``/health/ready`` must call ``verify_manifest``
    with ``fast=True`` so the per-probe disk cost stays bounded. A
    regression that dropped the kwarg would silently double work."""
    src = open("app/routers/health.py", encoding="utf-8").read()
    assert "verify_manifest(" in src
    assert "fast=True" in src
