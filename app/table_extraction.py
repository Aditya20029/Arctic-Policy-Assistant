"""
Phase 4.2: Table-Aware Ingestion

Extracts tables from PDF pages and converts them to structured markdown
so that tabular data survives the chunking pipeline. When tables are
detected, they are rendered as markdown tables and inserted into the
page text at the correct position.

Uses pdfplumber as an optional dependency for table detection.
Falls back to pypdf plain text extraction if pdfplumber is not installed.

Key functions:
  - extract_tables_from_pdf: Extract tables from PDF bytes/path
  - tables_to_markdown: Convert extracted tables to markdown format
  - merge_tables_into_text: Insert markdown tables into page text
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Union

log = logging.getLogger(__name__)

# ── Optional dependency ──
_HAS_PDFPLUMBER = False
try:
    import pdfplumber  # type: ignore

    _HAS_PDFPLUMBER = True
except ImportError:
    pdfplumber = None  # type: ignore


def is_table_extraction_available() -> bool:
    """Check if table extraction dependency (pdfplumber) is installed."""
    return _HAS_PDFPLUMBER


def _table_to_markdown(table: list[list[str | None]], caption: str = "") -> str:
    """Convert a 2D table (list of rows) to markdown format.

    Args:
        table: List of rows, each row is a list of cell values.
        caption: Optional caption for the table.

    Returns:
        Markdown-formatted table string.
    """
    if not table or not table[0]:
        return ""

    # Clean cells: replace None with empty string, strip whitespace
    cleaned = []
    for row in table:
        cleaned.append(
            [
                str(cell or "").strip().replace("|", "\\|").replace("\n", " ")
                for cell in row
            ]
        )

    if not cleaned:
        return ""

    # Use first row as header
    header = cleaned[0]
    n_cols = len(header)

    # Ensure all rows have the same number of columns
    for i, row in enumerate(cleaned):
        while len(row) < n_cols:
            row.append("")
        cleaned[i] = row[:n_cols]

    lines = []
    if caption:
        lines.append(f"**{caption}**")
        lines.append("")

    # Header row
    lines.append("| " + " | ".join(header) + " |")
    # Separator
    lines.append("| " + " | ".join("---" for _ in header) + " |")
    # Data rows
    for row in cleaned[1:]:
        lines.append("| " + " | ".join(row) + " |")

    return "\n".join(lines)


def extract_tables_from_pdf(
    source: Union[bytes, str, Path],
    max_pages: int = 80,
) -> dict[int, list[str]]:
    """Extract tables from PDF and return as markdown per page.

    Args:
        source: PDF as bytes, file path, or Path object.
        max_pages: Maximum pages to process.

    Returns:
        Dict mapping page_number (1-based) to list of markdown table strings.
    """
    if not _HAS_PDFPLUMBER:
        return {}

    tables_by_page: dict[int, list[str]] = {}

    try:
        if isinstance(source, bytes):
            pdf = pdfplumber.open(io.BytesIO(source))
        else:
            pdf = pdfplumber.open(str(source))
    except Exception as e:
        log.warning("Failed to open PDF with pdfplumber for table extraction: %s", e)
        return {}

    try:
        for i, page in enumerate(pdf.pages[:max_pages]):
            page_num = i + 1
            try:
                page_tables = page.extract_tables()
                if not page_tables:
                    continue

                md_tables = []
                for idx, table in enumerate(page_tables):
                    if not table or len(table) < 2:  # Need at least header + 1 data row
                        continue
                    md = _table_to_markdown(
                        table, caption=f"Table {idx + 1} (Page {page_num})"
                    )
                    if md:
                        md_tables.append(md)

                if md_tables:
                    tables_by_page[page_num] = md_tables
            except Exception as e:
                log.debug("Table extraction failed on page %d: %s", page_num, e)
                continue
    finally:
        pdf.close()

    if tables_by_page:
        total_tables = sum(len(v) for v in tables_by_page.values())
        log.info("Extracted %d tables from %d pages", total_tables, len(tables_by_page))

    return tables_by_page


def merge_tables_into_text(
    pages: list[tuple[int, str]],
    tables_by_page: dict[int, list[str]],
) -> list[tuple[int, str]]:
    """Merge extracted markdown tables into page text.

    For pages that have tables, appends the markdown tables after
    the existing page text. This ensures tabular data survives chunking.

    Args:
        pages: List of (page_number, text) from pypdf extraction.
        tables_by_page: Dict from extract_tables_from_pdf().

    Returns:
        Updated list of (page_number, text) with tables merged in.
    """
    if not tables_by_page:
        return pages

    {pn: text for pn, text in pages}
    merged = []

    # Process all existing pages
    for pn, text in pages:
        if pn in tables_by_page:
            table_md = "\n\n".join(tables_by_page[pn])
            # Append tables after existing text with a separator
            merged_text = text.rstrip() + "\n\n[TABLES]\n" + table_md + "\n[/TABLES]"
            merged.append((pn, merged_text))
        else:
            merged.append((pn, text))

    # Add pages that only have tables (no pypdf text, e.g., scanned table pages)
    existing_pages = {pn for pn, _ in pages}
    for pn, md_tables in tables_by_page.items():
        if pn not in existing_pages:
            table_md = "\n\n".join(md_tables)
            merged.append((pn, "[TABLES]\n" + table_md + "\n[/TABLES]"))

    # Sort by page number
    merged.sort(key=lambda x: x[0])
    return merged


def extract_and_merge_tables(
    source: Union[bytes, str, Path],
    pages: list[tuple[int, str]],
    max_pages: int = 80,
) -> list[tuple[int, str]]:
    """Convenience function: extract tables from PDF and merge into page text.

    Args:
        source: PDF as bytes, file path, or Path object.
        pages: Pre-extracted pages from pypdf as (page_num, text) list.
        max_pages: Maximum pages to process.

    Returns:
        Updated pages with tables merged in. Returns original pages if
        pdfplumber is not available or no tables are found.
    """
    if not is_table_extraction_available():
        return pages

    tables = extract_tables_from_pdf(source, max_pages=max_pages)
    if not tables:
        return pages

    return merge_tables_into_text(pages, tables)
