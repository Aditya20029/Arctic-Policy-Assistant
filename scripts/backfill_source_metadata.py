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
CANONICAL_DOC_TYPE_SET = frozenset(
    {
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
    }
)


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
    (re.compile(r"treaty|convention|protocol|agreement|accord", re.I), "treaty"),
    (
        re.compile(
            r"\bact\b|statute|regulation|code of|law\b|decree|executive\s*order|directive|proclamation",
            re.I,
        ),
        "legislation",
    ),
    (
        re.compile(
            r"strategy|strategic|policy|white\s*paper|doctrine|framework|plan\b|roadmap|national\s*security",
            re.I,
        ),
        "strategy",
    ),
    (
        re.compile(
            r"journal|review|research|study|working\s*paper|thesis|dissertation", re.I
        ),
        "academic",
    ),
    (
        re.compile(
            r"analysis|commentary|brief|assessment|evaluation|overview|fact\s*sheet|testimony",
            re.I,
        ),
        "commentary",
    ),
    (
        re.compile(
            r"news|press|release|statement|announcement|reuters|tass|xinhua", re.I
        ),
        "news",
    ),
]

_INSTRUMENT_PATTERNS = [
    (
        re.compile(
            r"unclos|law\s*of\s*the\s*sea|montego\s*bay|article\s*\d+.*unclos", re.I
        ),
        "UNCLOS",
    ),
    (
        re.compile(
            r"\bnato\b|north\s*atlantic|collective\s*defense|allied\s*command", re.I
        ),
        "NATO",
    ),
    (re.compile(r"arctic\s*council|caff|eppr|pame|sdwg|amap", re.I), "Arctic Council"),
    (re.compile(r"\bimo\b|marpol|solas|polar\s*code|stcw|mepc", re.I), "IMO"),
    (re.compile(r"ilo\s*(convention)?\s*169|indigenous.*convention", re.I), "ILO 169"),
    (re.compile(r"svalbard|spitsbergen", re.I), "Svalbard Treaty"),
    (re.compile(r"un\s*charter|united\s*nations\s*charter", re.I), "UN Charter"),
    (
        re.compile(r"paris\s*agreement|unfccc|climate\s*convention", re.I),
        "Paris Agreement",
    ),
    (
        re.compile(r"search\s*and\s*rescue|sar\s*agreement|aeronautical.*sar", re.I),
        "SAR Agreement",
    ),
    (re.compile(r"continental\s*shelf\s*commission|clcs|outer\s*limits", re.I), "CLCS"),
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
    r"\.gov$|\.gov\.\w+$|\.mil$|"
    r"imo\.org$|un\.org$|nato\.int$|arcticcouncil\.org$|arctic-council\.org$|iho\.int$|"
    r"regjeringen\.no$|stortinget\.no$|government\.se$|riksdagen\.se$|"
    r"government\.no$|valtioneuvosto\.fi$|government\.is$|"
    r"kremlin\.ru$|mid\.ru$|mnr\.gov\.ru$|arctic\.gov\.ru$|government\.ru$|mil\.ru$|"
    r"gc\.ca$|canada\.ca$"
    # NOTE: samediggi.no, norden.org → official_adjacent; npolar.no, fni.no, nupi.no → official_adjacent;
    # sipri.org → analytical_secondary.  These are handled by _OFFICIAL_ADJACENT_DOMAINS / _ANALYSIS_DOMAINS.
)

_TRUSTED_TIER2_DOMAINS = re.compile(
    r"csis\.org$|rand\.org$|brookings\.edu$|cfr\.org$|chathamhouse\.org$|"
    r"thearcticinstitute\.org$|highnorthnews\.com$|"
    r"\.edu$|\.ac\.\w+$|reuters\.com$|bbc\.co\.uk$|bbc\.com$"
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
    if domain_trust == 1 and canonical in (
        "official_policy_strategy",
        "doctrine_manual",
        "guidance_memo",
    ):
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
    r"npolar\.no$|fni\.no$|nupi\.no$|"  # Norwegian Polar Inst, Fridtjof Nansen Inst, NUPI
    r"norden\.org$|"  # Nordic Council of Ministers
    r"rosatom\.ru$|nsra\.ru$|nsr\.rosatom\.ru$|"  # Russian state corp (nuclear/Arctic fleet operator)
    r"samediggi\.no$"  # Sami Parliament (indigenous governance body)
)

