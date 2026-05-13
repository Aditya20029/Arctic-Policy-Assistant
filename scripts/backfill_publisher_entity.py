"""
Backfill publisher_entity for the 944 sources where it's NULL.

Derives entity name from country + source_perspective + title/URL patterns.

Usage:
    python scripts/backfill_publisher_entity.py            # dry-run
    python scripts/backfill_publisher_entity.py --apply
"""

import argparse
import os
import re
import sqlite3
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH

# Country + perspective → default entity name
_COUNTRY_GOV_ENTITY = {
    "US": "US Government",
    "Russia": "Russian Government",
    "Norway": "Norwegian Government",
    "Canada": "Government of Canada",
    "Denmark": "Kingdom of Denmark",
    "Sweden": "Government of Sweden",
    "Finland": "Government of Finland",
    "Iceland": "Government of Iceland",
    "China": "Government of China",
    "UK": "UK Government",
    "EU": "European Union",
    "Japan": "Government of Japan",
    "South Korea": "Government of South Korea",
    "India": "Government of India",
    "France": "Government of France",
    "Germany": "Government of Germany",
    "International": "International Organization",
}

# Title/URL → specific entity (checked before country fallback)
_ENTITY_PATTERNS: list[tuple[re.Pattern, str]] = [
    # US agencies
    (
        re.compile(r"GAO-|Government\s+Accountability", re.I),
        "US Government Accountability Office",
    ),
    (re.compile(r"NOAA|National\s+Oceanic", re.I), "NOAA"),
    (re.compile(r"Coast\s+Guard|USCG", re.I), "US Coast Guard"),
    (
        re.compile(r"Department\s+of\s+Defense|DOD|Pentagon", re.I),
        "US Department of Defense",
    ),
    (re.compile(r"Department\s+of\s+State|state\.gov", re.I), "US Department of State"),
    (re.compile(r"Air\s+(?:and\s+Space\s+)?Force", re.I), "US Air Force"),
    (re.compile(r"Navy\s+Arctic|Naval\s+War\s+College|usni\.org", re.I), "US Navy"),
    (re.compile(r"Army\s+in\s+the\s+Arctic|Regaining\s+Arctic", re.I), "US Army"),
    (re.compile(r"NASA|nasa\.gov", re.I), "NASA"),
    (
        re.compile(r"Congress|Congressional|Senate|House\s+of\s+Rep", re.I),
        "US Congress",
    ),
    (re.compile(r"BOEM|Bureau\s+of\s+Ocean", re.I), "BOEM"),
    (re.compile(r"White\s*House|whitehouse", re.I), "White House"),
    # Norway
    (re.compile(r"Storting|Meld\.\s*St", re.I), "Norwegian Storting"),
    (re.compile(r"regjeringen|Norwegian\s+Government", re.I), "Norwegian Government"),
    (
        re.compile(r"Norwegian\s+Polar\s+Institute|npolar", re.I),
        "Norwegian Polar Institute",
    ),
    # Russia
    (re.compile(r"Kremlin|kremlin\.ru", re.I), "Office of the President of Russia"),
    (
        re.compile(r"mid\.ru|Ministry\s+of\s+Foreign", re.I),
        "Ministry of Foreign Affairs (Russia)",
    ),
    (re.compile(r"Rosatom", re.I), "Rosatom"),
    # International
    (re.compile(r"Arctic\s+Council", re.I), "Arctic Council"),
    (re.compile(r"UNCLOS|Law\s+of\s+the\s+Sea|CLCS", re.I), "United Nations"),
    (re.compile(r"\bNATO\b|nato\.int", re.I), "NATO"),
    (
        re.compile(r"\bIMO\b|imo\.org|Polar\s+Code|MARPOL", re.I),
        "International Maritime Organization",
    ),
    (re.compile(r"\bIAEA\b|iaea\.org", re.I), "IAEA"),
    (re.compile(r"\bAMAP\b|Arctic\s+Monitoring", re.I), "AMAP"),
    (re.compile(r"\bPAME\b", re.I), "PAME"),
    (re.compile(r"\bCAFF\b|Conservation\s+of\s+Arctic\s+Flora", re.I), "CAFF"),
    (re.compile(r"EUR-Lex|European\s+Commission|EEAS", re.I), "European Commission"),
    # Think tanks
    (re.compile(r"\bSIPRI\b", re.I), "SIPRI"),
    (re.compile(r"\bCSIS\b", re.I), "CSIS"),
    (re.compile(r"\bRAND\b", re.I), "RAND Corporation"),
    (re.compile(r"Brookings", re.I), "Brookings Institution"),
    (re.compile(r"Chatham\s+House", re.I), "Chatham House"),
    (re.compile(r"Carnegie", re.I), "Carnegie Endowment"),
    (re.compile(r"Arctic\s+Institute", re.I), "Arctic Institute"),
    (re.compile(r"Wilson\s+Center", re.I), "Wilson Center"),
    (re.compile(r"\bCIGI\b", re.I), "CIGI"),
    (re.compile(r"World\s+Economic\s+Forum|WEF", re.I), "World Economic Forum"),
    # Media
    (re.compile(r"Reuters", re.I), "Reuters"),
    (re.compile(r"\bBBC\b", re.I), "BBC"),
    (re.compile(r"High\s+North\s+News", re.I), "High North News"),
    (re.compile(r"Arctic\s+Today", re.I), "Arctic Today"),
    (re.compile(r"Barents\s+Observer", re.I), "Barents Observer"),
    # Academic
    (re.compile(r"Arctic\s+Yearbook", re.I), "Arctic Yearbook"),
    (re.compile(r"Cambridge\s+University", re.I), "Cambridge University Press"),
    (re.compile(r"Nature\s+(?:Reviews|Communications)", re.I), "Nature"),
    (re.compile(r"Springer", re.I), "Springer"),
    # Nordic
    (re.compile(r"NORDEFCO", re.I), "NORDEFCO"),
    (re.compile(r"Nordic\s+Council", re.I), "Nordic Council of Ministers"),
    # Indigenous
    (re.compile(r"Inuit\s+Circumpolar", re.I), "Inuit Circumpolar Council"),
    (re.compile(r"Sami\s+Council|Sámiráđđi|Samediggi", re.I), "Sami Council"),
    # Denmark/Greenland
    (re.compile(r"Naalakkersuisut", re.I), "Government of Greenland"),
    # Sweden specific
    (
        re.compile(r"FOI-R--|Swedish\s+Defence\s+Research", re.I),
        "Swedish Defence Research Agency (FOI)",
    ),
    # Canada specific
    (re.compile(r"Gordon\s+Foundation", re.I), "Gordon Foundation"),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--db", default=CURATED_DB_PATH)
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row

    rows = con.execute(
        "SELECT source_id, title, canonical_url, country, source_perspective "
        "FROM sources WHERE publisher_entity IS NULL"
    ).fetchall()
    print(f"Found {len(rows)} sources with NULL publisher_entity\n")

    updates: list[tuple[str, str]] = []
    for row in rows:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        country = row["country"] or ""
        perspective = row["source_perspective"] or ""
        combined = f"{title} {url}"

        entity = None
        # Try specific patterns first
        for pat, ent in _ENTITY_PATTERNS:
            if pat.search(combined):
                entity = ent
                break

        # Fallback: country + official perspective → government entity
        if (
            not entity
            and perspective in ("official_primary", "official_adjacent")
            and country in _COUNTRY_GOV_ENTITY
        ):
            entity = _COUNTRY_GOV_ENTITY[country]

        if entity:
            updates.append((sid, entity))

    entity_counts = Counter(e for _, e in updates)
    print(f"  Filled: {len(updates)}")
    print(f"  Still NULL: {len(rows) - len(updates)}\n")
    print("Top entities:")
    for e, c in entity_counts.most_common(15):
        print(f"  {e:45s} {c:4d}")

    if args.apply:
        cur = con.cursor()
        for sid, entity in updates:
            cur.execute(
                "UPDATE sources SET publisher_entity = ? WHERE source_id = ?",
                (entity, sid),
            )
        con.commit()
        print(f"\nApplied {len(updates)} updates")
        remaining = con.execute(
            "SELECT COUNT(*) FROM sources WHERE publisher_entity IS NULL"
        ).fetchone()[0]
        print(f"Remaining NULL: {remaining}/1076")
    else:
        print("\n  DRY RUN — use --apply to commit")
    con.close()


if __name__ == "__main__":
    main()
