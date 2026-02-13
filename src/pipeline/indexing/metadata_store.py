"""
SQLite Metadata Store
Stores document metadata and correction history alongside FAISS vectors.
"""

import logging
import sqlite3
import json
import time
from pathlib import Path
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class MetadataStore:
    """SQLite-backed metadata store for indexed documents."""

    def __init__(self, db_path: str = "data/indexes/metadata.db"):
        self.db_path = db_path
        self._ensure_db()

    def _ensure_db(self) -> None:
        """Create tables if they don't exist."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    filename TEXT,
                    title TEXT,
                    source TEXT,
                    indexed_at REAL,
                    metadata TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS corrections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id TEXT,
                    field TEXT,
                    old_value TEXT,
                    new_value TEXT,
                    corrected_at REAL,
                    FOREIGN KEY (document_id) REFERENCES documents(id)
                )
            """)

    def store(self, doc_id: str, metadata: Dict[str, Any]) -> None:
        """Store document metadata."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO documents (id, filename, title, source, indexed_at, metadata) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    doc_id,
                    metadata.get("filename"),
                    metadata.get("title"),
                    metadata.get("source"),
                    time.time(),
                    json.dumps(metadata),
                ),
            )

    def get(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve metadata for a document."""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT metadata FROM documents WHERE id=?", (doc_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def add_correction(self, doc_id: str, field: str, old_value: str, new_value: str) -> None:
        """Record a metadata correction."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO corrections (document_id, field, old_value, new_value, corrected_at) VALUES (?, ?, ?, ?, ?)",
                (doc_id, field, old_value, new_value, time.time()),
            )

    def list_documents(self, limit: int = 100) -> List[Dict[str, Any]]:
        """List stored documents."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id, filename, title, indexed_at FROM documents ORDER BY indexed_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [{"id": r[0], "filename": r[1], "title": r[2], "indexed_at": r[3]} for r in rows]
