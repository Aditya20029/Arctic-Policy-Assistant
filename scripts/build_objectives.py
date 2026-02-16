"""
Extract government agency objectives from curated chunks using heuristic keyword matching.
Populates the objectives + objectives_fts tables.

Usage:
    python scripts/build_objectives.py --mode heuristic
"""
import argparse
import hashlib
import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH

# Heuristic: sentences containing these markers are likely objective statements
OBJECTIVE_MARKERS = re.compile(
    r'\b(objective|aim|priority|shall|will\s+(?:ensure|support|strengthen|promote|protect|maintain|develop|enhance|advance|establish|seek|pursue))'
    r'|(?:must\s+(?:ensure|support|strengthen|protect|maintain))'
    r'|\b(committed\s+to|seeks\s+to|aims\s+to|strives\s+to|endeavo[u]?rs?\s+to)'
    # Legal/policy terms for better recall on formal policy language
    r'|\b(sovereign\s+rights?|territorial\s+(?:claim|integrity|waters?))'
    r'|\b(transit\s+passage|innocent\s+passage|right\s+of\s+(?:passage|navigation|access))'
    r'|\b(exclusive\s+economic\s+zone|continental\s+shelf\s+claim)'
    r'|\b(freedom\s+of\s+navigation|maritime\s+(?:security|sovereignty|jurisdiction|boundary))'
    r'|\b(equal\s+access|non-discriminat|treaty\s+(?:obligation|right|provision))'
    r'|\b(internal\s+waters|international\s+strait|polar\s+code|ice.class)'
    r'|\b(arctic\s+(?:strategy|policy|sovereignty|security|cooperation|council))'
    r'|\b(military\s+(?:presence|exercise|buildup|modernization|patrol))'
    r'|\b(icebreaker|search\s+and\s+rescue|environmental\s+protection)'
    r'|\b(indigenous\s+(?:rights?|people|self.determination)|reindeer\s+herding)'
    r'|\b(offshore\s+(?:drilling|exploration|leasing)|moratorium)',
    re.IGNORECASE,
)

# Negative filters: sentences matching these are NOT real objectives
_NEGATION_RE = re.compile(
    r'\b(shall\s+not|will\s+not|won\'t|cannot|must\s+not|did\s+not|does\s+not|do\s+not)\b',
    re.IGNORECASE,
)
_PAST_TENSE_RE = re.compile(
    r'\b(was\s+committed|were\s+committed|had\s+sought|previously\s+aimed|formerly|in\s+\d{4}\s*,?\s*(?:the|a))\b',
    re.IGNORECASE,
)
_CONDITIONAL_RE = re.compile(
    r'\b(would\s+(?:ensure|support|strengthen)|could\s+(?:ensure|support)|if\s+(?:the|a)\b.{0,40}\b(?:shall|will|must))',
    re.IGNORECASE,
)
_PROCEDURAL_RE = re.compile(
    r'\b(shall\s+meet|shall\s+convene|shall\s+report|shall\s+submit|shall\s+notify|shall\s+enter\s+into\s+force|committee\s+shall|board\s+shall|council\s+shall)\b',
    re.IGNORECASE,
)


def _is_false_positive(sent: str) -> bool:
    """Filter out sentences that look like objectives but aren't."""
    if _NEGATION_RE.search(sent):
        return True
    if _PAST_TENSE_RE.search(sent):
        return True
    if _CONDITIONAL_RE.search(sent):
        return True
    if _PROCEDURAL_RE.search(sent):
        return True
    return False

