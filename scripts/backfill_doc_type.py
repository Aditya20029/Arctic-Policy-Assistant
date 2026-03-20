"""
Backfill doc_type for the 592 sources stuck at 'unknown'.

Strategy:
  1. source_perspective = official_primary → official_policy_strategy (unless title says otherwise)
  2. Title pattern matching for treaty/statute/news/academic/analysis
  3. source_perspective fallback (analytical→analysis_report, academic→analysis_report, news→news)

Usage:
    python scripts/backfill_doc_type.py              # dry-run
    python scripts/backfill_doc_type.py --apply
"""

import argparse
import logging
import os
import re
import sqlite3
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH
from scripts.backfill_source_metadata import canonicalize_doc_type

log = logging.getLogger(__name__)

# Title → doc_type patterns (checked in order, first match wins)
_PATTERNS: list[tuple[re.Pattern, str]] = [
    (
        re.compile(
            r"treaty|convention|protocol|agreement|accord|UNCLOS|Law\s+of\s+the\s+Sea|Svalbard\s+Treaty|ILO.?169|Charter",
            re.I,
        ),
        "treaty_text",
    ),
    (
        re.compile(
            r"\bact\b|statute|regulation|code\s+of|decree|executive\s*order|directive|proclamation|Federal\s+Register|law\s+on\b|Basic\s+Act",
            re.I,
        ),
        "statute_regulation",
    ),
    (
        re.compile(
            r"strategy|strategic|policy|white\s*paper|doctrine|framework|plan\b|roadmap|national\s*security|blueprint|declaration|chairmanship|engagement",
            re.I,
        ),
        "official_policy_strategy",
    ),
    (
        re.compile(
            r"journal|review\s+(?:of|volume)|research\s+(?:paper|article)|thesis|dissertation|working\s*paper|yearbook|Polar\s+Record",
            re.I,
        ),
        "analysis_report",
    ),
    (
        re.compile(
            r"analysis|commentary|brief(?:ing)?|assessment|evaluation|overview|fact\s*sheet|testimony|report(?!\s+to\s+the\s+Storting)|backgrounder|implications|perspectives|challenges|opportunities",
            re.I,
        ),
        "analysis_report",
    ),
    (
        re.compile(
            r"news|press|release|statement|announcement|reuters|tass|xinhua|BBC|Statista",
            re.I,
        ),
        "news",
    ),
]

# Perspective → fallback doc_type (if no title match)
_PERSPECTIVE_FALLBACK = {
    "official_primary": "official_policy_strategy",
    "official_adjacent": "official_policy_strategy",
    "analytical_secondary": "analysis_report",
    "academic_research": "analysis_report",
    "news_reporting": "news",
    "opinion": "analysis_report",
}


def backfill_doc_type(db_path: str, apply: bool = False):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    rows = con.execute(
        "SELECT source_id, title, canonical_url, source_perspective "
        "FROM sources WHERE doc_type IS NULL OR doc_type = '' OR doc_type = 'unknown'"
    ).fetchall()
    print(f"Found {len(rows)} sources with unknown doc_type\n")

    updates: list[tuple[str, str, str]] = []  # (sid, new_doc_type, method)

    for row in rows:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        perspective = row["source_perspective"] or "unknown"

        combined = title
        if url and url.startswith("file://"):
            combined += " " + os.path.basename(url.replace("file://", ""))

        # Title pattern match
        matched = False
        for pat, dt in _PATTERNS:
            if pat.search(combined):
                updates.append((sid, canonicalize_doc_type(dt), "title"))
                matched = True
                break

        if not matched:
            fb = _PERSPECTIVE_FALLBACK.get(perspective)
            if fb:
                updates.append((sid, fb, "perspective"))
            # else stays unknown

    dt_counts: Counter = Counter()
    method_counts: Counter = Counter()
    for _, dt, method in updates:
        dt_counts[dt] += 1
        method_counts[method] += 1

    remaining = len(rows) - len(updates)
    print(f"  Reclassified:  {len(updates)}")
    print(f"  Still unknown: {remaining}\n")
    print("By doc_type:")
    for d, c in dt_counts.most_common():
        print(f"  {d:30s} {c:4d}")
    print("\nBy method:")
    for m, c in method_counts.most_common():
        print(f"  {m:30s} {c:4d}")

    if apply:
        cur = con.cursor()
        for sid, dt, _ in updates:
            cur.execute(
                "UPDATE sources SET doc_type = ? WHERE source_id = ?", (dt, sid)
            )
        con.commit()
        print(f"\nApplied {len(updates)} updates")
        print("\nFinal doc_type distribution:")
        for r in con.execute(
            "SELECT COALESCE(doc_type,'NULL'), COUNT(*) FROM sources GROUP BY 1 ORDER BY 2 DESC"
        ).fetchall():
            print(f"  {r[0]:30s} {r[1]:4d}")
    else:
        print("\n  DRY RUN — use --apply to commit")
    con.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    p.add_argument("--db", default=CURATED_DB_PATH)
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO)
    backfill_doc_type(args.db, apply=args.apply)
