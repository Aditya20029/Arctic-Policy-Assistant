"""
Server-side analysis history persistence.

Stores completed scenario analysis results in SQLite so users can retrieve
past analyses across browsers/devices. Auto-creates the table if missing.
"""

import json
import logging
import os
import sqlite3
import time

from app.config import OPS_DB_PATH
from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)

_MAX_HISTORY = 200  # Max entries kept (oldest pruned on insert)


def _ensure_table(con):
    """Create analysis_history table if it doesn't exist (migration-safe)."""
    con.execute(
        """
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
        )
    """
    )
    try:
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_history_created ON analysis_history(created_at)"
        )
    except sqlite3.Error as e:
        log.debug("Failed to create history index (non-fatal): %s", e)


def save_analysis(
    run_id: str,
    endpoint: str,
    scenario_text: str,
    response: dict,
    persona: str = "commander",
):
    """Persist a completed analysis result. Non-blocking, never raises."""
    if not os.path.exists(OPS_DB_PATH):
        return
    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        _ensure_table(con)

        diag = response.get("diagnostics", {})
        risk = response.get("risk", {})

        countries_json = json.dumps(diag.get("countries", []))
        # Store full response (without evidence chunks to save space)
        response_slim = {
            k: v
            for k, v in response.items()
            if k not in ("evidence_chunks", "evidence_sources")
        }
        response_json = json.dumps(response_slim, default=str)

        # Use a single transaction for insert + prune to avoid race conditions
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute(
                """INSERT OR REPLACE INTO analysis_history(
                    run_id, endpoint, scenario_text, scenario_summary, countries,
                    risk_level, risk_score, violations, assessments, conflicts,
                    total_ms, cost_usd, persona, response_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    endpoint,
                    safe_truncate(sanitize_text(scenario_text), 3000),
                    safe_truncate(response.get("scenario_summary", ""), 500),
                    countries_json,
                    risk.get("overall", "unknown"),
                    risk.get("overall_score", 0),
                    diag.get("violations_count", 0),
                    diag.get("assessments_total", 0),
                    diag.get("conflicts_count", 0),
                    diag.get("total_ms", 0),
                    diag.get("cost", {}).get("total_cost_usd", 0)
                    if isinstance(diag.get("cost"), dict)
                    else 0,
                    persona,
                    response_json,
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                ),
            )

            # Prune oldest entries if over limit (same transaction)
            _count_row = con.execute("SELECT COUNT(*) FROM analysis_history").fetchone()
            count = _count_row[0] if _count_row else 0
            if count > _MAX_HISTORY:
                con.execute(
                    "DELETE FROM analysis_history WHERE run_id IN "
                    "(SELECT run_id FROM analysis_history ORDER BY created_at ASC LIMIT ?)",
                    (count - _MAX_HISTORY,),
                )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

        log.info("history: saved run_id=%s endpoint=%s", run_id, endpoint)
    except (sqlite3.Error, json.JSONDecodeError, KeyError, TypeError) as e:
        log.exception("history: save failed")


def list_analyses(limit: int = 50, offset: int = 0) -> list[dict]:
    """Return recent analyses (metadata only, no full response)."""
    if not os.path.exists(OPS_DB_PATH):
        return []
    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        _ensure_table(con)

        rows = con.execute(
            """SELECT run_id, endpoint, scenario_summary, countries,
                      risk_level, risk_score, violations, assessments, conflicts,
                      total_ms, cost_usd, persona, created_at
               FROM analysis_history
               ORDER BY created_at DESC
               LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()

        return [
            {
                "run_id": r["run_id"],
                "endpoint": r["endpoint"],
                "scenario_summary": r["scenario_summary"],
                "countries": json.loads(r["countries"]) if r["countries"] else [],
                "risk_level": r["risk_level"],
                "risk_score": r["risk_score"],
                "violations": r["violations"],
                "assessments": r["assessments"],
                "conflicts": r["conflicts"],
                "total_ms": r["total_ms"],
                "cost_usd": r["cost_usd"],
                "persona": r["persona"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    except (sqlite3.Error, json.JSONDecodeError) as e:
        log.exception("history: list failed")
        return []


def get_analysis(run_id: str) -> dict | None:
    """Return full analysis result for a given run_id."""
    if not os.path.exists(OPS_DB_PATH):
        return None
    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        _ensure_table(con)

        row = con.execute(
            "SELECT response_json, created_at FROM analysis_history WHERE run_id = ?",
            (run_id,),
        ).fetchone()

        if not row:
            return None

        result = json.loads(row["response_json"])
        result["_history"] = {"run_id": run_id, "created_at": row["created_at"]}
        return result
    except (sqlite3.Error, json.JSONDecodeError) as e:
        log.exception("history: get failed for %s", run_id)
        return None


def delete_analysis(run_id: str) -> bool:
    """Delete a single history entry. Returns True if deleted."""
    if not os.path.exists(OPS_DB_PATH):
        return False
    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        _ensure_table(con)
        cur = con.execute("DELETE FROM analysis_history WHERE run_id = ?", (run_id,))
        con.commit()
        return cur.rowcount > 0
    except sqlite3.Error as e:
        log.exception("history: delete failed for %s", run_id)
        return False


def clear_all() -> int:
    """Clear all history entries. Returns count deleted."""
    if not os.path.exists(OPS_DB_PATH):
        return 0
    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        _ensure_table(con)
        cur = con.execute("DELETE FROM analysis_history")
        con.commit()
        return cur.rowcount
    except sqlite3.Error as e:
        log.exception("history: clear failed")
        return 0
