"""
Item 32: Footnote Handling & Multilingual Trust

Footnote Handling:
  - Detects and extracts footnotes from document text
  - Preserves footnote references in chunked text
  - Links footnotes back to their source locations

Multilingual Trust:
  - Language-aware trust scoring for non-English sources
  - Handles Nordic (Norwegian, Swedish, Danish, Finnish, Icelandic)
  - Handles Russian, Chinese, Japanese, Korean
  - Trust adjustments for machine-translated content
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


# ── Footnote Handling ──


@dataclass
class Footnote:
    """Extracted footnote from a document."""

    ref_number: int | str  # Footnote reference number or marker
    text: str  # Footnote text
    page_number: int | None = None
    source_id: str = ""

    def to_dict(self) -> dict:
        return {
            "ref": self.ref_number,
            "text": self.text,
            "page": self.page_number,
            "source_id": self.source_id,
        }


# Patterns for footnote detection
_FOOTNOTE_REF_RE = re.compile(r"\[(\d{1,3})\]")  # [1], [23], etc.
_FOOTNOTE_SUPERSCRIPT_RE = re.compile(r"(?<=[a-z.?!])\s*(\d{1,3})(?=\s+[A-Z])")  # Superscript-like numbers
_FOOTNOTE_BLOCK_RE = re.compile(
    r"^(?:\d{1,3}[\.\)]\s+|fn\.\s*\d+\s*[:\-]\s*|Note\s+\d+[:\-]\s*)",
    re.MULTILINE | re.IGNORECASE,
)


def extract_footnotes(text: str, source_id: str = "", page_number: int | None = None) -> list[Footnote]:
    """Extract footnotes from document text.

    Detects common footnote patterns:
    - [1] style references
    - Numbered footnote blocks at end of text
    - "fn." or "Note" prefixed footnotes

    Args:
        text: Document text (single page or full document).
        source_id: Source ID for attribution.
        page_number: Page number if known.

    Returns:
        List of extracted Footnote objects.
    """
    footnotes = []

    # Strategy 1: Look for a footnotes section (usually at the end)
    # Common markers: "Notes", "Footnotes", "References", "Endnotes"
    section_markers = [
        r"\n(?:NOTES|FOOTNOTES|REFERENCES|ENDNOTES)\s*\n",
        r"\n-{3,}\s*\n",  # Horizontal rule separator
    ]

    footnote_section = ""
    for marker in section_markers:
        match = re.search(marker, text, re.IGNORECASE)
        if match:
            footnote_section = text[match.end() :]
            break

    # Extract numbered footnotes from the section
    if footnote_section:
        # Pattern: "1. Text..." or "1) Text..." or "[1] Text..."
        fn_pattern = re.compile(
            r"(?:^|\n)\s*(?:\[?(\d{1,3})\]?[\.\)]\s+)(.+?)(?=\n\s*(?:\[?\d{1,3}\]?[\.\)]|$))", re.DOTALL
        )
        for match in fn_pattern.finditer(footnote_section):
            ref_num = int(match.group(1))
            fn_text = match.group(2).strip()
            if len(fn_text) >= 10:  # Min footnote length
                footnotes.append(
                    Footnote(
                        ref_number=ref_num,
                        text=fn_text,
                        page_number=page_number,
                        source_id=source_id,
                    )
                )

    # Strategy 2: Inline [N] references that expand later
    if not footnotes:
        # Find all [N] references
        refs = set(int(m.group(1)) for m in _FOOTNOTE_REF_RE.finditer(text))
        for ref in sorted(refs):
            # Look for expanded text: "N. ..." or "[N] ..."
            expanded = re.search(
                rf"(?:^|\n)\s*\[?{ref}\]?[\.\)]\s+(.{{20,300}})",
                text,
            )
            if expanded:
                footnotes.append(
                    Footnote(
                        ref_number=ref,
                        text=expanded.group(1).strip(),
                        page_number=page_number,
                        source_id=source_id,
                    )
                )

    return footnotes


def preserve_footnote_refs(text: str) -> str:
    """Preserve footnote references during text processing.

    Replaces [N] footnote markers with a preserved format that
    survives text sanitization and chunking.

    Args:
        text: Raw document text.

    Returns:
        Text with preserved footnote markers.
    """
    # Replace [N] with a safe marker
    return _FOOTNOTE_REF_RE.sub(r"[FN:\1]", text)


def restore_footnote_refs(text: str) -> str:
    """Restore footnote references after processing.

    Converts preserved [FN:N] markers back to [N] format.
    """
    return re.sub(r"\[FN:(\d+)\]", r"[\1]", text)


# ── Multilingual Trust ──

# Language trust levels: how much we trust content in each language
# for Arctic policy analysis (English is primary analysis language)
LANGUAGE_TRUST: dict[str, float] = {
    "en": 1.0,  # English — primary analysis language
    "no": 0.85,  # Norwegian — Arctic state official language
    "sv": 0.85,  # Swedish — Arctic state
    "da": 0.85,  # Danish — Arctic state (incl. Greenland)
    "fi": 0.85,  # Finnish — Arctic state
    "is": 0.80,  # Icelandic — Arctic state
    "ru": 0.75,  # Russian — major Arctic state, but translation risk
    "zh": 0.65,  # Chinese — machine translation more lossy
    "ja": 0.65,  # Japanese — machine translation
    "ko": 0.65,  # Korean — machine translation
    "fr": 0.80,  # French — common in Canadian Arctic policy
    "de": 0.80,  # German — EU Arctic policy
    "sa": 0.80,  # Sami languages — indigenous Arctic language
}

# Translation quality penalties
_TRANSLATION_PENALTY: dict[str, float] = {
    "professional": 0.0,  # Professional human translation
    "official": 0.02,  # Official government translation
    "machine_reviewed": 0.05,  # Machine translation with human review
    "machine": 0.15,  # Machine translation (MT) only
    "unknown": 0.10,  # Translation method unknown
}


@dataclass
class MultilingualTrustScore:
    """Trust score for a multilingual source."""

    source_language: str
    target_language: str = "en"
    language_trust: float = 0.5
    translation_type: str = "unknown"
    translation_penalty: float = 0.0
    effective_trust: float = 0.5

    def to_dict(self) -> dict:
        return {
            "source_language": self.source_language,
            "language_trust": round(self.language_trust, 2),
            "translation_type": self.translation_type,
            "translation_penalty": round(self.translation_penalty, 2),
            "effective_trust": round(self.effective_trust, 2),
        }


def compute_multilingual_trust(
    source_language: str,
    translation_type: str = "unknown",
    is_original_language: bool = False,
) -> MultilingualTrustScore:
    """Compute trust score for a multilingual source.

    Args:
        source_language: ISO 639-1 language code of the source.
        translation_type: How the content was translated to English.
        is_original_language: True if we're reading the source in its original language.

    Returns:
        MultilingualTrustScore with effective trust level.
    """
    lang_code = source_language.lower().strip()[:2]
    base_trust = LANGUAGE_TRUST.get(lang_code, 0.50)

    if is_original_language or lang_code == "en":
        # No translation penalty — reading in original language
        penalty = 0.0
        trans_type = "none"
    else:
        penalty = _TRANSLATION_PENALTY.get(translation_type, 0.10)
        trans_type = translation_type

    effective = max(0.0, base_trust - penalty)

    return MultilingualTrustScore(
        source_language=lang_code,
        language_trust=base_trust,
        translation_type=trans_type,
        translation_penalty=penalty,
        effective_trust=effective,
    )


def adjust_confidence_for_language(
    confidence: float,
    source_language: str,
    translation_type: str = "unknown",
) -> float:
    """Adjust a confidence score based on source language trust.

    Non-English sources that required translation have slightly
    reduced confidence to account for translation fidelity risk.

    Args:
        confidence: Original confidence score (0.0-1.0).
        source_language: ISO 639-1 language code.
        translation_type: How the content was translated.

    Returns:
        Adjusted confidence (may be slightly lower for translated content).
    """
    if source_language.lower().strip()[:2] == "en":
        return confidence  # No adjustment for English

    trust = compute_multilingual_trust(source_language, translation_type)
    # Blend original confidence with language trust factor
    adjustment = trust.effective_trust / 1.0  # Normalize
    return confidence * (0.8 + 0.2 * adjustment)  # At most 20% reduction
