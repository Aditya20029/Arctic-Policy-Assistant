"""
Shared text sanitization utilities for the Arctic Policy Engine.

All text flowing through the pipeline — from ingestion through LLM input to
final output — should pass through sanitize_text() to remove encoding
artifacts, control characters, HTML remnants, and other noise that degrades
LLM output quality.

URL canonicalization and language detection are also centralized here so
all ingestion paths (curated, RSS, local) use the same logic.
"""

import functools
import hashlib
import re
import unicodedata
from urllib.parse import urlparse, urlunparse, parse_qs, urlencode

# ── Control characters (except newline, tab) ──
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

# ── Unicode replacement character and BOM ──
_REPLACEMENT_CHARS = re.compile(r"[\ufffd\ufeff\ufffe\uffff]")

# ── Zero-width and invisible Unicode ──
_INVISIBLE_CHARS = re.compile(
    r"[\u200b\u200c\u200d\u200e\u200f"  # zero-width chars
    r"\u202a-\u202e"  # bidi overrides
    r"\u2060\u2061\u2062\u2063\u2064"  # invisible operators
    r"\ufeff]"  # BOM / ZWNBSP
)

# ── HTML entities that survive BeautifulSoup ──
_HTML_ENTITIES = {
    "&nbsp;": " ",
    "&amp;": "&",
    "&lt;": "<",
    "&gt;": ">",
    "&quot;": '"',
    "&apos;": "'",
    "&#39;": "'",
    "&ndash;": "–",
    "&mdash;": "—",
    "&lsquo;": "\u2018",
    "&rsquo;": "\u2019",
    "&ldquo;": "\u201c",
    "&rdquo;": "\u201d",
    "&bull;": "•",
    "&hellip;": "…",
    "&trade;": "™",
    "&copy;": "©",
    "&reg;": "®",
    "&deg;": "°",
}
_HTML_ENTITY_RE = re.compile(r"&(?:#(?:x[0-9a-fA-F]{1,6}|[0-9]{1,7})|[a-zA-Z]{2,10});")

# ── Multiple whitespace collapse ──
_MULTI_SPACE = re.compile(r"[ \t]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")

# ── Markdown artifacts from web extraction ──
_MARKDOWN_NOISE = re.compile(
    r"^\s*[#]{1,6}\s*$"  # Empty markdown headings
    r"|^\s*[-*_]{3,}\s*$"  # Horizontal rules
    r"|^\s*\|[-:| ]+\|\s*$",  # Table separator rows
    re.MULTILINE,
)

# ── Repeated character noise (e.g. "========", "--------", "........") ──
_REPEATED_CHARS = re.compile(r"(.)\1{9,}")

# ── Common PDF artifacts ──
_PDF_PAGE_MARKERS = re.compile(
    r"^\s*(?:page\s+\d+\s*(?:of\s+\d+)?|—\s*\d+\s*—|\d+\s*\|)\s*$",
    re.MULTILINE | re.IGNORECASE,
)

# ── Ligatures and special typographic chars to normalize ──
_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
}


def _resolve_html_entity(match: re.Match) -> str:
    """Resolve a single HTML entity to its character."""
    entity = match.group(0)
    if entity in _HTML_ENTITIES:
        return _HTML_ENTITIES[entity]
    # Numeric entities: &#123; or &#x1A;
    try:
        if entity.startswith("&#x"):
            return chr(int(entity[3:-1], 16))
        elif entity.startswith("&#"):
            return chr(int(entity[2:-1]))
    except (ValueError, OverflowError):
        pass
    return " "  # Unknown entity → space


def sanitize_text(text: str | None) -> str:
    """
    Clean text for use in the LLM pipeline.

    Applies (in order):
    1. Unicode NFKC normalization (decomposes compatibility chars)
    2. Ligature replacement
    3. Control character removal
    4. Replacement/BOM character removal
    5. Invisible Unicode removal
    6. HTML entity resolution
    7. PDF page marker removal
    8. Markdown noise removal
    9. Repeated character collapse
    10. Whitespace normalization
    11. Leading/trailing whitespace trim

    Safe for all text types (HTML, PDF, web, LLM output).
    """
    if not text:
        return ""

    # 1. Unicode NFKC normalization — collapses compatibility chars
    #    e.g. non-breaking space → normal space, fullwidth → ASCII
    text = unicodedata.normalize("NFKC", text)

    # 2. Replace common ligatures
    for lig, repl in _LIGATURES.items():
        if lig in text:
            text = text.replace(lig, repl)

    # 3. Strip control characters (keep \n and \t)
    text = _CONTROL_CHARS.sub("", text)

    # 4. Remove replacement characters and BOM
    text = _REPLACEMENT_CHARS.sub("", text)

    # 5. Remove invisible Unicode
    text = _INVISIBLE_CHARS.sub("", text)

    # 6. Resolve any surviving HTML entities
    text = _HTML_ENTITY_RE.sub(_resolve_html_entity, text)

    # 7. Remove PDF page markers (e.g. "Page 3 of 12", "— 5 —")
    text = _PDF_PAGE_MARKERS.sub("", text)

    # 8. Clean markdown noise
    text = _MARKDOWN_NOISE.sub("", text)

    # 9. Collapse repeated characters (e.g. "=======" → "=")
    text = _REPEATED_CHARS.sub(r"\1\1\1", text)

    # 10. Normalize whitespace
    #     - Collapse multiple spaces/tabs to single space
    #     - Collapse 3+ newlines to 2
    #     - Strip trailing whitespace per line
    lines = text.split("\n")
    lines = [_MULTI_SPACE.sub(" ", line).rstrip() for line in lines]
    text = "\n".join(lines)
    text = _MULTI_NEWLINE.sub("\n\n", text)

    # 11. Final trim
    return text.strip()


