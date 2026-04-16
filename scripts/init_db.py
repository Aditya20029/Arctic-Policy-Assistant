import os
import sys
import sqlite3

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH

os.makedirs(os.path.dirname(CURATED_DB_PATH) or ".", exist_ok=True)
con = sqlite3.connect(CURATED_DB_PATH)
cur = con.cursor()

cur.executescript(
    """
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
    published_year INTEGER,
    source_perspective TEXT DEFAULT 'unknown'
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

-- FTS5 vocabulary table for IDF computation (document frequency per token)
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vocab
    USING fts5vocab(chunks_fts, 'row');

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
    metrics_json  TEXT,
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
-- Prevent duplicate objective rows for the same (country, text). The
-- extractor also dedupes in-process, but a uniqueness index is the
-- authoritative guard against extractor bugs reintroducing duplicates.
CREATE UNIQUE INDEX IF NOT EXISTS idx_objectives_country_text
    ON objectives(country, objective_text);
CREATE INDEX IF NOT EXISTS idx_sources_doc_type ON sources(doc_type);
CREATE INDEX IF NOT EXISTS idx_sources_instrument ON sources(instrument);
CREATE INDEX IF NOT EXISTS idx_sources_authority_tier ON sources(authority_tier);
CREATE INDEX IF NOT EXISTS idx_sources_perspective ON sources(source_perspective);
"""
)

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
    ("source_perspective", "TEXT", "'unknown'"),
]:
    try:
        default_clause = f" DEFAULT {default}" if default else ""
        cur.execute(f"ALTER TABLE sources ADD COLUMN {col} {col_type}{default_clause}")
    except sqlite3.OperationalError:
        pass  # Column already exists

# Add metrics_json column to audit_log (safe for re-runs)
try:
    cur.execute("ALTER TABLE audit_log ADD COLUMN metrics_json TEXT")
except sqlite3.OperationalError:
    pass

# Add etag and last_modified columns to sources for conditional GET (safe for re-runs)
for col in ("etag", "last_modified_header", "discovered_via", "feed_url"):
    try:
        cur.execute(f"ALTER TABLE sources ADD COLUMN {col} TEXT")
    except sqlite3.OperationalError:
        pass

# ── Phase 1.1: Source authorship vs subject disambiguation columns ──
for col, col_type, default in [
    ("publisher_country", "TEXT", None),
    ("publisher_entity", "TEXT", None),
    ("publisher_type", "TEXT", "'unknown'"),
    ("subject_countries", "TEXT", None),
    ("authorship_role", "TEXT", "'unknown'"),
    ("policy_expression_type", "TEXT", "'unknown'"),
    ("nation_position_strength", "TEXT", "'unknown'"),
    ("nation_position_confidence", "REAL", None),
    # Phase 1.2: Evidence classification
    ("evidence_class", "TEXT", "'secondary'"),
    ("is_policy_attributable", "INTEGER", "0"),
    # Phase 1.6: Policy timeline tracking
    ("effective_date", "TEXT", None),
    ("supersedes_source_id", "TEXT", None),
    ("policy_state", "TEXT", "'unclear'"),
]:
    try:
        default_clause = f" DEFAULT {default}" if default else ""
        cur.execute(f"ALTER TABLE sources ADD COLUMN {col} {col_type}{default_clause}")
    except sqlite3.OperationalError:
        pass  # Column already exists

# Indexes for new columns
for idx_sql in [
    "CREATE INDEX IF NOT EXISTS idx_sources_publisher_country ON sources(publisher_country)",
    "CREATE INDEX IF NOT EXISTS idx_sources_publisher_type ON sources(publisher_type)",
    "CREATE INDEX IF NOT EXISTS idx_sources_evidence_class ON sources(evidence_class)",
    "CREATE INDEX IF NOT EXISTS idx_sources_policy_state ON sources(policy_state)",
]:
    try:
        cur.execute(idx_sql)
    except Exception as e:
        print(f"  ⚠ Index creation skipped (may already exist): {e}")

con.commit()
con.close()
print(f"Initialized {CURATED_DB_PATH}")

# ── ops.db: operational data (jobs, cache, audit trail) ──
from app.config import OPS_DB_PATH

os.makedirs(os.path.dirname(OPS_DB_PATH) or ".", exist_ok=True)
ops_con = sqlite3.connect(OPS_DB_PATH)
ops_cur = ops_con.cursor()

ops_cur.executescript(
    """
-- Job orchestration
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'pending',
    request_hash TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    current_stage TEXT,
    progress_pct INTEGER NOT NULL DEFAULT 0,
    stages_json TEXT,
    stage_results_json TEXT,
    kwargs_json TEXT,
    result_json TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    completed_at REAL,
    updated_at REAL NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_request_hash ON jobs(request_hash);

-- Job lifecycle audit trail
CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events(job_id);

-- Persistent response cache
CREATE TABLE IF NOT EXISTS response_cache (
    cache_key TEXT PRIMARY KEY,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_accessed_at REAL NOT NULL,
    size_bytes INTEGER
);

-- Run Audit Log (operational — belongs in ops.db, not curated.db)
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
    metrics_json  TEXT,
    created_at    TEXT
);

-- User Feedback (operational — belongs in ops.db)
CREATE TABLE IF NOT EXISTS feedback(
    feedback_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint     TEXT,
    request_text TEXT,
    response_json TEXT,
    rating       INTEGER,
    comment      TEXT,
    created_at   TEXT
);

-- Source version tracking (change detection)
CREATE TABLE IF NOT EXISTS source_versions (
    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    chunk_count INTEGER,
    diff_summary TEXT
);
CREATE INDEX IF NOT EXISTS idx_sv_source ON source_versions(source_id);
"""
)

ops_con.commit()
ops_con.close()
print(f"Initialized {OPS_DB_PATH}")
