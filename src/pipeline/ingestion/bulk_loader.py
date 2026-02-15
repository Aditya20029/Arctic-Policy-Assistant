"""
Bulk Document Loader
Batch processor for 2000+ documents with checkpoint/resume support.
"""

import json
import logging
import os
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)

# Default supported extensions (matches IngestionConfig defaults)
_DEFAULT_EXTENSIONS = [".pdf", ".html", ".docx", ".txt", ".json", ".csv", ".xml"]


class BulkLoader:
    """Batch-ingest large document collections with checkpoint/resume."""

    def __init__(self, config=None, engine=None):
        self.config = config
        self.engine = engine
        self.batch_size = config.batch_size if config else 50
        self.checkpoint_path = (
            config.checkpoint_path if config else "data/indexes/bulk_checkpoint.json"
        )
        self.resume_on_restart = config.resume_on_restart if config else True
        self.supported_formats = _DEFAULT_EXTENSIONS

        # Running state
        self._completed: List[str] = []
        self._failed: List[Dict[str, str]] = []
        self._skipped: List[str] = []
        self._total: int = 0

    # ── Main entry point ──────────────────────────────────────────────

    def process_directory(
        self,
        source_dir: str,
        country: str = "",
        source_type: str = "",
        department: str = "",
    ) -> Dict[str, Any]:
        """
        Walk a directory and ingest every supported file in batches.

        Args:
            source_dir: Root directory to scan recursively.
            country: Default country tag for all documents.
            source_type: Default source_type tag.
            department: Default department tag.

        Returns:
            Summary dict with total_files, completed, failed, skipped, batches.
        """
        if not os.path.isdir(source_dir):
            logger.error("Not a directory: %s", source_dir)
            return {"total_files": 0, "completed": 0, "failed": 0, "skipped": 0, "batches": 0}

        # 1. Collect all candidate files
        all_files = self._collect_files(source_dir)
        self._total = len(all_files)
        logger.info("BulkLoader: found %d files in %s", self._total, source_dir)

        # 2. Resume from checkpoint if applicable
        already_done: set = set()
        if self.resume_on_restart:
            checkpoint = self._load_checkpoint()
            if checkpoint:
                already_done = set(checkpoint.get("completed", []))
                self._completed = list(already_done)
                self._failed = checkpoint.get("failed", [])
                logger.info(
                    "Resuming from checkpoint: %d already completed, %d failed",
                    len(already_done),
                    len(self._failed),
                )

        remaining = [f for f in all_files if f not in already_done]
        self._skipped = [f for f in all_files if f in already_done]

        # 3. Process in batches
        total_batches = (len(remaining) + self.batch_size - 1) // self.batch_size if remaining else 0

        for batch_idx in range(0, len(remaining), self.batch_size):
            batch = remaining[batch_idx : batch_idx + self.batch_size]
            batch_num = (batch_idx // self.batch_size) + 1
            done_so_far = len(self._completed)
            pct = (done_so_far / self._total * 100) if self._total else 0

            logger.info(
                "Batch %d/%d complete (%d/%d files, %.1f%%)",
                batch_num,
                total_batches,
                done_so_far,
                self._total,
                pct,
            )

            for filepath in batch:
                self._process_one(filepath, country, source_type, department)

            # Save checkpoint after each batch
            self._save_checkpoint({
                "completed": self._completed,
                "failed": self._failed,
                "batch_index": batch_num,
                "total": self._total,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })

        summary = {
            "total_files": self._total,
            "completed": len(self._completed),
            "failed": len(self._failed),
            "skipped": len(self._skipped),
            "batches": total_batches,
        }
        logger.info("BulkLoader finished: %s", summary)
        return summary

    # ── Single-file processing ────────────────────────────────────────

    def _process_one(
        self, filepath: str, country: str, source_type: str, department: str
    ) -> None:
        """Process a single file. Errors are caught and logged, never propagated."""
        try:
            if self.engine is not None:
                # Delegate to the full engine pipeline (single-file method)
                self.engine.build_knowledge_base_file(
                    filepath, country=country, source_type=source_type, department=department
                )
            # If no engine, we still mark as completed (dry-run / scan mode)
            self._completed.append(filepath)
        except Exception as e:
            logger.error("BulkLoader: failed on %s: %s", filepath, e)
            self._failed.append({"file": filepath, "error": str(e)})

    # ── File collection ───────────────────────────────────────────────

    def _collect_files(self, source_dir: str) -> List[str]:
        """Recursively collect all files with supported extensions."""
        files: List[str] = []
        for dirpath, _, filenames in os.walk(source_dir):
            for fn in sorted(filenames):
                ext = os.path.splitext(fn)[1].lower()
                if ext in self.supported_formats:
                    files.append(os.path.join(dirpath, fn))
        return files

    # ── Checkpoint management ─────────────────────────────────────────

    def _save_checkpoint(self, data: Dict[str, Any]) -> None:
        """Write checkpoint JSON to disk."""
        try:
            parent = os.path.dirname(self.checkpoint_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.checkpoint_path, "w") as fh:
                json.dump(data, fh, indent=2)
        except Exception as e:
            logger.warning("Could not save checkpoint: %s", e)

    def _load_checkpoint(self) -> Optional[Dict[str, Any]]:
        """Load checkpoint JSON if it exists."""
        if not os.path.exists(self.checkpoint_path):
            return None
        try:
            with open(self.checkpoint_path, "r") as fh:
                return json.load(fh)
        except Exception as e:
            logger.warning("Could not load checkpoint: %s", e)
            return None

    def get_progress(self) -> Dict[str, Any]:
        """Return current progress metrics."""
        total = self._total or 1
        return {
            "total": self._total,
            "completed": len(self._completed),
            "failed": len(self._failed),
            "skipped": len(self._skipped),
            "percentage": round(len(self._completed) / total * 100, 1),
        }

    def clear_checkpoint(self) -> None:
        """Delete the checkpoint file."""
        if os.path.exists(self.checkpoint_path):
            os.remove(self.checkpoint_path)
            logger.info("Checkpoint cleared: %s", self.checkpoint_path)
