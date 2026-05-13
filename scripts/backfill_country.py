"""
Backfill country attribution for unassigned sources in curated.db.

Three-pass strategy:
  Pass 1 — URL domain matching (highest confidence)
  Pass 2 — Title/filename pattern matching
  Pass 3 — Chunk content scanning (majority-vote with confidence threshold)

Also tags International Organisation (IO) sources as "International" so they
are not confused with nation-authored content.

After country assignment, re-derives publisher_country and subject_countries
so downstream trust scoring picks up the changes.

Usage:
    python scripts/backfill_country.py              # dry-run (default)
    python scripts/backfill_country.py --apply       # commit changes
    python scripts/backfill_country.py --apply --verbose
"""

import argparse
import logging
import os
import re
import sqlite3
import sys
from collections import Counter
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH, VALID_COUNTRIES, COUNTRY_NORMALIZATION

log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────
# Pass 1: URL domain → country  (highest confidence)
# ─────────────────────────────────────────────────────────────

# International organisations — tagged "International"
_IO_DOMAIN_PATTERNS: list[tuple[re.Pattern, str]] = [
    (
        re.compile(r"arctic-council\.org$|oaarchive\.arctic-council\.org$", re.I),
        "International",
    ),
    (re.compile(r"arcticcouncil\.org$", re.I), "International"),
    (re.compile(r"\.un\.org$|un\.org$", re.I), "International"),
    (re.compile(r"nato\.int$|ccdcoe\.org$", re.I), "International"),
    (re.compile(r"imo\.org$", re.I), "International"),
    (re.compile(r"iaea\.org$", re.I), "International"),
    (re.compile(r"unfccc\.int$", re.I), "International"),
    (re.compile(r"itlos\.org$", re.I), "International"),
    (re.compile(r"isa\.org\.jm$|org\.jm$", re.I), "International"),
    (re.compile(r"iucn\.org$", re.I), "International"),
    (re.compile(r"ospar\.org$", re.I), "International"),
    (re.compile(r"neafc\.org$", re.I), "International"),
    (re.compile(r"ats\.aq$", re.I), "International"),  # Antarctic Treaty
    (re.compile(r"nefco\.int$", re.I), "International"),
    (re.compile(r"arcticparl\.org$", re.I), "International"),
    (
        re.compile(r"nordefco\.org$", re.I),
        "International",
    ),  # Nordic defence cooperation
    (re.compile(r"norden\.org$", re.I), "International"),
    (re.compile(r"iho\.int$", re.I), "International"),
    (re.compile(r"sdwg\.org$", re.I), "International"),  # Arctic Council WG
    (re.compile(r"eppr\.org$", re.I), "International"),  # Arctic Council WG
    (re.compile(r"arcticportal\.org$", re.I), "International"),
    (re.compile(r"arcticcircle\.org$", re.I), "International"),
    (re.compile(r"arcticeconomiccouncil\.com$", re.I), "International"),
    (re.compile(r"arcticcoastguardforum\.com$", re.I), "International"),
    (re.compile(r"globalcryospherewatch\.org$", re.I), "International"),
    (re.compile(r"gtnp\.arcticportal\.org$", re.I), "International"),
    (re.compile(r"arcticbiodiversity\.is$", re.I), "International"),  # CAFF
    (re.compile(r"arcticcentre\.org$", re.I), "International"),
]

# National domains missed by existing ingest patterns
_EXTRA_NATIONAL_DOMAIN_PATTERNS: list[tuple[re.Pattern, str]] = [
    # US
    (re.compile(r"nasa\.gov$", re.I), "US"),
    (re.compile(r"above\.nasa\.gov$", re.I), "US"),
    # Russia
    (re.compile(r"nsra\.ru$|nsr\.rosatom\.ru$", re.I), "Russia"),
    # France
    (re.compile(r"gouv\.fr$", re.I), "France"),
    # Japan
    (re.compile(r"nipr\.ac\.jp$|\.ac\.jp$", re.I), "Japan"),
    # EU
    (
        re.compile(
            r"europa\.eu$|ec\.europa\.eu$|eeas\.europa\.eu$|copernicus\.eu$", re.I
        ),
        "EU",
    ),
    # ESA (European, tag as International)
    (re.compile(r"esa\.int$", re.I), "International"),
]

