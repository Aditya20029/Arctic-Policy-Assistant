#!/usr/bin/env python3
"""Backfill published_year for sources where it is NULL or falsely set to 2026.

Extraction strategy (in priority order):
  1. GAO/report number parsing   (e.g. GAO-16-453 → 2016)
  2. Year in title               (e.g. "Arctic Strategy 2022")
  3. Year in URL path segments   (e.g. /2024/07/... or /2024-report)
  4. Chunk content scanning      (first 5 chunks, extract years, pick mode)

Never uses fetched_at — that caused the original 2026 false positives.

Usage:
    python scripts/backfill_published_year.py            # dry-run
    python scripts/backfill_published_year.py --apply
"""

import argparse
import re
import sqlite3
from collections import Counter
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "curated.db"

TITLE_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
URL_YEAR_RE = re.compile(r"(?:^|[/_\-])(\d{4})(?:[/_\-.]|$)")
# GAO report numbers: GAO-YY-NNNNNN where YY is 2-digit year
GAO_RE = re.compile(r"GAO-(\d{2})-\d+")
# Meld. St. patterns: "Meld. St. 7 (2011-2012)" or "Meld. St. 7 (2011–2012)"
MELD_RE = re.compile(r"Meld\.?\s*St\.?\s*\d+\s*\((\d{4})")
MIN_YEAR, MAX_YEAR = 1945, 2025  # cap at 2025 — nothing should be 2026


def _extract_year_title(title: str) -> int | None:
    """Extract year from title, with special handling for report numbers."""
    if not title:
        return None
    # GAO reports: GAO-16-453 → 2016
    gao = GAO_RE.search(title)
    if gao:
        yy = int(gao.group(1))
        year = 2000 + yy if yy < 50 else 1900 + yy
        if MIN_YEAR <= year <= MAX_YEAR:
            return year
    # Meld. St. (Norwegian white papers)
    meld = MELD_RE.search(title)
    if meld:
        year = int(meld.group(1))
        if MIN_YEAR <= year <= MAX_YEAR:
            return year
    # General year extraction — prefer latest year in title
    matches = TITLE_YEAR_RE.findall(title)
    candidates = [int(y) for y in matches if MIN_YEAR <= int(y) <= MAX_YEAR]
    return max(candidates) if candidates else None


def _extract_year_url(url: str) -> int | None:
    """Extract year from URL path segments."""
    if not url or url.startswith("file://"):
        return None  # local files have no meaningful year in path
    matches = URL_YEAR_RE.findall(url)
    candidates = [int(y) for y in matches if MIN_YEAR <= int(y) <= MAX_YEAR]
    return candidates[0] if candidates else None


def _extract_year_content(con: sqlite3.Connection, source_id: str) -> int | None:
    """Scan first 5 chunks for year mentions, return most common valid year."""
    rows = con.execute(
        "SELECT text FROM chunks WHERE source_id = ? ORDER BY chunk_id LIMIT 5",
        (source_id,),
    ).fetchall()
    if not rows:
        return None
    text = " ".join(r[0] for r in rows)
    matches = TITLE_YEAR_RE.findall(text)
    candidates = [int(y) for y in matches if MIN_YEAR <= int(y) <= MAX_YEAR]
    if not candidates:
        return None
    # Pick the most common year (often the publication year repeated in headers)
    counts = Counter(candidates)
    top_year, top_count = counts.most_common(1)[0]
    # Only use if it appears at least twice (avoid noise)
    if top_count >= 2:
        return top_year
    # Fallback: pick the latest year mentioned
    return max(candidates)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--db", type=str, default=str(DB))
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row

    # Phase 1: Fix false 2026 values
    bad_2026 = con.execute(
        "SELECT source_id, title, canonical_url FROM sources WHERE published_year = 2026"
    ).fetchall()
    print(f"Phase 1: {len(bad_2026)} sources with published_year=2026 to fix\n")

    fixes_2026: list[tuple[str, int | None, str]] = []
    for row in bad_2026:
        sid, title, url = (
            row["source_id"],
            row["title"] or "",
            row["canonical_url"] or "",
        )
        year = _extract_year_title(title)
        method = "title"
        if year is None:
            year = _extract_year_url(url)
            method = "url"
        if year is None:
            year = _extract_year_content(con, sid)
            method = "content"
        # If we still get 2026 or nothing, set to NULL (honest unknown)
        if year and year >= 2026:
            year = None
            method = "reset_null"
        fixes_2026.append((sid, year, method))

    fixed_count = sum(1 for _, y, _ in fixes_2026 if y is not None)
    reset_count = sum(1 for _, y, _ in fixes_2026 if y is None)
    print(f"  Fixed with real year: {fixed_count}")
    print(f"  Reset to NULL:        {reset_count}")

    # Phase 2: Fill NULLs
    nulls = con.execute(
        "SELECT source_id, title, canonical_url FROM sources WHERE published_year IS NULL"
    ).fetchall()
    print(f"\nPhase 2: {len(nulls)} sources with NULL published_year\n")

    fills: list[tuple[str, int, str]] = []
    by_method: Counter = Counter()
    for row in nulls:
        sid, title, url = (
            row["source_id"],
            row["title"] or "",
            row["canonical_url"] or "",
        )
        year = _extract_year_title(title)
        method = "title"
        if year is None:
            year = _extract_year_url(url)
            method = "url"
        if year is None:
            year = _extract_year_content(con, sid)
            method = "content"
        if year and MIN_YEAR <= year <= MAX_YEAR:
            fills.append((sid, year, method))
            by_method[method] += 1

    print(f"  Filled: {len(fills)}")
    print(f"  Still NULL: {len(nulls) - len(fills)}")
    print(f"  By method: {dict(by_method.most_common())}")

    if args.apply:
        cur = con.cursor()
        # Apply 2026 fixes
        for sid, year, _ in fixes_2026:
            cur.execute(
                "UPDATE sources SET published_year = ? WHERE source_id = ?", (year, sid)
            )
        # Apply NULL fills
        for sid, year, _ in fills:
            cur.execute(
                "UPDATE sources SET published_year = ? WHERE source_id = ?", (year, sid)
            )
        con.commit()
        print(f"\nApplied {fixed_count + reset_count + len(fills)} updates")

        # Final distribution
        print("\nYear distribution (top 15):")
        for r in con.execute(
            "SELECT COALESCE(CAST(published_year AS TEXT),'NULL'), COUNT(*) FROM sources GROUP BY 1 ORDER BY 2 DESC LIMIT 15"
        ).fetchall():
            print(f"  {r[0]:6s} {r[1]:4d}")

        remaining_null = con.execute(
            "SELECT COUNT(*) FROM sources WHERE published_year IS NULL"
        ).fetchone()[0]
        print(
            f"\nRemaining NULL: {remaining_null}/{con.execute('SELECT COUNT(*) FROM sources').fetchone()[0]}"
        )
    else:
        print("\n  DRY RUN — use --apply to commit")

    con.close()


if __name__ == "__main__":
    main()
