"""
Layer 14: Data Export
Export analysis results to JSON, CSV, and Markdown formats.
"""

import csv
import json
import logging
import os
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class OutputExporter:
    """
    Layer 14: Export run results in multiple formats.

    Supports: JSON, CSV, Markdown
    """

    def __init__(self, config=None):
        self.output_dir = config.output_dir if config else "data/outputs"
        self.formats = config.formats if config else ["json", "csv", "markdown"]
        os.makedirs(self.output_dir, exist_ok=True)

    def export(self, run_result, formats: list = None) -> dict:
        """
        Export a ScenarioRunResult in specified formats.

        Returns dict of {format: filepath}
        """
        formats = formats or self.formats
        exported = {}

        run_id = run_result.run_id if hasattr(run_result, 'run_id') else "unknown"
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        base_name = f"run_{run_id[:8]}_{timestamp}"

        for fmt in formats:
            try:
                if fmt == "json":
                    path = self._export_json(run_result, base_name)
                    exported["json"] = path
                elif fmt == "csv":
                    path = self._export_csv(run_result, base_name)
                    exported["csv"] = path
                elif fmt == "markdown":
                    path = self._export_markdown(run_result, base_name)
                    exported["markdown"] = path
                else:
                    logger.warning(f"Unknown export format: {fmt}")
            except Exception as e:
                logger.error(f"Export {fmt} failed: {e}")

        return exported

    def _export_json(self, result, base_name) -> str:
        """Export full result as JSON."""
        path = os.path.join(self.output_dir, f"{base_name}.json")
        data = result.to_dict() if hasattr(result, 'to_dict') else result.__dict__
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)
        logger.info(f"Exported JSON: {path}")
        return path

    def _export_csv(self, result, base_name) -> str:
        """Export evaluations as CSV rows."""
        path = os.path.join(self.output_dir, f"{base_name}_evaluations.csv")

        evaluations = result.evaluations if hasattr(result, 'evaluations') else []

        fieldnames = [
            "statement_id", "step_number", "evaluation", "confidence",
            "country", "department", "rationale", "violation_types", "citations"
        ]

        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for ev in evaluations:
                if isinstance(ev, dict):
                    row = ev
                else:
                    row = ev.to_dict() if hasattr(ev, 'to_dict') else ev.__dict__

                # Convert lists to strings for CSV
                row_clean = {}
                for k in fieldnames:
                    val = row.get(k, "")
                    if isinstance(val, list):
                        val = "; ".join(str(v) for v in val)
                    row_clean[k] = val
                writer.writerow(row_clean)

        logger.info(f"Exported CSV: {path}")
        return path

    def _export_markdown(self, result, base_name) -> str:
        """Export as a formatted Markdown summary."""
        path = os.path.join(self.output_dir, f"{base_name}.md")

        report = result.compliance_report if hasattr(result, 'compliance_report') else None

        lines = []
        lines.append(f"# Scenario Evaluation Report")
        lines.append(f"")
        lines.append(f"**Run ID:** {result.run_id if hasattr(result, 'run_id') else 'N/A'}")
        lines.append(f"**Timestamp:** {result.timestamp if hasattr(result, 'timestamp') else 'N/A'}")
        lines.append(f"**Scenario:** {result.scenario_prompt if hasattr(result, 'scenario_prompt') else 'N/A'}")
        lines.append(f"")

        if report:
            lines.append(f"## Risk Assessment")
            lines.append(f"")
            risk_level = report.risk_level if hasattr(report, 'risk_level') else "unknown"
            risk_score = report.risk_score if hasattr(report, 'risk_score') else 0
            lines.append(f"**Risk Level:** {risk_level.upper()} ({risk_score:.1f}/100)")
            lines.append(f"**Violations:** {report.total_violations if hasattr(report, 'total_violations') else 0}")
            lines.append(f"**Supports:** {report.total_supports if hasattr(report, 'total_supports') else 0}")
            lines.append(f"")

            if hasattr(report, 'executive_summary') and report.executive_summary:
                lines.append(f"## Executive Summary")
                lines.append(f"")
                lines.append(report.executive_summary)
                lines.append(f"")

            if hasattr(report, 'recommendations') and report.recommendations:
                lines.append(f"## Recommendations")
                lines.append(f"")
                for rec in report.recommendations:
                    lines.append(f"- {rec}")
                lines.append(f"")

        # Evaluations table
        evaluations = result.evaluations if hasattr(result, 'evaluations') else []
        if evaluations:
            lines.append(f"## Evaluations ({len(evaluations)})")
            lines.append(f"")
            lines.append(f"| # | Country | Dept | Evaluation | Confidence | Rationale |")
            lines.append(f"|---|---------|------|------------|------------|-----------|")
            for i, ev in enumerate(evaluations):
                if isinstance(ev, dict):
                    country = ev.get("country", "")
                    dept = ev.get("department", "")
                    evaluation = ev.get("evaluation", "")
                    conf = ev.get("confidence", 0)
                    rationale = ev.get("rationale", "")[:80]
                else:
                    country = ev.country or ""
                    dept = ev.department or ""
                    evaluation = ev.evaluation or ""
                    conf = ev.confidence
                    rationale = (ev.rationale or "")[:80]
                lines.append(f"| {i+1} | {country} | {dept} | {evaluation} | {conf:.0%} | {rationale} |")
            lines.append(f"")

        with open(path, "w") as f:
            f.write("\n".join(lines))

        logger.info(f"Exported Markdown: {path}")
        return path
