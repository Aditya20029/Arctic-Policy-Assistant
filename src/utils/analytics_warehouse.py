"""
Layer 13: BI-Ready Analytics Warehouse
Stores pipeline metrics and results in SQLite for business intelligence queries.
"""

import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class AnalyticsWarehouse:
    """
    Layer 13: BI-Ready Analytics Warehouse

    5 SQLite tables for trend analysis and reporting:
      - runs: scenario execution history
      - violations: per-country, per-department violation records
      - conflicts: cross-country conflict records
      - precedents: matched historical precedents
      - costs: per-stage token usage and costs
    """

    def __init__(self, db_path=":memory:"):
        self.db_path = db_path
        if db_path != ":memory:":
            os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                scenario TEXT,
                timestamp TEXT,
                risk_level TEXT,
                risk_score REAL,
                countries_json TEXT,
                total_violations INTEGER DEFAULT 0,
                total_supports INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS violations (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                country TEXT,
                department TEXT,
                violation_type TEXT,
                confidence REAL,
                statement_id TEXT,
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS conflicts (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                country_a TEXT,
                country_b TEXT,
                conflict_type TEXT,
                severity TEXT,
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS precedents (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                precedent_title TEXT,
                relevance_score REAL,
                outcome TEXT,
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS costs (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                stage TEXT,
                model TEXT,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                cost_usd REAL DEFAULT 0.0,
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );

            CREATE INDEX IF NOT EXISTS idx_violations_run ON violations(run_id);
            CREATE INDEX IF NOT EXISTS idx_violations_country ON violations(country);
            CREATE INDEX IF NOT EXISTS idx_conflicts_run ON conflicts(run_id);
            CREATE INDEX IF NOT EXISTS idx_costs_run ON costs(run_id);
        """)
        self.conn.commit()

    def record_run(self, run_result) -> str:
        """
        Record a complete ScenarioRunResult into all warehouse tables.

        Returns run_id.
        """
        run_id = run_result.run_id if hasattr(run_result, 'run_id') else str(uuid.uuid4())
        timestamp = run_result.timestamp if hasattr(run_result, 'timestamp') else datetime.now(timezone.utc).isoformat()
        scenario = run_result.scenario_prompt if hasattr(run_result, 'scenario_prompt') else ""
        countries = run_result.countries_analyzed if hasattr(run_result, 'countries_analyzed') else []
        evaluations = run_result.evaluations if hasattr(run_result, 'evaluations') else []

        report = run_result.compliance_report if hasattr(run_result, 'compliance_report') else None
        risk_level = report.risk_level if report and hasattr(report, 'risk_level') else "unknown"
        risk_score = report.risk_score if report and hasattr(report, 'risk_score') else 0.0

        violations_list = [e for e in evaluations if (e.evaluation if hasattr(e, 'evaluation') else e.get('evaluation', '')) == "violation"]
        supports_list = [e for e in evaluations if (e.evaluation if hasattr(e, 'evaluation') else e.get('evaluation', '')) == "support"]

        try:
            # 1. Insert run
            self.conn.execute(
                """INSERT OR REPLACE INTO runs (run_id, scenario, timestamp, risk_level, risk_score, countries_json, total_violations, total_supports)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, scenario[:500], timestamp, risk_level, risk_score,
                 json.dumps(countries), len(violations_list), len(supports_list))
            )

            # 2. Insert violations
            for ev in violations_list:
                country = ev.country if hasattr(ev, 'country') else ev.get('country', '')
                department = ev.department if hasattr(ev, 'department') else ev.get('department', '')
                confidence = ev.confidence if hasattr(ev, 'confidence') else ev.get('confidence', 0)
                statement_id = ev.statement_id if hasattr(ev, 'statement_id') else ev.get('statement_id', '')
                vtypes = ev.violation_types if hasattr(ev, 'violation_types') else ev.get('violation_types', [])

                for vtype in (vtypes or ["unspecified"]):
                    self.conn.execute(
                        """INSERT INTO violations (id, run_id, country, department, violation_type, confidence, statement_id)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (str(uuid.uuid4()), run_id, country, department, vtype, confidence, statement_id)
                    )

            # 3. Insert conflicts
            conflicts = run_result.policy_conflicts if hasattr(run_result, 'policy_conflicts') else []
            for c in conflicts:
                if isinstance(c, dict):
                    ca = c.get("policy_a_country", "")
                    cb = c.get("policy_b_country", "")
                    ctype = c.get("conflict_type", "")
                    sev = c.get("severity", "")
                else:
                    ca = c.policy_a_country
                    cb = c.policy_b_country
                    ctype = c.conflict_type
                    sev = c.severity

                self.conn.execute(
                    """INSERT INTO conflicts (id, run_id, country_a, country_b, conflict_type, severity)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (str(uuid.uuid4()), run_id, ca, cb, ctype, sev)
                )

            # 4. Insert precedents
            precedents = run_result.precedents_matched if hasattr(run_result, 'precedents_matched') else []
            for p in precedents:
                if isinstance(p, dict):
                    prec = p.get("precedent", {})
                    title = prec.get("title", "") if isinstance(prec, dict) else str(prec)
                    rel = p.get("relevance_score", 0)
                    outcome = prec.get("outcome", "") if isinstance(prec, dict) else ""
                else:
                    title = str(p)
                    rel = 0
                    outcome = ""

                self.conn.execute(
                    """INSERT INTO precedents (id, run_id, precedent_title, relevance_score, outcome)
                       VALUES (?, ?, ?, ?, ?)""",
                    (str(uuid.uuid4()), run_id, title, rel, outcome)
                )

            # 5. Insert costs (with USD calculation from pricing table)
            from config.settings import PRICING
            costs = run_result.cost_breakdown if hasattr(run_result, 'cost_breakdown') else {}
            for stage, tokens in costs.items():
                if isinstance(tokens, dict):
                    inp = tokens.get("input_tokens", 0)
                    out = tokens.get("output_tokens", 0)
                    model = tokens.get("model", "")
                else:
                    inp = 0
                    out = 0
                    model = ""

                # Calculate cost from pricing table
                inp_rate, out_rate = PRICING.get(model, (0.0, 0.0))
                cost_usd = (inp / 1_000_000) * inp_rate + (out / 1_000_000) * out_rate

                self.conn.execute(
                    """INSERT INTO costs (id, run_id, stage, model, input_tokens, output_tokens, cost_usd)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (str(uuid.uuid4()), run_id, stage, model, inp, out, round(cost_usd, 6))
                )

            self.conn.commit()
        except Exception as e:
            logger.error(f"Warehouse record_run failed: {e}")
            self.conn.rollback()

        return run_id

    def get_violations_by_country(self, run_id: str = None) -> list[dict]:
        """Aggregate violation counts by country."""
        if run_id:
            rows = self.conn.execute(
                """SELECT country, COUNT(*) as count, AVG(confidence) as avg_confidence
                   FROM violations WHERE run_id = ? GROUP BY country ORDER BY count DESC""",
                (run_id,)
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT country, COUNT(*) as count, AVG(confidence) as avg_confidence
                   FROM violations GROUP BY country ORDER BY count DESC"""
            ).fetchall()
        return [dict(r) for r in rows]

    def get_risk_trend(self, limit: int = 30) -> list[dict]:
        """Get risk scores over time for trending."""
        rows = self.conn.execute(
            """SELECT run_id, timestamp, risk_level, risk_score, total_violations
               FROM runs ORDER BY timestamp DESC LIMIT ?""",
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_conflict_matrix(self) -> list[dict]:
        """Get country pair conflict frequencies."""
        rows = self.conn.execute(
            """SELECT country_a, country_b, conflict_type, COUNT(*) as frequency
               FROM conflicts GROUP BY country_a, country_b, conflict_type
               ORDER BY frequency DESC"""
        ).fetchall()
        return [dict(r) for r in rows]

    def get_total_stats(self) -> dict:
        """Get summary statistics across all runs."""
        stats = {}

        row = self.conn.execute("SELECT COUNT(*) FROM runs").fetchone()
        stats["total_runs"] = row[0] if row else 0

        row = self.conn.execute("SELECT COUNT(*) FROM violations").fetchone()
        stats["total_violations"] = row[0] if row else 0

        row = self.conn.execute("SELECT COUNT(*) FROM conflicts").fetchone()
        stats["total_conflicts"] = row[0] if row else 0

        row = self.conn.execute("SELECT COUNT(*) FROM precedents").fetchone()
        stats["total_precedents"] = row[0] if row else 0

        row = self.conn.execute("SELECT AVG(risk_score) FROM runs").fetchone()
        stats["avg_risk_score"] = round(row[0], 1) if row and row[0] else 0.0

        row = self.conn.execute(
            "SELECT SUM(input_tokens), SUM(output_tokens), SUM(cost_usd) FROM costs"
        ).fetchone()
        stats["total_input_tokens"] = row[0] or 0 if row else 0
        stats["total_output_tokens"] = row[1] or 0 if row else 0
        stats["total_cost_usd"] = round(row[2] or 0, 4) if row else 0.0

        return stats

    def get_run_detail(self, run_id: str) -> dict:
        """Get all warehouse data for a specific run."""
        run_row = self.conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if not run_row:
            return {}

        return {
            "run": dict(run_row),
            "violations": [dict(r) for r in self.conn.execute(
                "SELECT * FROM violations WHERE run_id = ?", (run_id,)).fetchall()],
            "conflicts": [dict(r) for r in self.conn.execute(
                "SELECT * FROM conflicts WHERE run_id = ?", (run_id,)).fetchall()],
            "precedents": [dict(r) for r in self.conn.execute(
                "SELECT * FROM precedents WHERE run_id = ?", (run_id,)).fetchall()],
            "costs": [dict(r) for r in self.conn.execute(
                "SELECT * FROM costs WHERE run_id = ?", (run_id,)).fetchall()],
        }