# Academic / analysis / news domains (no country signal — skip for Pass 1)
_SKIP_DOMAINS = re.compile(
    r"thearcticinstitute\.org$|arcticyearbook\.com$|"
    r"carnegieendowment\.org$|sipri\.org$|swp-berlin\.org$|"
    r"oxfordenergy\.org$|nature\.com$|springer\.com$|cambridge\.org$|"
    r"ucalgary\.ca$|highnorthnews\.com$|arctic\.review$|"
    r"lloyds\.com$|woodmac\.com$|ocimf\.com$|ocimf\.org$|"
    r"farnorthfiber\.com$",
    re.I,
)

# Norway-specific domains not caught by main ingest
_EXTRA_NATIONAL_DOMAIN_PATTERNS.append(
    (re.compile(r"norlights\.com$", re.I), "Norway"),
)

# Indigenous peoples organisations — tag as International
_INDIGENOUS_DOMAINS = re.compile(
    r"inuitcircumpolar\.com$|arcticpeoples\.com$|saamicouncil\.net$|gwichincouncil\.com$",
    re.I,
)


def _url_country(url: str) -> tuple[str | None, str]:
    """Return (country, method) from URL domain. None if no match."""
    if not url:
        return None, ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return None, ""
    if not host:
        return None, ""

    # IO domains
    for pat, country in _IO_DOMAIN_PATTERNS:
        if pat.search(host):
            return country, "url_io"

    # Indigenous organisations
    if _INDIGENOUS_DOMAINS.search(host):
        return "International", "url_indigenous"

    # Extra national domains
    for pat, country in _EXTRA_NATIONAL_DOMAIN_PATTERNS:
        if pat.search(host):
            return country, "url_national"

    return None, ""


# ─────────────────────────────────────────────────────────────
# Pass 2: Title / filename pattern matching
# ─────────────────────────────────────────────────────────────

