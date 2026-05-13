"""Web evidence snapshotting — Phase 5.

Every successful web retrieval can persist a compact snapshot of what the
provider returned so a later report can be audited against the exact text
the LLM saw. Snapshots live in ``ops.db`` (not the curated corpus DB)
because they're operational telemetry, not part of the corpus.

Design constraints:
  * Writes are fire-and-forget — ``persist_snapshots`` NEVER raises and
    runs off the event loop so a broken ops.db cannot slow or break
    web retrieval.
  * ``content_hash`` is stable under whitespace + case differences so
    reruns against the same page produce the same hash. That's what
    makes the manifest's ``web_snapshots`` field a reproducibility
    anchor rather than noise.
  * ``snapshot_id`` is deterministic too — a function of
    ``(query, url, content_hash)`` — so re-fetching the same page for
    the same query doesn't multiply snapshot rows.
  * URL/title are truncated on write to keep the schema bounded.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlparse

log = logging.getLogger(__name__)

# Keep values short. Real URLs rarely cross 500 chars; snippet cap is set
# to keep the ops DB compact without losing analytically useful context.
_MAX_URL_LEN = 1024
_MAX_TITLE_LEN = 512
_MAX_SNIPPET_LEN = 4096

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_text(text: str | None) -> str:
    """Whitespace-collapsed, lowercased text for stable hashing.

    Intentionally NOT stripping punctuation or anything semantic — we want
    the same page to hash identically on re-fetch, even if one provider
    run has slightly different indentation or line breaks.
    """
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", text.strip()).lower()


def content_hash(text: str | None) -> str:
    """SHA-256 hex digest of the normalized content text."""
    return hashlib.sha256(_normalize_text(text).encode("utf-8")).hexdigest()


def snapshot_id(query: str, url: str, content_hash_hex: str) -> str:
    """Deterministic snapshot id: first 16 hex chars of
    SHA-256(``query\\x1f`` + url + ``\\x1f`` + content_hash)."""
    raw = f"{query}\x1f{url}\x1f{content_hash_hex}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc
    except (ValueError, AttributeError):
        return ""
    # Drop port, leave subdomain. Lowercased for grouping.
    return host.split(":", 1)[0].lower()


@dataclass
class WebSnapshot:
    id: str
    run_id: str | None
    query: str
    provider: str
    url: str
    title: str
    domain: str
    fetched_at: float
    content_text: str
    content_hash: str
    score: float | None
    rank: int | None

    @classmethod
    def from_chunk(
        cls,
        *,
        query: str,
        provider: str,
        url: str,
        title: str | None,
        content_text: str | None,
        score: float | None,
        rank: int | None,
        run_id: str | None,
        fetched_at: float | None = None,
    ) -> "WebSnapshot":
        # Ensure stable, bounded fields even if the provider returns junk.
        safe_url = (url or "")[:_MAX_URL_LEN]
        safe_title = (title or "")[:_MAX_TITLE_LEN]
        safe_snippet = (content_text or "")[:_MAX_SNIPPET_LEN]
        chash = content_hash(content_text)
        return cls(
            id=snapshot_id(query, safe_url, chash),
            run_id=run_id,
            query=query,
            provider=provider,
            url=safe_url,
            title=safe_title,
            domain=_domain_of(safe_url),
            fetched_at=fetched_at if fetched_at is not None else time.time(),
            content_text=safe_snippet,
            content_hash=chash,
            score=score,
            rank=rank,
        )


# ── Schema ─────────────────────────────────────────────────────────────

_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS web_snapshots (
    id            TEXT NOT NULL,
    run_id        TEXT,
    query         TEXT NOT NULL,
    provider      TEXT NOT NULL,
    url           TEXT NOT NULL,
    title         TEXT,
    domain        TEXT,
    fetched_at    REAL NOT NULL,
    content_text  TEXT,
    content_hash  TEXT NOT NULL,
    score         REAL,
    rank          INTEGER,
    created_at    REAL NOT NULL,
    PRIMARY KEY (id, run_id)
);
CREATE INDEX IF NOT EXISTS idx_web_snapshots_run_id ON web_snapshots(run_id);
CREATE INDEX IF NOT EXISTS idx_web_snapshots_hash ON web_snapshots(content_hash);
CREATE INDEX IF NOT EXISTS idx_web_snapshots_domain ON web_snapshots(domain);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create the snapshot table if missing. Idempotent."""
    conn.executescript(_SCHEMA_DDL)


# ── Write path ─────────────────────────────────────────────────────────


