"""Regression review — manifest must not leak the absolute DB path.

Earlier ``build_run_manifest`` / ``build_chat_manifest`` put
``db_path`` and ``versions.corpus.path`` into every response body.
On a prod server those fields would reveal server-internal layout
like ``/var/lib/jag/curated.db`` to every API consumer.

These tests guard against regression: both manifests must surface
the DB basename only.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field


@dataclass
class _Pack:
    sources: list
    chunks: list
    diagnostics: dict = field(default_factory=dict)


def _abs_path(tmp_path) -> str:
    """Create a real DB at a deep absolute path so basename stripping
    actually has something to strip."""
    # Directory depth chosen so the test is obvious on failure.
    deep = os.path.join(str(tmp_path), "var", "lib", "jag", "internal")
    os.makedirs(deep, exist_ok=True)
    db = os.path.join(deep, "curated.db")
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE sources (source_id TEXT);"
        "CREATE TABLE chunks (chunk_id TEXT);"
        "CREATE TABLE chunk_embeddings (chunk_id TEXT);"
        "CREATE TABLE objectives (objective_id TEXT);"
        "CREATE TABLE ingestion_meta (key TEXT, value TEXT);"
    )
    con.commit()
    con.close()
    return db


def test_scenario_manifest_redacts_absolute_db_path(tmp_path):
    from app.pipeline.response import build_run_manifest

    db = _abs_path(tmp_path)
    manifest = build_run_manifest(
        run_id="r",
        pack=_Pack(sources=[], chunks=[]),
        git_sha="",
        evaluator_model="",
        composer_model="",
        trust_summary={"level": "low"},
        scenario_timeout_s=1,
        max_chunks=1,
        max_obj_per_country=1,
        min_confidence=0.0,
        eval_concurrency=1,
        eval_batch_size=1,
        db_path=db,
        risk_profile="",
        use_web=False,
        web_retrieval_enabled=False,
    )
    # ``config.db_path`` must be the basename, not the absolute path.
    assert manifest["config"]["db_path"] == "curated.db"
    assert manifest["versions"]["corpus"]["path"] == "curated.db"
    # Defensive: no part of the response should contain the internal
    # directory tree.
    assert "/var/lib/jag/internal" not in str(manifest)


def test_chat_manifest_redacts_absolute_db_path(tmp_path):
    from app.pipeline.response import build_chat_manifest

    db = _abs_path(tmp_path)
    manifest = build_chat_manifest(
        _Pack(sources=[], chunks=[]),
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model="",
        db_path=db,
        verify_ok=None,
        escalated=False,
    )
    assert manifest["versions"]["corpus"]["path"] == "curated.db"
    assert "/var/lib/jag/internal" not in str(manifest)


def test_corpus_version_handles_missing_path_without_crash():
    """Empty/None db_path must not raise and must produce an empty
    basename — we don't want defensive coding on the caller side."""
    from app.pipeline.response import _corpus_version

    info = _corpus_version("")
    assert info["path"] == ""
    assert info["status"] == "missing"