_TITLE_COUNTRY_PATTERNS: list[tuple[re.Pattern, str]] = [
    # Norway — Storting white papers, Norwegian-specific keywords
    (re.compile(r"Meld\.?\s*St\.|Storting|Prop\.\s*\d+\s*S|stm\d{8,}", re.I), "Norway"),
    (re.compile(r"\bNorway\b|\bNorwegian\b|\bNordic\b.*\bNorway\b", re.I), "Norway"),
    (re.compile(r"new.building.blocks.in.the.north", re.I), "Norway"),
    (re.compile(r"seedvault", re.I), "Norway"),  # Svalbard Global Seed Vault
    # Sweden — FOI (Swedish Defence Research Agency) reports
    (
        re.compile(
            r"\bSweden\b|\bSwedish\b|Ann\s+Linde|Statement.of.Foreign.Policy.20\d{2}",
            re.I,
        ),
        "Sweden",
    ),
    (re.compile(r"FOI-R--\d+--SE", re.I), "Sweden"),  # FOI report IDs
    # Finland — Finnish-language titles
    (
        re.compile(
            r"\bSuomi\b|\bValtioneuvosto\b|Vaarallisimpien|vapauttamisen|edellytykset",
            re.I,
        ),
        "Finland",
    ),
    # US
    (
        re.compile(
            r"\bDOD\b|Department\s+of\s+Defense|Air\s+(?:and\s+Space\s+)?Force|Coast\s+Guard|USCG|"
            r"U\.S\.|GAO-|NOAA|BOEM|USGS|NSF|Ted\s+Stevens|Alaska|Congress\.gov|NSPD|"
            r"DHS\b|CMTS|Blue\s*Arctic|IARPC|Arctic\s*Strategy\.pdf|Navy\s+Arctic|"
            r"National\s+Strategy\s+for\s+the\s+Arctic|Air\s+and\s+Space\s+Forces|"
            r"US\s+military|Report\s+to\s+Congress|GOVPUB|CNAS|"
            r"Promise\s+of\s+the\s+Arctic.*coast.guard|allen-coast-guard|"
            r"arctic-research-crosscut|USA\d{6}",
            re.I,
        ),
        "US",
    ),
    # Russia
    (re.compile(r"\bRussia\b|\bRussian\b|\bMoscow\b|\bKremlin\b", re.I), "Russia"),
    # Denmark / Greenland
    (
        re.compile(
            r"\bDenmark\b|\bDanish\b|\bGreenland\b|\bGreenlandic\b|\bNaalakkersuisut\b",
            re.I,
        ),
        "Denmark",
    ),
    # Finland
    (re.compile(r"\bFinland\b|\bFinnish\b", re.I), "Finland"),
    # Iceland
    (re.compile(r"\bIceland\b|\bIcelandic\b", re.I), "Iceland"),
    # Canada
    (re.compile(r"\bCanada\b|\bCanadian\b", re.I), "Canada"),
    # China
    (re.compile(r"\bChina\b|\bChinese\b|\bPRC\b|\bBeijing\b", re.I), "China"),
    # UK
    (re.compile(r"\bUnited\s+Kingdom\b|\bBritain\b|\bBritish\b|\bUK\b", re.I), "UK"),
    # EU
    (
        re.compile(
            r"\bEU\s+Arctic\b|\bEuropean\s+Union\b|Joint\s+Communication.*EU", re.I
        ),
        "EU",
    ),
    # Japan
    (re.compile(r"\bJapan\b|\bJapanese\b", re.I), "Japan"),
    # South Korea
    (re.compile(r"\bSouth\s+Korea\b|\bKorea\b|\bKorean\b", re.I), "South Korea"),
    # France
    (re.compile(r"\bFrance\b|\bFrench\b", re.I), "France"),
    # India
    (re.compile(r"\bIndia\b|\bIndian\b|Indian_Arctic", re.I), "India"),
    # Germany
    (re.compile(r"\bGermany\b|\bGerman\b|EUROPÄISCHE|MSC_Sonderheft", re.I), "Germany"),
    # International — catch-all IO titles
    (
        re.compile(
            r"Arctic\s+Council|UNCLOS|Law\s+of\s+the\s+Sea|"
            r"CLCS|Submissions.*Commission|"
            r"Indigenous\s+Peoples|ILO.?169|Convention\s+C169|"
            r"Polar\s+Code|IMO\b|MARPOL|SOLAS|"
            r"Antarctic\s+Treaty|"
            r"SAR\s+Agreement|Search\s+and\s+Rescue|"
            r"Svalbard\s+Treaty|"
            r"\bAMAP\b|Arctic\s+Monitoring.*Assessment|"
            r"\bPAME\b|\bCAFF\b|\bEPPR\b|\bSDWG\b|"
            r"AC\s+quickguide|AOA\s+Policy|"
            r"declaration.*resource.*development|"
            r"Onepage-AOA|\bWMO\b|"
            r"High\s+Seas\s+Fisheries.*Agreement|"
            r"Central.*Arctic.*Ocean.*Fisheries|"
            r"Mercury\s+Assessment|Key.Findings.*AMAP|"
            r"INCREASE.*ARCTIC.*SHIPPING|"
            r"Ecosystem.*assessment.*Central.*Arctic|"
            r"REYKJAVIK.*PAME|REYKJAVIK.*Strategic.Plan|"
            r"ICC-Compiled|Food\s+Sovereignty.*Indigenous|"
            r"INDIGENOUS\s+FOOD",
            re.I,
        ),
        "International",
    ),
    # Catch-all filename patterns for local docs
    (re.compile(r"RAND_RR|RAND_RRA", re.I), "US"),  # RAND Corporation → US
    (
        re.compile(r"\bCIGI\b", re.I),
        "Canada",
    ),  # Centre for International Governance Innovation
    (
        re.compile(r"arcticnorthernpolicyframework", re.I),
        "Canada",
    ),  # Canada's Arctic policy
    (
        re.compile(r"Basic\s+Act\s+on\s+Ocean\s+Policy", re.I),
        "Japan",
    ),  # Japan's ocean law
    # US-specific file patterns
    (re.compile(r"Arctic\s+Transportation", re.I), "US"),  # CMTS Arctic Transportation
    (re.compile(r"Permafrost.*Congress|Report.*Congress.*Permafrost", re.I), "US"),
    (re.compile(r"NREL|Fairbanks.*Alaska", re.I), "US"),
    (re.compile(r"arctic-research-crosscut|arctic.methane.blackcarbon", re.I), "US"),
    (re.compile(r"Naval\s+War\s+College|Gaza\s+Flotilla.*Blockade", re.I), "US"),
    # International file patterns
    (re.compile(r"IAEA|TECDOC|te_\d{3,4}|Pub\d{3,4}_web", re.I), "International"),
    (re.compile(r"\bWMO\b|wmo_\d+", re.I), "International"),
    (re.compile(r"Ilulissat|ilulissat", re.I), "International"),
    (
        re.compile(r"Pan.Arctic.*Fisheries|Fisheries.*Governance.*Complex", re.I),
        "International",
    ),
    (re.compile(r"WEF_Arctic|World\s+Economic\s+Forum.*Arctic", re.I), "International"),
    (re.compile(r"Polar\s+Record", re.I), "International"),
    (
        re.compile(r"Northern.*Sea.*Route.*navigation|ocimf.*northern-sea-route", re.I),
        "International",
    ),
    # Country backgrounders from Arctic Institute
    (re.compile(r"\bSingapore\b", re.I), "Singapore"),
    (re.compile(r"\bItaly\b|\bItalian\b", re.I), "Italy"),
    (re.compile(r"\bPoland\b|\bPolish\b", re.I), "Poland"),
    # Denmark (Kingdom = Greenland + Faroe + Denmark)
    (re.compile(r"kod_chairship|Kingdom\s+of\s+Denmark\s+consists", re.I), "Denmark"),
    # Sweden (Lund University researchers)
    (re.compile(r"Lund\s+Universi", re.I), "Sweden"),
    # Misc international
    (re.compile(r"Carnegie\s+Endowment", re.I), "International"),
    (re.compile(r"Tibetan\s+Plateau", re.I), "China"),
    (
        re.compile(r"Lloyd.*Arctic.*opening|Arctic.*opening.*Lloyd", re.I),
        "International",
    ),
    (re.compile(r"AFRICAN\s+FUTURES|Chaillot\s+Paper", re.I), "EU"),
    (
        re.compile(
            r"Safety.*Shipping.*Review|Commercial.*Safety.*Shipping|Allianz\s+Commercial",
            re.I,
        ),
        "International",
    ),
    (re.compile(r"DEVELOPING\s+RENEWABLE.*Arctic|FulbrightArc", re.I), "International"),
    (
        re.compile(r"East\s*asian\s*statEs|East\s+Asian.*Arctic\s+Council", re.I),
        "International",
    ),
    (
        re.compile(r"ARC\.final|permafrost\.pdf", re.I),
        "US",
    ),  # US Arctic Research Commission
    (
        re.compile(
            r"AGREEMENT.*UNREGULATED.*HIGH\s*SEAS|PREV\s*ENT.*UNREGULATED", re.I
        ),
        "International",
    ),
    (re.compile(r"Impacts.*Thawing.*Permafrost.*Residential|85302\.pdf", re.I), "US"),
    (
        re.compile(r"Lindberg.*research.*administrator|27_AY2021_Lindberg", re.I),
        "Sweden",
    ),
]