# Think tanks & analysis organisations.
# SIPRI: independent international institute — highly credible but not government-authored.
_ANALYSIS_DOMAINS = re.compile(
    r"csis\.org$|rand\.org$|brookings\.edu$|cfr\.org$|chathamhouse\.org$|"
    r"thearcticinstitute\.org$|carnegieendowment\.org$|swp-berlin\.org$|"
    r"ecfr\.eu$|europeanleadershipnetwork\.org$|wilsoncenter\.org$|"
    r"russiancouncil\.ru$|asil\.org$|russiamatters\.org$|iiss\.org$|rusi\.org$|"
    r"sipri\.org$"
)

# News outlets — all domains fully anchored with $.
_NEWS_DOMAINS = re.compile(
    r"reuters\.com$|bbc\.co\.uk$|bbc\.com$|highnorthnews\.com$|"
    r"tass\.com$|xinhuanet\.com$|xinhua\.com$|news\.xinhuanet\.com$|"
    r"arctictoday\.com$|barentsobserver\.com$|thebarentsobserver\.com$"
)

# Title-based opinion detection.
_OPINION_TITLE_PATTERNS = re.compile(
    r"\bopinion\b|\beditorial\b|\bop[\-\s]?ed\b|\bcommentary\b|\bperspective\b|\bviewpoint\b",
    re.IGNORECASE,
)

# Academic domain pattern (not in _ANALYSIS_DOMAINS).
_ACADEMIC_DOMAIN_RE = re.compile(r"\.edu$|\.ac\.\w+$")

