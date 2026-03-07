"""
Phase 4.3: Official Source Registry / Trust Map (Runtime)

Loads the structured trust_map.yaml and provides query-time functions:
  - is_official_source: Check if a domain/entity is an official government source
  - get_trust_level: Get trust level for a source based on domain/publisher type
  - get_country_official_domains: List official domains for a country
  - verify_source_authority: Validate whether a source has authority to speak on a topic
  - compute_trust_score: Compute composite trust score combining multiple signals

The trust map is loaded once and cached. Reload with load_trust_map(force=True).
"""
from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Any

import yaml

log = logging.getLogger(__name__)

_TRUST_MAP_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "trust_map.yaml",
)

# Module-level cache
_trust_map: dict[str, Any] | None = None


def load_trust_map(force: bool = False) -> dict[str, Any]:
    """Load trust map from YAML. Cached after first load."""
    global _trust_map
    if _trust_map is not None and not force:
        return _trust_map

    path = os.environ.get("TRUST_MAP_PATH", _TRUST_MAP_PATH)
    try:
        with open(path, "r", encoding="utf-8") as f:
            _trust_map = yaml.safe_load(f) or {}
    except FileNotFoundError:
        log.warning("Trust map not found at %s, using empty map", path)
        _trust_map = {}
    except Exception as e:
        log.error("Failed to load trust map: %s", e)
        _trust_map = {}

    return _trust_map


def _get_map() -> dict[str, Any]:
    """Get the cached trust map, loading if needed."""
    if _trust_map is None:
        return load_trust_map()
    return _trust_map


# ── Domain lookup caches (built on first use) ──

_domain_to_country: dict[str, str] | None = None
_domain_to_trust: dict[str, float] | None = None
_io_domains: dict[str, str] | None = None


def _build_domain_caches() -> None:
    """Build domain→country and domain→trust level lookup caches."""
    global _domain_to_country, _domain_to_trust, _io_domains
    tm = _get_map()

    _domain_to_country = {}
    _domain_to_trust = {}
    _io_domains = {}

    # Country official + adjacent domains
    for country_code, info in (tm.get("countries") or {}).items():
        for domain in (info.get("official_domains") or []):
            d = domain.lower().strip()
            _domain_to_country[d] = country_code
            _domain_to_trust[d] = 1.0  # Official = full trust
        for domain in (info.get("adjacent_domains") or []):
            d = domain.lower().strip()
            _domain_to_country[d] = country_code
            _domain_to_trust[d] = 0.7  # Adjacent = high but not full

    # International organizations
    for org_name, info in (tm.get("international_organizations") or {}).items():
        trust = info.get("trust_level", 0.9)
        for domain in (info.get("domains") or []):
            d = domain.lower().strip()
            _io_domains[d] = org_name
            _domain_to_trust[d] = trust


def _ensure_caches() -> None:
    """Ensure domain caches are built."""
    if _domain_to_country is None:
        _build_domain_caches()


