"""Query-type-aware domain profiles for Exa web search.

Instead of sending the full 280+ domain allowlist on every call, select
the most relevant subset based on query type, countries, and instrument
hints.  This improves Exa result quality by reducing noise from
irrelevant domains and keeps the ``include_domains`` list well under
the API limit.

Profiles are additive: a "core" set is always included (Arctic Council,
UN, key legal databases), and domain-specific sets are layered on top.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Sequence

import yaml

logger = logging.getLogger(__name__)

_ALLOWLIST_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "allowlist_domains.yaml"
)

# ── Profile definitions ──
# Each profile lists domain substrings that should be included when that
# profile is active.  Matching is substring-based so "defense" matches
# "dod.defense.gov" and "defensenews.com".

# Core: always included regardless of query type
_CORE_DOMAINS = {
    # International legal bodies
    "un.org",
    "treaties.un.org",
    "itlos.org",
    "icj-cij.org",
    "arctic-council.org",
    "oaarchive.arctic-council.org",
    # Arctic-specific research
    "thearcticinstitute.org",
    "arcticyearbook.com",
    "arcticportal.org",
    "highnorthnews.com",
    "arctictoday.com",
}

_PROFILE_DOMAINS: dict[str, set[str]] = {
    "legal": {
        # Treaty / legal databases
        "lovdata.no",
        "retsinformation.dk",
        "legislation.gov.uk",
        "laws-lois.justice.gc.ca",
        "federalregister.gov",
        "congress.gov",
        "riksdagen.se",
        "stortinget.no",
        "ecolex.org",
        "imo.org",
        "ilo.org",
        "ohchr.org",
        # Courts / tribunals
        "itlos.org",
        "icj-cij.org",
        "icc-cpi.int",
        # State department / foreign affairs
        "state.gov",
        "international.gc.ca",
        "regjeringen.no",
        "government.nl",
        "government.is",
        "um.fi",
        "stm.dk",
        "govmin.gl",
    },
    "military": {
        # Defense ministries and military
        "defense.gov",
        "dod.defense.gov",
        "media.defense.gov",
        "navy.mil",
        "af.mil",
        "uscg.mil",
        "nato.int",
        "act.nato.int",
        "shape.nato.int",
        "royalnavy.mod.uk",
        "gov.uk",
        "puolustusvoimat.fi",
        "defmin.fi",
        "raja.fi",
        "forsvarsmakten.se",
        "forsvaret.no",
        "eng.mil.ru",
        "government.ru",
        "kremlin.ru",
        "eng.chinamil.com.cn",
        # Security think tanks
        "rusi.org",
        "sipri.org",
        "iiss.org",
        "warontherocks.com",
        "csis.org",
        "rand.org",
        "belfercenter.org",
        "carnegieendowment.org",
    },
    "maritime": {
        # Shipping / maritime
        "imo.org",
        "maritime.dot.gov",
        "uscg.mil",
        "pame.is",
        "marinetraffic.com",
        "lr.org",
        "iacs.org.uk",
        # Fisheries
        "fisheries.noaa.gov",
        "ices.dk",
        "nammco.no",
        "sodir.no",
        "npd.no",
        # Continental shelf
        "un.org",
        "clcs",
    },
    "environment": {
        # Environment / conservation
        "epa.gov",
        "noaa.gov",
        "amap.no",
        "caff.is",
        "pame.is",
        "arctic-council.org",
        # Climate / science
        "wmo.int",
        "ipcc.ch",
        "nature.com",
        "nsf.gov",
        "usgs.gov",
    },
    "indigenous": {
        # Indigenous governance
        "inuitcircumpolar.com",
        "saamicouncil.net",
        "itk.ca",
        "arcticathabaskancouncil.com",
        "gci.org",
        "aleut-international.org",
        # ILO / human rights
        "ilo.org",
        "ohchr.org",
        # National indigenous affairs
        "rcaanc-cirnac.gc.ca",
        "sametinget.se",
        "sametinget.no",
        "samediggi.fi",
    },
    "economic": {
        # Sanctions authorities
        "treasury.gov",  # OFAC
        "trade.gov",
        "bis.doc.gov",  # Bureau of Industry and Security
        "commerce.gov",
        "ec.europa.eu",  # EU sanctions/trade
        "sanctionsmap.eu",
        # Economic / trade policy
        "imf.org",
        "worldbank.org",
        "wto.org",
        "oecd.org",
        # Energy trade
        "iea.org",
        "energy.gov",
        # Arctic-specific economic
        "regjeringen.no",
        "government.no",
        "state.gov",
        # News / analysis with sanctions coverage
        "reuters.com",
        "csis.org",
        "brookings.edu",
        "chathamhouse.org",
    },
}

# Query type → profile mapping
_QUERY_TYPE_PROFILES: dict[str, list[str]] = {
    "legal_provision": ["legal", "maritime"],
    "policy_position": ["legal", "military", "economic"],
    "factual": ["maritime", "environment"],
    "news": ["military", "environment"],
    "analytical": ["legal", "military", "economic"],
}

# Instrument → profile boosters
_INSTRUMENT_PROFILES: dict[str, list[str]] = {
    "UNCLOS": ["legal", "maritime"],
    "Svalbard Treaty": ["legal"],
    "NATO": ["military"],
    "Polar Code": ["maritime", "environment"],
    "IMO": ["maritime"],
    "ILO 169": ["indigenous", "legal"],
    "CAOFA": ["maritime", "environment"],
    "UN Charter": ["legal", "military"],
    "SAR Agreement": ["maritime", "military"],
    "Arctic Council": ["environment", "indigenous"],
    # Economic / sanctions instruments
    "OFAC": ["economic", "legal"],
    "sanctions": ["economic", "legal"],
    "export control": ["economic", "legal"],
    "EAR": ["economic", "legal"],
    "ITAR": ["economic", "legal"],
}


@lru_cache(maxsize=1)
def _load_all_domains() -> tuple[list[str], list[str]]:
    """Load tier-1 and tier-2 domain lists from the allowlist YAML."""
    try:
        data = yaml.safe_load(_ALLOWLIST_PATH.read_text())
        tier1 = data.get("tiers", {}).get("official_primary", [])
        tier2 = data.get("tiers", {}).get("trusted_secondary", [])
        return tier1 or [], tier2 or []
    except Exception as e:
        logger.warning("domain_profiles: could not load allowlist: %s", e)
        return [], []


def select_domains(
    query_type: str | None = None,
    countries: Sequence[str] | None = None,
    instrument_hint: str | None = None,
    max_domains: int = 80,
) -> list[str]:
    """Select the most relevant domain subset for a query.

    Returns a deduplicated list of domains, capped at ``max_domains``.
    Always includes the core set, then layers profile-specific domains
    based on query type and instrument hints.
    """
    tier1, tier2 = _load_all_domains()
    all_domains = tier1 + tier2

    # Determine which profiles to activate
    active_profiles: set[str] = set()
    if query_type and query_type in _QUERY_TYPE_PROFILES:
        active_profiles.update(_QUERY_TYPE_PROFILES[query_type])
    if instrument_hint:
        inst_key = instrument_hint.strip()
        for key, profiles in _INSTRUMENT_PROFILES.items():
            if key.lower() in inst_key.lower():
                active_profiles.update(profiles)
                break

    # If no specific profile matched, include all profiles (broad search)
    if not active_profiles:
        active_profiles = set(_PROFILE_DOMAINS.keys())

    # Build the target domain substring set
    target_substrings = set(_CORE_DOMAINS)
    for profile in active_profiles:
        target_substrings.update(_PROFILE_DOMAINS.get(profile, set()))

    # Filter the full allowlist to matching domains
    selected: list[str] = []
    seen: set[str] = set()
    for domain in all_domains:
        if domain in seen:
            continue
        dl = domain.lower()
        if any(sub in dl for sub in target_substrings):
            selected.append(domain)
            seen.add(domain)

    # If we got very few, fall back to full tier-1
    if len(selected) < 15:
        for domain in tier1:
            if domain not in seen:
                selected.append(domain)
                seen.add(domain)

    # Cap at max_domains
    if len(selected) > max_domains:
        selected = selected[:max_domains]

    logger.debug(
        "domain_profiles: selected %d/%d domains (profiles=%s, query_type=%s, instrument=%s)",
        len(selected),
        len(all_domains),
        sorted(active_profiles),
        query_type,
        instrument_hint,
    )
    return selected
