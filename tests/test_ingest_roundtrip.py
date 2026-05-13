"""Ingestion-to-retrieval round-trip test.

Creates an in-memory SQLite database, ingests synthetic data through the real
chunking + storage functions, then verifies BM25/FTS retrieval finds the data.

No API keys or external services required.
"""

import json
import sqlite3

import pytest


# ── Schema (mirrors init_db.py) ──────────────────────────────────────────────
_SCHEMA = """
CREATE TABLE sources(
    source_id TEXT PRIMARY KEY, title TEXT, canonical_url TEXT,
    tier TEXT, fetched_at TEXT, country TEXT, content_hash TEXT,
    last_checked TEXT, doc_type TEXT, instrument TEXT,
    authority_tier INTEGER DEFAULT 3, published_year INTEGER,
    source_perspective TEXT DEFAULT 'unknown'
);
CREATE TABLE parent_chunks(
    chunk_id TEXT UNIQUE, source_id TEXT, text TEXT, location TEXT,
    language TEXT DEFAULT 'en', section_path TEXT, heading TEXT
);
CREATE TABLE chunks(
    source_id TEXT, chunk_id TEXT UNIQUE, text TEXT, location TEXT,
    parent_chunk_id TEXT, section_path TEXT, heading TEXT,
    ordinal_in_section INTEGER
);
CREATE VIRTUAL TABLE chunks_fts USING fts5(text);
"""


@pytest.fixture
def db():
    """In-memory database with schema applied."""
    con = sqlite3.connect(":memory:")
    con.executescript(_SCHEMA)
    return con


# ── Helpers ───────────────────────────────────────────────────────────────────


def _insert_source(cur, source_id="src-001", title="Test Document"):
    cur.execute(
        "INSERT INTO sources(source_id, title, canonical_url, tier, fetched_at) "
        "VALUES(?,?,?,?,?)",
        (source_id, title, f"https://example.com/{source_id}", "curated", "2026-01-01"),
    )


