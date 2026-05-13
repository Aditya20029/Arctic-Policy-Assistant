"""Shared fixtures for integration tests.

Provides a temporary SQLite database (with production schema), an async
httpx test client wired to the FastAPI app, auth headers, and helpers
for rate-limiter resets.
"""

import os
import sqlite3
import tempfile
from unittest.mock import patch

# Let retrieval/pipeline fail loudly on programming bugs during tests
os.environ["TESTING"] = "1"
# Prevent ambient .env from re-enabling Langfuse/OTel during test imports.
# load_dotenv() runs in app.config.core, so we must pin these before any app import.
os.environ["LANGFUSE_ENABLED"] = "false"
os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ.pop("LANGFUSE_HOST", None)
os.environ.pop("LANGFUSE_BASE_URL", None)

import pytest
import pytest_asyncio
import httpx
from httpx import ASGITransport

# Skip macOS Finder / iCloud shadow copies of test files (e.g.
# ``test_foo 2.py``) — pytest's default ``python_files = test_*.py``
# glob would otherwise collect them as duplicate tests and inflate the
# count. Legitimate Python module names cannot contain a space, so these
# patterns only match the sync-noise artefacts.
collect_ignore_glob = ["* [0-9].py", "* copy*.py"]

# ---------------------------------------------------------------------------
# Production schema SQL — copied from scripts/init_db.py to keep tests in
# sync with the real DB structure.
# ---------------------------------------------------------------------------

_SCHEMA_SQL = """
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
    source_perspective TEXT DEFAULT 'unknown',
    publisher_country TEXT,
    publisher_entity TEXT,
    publisher_type TEXT,
    subject_countries TEXT,
    authorship_role TEXT,
    policy_expression_type TEXT,
    nation_position_strength TEXT,
    nation_position_confidence REAL,
    evidence_class TEXT,
    is_policy_attributable INTEGER DEFAULT 0,
    effective_date TEXT,
    supersedes_source_id TEXT,
    policy_state TEXT
);

CREATE TABLE IF NOT EXISTS parent_chunks(
    chunk_id            TEXT UNIQUE,
    source_id           TEXT,
    text                TEXT,
    location            TEXT,
    language            TEXT DEFAULT 'en',
    section_path        TEXT,
    heading             TEXT
);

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

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
    USING fts5(text);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vocab
    USING fts5vocab(chunks_fts, 'row');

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

CREATE TABLE IF NOT EXISTS chunk_embeddings(
    chunk_id    TEXT PRIMARY KEY,
    embedding   BLOB
);

CREATE TABLE IF NOT EXISTS objective_embeddings(
    objective_id TEXT PRIMARY KEY,
    embedding    BLOB
);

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

CREATE TABLE IF NOT EXISTS feedback(
    feedback_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint     TEXT,
    request_text TEXT,
    response_json TEXT,
    rating       INTEGER,
    comment      TEXT,
    created_at   TEXT
);

CREATE TABLE IF NOT EXISTS ingestion_meta(
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS relationships(
    rel_id            TEXT PRIMARY KEY,
    country_a         TEXT,
    country_b         TEXT,
    relationship_type TEXT,
    basis_text        TEXT,
    source_id         TEXT
);

CREATE TABLE IF NOT EXISTS analysis_history(
    run_id        TEXT PRIMARY KEY,
    endpoint      TEXT,
    scenario_text TEXT,
    scenario_summary TEXT,
    countries     TEXT,
    risk_level    TEXT,
    risk_score    REAL,
    violations    INTEGER DEFAULT 0,
    assessments   INTEGER DEFAULT 0,
    conflicts     INTEGER DEFAULT 0,
    total_ms      INTEGER,
    cost_usd      REAL DEFAULT 0,
    persona       TEXT DEFAULT 'commander',
    response_json TEXT,
    created_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_history_created ON analysis_history(created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_chunks_chunk_id ON chunks(chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunks_source_id ON chunks(source_id);
CREATE INDEX IF NOT EXISTS idx_chunks_parent ON chunks(parent_chunk_id);
CREATE INDEX IF NOT EXISTS idx_objectives_country ON objectives(country);
CREATE INDEX IF NOT EXISTS idx_sources_doc_type ON sources(doc_type);
CREATE INDEX IF NOT EXISTS idx_sources_instrument ON sources(instrument);
CREATE INDEX IF NOT EXISTS idx_sources_authority_tier ON sources(authority_tier);
CREATE INDEX IF NOT EXISTS idx_sources_perspective ON sources(source_perspective);

-- Treaty signatories (used by /admin/treaties)
CREATE TABLE IF NOT EXISTS treaty_signatories(
    instrument TEXT,
    country    TEXT,
    status     TEXT,
    date       TEXT,
    notes      TEXT
);
"""

