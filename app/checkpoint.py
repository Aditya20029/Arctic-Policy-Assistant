"""
Checkpoint/resume for long-running scenario pipelines.

Saves intermediate state at each stage to SQLite so failed runs
can resume from the last successful stage instead of restarting.

Stages: parse → retrieve → evaluate → compose → analyze
"""

import json
import os
import sqlite3
import time
import logging
import threading

from app.config import CURATED_DB_PATH

logger = logging.getLogger(__name__)

_ckpt_lock = threading.Lock()

# Use a separate lightweight DB for checkpoints (not the curated DB)
CHECKPOINT_DB = os.path.join(os.path.dirname(CURATED_DB_PATH) or ".", "checkpoints.db")

# Ensure parent directory exists (handles case where CURATED_DB_PATH dir hasn't been created yet)
os.makedirs(os.path.dirname(CHECKPOINT_DB) or ".", exist_ok=True)

_TABLE_ENSURED = False


def _ensure_table(conn: sqlite3.Connection) -> None:
    """Create the checkpoints table if it doesn't exist (idempotent, guarded by flag)."""
    global _TABLE_ENSURED
    if _TABLE_ENSURED:
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS checkpoints (
            run_id TEXT PRIMARY KEY,
            stage TEXT NOT NULL,
            state_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
    """
    )
    conn.commit()
    _TABLE_ENSURED = True


def _get_conn() -> sqlite3.Connection:
    from app.db_pool import get_connection

    # Ensure the DB file exists before handing off to db_pool
    # (db_pool raises FileNotFoundError for missing DBs)
    if not os.path.exists(CHECKPOINT_DB):
        _bootstrap = sqlite3.connect(CHECKPOINT_DB)
        _bootstrap.execute("PRAGMA journal_mode=WAL")
        _bootstrap.close()
    conn = get_connection(CHECKPOINT_DB)
    _ensure_table(conn)
    return conn


def save_checkpoint(run_id: str, stage: str, state: dict):
    """Save pipeline state at a given stage."""
    now = time.time()
    state_json = json.dumps(state, default=str)
    with _ckpt_lock:
        conn = _get_conn()
        conn.execute(
            """
            INSERT INTO checkpoints (run_id, stage, state_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET stage=?, state_json=?, updated_at=?
        """,
            (run_id, stage, state_json, now, now, stage, state_json, now),
        )
        conn.commit()
    logger.debug(f"Checkpoint saved: run={run_id} stage={stage}")


def load_checkpoint(run_id: str) -> dict | None:
    """Load the latest checkpoint for a run. Returns None if not found."""
    with _ckpt_lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT stage, state_json, updated_at FROM checkpoints WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    if not row:
        return None
    try:
        state = json.loads(row[1])
    except (json.JSONDecodeError, TypeError) as e:
        logger.warning("checkpoint: corrupted state JSON for run=%s: %s", run_id, e)
        return None
    return {
        "run_id": run_id,
        "stage": row[0],
        "state": state,
        "updated_at": row[2],
    }


def delete_checkpoint(run_id: str):
    """Remove checkpoint after successful completion."""
    with _ckpt_lock:
        conn = _get_conn()
        conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (run_id,))
        conn.commit()


def list_resumable_runs(max_age_hours: float = 1.0) -> list[dict]:
    """List runs that can be resumed (not older than max_age_hours)."""
    cutoff = time.time() - (max_age_hours * 3600)
    with _ckpt_lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT run_id, stage, updated_at FROM checkpoints WHERE updated_at > ? ORDER BY updated_at DESC",
            (cutoff,),
        ).fetchall()
    return [{"run_id": r[0], "stage": r[1], "updated_at": r[2]} for r in rows]


def cleanup_old_checkpoints(max_age_hours: float = 0.5):
    """Remove checkpoints older than max_age_hours (default 30 min for crash recovery)."""
    cutoff = time.time() - (max_age_hours * 3600)
    with _ckpt_lock:
        conn = _get_conn()
        conn.execute("DELETE FROM checkpoints WHERE updated_at < ?", (cutoff,))
        conn.commit()
