"""
Collaborative Annotation System.

Allows analysts to add notes, tags, and corrections to assessments,
findings, and sources. Persisted in SQLite for team collaboration.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import OPS_DB_PATH

log = logging.getLogger(__name__)

_TABLE_ENSURED = False
_table_lock = threading.Lock()


def _ensure_table(con: sqlite3.Connection) -> None:
    global _TABLE_ENSURED
    if _TABLE_ENSURED:
        return
    with _table_lock:
        if _TABLE_ENSURED:
            return  # double-check after acquiring lock
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS annotations(
                annotation_id TEXT PRIMARY KEY,
                target_type   TEXT NOT NULL,
                target_id     TEXT NOT NULL,
                run_id        TEXT,
                author        TEXT DEFAULT 'analyst',
                text          TEXT NOT NULL,
                tags          TEXT DEFAULT '[]',
                severity      TEXT DEFAULT 'info',
                resolved      INTEGER DEFAULT 0,
                created_at    TEXT NOT NULL,
                updated_at    TEXT
            )
        """
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_target ON annotations(target_type, target_id)"
        )
        con.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_run ON annotations(run_id)"
        )
        con.commit()
        _TABLE_ENSURED = True


def _get_con() -> sqlite3.Connection:
    from app.db_pool import get_connection

    con = get_connection(OPS_DB_PATH)
    _ensure_table(con)
    return con


# Valid target types for annotations
VALID_TARGET_TYPES = frozenset(
    {
        "assessment",  # Annotate a specific assessment verdict
        "finding",  # Annotate a key finding
        "source",  # Annotate a source document
        "conflict",  # Annotate a detected conflict
        "run",  # General note on an analysis run
        "recommendation",  # Annotate a recommended action
    }
)

VALID_SEVERITIES = frozenset({"info", "warning", "correction", "dispute"})


def create_annotation(
    target_type: str,
    target_id: str,
    text: str,
    run_id: str | None = None,
    author: str = "analyst",
    tags: list[str] | None = None,
    severity: str = "info",
) -> dict:
    """Create a new annotation."""
    if target_type not in VALID_TARGET_TYPES:
        raise ValueError(
            f"Invalid target_type. Must be one of: {', '.join(sorted(VALID_TARGET_TYPES))}"
        )
    if severity not in VALID_SEVERITIES:
        severity = "info"
    if not text.strip():
        raise ValueError("Annotation text cannot be empty")

    annotation_id = uuid.uuid4().hex[:12]
    now = datetime.now(timezone.utc).isoformat()[:19]

    con = _get_con()
    con.execute(
        """INSERT INTO annotations(annotation_id, target_type, target_id, run_id, author, text, tags, severity, created_at)
           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            annotation_id,
            target_type,
            target_id,
            run_id,
            author,
            text.strip(),
            json.dumps(tags or []),
            severity,
            now,
        ),
    )
    con.commit()

    log.info(
        "annotation: created %s on %s:%s by %s",
        annotation_id,
        target_type,
        target_id,
        author,
    )
    return {
        "id": annotation_id,
        "annotation_id": annotation_id,
        "target_type": target_type,
        "target_id": target_id,
        "run_id": run_id,
        "author": author,
        "text": text.strip(),
        "tags": tags or [],
        "severity": severity,
        "resolved": False,
        "created_at": now,
    }


def list_annotations(
    target_type: str | None = None,
    target_id: str | None = None,
    run_id: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """List annotations with optional filters."""
    if not os.path.exists(OPS_DB_PATH):
        return []
    try:
        con = _get_con()
        query = "SELECT * FROM annotations WHERE 1=1"
        params: list[Any] = []
        if target_type:
            query += " AND target_type = ?"
            params.append(target_type)
        if target_id:
            query += " AND target_id = ?"
            params.append(target_id)
        if run_id:
            query += " AND run_id = ?"
            params.append(run_id)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        rows = con.execute(query, params).fetchall()
        return [
            {
                "id": r["annotation_id"],
                "annotation_id": r["annotation_id"],
                "target_type": r["target_type"],
                "target_id": r["target_id"],
                "run_id": r["run_id"],
                "author": r["author"],
                "text": r["text"],
                "tags": json.loads(r["tags"]) if r["tags"] else [],
                "severity": r["severity"],
                "resolved": bool(r["resolved"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
    except Exception as e:
        log.warning("annotation: list failed: %s", e)
        return []


def get_annotation(annotation_id: str) -> dict | None:
    """Get a single annotation."""
    if not os.path.exists(OPS_DB_PATH):
        return None
    try:
        con = _get_con()
        row = con.execute(
            "SELECT * FROM annotations WHERE annotation_id = ?", (annotation_id,)
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["annotation_id"],
            "annotation_id": row["annotation_id"],
            "target_type": row["target_type"],
            "target_id": row["target_id"],
            "run_id": row["run_id"],
            "author": row["author"],
            "text": row["text"],
            "tags": json.loads(row["tags"]) if row["tags"] else [],
            "severity": row["severity"],
            "resolved": bool(row["resolved"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    except Exception as e:
        log.warning("annotation: get failed for %s: %s", annotation_id, e)
        return None


def update_annotation(
    annotation_id: str,
    text: str | None = None,
    resolved: bool | None = None,
    tags: list[str] | None = None,
    severity: str | None = None,
) -> bool:
    """Update an annotation."""
    if not os.path.exists(OPS_DB_PATH):
        return False
    try:
        con = _get_con()
        # Use a fixed mapping of allowed column names to avoid SQL injection
        ALLOWED_COLUMNS = frozenset(
            {"updated_at", "text", "resolved", "tags", "severity"}
        )
        updates: list[str] = []
        params: list[Any] = []

        # Always update timestamp
        updates.append("updated_at = ?")
        params.append(datetime.now(timezone.utc).isoformat()[:19])

        if text is not None:
            updates.append("text = ?")
            params.append(text.strip())
        if resolved is not None:
            updates.append("resolved = ?")
            params.append(1 if resolved else 0)
        if tags is not None:
            updates.append("tags = ?")
            params.append(json.dumps(tags))
        if severity is not None and severity in VALID_SEVERITIES:
            updates.append("severity = ?")
            params.append(severity)

        # Validate that all column names in updates are from the allowlist
        for clause in updates:
            col_name = clause.split(" = ?")[0].strip()
            assert col_name in ALLOWED_COLUMNS, f"Unexpected column: {col_name}"

        params.append(annotation_id)
        cur = con.execute(
            "UPDATE annotations SET " + ", ".join(updates) + " WHERE annotation_id = ?",
            params,
        )
        con.commit()
        return cur.rowcount > 0
    except Exception as e:
        log.warning("annotation: update failed for %s: %s", annotation_id, e)
        return False


def delete_annotation(annotation_id: str) -> bool:
    """Delete an annotation."""
    if not os.path.exists(OPS_DB_PATH):
        return False
    try:
        con = _get_con()
        cur = con.execute(
            "DELETE FROM annotations WHERE annotation_id = ?", (annotation_id,)
        )
        con.commit()
        return cur.rowcount > 0
    except Exception as e:
        log.warning("annotation: delete failed for %s: %s", annotation_id, e)
        return False
