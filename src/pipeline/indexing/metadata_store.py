"""
SQLite Metadata Store — Phase 4
Stores PolicyStatements with full-text search and correction tracking.
"""

import json
import logging
import os
import sqlite3
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from models.schemas import PolicyStatement

logger = logging.getLogger(__name__)


# ─── Abstract base class ─────────────────────────────────────────────

class BaseMetadataStore(ABC):
    @abstractmethod
    def store_statement(self, stmt: PolicyStatement):
        pass

    @abstractmethod
    def store_statements(self, stmts: List[PolicyStatement]) -> int:
        pass

    @abstractmethod
    def get_statement(self, statement_id: str) -> Optional[PolicyStatement]:
        pass

    @abstractmethod
    def get_all_statements(self) -> List[PolicyStatement]:
        pass

    @abstractmethod
    def search_by_country(self, country: str) -> List[PolicyStatement]:
        pass

    @abstractmethod
    def search_by_text(self, query: str) -> List[PolicyStatement]:
        pass

    @abstractmethod
    def apply_correction(self, statement_id: str, field_name: str, new_value: str,
                         reviewer: str = "", note: str = "") -> Optional[PolicyStatement]:
        pass

    @abstractmethod
    def get_correction_history(self, statement_id: str) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    def count(self) -> int:
        pass


# ─── SQLite implementation ───────────────────────────────────────────

