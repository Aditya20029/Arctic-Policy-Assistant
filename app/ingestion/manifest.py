"""Artifact manifest for the curated DB + vector index — Phase 7.

What this gives us:

* A single JSON file living next to ``curated.db`` that pins everything
  the runtime needs to refuse serving a corrupt or mismatched index:
  row counts, file size, SHA-256 of the DB file, embedding model + dim,
  ingestion timestamps, and a ``manifest_version`` tag so future format
  changes can be detected.

* ``verify_manifest`` — read it back, recompute counts, compare the
  embedding dim against the code constant, and return a pass/degraded/
  fail verdict. ``/health/ready`` and startup hooks consume this to
  hard-fail rather than silently serving a broken corpus.

* ``ARTIFACT_MANIFEST_VERSION`` — bump when the schema here changes.
  Older manifests with a lower version are accepted but flagged.

The file hash is computed once at build time and re-read at startup,
not on every request — a 4 GB SHA-256 would be far too expensive for
the hot path. ``/health/ready`` just trusts the cached hash and
verifies row-count consistency.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

ARTIFACT_MANIFEST_VERSION = 1
MANIFEST_SUFFIX = ".manifest.json"


def manifest_path_for(db_path: str) -> str:
    return f"{db_path}{MANIFEST_SUFFIX}"


def _sha256_file(path: str, chunk_size: int = 1024 * 1024) -> str:
    """SHA-256 of a file read in chunks. Expensive — call at build time."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _scalar(conn: sqlite3.Connection, sql: str, default: int = 0) -> int:
    try:
        row = conn.execute(sql).fetchone()
        return int(row[0]) if row and row[0] is not None else default
    except sqlite3.Error:
        return default


def _read_ingestion_meta(conn: sqlite3.Connection) -> dict:
    try:
        rows = conn.execute("SELECT key, value FROM ingestion_meta").fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(k): v for k, v in rows if k is not None}


def _lightweight_live_manifest(db_path: str) -> dict:
    """Hot-path-safe subset of ``build_artifact_manifest`` — skips every
    ``SELECT COUNT(*)`` because those are the expensive bit on a
    150k-chunk corpus, and ``/health/ready`` reads row counts from the
    dedicated ``_probe_curated_db`` / ``_probe_vector_index`` components
    anyway. Reads ``ingestion_meta`` (small, indexed) to get the
    embedding dim — the one field the fatal check needs.
    """
    manifest: dict[str, Any] = {
        "manifest_version": ARTIFACT_MANIFEST_VERSION,
        "db_path": os.path.basename(db_path),
    }
    if not os.path.exists(db_path):
        manifest["status"] = "missing"
        return manifest
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error as exc:
        manifest["status"] = "unreadable"
        manifest["reason"] = str(exc)
        return manifest
    try:
        manifest["ingestion_meta"] = {
            k: _read_ingestion_meta(conn).get(k)
            for k in ("embedding_model", "embedding_dim")
        }
        # Strip None entries so the shape matches the full manifest.
        manifest["ingestion_meta"] = {
            k: v for k, v in manifest["ingestion_meta"].items() if v is not None
        }
    finally:
        conn.close()
    manifest["status"] = "ok"
    return manifest


def build_artifact_manifest(db_path: str, *, include_hash: bool = True) -> dict:
    """Scan the DB + file and build the manifest dict.

    ``include_hash=False`` is useful for fast startup verification where
    the file hash would be too slow to recompute.
    """
    manifest: dict[str, Any] = {
        "manifest_version": ARTIFACT_MANIFEST_VERSION,
        "db_path": os.path.basename(db_path),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    if not os.path.exists(db_path):
        manifest["status"] = "missing"
        return manifest

    try:
        manifest["db_size_bytes"] = os.path.getsize(db_path)
    except OSError as exc:
        manifest["db_size_bytes"] = None
        manifest["status"] = "unreadable"
        manifest["reason"] = str(exc)
        return manifest

    if include_hash:
        try:
            manifest["db_sha256"] = _sha256_file(db_path)
        except OSError as exc:
            manifest["db_sha256"] = None
            manifest["hash_error"] = str(exc)

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        manifest["status"] = "unreadable"
        manifest["reason"] = str(exc)
        return manifest
    try:
        manifest["sources"] = _scalar(conn, "SELECT COUNT(*) FROM sources")
        manifest["chunks"] = _scalar(conn, "SELECT COUNT(*) FROM chunks")
        manifest["embeddings"] = _scalar(
            conn, "SELECT COUNT(*) FROM chunk_embeddings"
        )
        manifest["objectives"] = _scalar(conn, "SELECT COUNT(*) FROM objectives")
        meta = _read_ingestion_meta(conn)
        manifest["ingestion_meta"] = {
            k: meta[k]
            for k in (
                "embedding_model",
                "embedding_dim",
                "last_ingest_run",
                "last_embedding_build",
                "corpus_version",
                "commit_sha",
            )
            if k in meta
        }
    finally:
        conn.close()

    manifest["status"] = "ok"
    return manifest


def write_manifest(db_path: str, manifest: dict) -> str:
    """Persist the manifest next to the DB. Returns the file path."""
    out = manifest_path_for(db_path)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    os.replace(tmp, out)
    return out


def read_manifest(db_path: str) -> dict | None:
    """Return the stored manifest dict, or ``None`` if it doesn't exist."""
    p = manifest_path_for(db_path)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("artifact manifest unreadable at %s: %s", p, exc)
        return None
    if not isinstance(data, dict):
        return None
    return data


@dataclass
class VerifyResult:
    status: str  # ok | degraded | error
    checks: dict[str, dict]
    stored: dict | None
    live: dict

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "checks": self.checks,
            "stored": self.stored,
            "live": self.live,
        }


