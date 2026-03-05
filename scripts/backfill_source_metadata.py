"""
Backfill authority_tier, published_year, doc_type, and instrument
for all existing sources in curated.db.

Idempotent: uses COALESCE to preserve already-populated fields.
Canonicalizes doc_type values to the standard taxonomy.

Usage: python scripts/backfill_source_metadata.py
"""
import datetime
import logging
import os
import re
import sqlite3
import sys

log = logging.getLogger(__name__)

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH
from urllib.parse import urlparse


# ── Canonical doc_type mapping ──
# The ingest classifier emits short labels; we canonicalize to a stable taxonomy
# so retrieval preferences never silently miss due to label mismatch.
CANONICAL_DOC_TYPE: dict[str, str] = {
    "treaty": "treaty_text",
    "legislation": "statute_regulation",
    "strategy": "official_policy_strategy",
    "academic": "analysis_report",
    "commentary": "analysis_report",
    "news": "news",
}

# Valid canonical values (superset — includes types that aren't emitted by
# the current classifier but may appear after manual edits or future classifiers)
CANONICAL_DOC_TYPE_SET = frozenset({
    "treaty_text",
    "statute_regulation",
    "official_policy_strategy",
    "doctrine_manual",
    "guidance_memo",
    "press_release_statement",
    "analysis_report",
    "news",
    "web_other",
    "unknown",
})


def canonicalize_doc_type(raw: str | None) -> str:
    """Canonicalize a raw doc_type label to the standard taxonomy."""
    if not raw:
        return "unknown"
    raw_lower = raw.strip().lower()
    # Already canonical?
    if raw_lower in CANONICAL_DOC_TYPE_SET:
        return raw_lower
    # Map from ingest classifier output
    mapped = CANONICAL_DOC_TYPE.get(raw_lower)
    if mapped:
        return mapped
    return "unknown"


# ── Classification patterns (reused from ingest_curated.py) ──

_DOC_TYPE_PATTERNS = [
    (re.compile(r'treaty|convention|protocol|agreement|accord', re.I), 'treaty'),
    (re.compile(r'\bact\b|statute|regulation|code of|law\b|decree|executive\s*order|directive|proclamation', re.I), 'legislation'),
    (re.compile(r'strategy|strategic|policy|white\s*paper|doctrine|framework|plan\b|roadmap|national\s*security', re.I), 'strategy'),
    (re.compile(r'journal|review|research|study|working\s*paper|thesis|dissertation', re.I), 'academic'),
    (re.compile(r'analysis|commentary|brief|assessment|evaluation|overview|fact\s*sheet|testimony', re.I), 'commentary'),
    (re.compile(r'news|press|release|statement|announcement|reuters|tass|xinhua', re.I), 'news'),
]

_INSTRUMENT_PATTERNS = [
    (re.compile(r'unclos|law\s*of\s*the\s*sea|montego\s*bay|article\s*\d+.*unclos', re.I), 'UNCLOS'),
    (re.compile(r'\bnato\b|north\s*atlantic|collective\s*defense|allied\s*command', re.I), 'NATO'),
    (re.compile(r'arctic\s*council|caff|eppr|pame|sdwg|amap', re.I), 'Arctic Council'),
    (re.compile(r'\bimo\b|marpol|solas|polar\s*code|stcw|mepc', re.I), 'IMO'),
    (re.compile(r'ilo\s*(convention)?\s*169|indigenous.*convention', re.I), 'ILO 169'),
    (re.compile(r'svalbard|spitsbergen', re.I), 'Svalbard Treaty'),
    (re.compile(r'un\s*charter|united\s*nations\s*charter', re.I), 'UN Charter'),
    (re.compile(r'paris\s*agreement|unfccc|climate\s*convention', re.I), 'Paris Agreement'),
    (re.compile(r'search\s*and\s*rescue|sar\s*agreement|aeronautical.*sar', re.I), 'SAR Agreement'),
    (re.compile(r'continental\s*shelf\s*commission|clcs|outer\s*limits', re.I), 'CLCS'),
]


def _classify_doc_type(title: str, url: str) -> str | None:
    """Classify document type from title and URL patterns."""
    combined = f"{title} {url}".lower()
    for pat, doc_type in _DOC_TYPE_PATTERNS:
        if pat.search(combined):
            return doc_type
    return None


def _classify_instrument(title: str, url: str) -> str | None:
    """Classify which legal instrument/framework a document relates to."""
    combined = f"{title} {url}".lower()
    for pat, instrument in _INSTRUMENT_PATTERNS:
        if pat.search(combined):
            return instrument
    return None


