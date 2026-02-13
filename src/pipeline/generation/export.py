"""
Layer 14: Data Export
Export analysis results to CSV, Parquet, and JSON formats.
"""

import csv
import json
import logging
from pathlib import Path
from typing import Dict, Any, List

logger = logging.getLogger(__name__)


class DataExporter:
    """Export pipeline results to multiple formats."""

    def __init__(self, output_dir: str = "data/outputs"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def to_json(self, data: Dict[str, Any], filename: str) -> str:
        """Export to JSON."""
        path = self.output_dir / filename
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)
        logger.info(f"Exported JSON: {path}")
        return str(path)

    def to_csv(self, rows: List[Dict[str, Any]], filename: str) -> str:
        """Export to CSV."""
        if not rows:
            logger.warning("No data to export to CSV")
            return ""

        path = self.output_dir / filename
        fieldnames = list(rows[0].keys())
        with open(path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        logger.info(f"Exported CSV ({len(rows)} rows): {path}")
        return str(path)

    def to_parquet(self, rows: List[Dict[str, Any]], filename: str) -> str:
        """Export to Parquet (requires pyarrow or pandas)."""
        try:
            import pandas as pd

            path = self.output_dir / filename
            df = pd.DataFrame(rows)
            df.to_parquet(path, index=False)
            logger.info(f"Exported Parquet ({len(rows)} rows): {path}")
            return str(path)
        except ImportError:
            logger.error("pandas/pyarrow not installed — cannot export Parquet")
            return ""