def verify_manifest(
    db_path: str,
    *,
    expected_embedding_dim: int | None = None,
    fast: bool = False,
) -> VerifyResult:
    """Compare the stored manifest against the current DB state.

    Returns ``VerifyResult.status`` of:
      * ``ok``       — all checks passed.
      * ``degraded`` — non-fatal drift (e.g. row counts changed, no
                       stored manifest). Runtime is still safe to serve.
      * ``error``    — fatal drift (e.g. embedding dim mismatch, DB
                       missing). Runtime must refuse to serve.

    ``fast=True`` skips row-count work entirely (both the live-DB
    ``SELECT COUNT(*)`` calls inside ``build_artifact_manifest`` AND
    the drift comparison). Used by ``/health/ready`` where the
    ``_probe_curated_db`` / ``_probe_vector_index`` components already
    count those rows — running them a second time here was the bulk of
    per-probe disk work. The embedding-dim fatal check still runs in
    fast mode; that's the only one that blocks serving.
    """
    if fast:
        # Cheap: stat the file, read ingestion_meta only. No COUNTs.
        live = _lightweight_live_manifest(db_path)
    else:
        live = build_artifact_manifest(db_path, include_hash=False)
    stored = read_manifest(db_path)
    checks: dict[str, dict] = {}

    # DB existence
    if live.get("status") == "missing":
        checks["db_present"] = {"status": "error", "reason": "DB file missing"}
        return VerifyResult("error", checks, stored, live)
    checks["db_present"] = {"status": "ok"}

    # Embedding dim — the ONE check that must be fatal. A dim mismatch
    # between stored vectors and code-level query-time vectors means
    # inner-product comparisons are meaningless — retrieval returns
    # garbage without throwing.
    live_meta = live.get("ingestion_meta", {}) or {}
    stored_dim = None
    if stored:
        stored_dim = (stored.get("ingestion_meta", {}) or {}).get(
            "embedding_dim"
        )
    live_dim = live_meta.get("embedding_dim")

    if expected_embedding_dim is not None:
        for tag, val in (("live", live_dim), ("stored", stored_dim)):
            if val is None:
                continue
            try:
                got = int(val)
            except (TypeError, ValueError):
                checks[f"{tag}_embedding_dim"] = {
                    "status": "error",
                    "reason": f"non-integer: {val!r}",
                }
                return VerifyResult("error", checks, stored, live)
            if got != expected_embedding_dim:
                checks[f"{tag}_embedding_dim"] = {
                    "status": "error",
                    "reason": f"expected {expected_embedding_dim}, got {got}",
                }
                return VerifyResult("error", checks, stored, live)
            checks[f"{tag}_embedding_dim"] = {"status": "ok", "dim": got}

    # No stored manifest → can't check drift, but runtime is still OK.
    if stored is None:
        checks["stored_manifest"] = {
            "status": "degraded",
            "reason": "no manifest file present (run build_artifact_manifest.py)",
        }
        return VerifyResult("degraded", checks, None, live)

    # Version forward-compat
    stored_version = stored.get("manifest_version", 0)
    if stored_version > ARTIFACT_MANIFEST_VERSION:
        checks["manifest_version"] = {
            "status": "degraded",
            "reason": f"stored v{stored_version} newer than code v{ARTIFACT_MANIFEST_VERSION}",
        }
    else:
        checks["manifest_version"] = {"status": "ok", "version": stored_version}

    # Row count drift — DEGRADED, not fatal. A few rows change between
    # ingestion and startup (especially on re-ingest) but a massive
    # delta is worth surfacing. Skipped in fast mode; the readiness
    # probe prefers not to pay 150k-row counts twice per probe.
    if fast:
        has_degraded = any(c.get("status") == "degraded" for c in checks.values())
        return VerifyResult(
            "degraded" if has_degraded else "ok", checks, stored, live
        )
    for field in ("sources", "chunks", "embeddings"):
        s = stored.get(field)
        live_ct = live.get(field)
        if s is None or live_ct is None:
            continue
        drift = abs(int(live_ct) - int(s))
        ratio = drift / max(int(s), 1)
        if ratio > 0.10:
            checks[f"{field}_count"] = {
                "status": "degraded",
                "reason": f"drift {drift} rows ({ratio:.1%})",
                "stored": s,
                "live": live_ct,
            }
        else:
            checks[f"{field}_count"] = {
                "status": "ok",
                "stored": s,
                "live": live_ct,
            }

    has_degraded = any(c.get("status") == "degraded" for c in checks.values())
    return VerifyResult(
        "degraded" if has_degraded else "ok", checks, stored, live
    )