# ── Domain trust patterns (reused from source_quality.py) ──

_TRUSTED_TIER1_DOMAINS = re.compile(
    r'\.gov$|\.gov\.\w+$|\.mil$|'
    r'imo\.org$|un\.org$|nato\.int$|arcticcouncil\.org$|arctic-council\.org$|iho\.int$|'
    r'regjeringen\.no$|stortinget\.no$|government\.se$|riksdagen\.se$|'
    r'government\.no$|valtioneuvosto\.fi$|government\.is$|'
    r'kremlin\.ru$|mid\.ru$|mnr\.gov\.ru$|arctic\.gov\.ru$|government\.ru$|mil\.ru$|'
    r'gc\.ca$|canada\.ca$'
    # NOTE: samediggi.no, norden.org → official_adjacent; npolar.no, fni.no, nupi.no → official_adjacent;
    # sipri.org → analytical_secondary.  These are handled by _OFFICIAL_ADJACENT_DOMAINS / _ANALYSIS_DOMAINS.
)

_TRUSTED_TIER2_DOMAINS = re.compile(
    r'csis\.org$|rand\.org$|brookings\.edu$|cfr\.org$|chathamhouse\.org$|'
    r'thearcticinstitute\.org$|highnorthnews\.com$|'
    r'\.edu$|\.ac\.\w+$|reuters\.com$|bbc\.co\.uk$|bbc\.com$'
)


def _extract_hostname(url: str) -> str:
    """Extract lowercase hostname from URL.  Returns '' on failure.

    Uses urlparse().hostname (not .netloc) to strip port numbers and avoid
    None, ensuring consistent matching against anchored domain regexes.
    """
    if not url:
        return ""
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception as e:
        log.warning("Failed to extract hostname from URL %s: %s", url, e)
        return ""


def _is_trusted_domain(url: str) -> int:
    """Check domain trust level. Returns 1 (tier1), 2 (tier2), or 0 (unknown)."""
    host = _extract_hostname(url)
    if not host:
        return 0
    if _TRUSTED_TIER1_DOMAINS.search(host):
        return 1
    if _TRUSTED_TIER2_DOMAINS.search(host):
        return 2
    return 0


# ── Authority tier derivation ──

def _derive_authority_tier(doc_type: str | None, tier: str, url: str) -> int:
    """Derive authority_tier from doc_type + source tier + domain trust.

    Tier 1: Primary law (treaty_text, statute_regulation)
            OR trusted domain (.gov/.mil/.int) with legal doc type
    Tier 2: Official policy (official_policy_strategy, doctrine_manual, guidance_memo)
            AND (curated OR trusted domain)
    Tier 3: Everything else (analysis_report, news, unknown, web)
    """
    canonical = canonicalize_doc_type(doc_type)
    domain_trust = _is_trusted_domain(url)

    # Tier 1: primary law
    if canonical in ("treaty_text", "statute_regulation"):
        return 1

    # Tier 1: trusted domain with strong doc_type signal
    if domain_trust == 1 and canonical in ("official_policy_strategy", "doctrine_manual", "guidance_memo"):
        return 1

    # Tier 2: official policy from curated or trusted sources
    if canonical in ("official_policy_strategy", "doctrine_manual", "guidance_memo"):
        if tier == "curated" or domain_trust <= 2:
            return 2

    # Tier 2: curated sources from trusted domains even without strong doc_type
    if tier == "curated" and domain_trust == 1:
        return 2

    # Tier 3: everything else
    return 3


# ── Source perspective classification ──
# Perspective = authorship relationship to the nation, NOT trustworthiness.
# Classification is best-effort; quasi-governmental bodies may be imperfect.
# Hierarchy order (first match wins) is the defense against misclassification.

# Government-affiliated research institutions with formal mandates/funding
# but independent publication (not central government authorship).
_OFFICIAL_ADJACENT_DOMAINS = re.compile(
    r'npolar\.no$|fni\.no$|nupi\.no$|'            # Norwegian Polar Inst, Fridtjof Nansen Inst, NUPI
    r'norden\.org$|'                                # Nordic Council of Ministers
    r'rosatom\.ru$|nsra\.ru$|nsr\.rosatom\.ru$|'    # Russian state corp (nuclear/Arctic fleet operator)
    r'samediggi\.no$'                               # Sami Parliament (indigenous governance body)
)

