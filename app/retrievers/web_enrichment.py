"""
Single source of truth for web domain metadata.

All domain → metadata lookups live here. Scoring, enrichment, and any future
domain-aware logic should consume this module — never duplicate domain
intelligence elsewhere.

No LLM calls. Purely deterministic.
"""

import re
from urllib.parse import urlparse

from app.evidence import Source


# ── Domain normalizer ──

# Common version-prefixed government subdomains (e.g., 2021-2025.state.gov)
_VERSION_PREFIX_RE = re.compile(r"^\d{4}(?:-\d{4})?\.(.+)$")

# Public-suffix-aware roots: domains where the "registrable domain" is ≥3 labels.
# This prevents normalize_domain("www.gov.uk") from collapsing to "gov.uk" which
# would match too broadly.
_MULTI_LABEL_SUFFIXES = frozenset({
    "gov.uk", "mod.uk", "ac.uk", "org.uk", "parliament.uk",
    "gc.ca", "gov.cn", "com.cn",
    "gov.au", "edu.au",
    "co.jp", "go.jp",
    "com.tr",
})


def normalize_domain(raw_netloc: str) -> str:
    """Normalize a domain for consistent matching across subdomains.

    Strips ``www.`` and version prefixes (``2021-2025.state.gov`` → ``state.gov``),
    but respects public-suffix domains like ``gov.uk``, ``gc.ca``.

    Used by scoring (diversity cap) and enrichment so that
    ``www.state.gov`` and ``2021-2025.state.gov`` resolve to the same root.

    >>> normalize_domain("www.state.gov")
    'state.gov'
    >>> normalize_domain("2021-2025.state.gov")
    'state.gov'
    >>> normalize_domain("www.gov.uk")
    'www.gov.uk'
    >>> normalize_domain("committees.parliament.uk")
    'committees.parliament.uk'
    """
    d = raw_netloc.lower().strip()
    if not d:
        return d

    # Strip www. prefix
    if d.startswith("www."):
        d = d[4:]

    # Strip version prefixes like 2021-2025.
    m = _VERSION_PREFIX_RE.match(d)
    if m:
        d = m.group(1)

    # For multi-label public suffixes, don't strip further
    for suffix in _MULTI_LABEL_SUFFIXES:
        if d.endswith("." + suffix) or d == suffix:
            return d

    # Collapse subdomains to registrable root for simple TLDs
    # E.g., home.treasury.gov → treasury.gov, gc.noaa.gov → noaa.gov
    parts = d.split(".")
    if len(parts) > 2:
        d = ".".join(parts[-2:])

    return d


def extract_domain(url: str) -> str:
    """Extract and normalize domain from a URL."""
    try:
        netloc = urlparse(url).netloc
    except Exception:
        return ""
    return normalize_domain(netloc)


# ── Domain metadata registry ──