# Country detection patterns
COUNTRY_PATTERNS = {
    "US": re.compile(r'\b(United\s+States|U\.?S\.?A?\.?|American|US\s+(?:Navy|Coast\s+Guard|DoD|Department|NOAA|EPA|DOI|State\s+Department))\b', re.IGNORECASE),
    "Russia": re.compile(r'\b(Russia|Russian\s+Federation|Kremlin|Rosatom|Northern\s+Fleet)\b', re.IGNORECASE),
    "Norway": re.compile(r'\b(Norway|Norwegian|Norw\.|Svalbard|Barents)\b', re.IGNORECASE),
    "Denmark": re.compile(r'\b(Denmark|Danish|Greenland|Naalakkersuisut|Kingdom\s+of\s+Denmark)\b', re.IGNORECASE),
    "Sweden": re.compile(r'\b(Sweden|Swedish|S[aá]mi)\b', re.IGNORECASE),
    "Finland": re.compile(r'\b(Finland|Finnish)\b', re.IGNORECASE),
    "Iceland": re.compile(r'\b(Iceland|Icelandic|Althingi)\b', re.IGNORECASE),
    "Canada": re.compile(r'\b(Canada|Canadian)\b', re.IGNORECASE),
    "China": re.compile(r'\b(China|Chinese|PRC|Beijing)\b', re.IGNORECASE),
}

