"""
Ingest local files (PDF, DOCX, TXT, HTML) from a directory into curated.db.

Reuses chunking and classification logic from ingest_curated.py.
Tags sources with tier='local'.

Usage:
    python scripts/ingest_local_files.py                  # incremental
    python scripts/ingest_local_files.py --full            # re-ingest all local files
    python scripts/ingest_local_files.py --dir /path/to    # custom directory
"""

import argparse
import datetime
import hashlib
import json
import logging
import os
import sqlite3
import sys

log = logging.getLogger(__name__)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pypdf import PdfReader

from app.config import CURATED_DB_PATH
from app.text_utils import sanitize_text, is_garbled
from app.section_segmenter import segment_document
from app.ocr import is_ocr_available, ocr_pdf_pages, needs_ocr
from app.table_extraction import extract_and_merge_tables

# Import shared helpers from ingest_curated
from scripts.ingest_curated import (
    _chunk_text,
    _detect_source_country,
    _classify_doc_type,
    _classify_instrument,
    _content_hash,
    _store_parent_and_children,
    PARENT_MAX_CHARS,
    PARENT_OVERLAP_CHARS,
)

DEFAULT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "docx",
)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".html", ".htm"}


def _local_source_id(filepath: str) -> str:
    """Stable source ID from file path (relative to project)."""
    h = hashlib.sha256(filepath.encode("utf-8")).hexdigest()[:10]
    return f"L{h}"


def _extract_pdf(filepath: str) -> tuple[str, str]:
    """Extract text and title from a PDF file.

    Phase 4.1: If pypdf extracts little/no text from pages (image-only PDF),
    falls back to OCR via pytesseract + pdf2image when available.
    """
    with open(filepath, "rb") as f:
        reader = PdfReader(f)
        title = ""
        if reader.metadata and reader.metadata.title:
            title = sanitize_text(str(reader.metadata.title).strip()[:200])

        pages = []
        for i, page in enumerate(reader.pages[:120], start=1):
            page_text = sanitize_text(page.extract_text() or "")
            if page_text and not is_garbled(page_text):
                pages.append((i, page_text))

    # Phase 4.1: OCR fallback for image-only pages
    ocr_used = False
    if is_ocr_available():
        # Check if most pages produced little/no text (image-only PDF)
        total_pages_in_pdf = min(120, len(reader.pages)) if "reader" in dir() else 120
        ocr_needed_count = (
            sum(1 for _, t in pages if needs_ocr(t)) if pages else total_pages_in_pdf
        )
        empty_pages = total_pages_in_pdf - len(pages)

        if empty_pages > total_pages_in_pdf * 0.5 or (
            pages and ocr_needed_count > len(pages) * 0.5
        ):
            log.info(
                "  OCR fallback: %d/%d pages empty/garbled, running OCR on %s",
                empty_pages + ocr_needed_count,
                total_pages_in_pdf,
                os.path.basename(filepath),
            )
            ocr_pages = ocr_pdf_pages(filepath, max_pages=120, pypdf_texts=pages)
            if ocr_pages:
                pages = [
                    (pn, sanitize_text(t))
                    for pn, t in ocr_pages
                    if t.strip() and not is_garbled(t)
                ]
                ocr_used = True

    # Phase 4.2: Table-aware extraction
    pages = extract_and_merge_tables(filepath, pages, max_pages=120)

    if not title and pages:
        first_line = pages[0][1].strip().split("\n")[0].strip()
        if 5 < len(first_line) < 200:
            title = sanitize_text(first_line)

    # Also derive title from filename if PDF metadata is empty
    if not title:
        basename = os.path.splitext(os.path.basename(filepath))[0]
        title = basename.replace("_", " ").replace("-", " ").strip()

    full_text = "\n\n".join(text for _, text in pages)
    if ocr_used:
        log.info(
            "  OCR extracted %d pages from %s", len(pages), os.path.basename(filepath)
        )
    return full_text, title


def _extract_docx(filepath: str) -> tuple[str, str]:
    """Extract text and title from a DOCX file."""
    try:
        from docx import Document
    except ImportError:
        print(f"  SKIP {filepath} — python-docx not installed")
        return "", ""

    doc = Document(filepath)
    paragraphs = [sanitize_text(p.text) for p in doc.paragraphs if p.text.strip()]
    title = paragraphs[0][:200] if paragraphs else ""

    # Override with filename-based title if first paragraph is too long
    if len(title) > 100:
        basename = os.path.splitext(os.path.basename(filepath))[0]
        title = basename.replace("_", " ").replace("-", " ").strip()

    return "\n\n".join(paragraphs), title


def _extract_txt(filepath: str) -> tuple[str, str]:
    """Extract text and title from a plain text file."""
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        text = sanitize_text(f.read())
    title = text.strip().split("\n")[0].strip()[:200] if text else ""
    if not title:
        basename = os.path.splitext(os.path.basename(filepath))[0]
        title = basename.replace("_", " ").replace("-", " ").strip()
    return text, title


def _extract_html(filepath: str) -> tuple[str, str]:
    """Extract text and title from an HTML file."""
    from bs4 import BeautifulSoup

    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        html = f.read()
    soup = BeautifulSoup(html, "html.parser")
    title_tag = soup.find("title")
    title = (title_tag.get_text(strip=True) if title_tag else "") or ""
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = sanitize_text(soup.get_text(" ", strip=True))
    if not title:
        basename = os.path.splitext(os.path.basename(filepath))[0]
        title = basename.replace("_", " ").replace("-", " ").strip()
    return text, title


EXTRACTORS = {
    ".pdf": _extract_pdf,
    ".docx": _extract_docx,
    ".txt": _extract_txt,
    ".html": _extract_html,
    ".htm": _extract_html,
}