# Academic title heuristic — reinforces .edu classification for pure research.
_ACADEMIC_TITLE_RE = re.compile(
    r"\bjournal\b|\breview\b|\bresearch\b|\bstudy\b|\bthesis\b|\bdissertation\b|\bworking\s*paper\b",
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


# ── Phase 1.1: Publisher/authorship derivation ──

# Domain → publisher_country mapping (government/IGO domains)
_PUBLISHER_COUNTRY_MAP: list[tuple[re.Pattern, str]] = [
    # US
    (re.compile(r"\.gov$|\.mil$", re.I), "US"),
    (
        re.compile(r"state\.gov$|defense\.gov$|whitehouse\.gov$|congress\.gov$", re.I),
        "US",
    ),
    # Russia
    (
        re.compile(
            r"kremlin\.ru$|mid\.ru$|mnr\.gov\.ru$|arctic\.gov\.ru$|government\.ru$|mil\.ru$|minpromtorg\.gov\.ru$",
            re.I,
        ),
        "Russia",
    ),
    (re.compile(r"rosatom\.ru$|nsra\.ru$", re.I), "Russia"),
    # Norway
    (
        re.compile(
            r"regjeringen\.no$|stortinget\.no$|government\.no$|samediggi\.no$", re.I
        ),
        "Norway",
    ),
    (re.compile(r"npolar\.no$|fni\.no$|nupi\.no$", re.I), "Norway"),
    # Denmark
    (
        re.compile(r"\.dk$.*gov|naalakkersuisut\.gl$|stm\.dk$|um\.dk$|fmn\.dk$", re.I),
        "Denmark",
    ),
    # Sweden
    (re.compile(r"government\.se$|riksdagen\.se$", re.I), "Sweden"),
    # Finland
    (re.compile(r"valtioneuvosto\.fi$|\.fi$.*gov", re.I), "Finland"),
    # Iceland
    (re.compile(r"government\.is$|althingi\.is$", re.I), "Iceland"),
    # Canada
    (re.compile(r"gc\.ca$|canada\.ca$", re.I), "Canada"),
    # China
    (re.compile(r"\.gov\.cn$|xinhua\.com$|xinhuanet\.com$", re.I), "China"),
    # UK
    (re.compile(r"\.gov\.uk$", re.I), "UK"),
]

# Domain → publisher_entity mapping
_PUBLISHER_ENTITY_MAP: list[tuple[re.Pattern, str]] = [
    (re.compile(r"kremlin\.ru$"), "Office of the President of Russia"),
    (re.compile(r"mid\.ru$"), "Ministry of Foreign Affairs (Russia)"),
    (re.compile(r"state\.gov$"), "US Department of State"),
    (re.compile(r"defense\.gov$"), "US Department of Defense"),
    (re.compile(r"regjeringen\.no$"), "Norwegian Government"),
    (re.compile(r"un\.org$"), "United Nations"),
    (re.compile(r"nato\.int$"), "NATO"),
    (re.compile(r"imo\.org$"), "International Maritime Organization"),
    (re.compile(r"arcticcouncil\.org$|arctic-council\.org$"), "Arctic Council"),
    (re.compile(r"csis\.org$"), "CSIS"),
    (re.compile(r"rand\.org$"), "RAND Corporation"),
    (re.compile(r"brookings\.edu$"), "Brookings Institution"),
    (re.compile(r"cfr\.org$"), "Council on Foreign Relations"),
    (re.compile(r"chathamhouse\.org$"), "Chatham House"),
    (re.compile(r"reuters\.com$"), "Reuters"),
    (re.compile(r"bbc\.co\.uk$|bbc\.com$"), "BBC"),
    (re.compile(r"thearcticinstitute\.org$"), "Arctic Institute"),
    (re.compile(r"highnorthnews\.com$"), "High North News"),
    (re.compile(r"sipri\.org$"), "SIPRI"),
    (re.compile(r"gc\.ca$|canada\.ca$"), "Government of Canada"),
    (re.compile(r"npolar\.no$"), "Norwegian Polar Institute"),
    (re.compile(r"nupi\.no$"), "NUPI"),
    (re.compile(r"fni\.no$"), "Fridtjof Nansen Institute"),
]

# Domain → publisher_type mapping
_PUBLISHER_TYPE_MAP: list[tuple[re.Pattern, str]] = [
    (
        re.compile(
            r"kremlin\.ru$|whitehouse\.gov$|regjeringen\.no$|government\.(no|se|is|ru)$|valtioneuvosto\.fi$|gc\.ca$|canada\.ca$",
            re.I,
        ),
        "government_ministry",
    ),
    (re.compile(r"mid\.ru$|state\.gov$|um\.dk$", re.I), "government_ministry"),
    (re.compile(r"\.mil$|mil\.ru$|defense\.gov$|fmn\.dk$", re.I), "military"),
    (
        re.compile(
            r"stortinget\.no$|riksdagen\.se$|althingi\.is$|congress\.gov$", re.I
        ),
        "parliament",
    ),
    (
        re.compile(
            r"un\.org$|nato\.int$|imo\.org$|arcticcouncil\.org$|arctic-council\.org$|iho\.int$|norden\.org$",
            re.I,
        ),
        "io",
    ),
    (
        re.compile(
            r"csis\.org$|rand\.org$|brookings\.edu$|cfr\.org$|chathamhouse\.org$|thearcticinstitute\.org$|sipri\.org$|carnegieendowment\.org$|swp-berlin\.org$|wilsoncenter\.org$|russiancouncil\.ru$",
            re.I,
        ),
        "think_tank",
    ),
    (re.compile(r"\.edu$|\.ac\.\w+$", re.I), "academic"),
    (
        re.compile(
            r"reuters\.com$|bbc\.co\.uk$|bbc\.com$|highnorthnews\.com$|tass\.com$|arctictoday\.com$|barentsobserver\.com$",
            re.I,
        ),
        "media",
    ),
    (
        re.compile(r"npolar\.no$|fni\.no$|nupi\.no$|rosatom\.ru$", re.I),
        "government_ministry",
    ),  # gov-adjacent treated as gov
]


def _derive_publisher_country(
    url: str, title: str, existing_country: str | None
) -> str | None:
    """Derive the country that published/authored this source from URL domain."""
    host = _extract_hostname(url)
    if not host:
        return existing_country

    for pattern, country in _PUBLISHER_COUNTRY_MAP:
        if pattern.search(host):
            return country

    # IO domains don't map to a single country
    for io_pat in [
        r"un\.org$",
        r"nato\.int$",
        r"imo\.org$",
        r"arcticcouncil\.org$",
        r"arctic-council\.org$",
        r"norden\.org$",
        r"iho\.int$",
    ]:
        if re.search(io_pat, host):
            return None  # IOs are not nation-authored

    return existing_country


def _derive_publisher_entity(url: str) -> str | None:
    """Derive the publishing entity name from URL domain."""
    host = _extract_hostname(url)
    if not host:
        return None
    for pattern, entity in _PUBLISHER_ENTITY_MAP:
        if pattern.search(host):
            return entity
    return None


def _derive_publisher_type(url: str, doc_type: str | None) -> str:
    """Derive publisher type from URL domain."""
    host = _extract_hostname(url)
    if not host:
        return "unknown"
    for pattern, ptype in _PUBLISHER_TYPE_MAP:
        if pattern.search(host):
            return ptype
    return "unknown"


def _derive_authorship_role(perspective: str, publisher_type: str) -> str:
    """Derive authorship role from source perspective and publisher type."""
    if perspective == "official_primary":
        if publisher_type in ("government_ministry", "military", "parliament"):
            return "primary_policy_issuer"
        if publisher_type == "io":
            return "primary_policy_issuer"
        return "official_spokesperson"
    if perspective == "official_adjacent":
        return "official_spokesperson"
    if perspective == "analytical_secondary":
        return "external_analyst"
    if perspective == "academic_research":
        return "external_analyst"
    if perspective == "news_reporting":
        return "journalist"
    if perspective == "opinion":
        return "commentator"
    return "unknown"


def _derive_policy_expression_type(
    doc_type: str | None, perspective: str, publisher_type: str
) -> str:
    """Derive what kind of policy expression this source represents."""
    canonical = canonicalize_doc_type(doc_type)

    if canonical == "treaty_text":
        return "legal_instrument"
    if canonical == "statute_regulation":
        return "legal_instrument"
    if canonical == "official_policy_strategy":
        if perspective == "official_primary":
            return "official_policy_text"
        return "analysis"
    if canonical == "doctrine_manual":
        return "official_policy_text"
    if canonical == "guidance_memo":
        return "official_statement"
    if canonical == "press_release_statement":
        return "official_statement"
    if perspective == "official_primary" and publisher_type in (
        "government_ministry",
        "military",
        "parliament",
    ):
        return "implementation_signal"
    if perspective in ("analytical_secondary", "academic_research"):
        return "analysis"
    if perspective == "opinion":
        return "opinion"
    return "unknown"


def _derive_subject_countries(
    title: str, url: str, existing_country: str | None
) -> str | None:
    """Derive which countries the source is primarily about from title/URL keywords."""
    from app.config import VALID_COUNTRIES, COUNTRY_NORMALIZATION

    text = f"{title} {url}".lower()
    found: set[str] = set()

    # Check canonical names
    for country in VALID_COUNTRIES:
        if country.lower() in text:
            found.add(country)

    # Check aliases
    for alias, canonical in COUNTRY_NORMALIZATION.items():
        if alias in text:
            found.add(canonical)

    # Also include existing source country if set
    if existing_country and existing_country in VALID_COUNTRIES:
        found.add(existing_country)

    return ",".join(sorted(found)) if found else None


def _derive_evidence_class(
    perspective: str, policy_expression: str, publisher_type: str
) -> str:
    """Classify as primary or secondary evidence."""
    if perspective in ("official_primary", "official_adjacent"):
        return "primary"
    if policy_expression in (
        "official_policy_text",
        "official_statement",
        "legal_instrument",
        "implementation_signal",
    ):
        return "primary"
    if publisher_type in ("government_ministry", "military", "parliament"):
        return "primary"
    return "secondary"


def _derive_nation_position_strength(
    perspective: str,
    publisher_country: str | None,
    publisher_type: str,
    authorship_role: str,
    policy_expression: str,
    source_country: str | None,
) -> str:
    """Derive how strongly this source reflects a nation's position."""
    # For this to be 'direct', the publisher must be a government of a specific country
    if perspective == "official_primary" and publisher_type in (
        "government_ministry",
        "military",
        "parliament",
    ):
        if policy_expression in (
            "official_policy_text",
            "legal_instrument",
            "official_statement",
        ):
            return "direct"
        return "strong_indirect"

    if perspective == "official_primary" and publisher_type == "io":
        return "strong_indirect"  # IO docs are authoritative but not nation-specific

    if perspective == "official_adjacent":
        return "weak_indirect"

    if perspective in ("analytical_secondary", "academic_research"):
        return "interpretive"

    if perspective in ("news_reporting", "opinion"):
        return "speculative"

    return "unknown"


def _derive_nation_position_confidence(strength: str, evidence_class: str) -> float:
    """Derive numeric confidence in policy attribution."""
    _CONF_MAP = {
        "direct": 0.95,
        "strong_indirect": 0.80,
        "weak_indirect": 0.55,
        "interpretive": 0.35,
        "speculative": 0.15,
        "unknown": 0.10,
    }
    return _CONF_MAP.get(strength, 0.10)


# ── Published year extraction ──

_YEAR_PATTERN = re.compile(r"\b(19\d{2}|20\d{2})\b")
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
        ("country", "TEXT", None),
        ("doc_type", "TEXT", None),
        ("instrument", "TEXT", None),
        ("authority_tier", "INTEGER", "3"),
        ("published_year", "INTEGER", None),
        ("source_perspective", "TEXT", "'unknown'"),
        # Phase 1.1: Source authorship fields
        ("publisher_country", "TEXT", None),
        ("publisher_entity", "TEXT", None),
        ("publisher_type", "TEXT", "'unknown'"),
        ("subject_countries", "TEXT", None),
        ("authorship_role", "TEXT", "'unknown'"),
        ("policy_expression_type", "TEXT", "'unknown'"),
        ("nation_position_strength", "TEXT", "'unknown'"),
        ("nation_position_confidence", "REAL", None),
        # Phase 1.2: Evidence classification
        ("evidence_class", "TEXT", "'secondary'"),
        ("is_policy_attributable", "INTEGER", "0"),
        # Phase 1.6: Policy timeline
        ("effective_date", "TEXT", None),
        ("supersedes_source_id", "TEXT", None),
        ("policy_state", "TEXT", "'unclear'"),
    ]:
        try:
            default_clause = f" DEFAULT {default}" if default else ""
            con.execute(
                f"ALTER TABLE sources ADD COLUMN {col} {col_type}{default_clause}"
            )
        except sqlite3.OperationalError:
            pass

    # Ensure indexes
    for idx_sql in [
        "CREATE INDEX IF NOT EXISTS idx_sources_authority_tier ON sources(authority_tier)",
        "CREATE INDEX IF NOT EXISTS idx_sources_perspective ON sources(source_perspective)",
        "CREATE INDEX IF NOT EXISTS idx_sources_publisher_country ON sources(publisher_country)",
        "CREATE INDEX IF NOT EXISTS idx_sources_publisher_type ON sources(publisher_type)",
        "CREATE INDEX IF NOT EXISTS idx_sources_evidence_class ON sources(evidence_class)",
        "CREATE INDEX IF NOT EXISTS idx_sources_policy_state ON sources(policy_state)",
    ]:
        try:
            con.execute(idx_sql)
        except Exception as e:
            log.warning("Failed to create index: %s", e)

    con.commit()

    # Fetch all sources
    rows = con.execute(
        "SELECT source_id, title, canonical_url, tier, doc_type, instrument, "
        "authority_tier, published_year, source_perspective, country, "
        "publisher_country, publisher_entity, publisher_type, subject_countries, "
        "authorship_role, policy_expression_type, nation_position_strength, "
        "nation_position_confidence, evidence_class FROM sources"
    ).fetchall()

    updated = 0
    skipped = 0

    for row in rows:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        tier = row["tier"] or "web"
        existing_country = row["country"]

        # ── Original classification ──
        raw_doc_type = _classify_doc_type(title, url)
        canonical_dt = canonicalize_doc_type(raw_doc_type)
        instrument = _classify_instrument(title, url)
        authority_tier = _derive_authority_tier(raw_doc_type, tier, url)
        published_year = _extract_year(title, url)
        source_perspective = _derive_source_perspective(raw_doc_type, url, title)

        # ── Phase 1.1: Publisher/authorship derivation ──
        publisher_country = _derive_publisher_country(url, title, existing_country)
        publisher_entity = _derive_publisher_entity(url)
        publisher_type = _derive_publisher_type(url, raw_doc_type)
        authorship_role = _derive_authorship_role(source_perspective, publisher_type)
        policy_expression = _derive_policy_expression_type(
            raw_doc_type, source_perspective, publisher_type
        )
        subject_countries = _derive_subject_countries(title, url, existing_country)
        evidence_class = _derive_evidence_class(
            source_perspective, policy_expression, publisher_type
        )
        position_strength = _derive_nation_position_strength(
            source_perspective,
            publisher_country,
            publisher_type,
            authorship_role,
            policy_expression,
            existing_country,
        )
        position_confidence = _derive_nation_position_confidence(
            position_strength, evidence_class
        )
        is_policy_attr = 1 if position_strength in ("direct", "strong_indirect") else 0

        # ── Check if anything needs updating ──
        existing_dt = row["doc_type"]
        existing_inst = row["instrument"]
        existing_tier = row["authority_tier"]
        existing_year = row["published_year"]
        existing_perspective = (
            row["source_perspective"] if "source_perspective" in row.keys() else None
        )
        existing_pub_country = row["publisher_country"]
        existing_pub_entity = row["publisher_entity"]
        existing_pub_type = row["publisher_type"]
        existing_evidence_class = row["evidence_class"]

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
        if (
            not existing_perspective or existing_perspective == "unknown"
        ) and source_perspective != "unknown":
            needs_update = True
        # Phase 1.1 fields — always backfill if missing
        if not existing_pub_country and publisher_country:
            needs_update = True
        if not existing_pub_entity and publisher_entity:
            needs_update = True
        if (
            not existing_pub_type or existing_pub_type == "unknown"
        ) and publisher_type != "unknown":
            needs_update = True
        if (
            not existing_evidence_class or existing_evidence_class == "secondary"
        ) and evidence_class == "primary":
            needs_update = True
        # Always update authorship fields if they're at defaults
        if row["authorship_role"] in (None, "unknown") and authorship_role != "unknown":
            needs_update = True
        if (
            row["policy_expression_type"] in (None, "unknown")
            and policy_expression != "unknown"
        ):
            needs_update = True
        if (
            row["nation_position_strength"] in (None, "unknown")
            and position_strength != "unknown"
        ):
            needs_update = True

        # Also canonicalize existing doc_type if it's in raw form
        if existing_dt and existing_dt in CANONICAL_DOC_TYPE:
            canonical_dt = canonicalize_doc_type(existing_dt)
            needs_update = True

        if not needs_update:
            skipped += 1
            continue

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
                END,
                publisher_country = COALESCE(publisher_country, ?),
                publisher_entity = COALESCE(publisher_entity, ?),
                publisher_type = CASE
                    WHEN publisher_type IS NULL OR publisher_type = '' OR publisher_type = 'unknown' THEN ?
                    ELSE publisher_type
                END,
                subject_countries = COALESCE(subject_countries, ?),
                authorship_role = CASE
                    WHEN authorship_role IS NULL OR authorship_role = '' OR authorship_role = 'unknown' THEN ?
                    ELSE authorship_role
                END,
                policy_expression_type = CASE
                    WHEN policy_expression_type IS NULL OR policy_expression_type = '' OR policy_expression_type = 'unknown' THEN ?
                    ELSE policy_expression_type
                END,
                nation_position_strength = CASE
                    WHEN nation_position_strength IS NULL OR nation_position_strength = '' OR nation_position_strength = 'unknown' THEN ?
                    ELSE nation_position_strength
                END,
                nation_position_confidence = COALESCE(nation_position_confidence, ?),
                evidence_class = CASE
                    WHEN evidence_class IS NULL OR evidence_class = '' OR evidence_class = 'secondary' THEN ?
                    ELSE evidence_class
                END,
                is_policy_attributable = CASE
                    WHEN is_policy_attributable IS NULL OR is_policy_attributable = 0 THEN ?
                    ELSE is_policy_attributable
                END
            WHERE source_id = ?""",
            (
                canonical_dt,
                canonical_dt,
                instrument,
                authority_tier,
                published_year,
                source_perspective,
                publisher_country,
                publisher_entity,
                publisher_type,
                subject_countries,
                authorship_role,
                policy_expression,
                position_strength,
                position_confidence,
                evidence_class,
                is_policy_attr,
                sid,
            ),
        )
        updated += 1

    con.commit()
    con.close()
    print(
        f"Backfilled {updated} sources ({skipped} already populated, {len(rows)} total)"
    )


def dry_run_summary(db_path: str):
    """Print a summary of what backfill would produce without modifying the DB."""
    if not os.path.exists(db_path):
        print(f"Database not found: {db_path}")
        return

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    rows = con.execute(
        "SELECT source_id, title, canonical_url, tier, doc_type, "
        "source_perspective, publisher_type, authority_tier, evidence_class "
        "FROM sources"
    ).fetchall()

    # Count current evidence_class distribution
    current_classes: dict[str, int] = {}
    for row in rows:
        ec = row["evidence_class"] or "NULL"
        current_classes[ec] = current_classes.get(ec, 0) + 1

    # Count what backfill would produce
    projected_classes: dict[str, int] = {"primary": 0, "secondary": 0}
    for row in rows:
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        raw_doc_type = _classify_doc_type(title, url)
        source_perspective = _derive_source_perspective(raw_doc_type, url, title)
        publisher_type = _derive_publisher_type(url, raw_doc_type)
        policy_expression = _derive_policy_expression_type(
            raw_doc_type, source_perspective, publisher_type
        )
        evidence_class = _derive_evidence_class(
            source_perspective, policy_expression, publisher_type
        )
        projected_classes[evidence_class] = projected_classes.get(evidence_class, 0) + 1

    # Count published_year coverage
    year_rows = con.execute(
        "SELECT COUNT(*) as total, "
        "SUM(CASE WHEN published_year IS NOT NULL THEN 1 ELSE 0 END) as has_year "
        "FROM sources"
    ).fetchone()

    con.close()

    print(f"=== Backfill Dry Run Summary ({len(rows)} sources) ===")
    print("\nCurrent evidence_class distribution:")
    for cls, count in sorted(current_classes.items()):
        print(f"  {cls}: {count}")
    print("\nProjected evidence_class distribution:")
    for cls, count in sorted(projected_classes.items()):
        print(f"  {cls}: {count}")
    print(f"\nPublished year coverage: {year_rows['has_year']}/{year_rows['total']}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Backfill source metadata in curated.db"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Show summary without modifying DB"
    )
    args = parser.parse_args()

    if args.dry_run:
        dry_run_summary(CURATED_DB_PATH)
    else:
        backfill(CURATED_DB_PATH)
