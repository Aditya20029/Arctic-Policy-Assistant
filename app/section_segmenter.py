"""
Section segmenter for legal/policy documents.

Splits documents into structured sections by detecting headings
(numbered sections, all-caps titles, article markers) and returns
section objects with heading, text, section_path, and ordinal.

Used by ingest_curated.py to segment HTML/PDF documents before chunking.
"""

import re
from dataclasses import dataclass


@dataclass
class Section:
    """A document section with heading, body text, and metadata."""

    heading: str
    text: str
    section_path: str  # e.g. "Treaty > Article 5"
    ordinal: int  # 0-based position within the document


# ── Heading detection patterns ──────────────────────────────────────

# Numbered sections: "1.", "2.3", "10.", "101. Title"
_NUMBERED_RE = re.compile(r"^(\d{1,3})(?:\.(\d{1,3}))?\s*\.?\s+(.+)$")

# Article markers: "ARTICLE 1", "Article II", "SECTION 3"
_ARTICLE_RE = re.compile(
    r"^(ARTICLE|Article|SECTION|Section|CHAPTER|Chapter)\s+(\w+)\s*(.*)",
    re.IGNORECASE,
)

# All-caps headings (e.g. "INTRODUCTION", "RECOMMENDATIONS FOR THE ARCTIC COUNCIL")
_ALLCAPS_RE = re.compile(r"^[A-Z][A-Z\s\-:,&/()]+$")


def _detect_heading(line: str) -> tuple[int, str] | None:
    """
    Detect if a line is a heading. Returns (level, heading_text) or None.

    Level 1: Top-level (ARTICLE, all-caps single-word)
    Level 2: Numbered sections, multi-word all-caps
    Level 3: Sub-sections (e.g. "2.3 Title")
    """
    stripped = line.strip()
    if not stripped:
        return None

    # Reject lines that are too long to be headings (> 15 words)
    word_count = len(stripped.split())
    if word_count > 15:
        return None

    # Check article/section markers first
    m = _ARTICLE_RE.match(stripped)
    if m:
        marker = m.group(1).upper()
        number = m.group(2)
        rest = m.group(3).strip()
        heading_text = f"{marker} {number}"
        if rest:
            heading_text += f" {rest}"
        return (1, heading_text)

    # Check numbered sections: "1. Title", "2.3 Subtitle", "101. Title"
    m = _NUMBERED_RE.match(stripped)
    if m:
        m.group(1)
        minor = m.group(2)  # may be None
        m.group(3).strip()
        if minor:
            return (3, stripped)  # Sub-section like "2.3 Title"
        else:
            return (2, stripped)  # Section like "1. Title" or "101. Title"

    # Check all-caps headings (at least 2 chars, max 15 words)
    if _ALLCAPS_RE.match(stripped) and len(stripped) >= 2 and word_count <= 15:
        if word_count == 1:
            return (1, stripped)
        else:
            return (2, stripped)

    return None


def segment_document(text: str, doc_title: str = "") -> list[Section]:
    """
    Segment a document into sections based on heading detection.

    Returns a list of Section objects. If no headings are found,
    returns a single section with the full text.
    """
    lines = text.split("\n")
    sections: list[Section] = []
    current_heading = doc_title or "Untitled"
    current_lines: list[str] = []
    current_path = current_heading
    ordinal = 0

    for line in lines:
        heading_info = _detect_heading(line.strip())
        if heading_info is not None:
            # Save current section if it has content
            body = "\n".join(current_lines).strip()
            if (
                body or sections
            ):  # Don't create empty leading section unless we already have sections
                sections.append(
                    Section(
                        heading=current_heading,
                        text=body,
                        section_path=current_path,
                        ordinal=ordinal,
                    )
                )
                ordinal += 1

            # Start new section
            _level, heading_text = heading_info
            current_heading = heading_text
            current_path = (
                f"{doc_title} > {heading_text}" if doc_title else heading_text
            )
            current_lines = []
        else:
            current_lines.append(line)

    # Don't forget the last section
    body = "\n".join(current_lines).strip()
    if body or not sections:
        sections.append(
            Section(
                heading=current_heading,
                text=body,
                section_path=current_path,
                ordinal=ordinal,
            )
        )

    # If no headings were found, we get one section with doc_title
    # Filter out empty sections (except if it's the only one)
    if len(sections) > 1:
        sections = [s for s in sections if s.text.strip()]
        # Re-number ordinals after filtering
        for i, s in enumerate(sections):
            s.ordinal = i

    return sections


def build_fts_text(heading: str, section_path: str, body: str) -> str:
    """
    Build enriched FTS (full-text search) text by prepending heading
    and section_path to the body text.

    Avoids duplicating the heading when section_path == heading.
    """
    parts = []

    # Add section_path (which may include heading)
    if section_path:
        parts.append(section_path)

    # Add heading only if it's different from section_path
    if heading and heading != section_path and heading not in section_path:
        parts.append(heading)

    if body:
        parts.append(body)

    return " | ".join(parts) if parts else ""
