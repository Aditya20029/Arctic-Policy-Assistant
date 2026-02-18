"""
Audit logging — records every request/response to the audit_log table.
"""
import sqlite3
import time
import logging
import os

from app.config import CURATED_DB_PATH
from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)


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
):
    """Log a completed run to the audit_log table. Non-blocking, never raises."""
    if not os.path.exists(CURATED_DB_PATH):
        return
    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH, timeout=3.0)
        con.execute(
            """INSERT INTO audit_log(endpoint, request_text, response_status, total_ms,
               llm_calls, cost_usd, evidence_chunks, assessments, violations,
               verifier_ok, escalated, created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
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
                time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            ),
        )
        con.commit()
    except Exception as e:
        log.warning("audit log failed: %s", e)
    finally:
        if con:
            con.close()
