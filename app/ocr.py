"""
Phase 4.1: OCR Pipeline for Image-Only PDFs

Provides OCR fallback for PDF pages that contain no extractable text
(scanned documents / image-only PDFs). Uses pytesseract + pdf2image
as optional dependencies — gracefully degrades if not installed.

Usage in ingestion scripts:
    from app.ocr import ocr_pdf_pages, is_ocr_available

    if is_ocr_available():
        pages = ocr_pdf_pages(pdf_bytes_or_path, max_pages=80)
    else:
        # fall back to pypdf text extraction
        ...
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Union

log = logging.getLogger(__name__)

# ── Optional dependency detection ──
_HAS_TESSERACT = False
_HAS_PDF2IMAGE = False

try:
    import pytesseract  # type: ignore

    _HAS_TESSERACT = True
except ImportError:
    pytesseract = None  # type: ignore

try:
    from pdf2image import convert_from_bytes, convert_from_path  # type: ignore

    _HAS_PDF2IMAGE = True
except ImportError:
    convert_from_bytes = None  # type: ignore
    convert_from_path = None  # type: ignore


def is_ocr_available() -> bool:
    """Check if OCR dependencies are installed."""
    return _HAS_TESSERACT and _HAS_PDF2IMAGE


def _ocr_image(image, lang: str = "eng") -> str:
    """Run OCR on a single PIL Image, returning extracted text."""
    if not _HAS_TESSERACT:
        return ""
    try:
        text = pytesseract.image_to_string(image, lang=lang, config="--psm 6")
        return text.strip()
    except Exception as e:
        log.warning("OCR failed on image: %s", e)
        return ""


def needs_ocr(page_text: str, min_chars: int = 50) -> bool:
    """Determine if a PDF page likely needs OCR.

    Returns True if the text extracted by pypdf is empty, too short, or
    dominated by non-alphabetic noise — any of which suggests the page is
    scanned/image-based or has broken text extraction.

    Thresholds:
        - min_chars: short "text" (≤50 chars) is treated as no-text (was 30,
          but legal docs rarely have meaningful single-sentence pages; the
          cost of a false OCR run beats keeping a TOC fragment).
        - 0.5 alpha ratio: stricter than the old 0.3 — broken extraction on
          legal PDFs commonly produces 25–45% alpha with the rest being
          positioning glyphs and artifacts, which the old cutoff accepted.
    """
    if not page_text:
        return True
    cleaned = page_text.strip()
    if len(cleaned) < min_chars:
        return True
    alpha_count = sum(1 for c in cleaned if c.isalpha())
    if alpha_count / len(cleaned) < 0.5:
        return True
    return False


def ocr_pdf_pages(
    source: Union[bytes, str, Path],
    max_pages: int = 80,
    lang: str = "eng",
    dpi: int = 300,
    pypdf_texts: list[tuple[int, str]] | None = None,
) -> list[tuple[int, str]]:
    """Extract text from PDF pages using OCR, falling back only for pages that need it.

    If pypdf_texts is provided (list of (page_num, text) from pypdf extraction),
    only pages flagged by needs_ocr() will be OCR'd. Other pages keep their pypdf text.

    Args:
        source: PDF file as bytes, filepath string, or Path.
        max_pages: Maximum pages to process.
        lang: Tesseract language code (default: English).
        dpi: Resolution for PDF-to-image conversion.
        pypdf_texts: Optional pre-extracted text from pypdf, indexed by page number.

    Returns:
        List of (page_number, text) tuples. Page numbers are 1-based.
    """
    if not is_ocr_available():
        log.warning(
            "OCR requested but dependencies not installed (pytesseract, pdf2image)"
        )
        return pypdf_texts or []

    # Convert PDF to images
    try:
        if isinstance(source, bytes):
            images = convert_from_bytes(
                source,
                dpi=dpi,
                first_page=1,
                last_page=max_pages,
                fmt="jpeg",
                thread_count=2,
            )
        else:
            images = convert_from_path(
                str(source),
                dpi=dpi,
                first_page=1,
                last_page=max_pages,
                fmt="jpeg",
                thread_count=2,
            )
    except Exception as e:
        log.error("Failed to convert PDF to images for OCR: %s", e)
        return pypdf_texts or []

    # Build lookup of existing pypdf text by page number
    pypdf_lookup: dict[int, str] = {}
    if pypdf_texts:
        for page_num, text in pypdf_texts:
            pypdf_lookup[page_num] = text

    results: list[tuple[int, str]] = []
    ocr_count = 0

    for idx, image in enumerate(images):
        page_num = idx + 1
        existing_text = pypdf_lookup.get(page_num, "")

        if needs_ocr(existing_text):
            # This page needs OCR
            ocr_text = _ocr_image(image, lang=lang)
            if ocr_text:
                results.append((page_num, ocr_text))
                ocr_count += 1
            elif existing_text.strip():
                # OCR didn't produce anything better, keep pypdf text
                results.append((page_num, existing_text))
        else:
            # pypdf text is sufficient, keep it
            results.append((page_num, existing_text))

    if ocr_count > 0:
        log.info("OCR processed %d/%d pages for PDF", ocr_count, len(images))

    return results


def ocr_pdf_bytes(
    data: bytes,
    max_pages: int = 80,
    lang: str = "eng",
    dpi: int = 300,
) -> list[tuple[int, str]]:
    """Convenience wrapper: OCR all pages of a PDF given as bytes.

    Unlike ocr_pdf_pages(), this does not use pypdf pre-extraction.
    Every page is OCR'd. Use when you know the PDF is fully image-based.

    Returns:
        List of (page_number, text) tuples.
    """
    if not is_ocr_available():
        log.warning("OCR requested but dependencies not installed")
        return []

    try:
        images = convert_from_bytes(
            data,
            dpi=dpi,
            first_page=1,
            last_page=max_pages,
            fmt="jpeg",
            thread_count=2,
        )
    except Exception as e:
        log.error("Failed to convert PDF bytes to images: %s", e)
        return []

    results = []
    for idx, image in enumerate(images):
        text = _ocr_image(image, lang=lang)
        if text:
            results.append((idx + 1, text))

    log.info("OCR extracted text from %d/%d pages", len(results), len(images))
    return results
