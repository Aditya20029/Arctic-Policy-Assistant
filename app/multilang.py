"""
Multi-Language Source Ingestion.

Detects language of text chunks, provides metadata for non-English content,
and supports translation-ready tagging. Uses heuristic detection (no external
ML libs required) for the 8 Arctic nation languages.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# ── Language profiles (character/word patterns) ──────────────────────

# Common stop words per Arctic language for heuristic detection
_STOP_WORDS: dict[str, set[str]] = {
    "en": {
        "the",
        "and",
        "of",
        "to",
        "in",
        "is",
        "for",
        "that",
        "with",
        "on",
        "as",
        "are",
        "by",
        "this",
        "an",
        "be",
        "or",
        "from",
        "at",
        "was",
        "not",
        "but",
        "have",
        "has",
    },
    "ru": {
        "и",
        "в",
        "на",
        "с",
        "что",
        "не",
        "по",
        "для",
        "как",
        "из",
        "это",
        "от",
        "но",
        "за",
        "все",
        "его",
        "она",
        "они",
        "так",
        "было",
        "бы",
        "быть",
        "уже",
    },
    "no": {
        "og",
        "i",
        "er",
        "det",
        "en",
        "for",
        "av",
        "på",
        "som",
        "med",
        "til",
        "den",
        "har",
        "at",
        "ikke",
        "fra",
        "om",
        "vi",
        "kan",
        "var",
        "de",
        "skal",
    },
    "da": {
        "og",
        "i",
        "er",
        "det",
        "en",
        "for",
        "af",
        "på",
        "som",
        "med",
        "til",
        "den",
        "har",
        "at",
        "ikke",
        "fra",
        "om",
        "vi",
        "kan",
        "var",
        "de",
        "skal",
    },
    "sv": {
        "och",
        "i",
        "att",
        "en",
        "det",
        "som",
        "för",
        "av",
        "med",
        "den",
        "har",
        "på",
        "är",
        "till",
        "var",
        "från",
        "om",
        "inte",
        "kan",
        "ett",
        "vi",
    },
    "fi": {
        "ja",
        "on",
        "ei",
        "se",
        "että",
        "kun",
        "tai",
        "niin",
        "mutta",
        "oli",
        "ovat",
        "ole",
        "hän",
        "tämä",
        "kuin",
        "myös",
        "nyt",
        "voi",
        "sen",
        "olla",
        "jos",
    },
    "is": {
        "og",
        "er",
        "að",
        "í",
        "sem",
        "en",
        "um",
        "til",
        "var",
        "við",
        "það",
        "ekki",
        "með",
        "hafa",
        "frá",
        "hún",
        "hann",
        "vera",
        "þetta",
    },
}

# Character-based detection for Cyrillic (Russian)
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
# Nordic special chars
_NORDIC_CHARS = re.compile(r"[æøåÆØÅ]")
_SWEDISH_CHARS = re.compile(r"[åäöÅÄÖ]")
_FINNISH_CHARS = re.compile(r"[äöÄÖ]")
_ICELANDIC_CHARS = re.compile(r"[ðþÐÞ]")

# Supported languages
SUPPORTED_LANGUAGES = {
    "en": "English",
    "ru": "Russian",
    "no": "Norwegian",
    "da": "Danish",
    "sv": "Swedish",
    "fi": "Finnish",
    "is": "Icelandic",
}


@dataclass
class LanguageDetection:
    """Language detection result for a text segment."""

    language: str  # ISO 639-1 code
    language_name: str
    confidence: float  # 0-1
    is_english: bool
    char_indicators: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "language": self.language,
            "language_name": self.language_name,
            "confidence": round(self.confidence, 3),
            "is_english": self.is_english,
            "char_indicators": self.char_indicators,
        }


@dataclass
class IngestionReport:
    """Report on multi-language ingestion analysis."""

    total_chunks: int = 0
    by_language: dict = field(default_factory=dict)
    non_english_count: int = 0
    non_english_ratio: float = 0.0
    language_details: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "total_chunks": self.total_chunks,
            "by_language": self.by_language,
            "non_english_count": self.non_english_count,
            "non_english_ratio": round(self.non_english_ratio, 3),
            "language_details": self.language_details[:50],
        }


# ── Detection logic ──────────────────────────────────────────────────


def detect_language(text: str) -> LanguageDetection:
    """Detect the language of a text segment using heuristic analysis.

    Uses character patterns + stop word frequency for Arctic languages.
    """
    if not text or len(text.strip()) < 10:
        return LanguageDetection("en", "English", 0.5, True)

    text_lower = text.lower()
    words = re.findall(r"\b\w+\b", text_lower)
    indicators: list[str] = []

    # 1. Character-based detection (highest confidence)
    cyrillic_count = len(_CYRILLIC_RE.findall(text))
    if cyrillic_count > len(text) * 0.2:
        indicators.append("Cyrillic characters")
        return LanguageDetection("ru", "Russian", 0.95, False, indicators)

    if _ICELANDIC_CHARS.search(text):
        indicators.append("Icelandic special characters (ð, þ)")
        # Could be Icelandic
        ic_stops = sum(1 for w in words if w in _STOP_WORDS["is"])
        if ic_stops >= 2:
            return LanguageDetection("is", "Icelandic", 0.85, False, indicators)

    nordic_chars = len(_NORDIC_CHARS.findall(text))
    swedish_chars = len(_SWEDISH_CHARS.findall(text))
    finnish_chars = len(_FINNISH_CHARS.findall(text))

    # 2. Stop word frequency analysis
    scores: dict[str, float] = {}
    for lang, stops in _STOP_WORDS.items():
        if not words:
            continue
        matches = sum(1 for w in words if w in stops)
        scores[lang] = matches / len(words)

    if not scores:
        return LanguageDetection("en", "English", 0.5, True)

    best_lang = max(scores, key=lambda k: scores[k])
    best_score = scores[best_lang]
    en_score = scores.get("en", 0)

    # 3. Disambiguation between similar languages
    if best_lang in ("no", "da") and nordic_chars > 0:
        # Norwegian vs Danish: very similar, use æ/ø frequency
        no_score = scores.get("no", 0)
        da_score = scores.get("da", 0)
        # "af" is Danish, "av" is Norwegian
        has_af = "af" in words
        has_av = "av" in words
        if has_af and not has_av:
            best_lang = "da"
            indicators.append("Danish 'af' preposition")
        elif has_av and not has_af:
            best_lang = "no"
            indicators.append("Norwegian 'av' preposition")
        elif da_score > no_score:
            best_lang = "da"
        indicators.append("Nordic characters (æ, ø, å)")

    elif best_lang == "sv" and swedish_chars > 0:
        indicators.append("Swedish characters (å, ä, ö)")

    elif best_lang == "fi":
        # Finnish has distinctive double vowels and consonants, plus ä/ö
        # without Swedish å. finnish_chars is a character-set signal that
        # boosts confidence above the stop-word-only score.
        if re.search(r"(aa|ee|ii|oo|uu|yy|ää|öö)", text_lower):
            indicators.append("Finnish double vowels")
            best_score = min(1.0, best_score + 0.1)
        if finnish_chars > 0:
            indicators.append("Finnish characters (ä, ö)")
            best_score = min(1.0, best_score + 0.05)

    # 4. Confidence thresholding
    if best_lang == "en":
        confidence = min(1.0, en_score * 3)
        return LanguageDetection(
            "en", "English", max(0.5, confidence), True, indicators
        )

    # Non-English: need meaningful signal
    if best_score < 0.03 and not indicators:
        # Default to English if no strong non-English signal
        return LanguageDetection("en", "English", 0.6, True)

    confidence = min(0.95, best_score * 5 + (0.2 if indicators else 0))
    lang_name = SUPPORTED_LANGUAGES.get(best_lang, best_lang)

    return LanguageDetection(best_lang, lang_name, confidence, False, indicators)


def analyze_corpus_languages(chunks: list[dict[str, Any]]) -> IngestionReport:
    """Analyze language distribution across a set of text chunks.

    Args:
        chunks: list of dicts with at minimum a 'text' key

    Returns:
        IngestionReport with language distribution and details
    """
    report = IngestionReport(total_chunks=len(chunks))
    lang_counts: dict[str, int] = {}

    for i, chunk in enumerate(chunks):
        text = chunk.get("text", "")
        detection = detect_language(text[:500])  # Sample first 500 chars

        lang = detection.language
        lang_counts[lang] = lang_counts.get(lang, 0) + 1

        if not detection.is_english:
            report.non_english_count += 1
            report.language_details.append(
                {
                    "chunk_index": i,
                    "chunk_id": chunk.get("chunk_id", ""),
                    "source_id": chunk.get("source_id", ""),
                    "language": detection.to_dict(),
                    "text_preview": text[:100],
                }
            )

    report.by_language = {
        lang: {"count": count, "name": SUPPORTED_LANGUAGES.get(lang, lang)}
        for lang, count in sorted(lang_counts.items(), key=lambda x: -x[1])
    }
    report.non_english_ratio = (
        report.non_english_count / report.total_chunks if report.total_chunks > 0 else 0
    )

    log.info(
        "multilang: %d chunks, %d non-English (%.1f%%), languages: %s",
        report.total_chunks,
        report.non_english_count,
        report.non_english_ratio * 100,
        ", ".join(f"{k}:{v}" for k, v in lang_counts.items()),
    )

    return report
