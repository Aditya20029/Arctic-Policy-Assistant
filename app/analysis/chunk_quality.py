"""Chunk quality filter — removes low-quality chunks before answer generation.

Filters out chunks that are:
- Pure metadata (login forms, navigation, cookie notices)
- Tables of contents or bibliographic references only
- Too short to contain substantive content
- Garbled text (OCR artifacts, encoding errors)
"""

import re
import logging

log = logging.getLogger(__name__)

# Patterns indicating non-content chunks
_METADATA_PATTERNS = [
    re.compile(
        r"^(log\s*in|sign\s*in|email\s*address|password|subscribe|cookie)", re.I
    ),
    re.compile(
        r"^(table of contents|contents|index|bibliography|references cited)\s*$",
        re.I | re.M,
    ),
    re.compile(r"^(skip to|jump to|navigate to|menu|breadcrumb)", re.I),
    re.compile(r"(accept\s*cookies|privacy\s*policy|terms\s*of\s*(use|service))", re.I),
    re.compile(r"^\d+\.\s*\.\.\.\s*\d+\s*$", re.M),  # TOC page numbers: "1. ... 3"
]

# Minimum quality thresholds
_MIN_WORDS = 15
_MIN_SENTENCES = 1  # At least one sentence-ending period
_MAX_SPECIAL_CHAR_RATIO = 0.30  # If >30% special chars, likely garbled


def is_low_quality_chunk(text: str) -> tuple[bool, str]:
    """Check if a chunk is low-quality content.

    Returns:
        (is_low_quality: bool, reason: str)
    """
    if not text or not text.strip():
        return True, "empty"

    stripped = text.strip()

    # Too short
    word_count = len(stripped.split())
    if word_count < _MIN_WORDS:
        return True, f"too_short ({word_count} words)"

    # No sentences (just fragments or headers)
    if ". " not in stripped and not stripped.endswith("."):
        # Allow lists and bullet points
        if "\n" not in stripped and word_count < 30:
            return True, "no_sentences"

    # Metadata patterns
    for pat in _METADATA_PATTERNS:
        if pat.search(stripped[:200]):
            return True, "metadata"

    # Special character ratio
    alpha_count = sum(1 for c in stripped if c.isalpha())
    if alpha_count == 0:
        return True, "no_alpha"
    special = len(stripped) - alpha_count - stripped.count(" ")
    if special / len(stripped) > _MAX_SPECIAL_CHAR_RATIO:
        return True, "garbled"

    return False, ""


def filter_chunks(chunks: list, min_quality: bool = True) -> tuple[list, int]:
    """Filter low-quality chunks from a list.

    Args:
        chunks: list of Chunk objects (must have .text attribute)
        min_quality: if True, apply quality filter

    Returns:
        (filtered_chunks, removed_count)
    """
    if not min_quality or not chunks:
        return chunks, 0

    filtered = []
    removed = 0
    for chunk in chunks:
        text = getattr(chunk, "text", "")
        is_bad, reason = is_low_quality_chunk(text)
        if is_bad:
            removed += 1
            log.debug("Filtered chunk %s: %s", getattr(chunk, "chunk_id", "?"), reason)
        else:
            filtered.append(chunk)

    if removed > 0:
        log.info(
            "Chunk quality filter: removed %d/%d chunks",
            removed,
            removed + len(filtered),
        )

    return filtered, removed