_SEED_SQL = """
INSERT INTO sources(source_id, title, canonical_url, tier, country, authority_tier, doc_type, instrument, published_year, source_perspective)
VALUES
    ('src-001', 'UNCLOS Full Text', 'https://example.com/unclos', 'primary', 'International', 1, 'treaty', 'UNCLOS', 1982, 'official_primary'),
    ('src-002', 'Norway Arctic Strategy', 'https://example.com/nor-arctic', 'government', 'Norway', 2, 'policy', NULL, 2021, 'official_primary');

INSERT INTO chunks(source_id, chunk_id, text, location)
VALUES
    ('src-001', 'chk-001', 'Article 76 defines the continental shelf of a coastal State.', 'Part VI, Art 76'),
    ('src-001', 'chk-002', 'The exclusive economic zone shall not extend beyond 200 nautical miles.', 'Part V, Art 57'),
    ('src-002', 'chk-003', 'Norway will strengthen its presence in the High North through diplomatic and military means.', 'Ch 3');

INSERT INTO chunks_fts(rowid, text)
VALUES
    (1, 'Article 76 defines the continental shelf of a coastal State.'),
    (2, 'The exclusive economic zone shall not extend beyond 200 nautical miles.'),
    (3, 'Norway will strengthen its presence in the High North through diplomatic and military means.');

INSERT INTO objectives(objective_id, country, agency, objective_text, source_id, chunk_id)
VALUES
    ('obj-001', 'Norway', 'MFA', 'Maintain sovereignty in the High North', 'src-002', 'chk-003');

INSERT INTO ingestion_meta(key, value) VALUES ('last_ingest', '2024-01-15T10:00:00Z');

INSERT INTO treaty_signatories(instrument, country, status, date, notes)
VALUES
    ('UNCLOS', 'Norway', 'ratified', '1996-06-24', 'Full ratification'),
    ('UNCLOS', 'Russia', 'ratified', '1997-03-12', 'Full ratification');
"""

# Test API key
TEST_API_KEY = "test-key-for-integration"


@pytest.fixture(scope="session")
def tmp_curated_db():
    """Create a temporary SQLite DB with production schema and seed data.

    Yields the file path. Cleaned up after the test session.
    """
    fd, db_path = tempfile.mkstemp(suffix=".db", prefix="test_curated_")
    os.close(fd)

    con = sqlite3.connect(db_path)
    con.executescript(_SCHEMA_SQL)
    con.executescript(_SEED_SQL)
    con.commit()
    con.close()

    yield db_path

    os.unlink(db_path)


@pytest.fixture(scope="session")
def tmp_ops_db():
    """Create a temporary ops.db for history/annotations/audit/webhooks.

    Yields the file path. Cleaned up after the test session.
    """
    fd, db_path = tempfile.mkstemp(suffix=".db", prefix="test_ops_")
    os.close(fd)

    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode=WAL")
    con.commit()
    con.close()

    yield db_path

    os.unlink(db_path)


@pytest.fixture(autouse=True)
def _patch_config(tmp_curated_db, tmp_ops_db):
    """Patch critical config values for all tests."""
    with patch.dict(os.environ, {}, clear=False):
        import app.config

        with (
            patch.object(app.config, "CURATED_DB_PATH", tmp_curated_db),
            patch.object(app.config, "OPS_DB_PATH", tmp_ops_db),
            patch.object(app.config, "API_KEY", TEST_API_KEY),
            patch.object(app.config, "RATE_LIMIT_PER_MINUTE", 200),
        ):
            # Also patch the module-level imports in main.py and middleware.py
            import app.main as main_mod
            import app.middleware as mw_mod

            orig_db = main_mod.CURATED_DB_PATH
            orig_ops = main_mod.OPS_DB_PATH
            orig_key = mw_mod.API_KEY
            orig_rate = mw_mod.RATE_LIMIT_PER_MINUTE
            main_mod.CURATED_DB_PATH = tmp_curated_db
            main_mod.OPS_DB_PATH = tmp_ops_db
            mw_mod.API_KEY = TEST_API_KEY
            mw_mod.RATE_LIMIT_PER_MINUTE = 200
            # Patch ops modules
            import app.history
            import app.annotations
            import app.audit
            import app.webhooks

            app.history.OPS_DB_PATH = tmp_ops_db
            app.annotations.OPS_DB_PATH = tmp_ops_db
            app.audit.OPS_DB_PATH = tmp_ops_db
            app.webhooks.OPS_DB_PATH = tmp_ops_db
            try:
                yield
            finally:
                main_mod.CURATED_DB_PATH = orig_db
                main_mod.OPS_DB_PATH = orig_ops
                mw_mod.API_KEY = orig_key
                mw_mod.RATE_LIMIT_PER_MINUTE = orig_rate


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Clear rate-limit state before each test.

    Two layers:
      * legacy in-memory dict that some tests still read directly,
      * the new ``app.rate_limit.get_rate_limiter()`` singleton.
    """
    import app.main as main_mod
    from app.rate_limit import reset_rate_limiter

    main_mod._rate_counters.clear()
    reset_rate_limiter()
    yield
    main_mod._rate_counters.clear()
    reset_rate_limiter()


@pytest.fixture(autouse=True)
def _reset_webhook_table_flag():
    """Reset the webhooks module _TABLE_ENSURED flag so table creation is re-checked."""
    import app.webhooks as wh_mod

    wh_mod._TABLE_ENSURED = False
    yield
    wh_mod._TABLE_ENSURED = False


@pytest_asyncio.fixture
async def client():
    """Async httpx test client wired to the FastAPI app."""
    from app.main import app

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as c:
        yield c


@pytest.fixture
def auth_headers():
    """Return headers dict with valid API key."""
    return {"x-api-key": TEST_API_KEY}