# Think tanks & analysis organisations.
# SIPRI: independent international institute — highly credible but not government-authored.
_ANALYSIS_DOMAINS = re.compile(
    r'csis\.org$|rand\.org$|brookings\.edu$|cfr\.org$|chathamhouse\.org$|'
    r'thearcticinstitute\.org$|carnegieendowment\.org$|swp-berlin\.org$|'
    r'ecfr\.eu$|europeanleadershipnetwork\.org$|wilsoncenter\.org$|'
    r'russiancouncil\.ru$|asil\.org$|russiamatters\.org$|iiss\.org$|rusi\.org$|'
    r'sipri\.org$'
)

# News outlets — all domains fully anchored with $.
_NEWS_DOMAINS = re.compile(
    r'reuters\.com$|bbc\.co\.uk$|bbc\.com$|highnorthnews\.com$|'
    r'tass\.com$|xinhuanet\.com$|xinhua\.com$|news\.xinhuanet\.com$|'
    r'arctictoday\.com$|barentsobserver\.com$|thebarentsobserver\.com$'
)

# Title-based opinion detection.
_OPINION_TITLE_PATTERNS = re.compile(
    r'\bopinion\b|\beditorial\b|\bop[\-\s]?ed\b|\bcommentary\b|\bperspective\b|\bviewpoint\b',
    re.IGNORECASE,
)

# Academic domain pattern (not in _ANALYSIS_DOMAINS).
_ACADEMIC_DOMAIN_RE = re.compile(r'\.edu$|\.ac\.\w+$')

# Academic title heuristic — reinforces .edu classification for pure research.
_ACADEMIC_TITLE_RE = re.compile(
    r'\bjournal\b|\breview\b|\bresearch\b|\bstudy\b|\bthesis\b|\bdissertation\b|\bworking\s*paper\b',
    re.IGNORECASE,
)


def _derive_source_perspective(doc_type: str | None, url: str, title: str) -> str:
    """Derive source authorship perspective from domain + doc_type + title signals.

    Classification hierarchy (first match wins):
      1. opinion        — Title matches opinion/editorial patterns
      2. official_primary — Tier-1 government/IGO domain (.gov, .mil, kremlin.ru, un.org, …)
      3. official_adjacent — Gov-affiliated research (NPI, Rosatom, Sami Parliament, …)
      4. news_reporting  — Known news domains OR doc_type='news'
      5. analytical_secondary — Think-tank/analysis domains
      6. academic_research — .edu/.ac.* domains OR academic doc_type with research titles
      7. analytical_secondary — Remaining analysis_report doc_types (fallback)
      8. unknown

    Does NOT take a ``tier`` parameter — derives domain trust internally via
    ``_is_trusted_domain(url)`` to avoid caller mismatch (curated vs authority tier).
    """
    canonical = canonicalize_doc_type(doc_type)
    host = _extract_hostname(url)

    # 1. Opinion filter (title-based, checked first)
    if _OPINION_TITLE_PATTERNS.search(title or ""):
        return "opinion"

    # 2. Official primary — government/IGO domain (Tier-1 trust)
    if _is_trusted_domain(url) == 1:
        return "official_primary"

    # 3. Official adjacent — government-affiliated research/state corps
    if host and _OFFICIAL_ADJACENT_DOMAINS.search(host):
        return "official_adjacent"

    # 4. News reporting
    if (host and _NEWS_DOMAINS.search(host)) or canonical == "news":
        return "news_reporting"

    # 5. Analytical secondary — think tanks (checked before .edu to catch
    #    policy centres on .edu like brookings.edu, which is in _ANALYSIS_DOMAINS)
    if host and _ANALYSIS_DOMAINS.search(host):
        return "analytical_secondary"

    # 6. Academic research — pure academic domains + research title heuristic
    if host and _ACADEMIC_DOMAIN_RE.search(host):
        return "academic_research"
    if canonical == "analysis_report" and _ACADEMIC_TITLE_RE.search(title or ""):
        return "academic_research"

    # 7. Remaining analysis_report doc_types → analytical secondary
    if canonical == "analysis_report":
        return "analytical_secondary"

    # 8. Fallback
    return "unknown"


# ── Published year extraction ──

_YEAR_PATTERN = re.compile(r'\b(19\d{2}|20\d{2})\b')
_CURRENT_YEAR = datetime.datetime.now().year