class SQLiteMetadataStore(BaseMetadataStore):
    """SQLite-backed metadata store with correction tracking."""

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        if db_path != ":memory:":
            parent = os.path.dirname(db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self._create_tables()

    def _create_tables(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS statements (
                statement_id TEXT PRIMARY KEY,
                doc_id TEXT,
                chunk_id TEXT,
                subject TEXT,
                modality TEXT,
                action TEXT,
                conditions TEXT,
                exceptions TEXT,
                jurisdiction_scope TEXT,
                evidence_quote TEXT,
                page_section_link TEXT,
                confidence_score REAL,
                country TEXT,
                department TEXT,
                agency TEXT,
                policy_type TEXT,
                binding_level TEXT,
                treaty_reference TEXT,
                enforcement_mechanism TEXT,
                version INTEGER DEFAULT 1,
                created_at TEXT,
                updated_at TEXT,
                data_json TEXT
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS corrections (
                correction_id TEXT PRIMARY KEY,
                statement_id TEXT,
                field_name TEXT,
                old_value TEXT,
                new_value TEXT,
                reviewer TEXT,
                note TEXT,
                timestamp TEXT,
                FOREIGN KEY (statement_id) REFERENCES statements(statement_id)
            )
        """)
        self.conn.commit()

    # ── Store ─────────────────────────────────────────────────────────

    def store_statement(self, stmt: PolicyStatement):
        """INSERT OR REPLACE a PolicyStatement."""
        data_json = json.dumps(stmt.to_dict())
        self.conn.execute(
            """INSERT OR REPLACE INTO statements
               (statement_id, doc_id, chunk_id, subject, modality, action,
                conditions, exceptions, jurisdiction_scope, evidence_quote,
                page_section_link, confidence_score, country, department,
                agency, policy_type, binding_level, treaty_reference,
                enforcement_mechanism, version, created_at, updated_at, data_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                stmt.statement_id, stmt.doc_id, stmt.chunk_id,
                stmt.subject, stmt.modality, stmt.action,
                stmt.conditions, stmt.exceptions, stmt.jurisdiction_scope,
                stmt.evidence_quote, stmt.page_section_link,
                stmt.confidence_score, stmt.country, stmt.department,
                stmt.agency, stmt.policy_type, stmt.binding_level,
                stmt.treaty_reference, stmt.enforcement_mechanism,
                stmt.version, stmt.created_at, stmt.updated_at, data_json,
            ),
        )
        self.conn.commit()

    def store_statements(self, stmts: List[PolicyStatement]) -> int:
        """Store multiple statements in a single transaction."""
        count = 0
        self.conn.execute("BEGIN")
        try:
            for stmt in stmts:
                data_json = json.dumps(stmt.to_dict())
                self.conn.execute(
                    """INSERT OR REPLACE INTO statements
                       (statement_id, doc_id, chunk_id, subject, modality, action,
                        conditions, exceptions, jurisdiction_scope, evidence_quote,
                        page_section_link, confidence_score, country, department,
                        agency, policy_type, binding_level, treaty_reference,
                        enforcement_mechanism, version, created_at, updated_at, data_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        stmt.statement_id, stmt.doc_id, stmt.chunk_id,
                        stmt.subject, stmt.modality, stmt.action,
                        stmt.conditions, stmt.exceptions, stmt.jurisdiction_scope,
                        stmt.evidence_quote, stmt.page_section_link,
                        stmt.confidence_score, stmt.country, stmt.department,
                        stmt.agency, stmt.policy_type, stmt.binding_level,
                        stmt.treaty_reference, stmt.enforcement_mechanism,
                        stmt.version, stmt.created_at, stmt.updated_at, data_json,
                    ),
                )
                count += 1
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return count

    # ── Retrieve ──────────────────────────────────────────────────────

    def _row_to_statement(self, row) -> PolicyStatement:
        """Reconstruct a PolicyStatement from the data_json column."""
        data = json.loads(row[0])
        return PolicyStatement(**data)

    def get_statement(self, statement_id: str) -> Optional[PolicyStatement]:
        cursor = self.conn.execute(
            "SELECT data_json FROM statements WHERE statement_id = ?",
            (statement_id,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return self._row_to_statement(row)

    def get_all_statements(self) -> List[PolicyStatement]:
        cursor = self.conn.execute("SELECT data_json FROM statements")
        return [self._row_to_statement(r) for r in cursor.fetchall()]

    # ── Search ────────────────────────────────────────────────────────

    def search_by_country(self, country: str) -> List[PolicyStatement]:
        cursor = self.conn.execute(
            "SELECT data_json FROM statements WHERE country = ?",
            (country,),
        )
        return [self._row_to_statement(r) for r in cursor.fetchall()]

    def search_by_text(self, query: str) -> List[PolicyStatement]:
        pattern = f"%{query}%"
        cursor = self.conn.execute(
            "SELECT data_json FROM statements "
            "WHERE subject LIKE ? OR action LIKE ? OR evidence_quote LIKE ?",
            (pattern, pattern, pattern),
        )
        return [self._row_to_statement(r) for r in cursor.fetchall()]

    # ── Corrections ───────────────────────────────────────────────────

    def apply_correction(self, statement_id: str, field_name: str, new_value: str,
                         reviewer: str = "", note: str = "") -> Optional[PolicyStatement]:
        """
        Apply a correction to a statement field.
        Records old value, bumps version, sets updated_at.
        """
        stmt = self.get_statement(statement_id)
        if stmt is None:
            return None

        # Record old value
        old_value = getattr(stmt, field_name, "")
        now = datetime.now(timezone.utc).isoformat()
        correction_id = str(uuid.uuid4())

        self.conn.execute(
            """INSERT INTO corrections
               (correction_id, statement_id, field_name, old_value, new_value, reviewer, note, timestamp)
               VALUES (?,?,?,?,?,?,?,?)""",
            (correction_id, statement_id, field_name, str(old_value), new_value, reviewer, note, now),
        )

        # Update the field on the statement
        setattr(stmt, field_name, new_value)
        stmt.version += 1
        stmt.updated_at = now

        # Store updated statement back
        self.store_statement(stmt)
        return stmt

    def get_correction_history(self, statement_id: str) -> List[Dict[str, Any]]:
        cursor = self.conn.execute(
            "SELECT correction_id, statement_id, field_name, old_value, new_value, "
            "reviewer, note, timestamp "
            "FROM corrections WHERE statement_id = ? ORDER BY timestamp",
            (statement_id,),
        )
        return [
            {
                "correction_id": r[0],
                "statement_id": r[1],
                "field_name": r[2],
                "old_value": r[3],
                "new_value": r[4],
                "reviewer": r[5],
                "note": r[6],
                "timestamp": r[7],
            }
            for r in cursor.fetchall()
        ]

    # ── Count ─────────────────────────────────────────────────────────

    def count(self) -> int:
        cursor = self.conn.execute("SELECT COUNT(*) FROM statements")
        return cursor.fetchone()[0]

    # ── Cleanup ───────────────────────────────────────────────────────

    def close(self):
        self.conn.close()
