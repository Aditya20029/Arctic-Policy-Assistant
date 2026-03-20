"""
Auto-thesaurus extraction — mines acronyms and aliases from the corpus.

Scans chunk text for patterns like:
  - "Northern Sea Route (NSR)"  → NSR ↔ Northern Sea Route
  - "also known as", "referred to as", "abbreviated as"
  - "hereinafter" alias patterns

Outputs data/auto_thesaurus.json with bidirectional mappings.
Manual thesaurus entries in query_expansion.py take precedence at runtime.

Usage:
    python scripts/build_auto_thesaurus.py [--db-path data/curated.db] [--min-count 3]
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH
from app.query_expansion import THESAURUS, STOP_WORDS

# ── Extraction patterns ──

# Pattern A: Full Name (ACRONYM) where acronym is 2-10 uppercase letters
_ACRONYM_PAREN_RE = re.compile(
    r"\b([A-Z][A-Za-z][A-Za-z \-]{2,78})\s*\(([A-Z][A-Z0-9]{1,9})\)"
)

# Pattern A inverse: ACRONYM (Full Name)
_ACRONYM_INVERSE_RE = re.compile(
    r"\b([A-Z][A-Z0-9]{2,9})\s*\(([A-Z][A-Za-z][A-Za-z \-]{2,78})\)"
)

# Pattern B: alias phrases (also known as, referred to as, etc.)
_ALIAS_RE = re.compile(
    r"\b([A-Z][^,.]{2,78}),?\s+"
    r"(?:also\s+known\s+as|referred\s+to\s+as|abbreviated\s+as|"
    r'hereafter\s+(?:referred\s+to\s+as|called)|hereinafter\s+(?:referred\s+to\s+as|"?))'
    r'\s+["\']?([^"\',.]{2,78})["\']?',
    re.IGNORECASE,
)

# Pattern C: hereinafter "X" — common in treaties/legal text
# Matches: (hereinafter "Agreement"), (hereinafter referred to as "the Commission")
_HEREINAFTER_RE = re.compile(
    r"([A-Z][A-Za-z][A-Za-z \-]{2,78})\s*"
    r"\(\s*hereinafter\s+(?:referred\s+to\s+as\s+)?"
    r'["\u201c]([^"\u201d]{2,40})["\u201d]\s*\)',
    re.IGNORECASE,
)

# Pattern D: defined term in parentheses — "(the "Commission")"
# Matches: (the "Commission"), ("Agreement")
_DEFINED_TERM_RE = re.compile(
    r"([A-Z][A-Za-z][A-Za-z \-]{2,78})\s*"
    r'\(\s*(?:the\s+)?["\u201c]([A-Z][A-Za-z \-]{2,38})["\u201d]\s*\)',
)

# Blocklist: common false-positive acronyms
_ACRONYM_BLOCKLIST = frozenset(
    {
        "PDF",
        "HTML",
        "DOC",
        "DOCX",
        "FIG",
        "TABLE",
        "URL",
        "HTTP",
        "HTTPS",
        "XML",
        "JSON",
        "CSV",
        "API",
        "SQL",
        "USD",
        "EUR",
        "GBP",
        "GDP",
        "PNG",
        "JPG",
        "JPEG",
        "GIF",
        "CSS",
        "RSS",
        "CEO",
        "CFO",
        "CTO",
        "COO",
        "FAQ",
        "TBD",
        "TBA",
        "ETC",
        "INC",
        "LLC",
        "LTD",
        "PHD",
        "MBA",
        "AM",
        "PM",
        "BC",
        "AD",
        "OK",
        "ID",
        "NO",
        "II",
        "III",
        "IV",
    }
)


def _stopword_ratio(text: str) -> float:
    """Fraction of words that are stopwords."""
    words = text.lower().split()
    if not words:
        return 1.0
    return sum(1 for w in words if w in STOP_WORDS) / len(words)


def _clean_expansion(text: str) -> str:
    """Clean and normalize an expansion term."""
    text = text.strip().strip("\"'()[]")
    # Remove trailing/leading punctuation
    text = re.sub(r"^[\s,;:]+|[\s,;:]+$", "", text)
    return text


def extract_acronyms_from_text(text: str) -> list[tuple[str, str]]:
    """Extract (acronym, expansion) pairs from text."""
    pairs = []

    # Pattern A: Full Name (ACRONYM)
    for match in _ACRONYM_PAREN_RE.finditer(text):
        expansion = _clean_expansion(match.group(1))
        acronym = match.group(2).strip()
        if acronym not in _ACRONYM_BLOCKLIST and len(expansion) > 3:
            pairs.append((acronym, expansion))

    # Pattern A inverse: ACRONYM (Full Name)
    for match in _ACRONYM_INVERSE_RE.finditer(text):
        acronym = match.group(1).strip()
        expansion = _clean_expansion(match.group(2))
        if acronym not in _ACRONYM_BLOCKLIST and len(expansion) > 3:
            pairs.append((acronym, expansion))

    # Pattern B: alias phrases
    for match in _ALIAS_RE.finditer(text):
        name = _clean_expansion(match.group(1))
        alias = _clean_expansion(match.group(2))
        if len(name) > 3 and len(alias) > 1:
            pairs.append((name, alias))

    # Pattern C: hereinafter "X" (legal definitions)
    for match in _HEREINAFTER_RE.finditer(text):
        full_name = _clean_expansion(match.group(1))
        short_name = _clean_expansion(match.group(2))
        if len(full_name) > 3 and 2 < len(short_name) <= 40:
            pairs.append((full_name, short_name))

    # Pattern D: defined term in parentheses (the "Commission")
    for match in _DEFINED_TERM_RE.finditer(text):
        full_name = _clean_expansion(match.group(1))
        defined_term = _clean_expansion(match.group(2))
        if len(full_name) > 3 and 2 < len(defined_term) <= 40:
            pairs.append((full_name, defined_term))

    return pairs


def build_auto_thesaurus(
    db_path: str,
    min_acronym_count: int = 3,
    min_expansion_count: int = 2,
    max_expansion_len: int = 80,
    max_stopword_ratio: float = 0.4,
) -> dict[str, list[dict]]:
    """Scan corpus chunks and extract acronym/alias mappings.

    Returns a dict where each key maps to a list of
    {"term": str, "count": int, "confidence": float} entries.
    """
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    # Prefer Tier-1/Tier-2 sources, scan first 2000 chars of each chunk
    rows = con.execute(
        """
        SELECT c.text, c.heading, c.section_path
        FROM chunks c
        JOIN sources s ON s.source_id = c.source_id
        WHERE s.authority_tier <= 2
        ORDER BY s.authority_tier ASC
        LIMIT 50000
    """
    ).fetchall()

    # If not enough Tier-1/2, also scan remaining
    if len(rows) < 10000:
        extra = con.execute(
            """
            SELECT c.text, c.heading, c.section_path
            FROM chunks c
            JOIN sources s ON s.source_id = c.source_id
            WHERE s.authority_tier > 2
            ORDER BY RANDOM()
            LIMIT 30000
        """
        ).fetchall()
        rows.extend(extra)

    con.close()

    # Count (acronym, expansion) co-occurrences
    pair_counts: Counter = Counter()
    acronym_counts: Counter = Counter()

    for row in rows:
        text = (row["heading"] or "") + " " + (row["text"] or "")
        # Limit to first 2000 chars for speed and quality
        text = text[:2000]
        pairs = extract_acronyms_from_text(text)
        for acronym, expansion in pairs:
            # Validation
            if len(expansion) > max_expansion_len:
                continue
            if _stopword_ratio(expansion) > max_stopword_ratio:
                continue
            pair_counts[(acronym, expansion)] += 1
            acronym_counts[acronym] += 1

    # Filter by minimum counts
    valid_pairs: list[tuple[str, str, int]] = []
    for (acronym, expansion), count in pair_counts.items():
        if (
            acronym_counts[acronym] >= min_acronym_count
            and count >= min_expansion_count
        ):
            valid_pairs.append((acronym, expansion, count))

    # Build bidirectional thesaurus
    thesaurus: dict[str, list[dict]] = defaultdict(list)
    seen_pairs: set[tuple[str, str]] = set()

    for acronym, expansion, count in valid_pairs:
        acr_lower = acronym.lower()
        exp_lower = expansion.lower()

        # Skip if already in manual thesaurus
        if acr_lower in THESAURUS or exp_lower in THESAURUS:
            continue

        # Confidence: based on count relative to acronym total occurrences
        total = acronym_counts[acronym]
        confidence = round(min(count / max(total, 1), 1.0), 2)

        # Add bidirectional mappings
        pair_key = (acr_lower, exp_lower)
        if pair_key not in seen_pairs:
            seen_pairs.add(pair_key)
            thesaurus[acr_lower].append(
                {
                    "term": expansion,
                    "count": count,
                    "confidence": confidence,
                }
            )
            thesaurus[exp_lower].append(
                {
                    "term": acronym,
                    "count": count,
                    "confidence": confidence,
                }
            )

    # Sort entries by count descending
    for key in thesaurus:
        thesaurus[key].sort(key=lambda x: -x["count"])

    return dict(thesaurus)


def main():
    parser = argparse.ArgumentParser(description="Build auto-thesaurus from corpus")
    parser.add_argument("--db-path", default=CURATED_DB_PATH, help="Path to curated.db")
    parser.add_argument(
        "--min-count", type=int, default=3, help="Min acronym occurrences"
    )
    parser.add_argument(
        "--min-expansion", type=int, default=2, help="Min co-occurrence count"
    )
    parser.add_argument(
        "--output", default=None, help="Output path (default: data/auto_thesaurus.json)"
    )
    args = parser.parse_args()

    output = args.output or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data",
        "auto_thesaurus.json",
    )

    if not os.path.exists(args.db_path):
        print(f"Database not found: {args.db_path}")
        sys.exit(1)

    print(f"Scanning corpus at {args.db_path}...")
    thesaurus = build_auto_thesaurus(
        args.db_path,
        min_acronym_count=args.min_count,
        min_expansion_count=args.min_expansion,
    )

    os.makedirs(os.path.dirname(output), exist_ok=True)
    with open(output, "w") as f:
        json.dump(thesaurus, f, indent=2, ensure_ascii=False)

    print(f"Auto-thesaurus: {len(thesaurus)} entries written to {output}")

    # Print top entries
    top = sorted(
        thesaurus.items(), key=lambda kv: max(e["count"] for e in kv[1]), reverse=True
    )
    for key, entries in top[:20]:
        best = entries[0]
        print(
            f"  {key} → {best['term']} (count={best['count']}, conf={best['confidence']})"
        )


if __name__ == "__main__":
    main()
