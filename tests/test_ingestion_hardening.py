"""Phase 7 — ingestion metadata validation + artifact manifest.

Covers:
  * validate_source_row rejects each malformed field category.
  * validate_rows rolls up a batch into a compact report.
  * build_artifact_manifest reads counts + ingestion_meta from a real
    sqlite DB and populates the SHA-256 only when requested.
  * write_manifest / read_manifest round-trip is stable.
  * verify_manifest:
      - ok path
      - degraded when stored manifest is absent
      - degraded on row-count drift
      - error on embedding-dim mismatch
  * /health/ready exposes the artifact_manifest component.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from app.ingestion.manifest import (
    ARTIFACT_MANIFEST_VERSION,
    build_artifact_manifest,
    manifest_path_for,
    read_manifest,
    verify_manifest,
    write_manifest,
)
from app.ingestion.validators import (
    VALID_INSTRUMENTS,
    VALID_PERSPECTIVES,
    VALID_TIERS,
    validate_rows,
    validate_source_row,
)


# ── validate_source_row ────────────────────────────────────────────────


def _ok_row() -> dict:
    return {
        "source_id": "C002db96efd",
        "tier": "curated",
        "canonical_url": "https://example.com/unclos",
        "country": "International",
        "instrument": "unclos",
        "source_perspective": "official_primary",
        "authority_tier": 1,
        "authority_sub_tier": "1A",
        "publish_date": "1982-12-10",
        "fetched_at": "2024-01-15T00:00:00Z",
        "domain": "example.com",
    }


def test_ok_row_has_no_violations():
    assert validate_source_row(_ok_row()) == []


def test_source_id_must_match_pattern():
    row = _ok_row() | {"source_id": "not-a-real-id"}
    vs = [str(v) for v in validate_source_row(row)]
    assert any("source_id" in v for v in vs)


def test_source_id_missing_is_flagged():
    row = _ok_row()
    del row["source_id"]
    vs = validate_source_row(row)
    assert any(v.field == "source_id" for v in vs)


def test_tier_must_be_known():
    row = _ok_row() | {"tier": "random"}
    vs = validate_source_row(row)
    assert any(v.field == "tier" for v in vs)


def test_canonical_url_must_be_http_with_host():
    row = _ok_row() | {"canonical_url": "not a url"}
    vs = validate_source_row(row)
    assert any(v.field == "canonical_url" for v in vs)

    row2 = _ok_row() | {"canonical_url": "ftp://example.com"}
    vs2 = validate_source_row(row2)
    assert any(v.field == "canonical_url" for v in vs2)


def test_canonical_url_optional_for_local_tier():
    row = _ok_row() | {"tier": "local", "canonical_url": ""}
    assert validate_source_row(row) == []


def test_instrument_must_be_known_when_present():
    row = _ok_row() | {"instrument": "star-wars-treaty"}
    vs = validate_source_row(row)
    assert any(v.field == "instrument" for v in vs)


def test_instrument_normalization_accepts_mixed_case():
    row = _ok_row() | {"instrument": "UNCLOS"}
    assert validate_source_row(row) == []


def test_source_perspective_bounded():
    row = _ok_row() | {"source_perspective": "rumour"}
    vs = validate_source_row(row)
    assert any(v.field == "source_perspective" for v in vs)


def test_authority_tier_must_be_in_set():
    row = _ok_row() | {"authority_tier": 7}
    vs = validate_source_row(row)
    assert any(v.field == "authority_tier" for v in vs)


def test_domain_rejects_paths_and_spaces():
    row = _ok_row() | {"domain": "example.com/foo"}
    vs = validate_source_row(row)
    assert any(v.field == "domain" for v in vs)


def test_iso_date_fields_flag_non_dates():
    row = _ok_row() | {"publish_date": "last tuesday"}
    vs = validate_source_row(row)
    assert any(v.field == "publish_date" for v in vs)


# ── validate_rows roll-up ─────────────────────────────────────────────


def test_validate_rows_produces_compact_report():
    rows = [
        _ok_row(),
        _ok_row() | {"source_id": "bad-id"},
        _ok_row() | {"tier": "random", "source_perspective": "rumour"},
        _ok_row(),
    ]
    report = validate_rows(rows)
    assert report["total"] == 4
    assert report["invalid"] == 2
    assert report["violations_by_field"]["source_id"] == 1
    assert report["violations_by_field"]["tier"] == 1
    assert report["violations_by_field"]["source_perspective"] == 1
    assert len(report["examples"]) == 2


def test_validate_rows_examples_are_capped():
    report = validate_rows(
        [_ok_row() | {"tier": "bogus"} for _ in range(50)]
    )
    # Examples capped at 20 to keep ingestion logs readable.
    assert len(report["examples"]) == 20
    assert report["invalid"] == 50


def test_canonical_value_sets_are_frozen():
    """Regression guard — VALID_* sets are module-level constants used
    across the codebase. Keep them immutable so a future bug in a caller
    can't accidentally add a new perspective via ``.add()``."""
    for s in (VALID_TIERS, VALID_PERSPECTIVES, VALID_INSTRUMENTS):
        with pytest.raises(AttributeError):
            s.add("something")  # type: ignore[attr-defined]


# ── Artifact manifest build + round-trip ───────────────────────────────


