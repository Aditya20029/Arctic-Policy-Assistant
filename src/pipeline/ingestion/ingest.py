"""
Layer 1: Document Ingestion
7 format parsers + OCR fallback for scanned documents.

Supported formats:
  - PDF (text + OCR fallback)
  - DOCX
  - TXT / Markdown
  - HTML
  - CSV
  - JSON
  - XLSX
"""

import logging
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".html", ".csv", ".json", ".xlsx"}


class DocumentIngestor:
    """Parse documents from multiple formats into a unified text representation."""

    def __init__(self, ocr_enabled: bool = True):
        self.ocr_enabled = ocr_enabled

    def ingest(self, file_path: str) -> Dict[str, Any]:
        """
        Ingest a single document.

        Args:
            file_path: Path to the document file.

        Returns:
            Dict with keys: text, metadata, format, page_count.
        """
        path = Path(file_path)
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported format: {path.suffix}")

        logger.info(f"Ingesting {path.name} ({path.suffix})")

        # TODO: Implement format-specific parsers
        # if path.suffix == ".pdf":
        #     return self._parse_pdf(path)
        # elif path.suffix == ".docx":
        #     return self._parse_docx(path)
        # ...

        return {
            "text": "",
            "metadata": {"filename": path.name, "format": path.suffix},
            "format": path.suffix,
            "page_count": 0,
            "status": "not_implemented",
        }

    def _ocr_fallback(self, file_path: Path) -> str:
        """OCR fallback for scanned PDFs and images."""
        if not self.ocr_enabled:
            logger.warning("OCR disabled, returning empty text")
            return ""
        # TODO: Implement OCR via Tesseract or cloud API
        return ""
