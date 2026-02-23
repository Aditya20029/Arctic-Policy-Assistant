import os
import sys
import sqlite3

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH

os.makedirs(os.path.dirname(CURATED_DB_PATH) or ".", exist_ok=True)
con = sqlite3.connect(CURATED_DB_PATH)
cur = con.cursor()

cur.executescript("""
CREATE TABLE IF NOT EXISTS sources(
    source_id   TEXT PRIMARY KEY,
    title       TEXT,
    canonical_url TEXT,
    tier        TEXT,
    fetched_at  TEXT,
    country     TEXT,
    content_hash TEXT,
    last_checked TEXT,
    doc_type    TEXT,
    instrument  TEXT,
    authority_tier INTEGER DEFAULT 3,
    published_year INTEGER
);

-- Parent chunks: larger context windows (2048 chars) for LLM reasoning
CREATE TABLE IF NOT EXISTS parent_chunks(
    chunk_id            TEXT UNIQUE,
    source_id           TEXT,
    text                TEXT,
    location            TEXT,
    language            TEXT DEFAULT 'en',
    section_path        TEXT,
    heading             TEXT
);

-- Child chunks: small retrieval units (512 chars) for precise BM25/vector search
CREATE TABLE IF NOT EXISTS chunks(
    source_id           TEXT,
    chunk_id            TEXT UNIQUE,
    text                TEXT,
    location            TEXT,
    parent_chunk_id     TEXT,
    section_path        TEXT,
    heading             TEXT,
    ordinal_in_section  INTEGER
);

-- Standalone FTS5: stores enriched text (heading | section_path: body) for richer BM25
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
    USING fts5(text);

-- Objective Registry
CREATE TABLE IF NOT EXISTS objectives(
    objective_id  TEXT PRIMARY KEY,
    country       TEXT,
    agency        TEXT,
    objective_text TEXT,
    source_id     TEXT,
    chunk_id      TEXT,
    location      TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS objectives_fts
    USING fts5(objective_text, content='objectives', content_rowid='rowid');

-- Chunk Embeddings (for hybrid retrieval)
CREATE TABLE IF NOT EXISTS chunk_embeddings(
    chunk_id    TEXT PRIMARY KEY,
    embedding   BLOB
);

-- Objective Embeddings (for semantic objective retrieval)
CREATE TABLE IF NOT EXISTS objective_embeddings(
    objective_id TEXT PRIMARY KEY,
    embedding    BLOB
);

-- Run Audit Log
CREATE TABLE IF NOT EXISTS audit_log(
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint      TEXT,
    request_text  TEXT,
    response_status TEXT,
    total_ms      INTEGER,
    llm_calls     INTEGER,
    cost_usd      REAL,
    evidence_chunks INTEGER,
    assessments   INTEGER,
    violations    INTEGER,
    verifier_ok   INTEGER,
    escalated     INTEGER DEFAULT 0,
    created_at    TEXT
);

-- User Feedback
CREATE TABLE IF NOT EXISTS feedback(
    feedback_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint     TEXT,
    request_text TEXT,
    response_json TEXT,
    rating       INTEGER,
    comment      TEXT,
    created_at   TEXT
);

-- Ingestion Metadata (for freshness tracking)
CREATE TABLE IF NOT EXISTS ingestion_meta(
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Relationship Registry
CREATE TABLE IF NOT EXISTS relationships(
    rel_id            TEXT PRIMARY KEY,
    country_a         TEXT,
    country_b         TEXT,
    relationship_type TEXT,
    basis_text        TEXT,
    source_id         TEXT
);

-- Performance indexes
CREATE UNIQUE INDEX IF NOT EXISTS idx_chunks_chunk_id ON chunks(chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunks_source_id ON chunks(source_id);
CREATE INDEX IF NOT EXISTS idx_chunks_parent ON chunks(parent_chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunks_section ON chunks(section_path);
CREATE INDEX IF NOT EXISTS idx_parent_chunks_source ON parent_chunks(source_id);
CREATE INDEX IF NOT EXISTS idx_parent_chunks_section ON parent_chunks(section_path);
CREATE INDEX IF NOT EXISTS idx_objectives_country ON objectives(country);
CREATE INDEX IF NOT EXISTS idx_objectives_country_agency ON objectives(country, agency);
CREATE INDEX IF NOT EXISTS idx_sources_doc_type ON sources(doc_type);
CREATE INDEX IF NOT EXISTS idx_sources_instrument ON sources(instrument);
CREATE INDEX IF NOT EXISTS idx_sources_authority_tier ON sources(authority_tier);
""")

# ── Migrations for existing databases ──
# Add doc_type and instrument columns if they don't exist (safe for re-runs)
for col in ("doc_type", "instrument"):
    try:
        cur.execute(f"ALTER TABLE sources ADD COLUMN {col} TEXT")
    except sqlite3.OperationalError:
        pass  # Column already exists

# Add authority_tier and published_year columns (safe for re-runs)
for col, col_type, default in [
    ("authority_tier", "INTEGER", "3"),
    ("published_year", "INTEGER", None),
]:
    try:
        default_clause = f" DEFAULT {default}" if default else ""
        cur.execute(f"ALTER TABLE sources ADD COLUMN {col} {col_type}{default_clause}")
    except sqlite3.OperationalError:
        pass  # Column already exists

con.commit()
con.close()
print(f"Initialized {CURATED_DB_PATH}")
