"""
Layer 12: SQLite-backed Audit Event Log
Records every significant pipeline event for traceability.
"""

import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class AuditLog:
    """
    Layer 12: SQLite-backed Audit Event Log

    Records every significant pipeline event for traceability.

    Categories: ingestion, extraction, retrieval, evaluation,
                conflict, risk, export, correction
    """

    def __init__(self, db_path=":memory:"):
        self.db_path = db_path
        if db_path != ":memory:":
            os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._create_table()

    def _create_table(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                event_id TEXT PRIMARY KEY,
                run_id TEXT,
                timestamp TEXT NOT NULL,
                category TEXT NOT NULL,
                action TEXT NOT NULL,
                details_json TEXT,
                status TEXT DEFAULT 'success'
            )
        """)
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_events(run_id)
        """)
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_category ON audit_events(category)
        """)
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_events(timestamp)
        """)
        self.conn.commit()

    def log_event(self, category: str, action: str, details: dict = None,
                  status: str = "success", run_id: str = None) -> str:
        """
        Record an audit event.

        Args:
            category: ingestion|extraction|retrieval|evaluation|conflict|risk|export|correction
            action: what happened (e.g., "file_processed", "scenario_complete")
            details: arbitrary dict with event details
            status: success|warning|error
            run_id: optional run ID to group events

        Returns:
            event_id
        """
        event_id = str(uuid.uuid4())
        timestamp = datetime.now(timezone.utc).isoformat()
        details_json = json.dumps(details, default=str) if details else "{}"

        try:
            self.conn.execute(
                """INSERT INTO audit_events (event_id, run_id, timestamp, category, action, details_json, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (event_id, run_id, timestamp, category, action, details_json, status)
            )
            self.conn.commit()
        except Exception as e:
            logger.error(f"Audit log write failed: {e}")

        return event_id

    def get_events(self, run_id: str = None, category: str = None,
                   status: str = None, limit: int = 100) -> list[dict]:
        """
        Query audit events with optional filters.

        Returns list of event dicts ordered by timestamp descending.
        """
        query = "SELECT * FROM audit_events WHERE 1=1"
        params = []

        if run_id:
            query += " AND run_id = ?"
            params.append(run_id)
        if category:
            query += " AND category = ?"
            params.append(category)
        if status:
            query += " AND status = ?"
            params.append(status)

        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        try:
            rows = self.conn.execute(query, params).fetchall()
            return [self._row_to_dict(row) for row in rows]
        except Exception as e:
            logger.error(f"Audit log query failed: {e}")
            return []

    def get_run_events(self, run_id: str) -> list[dict]:
        """Get all events for a specific run, ordered chronologically."""
        return self.get_events(run_id=run_id, limit=1000)

    def get_recent(self, limit: int = 20) -> list[dict]:
        """Get the most recent events across all runs."""
        return self.get_events(limit=limit)

    def count(self, category: str = None) -> int:
        """Count events, optionally filtered by category."""
        if category:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE category = ?", (category,)
            ).fetchone()
        else:
            row = self.conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()
        return row[0] if row else 0

    def clear(self, before_date: str = None):
        """Clear events, optionally only before a given ISO date."""
        if before_date:
            self.conn.execute("DELETE FROM audit_events WHERE timestamp < ?", (before_date,))
        else:
            self.conn.execute("DELETE FROM audit_events")
        self.conn.commit()

    def _row_to_dict(self, row) -> dict:
        d = dict(row)
        if "details_json" in d and d["details_json"]:
            try:
                d["details"] = json.loads(d["details_json"])
            except json.JSONDecodeError:
                d["details"] = {}
        else:
            d["details"] = {}
        return d
