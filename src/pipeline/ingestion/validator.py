"""
Layer 2: Document Validation
File existence · size · format · magic bytes · encoding · dedup (SHA-256).
"""

import hashlib
import logging
import os
from dataclasses import dataclass, field
from typing import List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Outcome of validating a single file."""
    valid: bool
    filepath: str
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    file_hash: str = ""
    file_size: int = 0


class DocumentValidator:
    """Run a battery of checks on a document before ingestion."""

    def __init__(self, config=None):
        self.config = config
        self.supported_formats = (
            config.supported_formats
            if config
            else [".pdf", ".html", ".docx", ".txt", ".json", ".csv", ".xml"]
        )
        self.max_file_size_mb = config.max_file_size_mb if config else 50
        self._seen_hashes: set = set()

    # ── Public API ────────────────────────────────────────────────────

    def validate(self, filepath: str) -> ValidationResult:
        """
        Validate a file through all checks.

        Returns:
            ValidationResult with valid flag, reasons (blocking), and warnings.
        """
        reasons: List[str] = []
        warnings: List[str] = []
        file_hash = ""
        file_size = 0

        # 1. File exists and is readable
        if not os.path.exists(filepath):
            reasons.append("File not found")
            return ValidationResult(
                valid=False, filepath=filepath, reasons=reasons,
                warnings=warnings, file_hash=file_hash, file_size=file_size,
            )

        if not os.access(filepath, os.R_OK):
            reasons.append("Permission denied")
            return ValidationResult(
                valid=False, filepath=filepath, reasons=reasons,
                warnings=warnings, file_hash=file_hash, file_size=file_size,
            )

        # 2. Size > 0
        file_size = os.path.getsize(filepath)
        if file_size == 0:
            reasons.append("Empty file")
            return ValidationResult(
                valid=False, filepath=filepath, reasons=reasons,
                warnings=warnings, file_hash=file_hash, file_size=file_size,
            )

        # 3. Size within limit
        max_bytes = self.max_file_size_mb * 1024 * 1024
        if file_size > max_bytes:
            warnings.append(
                f"File exceeds size limit ({file_size} bytes > {max_bytes} bytes)"
            )

        # 4. Extension check
        ext = os.path.splitext(filepath)[1].lower()
        if ext not in self.supported_formats:
            reasons.append(f"Unsupported format: {ext}")
            return ValidationResult(
                valid=False, filepath=filepath, reasons=reasons,
                warnings=warnings, file_hash=file_hash, file_size=file_size,
            )

        # 5. Magic bytes check
        magic_warning = self._check_magic_bytes(filepath, ext)
        if magic_warning:
            warnings.append(magic_warning)

        # 6. Encoding check
        encoding_error = self._check_encoding(filepath)
        if encoding_error:
            reasons.append(encoding_error)
            return ValidationResult(
                valid=False, filepath=filepath, reasons=reasons,
                warnings=warnings, file_hash=file_hash, file_size=file_size,
            )

        # 7. SHA-256 hash + dedup
        file_hash = self.compute_hash(filepath)
        if file_hash in self._seen_hashes:
            warnings.append("Duplicate file detected")
        self._seen_hashes.add(file_hash)

        return ValidationResult(
            valid=len(reasons) == 0,
            filepath=filepath,
            reasons=reasons,
            warnings=warnings,
            file_hash=file_hash,
            file_size=file_size,
        )

    # ── Magic bytes ───────────────────────────────────────────────────

    @staticmethod
    def _check_magic_bytes(filepath: str, ext: str) -> Optional[str]:
        """
        Compare file header against expected magic bytes for its extension.
        Returns a warning string if mismatch, None otherwise.
        Text formats (.txt, .csv, .json) are skipped.
        """
        skip_formats = {".txt", ".csv", ".json"}
        if ext in skip_formats:
            return None

        try:
            with open(filepath, "rb") as fh:
                header = fh.read(100)
        except Exception:
            return None

        if ext == ".pdf":
            if not header[:4] == b"\x25\x50\x44\x46":  # %PDF
                return "Magic bytes mismatch"
        elif ext == ".docx":
            if not header[:2] == b"\x50\x4b":  # PK (zip)
                return "Magic bytes mismatch"
        elif ext == ".xml":
            if b"<?xml" not in header[:50]:
                return "Magic bytes mismatch"
        elif ext == ".html":
            lower = header[:100].lower()
            if b"<html" not in lower and b"<!doctype" not in lower:
                return "Magic bytes mismatch"

        return None

    # ── Encoding check ────────────────────────────────────────────────

    @staticmethod
    def _check_encoding(filepath: str) -> Optional[str]:
        """
        Try to read first 10 KB as UTF-8, then latin-1.
        Returns error string if unreadable, None if OK.
        """
        try:
            with open(filepath, "rb") as fh:
                sample = fh.read(10240)
        except Exception as e:
            return f"Cannot read file: {e}"

        # Try UTF-8
        try:
            sample.decode("utf-8")
            return None
        except UnicodeDecodeError:
            pass

        # Try latin-1 (always succeeds for bytes 0-255, but we attempt it
        # explicitly so the logic is clear)
        try:
            sample.decode("latin-1")
            return None
        except UnicodeDecodeError:
            pass

        return "Unreadable encoding"

    # ── Hashing ───────────────────────────────────────────────────────

    @staticmethod
    def compute_hash(filepath: str) -> str:
        """Compute SHA-256 hash of the full file."""
        sha = hashlib.sha256()
        with open(filepath, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                sha.update(chunk)
        return sha.hexdigest()

    # ── Dedup management ──────────────────────────────────────────────

    def reset_seen_hashes(self) -> None:
        """Clear the dedup state."""
        self._seen_hashes.clear()
