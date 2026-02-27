#!/usr/bin/env python3
"""Backfill published_year for sources where it is NULL.

Extraction strategy (in priority order):
  1. Year in URL path segments  (e.g. /2024/07/... or /2024-report)
  2. Year in title              (e.g. "Arctic Strategy 2022")
  3. Year from fetched_at       (fallback — when the page was crawled)

Only years in range [1945, 2026] are accepted.
"""
import re
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "curated.db"

YEAR_RE = re.compile(r"(?:^|[/_\-])(\d{4})(?:[/_\-.]|$)")
TITLE_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
MIN_YEAR, MAX_YEAR = 1945, 2026


def extract_year_from_url(url: str) -> int | None:
    """Extract the most likely publication year from URL path."""
    if not url:
        return None
    matches = YEAR_RE.findall(url)
    candidates = [int(y) for y in matches if MIN_YEAR <= int(y) <= MAX_YEAR]
    # Prefer the first year in the path (usually the publication date)
    return candidates[0] if candidates else None


def extract_year_from_title(title: str) -> int | None:
    """Extract year from title string."""
    if not title:
        return None
    matches = TITLE_YEAR_RE.findall(title)
    candidates = [int(y) for y in matches if MIN_YEAR <= int(y) <= MAX_YEAR]
    # Prefer the latest year mentioned (often the most relevant)
    return max(candidates) if candidates else None


def extract_year_from_fetched(fetched_at: str) -> int | None:
    """Extract year from fetched_at timestamp as a last resort."""
    if not fetched_at:
        return None
    m = re.match(r"(\d{4})", fetched_at)
    if m:
        y = int(m.group(1))
        if MIN_YEAR <= y <= MAX_YEAR:
            return y
    return None


def main():
    conn = sqlite3.connect(str(DB))
    cur = conn.cursor()

    # Get all sources missing published_year
    rows = cur.execute("""
        SELECT source_id, canonical_url, title, fetched_at
        FROM sources
        WHERE published_year IS NULL
    """).fetchall()

    print(f"Sources missing published_year: {len(rows)}")

    updated = 0
    by_method = {"url": 0, "title": 0, "fetched_at": 0}

    for source_id, url, title, fetched_at in rows:
        year = extract_year_from_url(url or "")
        method = "url"

        if year is None:
            year = extract_year_from_title(title or "")
            method = "title"

        if year is None:
            year = extract_year_from_fetched(fetched_at or "")
            method = "fetched_at"

        if year is not None:
            cur.execute(
                "UPDATE sources SET published_year = ? WHERE source_id = ?",
                (year, source_id),
            )
            updated += 1
            by_method[method] += 1

    conn.commit()

    # Final stats
    total = cur.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    filled = cur.execute(
        "SELECT COUNT(*) FROM sources WHERE published_year IS NOT NULL"
    ).fetchone()[0]

    conn.close()

    print(f"\nUpdated: {updated} sources")
    print(f"  From URL path:   {by_method['url']}")
    print(f"  From title:      {by_method['title']}")
    print(f"  From fetched_at: {by_method['fetched_at']}")
    print(f"\nCoverage: {filled}/{total} ({100*filled/total:.0f}%)")


if __name__ == "__main__":
    main()