# Agency detection patterns
AGENCY_PATTERNS = {
    "US": {
        "DoD": re.compile(r'\b(DoD|Department\s+of\s+Defense|Pentagon|U\.?S\.?\s*Navy|Coast\s+Guard|USCG|military|armed\s+forces|FONOP|freedom\s+of\s+navigation|naval|NORTHCOM|INDOPACOM|EUCOM)\b', re.IGNORECASE),
        "State Department": re.compile(r'\b(State\s+Department|Secretary\s+of\s+State|diplom|foreign\s+(?:policy|affairs|relations)|ambassador|bilateral|multilateral|treaty|international\s+law|UNCLOS)\b', re.IGNORECASE),
        "DHS": re.compile(r'\b(DHS|Department\s+of\s+Homeland\s+Security|homeland\s+security|critical\s+infrastructure|border\s+security|aviation\s+security|maritime\s+security|cybersecurity|TSA|Coast\s+Guard\s+(?:security|patrol))\b', re.IGNORECASE),
        "Treasury": re.compile(r'\b(Treasury|Department\s+of\s+the\s+Treasury|sanction|financial\s+enforcement|OFAC|anti-money\s+laundering|sanctions?\s+evasion|economic\s+sanction|financial\s+intelligence)\b', re.IGNORECASE),
        "NOAA": re.compile(r'\b(NOAA|National\s+Oceanic|weather|ocean|marine\s+(?:research|science)|hydrographic|sea\s+ice|climate\s+(?:monitoring|research))\b', re.IGNORECASE),
        "DOI": re.compile(r'\b(DOI|Department\s+of\s+(?:the\s+)?Interior|BLM|Fish\s+and\s+Wildlife|BOEM|offshore\s+leasing|wildlife\s+refuge)\b', re.IGNORECASE),
        "DOE": re.compile(r'\b(DOE|Department\s+of\s+Energy|energy\s+(?:security|development|independence)|nuclear\s+(?:energy|power)|icebreaker\s+(?:fleet|program))\b', re.IGNORECASE),
        "EPA": re.compile(r'\b(EPA|Environmental\s+Protection\s+Agency|environmental\s+(?:protection|regulation|standard)|pollution|emission)\b', re.IGNORECASE),
        "NSC": re.compile(r'\b(NSC|National\s+Security\s+Council|national\s+security\s+(?:strategy|interest|objective|priority))\b', re.IGNORECASE),
        "Commerce Department": re.compile(r'\b(Commerce\s+Department|trade\s+(?:route|policy)|shipping\s+(?:lane|operator|industry)|commercial\s+(?:shipping|transit|navigation|operator|vessel)|economic\s+(?:impact|burden|interest))\b', re.IGNORECASE),
        "NASA": re.compile(r'\b(NASA|satellite|remote\s+sensing|earth\s+observation)\b', re.IGNORECASE),
        "Arctic Executive Steering Committee": re.compile(r'\b(AESC|Arctic\s+Executive|interagency\s+Arctic)\b', re.IGNORECASE),
    },
    "Norway": {
        "Ministry of Defence": re.compile(r'\b(Norwegian\s+(?:military|defence|armed\s+forces)|Forsvaret|Ministry\s+of\s+Defence|Norwegian\s+Navy|border\s+guard|surveillance|NATO\s+(?:ally|member))\b', re.IGNORECASE),
        "Ministry of Foreign Affairs": re.compile(r'\b(Norwegian\s+(?:foreign|diplomacy)|Ministry\s+of\s+Foreign\s+Affairs|High\s+North|northern\s+(?:policy|strategy|dimension)|Barents\s+cooperation|Nordic\s+Council)\b', re.IGNORECASE),
        "Ministry of Justice": re.compile(r'\b(Ministry\s+of\s+Justice|Justisdepartementet|Norwegian\s+(?:police|prosecution)|legal\s+authority|investigation|law\s+enforcement|criminal\s+justice)\b', re.IGNORECASE),
        "Norwegian Coast Guard": re.compile(r'\b(Norwegian\s+Coast\s+Guard|Kystvakten|maritime\s+(?:patrol|enforcement|surveillance)|vessel\s+(?:inspection|detention|control)|fisheries\s+(?:inspection|enforcement))\b', re.IGNORECASE),
        "Sámediggi": re.compile(r'\b(Sámediggi|Norwegian\s+S[aá]mi\s+Parliament|S[aá]mi\s+(?:Parliament|people|community|rights)|indigenous\s+(?:consultation|rights|self-determination)|reindeer\s+(?:herding|grazing)|traditional\s+lands)\b', re.IGNORECASE),
        "Ministry of Trade and Fisheries": re.compile(r'\b(fisher|aquaculture|marine\s+(?:harvest|resource)|fish\s+stock|quota|Svalbard\s+(?:fisheries|protection\s+zone))\b', re.IGNORECASE),
        "Ministry of Economic Affairs": re.compile(r'\b(Economic\s+Affairs|Nærings|trade\s+(?:ministry|department)|economic\s+(?:development|impact|policy|interest)|business\s+(?:development|regulation))\b', re.IGNORECASE),
        "Norwegian Petroleum Directorate": re.compile(r'\b(NPD|petroleum\s+directorate|oil\s+and\s+gas|continental\s+shelf|offshore\s+(?:drilling|exploration)|Statoil|Equinor)\b', re.IGNORECASE),
        "Norwegian Polar Institute": re.compile(r'\b(Polar\s+Institute|polar\s+research|MOSJ|Svalbard\s+(?:research|science))\b', re.IGNORECASE),
        "Ministry of Climate and Environment": re.compile(r'\b(climate\s+(?:policy|change|adaptation)|environment\s+(?:ministry|protection)|biodiversity|conservation|marine\s+protected)\b', re.IGNORECASE),
        "Governor of Svalbard": re.compile(r'\b(Sysselmann|Sysselmester|Governor\s+of\s+Svalbard|Svalbard\s+(?:Treaty|administration|governance))\b', re.IGNORECASE),
    },
    "Russia": {
        "Ministry of Defence": re.compile(r'\b(Russian\s+(?:military|armed\s+forces|navy)|Northern\s+Fleet|naval\s+(?:doctrine|base|presence)|military\s+(?:buildup|modernization|base))\b', re.IGNORECASE),
        "Rosatom": re.compile(r'\b(Rosatom|nuclear\s+icebreaker|Northern\s+Sea\s+Route\s+(?:administration|authority)|NSR\s+(?:administration|transit|permit))\b', re.IGNORECASE),
        "Ministry of Natural Resources": re.compile(r'\b(natural\s+resources|mineral\s+(?:extraction|development)|continental\s+shelf\s+(?:claim|submission)|Lomonosov\s+Ridge|seabed\s+claim)\b', re.IGNORECASE),
        "Ministry of Foreign Affairs": re.compile(r'\b(Russian\s+(?:foreign|diplom)|Lavrov|Russian\s+(?:position|stance|claim)|sovereignty\s+(?:claim|assertion)|territorial\s+(?:claim|water|integrity))\b', re.IGNORECASE),
        "Ministry of Transport": re.compile(r'\b(transit\s+(?:passage|right|route)|shipping\s+(?:lane|regulation|permit)|navigation\s+(?:law|regulation|requirement|restriction))\b', re.IGNORECASE),
    },
    "Denmark": {
        "Ministry of Foreign Affairs": re.compile(r'\b(Danish\s+(?:foreign|diplomacy)|Kingdom\s+Strategy|Danish\s+(?:Arctic|defense)|Faroe|realm)\b', re.IGNORECASE),
        "Naalakkersuisut": re.compile(r'\b(Naalakkersuisut|Greenland\s+(?:government|self-government|Home\s+Rule|premier|parliament)|Inatsisartut)\b', re.IGNORECASE),
        "Danish Defence": re.compile(r'\b(Danish\s+(?:military|defence|navy)|Joint\s+Arctic\s+Command|Thule|Station\s+Nord)\b', re.IGNORECASE),
    },
    "Sweden": {
        "Ministry of Foreign Affairs": re.compile(r'\b(Swedish\s+(?:foreign|Arctic|government)\s+(?:policy|strategy|position)|Sweden.{0,20}(?:policy|strategy))\b', re.IGNORECASE),
        "Sami Parliament": re.compile(r'\b(S[aá]mi\s+(?:Parliament|people|community|rights)|indigenous\s+(?:rights|people|self-determination)|reindeer\s+herding)\b', re.IGNORECASE),
        "Swedish Armed Forces": re.compile(r'\b(Swedish\s+(?:military|armed\s+forces|navy|defence)|Gotland|total\s+defence)\b', re.IGNORECASE),
    },
    "Finland": {
        "Ministry of Foreign Affairs": re.compile(r'\b(Finnish\s+(?:foreign|Arctic|government)|Finland.{0,20}(?:policy|strategy))\b', re.IGNORECASE),
        "Finnish Defence Forces": re.compile(r'\b(Finnish\s+(?:military|defence|armed|border\s+guard)|Lapland\s+(?:brigade|border))\b', re.IGNORECASE),
    },
    "Iceland": {
        "Ministry of Foreign Affairs": re.compile(r'\b(Icelandic\s+(?:foreign|government|Arctic)|Iceland.{0,20}(?:policy|strategy))\b', re.IGNORECASE),
        "Icelandic Coast Guard": re.compile(r'\b(Icelandic\s+(?:Coast\s+Guard|maritime)|Keflavik)\b', re.IGNORECASE),
    },
    "Canada": {
        "DND": re.compile(r'\b(Canadian\s+(?:military|armed\s+forces|navy|defence)|DND|NORAD|Northwest\s+Passage|Canadian\s+Arctic\s+(?:sovereignty|patrol))\b', re.IGNORECASE),
        "Global Affairs Canada": re.compile(r'\b(Canadian\s+(?:foreign|diplomacy)|Global\s+Affairs|Arctic\s+Council\s+(?:chair|leadership))\b', re.IGNORECASE),
    },
    "China": {
        "Ministry of Foreign Affairs": re.compile(r'\b(Chinese\s+(?:foreign|diplomacy|government)|near-Arctic\s+state|Polar\s+Silk\s+Road|Belt\s+and\s+Road)\b', re.IGNORECASE),
        "PLA Navy": re.compile(r'\b(PLA\s+Navy|PLAN|Chinese\s+(?:military|naval|navy)|Xuelong|Snow\s+Dragon)\b', re.IGNORECASE),
    },
}

