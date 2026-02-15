"""
Layer 1: Document Ingestion
7 format parsers that produce TextChunk lists.
Supported: PDF, HTML, DOCX, TXT, JSON, CSV, XML.
"""

import csv
import json
import logging
import os
import uuid
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Any

from models.schemas import TextChunk, DocumentMetadata

logger = logging.getLogger(__name__)


class IngestionPipeline:
    """Parse documents in 7 formats into lists of TextChunks."""

    def __init__(self, config=None):
        self.config = config
        self.chunk_size = config.chunk_size if config else 1500
        self.chunk_overlap = config.chunk_overlap if config else 200
        self.supported_formats = (
            config.supported_formats
            if config
            else [".pdf", ".html", ".docx", ".txt", ".json", ".csv", ".xml"]
        )

    # ── Main entry point ──────────────────────────────────────────────

    def parse(
        self, filepath: str, metadata: Optional[DocumentMetadata] = None
    ) -> List[TextChunk]:
        """
        Parse a document file into TextChunks.

        Args:
            filepath: Path to the document.
            metadata: Optional DocumentMetadata (provides doc_id).

        Returns:
            List of TextChunk objects.
        """
        ext = os.path.splitext(filepath)[1].lower()
        parser_map = {
            ".pdf": self._parse_pdf,
            ".html": self._parse_html,
            ".docx": self._parse_docx,
            ".txt": self._parse_txt,
            ".json": self._parse_json,
            ".csv": self._parse_csv,
            ".xml": self._parse_xml,
        }
        if ext not in parser_map:
            logger.warning("Unsupported format: %s", ext)
            return []
        try:
            raw_texts = parser_map[ext](filepath)
        except (FileNotFoundError, PermissionError, IsADirectoryError) as e:
            logger.error("File access error %s: %s", filepath, e)
            return []
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as e:
            logger.error("Content decode error %s: %s", filepath, e)
            return []
        except Exception as e:
            logger.error("Unexpected parse error %s: %s (%s)", filepath, e, type(e).__name__)
            return []
        doc_id = metadata.doc_id if metadata else str(uuid.uuid4())
        chunks = self._chunk_text(raw_texts, doc_id)
        return chunks

    # ── PDF parser ────────────────────────────────────────────────────

    def _parse_pdf(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []
        # Try pdfplumber first
        try:
            import pdfplumber

            with pdfplumber.open(filepath) as pdf:
                for i, page in enumerate(pdf.pages):
                    text = page.extract_text() or ""
                    if text.strip():
                        raw.append({"text": text, "page": i + 1, "section": None})
            if raw:
                return raw
        except ImportError:
            logger.warning("pdfplumber not installed, trying PyPDF2. Install: pip install pdfplumber")
        except Exception as e:
            logger.warning("pdfplumber failed on %s: %s — trying PyPDF2", filepath, e)

        # Fallback to PyPDF2
        try:
            from PyPDF2 import PdfReader

            reader = PdfReader(filepath)
            for i, page in enumerate(reader.pages):
                text = page.extract_text() or ""
                if text.strip():
                    raw.append({"text": text, "page": i + 1, "section": None})
            return raw
        except ImportError:
            logger.error("Neither pdfplumber nor PyPDF2 installed — PDF parsing unavailable. Install: pip install pdfplumber")
        except Exception as e:
            logger.warning("PyPDF2 failed on %s: %s", filepath, e)

        return raw

    # ── HTML parser ───────────────────────────────────────────────────

    def _parse_html(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []
        try:
            from bs4 import BeautifulSoup
        except ImportError:
            logger.error("beautifulsoup4 not installed — HTML parsing unavailable. Install: pip install beautifulsoup4")
            return raw

        try:
            with open(filepath, "r", encoding="utf-8", errors="replace") as fh:
                soup = BeautifulSoup(fh.read(), "html.parser")

            # Remove non-content tags
            for tag in soup.find_all(["script", "style", "nav", "footer"]):
                tag.decompose()

            # Prefer article > main > body
            content = soup.find("article") or soup.find("main") or soup.find("body") or soup
            paragraphs = content.find_all(["p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td"])

            for p in paragraphs:
                text = p.get_text(separator=" ", strip=True)
                if len(text) > 30:
                    raw.append({"text": text, "page": None, "section": None})

            # If no paragraphs found, fall back to full text
            if not raw:
                full = content.get_text(separator="\n", strip=True)
                if full.strip():
                    raw.append({"text": full, "page": None, "section": None})
        except Exception as e:
            logger.warning("HTML parse error %s: %s", filepath, e)

        return raw

    # ── DOCX parser ───────────────────────────────────────────────────

    def _parse_docx(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []
        try:
            from docx import Document
        except ImportError:
            logger.error("python-docx not installed — DOCX parsing unavailable. Install: pip install python-docx")
            return raw

        try:
            doc = Document(filepath)
            current_section: Optional[str] = None
            buffer: List[str] = []

            for para in doc.paragraphs:
                style_name = (para.style.name or "").lower() if para.style else ""
                text = para.text.strip()

                # Detect headings as section breaks
                if "heading" in style_name and text:
                    # Flush buffer for previous section
                    if buffer:
                        raw.append({
                            "text": "\n".join(buffer),
                            "page": None,
                            "section": current_section,
                        })
                        buffer = []
                    current_section = text
                elif text:
                    buffer.append(text)

            # Flush remaining buffer
            if buffer:
                raw.append({
                    "text": "\n".join(buffer),
                    "page": None,
                    "section": current_section,
                })
        except Exception as e:
            logger.warning("DOCX parse error %s: %s", filepath, e)

        return raw

    # ── TXT parser ────────────────────────────────────────────────────

    def _parse_txt(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []
        content = None

        # Try encodings in order
        for enc in ("utf-8", "latin-1"):
            try:
                with open(filepath, "r", encoding=enc) as fh:
                    content = fh.read()
                break
            except (UnicodeDecodeError, UnicodeError):
                continue

        if content is None:
            try:
                with open(filepath, "r", encoding="utf-8", errors="ignore") as fh:
                    content = fh.read()
            except Exception as e:
                logger.warning("TXT read error %s: %s", filepath, e)
                return raw

        # Split by double newlines into paragraphs
        paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
        for p in paragraphs:
            raw.append({"text": p, "page": None, "section": None})

        # If no double-newline splits, treat whole file as one block
        if not raw and content.strip():
            raw.append({"text": content.strip(), "page": None, "section": None})

        return raw

    # ── JSON parser ───────────────────────────────────────────────────

    def _parse_json(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []
        text_keys = ("text", "content", "body", "policy", "description")

        try:
            with open(filepath, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as e:
            logger.warning("JSON read error %s: %s", filepath, e)
            return raw

        def _extract_from_obj(obj: dict) -> None:
            for key in text_keys:
                if key in obj and isinstance(obj[key], str) and obj[key].strip():
                    raw.append({"text": obj[key].strip(), "page": None, "section": key})
                    return  # take first matching key

        if isinstance(data, dict):
            _extract_from_obj(data)
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    _extract_from_obj(item)

        return raw

    # ── CSV parser ────────────────────────────────────────────────────

    def _parse_csv(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []
        text_cols = ("text", "content", "policy")

        try:
            with open(filepath, "r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                if reader.fieldnames is None:
                    return raw
                # Find first matching text column
                target_col = None
                lower_map = {fn.lower(): fn for fn in reader.fieldnames}
                for tc in text_cols:
                    if tc in lower_map:
                        target_col = lower_map[tc]
                        break

                if target_col is None:
                    logger.warning("CSV %s has no text/content/policy column", filepath)
                    return raw

                for row in reader:
                    text = (row.get(target_col) or "").strip()
                    if text:
                        raw.append({"text": text, "page": None, "section": None})
        except Exception as e:
            logger.warning("CSV parse error %s: %s", filepath, e)

        return raw

    # ── XML parser ────────────────────────────────────────────────────

    def _parse_xml(self, filepath: str) -> List[Dict[str, Any]]:
        raw: List[Dict[str, Any]] = []

        try:
            tree = ET.parse(filepath)
            root = tree.getroot()
            texts: List[str] = []

            def _recurse(elem):
                if elem.text and elem.text.strip():
                    texts.append(elem.text.strip())
                if elem.tail and elem.tail.strip():
                    texts.append(elem.tail.strip())
                for child in elem:
                    _recurse(child)

            _recurse(root)

            if texts:
                combined = "\n".join(texts)
                raw.append({"text": combined, "page": None, "section": None})
        except Exception as e:
            logger.warning("XML parse error %s: %s", filepath, e)

        return raw

    # ── Chunking logic ────────────────────────────────────────────────

    def _chunk_text(
        self, raw_texts: List[Dict[str, Any]], doc_id: str
    ) -> List[TextChunk]:
        """
        Split raw parser output into sized TextChunks with overlap.

        Args:
            raw_texts: List of {"text": str, "page": int|None, "section": str|None}.
            doc_id: Document ID to assign to every chunk.

        Returns:
            List of TextChunk objects.
        """
        chunks: List[TextChunk] = []
        global_offset = 0

        for entry in raw_texts:
            text = entry["text"]
            page = entry.get("page")
            section = entry.get("section")

            if not text.strip():
                continue

            # If text fits in one chunk, emit directly
            if len(text) <= self.chunk_size:
                chunks.append(TextChunk(
                    doc_id=doc_id,
                    text=text,
                    page_number=page,
                    section_title=section,
                    char_start=global_offset,
                    char_end=global_offset + len(text),
                ))
                global_offset += len(text)
                continue

            # Need to split — try paragraph boundaries first
            pieces = self._split_into_pieces(text)
            merged = self._merge_pieces(pieces)

            for piece in merged:
                chunks.append(TextChunk(
                    doc_id=doc_id,
                    text=piece,
                    page_number=page,
                    section_title=section,
                    char_start=global_offset,
                    char_end=global_offset + len(piece),
                ))
                global_offset += len(piece)

        return chunks

    def _split_into_pieces(self, text: str) -> List[str]:
        """Split text first by paragraphs, then by sentences, then by hard limit."""
        # Split by paragraphs
        paragraphs = text.split("\n\n")
        pieces: List[str] = []

        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            if len(para) <= self.chunk_size:
                pieces.append(para)
            else:
                # Split by sentence boundaries
                sentences = self._split_sentences(para)
                for sent in sentences:
                    if len(sent) <= self.chunk_size:
                        pieces.append(sent)
                    else:
                        # Hard split at chunk_size
                        for i in range(0, len(sent), self.chunk_size - self.chunk_overlap):
                            pieces.append(sent[i : i + self.chunk_size])

        return pieces

    @staticmethod
    def _split_sentences(text: str) -> List[str]:
        """Split text on sentence boundaries ('. ')."""
        parts = text.split(". ")
        result: List[str] = []
        for i, part in enumerate(parts):
            if i < len(parts) - 1:
                result.append(part + ".")
            else:
                result.append(part)
        return [r.strip() for r in result if r.strip()]

    def _merge_pieces(self, pieces: List[str]) -> List[str]:
        """Merge small pieces up to chunk_size, adding overlap between chunks."""
        if not pieces:
            return []

        merged: List[str] = []
        current = ""

        for piece in pieces:
            candidate = (current + "\n\n" + piece).strip() if current else piece

            if len(candidate) <= self.chunk_size:
                current = candidate
            else:
                if current:
                    merged.append(current)
                # Start next chunk with overlap from end of previous
                if merged and self.chunk_overlap > 0:
                    overlap = merged[-1][-self.chunk_overlap :]
                    current = overlap + " " + piece
                    # If that alone exceeds chunk_size, just use piece
                    if len(current) > self.chunk_size:
                        current = piece
                else:
                    current = piece

        if current:
            merged.append(current)

        return merged
