"""
Layer 3: Document Version Tracking
SQLite-backed version history keyed on doc_id + SHA-256 hash.
"""

import logging
import os
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class VersionTracker:
    """Track document versions in SQLite."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        # Ensure parent directory for file-based DBs
        if db_path != ":memory:":
            parent = os.path.dirname(db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self._create_table()

    def _create_table(self) -> None:
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS document_versions (
                doc_id TEXT,
                filename TEXT,
                sha256 TEXT,
                version INTEGER,
                ingested_at TEXT,
                changes TEXT,
                PRIMARY KEY (doc_id, version)
            )
        """)
        self.conn.commit()

    # ── Core tracking ─────────────────────────────────────────────────

    def track(self, filepath: str, doc_id: str, sha256: str) -> Dict[str, Any]:
        """
        Record a document version.

        Args:
            filepath: Original file path (used for filename).
            doc_id: Stable document identifier.
            sha256: SHA-256 hash of current file contents.

        Returns:
            Dict with keys: action ("new"|"unchanged"|"updated"), version, and
            optionally previous_hash.
        """
        filename = os.path.basename(filepath)
        now = datetime.now(timezone.utc).isoformat()

        # Check existing versions for this doc_id
        cursor = self.conn.execute(
            "SELECT version, sha256 FROM document_versions "
            "WHERE doc_id = ? ORDER BY version DESC LIMIT 1",
            (doc_id,),
        )
        row = cursor.fetchone()

        if row is None:
            # Brand new document
            self.conn.execute(
                "INSERT INTO document_versions "
                "(doc_id, filename, sha256, version, ingested_at, changes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (doc_id, filename, sha256, 1, now, "initial"),
            )
            self.conn.commit()
            logger.info("Version tracker: new doc %s v1", doc_id)
            return {"action": "new", "version": 1}

        current_version, current_hash = row

        if current_hash == sha256:
            # Same content — no version bump
            logger.debug("Version tracker: unchanged doc %s v%d", doc_id, current_version)
            return {"action": "unchanged", "version": current_version}

        # Content changed — bump version
        new_version = current_version + 1
        self.conn.execute(
            "INSERT INTO document_versions "
            "(doc_id, filename, sha256, version, ingested_at, changes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (doc_id, filename, sha256, new_version, now, f"updated from v{current_version}"),
        )
        self.conn.commit()
        logger.info("Version tracker: updated doc %s v%d → v%d", doc_id, current_version, new_version)
        return {
            "action": "updated",
            "version": new_version,
            "previous_hash": current_hash,
        }

    # ── Query methods ─────────────────────────────────────────────────

    def get_current_version(self, doc_id: str) -> int:
        """Return the latest version number for a doc_id (0 if not found)."""
        cursor = self.conn.execute(
            "SELECT MAX(version) FROM document_versions WHERE doc_id = ?",
            (doc_id,),
        )
        row = cursor.fetchone()
        return row[0] if row and row[0] is not None else 0

    def get_history(self, doc_id: str) -> List[Dict[str, Any]]:
        """Return all versions for a doc_id, ordered by version ASC."""
        cursor = self.conn.execute(
            "SELECT doc_id, filename, sha256, version, ingested_at, changes "
            "FROM document_versions WHERE doc_id = ? ORDER BY version",
            (doc_id,),
        )
        return [
            {
                "doc_id": r[0],
                "filename": r[1],
                "sha256": r[2],
                "version": r[3],
                "ingested_at": r[4],
                "changes": r[5],
            }
            for r in cursor.fetchall()
        ]

    def get_all_tracked(self) -> List[Dict[str, Any]]:
        """Return all documents with their latest version."""
        cursor = self.conn.execute(
            "SELECT dv.doc_id, dv.filename, dv.sha256, dv.version, dv.ingested_at "
            "FROM document_versions dv "
            "INNER JOIN ("
            "  SELECT doc_id, MAX(version) AS max_v FROM document_versions GROUP BY doc_id"
            ") latest ON dv.doc_id = latest.doc_id AND dv.version = latest.max_v "
            "ORDER BY dv.ingested_at DESC"
        )
        return [
            {
                "doc_id": r[0],
                "filename": r[1],
                "sha256": r[2],
                "version": r[3],
                "ingested_at": r[4],
            }
            for r in cursor.fetchall()
        ]

    # ── Cleanup ───────────────────────────────────────────────────────

    def close(self) -> None:
        """Close the SQLite connection."""
        self.conn.close()