_GOVERNMENT_DOMAIN_MAP: dict[str, dict[str, str | None]] = {
    # US
    "state.gov":        {"publisher_type": "government_ministry", "country": "US", "entity": "Department of State"},
    "defense.gov":      {"publisher_type": "military",           "country": "US", "entity": "Department of Defense"},
    "whitehouse.gov":   {"publisher_type": "government_ministry", "country": "US", "entity": "White House"},
    "congress.gov":     {"publisher_type": "parliament",         "country": "US", "entity": "US Congress"},
    "senate.gov":       {"publisher_type": "parliament",         "country": "US", "entity": "US Senate"},
    "gao.gov":          {"publisher_type": "government_ministry", "country": "US", "entity": "Government Accountability Office"},
    "noaa.gov":         {"publisher_type": "government_ministry", "country": "US", "entity": "NOAA"},
    "dhs.gov":          {"publisher_type": "government_ministry", "country": "US", "entity": "Department of Homeland Security"},
    "cisa.gov":         {"publisher_type": "government_ministry", "country": "US", "entity": "CISA"},
    "doi.gov":          {"publisher_type": "government_ministry", "country": "US", "entity": "Department of the Interior"},
    "energy.gov":       {"publisher_type": "government_ministry", "country": "US", "entity": "Department of Energy"},
    "boem.gov":         {"publisher_type": "government_ministry", "country": "US", "entity": "BOEM"},
    "nsf.gov":          {"publisher_type": "government_ministry", "country": "US", "entity": "National Science Foundation"},
    "arctic.gov":       {"publisher_type": "government_ministry", "country": "US", "entity": "Arctic Research Commission"},
    "usgs.gov":         {"publisher_type": "government_ministry", "country": "US", "entity": "USGS"},
    "treasury.gov":     {"publisher_type": "government_ministry", "country": "US", "entity": "Department of the Treasury"},
    "uscg.mil":         {"publisher_type": "military",           "country": "US", "entity": "US Coast Guard"},
    "army.mil":         {"publisher_type": "military",           "country": "US", "entity": "US Army"},
    "af.mil":           {"publisher_type": "military",           "country": "US", "entity": "US Air Force"},
    "tearline.mil":     {"publisher_type": "military",           "country": "US", "entity": "US Intelligence Community"},
    "alaska.gov":       {"publisher_type": "government_ministry", "country": "US", "entity": "State of Alaska"},
    # Norway
    "regjeringen.no":   {"publisher_type": "government_ministry", "country": "Norway", "entity": "Norwegian Government"},
    "stortinget.no":    {"publisher_type": "parliament",         "country": "Norway", "entity": "Storting"},
    "forsvaret.no":     {"publisher_type": "military",           "country": "Norway", "entity": "Norwegian Armed Forces"},
    "domstol.no":       {"publisher_type": "government_ministry", "country": "Norway", "entity": "Norwegian Courts"},
    "pst.no":           {"publisher_type": "government_ministry", "country": "Norway", "entity": "Police Security Service"},
    "nsm.no":           {"publisher_type": "government_ministry", "country": "Norway", "entity": "National Security Authority"},
    "npd.no":           {"publisher_type": "government_ministry", "country": "Norway", "entity": "Petroleum Directorate"},
    "sodir.no":         {"publisher_type": "government_ministry", "country": "Norway", "entity": "Norwegian Offshore Directorate"},
    "nhri.no":          {"publisher_type": "government_ministry", "country": "Norway", "entity": "Norwegian NHR Institution"},
    # Denmark / Greenland
    "um.dk":            {"publisher_type": "government_ministry", "country": "Denmark", "entity": "Danish MFA"},
    "stm.dk":           {"publisher_type": "government_ministry", "country": "Denmark", "entity": "Danish PM Office"},
    "forsvaret.dk":     {"publisher_type": "military",           "country": "Denmark", "entity": "Danish Armed Forces"},
    "naalakkersuisut.gl": {"publisher_type": "government_ministry", "country": "Denmark", "entity": "Government of Greenland"},
    "govmin.gl":        {"publisher_type": "government_ministry", "country": "Denmark", "entity": "Greenland Mineral Resources"},
    # Sweden
    "government.se":    {"publisher_type": "government_ministry", "country": "Sweden", "entity": "Government of Sweden"},
    "riksdagen.se":     {"publisher_type": "parliament",         "country": "Sweden", "entity": "Swedish Parliament"},
    "domstol.se":       {"publisher_type": "government_ministry", "country": "Sweden", "entity": "Swedish Courts"},
    # Finland
    "valtioneuvosto.fi": {"publisher_type": "government_ministry", "country": "Finland", "entity": "Finnish Government"},
    "defmin.fi":        {"publisher_type": "military",           "country": "Finland", "entity": "Finnish MoD"},
    "eduskunta.fi":     {"publisher_type": "parliament",         "country": "Finland", "entity": "Finnish Parliament"},
    "raja.fi":          {"publisher_type": "military",           "country": "Finland", "entity": "Finnish Border Guard"},
    # Iceland
    "government.is":    {"publisher_type": "government_ministry", "country": "Iceland", "entity": "Government of Iceland"},
    # Canada
    "canada.ca":        {"publisher_type": "government_ministry", "country": "Canada", "entity": "Government of Canada"},
    "gc.ca":            {"publisher_type": "government_ministry", "country": "Canada", "entity": "Government of Canada"},
    # UK
    "gov.uk":           {"publisher_type": "government_ministry", "country": "UK", "entity": "UK Government"},
    "parliament.uk":    {"publisher_type": "parliament",         "country": "UK", "entity": "UK Parliament"},
    "mod.uk":           {"publisher_type": "military",           "country": "UK", "entity": "UK Ministry of Defence"},
    # China
    "gov.cn":           {"publisher_type": "government_ministry", "country": "China", "entity": "PRC Government"},
    "fmprc.gov.cn":     {"publisher_type": "government_ministry", "country": "China", "entity": "PRC MFA"},
    "chinamil.com.cn":  {"publisher_type": "military",           "country": "China", "entity": "PRC Military"},
    # Russia
    "kremlin.ru":       {"publisher_type": "government_ministry", "country": "Russia", "entity": "Kremlin"},
    "mid.ru":           {"publisher_type": "government_ministry", "country": "Russia", "entity": "Russian MFA"},
    "rosatom.ru":       {"publisher_type": "government_ministry", "country": "Russia", "entity": "Rosatom"},
    # International Organizations
    "un.org":           {"publisher_type": "io", "country": None, "entity": "United Nations"},
    "nato.int":         {"publisher_type": "io", "country": None, "entity": "NATO"},
    "imo.org":          {"publisher_type": "io", "country": None, "entity": "IMO"},
    "arctic-council.org": {"publisher_type": "io", "country": None, "entity": "Arctic Council"},
    "ilo.org":          {"publisher_type": "io", "country": None, "entity": "ILO"},
    "ohchr.org":        {"publisher_type": "io", "country": None, "entity": "UN Human Rights"},
    "ospar.org":        {"publisher_type": "io", "country": None, "entity": "OSPAR Convention"},
    "europa.eu":        {"publisher_type": "io", "country": None, "entity": "European Union"},
    "neafc.org":        {"publisher_type": "io", "country": None, "entity": "NEAFC"},
    "nefco.int":        {"publisher_type": "io", "country": None, "entity": "NEFCO"},
}