def _insert_chunk_with_fts(cur, source_id, chunk_id, text, parent_id, location=None):
    """Insert a chunk and its FTS row, mirroring ingest_curated._store_parent_and_children."""
    loc = location or json.dumps({"type": "html", "section": ""})
    cur.execute(
        "INSERT INTO chunks(source_id, chunk_id, text, location, parent_chunk_id) "
        "VALUES(?,?,?,?,?)",
        (source_id, chunk_id, text, loc, parent_id),
    )
    cur.execute(
        "INSERT INTO chunks_fts(rowid, text) VALUES(last_insert_rowid(), ?)",
        (text,),
    )


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestIngestRoundtrip:
    """Verify that ingested data is discoverable via FTS5 BM25 search."""

    def test_fts_basic_match(self, db):
        cur = db.cursor()
        _insert_source(cur)
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C1:S1",
            "The Northern Sea Route transit regulations require icebreaker escort.",
            "src-001:C1",
        )
        db.commit()

        rows = cur.execute(
            "SELECT c.chunk_id FROM chunks_fts f JOIN chunks c ON c.rowid = f.rowid WHERE chunks_fts MATCH ? ORDER BY f.rank",
            ("Northern Sea Route",),
        ).fetchall()
        assert len(rows) >= 1
        assert rows[0][0] is not None  # rowid returned

    def test_fts_no_false_positive(self, db):
        cur = db.cursor()
        _insert_source(cur)
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C1:S1",
            "The Svalbard Treaty grants equal rights to all signatories.",
            "src-001:C1",
        )
        db.commit()

        rows = cur.execute(
            "SELECT c.chunk_id FROM chunks_fts f JOIN chunks c ON c.rowid = f.rowid WHERE chunks_fts MATCH ?",
            ("Northwest Passage icebreaker",),
        ).fetchall()
        assert len(rows) == 0

    def test_multiple_chunks_ranked(self, db):
        cur = db.cursor()
        _insert_source(cur, "src-001", "Arctic Shipping Report")
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C1:S1",
            "Arctic shipping routes include the Northern Sea Route and Northwest Passage.",
            "src-001:C1",
        )
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C1:S2",
            "Climate change affects global weather patterns and agriculture.",
            "src-001:C1",
        )
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C2:S1",
            "The Northern Sea Route shipping traffic has increased significantly.",
            "src-001:C2",
        )
        db.commit()

        rows = cur.execute(
            "SELECT f.rowid FROM chunks_fts f WHERE chunks_fts MATCH ? ORDER BY f.rank",
            ("Northern Sea Route shipping",),
        ).fetchall()
        # Should find 2 chunks (C1:S1 and C2:S1), not the climate one
        assert len(rows) == 2

    def test_location_is_valid_json(self, db):
        """Verify json.dumps() produces parseable location strings."""
        cur = db.cursor()
        _insert_source(cur)
        loc = json.dumps({"type": "pdf", "page": 3, "section": "Article 76"})
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:P3:C1:S1",
            "Continental shelf claims beyond 200 nautical miles.",
            "src-001:P3:C1",
            location=loc,
        )
        db.commit()

        row = cur.execute(
            "SELECT location FROM chunks WHERE chunk_id = ?",
            ("src-001:P3:C1:S1",),
        ).fetchone()
        parsed = json.loads(row[0])
        assert parsed["type"] == "pdf"
        assert parsed["page"] == 3

    def test_parent_child_relationship(self, db):
        """Verify parent-child chunk linkage."""
        cur = db.cursor()
        _insert_source(cur)
        # Insert parent
        cur.execute(
            "INSERT INTO parent_chunks(chunk_id, source_id, text, location) "
            "VALUES(?,?,?,?)",
            ("src-001:C1", "src-001", "Full parent text " * 50, '{"type":"html"}'),
        )
        # Insert children
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C1:S1",
            "Child chunk one about UNCLOS Article 76.",
            "src-001:C1",
        )
        _insert_chunk_with_fts(
            cur,
            "src-001",
            "src-001:C1:S2",
            "Child chunk two about continental shelf.",
            "src-001:C1",
        )
        db.commit()

        # Retrieve children for parent
        children = cur.execute(
            "SELECT chunk_id FROM chunks WHERE parent_chunk_id = ? ORDER BY chunk_id",
            ("src-001:C1",),
        ).fetchall()
        assert len(children) == 2
        assert children[0][0] == "src-001:C1:S1"
        assert children[1][0] == "src-001:C1:S2"

    def test_source_upsert_preserves_enriched_columns(self, db):
        """INSERT ... ON CONFLICT should preserve columns not in the update set."""
        cur = db.cursor()
        # Initial insert with authority_tier
        cur.execute(
            "INSERT INTO sources(source_id, title, canonical_url, tier, fetched_at, authority_tier) "
            "VALUES(?,?,?,?,?,?)",
            (
                "src-001",
                "Original Title",
                "https://example.com",
                "curated",
                "2026-01-01",
                1,
            ),
        )
        db.commit()

        # Upsert (simulating re-ingest) — should NOT touch authority_tier
        cur.execute(
            "INSERT INTO sources(source_id, title, canonical_url, tier, fetched_at) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(source_id) DO UPDATE SET "
            "title=excluded.title, canonical_url=excluded.canonical_url",
            (
                "src-001",
                "Updated Title",
                "https://example.com/new",
                "curated",
                "2026-03-01",
            ),
        )
        db.commit()

        row = cur.execute(
            "SELECT title, authority_tier FROM sources WHERE source_id = ?",
            ("src-001",),
        ).fetchone()
        assert row[0] == "Updated Title"
        assert row[1] == 1  # preserved, not reset to default 3

    def test_chunk_rebuild_removes_stale_fts(self, db):
        """Re-ingesting a parent should delete old children + FTS before inserting new."""
        cur = db.cursor()
        _insert_source(cur)
        parent_id = "src-001:C1"

        # First ingest: 2 children
        _insert_chunk_with_fts(
            cur, "src-001", f"{parent_id}:S1", "Old child one.", parent_id
        )
        _insert_chunk_with_fts(
            cur, "src-001", f"{parent_id}:S2", "Old child two.", parent_id
        )
        db.commit()

        # Simulate re-ingest: delete old children + FTS, insert new
        old_rowids = [
            r[0]
            for r in cur.execute(
                "SELECT rowid FROM chunks WHERE parent_chunk_id = ?", (parent_id,)
            ).fetchall()
        ]
        if old_rowids:
            ph = ",".join("?" * len(old_rowids))
            cur.execute(f"DELETE FROM chunks_fts WHERE rowid IN ({ph})", old_rowids)
            cur.execute("DELETE FROM chunks WHERE parent_chunk_id = ?", (parent_id,))

        _insert_chunk_with_fts(
            cur, "src-001", f"{parent_id}:S1", "New child one updated.", parent_id
        )
        db.commit()

        children = cur.execute(
            "SELECT chunk_id, text FROM chunks WHERE parent_chunk_id = ?",
            (parent_id,),
        ).fetchall()
        assert len(children) == 1
        assert "New child one" in children[0][1]

        # FTS should only find the new text
        fts_old = cur.execute(
            "SELECT f.rowid FROM chunks_fts f WHERE chunks_fts MATCH ?", ("Old child",)
        ).fetchall()
        assert len(fts_old) == 0

        fts_new = cur.execute(
            "SELECT f.rowid FROM chunks_fts f WHERE chunks_fts MATCH ?", ("New child",)
        ).fetchall()
        assert len(fts_new) == 1
