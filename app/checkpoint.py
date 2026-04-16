"""
Checkpoint/resume for long-running scenario pipelines.

Saves intermediate state at each stage to SQLite so failed runs
can resume from the last successful stage instead of restarting.

Stages: retrieve → rerank → evaluate → compose → analyze → audit → finalize

Each checkpoint stores:
  - stage: last completed stage name
  - state_json: lightweight metadata (counts, config)
  - stage_data_json: typed output from the completed stage, sufficient to
    reconstruct pipeline state and skip re-execution on resume.
    For "evaluated", this includes the full assessments list + chunk IDs.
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

# Stage ordering for resume comparisons
_STAGE_ORDER = {
    "started": 0,
    "retrieved": 1,
    "evaluated": 2,
    "composed": 3,
    "analyzed": 4,
    "audited": 5,
    "finalized": 6,
}


def stage_gte(a: str, b: str) -> bool:
    """True if stage *a* is at or past stage *b* in the pipeline."""
    return _STAGE_ORDER.get(a, -1) >= _STAGE_ORDER.get(b, -1)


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
            stage_data_json TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
    """
    )
    # Migration: add stage_data_json if missing (existing DBs)
    try:
        conn.execute("SELECT stage_data_json FROM checkpoints LIMIT 0")
    except sqlite3.OperationalError:
        conn.execute("ALTER TABLE checkpoints ADD COLUMN stage_data_json TEXT")
        conn.commit()
        logger.info("checkpoint: added stage_data_json column")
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


def save_checkpoint(
    run_id: str,
    stage: str,
    state: dict,
    stage_data: dict | None = None,
):
    """Save pipeline state at a given stage.

    ``state`` is lightweight metadata (counts, config).
    ``stage_data`` is the full typed output of the completed stage,
    used by resume to skip re-execution.  May be large (100-500KB).
    """
    now = time.time()
    state_json = json.dumps(state, default=str)
    stage_data_json = json.dumps(stage_data, default=str) if stage_data else None
    with _ckpt_lock:
        conn = _get_conn()
        conn.execute(
            """
            INSERT INTO checkpoints
                (run_id, stage, state_json, stage_data_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                stage=?, state_json=?, stage_data_json=?, updated_at=?
        """,
            (
                run_id,
                stage,
                state_json,
                stage_data_json,
                now,
                now,
                stage,
                state_json,
                stage_data_json,
                now,
            ),
        )
        conn.commit()
    logger.debug(
        "Checkpoint saved: run=%s stage=%s data=%s", run_id, stage, bool(stage_data)
    )


def _validate_checkpoint_shape(stage: str, stage_data: dict | None) -> bool:
    """Return True only if stage_data has the structure the resume path expects.

    A partially-written checkpoint (stage marker recorded but assessments
    list missing/empty/wrong type) would otherwise cause the pipeline to
    skip the evaluate stage and render a report from no evidence. We'd
    rather re-run the stage than silently emit an empty report.
    """
    if stage_data is None:
        return True  # stage didn't need to persist typed data — allowed
    if not isinstance(stage_data, dict):
        return False
    if stage_gte(stage, "evaluated"):
        assessments = stage_data.get("assessments")
        if not isinstance(assessments, list) or not assessments:
            return False
        for a in assessments:
            if not isinstance(a, dict):
                return False
            # Every assessment MUST carry at least a verdict string; the
            # resume path dereferences a["verdict"] without a fallback.
            if not isinstance(a.get("verdict"), str):
                return False
    return True


def load_checkpoint(run_id: str) -> dict | None:
    """Load the latest checkpoint for a run.  Returns None if not found.

    Returns ``{"run_id", "stage", "state", "stage_data", "updated_at"}``.
    ``stage_data`` is the typed output dict if saved, else None.

    Returns None (no resume) if the stored JSON is corrupted OR if the
    checkpoint shape doesn't satisfy the resume-path invariants for the
    recorded stage.
    """
    with _ckpt_lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT stage, state_json, stage_data_json, updated_at FROM checkpoints WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    if not row:
        return None
    try:
        state = json.loads(row[1])
    except (json.JSONDecodeError, TypeError) as e:
        logger.warning("checkpoint: corrupted state JSON for run=%s: %s", run_id, e)
        return None
    stage_data = None
    if row[2]:
        try:
            stage_data = json.loads(row[2])
        except (json.JSONDecodeError, TypeError) as e:
            logger.warning("checkpoint: corrupted stage_data for run=%s: %s", run_id, e)
    stage = row[0]
    if not _validate_checkpoint_shape(stage, stage_data):
        logger.warning(
            "checkpoint: rejecting partial checkpoint for run=%s stage=%s (missing/empty typed data)",
            run_id,
            stage,
        )
        return None
    return {
        "run_id": run_id,
        "stage": stage,
        "state": state,
        "stage_data": stage_data,
        "updated_at": row[3],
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