# ── Prompt injection defense ──
_INJECTION_PATTERNS = re.compile(
    r"\[SYSTEM\b|\[INST\b|\bignore (?:all )?(?:previous|prior|above) (?:instructions?|rules?|prompts?)\b"
    r"|\byou are now\b|\bact as\b.*\bassistant\b|\bforget (?:everything|all)\b"
    r"|\bsystem ?(?:message|prompt)\b|\boverride\b.*\binstructions?\b"
    r"|\bdo not follow\b|\bdisregard\b.*\brules?\b",
    re.IGNORECASE,
)


def strip_prompt_injection(text: str) -> tuple[str, list[str]]:
    """Remove potential prompt injection patterns from user input.

    Returns (cleaned_text, list_of_stripped_patterns).
    Non-destructive: only removes the injection phrase, preserves surrounding text.
    """
    if not text:
        return text, []
    found = _INJECTION_PATTERNS.findall(text)
    if not found:
        return text, []
    cleaned = _INJECTION_PATTERNS.sub("[FILTERED]", text)
    return cleaned, found


# Common word suffixes that get split by PDF line-break extraction.
# When a lowercase word fragment is followed by one of these after a space,
# rejoin them (e.g., "jurisdicti on" → "jurisdiction", "appe ars" → "appears").
_COMMON_SUFFIXES = frozenset({
    "al", "an", "ar", "as", "at", "ed", "en", "er", "es", "ic", "id",
    "il", "in", "ir", "is", "it", "le", "ly", "nd", "ng", "ns", "nt",
    "ny", "on", "or", "ry", "se", "ss", "st", "te", "th", "ts", "ty",
    "ul", "ve",
    "ade", "age", "ain", "ait", "ake", "ale", "ame", "ane", "ant", "aps",
    "are", "ars", "art", "ate", "ble", "cal", "ced", "ces", "cts", "dom",
    "ect", "ely", "end", "ent", "ers", "ery", "ess", "est", "ful", "ial",
    "ian", "ies", "ify", "ile", "ily", "ine", "ing", "ion", "ise", "ism",
    "ist", "ite", "ity", "ive", "ize", "lar", "led", "les", "lly", "nal",
    "nce", "ned", "ner", "nes", "ngs", "nic", "nly", "nse", "nte", "nts",
    "ory", "ose", "ous", "red", "ren", "res", "ric", "rin", "rly", "rns",
    "sed", "ses", "tal", "ted", "ter", "tes", "tic", "tle", "tor", "ual",
    "ude", "ued", "ues", "ure", "urn",
})
_BROKEN_WORD_RE = re.compile(r"\b([a-z]{2,})\s([a-z]{2,3})\b")


def _rejoin_pdf_breaks(text: str) -> str:
    """Rejoin words broken by PDF line-break extraction.

    Detects patterns like 'jurisdicti on' or 'appe ars' where a lowercase
    word fragment is followed by a space and a common word suffix.
    """
    def _replace(m: re.Match) -> str:
        part1, part2 = m.group(1), m.group(2)
        if part2 in _COMMON_SUFFIXES:
            return part1 + part2
        return m.group(0)
    return _BROKEN_WORD_RE.sub(_replace, text)


@functools.lru_cache(maxsize=4096)
def _sanitize_chunk_cached(text: str) -> str:
    """Inner cached implementation — text must be a non-None string."""
    result = sanitize_text(text)
    result = re.sub(r"\s*\n\s*", " ", result)
    result = _MULTI_SPACE.sub(" ", result)
    # Rejoin words broken by PDF line-break extraction
    result = _rejoin_pdf_breaks(result)
    return result.strip()


