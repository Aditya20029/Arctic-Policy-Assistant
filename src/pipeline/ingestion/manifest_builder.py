"""
URL Manifest Builder
Parses .docx files containing policy source links and produces a structured
JSON manifest for the URL downloader.
"""

import json
import logging
import re
from pathlib import Path
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse

try:
    from docx import Document
except ImportError:
    Document = None  # lazy: only needed for .docx manifest building

logger = logging.getLogger(__name__)

URL_PATTERN = re.compile(r"https?://[^\s\)\"\'<>]+")

# Map domain patterns to jurisdictions
JURISDICTION_MAP = {
    "regjeringen.no": "Norway",
    "sysselmesteren.no": "Norway",
    "pst.no": "Norway",
    "government.se": "Sweden",
    "riksdagen.se": "Sweden",
    "government.is": "Iceland",
    "kremlin.ru": "Russia",
    "government.ru": "Russia",
    "arctic.gov": "USA",
    "state.gov": "USA",
    "defense.gov": "USA",
    "noaa.gov": "USA",
    "nsf.gov": "USA",
    "epa.gov": "USA",
    "energy.gov": "USA",
    "doi.gov": "USA",
    "faa.gov": "USA",
    "nasa.gov": "USA",
    "dni.gov": "USA",
    "federalregister.gov": "USA",
    "whitehouse": "USA",
    "bidenwhitehouse": "USA",
    "arctic-council.org": "Arctic Council",
    "oaarchive.arctic-council.org": "Arctic Council",
    "arcticportal.org": "Arctic Council",
}


