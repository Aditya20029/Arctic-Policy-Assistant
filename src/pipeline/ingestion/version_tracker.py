"""
Layer 3: Document Version Tracking
SHA-256 hashing · SQLite version history.
"""

import hashlib
import logging
import sqlite3
import time
from pathlib import Path
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class VersionTracker:
    """Track document versions using SHA-256 hashes and SQLite storage."""

    def __init__(self, db_path: str = "data/indexes/versions.db"):
        self.db_path = db_path
        self._ensure_db()

    def _ensure_db(self) -> None:
        """Create the version history table if it doesn't exist."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS document_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    ingested_at REAL NOT NULL,
                    metadata TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_filename
                ON document_versions(filename)
            """)

    def track(self, file_path: str, metadata: Optional[str] = None) -> Dict[str, Any]:
        """
        Register a document version.

        Returns:
            Dict with version info: filename, sha256, version, is_new.
        """
        path = Path(file_path)
        sha256 = hashlib.sha256(path.read_bytes()).hexdigest()

        with sqlite3.connect(self.db_path) as conn:
            # Check if this exact hash already exists
            existing = conn.execute(
                "SELECT version FROM document_versions WHERE filename=? AND sha256=?",
                (path.name, sha256),
            ).fetchone()

            if existing:
                return {
                    "filename": path.name,
                    "sha256": sha256,
                    "version": existing[0],
                    "is_new": False,
                }

            # Get next version number
            max_ver = conn.execute(
                "SELECT MAX(version) FROM document_versions WHERE filename=?",
                (path.name,),
            ).fetchone()[0]
            next_ver = (max_ver or 0) + 1

            conn.execute(
                "INSERT INTO document_versions (filename, sha256, version, ingested_at, metadata) VALUES (?, ?, ?, ?, ?)",
                (path.name, sha256, next_ver, time.time(), metadata),
            )

        return {
            "filename": path.name,
            "sha256": sha256,
            "version": next_ver,
            "is_new": True,
        }

    def get_history(self, filename: str) -> List[Dict[str, Any]]:
        """Get full version history for a document."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT version, sha256, ingested_at FROM document_versions WHERE filename=? ORDER BY version",
                (filename,),
            ).fetchall()
        return [{"version": r[0], "sha256": r[1], "ingested_at": r[2]} for r in rows]
