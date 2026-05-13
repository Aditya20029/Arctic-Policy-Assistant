"""Shared country normalization for all retrieval modules.

Single source of truth for mapping country aliases to canonical names.
Used by query_pipeline, chat_query_builder, web_scoring, and evidence_selector.
"""

import re

# Maps lowercase aliases → canonical country name.
# Canonical names are the short forms used across the pipeline.
CANONICAL_COUNTRIES: dict[str, str] = {
    # United States
    "us": "US",
    "u.s.": "US",
    "usa": "US",
    "united states": "US",
    "america": "US",
    "american": "US",
    # Russia
    "russia": "Russia",
    "russian": "Russia",
    "russian federation": "Russia",
    "moscow": "Russia",
    # Norway
    "norway": "Norway",
    "norwegian": "Norway",
    # Canada
    "canada": "Canada",
    "canadian": "Canada",
    # Denmark / Greenland
    "denmark": "Denmark",
    "danish": "Denmark",
    "greenland": "Greenland",
    "greenlandic": "Greenland",
    # China
    "china": "China",
    "chinese": "China",
    "prc": "China",
    "beijing": "China",
    # Sweden
    "sweden": "Sweden",
    "swedish": "Sweden",
    # Finland
    "finland": "Finland",
    "finnish": "Finland",
    # Iceland
    "iceland": "Iceland",
    "icelandic": "Iceland",
    # United Kingdom
    "uk": "UK",
    "united kingdom": "UK",
    "britain": "UK",
    "british": "UK",
    # Others
    "japan": "Japan",
    "south korea": "South Korea",
    "india": "India",
    "germany": "Germany",
    "france": "France",
    "italy": "Italy",
    "poland": "Poland",
    "singapore": "Singapore",
}


def _alias_to_pattern(alias: str) -> str:
    """Build a regex fragment for one alias with correct boundary handling.

    Plain-word aliases (e.g. "russia") use ``\\b`` word boundaries.
    Aliases ending in punctuation (e.g. "u.s.") use a negative lookbehind
    for a word char at the start and a negative lookahead for a word char
    at the end, so "U.S. policy" matches but "U.S.Army" does not.
    """
    escaped = re.escape(alias)
    starts_with_word = re.match(r"\w", alias) is not None
    ends_with_word = re.search(r"\w$", alias) is not None
    left = r"\b" if starts_with_word else r"(?<!\w)"
    right = r"\b" if ends_with_word else r"(?!\w)"
    return left + escaped + right


# Regex matching any known alias (longest-first to avoid partial matches)
_sorted_aliases = sorted(CANONICAL_COUNTRIES.keys(), key=len, reverse=True)
COUNTRY_REGEX = re.compile(
    "(" + "|".join(_alias_to_pattern(a) for a in _sorted_aliases) + ")",
    re.IGNORECASE,
)

# Reverse map: canonical name → all aliases (including the canonical itself)
_CANONICAL_TO_ALIASES: dict[str, list[str]] = {}
for _alias, _canon in CANONICAL_COUNTRIES.items():
    _CANONICAL_TO_ALIASES.setdefault(_canon, []).append(_alias)
# Ensure the canonical name itself is included (for names like "Japan" that
# appear as both key and value)
for _canon in set(CANONICAL_COUNTRIES.values()):
    if _canon.lower() not in {a.lower() for a in _CANONICAL_TO_ALIASES.get(_canon, [])}:
        _CANONICAL_TO_ALIASES.setdefault(_canon, []).append(_canon)

# Pre-compiled patterns that match ANY alias for a canonical name.
# Sorted longest-first within each group to avoid partial matches.
_CANONICAL_PATTERNS: dict[str, re.Pattern] = {}
for _canon, _aliases in _CANONICAL_TO_ALIASES.items():
    _sorted = sorted(_aliases, key=len, reverse=True)
    _CANONICAL_PATTERNS[_canon] = re.compile(
        "(" + "|".join(_alias_to_pattern(a) for a in _sorted) + ")",
        re.IGNORECASE,
    )


def normalize_country(name: str) -> str | None:
    """Normalize a country name/alias to its canonical form.

    Returns None if the name is not recognized.
    """
    return CANONICAL_COUNTRIES.get(name.lower().strip())


def extract_countries(text: str) -> list[str]:
    """Extract unique canonical country names from text.

    Returns de-duplicated list in order of first appearance.
    """
    matches = COUNTRY_REGEX.findall(text)
    seen: set[str] = set()
    result: list[str] = []
    for m in matches:
        canon = CANONICAL_COUNTRIES.get(m.lower())
        if canon and canon not in seen:
            seen.add(canon)
            result.append(canon)
    return result


def country_in_text(country: str, text: str) -> bool:
    """Check if a country name appears in text using word-boundary matching.

    Accepts either canonical or alias forms. Safe against substring false
    positives (e.g., "us" won't match "trust").
    """
    canon = normalize_country(country) or country
    pattern = _CANONICAL_PATTERNS.get(canon)
    if pattern:
        return bool(pattern.search(text))
    # Fallback: compile on the fly for unknown names
    return bool(re.search(r"\b" + re.escape(country) + r"\b", text, re.IGNORECASE))