# Abbreviations that should NOT trigger a sentence split
_ABBREV = r'(?<!\bU\.S)(?<!\bU\.K)(?<!\bE\.U)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bNo)(?<!\bArt)(?<!\bVol)(?<!\bEq)(?<!\bSt)(?<!\bGen)(?<!\bAdm)(?<!\bSgt)(?<!\bLt)(?<!\bCol)(?<!\bFig)(?<!\bSec)(?<!\bInc)(?<!\bCorp)(?<!\bEst)'
SENTENCE_SPLIT = re.compile(_ABBREV + r'(?<=[.!?])\s+(?=[A-Z])')


def _obj_id(country: str, text: str) -> str:
    h = hashlib.sha256(f"{country}:{text}".encode()).hexdigest()[:10]
    return f"{country[:2].upper()}-{h}"


def _detect_country(text: str) -> str:
    scores = {}
    for country, pat in COUNTRY_PATTERNS.items():
        matches = pat.findall(text)
        if matches:
            scores[country] = len(matches)
    if not scores:
        return "Unknown"
    return max(scores, key=scores.get)


def _detect_agency(country: str, sentence: str, chunk_text: str = "") -> str:
    """Try to detect agency from sentence first, then fall back to full chunk context."""
    agencies = AGENCY_PATTERNS.get(country, {})
    # First pass: match in the sentence itself
    for agency_name, pat in agencies.items():
        if pat.search(sentence):
            return agency_name
    # Second pass: match in the broader chunk text
    if chunk_text and chunk_text != sentence:
        for agency_name, pat in agencies.items():
            if pat.search(chunk_text):
                return agency_name
    return "(unmapped)"


