"""
Layer 13: BI-Ready Analytics Warehouse
Stores pipeline metrics and results in SQLite for business intelligence queries.
"""

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class AnalyticsWarehouse:
    """SQLite-backed analytics warehouse for pipeline metrics."""

    def __init__(self, db_path: str = "data/indexes/warehouse.db"):
        self.db_path = db_path
        self._ensure_db()

    def _ensure_db(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT,
                    status TEXT,
                    risk_level TEXT,
                    composite_score REAL,
                    documents_retrieved INTEGER,
                    cost_usd REAL,
                    duration_ms REAL,
                    created_at REAL,
                    result_json TEXT
                )
            """)

    def record_run(self, result: Dict[str, Any]) -> int:
        """Record a pipeline run result. Returns the row ID."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """INSERT INTO pipeline_runs
                   (query, status, risk_level, composite_score, documents_retrieved, cost_usd, duration_ms, created_at, result_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    result.get("query", ""),
                    result.get("status", ""),
                    result.get("risk_level", ""),
                    result.get("composite_score", 0.0),
                    result.get("documents_retrieved", 0),
                    result.get("cost_usd", 0.0),
                    result.get("duration_ms", 0.0),
                    time.time(),
                    json.dumps(result),
                ),
            )
            return cursor.lastrowid

    def get_summary(self) -> Dict[str, Any]:
        """Get aggregate metrics from the warehouse."""
        with sqlite3.connect(self.db_path) as conn:
            total = conn.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0]
            avg_duration = conn.execute("SELECT AVG(duration_ms) FROM pipeline_runs").fetchone()[0]
            total_cost = conn.execute("SELECT SUM(cost_usd) FROM pipeline_runs").fetchone()[0]
        return {
            "total_runs": total,
            "avg_duration_ms": round(avg_duration or 0, 2),
            "total_cost_usd": round(total_cost or 0, 4),
        }

    def recent_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Get recent pipeline runs."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id, query, status, risk_level, duration_ms, created_at FROM pipeline_runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"id": r[0], "query": r[1], "status": r[2], "risk_level": r[3], "duration_ms": r[4], "created_at": r[5]}
            for r in rows
        ]