def _title_country(title: str, url: str) -> tuple[str | None, str]:
    """Return (country, method) from title patterns. Also checks filename and URL."""
    combined = f"{title or ''}"
    # For file:// URLs, extract filename AND full path as extra signal
    if url and url.startswith("file://"):
        path = url.replace("file://", "")
        fname = os.path.basename(path)
        combined = f"{combined} {fname} {path}"
    elif url:
        # Also include the URL itself for web sources (catches domain/path signals)
        combined = f"{combined} {url}"

    for pat, country in _TITLE_COUNTRY_PATTERNS:
        if pat.search(combined):
            return country, "title"

    return None, ""


# ─────────────────────────────────────────────────────────────
# Pass 3: Chunk content scanning  (lowest confidence)
# ─────────────────────────────────────────────────────────────

# Country mention patterns for content scanning — canonical names + demonyms
_CONTENT_COUNTRY_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:United\s+States|U\.S\.|USA|America(?:n)?)\b", re.I), "US"),
    (
        re.compile(r"\b(?:Russia(?:n)?|Moscow|Kremlin|Russian\s+Federation)\b", re.I),
        "Russia",
    ),
    (re.compile(r"\b(?:Norway|Norwegian)\b", re.I), "Norway"),
    (re.compile(r"\b(?:Canada|Canadian)\b", re.I), "Canada"),
    (re.compile(r"\b(?:Denmark|Danish|Greenland(?:ic)?|Faroe)\b", re.I), "Denmark"),
    (re.compile(r"\b(?:Sweden|Swedish)\b", re.I), "Sweden"),
    (re.compile(r"\b(?:Finland|Finnish)\b", re.I), "Finland"),
    (re.compile(r"\b(?:Iceland|Icelandic)\b", re.I), "Iceland"),
    (re.compile(r"\b(?:China|Chinese|PRC|Beijing)\b", re.I), "China"),
    (re.compile(r"\b(?:United\s+Kingdom|Britain|British|UK)\b", re.I), "UK"),
    (re.compile(r"\b(?:Japan|Japanese)\b", re.I), "Japan"),
    (re.compile(r"\b(?:South\s+Korea|Korea(?:n)?)\b", re.I), "South Korea"),
    (re.compile(r"\b(?:France|French)\b", re.I), "France"),
    (re.compile(r"\b(?:India(?:n)?)\b", re.I), "India"),
    (re.compile(r"\b(?:Germany|German)\b", re.I), "Germany"),
    (re.compile(r"\b(?:EU|European\s+Union)\b", re.I), "EU"),
]