_THINK_TANK_DOMAINS: dict[str, str] = {
    "csis.org":                "CSIS",
    "cfr.org":                 "Council on Foreign Relations",
    "chathamhouse.org":        "Chatham House",
    "rusi.org":                "RUSI",
    "sipri.org":               "SIPRI",
    "atlanticcouncil.org":     "Atlantic Council",
    "carnegieendowment.org":   "Carnegie Endowment",
    "belfercenter.org":        "Belfer Center",
    "stimson.org":             "Stimson Center",
    "iiss.org":                "IISS",
    "nbr.org":                 "National Bureau of Asian Research",
    "thearcticinstitute.org":  "The Arctic Institute",
    "wilsoncenter.org":        "Wilson Center",
    "swp-berlin.org":          "SWP Berlin",
    "fni.no":                  "Fridtjof Nansen Institute",
    "fiia.fi":                 "FIIA",
    "diis.dk":                 "DIIS",
    "russiamatters.org":       "Russia Matters / Belfer Center",
    "russiancouncil.ru":       "Russian International Affairs Council",
    "cigionline.org":          "CIGI",
    "asil.org":                "American Society of International Law",
}


def _match_suffix(domain: str, lookup: dict) -> tuple[str, object] | None:
    """Match domain against a dict, trying exact then suffix match."""
    if domain in lookup:
        return domain, lookup[domain]
    for known_d, val in lookup.items():
        if domain.endswith("." + known_d):
            return known_d, val
    return None


# ── Public helpers (consumed by web_scoring.py) ──

def domain_country(url_or_domain: str) -> str | None:
    """Return the country associated with a domain, or None.

    Accepts either a full URL or a raw domain.
    """
    if "://" in url_or_domain:
        domain = extract_domain(url_or_domain)
    else:
        domain = normalize_domain(url_or_domain)

    match = _match_suffix(domain, _GOVERNMENT_DOMAIN_MAP)
    if match:
        return match[1].get("country")
    return None


def domain_publisher_type(url_or_domain: str) -> str | None:
    """Return the publisher type for a domain, or None."""
    if "://" in url_or_domain:
        domain = extract_domain(url_or_domain)
    else:
        domain = normalize_domain(url_or_domain)

    match = _match_suffix(domain, _GOVERNMENT_DOMAIN_MAP)
    if match:
        return match[1].get("publisher_type")

    match = _match_suffix(domain, _THINK_TANK_DOMAINS)
    if match:
        return "think_tank"

    if ".edu" in domain or ".ac." in domain:
        return "academic"

    return None


# ── Source enrichment ──

def enrich_web_source(source: Source, tiered_allowlist=None) -> Source:
    """Enrich a web Source with domain-derived metadata.

    Populates ``publisher_type``, ``source_perspective``, ``source_country``,
    ``publisher_entity``, ``evidence_class``, and ``authorship_role`` from
    deterministic domain lookups. Mutates and returns the same Source object.
    """
    url = source.canonical_url or ""
    domain = extract_domain(url)
    if not domain:
        return source

    # 1. Government domain
    match = _match_suffix(domain, _GOVERNMENT_DOMAIN_MAP)
    if match:
        _, meta = match
        source.publisher_type = meta["publisher_type"]
        source.source_country = meta.get("country")
        source.publisher_country = meta.get("country")
        source.publisher_entity = meta.get("entity")
        source.source_perspective = "official_primary"
        source.evidence_class = "primary"
        source.authorship_role = "primary_policy_issuer"
        return source

    # 2. Think tank
    match = _match_suffix(domain, _THINK_TANK_DOMAINS)
    if match:
        _, entity = match
        source.publisher_type = "think_tank"
        source.publisher_entity = entity
        source.source_perspective = "analytical_secondary"
        source.evidence_class = "secondary"
        source.authorship_role = "external_analyst"
        return source

    # 3. Academic (.edu, .ac.*)
    if ".edu" in domain or ".ac." in domain:
        source.publisher_type = "academic"
        source.source_perspective = "academic_research"
        source.evidence_class = "secondary"
        source.authorship_role = "external_analyst"
        return source

    # 4. Tier-based fallback
    if tiered_allowlist:
        tier = tiered_allowlist.tier_for_domain(domain)
        if tier == "official_primary":
            source.source_perspective = "official_primary"
            source.evidence_class = "primary"
        elif tier == "trusted_secondary":
            source.source_perspective = "analytical_secondary"
            source.evidence_class = "secondary"

    return source
