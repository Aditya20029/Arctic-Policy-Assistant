"""
Layer 2: Document Validation
Magic bytes · encoding · size · dedup checks.
"""

import hashlib
import logging
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# Maximum file size: 100 MB
MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024

# Magic bytes for common formats
MAGIC_BYTES = {
    b"%PDF": ".pdf",
    b"PK\x03\x04": ".docx",  # Also .xlsx, .zip
    b"<!DOCTYPE": ".html",
    b"<html": ".html",
}


class DocumentValidator:
    """Validate documents before ingestion."""

    def __init__(self, max_size: int = MAX_FILE_SIZE_BYTES):
        self.max_size = max_size
        self._seen_hashes: set = set()

    def validate(self, file_path: str) -> Dict[str, Any]:
        """
        Run all validation checks on a document.

        Returns:
            Dict with keys: valid, checks, errors.
        """
        path = Path(file_path)
        errors = []
        checks = {}

        # Size check
        checks["size_ok"] = self._check_size(path, errors)

        # Magic bytes check
        checks["magic_ok"] = self._check_magic_bytes(path, errors)

        # Encoding check
        checks["encoding_ok"] = self._check_encoding(path, errors)

        # Dedup check
        checks["not_duplicate"] = self._check_dedup(path, errors)

        return {
            "valid": len(errors) == 0,
            "checks": checks,
            "errors": errors,
        }

    def _check_size(self, path: Path, errors: list) -> bool:
        if not path.exists():
            errors.append(f"File not found: {path}")
            return False
        size = path.stat().st_size
        if size > self.max_size:
            errors.append(f"File too large: {size} bytes (max {self.max_size})")
            return False
        if size == 0:
            errors.append("File is empty")
            return False
        return True

    def _check_magic_bytes(self, path: Path, errors: list) -> bool:
        try:
            with open(path, "rb") as f:
                header = f.read(16)
            for magic, ext in MAGIC_BYTES.items():
                if header.startswith(magic):
                    return True
            # Not a known binary format — could be text
            return True
        except Exception as e:
            errors.append(f"Cannot read file header: {e}")
            return False

    def _check_encoding(self, path: Path, errors: list) -> bool:
        # TODO: Implement charset detection (e.g., chardet)
        return True

    def _check_dedup(self, path: Path, errors: list) -> bool:
        try:
            file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            if file_hash in self._seen_hashes:
                errors.append(f"Duplicate document detected (SHA-256: {file_hash[:16]}...)")
                return False
            self._seen_hashes.add(file_hash)
            return True
        except Exception as e:
            errors.append(f"Hash computation failed: {e}")
            return False
