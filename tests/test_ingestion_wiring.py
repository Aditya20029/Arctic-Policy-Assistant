"""Phase 2 — ingestion scripts actually invoke the validators + manifest.

The existing ``tests/test_ingestion_hardening.py`` covers the library
modules in isolation (``validate_rows``, ``build_artifact_manifest``,
``verify_manifest``). These tests guard the wiring in the scripts:
a regression that unbinds the helpers from the ingest/embed flows would
silently break the readiness signal without breaking any library test.
"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_script(name: str):
    """Import a ``scripts/*.py`` module by path without running ``main``."""
    path = PROJECT_ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"scripts.{name}", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_tiny_db(tmp: Path) -> Path:
    db = tmp / "curated.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE sources (
            source_id TEXT PRIMARY KEY,
            title TEXT,
            canonical_url TEXT,
            tier TEXT,
            fetched_at TEXT,
            country TEXT,
            instrument TEXT,
            source_perspective TEXT,
            authority_tier INTEGER
        );
        CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, source_id TEXT);
        CREATE TABLE chunk_embeddings (chunk_id TEXT PRIMARY KEY);
        CREATE TABLE objectives (objective_id TEXT PRIMARY KEY);
        CREATE TABLE ingestion_meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    con.executemany(
        "INSERT INTO sources (source_id, tier, canonical_url, instrument, "
        "source_perspective, authority_tier) VALUES (?, ?, ?, ?, ?, ?)",
        [
            # Valid row
            ("C002db96efd", "curated", "https://example.com/x", "unclos",
             "official_primary", 1),
            # Invalid: bogus instrument
            ("C0055c1d296", "curated", "https://example.com/y",
             "star_wars_treaty", "unknown", 2),
        ],
    )
    con.executemany(
        "INSERT INTO ingestion_meta VALUES (?, ?)",
        [
            ("embedding_model", "text-embedding-3-small"),
            ("embedding_dim", "1536"),
        ],
    )
    con.commit()
    con.close()
    return db


# ── ingest_curated wires validate_rows + artifact manifest ───────────


def test_ingest_script_has_validation_helper(tmp_path):
    ingest = _load_script("ingest_curated.py")
    assert hasattr(ingest, "_run_metadata_validation")
    assert hasattr(ingest, "_write_artifact_manifest")


def test_metadata_validation_reports_violations(tmp_path, capsys):
    ingest = _load_script("ingest_curated.py")
    db = _make_tiny_db(tmp_path)
    con = sqlite3.connect(db)
    try:
        ingest._run_metadata_validation(con, strict=False)
    finally:
        con.close()
    out = capsys.readouterr().out
    assert "Metadata validation:" in out
    # The bogus instrument row must be surfaced.
    assert "1/2 invalid" in out or "invalid" in out
    assert "instrument" in out


def test_strict_validation_raises_on_invalid_rows(tmp_path):
    ingest = _load_script("ingest_curated.py")
    db = _make_tiny_db(tmp_path)
    con = sqlite3.connect(db)
    try:
        with pytest.raises(SystemExit) as exc:
            ingest._run_metadata_validation(con, strict=True)
        assert "STRICT" in str(exc.value) or exc.value.code in (1, "1")
    finally:
        con.close()


def test_artifact_manifest_is_written(tmp_path):
    ingest = _load_script("ingest_curated.py")
    db = _make_tiny_db(tmp_path)
    ingest._write_artifact_manifest(str(db), include_hash=False)

    from app.ingestion.manifest import read_manifest

    manifest = read_manifest(str(db))
    assert manifest is not None
    assert manifest["sources"] == 2
    assert manifest["status"] == "ok"
    # Skipped hash by request.
    assert "db_sha256" not in manifest


def test_artifact_manifest_includes_hash_when_requested(tmp_path):
    ingest = _load_script("ingest_curated.py")
    db = _make_tiny_db(tmp_path)
    ingest._write_artifact_manifest(str(db), include_hash=True)

    from app.ingestion.manifest import read_manifest

    manifest = read_manifest(str(db))
    assert manifest is not None
    assert "db_sha256" in manifest
    assert len(manifest["db_sha256"]) == 64


# ── build_embeddings wires the manifest refresh ──────────────────────


def test_build_embeddings_imports_manifest_helpers():
    """Regression guard: the ``__main__`` block of build_embeddings.py
    calls ``build_artifact_manifest`` + ``write_manifest``. A refactor
    that drops either would silently stop refreshing the manifest after
    embed runs; this test just pins the module-level import path."""
    src = (PROJECT_ROOT / "scripts" / "build_embeddings.py").read_text()
    has_build = "build_artifact_manifest" in src
    has_write = "write_manifest" in src
    assert has_build, "build_embeddings.py no longer imports build_artifact_manifest"
    assert has_write, "build_embeddings.py no longer imports write_manifest"
    # Sanity-check: the import is inside a try/except so missing helpers
    # degrade rather than crash the embed run.
    assert "ImportError" in src