# For content scanning, we require a dominant country to have at least this
# fraction of total country mentions to be confident
_CONTENT_DOMINANCE_THRESHOLD = 0.28
_CONTENT_MIN_MENTIONS = 3
_CONTENT_CHUNKS_TO_SCAN = 25


def _content_country(con: sqlite3.Connection, source_id: str) -> tuple[str | None, str]:
    """Scan chunk text for dominant country mentions. Return (country, method)."""
    rows = con.execute(
        "SELECT text FROM chunks WHERE source_id = ? ORDER BY chunk_id LIMIT ?",
        (source_id, _CONTENT_CHUNKS_TO_SCAN),
    ).fetchall()

    if not rows:
        return None, ""

    combined_text = " ".join(r["text"] for r in rows)
    counts: Counter = Counter()
    for pat, country in _CONTENT_COUNTRY_PATTERNS:
        n = len(pat.findall(combined_text))
        if n > 0:
            counts[country] += n

    if not counts:
        return None, ""

    total = sum(counts.values())
    top_country, top_count = counts.most_common(1)[0]

    # If dominant country clearly stands out
    if (
        top_count >= _CONTENT_MIN_MENTIONS
        and (top_count / total) >= _CONTENT_DOMINANCE_THRESHOLD
    ):
        return top_country, f"content({top_count}/{total})"

    # If it's a multi-country document with no clear dominant, tag as International
    # only if there are many mentions spread across 3+ countries
    if total >= 10 and len(counts) >= 3 and (top_count / total) < 0.40:
        return "International", f"content_multi({len(counts)}countries)"

    return None, ""


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────