def heuristic_extract(db_path: str) -> int:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    # Clear existing objectives
    cur.execute("DELETE FROM objectives")
    cur.execute("DELETE FROM objectives_fts")

    chunks = cur.execute("SELECT source_id, chunk_id, text, location FROM chunks").fetchall()
    print(f"Scanning {len(chunks)} chunks for objective statements...")

    count = 0
    seen = set()

    for chunk in chunks:
        text = chunk["text"] or ""
        sentences = SENTENCE_SPLIT.split(text)

        for sent in sentences:
            sent = sent.strip()
            if len(sent) < 30 or len(sent) > 500:
                continue
            if not OBJECTIVE_MARKERS.search(sent):
                continue
            if _is_false_positive(sent):
                continue

            country = _detect_country(sent)
            if country == "Unknown":
                # Try broader context from full chunk
                country = _detect_country(text)

            agency = _detect_agency(country, sent, text)
            obj_id = _obj_id(country, sent)

            if obj_id in seen:
                continue
            seen.add(obj_id)

            cur.execute(
                "INSERT OR REPLACE INTO objectives(objective_id, country, agency, objective_text, source_id, chunk_id, location) VALUES(?,?,?,?,?,?,?)",
                (obj_id, country, agency, sent, chunk["source_id"], chunk["chunk_id"], chunk["location"]),
            )
            cur.execute(
                "INSERT INTO objectives_fts(rowid, objective_text) VALUES(last_insert_rowid(), ?)",
                (sent,),
            )
            count += 1

    con.commit()
    con.close()
    return count


def main():
    parser = argparse.ArgumentParser(description="Build objectives registry from curated chunks")
    parser.add_argument("--mode", choices=["heuristic"], default="heuristic", help="Extraction mode")
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found. Run init_db.py + ingest_curated.py first.")
        raise SystemExit(1)

    if args.mode == "heuristic":
        count = heuristic_extract(CURATED_DB_PATH)
        print(f"\nDone: extracted {count} objectives (heuristic mode)")

        # Print country breakdown
        con = sqlite3.connect(CURATED_DB_PATH)
        rows = con.execute("SELECT country, COUNT(*) as cnt FROM objectives GROUP BY country ORDER BY cnt DESC").fetchall()
        con.close()
        print("\nObjectives by country:")
        for r in rows:
            print(f"  {r[0]:20s} {r[1]:5d}")


if __name__ == "__main__":
    main()
