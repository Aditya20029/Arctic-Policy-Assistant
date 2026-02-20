"""
Shared text sanitization utilities for the Arctic Policy Engine.

All text flowing through the pipeline — from ingestion through LLM input to
final output — should pass through sanitize_text() to remove encoding
artifacts, control characters, HTML remnants, and other noise that degrades
LLM output quality.
"""
import functools
import re
import unicodedata

# ── Control characters (except newline, tab) ──
_CONTROL_CHARS = re.compile(
    r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]'
)

# ── Unicode replacement character and BOM ──
_REPLACEMENT_CHARS = re.compile(r'[\ufffd\ufeff\ufffe\uffff]')

# ── Zero-width and invisible Unicode ──
_INVISIBLE_CHARS = re.compile(
    r'[\u200b\u200c\u200d\u200e\u200f'    # zero-width chars
    r'\u202a-\u202e'                        # bidi overrides
    r'\u2060\u2061\u2062\u2063\u2064'       # invisible operators
    r'\ufeff]'                              # BOM / ZWNBSP
)

# ── HTML entities that survive BeautifulSoup ──
_HTML_ENTITIES = {
    '&nbsp;': ' ', '&amp;': '&', '&lt;': '<', '&gt;': '>',
    '&quot;': '"', '&apos;': "'", '&#39;': "'",
    '&ndash;': '–', '&mdash;': '—', '&lsquo;': '\u2018',
    '&rsquo;': '\u2019', '&ldquo;': '\u201c', '&rdquo;': '\u201d',
    '&bull;': '•', '&hellip;': '…', '&trade;': '™',
    '&copy;': '©', '&reg;': '®', '&deg;': '°',
}
_HTML_ENTITY_RE = re.compile(r'&(?:#(?:x[0-9a-fA-F]{1,6}|[0-9]{1,7})|[a-zA-Z]{2,10});')

# ── Multiple whitespace collapse ──
_MULTI_SPACE = re.compile(r'[ \t]+')
_MULTI_NEWLINE = re.compile(r'\n{3,}')

# ── Markdown artifacts from web extraction ──
_MARKDOWN_NOISE = re.compile(
    r'^\s*[#]{1,6}\s*$'    # Empty markdown headings
    r'|^\s*[-*_]{3,}\s*$'  # Horizontal rules
    r'|^\s*\|[-:| ]+\|\s*$',  # Table separator rows
    re.MULTILINE,
)

# ── Repeated character noise (e.g. "========", "--------", "........") ──
_REPEATED_CHARS = re.compile(r'(.)\1{9,}')

# ── Common PDF artifacts ──
_PDF_PAGE_MARKERS = re.compile(
    r'^\s*(?:page\s+\d+\s*(?:of\s+\d+)?|—\s*\d+\s*—|\d+\s*\|)\s*$',
    re.MULTILINE | re.IGNORECASE,
)

# ── Ligatures and special typographic chars to normalize ──
_LIGATURES = {
    '\ufb00': 'ff', '\ufb01': 'fi', '\ufb02': 'fl',
    '\ufb03': 'ffi', '\ufb04': 'ffl', '\ufb05': 'st', '\ufb06': 'st',
}


def _resolve_html_entity(match: re.Match) -> str:
    """Resolve a single HTML entity to its character."""
    entity = match.group(0)
    if entity in _HTML_ENTITIES:
        return _HTML_ENTITIES[entity]
    # Numeric entities: &#123; or &#x1A;
    try:
        if entity.startswith('&#x'):
            return chr(int(entity[3:-1], 16))
        elif entity.startswith('&#'):
            return chr(int(entity[2:-1]))
    except (ValueError, OverflowError):
        pass
    return ' '  # Unknown entity → space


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
    text = unicodedata.normalize('NFKC', text)

    # 2. Replace common ligatures
    for lig, repl in _LIGATURES.items():
        if lig in text:
            text = text.replace(lig, repl)

    # 3. Strip control characters (keep \n and \t)
    text = _CONTROL_CHARS.sub('', text)

    # 4. Remove replacement characters and BOM
    text = _REPLACEMENT_CHARS.sub('', text)

    # 5. Remove invisible Unicode
    text = _INVISIBLE_CHARS.sub('', text)

    # 6. Resolve any surviving HTML entities
    text = _HTML_ENTITY_RE.sub(_resolve_html_entity, text)

    # 7. Remove PDF page markers (e.g. "Page 3 of 12", "— 5 —")
    text = _PDF_PAGE_MARKERS.sub('', text)

    # 8. Clean markdown noise
    text = _MARKDOWN_NOISE.sub('', text)

    # 9. Collapse repeated characters (e.g. "=======" → "=")
    text = _REPEATED_CHARS.sub(r'\1\1\1', text)

    # 10. Normalize whitespace
    #     - Collapse multiple spaces/tabs to single space
    #     - Collapse 3+ newlines to 2
    #     - Strip trailing whitespace per line
    lines = text.split('\n')
    lines = [_MULTI_SPACE.sub(' ', line).rstrip() for line in lines]
    text = '\n'.join(lines)
    text = _MULTI_NEWLINE.sub('\n\n', text)

    # 11. Final trim
    return text.strip()


@functools.lru_cache(maxsize=4096)
def _sanitize_chunk_cached(text: str) -> str:
    """Inner cached implementation — text must be a non-None string."""
    result = sanitize_text(text)
    result = re.sub(r'\s*\n\s*', ' ', result)
    result = _MULTI_SPACE.sub(' ', result)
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
    control = sum(1 for c in text if unicodedata.category(c).startswith('C'))

    # High control char ratio → garbled
    if control / total > 0.1:
        return True

    # Even a few non-ASCII control chars (C0/C1 range: 0x80-0x9F) are a strong mojibake signal
    # Normal text should never contain these — they indicate encoding corruption
    c1_control = sum(1 for c in text if 0x80 <= ord(c) <= 0x9F)
    if c1_control >= 2:
        return True

    # Check for replacement characters (strong garble signal)
    replacement_count = text.count('\ufffd')
    if replacement_count > 2 or (replacement_count > 0 and replacement_count / total > 0.02):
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
            if cat[0] not in ('L', 'N', 'P', 'S', 'Z'):
                suspicious_non_ascii += 1

    # If a significant fraction of text is suspicious non-letter Unicode, it's garbled
    if ascii_alpha > 0 and suspicious_non_ascii > 0:
        suspicious_ratio = suspicious_non_ascii / total
        if suspicious_ratio > 0.08:
            return True

    return False


def safe_truncate(text: str | None, max_chars: int) -> str:
    """
    Truncate text at a safe boundary (word or sentence boundary).
    Avoids cutting multi-byte characters or mid-word.
    """
    if not text:
        return ""
    if len(text) <= max_chars:
        return text

    # Try to find a sentence boundary near the limit
    truncated = text[:max_chars]
    last_period = truncated.rfind('. ')
    if last_period > max_chars * 0.6:
        return truncated[:last_period + 1].strip()

    # Fall back to word boundary
    last_space = truncated.rfind(' ')
    if last_space > max_chars * 0.7:
        return truncated[:last_space].strip()

    return truncated.strip()
