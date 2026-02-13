"""
Layer 12: Structured Audit Trail
Records every significant pipeline action for compliance and debugging.
"""

import json
import logging
import time
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class AuditLogger:
    """Structured audit trail for pipeline actions."""

    def __init__(self, log_dir: str = "logs", filename: str = "audit.jsonl"):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / filename

    def log(
        self,
        action: str,
        layer: str,
        user: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Record an audit entry.

        Args:
            action: The action performed (e.g., 'ingest', 'evaluate').
            layer: Pipeline layer name.
            user: User or system identifier.
            details: Additional structured data.
        """
        entry = {
            "timestamp": time.time(),
            "iso_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "action": action,
            "layer": layer,
            "user": user,
            "details": details or {},
        }

        with open(self.log_path, "a") as f:
            f.write(json.dumps(entry) + "\n")

        logger.debug(f"Audit: [{layer}] {action}")

    def get_entries(self, limit: int = 100) -> list:
        """Read the last N audit entries."""
        if not self.log_path.exists():
            return []
        with open(self.log_path) as f:
            lines = f.readlines()
        entries = [json.loads(line) for line in lines[-limit:]]
        return entries
