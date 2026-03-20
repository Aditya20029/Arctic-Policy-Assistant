"""Normalization utilities: country names, user questions."""

import re as _re

# ── Shared country normalization (single source of truth) ──
VALID_COUNTRIES = {
    "US",
    "Russia",
    "Norway",
    "Denmark",
    "Sweden",
    "Finland",
    "Iceland",
    "Canada",
    "China",
    "UK",
}

COUNTRY_NORMALIZATION: dict[str, str] = {
    "united states": "US",
    "usa": "US",
    "u.s.": "US",
    "u.s.a.": "US",
    "america": "US",
    "american": "US",
    "us navy": "US",
    "us government": "US",
    "russian federation": "Russia",
    "russian": "Russia",
    "moscow": "Russia",
    "kingdom of denmark": "Denmark",
    "denmark (greenland)": "Denmark",
    "greenland": "Denmark",
    "danish": "Denmark",
    "greenlandic": "Denmark",
    "faroe islands": "Denmark",
    "faroese": "Denmark",
    "people's republic of china": "China",
    "prc": "China",
    "chinese": "China",
    "beijing": "China",
    "norwegian": "Norway",
    "oslo": "Norway",
    "canadian": "Canada",
    "ottawa": "Canada",
    "swedish": "Sweden",
    "stockholm": "Sweden",
    "finnish": "Finland",
    "helsinki": "Finland",
    "icelandic": "Iceland",
    "reykjavik": "Iceland",
    "united kingdom": "UK",
    "britain": "UK",
    "british": "UK",
}


def normalize_country(name: str) -> str | None:
    """Normalize a country name to its canonical form. Returns None if unrecognized."""
    stripped = name.strip()
    if stripped in VALID_COUNTRIES:
        return stripped
    key = stripped.lower()
    norm = COUNTRY_NORMALIZATION.get(key)
    if norm:
        return norm
    # Handle parenthetical variants like "Denmark (Greenland)"
    base = key.split("(")[0].strip().split("/")[0].strip()
    return COUNTRY_NORMALIZATION.get(base)


# Trailing punctuation/whitespace that should NOT change retrieval or LLM behavior
_TRAILING_PUNCT = _re.compile(r"[\s?.!,;:]+$")
# Collapse multiple spaces
_MULTI_SPACE = _re.compile(r"\s{2,}")


def normalize_question(text: str) -> str:
    """Normalize a user question so trivial variations produce identical retrieval+LLM behavior.

    - Strips leading/trailing whitespace
    - Removes trailing punctuation (?.!,;:) that changes FTS/embedding results
    - Collapses multiple spaces
    - Preserves original casing (important for acronyms like FONOP, NSR, UNCLOS)

    Examples:
        "What is US policy?"  -> "What is US policy"
        "What is US policy."  -> "What is US policy"
        "What is US policy"   -> "What is US policy"
        "  US  FONOP  policy??" -> "US FONOP policy"
    """
    q = text.strip()
    q = _TRAILING_PUNCT.sub("", q)
    q = _MULTI_SPACE.sub(" ", q)
    return q.strip()