def ingest_local(db_path: str, local_dir: str, full: bool = False, tier: str = "local"):
    """Ingest all supported files from local_dir into the database."""
    if not os.path.isdir(local_dir):
        print(f"Directory not found: {local_dir}")
        return

    con = sqlite3.connect(db_path)
    cur = con.cursor()

    # Get existing local sources for incremental mode (URL → content_hash)
    existing: dict[str, str] = {}
    if not full:
        try:
            existing = {
                r[0]: (r[1] or "")
                for r in cur.execute(
                    "SELECT canonical_url, content_hash FROM sources WHERE tier = 'local'"
                ).fetchall()
                if r[0]
            }
        except Exception as e:
            log.warning("Failed to query existing local sources from DB: %s", e)

    files = []
    # Walk subdirectories recursively to find all supported files
    for dirpath, _dirnames, filenames in os.walk(local_dir):
        for fname in sorted(filenames):
            ext = os.path.splitext(fname)[1].lower()
            if ext in SUPPORTED_EXTENSIONS:
                fpath = os.path.join(dirpath, fname)
                file_url = f"file://{fpath}"
                if not full and file_url in existing:
                    # Check if file content changed via hash comparison
                    try:
                        with open(fpath, "rb") as _fh:
                            _file_hash = hashlib.sha256(_fh.read()).hexdigest()[:16]
                        if _file_hash == existing[file_url]:
                            continue  # unchanged — skip
                    except Exception:
                        continue  # can't read — skip
                files.append((fpath, fname, ext, file_url))

    if not files:
        print(
            f"No new files to ingest in {local_dir} ({len(existing)} already ingested)"
        )
        con.close()
        return

    print(
        f"Local ingest: {len(files)} files to process ({len(existing)} already ingested)"
    )

    ingested = 0
    skipped = 0

    for fpath, fname, ext, file_url in files:
        try:
            extractor = EXTRACTORS[ext]
            text, title = extractor(fpath)
            # Begin explicit transaction — all-or-nothing per file
            cur.execute("BEGIN")

            if not text or len(text) < 100:
                con.rollback()
                print(f"  SKIP {fname} — too short ({len(text)} chars)")
                skipped += 1
                continue

            source_id = _local_source_id(fpath)
            fetched_at = datetime.datetime.now(datetime.UTC).isoformat()
            c_hash = _content_hash(text)
            content_preview = text[:2000]

            # Detect metadata
            country = _detect_source_country(file_url, title=title)
            doc_type = _classify_doc_type(title, file_url)
            instrument = _classify_instrument(title, file_url, content_preview)

            # Derive country from parent folder name if not detected from content
            if not country:
                parent_folder = os.path.basename(os.path.dirname(fpath))
                _folder_country_map = {
                    "US": "US",
                    "USA": "US",
                    "Norway": "Norway",
                    "Russia": "Russia",
                    "Canada": "Canada",
                    "Sweden": "Sweden",
                    "Finland": "Finland",
                    "Iceland": "Iceland",
                    "Denmark": "Denmark",
                    "Greenland": "Denmark",
                    "China": "China",
                    "UK": "UK",
                    "Japan": "Japan",
                    "South_Korea": "South Korea",
                    "India": "India",
                }
                country = _folder_country_map.get(parent_folder, country)

            cur.execute(
                "INSERT INTO sources"
                "(source_id, title, canonical_url, tier, fetched_at, country, "
                "content_hash, last_checked, doc_type, instrument) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(source_id) DO UPDATE SET "
                "title=excluded.title, canonical_url=excluded.canonical_url, "
                "content_hash=excluded.content_hash, last_checked=excluded.last_checked, "
                "doc_type=excluded.doc_type, instrument=excluded.instrument",
                (
                    source_id,
                    title,
                    file_url,
                    tier,
                    fetched_at,
                    country,
                    c_hash,
                    fetched_at,
                    doc_type,
                    instrument,
                ),
            )

            # Segment and chunk
            doc_sections = segment_document(text, title)
            parent_idx = 0
            chunk_count = 0
            for sec in doc_sections:
                for parent_text in _chunk_text(
                    sec.text,
                    max_chars=PARENT_MAX_CHARS,
                    overlap_chars=PARENT_OVERLAP_CHARS,
                ):
                    parent_idx += 1
                    parent_id = f"{source_id}:C{parent_idx}"
                    n = _store_parent_and_children(
                        cur,
                        source_id,
                        parent_id,
                        parent_text,
                        json.dumps({"type": ext.lstrip("."), "file": fname}),
                        section_path=sec.section_path,
                        heading=sec.heading,
                        ordinal_in_section=sec.ordinal,
                    )
                    chunk_count += n

            con.commit()
            ingested += 1
            print(
                f"  [{ingested}] {fname} — {chunk_count} chunks, "
                f"country={country}, doc_type={doc_type}, instrument={instrument}"
            )

        except Exception as e:
            # Rollback partial writes for this file — prevents orphaned chunks/sources
            try:
                con.rollback()
            except Exception:
                pass
            skipped += 1
            print(f"  SKIP {fname} — {type(e).__name__}: {e}")

    con.close()
    print(f"\nDone: {ingested} files ingested, {skipped} skipped")


def main():
    parser = argparse.ArgumentParser(description="Ingest local files into curated.db")
    parser.add_argument("--full", action="store_true", help="Re-ingest all local files")
    parser.add_argument("--dir", default=DEFAULT_DIR, help="Directory to scan")
    parser.add_argument(
        "--tier", default="local", help="Source tier (local, curated, web)"
    )
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found. Run init_db.py first.")
        raise SystemExit(1)

    ingest_local(CURATED_DB_PATH, args.dir, full=args.full, tier=args.tier)


if __name__ == "__main__":
    main()