def _extract_year(title: str, url: str) -> int | None:
    """Extract published year from title or URL.

    Checks title first (highest confidence), then URL path.
    Clamps to 1945–current_year+1 to prevent garbage.
    """
    for text in [title or "", url or ""]:
        match = _YEAR_PATTERN.search(text)
        if match:
            year = int(match.group(1))
            if 1945 <= year <= _CURRENT_YEAR + 1:
                return year
    return None


# ── Main backfill ──

def backfill(db_path: str):
    """Backfill metadata for all sources with missing fields.

    Idempotent: uses COALESCE to preserve already-populated values.
    """
    if not os.path.exists(db_path):
        print(f"Database not found: {db_path}")
        return

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    # Ensure columns exist (safe migration)
    for col, col_type, default in [
        ("doc_type", "TEXT", None),
        ("instrument", "TEXT", None),
        ("authority_tier", "INTEGER", "3"),
        ("published_year", "INTEGER", None),
        ("source_perspective", "TEXT", "'unknown'"),
    ]:
        try:
            default_clause = f" DEFAULT {default}" if default else ""
            con.execute(f"ALTER TABLE sources ADD COLUMN {col} {col_type}{default_clause}")
        except sqlite3.OperationalError:
            pass

    # Ensure indexes
    try:
        con.execute("CREATE INDEX IF NOT EXISTS idx_sources_authority_tier ON sources(authority_tier)")
    except Exception as e:
        log.warning("Failed to create idx_sources_authority_tier index: %s", e)
    try:
        con.execute("CREATE INDEX IF NOT EXISTS idx_sources_perspective ON sources(source_perspective)")
    except Exception as e:
        log.warning("Failed to create idx_sources_perspective index: %s", e)

    con.commit()

    # Fetch all sources that may need classification
    rows = con.execute(
        "SELECT source_id, title, canonical_url, tier, doc_type, instrument, "
        "authority_tier, published_year, source_perspective FROM sources"
    ).fetchall()

    updated = 0
    skipped = 0

    for row in rows:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        tier = row["tier"] or "web"

        # Classify
        raw_doc_type = _classify_doc_type(title, url)
        canonical_dt = canonicalize_doc_type(raw_doc_type)
        instrument = _classify_instrument(title, url)
        authority_tier = _derive_authority_tier(raw_doc_type, tier, url)
        published_year = _extract_year(title, url)
        source_perspective = _derive_source_perspective(raw_doc_type, url, title)

        # Check if anything needs updating
        existing_dt = row["doc_type"]
        existing_inst = row["instrument"]
        existing_tier = row["authority_tier"]
        existing_year = row["published_year"]
        existing_perspective = row["source_perspective"] if "source_perspective" in row.keys() else None

        needs_update = False
        if not existing_dt and canonical_dt != "unknown":
            needs_update = True
        if not existing_inst and instrument:
            needs_update = True
        if existing_tier is None or existing_tier == 3:
            if authority_tier < 3:
                needs_update = True
        if not existing_year and published_year:
            needs_update = True
        if (not existing_perspective or existing_perspective == "unknown") and source_perspective != "unknown":
            needs_update = True

        # Also canonicalize existing doc_type if it's in raw form
        if existing_dt and existing_dt in CANONICAL_DOC_TYPE:
            canonical_dt = canonicalize_doc_type(existing_dt)
            needs_update = True

        if not needs_update:
            skipped += 1
            continue

        # Update with COALESCE to preserve existing values
        con.execute(
            """UPDATE sources SET
                doc_type = CASE
                    WHEN doc_type IS NULL OR doc_type = '' THEN ?
                    WHEN doc_type IN ('treaty','legislation','strategy','academic','commentary','news') THEN ?
                    ELSE doc_type
                END,
                instrument = COALESCE(NULLIF(instrument, ''), ?),
                authority_tier = CASE
                    WHEN authority_tier IS NULL OR authority_tier = 3 THEN MIN(COALESCE(authority_tier, 3), ?)
                    ELSE authority_tier
                END,
                published_year = COALESCE(published_year, ?),
                source_perspective = CASE
                    WHEN source_perspective IS NULL OR source_perspective = '' OR source_perspective = 'unknown' THEN ?
                    ELSE source_perspective
                END
            WHERE source_id = ?""",
            (canonical_dt, canonical_dt, instrument, authority_tier, published_year, source_perspective, sid),
        )
        updated += 1

    con.commit()
    con.close()
    print(f"Backfilled {updated} sources ({skipped} already populated, {len(rows)} total)")


if __name__ == "__main__":
    backfill(CURATED_DB_PATH)
