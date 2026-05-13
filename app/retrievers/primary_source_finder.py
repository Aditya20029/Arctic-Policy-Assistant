"""
Primary Source Finder — classifies web search results as potential
primary sources for corpus ingestion.

Web search is treated as a **discovery engine**: results are classified
and prioritised (P0/P1/P2) but never injected into the evidence pack.
The output is a structured ``primary_source_candidates`` list in the
response, giving operators an actionable ingestion queue.

Classification hierarchy
========================
1. **reject** — opinion/editorial or analysis-only content
2. **treaty_archive** — treaty text from known archive domains or doc_type=treaty
3. **official_primary** — government/.mil/.int domains
4. **secondary_pointer** — analysis that references a primary source
5. **reject** — everything else

Priority scoring
================
- P0 (1.0): treaty text, official strategy/doctrine from government domains
- P1 (0.7): official press release, ministry statement, legal code
- P2 (0.4): secondary pointer referencing a primary document
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

from app.evidence import EvidencePack, Source, Chunk
from app.evidence_gap import EvidenceGap

log = logging.getLogger(__name__)

# ── Gap constants ────────────────────────────────────────────────────────
GAP_SOURCE_PRIMARY_FINDER = "primary_source_finder"
GAP_TYPE_PRIMARY_CANDIDATE = "PRIMARY_SOURCE_CANDIDATE"


# ── Output dataclass ─────────────────────────────────────────────────────


@dataclass
class PrimarySourceCandidate:
    """A web source classified as a potential primary source for ingestion."""

    url: str
    title: str
    source_id: str
    classification: (
        str  # official_primary | treaty_archive | secondary_pointer | reject
    )
    priority: str  # P0 | P1 | P2
    priority_score: float  # 0.0–1.0 for sorting
    doc_type: str | None
    instrument: str | None
    country: str | None
    domain: str
    reason: str
    on_allowlist: bool

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "title": self.title,
            "source_id": self.source_id,
            "classification": self.classification,
            "priority": self.priority,
            "priority_score": self.priority_score,
            "doc_type": self.doc_type,
            "instrument": self.instrument,
            "country": self.country,
            "domain": self.domain,
            "reason": self.reason,
            "on_allowlist": self.on_allowlist,
        }


# ── Domain classification constants ──────────────────────────────────────

# Official government TLDs
_OFFICIAL_TLDS = re.compile(
    r"\.(?:gov|mil|int)$" r"|\.gov\.\w+$",  # .gov.uk, .gov.ru, etc.
    re.IGNORECASE,
)

# Known intergovernmental organisation domains (not all end in .int)
_INTERGOVERNMENTAL_DOMAINS = frozenset(
    {
        "un.org",
        "imo.org",
        "nato.int",
        "arcticcouncil.org",
        "arctic-council.org",
        "iho.int",
        "icj-cij.org",
        "itlos.org",
        "isa.org.jm",
        "norden.org",
        "consilium.europa.eu",
        "eeas.europa.eu",
        "ilo.org",
        "wipo.int",
        "iaea.org",
        "osce.org",
    }
)

# Government portals by country (mirrors _URL_COUNTRY_PATTERNS in ingest_curated.py)
_GOVERNMENT_DOMAINS = frozenset(
    {
        # US
        "arctic.gov",
        "state.gov",
        "whitehouse.gov",
        "defense.gov",
        "congress.gov",
        "uscg.mil",
        "noaa.gov",
        "usgs.gov",
        # Russia (includes state corporations acting as government agencies)
        "kremlin.ru",
        "mid.ru",
        "government.ru",
        "arctic.gov.ru",
        "rosatom.ru",
        "nsr.rosatom.ru",
        "nsra.ru",
        # Norway
        "regjeringen.no",
        "stortinget.no",
        "samediggi.no",
        # Sweden
        "government.se",
        "riksdagen.se",
        # Finland
        "valtioneuvosto.fi",
        # Iceland
        "government.is",
        "althingi.is",
        # Denmark / Greenland
        "um.dk",
        "stm.dk",
        "naalakkersuisut.gl",
        # Canada
        "gc.ca",
        "canada.ca",
        # UK
        "gov.uk",
        "parliament.uk",
        "mod.uk",
    }
)

# Treaty archive domains — host treaty text collections
_TREATY_ARCHIVE_DOMAINS = frozenset(
    {
        "treaties.un.org",
        "legal.un.org",
        "ihl-databases.icrc.org",
    }
)


# ── Document classification (inline copies from ingest_curated.py) ───────
# Kept inline to avoid import coupling with DB-mutating scripts.

_DOC_TYPE_PATTERNS = [
    (
        re.compile(
            r"treaty|convention|protocol|agreement|accord|charter|declaration", re.I
        ),
        "treaty",
    ),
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
            r"\bnato\b|north\s*atlantic|collective\s*defense|allied\s*command|nordefco|nordic\s*defence",
            re.I,
        ),
        "NATO",
    ),
    (re.compile(r"arctic\s*council|caff|eppr|pame|sdwg|amap", re.I), "Arctic Council"),
    (re.compile(r"\bimo\b|marpol|solas|polar\s*code|stcw|mepc", re.I), "IMO"),
    (
        re.compile(
            r"ilo\s*(convention)?\s*169|indigenous.*convention|undrip|rights\s*of\s*indigenous",
            re.I,
        ),
        "ILO 169",
    ),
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
    (
        re.compile(
            r"ilulissat\s*declaration|arctic\s*five|arctic\s*ocean\s*conference", re.I
        ),
        "Ilulissat Declaration",
    ),
    (
        re.compile(
            r"central\s*arctic.*fish|unregulated.*fish.*arctic|high\s*seas\s*fish.*arctic",
            re.I,
        ),
        "CAOFA",
    ),
    (
        re.compile(r"oil\s*pollution.*arctic|marine\s*oil.*preparedness|mospa", re.I),
        "Arctic MOSPA",
    ),
    (
        re.compile(r"arctic\s*scien.*cooperat|scientific\s*cooperation.*arctic", re.I),
        "Arctic Science Agreement",
    ),
]

_ANALYSIS_DOMAINS = re.compile(
    r"sipri\.org|carnegieendowment\.org|thearcticinstitute\.org|swp-berlin\.org|"
    r"ecfr\.eu|europeanleadershipnetwork\.org|wilsoncenter\.org|usnwc\.edu|"
    r"brookings\.edu|cfr\.org|chathamhouse\.org|csis\.org|rand\.org|"
    r"russiancouncil\.ru|asil\.org|russiamatters\.org|iiss\.org|rusi\.org",
    re.I,
)

# Country detection from URL patterns
_URL_COUNTRY_PATTERNS = [
    (
        re.compile(
            r"\.gov(?:\.\w+)?/|whitehouse|state\.gov|congress\.gov|defense\.gov|uscg\.mil|noaa\.gov|usgs\.gov",
            re.I,
        ),
        "US",
    ),
    (
        re.compile(r"kremlin\.ru|mid\.ru|government\.ru|arctic\.gov\.ru|rosatom", re.I),
        "Russia",
    ),
    (re.compile(r"regjeringen\.no|stortinget\.no|samediggi\.no|\.no/", re.I), "Norway"),
    (re.compile(r"naalakkersuisut\.gl|um\.dk|stm\.dk|\.dk/", re.I), "Denmark"),
    (re.compile(r"government\.se|riksdagen\.se|\.se/", re.I), "Sweden"),
    (re.compile(r"valtioneuvosto\.fi|\.fi/", re.I), "Finland"),
    (re.compile(r"government\.is|althingi\.is|\.is/", re.I), "Iceland"),
    (re.compile(r"gc\.ca|canada\.ca|\.gc\.ca", re.I), "Canada"),
    (re.compile(r"gov\.uk|parliament\.uk|mod\.uk", re.I), "UK"),
    (re.compile(r"mfa\.gov\.cn|gov\.cn|xinhua", re.I), "China"),
]

_TITLE_COUNTRY_PATTERNS = [
    (
        re.compile(
            r"\bDOD\b|Department of Defense|Coast Guard|USCG|U\.S\.|NOAA|USGS|Alaska",
            re.I,
        ),
        "US",
    ),
    (re.compile(r"\bRussia|Russian|Moscow|Kremlin", re.I), "Russia"),
    (re.compile(r"\bNorway|Norwegian", re.I), "Norway"),
    (re.compile(r"\bDenmark|Danish|Greenland", re.I), "Denmark"),
    (re.compile(r"\bSweden|Swedish", re.I), "Sweden"),
    (re.compile(r"\bFinland|Finnish", re.I), "Finland"),
    (re.compile(r"\bIceland|Icelandic", re.I), "Iceland"),
    (re.compile(r"\bCanada|Canadian", re.I), "Canada"),
    (re.compile(r"\bChina|Chinese|PRC\b", re.I), "China"),
    (re.compile(r"\bUnited Kingdom|Britain|British|UK\b", re.I), "UK"),
]

# Detect references to primary sources in analysis/commentary text
_PRIMARY_REFERENCE_RE = re.compile(
    r"(?:"
    r"(?:pursuant|according|refer(?:s|ring)?)\s+to\s+"
    r"|(?:under|per)\s+(?:article|section|paragraph)\s+\d+"
    r"|(?:treaty|convention|agreement|protocol|directive|regulation)\s+(?:no\.?|number)?\s*\d+"
    r"|(?:signed|ratified|adopted)\s+(?:on|in|at)\s+"
    r"|(?:official\s+(?:text|document|statement|gazette|journal))"
    r"|(?:full\s+text\s+(?:available|here|at))"
    r")",
    re.IGNORECASE,
)


# ── Helpers ──────────────────────────────────────────────────────────────


def _extract_domain(url: str) -> str:
    """Extract and normalise netloc from URL."""
    try:
        return urlparse(url).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def _is_official_domain(domain: str) -> bool:
    """Check if domain belongs to a government or intergovernmental org."""
    if _OFFICIAL_TLDS.search(domain):
        return True
    if domain in _INTERGOVERNMENTAL_DOMAINS:
        return True
    if domain in _GOVERNMENT_DOMAINS:
        return True
    # Sub-domain check (e.g. "arctic.defense.gov")
    parts = domain.split(".")
    for i in range(1, len(parts)):
        parent = ".".join(parts[i:])
        if parent in _GOVERNMENT_DOMAINS or parent in _INTERGOVERNMENTAL_DOMAINS:
            return True
    return False


def _is_treaty_archive(domain: str) -> bool:
    return domain in _TREATY_ARCHIVE_DOMAINS


def _classify_doc_type(title: str, url: str) -> str | None:
    """Classify doc type from title+URL patterns."""
    combined = f"{title} {url}".lower()
    if _ANALYSIS_DOMAINS.search(url):
        return "commentary"
    for pat, doc_type in _DOC_TYPE_PATTERNS:
        if pat.search(combined):
            return doc_type
    return None


def _classify_instrument(title: str, url: str, content_preview: str = "") -> str | None:
    combined = f"{title} {url} {content_preview}".lower()
    for pat, instrument in _INSTRUMENT_PATTERNS:
        if pat.search(combined):
            return instrument
    return None


def _detect_country(url: str, title: str = "") -> str | None:
    for pat, country in _URL_COUNTRY_PATTERNS:
        if pat.search(url):
            return country
    if title:
        for pat, country in _TITLE_COUNTRY_PATTERNS:
            if pat.search(title):
                return country
    return None


# ── Core classification ──────────────────────────────────────────────────


def classify_web_source(
    source: Source,
    chunks: list[Chunk],
    allowlist_set: set[str],
) -> PrimarySourceCandidate:
    """Classify a single web Source into a PrimarySourceCandidate.

    Classification hierarchy:
      1. reject — opinion/editorial (reuse ``_is_opinion_source`` from web_search)
      2. reject — analysis domain with no primary-source references
      3. treaty_archive — treaty archive domain OR doc_type == treaty
      4. official_primary — government / .mil / .int domains
      5. secondary_pointer — analysis referencing a primary source
      6. reject — everything else
    """
    url = source.canonical_url or ""
    title = source.title or ""
    domain = _extract_domain(url)
    on_allowlist = any(domain == d or domain.endswith("." + d) for d in allowlist_set)

    # Classification metadata
    first_chunk_text = chunks[0].text[:600] if chunks else ""
    doc_type = _classify_doc_type(title, url)
    instrument = _classify_instrument(title, url, first_chunk_text)
    country = _detect_country(url, title)

    def _make(cls: str, pri: str, score: float, reason: str) -> PrimarySourceCandidate:
        return PrimarySourceCandidate(
            url=url,
            title=title,
            source_id=source.source_id,
            classification=cls,
            priority=pri,
            priority_score=score,
            doc_type=doc_type,
            instrument=instrument,
            country=country,
            domain=domain,
            reason=reason,
            on_allowlist=on_allowlist,
        )

    # ── 1. Opinion filter ──
    _OPINION_PATTERNS = re.compile(
        r"opinion|editorial|op-ed|commentary|blog|column|perspective|viewpoint",
        re.IGNORECASE,
    )
    is_opinion = bool(_OPINION_PATTERNS.search(title) or _OPINION_PATTERNS.search(url))
    if is_opinion:
        return _make("reject", "P2", 0.0, "opinion: pattern match in title/url")

    # ── 2. Analysis domain check ──
    is_analysis = bool(_ANALYSIS_DOMAINS.search(url))
    has_primary_ref = bool(_PRIMARY_REFERENCE_RE.search(first_chunk_text))

    if is_analysis and not has_primary_ref:
        return _make(
            "reject", "P2", 0.0, f"analysis_domain:{domain}, no primary reference"
        )

    if is_analysis and has_primary_ref:
        return _make(
            "secondary_pointer",
            "P2",
            0.4,
            f"analysis_domain:{domain}, references primary source",
        )

    # ── 3. Treaty archive ──
    if _is_treaty_archive(domain):
        return _make(
            "treaty_archive",
            "P0",
            1.0,
            f"treaty_archive_domain:{domain}"
            + (f", instrument={instrument}" if instrument else ""),
        )

    # ── 4. Official domain ──
    if _is_official_domain(domain):
        if doc_type in ("treaty", "legislation"):
            return _make(
                "official_primary",
                "P0",
                1.0,
                f"official_domain:{domain}, doc_type={doc_type}",
            )
        if doc_type == "strategy":
            return _make(
                "official_primary",
                "P0",
                1.0,
                f"official_domain:{domain}, doc_type=strategy",
            )
        # Press releases, news, other — still official
        return _make(
            "official_primary",
            "P1",
            0.7,
            f"official_domain:{domain}, doc_type={doc_type or 'unknown'}",
        )

    # ── 5. Non-official but treaty doc_type ──
    if doc_type == "treaty":
        return _make(
            "treaty_archive",
            "P0",
            1.0,
            f"doc_type=treaty on {domain}"
            + (f", instrument={instrument}" if instrument else ""),
        )

    # ── 6. Non-official with primary references ──
    if has_primary_ref:
        return _make(
            "secondary_pointer",
            "P2",
            0.4,
            f"non-official with primary reference on {domain}",
        )

    # ── 7. Everything else ──
    return _make(
        "reject",
        "P2",
        0.0,
        f"no_primary_signal:{domain}, doc_type={doc_type or 'unknown'}",
    )


# ── Batch classification ─────────────────────────────────────────────────


def find_primary_source_candidates(
    pack: EvidencePack,
    allowlist_domains: list[str],
) -> list[PrimarySourceCandidate]:
    """Classify all web sources in an EvidencePack as primary source candidates.

    Only processes sources with ``tier="web"`` (curated are already ingested).
    Returns candidates sorted by priority_score descending (P0 first).
    Rejected sources are excluded from the output.
    """
    if not pack.sources:
        return []

    allowlist_set = {d.lower() for d in allowlist_domains}
    candidates: list[PrimarySourceCandidate] = []

    for source in pack.sources:
        if source.tier != "web":
            continue
        source_chunks = [c for c in pack.chunks if c.source_id == source.source_id]
        candidate = classify_web_source(source, source_chunks, allowlist_set)
        if candidate.classification != "reject":
            candidates.append(candidate)

    # Sort: highest priority_score first; within same score, allowlisted first
    candidates.sort(key=lambda c: (-c.priority_score, not c.on_allowlist))

    if candidates:
        log.info(
            "  ├ Primary source finder: %d candidates (P0=%d, P1=%d, P2=%d)",
            len(candidates),
            sum(1 for c in candidates if c.priority == "P0"),
            sum(1 for c in candidates if c.priority == "P1"),
            sum(1 for c in candidates if c.priority == "P2"),
        )

    return candidates


# ── Evidence gap conversion ──────────────────────────────────────────────


def candidates_to_evidence_gaps(
    candidates: list[PrimarySourceCandidate],
    max_gaps: int = 3,
) -> list[EvidenceGap]:
    """Convert top P0/P1 candidates into EvidenceGap entries.

    Called when evidence is insufficient to tell the operator which
    primary sources could be ingested to resolve the gap.
    """
    gaps: list[EvidenceGap] = []
    for c in candidates[:max_gaps]:
        if c.priority not in ("P0", "P1"):
            continue
        instrument_note = f"Instrument: {c.instrument}. " if c.instrument else ""
        country_note = f"Country: {c.country}." if c.country else ""
        gaps.append(
            EvidenceGap(
                gap_statement=f"Primary source available but not ingested: {c.title[:100]}",
                significance=(
                    f"A {c.classification} source ({c.doc_type or 'unknown type'}) from {c.domain} "
                    f"was found via web search but is not in the curated evidence corpus."
                ),
                resolution_hint=f"Ingest {c.url} into curated DB. {instrument_note}{country_note}",
                source=GAP_SOURCE_PRIMARY_FINDER,
                gap_type=GAP_TYPE_PRIMARY_CANDIDATE,
            )
        )
    return gaps