def _extract_domain(url_or_domain: str) -> str:
    """Extract the registerable domain from a URL or domain string."""
    d = url_or_domain.lower().strip()
    # Strip protocol
    for prefix in ("https://", "http://", "//"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    # Strip path
    d = d.split("/")[0]
    # Strip port
    d = d.split(":")[0]
    # Strip www.
    if d.startswith("www."):
        d = d[4:]
    return d


def is_official_source(domain_or_url: str) -> bool:
    """Check if a domain is an official government or IO source.

    Args:
        domain_or_url: Domain name or full URL.

    Returns:
        True if the domain belongs to a government or international organization.
    """
    _ensure_caches()
    domain = _extract_domain(domain_or_url)

    # Direct match
    if domain in _domain_to_trust:
        return _domain_to_trust[domain] >= 0.9

    # Subdomain match: check if any registered domain is a suffix
    for d, trust in (_domain_to_trust or {}).items():
        if domain.endswith("." + d) and trust >= 0.9:
            return True

    return False


def get_trust_level(domain_or_url: str) -> float:
    """Get trust level for a domain (0.0–1.0).

    Returns:
        Trust level: 1.0 for official, 0.7 for adjacent, 0.0 for unknown.
    """
    _ensure_caches()
    domain = _extract_domain(domain_or_url)

    # Direct match
    if domain in _domain_to_trust:
        return _domain_to_trust[domain]

    # Subdomain match
    for d, trust in (_domain_to_trust or {}).items():
        if domain.endswith("." + d):
            return trust

    return 0.0


def get_country_for_domain(domain_or_url: str) -> str | None:
    """Get the country code for a domain, if it's a known official/adjacent source.

    Returns:
        Country code (e.g. "US", "Russia") or None.
    """
    _ensure_caches()
    domain = _extract_domain(domain_or_url)

    if domain in _domain_to_country:
        return _domain_to_country[domain]

    for d, country in (_domain_to_country or {}).items():
        if domain.endswith("." + d):
            return country

    return None


def get_country_official_domains(country_code: str) -> list[str]:
    """Get list of official domains for a country.

    Args:
        country_code: Country code (e.g. "US", "Russia", "Canada").

    Returns:
        List of official domain strings.
    """
    tm = _get_map()
    countries = tm.get("countries") or {}
    info = countries.get(country_code, {})
    return info.get("official_domains") or []


def get_country_policy_domains(country_code: str) -> list[str]:
    """Get the policy domain areas for a country (e.g. arctic, maritime, defense)."""
    tm = _get_map()
    countries = tm.get("countries") or {}
    info = countries.get(country_code, {})
    return info.get("policy_domains") or []


def verify_source_authority(
    domain_or_url: str,
    claimed_country: str,
    topic_domain: str = "",
) -> dict[str, Any]:
    """Verify whether a source has authority to speak on a topic for a country.

    Args:
        domain_or_url: Domain or URL of the source.
        claimed_country: Country the source claims to represent.
        topic_domain: Topic area (e.g. "arctic", "maritime", "defense").

    Returns:
        Dict with:
        - is_authoritative: bool
        - trust_level: float (0.0–1.0)
        - source_country: str or None
        - authority_reason: str explaining the verdict
    """
    _ensure_caches()
    domain = _extract_domain(domain_or_url)
    trust = get_trust_level(domain)
    source_country = get_country_for_domain(domain)

    # Check if domain belongs to claimed country
    if source_country and source_country.lower() == claimed_country.lower():
        # Official source for the claimed country
        policy_areas = get_country_policy_domains(source_country)
        if topic_domain and topic_domain.lower() in [p.lower() for p in policy_areas]:
            return {
                "is_authoritative": True,
                "trust_level": trust,
                "source_country": source_country,
                "authority_reason": f"Official {source_country} source with {topic_domain} policy coverage.",
            }
        return {
            "is_authoritative": True,
            "trust_level": trust,
            "source_country": source_country,
            "authority_reason": f"Official {source_country} source.",
        }

    # Check if it's an IO source
    if domain in (_io_domains or {}):
        org_name = _io_domains[domain]
        return {
            "is_authoritative": True,
            "trust_level": trust,
            "source_country": None,
            "authority_reason": f"International organization source ({org_name}).",
        }

    # Adjacent/analytical source
    if source_country:
        return {
            "is_authoritative": False,
            "trust_level": trust,
            "source_country": source_country,
            "authority_reason": f"Source from {source_country}, not {claimed_country}. "
                                f"May provide external analysis but not official {claimed_country} position.",
        }

    return {
        "is_authoritative": False,
        "trust_level": trust,
        "source_country": None,
        "authority_reason": "Unknown source not in official registry.",
    }


def compute_trust_score(
    domain_or_url: str = "",
    publisher_type: str = "",
    evidence_class: str = "",
) -> float:
    """Compute composite trust score combining domain, publisher type, and evidence class.

    Returns a 0.0–1.0 score. Higher = more trustworthy.
    """
    tm = _get_map()
    scores = []

    # Domain trust
    if domain_or_url:
        domain_trust = get_trust_level(domain_or_url)
        if domain_trust > 0:
            scores.append(domain_trust)

    # Publisher type trust
    if publisher_type:
        pt_trust = (tm.get("publisher_type_trust") or {}).get(publisher_type.lower(), 0.2)
        scores.append(pt_trust)

    # Evidence class trust
    if evidence_class:
        ec_trust = (tm.get("evidence_class_trust") or {}).get(evidence_class.lower(), 0.3)
        scores.append(ec_trust)

    if not scores:
        return 0.2  # Unknown source

    # Weighted average (domain trust gets more weight)
    if len(scores) == 1:
        return scores[0]
    elif len(scores) == 2:
        return 0.6 * scores[0] + 0.4 * scores[1]
    else:
        return 0.5 * scores[0] + 0.3 * scores[1] + 0.2 * scores[2]


def get_trust_map_summary() -> dict[str, Any]:
    """Get a summary of the trust map for diagnostics."""
    tm = _get_map()
    countries = tm.get("countries") or {}
    ios = tm.get("international_organizations") or {}

    return {
        "version": tm.get("version", "unknown"),
        "country_count": len(countries),
        "countries": list(countries.keys()),
        "io_count": len(ios),
        "organizations": list(ios.keys()),
        "total_official_domains": sum(
            len(c.get("official_domains") or []) for c in countries.values()
        ),
        "total_adjacent_domains": sum(
            len(c.get("adjacent_domains") or []) for c in countries.values()
        ),
    }