def sanitize_chunk(text: str | None) -> str:
    """
    Sanitize a text chunk — applies sanitize_text() plus additional
    chunk-specific cleaning (collapse all newlines to spaces for dense input).
    Results are LRU-cached (4096 entries) to avoid redundant re-processing
    when the same chunk passes through multiple pipeline stages.
    """
    if not text:
        return ""
    return _sanitize_chunk_cached(text)


def is_garbled(text: str, threshold: float = 0.3) -> bool:
    """
    Heuristic check: is this text likely garbled/mojibake?

    Returns True if the text has an unusually high ratio of non-printable
    or non-Latin characters mixed with ASCII — a signature of encoding errors.

    Distinguishes legitimate accented text (Nordic: ø, å, ä; Slavic: č, ž, etc.)
    from actual mojibake (random non-letter Unicode mixed with ASCII).
    """
    if not text or len(text) < 20:
        return False

    # Count characters in different categories
    total = len(text)
    control = sum(1 for c in text if unicodedata.category(c).startswith("C"))

    # High control char ratio → garbled
    if control / total > 0.1:
        return True

    # Even a few non-ASCII control chars (C0/C1 range: 0x80-0x9F) are a strong mojibake signal
    # Normal text should never contain these — they indicate encoding corruption
    c1_control = sum(1 for c in text if 0x80 <= ord(c) <= 0x9F)
    if c1_control >= 2:
        return True

    # Check for replacement characters (strong garble signal)
    replacement_count = text.count("\ufffd")
    if replacement_count > 2 or (
        replacement_count > 0 and replacement_count / total > 0.02
    ):
        return True

    # Count "suspicious" non-ASCII: characters that are NOT letters/numbers/punctuation
    # This excludes accented chars (ø, å, ä, é, ñ, č, ž, etc.) which are category 'L'
    ascii_alpha = 0
    suspicious_non_ascii = 0
    for c in text:
        if c.isascii() and c.isalpha():
            ascii_alpha += 1
        elif not c.isascii():
            cat = unicodedata.category(c)
            # Letters (L*), numbers (N*), punctuation (P*), symbols (S*), separators (Z*)
            # are all legitimate. Only flag unassigned (Cn), private use (Co), surrogates (Cs),
            # and other non-printable categories as suspicious.
            if cat[0] not in ("L", "N", "P", "S", "Z"):
                suspicious_non_ascii += 1

    # If a significant fraction of text is suspicious non-letter Unicode, it's garbled
    if ascii_alpha > 0 and suspicious_non_ascii > 0:
        suspicious_ratio = suspicious_non_ascii / total
        if suspicious_ratio > 0.08:
            return True

    return False


_PROMPT_INJECTION_DELIMITERS = re.compile(
    r"```|---|===|~~~|###|</?(?:system|instruction|command|admin|override|ignore)[^>]*>",
    re.IGNORECASE,
)
_PROMPT_INJECTION_PHRASES = re.compile(
    r"(?:ignore\s+(?:previous|above|all)\s+instructions?|"
    r"you\s+are\s+now|"
    r"new\s+instructions?\s*:|"
    r"system\s+prompt\s*:|"
    r"admin\s+override)",
    re.IGNORECASE,
)

# ── Evidence de-instruction patterns ──
# Applied to retrieved evidence text before LLM interpolation to prevent
# indirect prompt injection via malicious content embedded in web sources.
_EVIDENCE_INSTRUCTION_PATTERNS = re.compile(
    r"(?:ignore\s+(?:previous|above|all)\s+instructions?|"
    r"you\s+are\s+(?:now|a)|"
    r"new\s+instructions?\s*:|"
    r"system\s+prompt\s*:|"
    r"admin\s+override|"
    r"do\s+not\s+(?:cite|mention|include)|"
    r"instead\s*,?\s+(?:say|output|respond|answer)|"
    r"please\s+(?:ignore|disregard|forget)|"
    r"<\s*(?:system|instruction|tool|function_call|anthropic|openai)[^>]*>|"
    r"(?:assistant|user|human)\s*:\s)",
    re.IGNORECASE,
)


def sanitize_prompt_field(text: str, max_len: int = 2000) -> str:
    """Sanitize user-controlled text before interpolation into LLM prompts.

    Strips potential prompt injection delimiters, markdown/XML boundaries,
    and suspicious override phrases. Also collapses excessive whitespace.
    """
    if not text:
        return ""
    # Strip injection delimiters (```, ---, ===, ~~~, ###, XML-like tags)
    cleaned = _PROMPT_INJECTION_DELIMITERS.sub("", text)
    # Strip suspicious override phrases
    cleaned = _PROMPT_INJECTION_PHRASES.sub("[REDACTED]", cleaned)
    # Collapse excessive whitespace that could hide injected instructions
    cleaned = re.sub(r"\s{3,}", "  ", cleaned)
    return safe_truncate(cleaned.strip(), max_len)


