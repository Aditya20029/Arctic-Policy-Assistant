-- Arctic Policy Engine — Database Schema Reference
-- The production system uses SQLite (auto-created by Python code).
-- This file documents the schema for reference / future PostgreSQL migration.

-- Audit Events (Layer 12)
CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT,
    timestamp TEXT NOT NULL,
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    details_json TEXT,
    status TEXT DEFAULT 'success'
);
CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_events(run_id);
CREATE INDEX IF NOT EXISTS idx_audit_category ON audit_events(category);

-- Analytics Warehouse (Layer 13)
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    scenario TEXT,
    timestamp TEXT,
    risk_level TEXT,
    risk_score REAL,
    countries_json TEXT,
    total_violations INTEGER DEFAULT 0,
    total_supports INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS violations (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES runs(run_id),
    country TEXT,
    department TEXT,
    violation_type TEXT,
    confidence REAL,
    statement_id TEXT
);

CREATE TABLE IF NOT EXISTS conflicts (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES runs(run_id),
    country_a TEXT,
    country_b TEXT,
    conflict_type TEXT,
    severity TEXT
);

CREATE TABLE IF NOT EXISTS precedents (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES runs(run_id),
    precedent_title TEXT,
    relevance_score REAL,
    outcome TEXT
);

CREATE TABLE IF NOT EXISTS costs (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES runs(run_id),
    stage TEXT,
    model TEXT,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0.0
);

-- Policy Metadata Store (Layer 4-5)
CREATE TABLE IF NOT EXISTS statements (
    statement_id TEXT PRIMARY KEY,
    doc_id TEXT,
    chunk_id TEXT,
    subject TEXT,
    modality TEXT,
    action TEXT,
    conditions TEXT,
    exceptions TEXT,
    jurisdiction_scope TEXT,
    evidence_quote TEXT,
    confidence_score REAL,
    country TEXT,
    department TEXT,
    data_json TEXT
);
