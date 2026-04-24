"""
Audit logging — records every request/response to the audit_log table.
"""

import json
import time
import logging
import os
import sqlite3

from app.config import OPS_DB_PATH
from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)

_table_ensured = False


def _ensure_audit_table(con) -> None:
    """Create audit_log table if it doesn't exist (runtime migration for existing ops.db)."""
    global _table_ensured
    if _table_ensured:
        return
    try:
        con.execute("SELECT 1 FROM audit_log LIMIT 0")
    except Exception:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS audit_log(
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                pipeline_run_id TEXT,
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
                reasoning_trace_json TEXT,
                created_at    TEXT
            );
            """
        )
        log.info("Created missing audit_log table in ops.db")
    # Migration: add columns if missing (existing DBs).
    # ALTER TABLE under default (deferred) isolation requires an explicit
    # commit, otherwise the schema change is rolled back when the connection
    # is closed and the next process starts up missing the column.
    _columns_to_add = [
        "reasoning_trace_json TEXT",
        "pipeline_run_id TEXT",
    ]
    _any_added = False
    for col_def in _columns_to_add:
        try:
            con.execute(f"ALTER TABLE audit_log ADD COLUMN {col_def}")
            _any_added = True
        except sqlite3.OperationalError as exc:
            # "duplicate column name" is the expected failure on re-init.
            # Any other OperationalError (locked DB, disk full, etc.) is real.
            if "duplicate column" not in str(exc).lower():
                log.warning("audit: ALTER TABLE %s failed: %s", col_def, exc)
    if _any_added:
        try:
            con.commit()
        except Exception:
            log.warning("audit: failed to commit ALTER TABLE", exc_info=True)
            return  # Don't latch _table_ensured if persistence is uncertain
    _table_ensured = True


def build_metrics_json(diagnostics: dict | None) -> str | None:
    """Extract key operational metrics from retrieval diagnostics into a compact
    JSON string for the audit_log.metrics_json column.

    Returns None if diagnostics are empty or unavailable.
    """
    if not diagnostics:
        return None
    try:
        metrics = {}

        # BM25 / IDF metrics
        idf_info = diagnostics.get("idf_info", {})
        if idf_info:
            metrics["bm25"] = {
                "idf_enabled": diagnostics.get("idf_bm25_enabled", False),
                "tokens_in": idf_info.get("bm25_tokens_in", 0),
                "tokens_used": idf_info.get("bm25_tokens_used", 0),
                "must_terms": idf_info.get("idf_must_terms", []),
                "should_terms": idf_info.get("idf_should_terms", []),
                "fallback_used": idf_info.get("idf_fallback", False),
            }

        # Synonym expansion metrics
        exp_info = diagnostics.get("expansion_info", {})
        if exp_info:
            metrics["synonyms"] = {
                "applied": exp_info.get("synonyms_applied", False),
                "reason": exp_info.get("reason", ""),
                "anchor_hit_rate": exp_info.get("anchor_hit_rate", 0.0),
                "added_count": exp_info.get("synonyms_added_count", 0),
            }

        # Gate metrics
        gate_signals = diagnostics.get("gate_signals", {})
        if gate_signals:
            metrics["gate"] = {
                "pre_gate_fired": diagnostics.get("gate_reason", "ok") != "ok",
                "agreement": gate_signals.get("bm25_vec_jaccard", 0.0),
                "unique_sources_top5": gate_signals.get("top5_sources", 0),
                "top_rrf": gate_signals.get("top_rrf_score", 0.0),
                "failure_mode": (
                    diagnostics.get("gate_quality", {}).get("failure_mode")
                    if isinstance(diagnostics.get("gate_quality"), dict)
                    else None
                ),
            }

        # General retrieval metrics
        metrics["retrieval"] = {
            "mode": diagnostics.get("retrieval_mode", ""),
            "query_type": diagnostics.get("query_type", ""),
            "bm25_hits": diagnostics.get("curated_hits", 0),
            "vec_hits": diagnostics.get("curated_vec_hits", 0),
            "final_chunks": diagnostics.get("curated_final", 0),
            "sources": diagnostics.get("curated_sources", 0),
        }

        # Generation quality metrics (evidence-first + classic)
        gen_quality = diagnostics.get("generation_quality")
        if gen_quality:
            metrics["generation"] = gen_quality

        return json.dumps(metrics, separators=(",", ":")) if metrics else None
    except Exception as exc:
        log.debug("build_metrics_json failed: %s", exc)
        return None


def log_run(
    endpoint: str,
    request_text: str,
    response_status: str,
    total_ms: int,
    llm_calls: int = 0,
    cost_usd: float = 0.0,
    evidence_chunks: int = 0,
    assessments: int = 0,
    violations: int = 0,
    verifier_ok: bool = True,
    escalated: bool = False,
    metrics_json: str | None = None,
    reasoning_trace: list[dict] | None = None,
    pipeline_run_id: str | None = None,
):
    """Log a completed run to the audit_log table. Non-blocking, never raises.

    Audit-log loss is a compliance signal, not a routine warning — failures
    are reported at ERROR level. The connection's busy_timeout (set in
    db_pool) handles transient lock contention; persistent OperationalError
    means ops.db is unavailable and an operator should be paged.
    """
    if not os.path.exists(OPS_DB_PATH):
        return

    from app.db_pool import get_connection

    # Serialize reasoning trace (cap at 50KB to avoid bloating ops.db)
    reasoning_json: str | None = None
    if reasoning_trace:
        try:
            reasoning_json = json.dumps(reasoning_trace, default=str)
            if len(reasoning_json) > 50000:
                reasoning_json = reasoning_json[:50000] + '..."truncated"]'
        except (TypeError, ValueError) as exc:
            log.debug("audit log: reasoning_trace serialization failed: %s", exc)
            reasoning_json = None

    try:
        con = get_connection(OPS_DB_PATH)
        _ensure_audit_table(con)
        con.execute(
            """INSERT INTO audit_log(pipeline_run_id, endpoint, request_text, response_status,
               total_ms, llm_calls, cost_usd, evidence_chunks, assessments, violations,
               verifier_ok, escalated, metrics_json, reasoning_trace_json, created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pipeline_run_id,
                endpoint,
                safe_truncate(sanitize_text(request_text), 2000),
                response_status,
                total_ms,
                llm_calls,
                round(cost_usd, 6),
                evidence_chunks,
                assessments,
                violations,
                1 if verifier_ok else 0,
                1 if escalated else 0,
                metrics_json,
                reasoning_json,
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            ),
        )
        con.commit()
    except sqlite3.OperationalError as e:
        # Lock contention or DB unavailable. busy_timeout already absorbed
        # short waits, so this means ops.db is genuinely stuck.
        log.error(
            "audit log DROPPED — ops.db unavailable (endpoint=%s, status=%s): %s",
            endpoint,
            response_status,
            e,
        )
    except (sqlite3.Error, OSError) as e:
        log.error(
            "audit log DROPPED — ops.db error (endpoint=%s, status=%s): %s",
            endpoint,
            response_status,
            e,
        )
