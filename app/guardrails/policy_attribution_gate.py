"""
Phase 1.3: Policy Attribution Gate

First-class gate that determines whether the system may attribute a nation's
policy based on the evidence available.  Similar in spirit to the evidence
pre-gate but focused on *attribution fidelity* rather than retrieval relevance.

Signals:
  - primary-source presence
  - nation-authored evidence presence
  - publisher-country matches target country
  - attribution confidence
  - contradiction between primary and secondary sources
  - recency sufficiency for current-policy claims

Possible outputs (PolicyAttributionLevel):
  - DIRECT_POLICY_EVIDENCE_PRESENT
  - ONLY_SECONDARY_EVIDENCE
  - MIXED_ATTRIBUTION
  - STALE_PRIMARY_POLICY_ONLY
  - NO_POLICY_BASIS
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

log = logging.getLogger(__name__)


class PolicyAttributionLevel(str, Enum):
    """Output level of the policy attribution gate."""

    DIRECT_POLICY_EVIDENCE = "DIRECT_POLICY_EVIDENCE_PRESENT"
    ONLY_SECONDARY_EVIDENCE = "ONLY_SECONDARY_EVIDENCE"
    MIXED_ATTRIBUTION = "MIXED_ATTRIBUTION"
    STALE_PRIMARY_POLICY = "STALE_PRIMARY_POLICY_ONLY"
    NO_POLICY_BASIS = "NO_POLICY_BASIS"


# Wording rules keyed by attribution level
ATTRIBUTION_WORDING: dict[PolicyAttributionLevel, dict[str, str]] = {
    PolicyAttributionLevel.DIRECT_POLICY_EVIDENCE: {
        "prefix": "",
        "template": "{country}'s official {domain} policy emphasizes",
        "qualifier": "",
    },
    PolicyAttributionLevel.MIXED_ATTRIBUTION: {
        "prefix": "",
        "template": "{country} government materials indicate",
        "qualifier": "based on a mix of official and analytical sources",
    },
    PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE: {
        "prefix": "[ATTRIBUTION NOTE] ",
        "template": "External analysis characterizes {country}'s position as",
        "qualifier": "based solely on third-party analysis — no direct official policy material retrieved",
    },
    PolicyAttributionLevel.STALE_PRIMARY_POLICY: {
        "prefix": "[TEMPORAL NOTE] ",
        "template": "Historical {country} policy documents indicate",
        "qualifier": "primary policy evidence predates the recency threshold — current position may differ",
    },
    PolicyAttributionLevel.NO_POLICY_BASIS: {
        "prefix": "[INSUFFICIENT EVIDENCE] ",
        "template": "Open-source evidence is insufficient to confidently attribute a unified {country} national position",
        "qualifier": "no policy-attributable evidence found for this country",
    },
}

# User-facing standard labels and strength caps keyed by attribution level
ATTRIBUTION_STANDARD_LABELS: dict[PolicyAttributionLevel, str] = {
    PolicyAttributionLevel.DIRECT_POLICY_EVIDENCE: "Direct official policy",
    PolicyAttributionLevel.MIXED_ATTRIBUTION: "Mixed official + analysis",
    PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE: "External analysis only",
    PolicyAttributionLevel.STALE_PRIMARY_POLICY: "Historical official policy only",
    PolicyAttributionLevel.NO_POLICY_BASIS: "No policy basis",
}

ATTRIBUTION_STRENGTH_CAPS: dict[PolicyAttributionLevel, str] = {
    PolicyAttributionLevel.DIRECT_POLICY_EVIDENCE: "May describe this as current official policy.",
    PolicyAttributionLevel.MIXED_ATTRIBUTION: "State that government materials indicate the position and keep analytical support explicit.",
    PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE: "Do not present this as official policy; attribute it to external analysis.",
    PolicyAttributionLevel.STALE_PRIMARY_POLICY: "Use historical framing and state that the current position may differ.",
    PolicyAttributionLevel.NO_POLICY_BASIS: "State that evidence is insufficient to attribute a unified national position.",
}


@dataclass
class PolicyAttributionResult:
    """Result from the policy attribution gate for one country."""

    country: str
    level: PolicyAttributionLevel
    signals: dict[str, Any] = field(default_factory=dict)
    primary_source_count: int = 0
    secondary_source_count: int = 0
    nation_authored_count: int = 0
    avg_attribution_confidence: float = 0.0
    has_stale_primary: bool = False
    has_current_primary: bool = False
    wording: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if not self.wording:
            self.wording = ATTRIBUTION_WORDING.get(
                self.level, ATTRIBUTION_WORDING[PolicyAttributionLevel.NO_POLICY_BASIS]
            )


def evaluate_policy_attribution(
    country: str,
    sources: list,
    recency_threshold_years: int = 5,
) -> PolicyAttributionResult:
    """Run the policy attribution gate for a single country.

    Args:
        country: The target country we're trying to attribute policy to.
        sources: List of Source objects in the evidence pack.
        recency_threshold_years: How old a primary source can be before it's "stale".

    Returns:
        PolicyAttributionResult with level and signals.
    """
    from datetime import datetime

    target = country.strip().lower()
    current_year = datetime.now().year

    primary_sources = []
    secondary_sources = []
    nation_authored = []
    publisher_country_matches = 0
    attribution_confidences: list[float] = []
    stale_primary_count = 0
    current_primary_count = 0

    for s in sources:
        evidence_class = getattr(s, "evidence_class", None) or "secondary"
        publisher_country = (
            (getattr(s, "publisher_country", None) or "").strip().lower()
        )
        source_country = (getattr(s, "source_country", None) or "").strip().lower()
        position_conf = getattr(s, "nation_position_confidence", None)
        published_year = getattr(s, "published_year", None)
        policy_state = getattr(s, "policy_state", None) or "unclear"
        perspective = getattr(s, "source_perspective", None) or "unknown"

        # Check subject_countries to see if this source is about the target
        subject_countries = getattr(s, "subject_countries", None) or ""
        subjects = {
            sc.strip().lower() for sc in subject_countries.split(",") if sc.strip()
        }
        is_about_target = target in subjects or source_country == target

        if not is_about_target:
            continue  # Skip sources not about this country

        if evidence_class == "primary":
            primary_sources.append(s)
            # Check recency — but policy_state overrides age-based staleness.
            # A policy document marked "current" (not superseded) is still
            # valid regardless of publication year. Treaties and statutes
            # don't expire with age.
            doc_type = (
                getattr(s, "doc_type", None)
                or getattr(s, "policy_expression_type", None)
                or ""
            ).lower()
            _DURABLE_DOC_TYPES = {
                "treaty_text",
                "statute_regulation",
                "treaty",
                "convention",
                "regulation",
                "statute",
                "official_policy_strategy",
            }
            if policy_state == "current" or doc_type in _DURABLE_DOC_TYPES:
                current_primary_count += 1
            elif published_year:
                age = current_year - published_year
                if age <= recency_threshold_years:
                    current_primary_count += 1
                else:
                    stale_primary_count += 1
            else:
                stale_primary_count += 1  # Assume stale if no year and no policy_state
        else:
            secondary_sources.append(s)

        # Nation-authored check
        if publisher_country == target and perspective in (
            "official_primary",
            "official_adjacent",
        ):
            nation_authored.append(s)
        if publisher_country == target:
            publisher_country_matches += 1

        # Attribution confidence
        if position_conf is not None and position_conf > 0:
            attribution_confidences.append(position_conf)

    avg_conf = (
        sum(attribution_confidences) / len(attribution_confidences)
        if attribution_confidences
        else 0.0
    )

    # ── Determine attribution level ──
    has_primary = len(primary_sources) > 0
    has_nation_authored = len(nation_authored) > 0
    has_secondary = len(secondary_sources) > 0
    has_current = current_primary_count > 0
    has_stale = stale_primary_count > 0 and not has_current

    if has_nation_authored and has_current:
        level = PolicyAttributionLevel.DIRECT_POLICY_EVIDENCE
    elif has_nation_authored and has_stale:
        # Nation-authored but stale — still more authoritative than generic primary
        level = PolicyAttributionLevel.STALE_PRIMARY_POLICY
    elif has_primary and has_current and not has_nation_authored:
        # Primary but not nation-authored (e.g. IO docs about the country)
        level = PolicyAttributionLevel.MIXED_ATTRIBUTION
    elif has_primary and has_stale:
        level = PolicyAttributionLevel.STALE_PRIMARY_POLICY
    elif has_primary and has_secondary:
        level = PolicyAttributionLevel.MIXED_ATTRIBUTION
    elif has_secondary and not has_primary:
        level = PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE
    elif not has_primary and not has_secondary:
        level = PolicyAttributionLevel.NO_POLICY_BASIS
    else:
        level = PolicyAttributionLevel.MIXED_ATTRIBUTION

    signals = {
        "primary_count": len(primary_sources),
        "secondary_count": len(secondary_sources),
        "nation_authored_count": len(nation_authored),
        "publisher_country_matches": publisher_country_matches,
        "avg_attribution_confidence": round(avg_conf, 3),
        "current_primary_count": current_primary_count,
        "stale_primary_count": stale_primary_count,
        "has_nation_authored": has_nation_authored,
        "has_current_primary": has_current,
    }

    if has_nation_authored and has_stale:
        signals["stale_nation_authored"] = True

    result = PolicyAttributionResult(
        country=country,
        level=level,
        signals=signals,
        primary_source_count=len(primary_sources),
        secondary_source_count=len(secondary_sources),
        nation_authored_count=len(nation_authored),
        avg_attribution_confidence=avg_conf,
        has_stale_primary=has_stale,
        has_current_primary=has_current,
    )

    log.info(
        "policy_attribution_gate: country=%s level=%s primary=%d nation_authored=%d secondary=%d avg_conf=%.2f",
        country,
        level.value,
        len(primary_sources),
        len(nation_authored),
        len(secondary_sources),
        avg_conf,
    )

    return result


def evaluate_policy_attribution_batch(
    countries: list[str],
    sources: list,
    recency_threshold_years: int = 5,
) -> dict[str, PolicyAttributionResult]:
    """Run the policy attribution gate for multiple countries.

    Returns a dict mapping country name to its PolicyAttributionResult.
    """
    results = {}
    for country in countries:
        results[country] = evaluate_policy_attribution(
            country, sources, recency_threshold_years
        )
    return results


def get_attribution_wording(
    level: PolicyAttributionLevel, country: str, domain: str = "Arctic"
) -> str:
    """Get the appropriate wording template for a given attribution level.

    Returns a formatted string ready for use in report composition.
    """
    wording = ATTRIBUTION_WORDING.get(
        level, ATTRIBUTION_WORDING[PolicyAttributionLevel.NO_POLICY_BASIS]
    )
    prefix = wording["prefix"]
    template = wording["template"].format(country=country, domain=domain)
    qualifier = wording["qualifier"]

    if qualifier:
        return f"{prefix}{template} ({qualifier})"
    return f"{prefix}{template}"


def build_policy_basis_note(result: PolicyAttributionResult) -> str:
    """Build a concise basis note for deterministic policy attribution summaries."""
    counts = (
        f"{result.primary_source_count} primary, "
        f"{result.nation_authored_count} nation-authored, "
        f"{result.secondary_source_count} secondary"
    )
    if result.has_stale_primary and not result.has_current_primary:
        suffix = "primary evidence is stale; current policy may differ"
    elif result.has_current_primary and result.nation_authored_count > 0:
        suffix = "current nation-authored policy evidence present"
    elif result.has_current_primary:
        suffix = "current primary evidence present, but not nation-authored"
    elif result.secondary_source_count and not result.primary_source_count:
        suffix = "no direct official policy material retrieved"
    else:
        suffix = "no policy-attributable evidence retrieved"
    return f"{counts}; {suffix}"


def build_policy_attribution_summary(
    policy_attribution_results: dict[str, PolicyAttributionResult] | None,
    domain: str = "Arctic",
) -> list[dict[str, Any]]:
    """Build a deterministic response-standard block for policy attribution."""
    if not policy_attribution_results:
        return []

    summary: list[dict[str, Any]] = []
    for country, result in policy_attribution_results.items():
        summary.append(
            {
                "country": country,
                "attribution_level": result.level.value,
                "attribution_label": ATTRIBUTION_STANDARD_LABELS.get(
                    result.level, "No policy basis"
                ),
                "required_wording": get_attribution_wording(
                    result.level, country, domain
                ),
                "strength_cap": ATTRIBUTION_STRENGTH_CAPS.get(
                    result.level,
                    "State the evidentiary basis explicitly and avoid over-claiming.",
                ),
                "basis_note": build_policy_basis_note(result),
                "primary_source_count": result.primary_source_count,
                "nation_authored_source_count": result.nation_authored_count,
                "secondary_source_count": result.secondary_source_count,
                "attribution_confidence": round(result.avg_attribution_confidence, 3),
            }
        )
    return summary