class ManifestBuilder:
    """Parse .docx files with policy URLs into a structured manifest."""

    def __init__(self, source_dir: str, output_dir: str = "data/manifests"):
        self.source_dir = Path(source_dir)
        self.output_dir = Path(output_dir)

    def build(self) -> List[Dict[str, Any]]:
        """
        Parse all .docx files in source_dir and build a deduplicated manifest.

        Returns:
            List of manifest entries with url, title, jurisdiction, etc.
        """
        docx_files = sorted(self.source_dir.glob("*.docx"))
        if not docx_files:
            logger.warning(f"No .docx files found in {self.source_dir}")
            return []

        logger.info(f"Found {len(docx_files)} .docx files in {self.source_dir}")

        all_entries: List[Dict[str, Any]] = []
        seen_urls: set = set()

        for docx_path in docx_files:
            entries = self._parse_docx(docx_path)
            for entry in entries:
                normalized = self._normalize_url(entry["url"])
                if normalized not in seen_urls:
                    seen_urls.add(normalized)
                    entry["url"] = normalized
                    all_entries.append(entry)

        logger.info(
            f"Built manifest: {len(all_entries)} unique URLs from {len(docx_files)} files"
        )
        return all_entries

    def build_and_save(self, filename: str = "url_manifest.json") -> Path:
        """Build manifest and save to JSON file."""
        entries = self.build()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        output_path = self.output_dir / filename

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=2, ensure_ascii=False)

        logger.info(f"Manifest saved to {output_path} ({len(entries)} entries)")
        return output_path

    def _parse_docx(self, docx_path: Path) -> List[Dict[str, Any]]:
        """Extract URLs and surrounding context from a single .docx file."""
        if Document is None:
            raise ImportError("python-docx is required for .docx manifest building: pip install python-docx")
        doc = Document(str(docx_path))
        entries: List[Dict[str, Any]] = []
        current_section = ""
        current_jurisdiction = self._infer_jurisdiction_from_filename(docx_path.name)

        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue

            # Detect section headers for context
            style = para.style.name if para.style else ""
            if "Heading" in style or self._looks_like_header(text):
                current_section = text[:200]
                # Try to infer jurisdiction from section header
                section_jurisdiction = self._infer_jurisdiction_from_text(text)
                if section_jurisdiction:
                    current_jurisdiction = section_jurisdiction

            # Extract URLs from paragraph
            urls = URL_PATTERN.findall(text)
            for url in urls:
                url = url.rstrip(".,;:)")
                title = self._extract_title(text, url)
                entry = {
                    "url": url,
                    "title": title,
                    "jurisdiction": current_jurisdiction
                    or self._infer_jurisdiction_from_url(url),
                    "category": current_section,
                    "expected_format": self._guess_format(url),
                    "source_file": docx_path.name,
                }
                entries.append(entry)

        logger.info(f"Extracted {len(entries)} URLs from {docx_path.name}")
        return entries

    def _extract_title(self, paragraph_text: str, url: str) -> str:
        """Extract a title from the paragraph text surrounding the URL."""
        # Remove the URL itself from the text
        text = paragraph_text.replace(url, "").strip()
        # Remove leading numbering like "1.", "2.", "a)", etc.
        text = re.sub(r"^\d+[\.\)]\s*", "", text)
        text = re.sub(r"^[a-zA-Z][\.\)]\s*", "", text)
        # Truncate to a reasonable title length
        if len(text) > 300:
            text = text[:300] + "..."
        return text.strip() if text.strip() else urlparse(url).path.split("/")[-1]

    def _infer_jurisdiction_from_url(self, url: str) -> str:
        """Guess jurisdiction from the URL domain."""
        lower = url.lower()
        for pattern, jurisdiction in JURISDICTION_MAP.items():
            if pattern in lower:
                return jurisdiction
        return "International"

    def _infer_jurisdiction_from_filename(self, filename: str) -> Optional[str]:
        """Guess jurisdiction from the .docx filename."""
        lower = filename.lower()
        if "norway" in lower or "norwegian" in lower:
            return "Norway"
        if "sweden" in lower or "swedish" in lower:
            return "Sweden"
        if "iceland" in lower or "icelandic" in lower:
            return "Iceland"
        if "russia" in lower or "russian" in lower:
            return "Russia"
        if "usa" in lower or "u.s." in lower or "united states" in lower:
            return "USA"
        return None

    def _infer_jurisdiction_from_text(self, text: str) -> Optional[str]:
        """Infer jurisdiction from section header text."""
        lower = text.lower()
        mapping = {
            "norway": "Norway",
            "norwegian": "Norway",
            "sweden": "Sweden",
            "swedish": "Sweden",
            "iceland": "Iceland",
            "icelandic": "Iceland",
            "russia": "Russia",
            "russian": "Russia",
            "u.s.": "USA",
            "united states": "USA",
            "american": "USA",
            "arctic council": "Arctic Council",
            "nato": "NATO",
            "eu ": "EU",
            "european union": "EU",
            "nordic": "Nordic",
            "barents": "Nordic",
            "sámi": None,  # Don't override — Sámi is cross-jurisdiction
        }
        for keyword, jurisdiction in mapping.items():
            if keyword in lower and jurisdiction is not None:
                return jurisdiction
        return None

    def _guess_format(self, url: str) -> str:
        """Guess the document format from the URL."""
        lower = url.lower()
        if lower.endswith(".pdf"):
            return "pdf"
        if lower.endswith((".doc", ".docx")):
            return "docx"
        if lower.endswith((".xls", ".xlsx")):
            return "xlsx"
        if lower.endswith(".csv"):
            return "csv"
        return "html"

    def _normalize_url(self, url: str) -> str:
        """Normalize URL for deduplication."""
        url = url.rstrip("/")
        # Remove common tracking parameters
        url = re.sub(r"[?&](utm_\w+|ref|source|campaign)=[^&]*", "", url)
        return url

    def _looks_like_header(self, text: str) -> bool:
        """Heuristic check if text looks like a section header."""
        if len(text) > 200:
            return False
        # All-caps text longer than 5 chars
        if text.isupper() and len(text) > 5:
            return True
        # Starts with section markers
        if re.match(
            r"^(SECTION\s+\d+|[A-Z]\.\s+|PART\s+|CHAPTER\s+|\d+\.\s+[A-Z])", text
        ):
            return True
        return False