def _insert_rows(ops_db_path: str, snapshots: list[WebSnapshot]) -> int:
    if not snapshots:
        return 0
    now = time.time()
    con = sqlite3.connect(ops_db_path, timeout=2.0)
    try:
        ensure_schema(con)
        con.executemany(
            """
            INSERT OR REPLACE INTO web_snapshots (
                id, run_id, query, provider, url, title, domain,
                fetched_at, content_text, content_hash, score, rank, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    s.id,
                    s.run_id,
                    s.query,
                    s.provider,
                    s.url,
                    s.title,
                    s.domain,
                    s.fetched_at,
                    s.content_text,
                    s.content_hash,
                    s.score,
                    s.rank,
                    now,
                )
                for s in snapshots
            ],
        )
        con.commit()
        return len(snapshots)
    finally:
        con.close()


def current_run_id() -> str | None:
    """Read the scenario pipeline's per-run contextvar without a hard dep.

    Returns ``None`` in chat-only contexts, during tests, or when the
    contextvar module hasn't been imported yet.
    """
    try:
        from app.scenario_pipeline import _current_run_id
    except ImportError:
        return None
    rid = _current_run_id.get("")
    return rid or None


async def persist_snapshots(
    ops_db_path: str, snapshots: Iterable[WebSnapshot]
) -> list[str]:
    """Write snapshots off the event loop; return ids of successful writes.

    NEVER raises: a broken ops.db must not poison a healthy web-retrieval
    request. Callers that care about the snapshot ids (e.g. for the run
    manifest) can consume the return value; callers that don't can await
    and discard.
    """
    snaps = list(snapshots)
    if not snaps:
        return []
    try:
        await asyncio.to_thread(_insert_rows, ops_db_path, snaps)
        return [s.id for s in snaps]
    except (sqlite3.Error, OSError) as exc:
        log.warning(
            "web snapshot persist skipped (%s): %s", type(exc).__name__, exc
        )
        return []


# ── Read path (for run manifest + audit tooling) ───────────────────────


async def persist_snapshots_from_pack(
    ops_db_path: str,
    pack,
    *,
    query: str,
    provider: str,
    run_id: str | None = None,
) -> list[str]:
    """Convenience wrapper: extract web-source chunks from a retrieval
    pack and persist one snapshot per chunk.

    A source_id prefixed with ``W`` identifies a web-originated chunk in
    this codebase. Curated / local-file sources are skipped.
    """
    if pack is None or not getattr(pack, "chunks", None):
        return []

    if run_id is None:
        run_id = current_run_id()

    # Quick lookup of per-source metadata (title, url) off the pack.
    sources_by_id = {getattr(s, "source_id", None): s for s in pack.sources or []}

    snaps: list[WebSnapshot] = []
    for rank, chunk in enumerate(pack.chunks, start=1):
        sid = getattr(chunk, "source_id", "")
        if not sid or not sid.startswith("W"):
            continue
        src = sources_by_id.get(sid)
        url = getattr(src, "canonical_url", "") or getattr(src, "url", "")
        title = getattr(src, "title", "") if src else ""
        score = getattr(chunk, "score", None)
        snaps.append(
            WebSnapshot.from_chunk(
                query=query,
                provider=provider,
                url=url,
                title=title,
                content_text=getattr(chunk, "text", ""),
                score=score if isinstance(score, (int, float)) else None,
                rank=rank,
                run_id=run_id,
            )
        )
    return await persist_snapshots(ops_db_path, snaps)


def fetch_snapshot_ids_for_run(ops_db_path: str, run_id: str) -> list[dict]:
    """Return ``[{id, content_hash, url, domain, rank}]`` for a run.

    Small projection so a run manifest doesn't haul the snippet text.
    Returns an empty list on any DB error — keeps the manifest tolerant.
    """
    try:
        con = sqlite3.connect(
            f"file:{ops_db_path}?mode=ro", uri=True, timeout=2.0
        )
    except sqlite3.Error as exc:
        log.debug("web snapshot read skipped (%s): %s", type(exc).__name__, exc)
        return []
    try:
        try:
            rows = con.execute(
                "SELECT id, content_hash, url, domain, rank "
                "FROM web_snapshots WHERE run_id = ? ORDER BY rank ASC NULLS LAST",
                (run_id,),
            ).fetchall()
        except sqlite3.OperationalError:
            # Table not yet created in this deployment.
            return []
        return [
            {
                "id": r[0],
                "content_hash": r[1],
                "url": r[2],
                "domain": r[3],
                "rank": r[4],
            }
            for r in rows
        ]
    finally:
        con.close()