def _make_tiny_db(tmp: Path, *, embedding_dim: int = 1536) -> Path:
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
    con.executemany(
        "INSERT INTO sources VALUES (?)",
        [("C0000000001",), ("C0000000002",), ("C0000000003",)],
    )
    con.executemany(
        "INSERT INTO chunks VALUES (?, ?)",
        [("C0000000001:C0", "C0000000001"), ("C0000000002:C0", "C0000000002")],
    )
    con.execute("INSERT INTO chunk_embeddings VALUES ('C0000000001:C0')")
    con.executemany(
        "INSERT INTO ingestion_meta VALUES (?, ?)",
        [
            ("embedding_model", "text-embedding-3-small"),
            ("embedding_dim", str(embedding_dim)),
            ("last_ingest_run", "2024-01-15T00:00:00Z"),
            ("corpus_version", "v1.0.0"),
        ],
    )
    con.commit()
    con.close()
    return db


def test_build_manifest_populates_counts_and_meta(tmp_path):
    db = _make_tiny_db(tmp_path)
    m = build_artifact_manifest(str(db), include_hash=False)
    assert m["status"] == "ok"
    assert m["sources"] == 3
    assert m["chunks"] == 2
    assert m["embeddings"] == 1
    assert m["objectives"] == 0
    assert m["ingestion_meta"]["embedding_dim"] == "1536"
    assert m["ingestion_meta"]["corpus_version"] == "v1.0.0"
    # File hash skipped on request to keep big-DB builds fast.
    assert "db_sha256" not in m
    assert m["manifest_version"] == ARTIFACT_MANIFEST_VERSION


def test_build_manifest_computes_hash_when_requested(tmp_path):
    db = _make_tiny_db(tmp_path)
    m = build_artifact_manifest(str(db), include_hash=True)
    assert "db_sha256" in m
    assert len(m["db_sha256"]) == 64


def test_build_manifest_on_missing_db():
    m = build_artifact_manifest("/tmp/does-not-exist.db", include_hash=False)
    assert m["status"] == "missing"


def test_write_and_read_manifest_roundtrip(tmp_path):
    db = _make_tiny_db(tmp_path)
    m = build_artifact_manifest(str(db), include_hash=False)
    path = write_manifest(str(db), m)
    assert os.path.exists(path)
    assert path == manifest_path_for(str(db))
    assert read_manifest(str(db)) == m


def test_read_manifest_missing_returns_none(tmp_path):
    assert read_manifest(str(tmp_path / "ghost.db")) is None


def test_write_manifest_is_atomic(tmp_path):
    """A crash mid-write must not leave a truncated JSON that the runtime
    would then refuse to read. ``write_manifest`` uses ``os.replace`` for
    this — confirm the temp file is gone on success."""
    db = _make_tiny_db(tmp_path)
    m = build_artifact_manifest(str(db), include_hash=False)
    path = write_manifest(str(db), m)
    assert os.path.exists(path)
    assert not os.path.exists(path + ".tmp")


# ── verify_manifest ────────────────────────────────────────────────────


def test_verify_ok_when_manifest_matches_live(tmp_path):
    db = _make_tiny_db(tmp_path, embedding_dim=1536)
    write_manifest(
        str(db), build_artifact_manifest(str(db), include_hash=False)
    )
    r = verify_manifest(str(db), expected_embedding_dim=1536)
    assert r.status == "ok"


def test_verify_degraded_when_no_manifest_present(tmp_path):
    db = _make_tiny_db(tmp_path)
    r = verify_manifest(str(db), expected_embedding_dim=1536)
    # No manifest file → degraded (can still serve, but operator should
    # run build_artifact_manifest after ingestion).
    assert r.status == "degraded"
    assert r.checks["stored_manifest"]["status"] == "degraded"


def test_verify_error_on_embedding_dim_mismatch(tmp_path):
    db = _make_tiny_db(tmp_path, embedding_dim=768)
    r = verify_manifest(str(db), expected_embedding_dim=1536)
    # Dim drift between stored vectors and code constant means inner
    # products are meaningless. This MUST be fatal.
    assert r.status == "error"


def test_verify_degraded_on_row_count_drift(tmp_path):
    db = _make_tiny_db(tmp_path)
    write_manifest(
        str(db), build_artifact_manifest(str(db), include_hash=False)
    )
    # Simulate drift: insert 10 more sources (bumps 3 → 13, +333%).
    con = sqlite3.connect(db)
    con.executemany(
        "INSERT INTO sources VALUES (?)",
        [(f"C{i:010x}",) for i in range(10_000, 10_010)],
    )
    con.commit()
    con.close()

    r = verify_manifest(str(db), expected_embedding_dim=1536)
    assert r.status == "degraded"
    assert r.checks["sources_count"]["status"] == "degraded"


def test_verify_error_when_db_missing():
    r = verify_manifest("/tmp/nonexistent-curated.db", expected_embedding_dim=1536)
    assert r.status == "error"
    assert r.checks["db_present"]["status"] == "error"


# ── Readiness probe surfaces the manifest component ────────────────────


def test_readiness_includes_artifact_manifest_component(tmp_path):
    from unittest.mock import patch
    from fastapi.testclient import TestClient

    from app.main import app

    db = _make_tiny_db(tmp_path)
    write_manifest(
        str(db), build_artifact_manifest(str(db), include_hash=False)
    )

    with patch("app.routers.health.CURATED_DB_PATH", str(db)):
        with TestClient(app) as client:
            r = client.get("/health/ready")
    body = r.json()
    assert "artifact_manifest" in body["components"]
    assert body["components"]["artifact_manifest"]["status"] in (
        "ok",
        "degraded",
    )