def backfill_country(db_path: str, apply: bool = False, verbose: bool = False):
    """Run three-pass country assignment on unassigned sources."""
    if not os.path.exists(db_path):
        print(f"Database not found: {db_path}")
        return

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    rows = con.execute(
        "SELECT source_id, title, canonical_url FROM sources WHERE country IS NULL OR country = ''"
    ).fetchall()
    print(f"Found {len(rows)} unassigned sources\n")

    assignments: list[tuple[str, str, str]] = []  # (source_id, country, method)
    still_unassigned: list[dict] = []

    for row in rows:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""

        # Pass 1: URL domain
        country, method = _url_country(url)
        if country:
            assignments.append((sid, country, method))
            continue

        # Pass 2: Title patterns
        country, method = _title_country(title, url)
        if country:
            assignments.append((sid, country, method))
            continue

        # Pass 3: Content scanning
        country, method = _content_country(con, sid)
        if country:
            assignments.append((sid, country, method))
            continue

        still_unassigned.append(
            {"source_id": sid, "title": title[:100], "url": url[:120]}
        )

    # ── Report ──
    assigned_counts: Counter = Counter()
    method_counts: Counter = Counter()
    for _, country, method in assignments:
        assigned_counts[country] += 1
        method_counts[method.split("(")[0]] += 1

    print("=" * 60)
    print("ASSIGNMENT SUMMARY")
    print("=" * 60)
    print(f"  Total unassigned:    {len(rows)}")
    print(f"  Assigned:            {len(assignments)}")
    print(f"  Still unassigned:    {len(still_unassigned)}")
    print()
    print("By country:")
    for c, cnt in assigned_counts.most_common():
        print(f"  {c:20s} {cnt:4d}")
    print()
    print("By method:")
    for m, cnt in method_counts.most_common():
        print(f"  {m:20s} {cnt:4d}")

    if verbose or not apply:
        print()
        print("─" * 60)
        print("ASSIGNMENTS:")
        print("─" * 60)
        for sid, country, method in sorted(assignments, key=lambda x: x[1]):
            title = ""
            for row in rows:
                if row["source_id"] == sid:
                    title = (row["title"] or "")[:70]
                    break
            print(f"  {country:15s} [{method:20s}] {title}")

    if still_unassigned:
        print()
        print("─" * 60)
        print(f"STILL UNASSIGNED ({len(still_unassigned)}):")
        print("─" * 60)
        for s in still_unassigned:
            print(f"  {s['source_id']:20s} {s['title'][:70]}")
            print(f"    URL: {s['url']}")

    # ── Apply ──
    if apply:
        print()
        print("=" * 60)
        print("APPLYING CHANGES...")
        print("=" * 60)
        cursor = con.cursor()
        for sid, country, method in assignments:
            cursor.execute(
                "UPDATE sources SET country = ? WHERE source_id = ?",
                (country, sid),
            )
        con.commit()
        print(f"  Updated {len(assignments)} sources")

        # Re-derive subject_countries for newly tagged sources
        _refresh_subject_countries(con, [sid for sid, _, _ in assignments])
        con.commit()
        print("  Refreshed subject_countries")

        # Count remaining
        remaining = con.execute(
            "SELECT COUNT(*) FROM sources WHERE country IS NULL OR country = ''"
        ).fetchone()[0]
        print(f"  Remaining unassigned: {remaining}")

        # Show updated distribution
        print()
        print("Updated country distribution:")
        dist = con.execute(
            "SELECT COALESCE(country, 'NULL') as c, COUNT(*) as cnt FROM sources GROUP BY c ORDER BY cnt DESC"
        ).fetchall()
        for d in dist:
            print(f"  {d['c']:20s} {d['cnt']:4d}")

        # Count chunks now attributed
        attributed = con.execute(
            "SELECT COUNT(*) FROM chunks c JOIN sources s ON c.source_id = s.source_id WHERE s.country IS NOT NULL AND s.country != ''"
        ).fetchone()[0]
        total_chunks = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        print(
            f"\n  Attributed chunks: {attributed}/{total_chunks} ({100 * attributed / total_chunks:.1f}%)"
        )

    else:
        print("\n  DRY RUN — use --apply to commit changes")

    con.close()


def _refresh_subject_countries(con: sqlite3.Connection, source_ids: list[str]):
    """Re-derive subject_countries for the given sources using title+url+country."""
    for sid in source_ids:
        row = con.execute(
            "SELECT title, canonical_url, country FROM sources WHERE source_id = ?",
            (sid,),
        ).fetchone()
        if not row:
            continue
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        country = row["country"] or ""

        text = f"{title} {url}".lower()
        found: set[str] = set()

        for c in VALID_COUNTRIES:
            if c.lower() in text:
                found.add(c)
        for alias, canonical in COUNTRY_NORMALIZATION.items():
            if alias in text:
                found.add(canonical)
        if country and country in VALID_COUNTRIES:
            found.add(country)

        subj = ",".join(sorted(found)) if found else None
        con.execute(
            "UPDATE sources SET subject_countries = COALESCE(subject_countries, ?) WHERE source_id = ?",
            (subj, sid),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Backfill country for unassigned sources"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Commit changes (default: dry-run)"
    )
    parser.add_argument("--verbose", action="store_true", help="Show all assignments")
    parser.add_argument("--db", default=CURATED_DB_PATH, help="Path to curated.db")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    backfill_country(args.db, apply=args.apply, verbose=args.verbose)
