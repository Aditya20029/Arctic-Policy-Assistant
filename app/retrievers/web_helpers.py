"""
Shared helpers for web evidence retrieval.

Provides sentence splitting and source ID generation used by the Exa provider.
"""

import hashlib


# ── Sentence boundary splitting ──────────────────────────────────────
# Safer than naive ". " split — handles abbreviations and numbers.

_ABBREVIATIONS = {
    "mr",
    "mrs",
    "ms",
    "dr",
    "jr",
    "sr",
    "vs",
    "etc",
    "inc",
    "ltd",
    "corp",
    "dept",
    "govt",
    "approx",
    "est",
    "vol",
    "no",
    "fig",
    "ref",
    "gen",
    "gov",
    "col",
    "sgt",
    "st",
    "ave",
    "blvd",
}


def split_sentences(text: str) -> list[str]:
    """Split text at sentence boundaries, respecting abbreviations and numbers."""
    raw_parts = text.split(". ")
    if len(raw_parts) <= 1:
        return [text]

    sentences = []
    current = raw_parts[0]

    for part in raw_parts[1:]:
        last_word = (
            current.rsplit(None, 1)[-1].lower().rstrip(".") if current.strip() else ""
        )
        last_token = current.rstrip()
        is_abbreviation = (
            last_word in _ABBREVIATIONS
            or (
                len(last_token) >= 1
                and last_token[-1].isupper()
                and (len(last_token) < 2 or not last_token[-2].isalpha())
            )
            or (last_token and last_token[-1].isdigit())
        )

        if is_abbreviation:
            current = current + ". " + part
        else:
            sentences.append(current + ".")
            current = part

    if current.strip():
        sentences.append(current)

    return sentences


def web_source_id(url: str) -> str:
    """Generate a stable short ID for a web URL."""
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    return f"W{h}"