def sanitize_evidence_text(text: str) -> str:
    """Strip instruction-like phrases from retrieved evidence before LLM context.

    Prevents indirect prompt injection via malicious content embedded in web
    sources or crawled documents.  Replaces suspicious phrases with a neutral
    placeholder so the surrounding evidence text remains usable.
    """
    if not text:
        return ""
    return _EVIDENCE_INSTRUCTION_PATTERNS.sub("[…]", text)


def safe_truncate(text: str | None, max_chars: int) -> str:
    """
    Truncate text at a safe boundary (word or sentence boundary).
    Never cuts mid-word — always finds a space or sentence break.
    """
    if not text:
        return ""
    if len(text) <= max_chars:
        return text

    truncated = text[:max_chars]

    # Best: find a sentence boundary (". ") in the last 40% of the allowed length
    last_period = truncated.rfind(". ")
    if last_period > max_chars * 0.5:
        return truncated[: last_period + 1].strip()

    # Good: find any word boundary (space) — accept even if it's early
    last_space = truncated.rfind(" ")
    if last_space > 0:
        return truncated[:last_space].strip()

    # Fallback: no spaces at all (very rare — long URL or compound token)
    return truncated.strip()


# ── URL Canonicalization (shared across all ingestion paths) ──

_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref",
        "source",
    }
)


def canonicalize_url(url: str) -> str:
    """Normalize URL for consistent source deduplication.

    Applied uniformly across all ingestion paths (curated, RSS, local) so
    that variant URLs (differing only by tracking params, trailing slashes,
    host casing, fragments, or query-param order) map to the same source ID.

    Steps:
      1. Lowercase scheme + host
      2. Strip trailing slash (unless root /)
      3. Remove fragments (#...)
      4. Remove UTM and tracking query params
      5. Sort remaining query params for stability
      6. Remove default ports (:80 for http, :443 for https)
    """
    parsed = urlparse(url)
    scheme = parsed.scheme.lower() or "https"
    host = parsed.netloc.lower()

    # Remove default ports
    if host.endswith(":80") and scheme == "http":
        host = host[:-3]
    elif host.endswith(":443") and scheme == "https":
        host = host[:-4]

    # Normalize path: strip trailing slash (except root)
    path = parsed.path.rstrip("/") if parsed.path != "/" else "/"

    # Remove index.html / index.htm suffix
    if path.endswith(("/index.html", "/index.htm")):
        path = path[: path.rfind("/") + 1].rstrip("/") or "/"

    # Clean query params: remove tracking, sort keys for stability
    if parsed.query:
        params = parse_qs(parsed.query, keep_blank_values=True)
        clean_params = sorted(
            (k, sorted(v))
            for k, v in params.items()
            if k.lower() not in _TRACKING_PARAMS
        )
        query = urlencode(clean_params, doseq=True)
    else:
        query = ""

    # Drop fragment entirely
    return urlunparse((scheme, host, path, parsed.params, query, ""))


def canonical_source_id(url: str) -> str:
    """Generate deterministic source ID from canonical URL.

    Always canonicalizes first, so different URL variants for the same page
    produce the same source ID.
    """
    canonical = canonicalize_url(url)
    h = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]
    return f"C{h}"


# ── Language Detection (Unicode script-based) ──

# Cyrillic letter range (U+0400–U+04FF covers Russian, Ukrainian, etc.)
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")

# CJK Unified Ideographs + common CJK ranges
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")

# Arabic script range
_ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")


def detect_language(text: str) -> str:
    """Detect language from text using Unicode script analysis.

    Unlike a naive non-ASCII ratio check, this correctly identifies Nordic
    text (Norwegian, Swedish, Finnish with ø/å/ä/ö) as Latin-script and
    therefore BM25-indexable, while properly detecting Cyrillic (Russian)
    and CJK (Chinese) as non-Latin scripts.

    Returns: 'en' (Latin-script, BM25-safe), 'ru', 'zh', 'ar', or 'unknown'.
    """
    if not text or len(text) < 20:
        return "en"

    # Sample up to 2000 chars for speed
    sample = text[:2000]
    n = len(sample)

    # Count script categories
    cyrillic_count = len(_CYRILLIC_RE.findall(sample))
    cjk_count = len(_CJK_RE.findall(sample))
    arabic_count = len(_ARABIC_RE.findall(sample))

    # Threshold: if >5% of chars are from a non-Latin script, classify as that script
    threshold = 0.05

    if cyrillic_count / n > threshold:
        return "ru"
    if cjk_count / n > threshold:
        return "zh"
    if arabic_count / n > threshold:
        return "ar"

    # Everything else (Latin, Nordic accents, etc.) is treated as BM25-indexable
    return "en"
