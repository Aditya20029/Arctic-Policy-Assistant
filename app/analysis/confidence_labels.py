"""
Confidence label mapping for assessment display.

Converts raw numeric confidence (0.0–1.0) to interpretable qualitative labels
with driver signals (authority, agreement, freshness, coverage).

Per Scott Johnson's feedback (March 2026): confidence is non-linear, contextual,
and should never be shown as a raw percentage. This module provides the mapping.

Agreement signal: real corroboration from unique source count + tier diversity
  — NOT citation count (a single source cited twice ≠ corroboration).
Freshness signal: computed from cited sources' publish/fetch dates
  — NOT hardcoded "Fresh" placeholder.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal


ConfidenceLabel = Literal["High", "Medium", "Low"]
EvidenceStrength = Literal["Strong", "Mixed", "Weak"]

# Staleness thresholds (days) — mirrors app/temporal.py _STALENESS_THRESHOLDS
_FRESHNESS_DAYS = {"fresh": 365, "aging": 365 * 3}  # >aging = stale


def confidence_label(score: float) -> ConfidenceLabel:
    """Map a numeric confidence score to a qualitative label."""
    if score >= 0.80:
        return "High"
    if score >= 0.55:
        return "Medium"
    return "Low"


def evidence_strength(score: float) -> EvidenceStrength:
    """Separate label for evidence quality (independent of model confidence)."""
    if score >= 0.80:
        return "Strong"
    if score >= 0.55:
        return "Mixed"
    return "Weak"


def _classify_freshness_single(date_str: str, now: datetime | None = None) -> str:
    """Classify a single date string as 'Fresh', 'Aging', or 'Stale'."""
    if now is None:
        now = datetime.now()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y"):
        try:
            dt = datetime.strptime(str(date_str)[:19], fmt)
            days_old = max(0, (now - dt).days)
            if days_old < _FRESHNESS_DAYS["fresh"]:
                return "Fresh"
            if days_old < _FRESHNESS_DAYS["aging"]:
                return "Aging"
            return "Stale"
        except ValueError:
            continue
    return "Aging"  # unparseable → conservative default


def _compute_freshness(
    citations: list[str],
    source_dates: dict[str, str] | None,
    now: datetime | None = None,
    source_doc_types: dict[str, str] | None = None,
) -> str:
    """Aggregate freshness across cited sources.

    Uses best-of strategy: if any cited source is fresh, the assessment
    is considered to have fresh support (optimistic but defensible —
    the JAG officer benefits from knowing recent material was used).

    Legal instruments (treaties, statutes, court decisions, current policy)
    are always treated as "Fresh" regardless of publication date — their
    authority derives from legal force, not recency.
    """
    if not source_dates or not citations:
        return "Aging"  # no temporal data → conservative default

    _LEGAL_DOC_TYPES = {
        "treaty_text",
        "statute_regulation",
        "treaty",
        "convention",
        "regulation",
        "statute",
        "executive_order",
        "declaration",
        "agreement",
        "protocol",
        "resolution",
        "law",
        "official_policy_strategy",
    }

    rank = {"Fresh": 0, "Aging": 1, "Stale": 2}
    best = 2  # start at Stale
    found_any = False

    for sid in citations:
        # Legal instruments are always fresh — they're binding law
        if source_doc_types:
            dt = (source_doc_types.get(sid) or "").lower()
            if dt in _LEGAL_DOC_TYPES:
                best = 0  # Fresh
                found_any = True
                continue

        date_str = source_dates.get(sid)
        if not date_str:
            continue
        found_any = True
        label = _classify_freshness_single(date_str, now)
        best = min(best, rank[label])

    if not found_any:
        return "Aging"

    return {0: "Fresh", 1: "Aging", 2: "Stale"}[best]


def confidence_drivers(
    assessment: dict,
    source_tiers: dict[str, int] | None = None,
    source_dates: dict[str, str] | None = None,
    source_doc_types: dict[str, str] | None = None,
) -> dict:
    """
    Extract confidence driver signals from an assessment.

    Returns a dict with:
      - label: "High" / "Medium" / "Low"
      - strength: "Strong" / "Mixed" / "Weak"
      - authority: bool — whether tier 1/2 sources are cited
      - agreement: "High" / "Medium" / "Low" — real corroboration
      - freshness: "Fresh" / "Aging" / "Stale" — from cited source dates
      - coverage: bool — whether evidence_quote is non-empty
      - tooltip: human-readable explanation string
    """
    conf = float(assessment.get("confidence", 0))
    citations = assessment.get("citations", []) or []
    quote = (assessment.get("evidence_quote") or "").strip()

    label = confidence_label(conf)
    strength = evidence_strength(conf)

    # Authority: check if any cited source is tier 1 or 2
    has_authority = False
    if source_tiers and citations:
        has_authority = any(source_tiers.get(sid, 99) <= 2 for sid in citations)

    # Corroboration: unique sources + tier diversity (replaces simple citation count)
    unique_sources = set(citations)
    n_unique = len(unique_sources)
    has_tier_diversity = False
    if source_tiers and n_unique >= 2:
        tiers_present = {source_tiers.get(sid, 99) for sid in unique_sources}
        has_tier_diversity = len(tiers_present) > 1

    if n_unique >= 2 and has_authority:
        agreement = "High"
    elif n_unique >= 2 or (n_unique == 1 and has_authority):
        agreement = "Medium"
    else:
        agreement = "Low"

    # Coverage: is there a quote backing this?
    has_coverage = bool(quote)

    # Freshness: real signal from cited source dates
    # Legal instruments are always fresh — their authority doesn't expire
    freshness = _compute_freshness(
        citations, source_dates, source_doc_types=source_doc_types
    )

    # Build tooltip
    parts = []
    if has_authority:
        parts.append("Tier 1/2 sources cited")
    else:
        parts.append("No primary-authority sources")

    if n_unique >= 2:
        extra = " (multi-tier)" if has_tier_diversity else ""
        parts.append(f"Corroboration: {n_unique} sources{extra}")
    elif n_unique == 1:
        parts.append("Single source only")
    else:
        parts.append("No citations")

    parts.append(f"Recency: {freshness.lower()}")

    if not has_coverage:
        parts.append("No evidence quote provided")

    tooltip = (
        f"Confidence reflects source authority, corroboration, and recency — "
        f"it is not a linear probability. {'; '.join(parts)}."
    )

    # Confidence type: distinguish legal certainty from analytical inference
    # Legal: backed by treaty text, statute, or binding instrument (high authority + legal doc type)
    # Analytical: based on policy analysis, secondary sources, or inference
    _has_legal_backing = False
    if source_tiers and citations:
        for sid in citations:
            tier = source_tiers.get(sid, 99)
            doc_type = (source_doc_types or {}).get(sid, "")
            if tier <= 1 and doc_type in (
                "treaty_text",
                "statute_regulation",
                "convention",
                "protocol",
            ):
                _has_legal_backing = True
                break
    confidence_type = "legal" if _has_legal_backing and has_authority else "analytical"

    return {
        "label": label,
        "strength": strength,
        "confidence_type": confidence_type,
        "authority": has_authority,
        "agreement": agreement,
        "freshness": freshness,
        "coverage": has_coverage,
        "tooltip": tooltip,
    }


def enrich_assessments_with_labels(
    assessments: list[dict],
    source_tiers: dict[str, int] | None = None,
    source_dates: dict[str, str] | None = None,
    source_doc_types: dict[str, str] | None = None,
) -> list[dict]:
    """
    Add confidence_label + confidence_drivers to each assessment dict (in-place).

    Does NOT mutate the original confidence score — adds new keys only.
    """
    for a in assessments:
        drivers = confidence_drivers(a, source_tiers, source_dates, source_doc_types)
        a["confidence_label"] = drivers["label"]
        a["confidence_drivers"] = drivers
    return assessments


TrustLevel = Literal["Strong", "Mixed", "Weak"]


def compute_trust_summary(assessments: list[dict]) -> dict:
    """Aggregate per-assessment confidence drivers into a single trust badge.

    Returns:
        {
            "level": "Strong" | "Mixed" | "Weak",
            "authority_pct": float,   # % of assessments with tier 1/2
            "corroboration": {"High": n, "Medium": n, "Low": n},
            "freshness": {"Fresh": n, "Aging": n, "Stale": n},
            "coverage_pct": float,    # % with evidence quote
            "tooltip": str,
        }
    """
    if not assessments:
        return {
            "level": "Weak",
            "authority_pct": 0.0,
            "corroboration": {"High": 0, "Medium": 0, "Low": 0},
            "freshness": {"Fresh": 0, "Aging": 0, "Stale": 0},
            "coverage_pct": 0.0,
            "tooltip": "No assessments to evaluate.",
            "reasoning": "No assessments available for trust evaluation.",
        }

    n = len(assessments)
    authority_count = 0
    corr = {"High": 0, "Medium": 0, "Low": 0}
    fresh = {"Fresh": 0, "Aging": 0, "Stale": 0}
    coverage_count = 0

    for a in assessments:
        d = a.get("confidence_drivers")
        if not d:
            corr["Low"] += 1
            fresh["Aging"] += 1
            continue
        if d.get("authority"):
            authority_count += 1
        corr[d.get("agreement", "Low")] = corr.get(d.get("agreement", "Low"), 0) + 1
        fresh[d.get("freshness", "Aging")] = (
            fresh.get(d.get("freshness", "Aging"), 0) + 1
        )
        if d.get("coverage"):
            coverage_count += 1

    authority_pct = authority_count / n
    coverage_pct = coverage_count / n
    corr_good_pct = (corr["High"] + corr["Medium"]) / n
    fresh_good_pct = (fresh["Fresh"] + fresh["Aging"]) / n

    # Grading logic:
    #   Strong: majority authoritative + good corroboration + good freshness + good coverage
    #   Weak:   low authority OR mostly uncorroborated OR mostly stale OR poor coverage
    #   Mixed:  everything else
    if (
        authority_pct >= 0.4
        and corr_good_pct >= 0.6
        and fresh_good_pct >= 0.6
        and coverage_pct >= 0.5
    ):
        level: TrustLevel = "Strong"
    elif authority_pct < 0.2 or corr["Low"] / n > 0.5 or coverage_pct < 0.3:
        level = "Weak"
    else:
        level = "Mixed"

    # Build reasoning from signal strengths
    if level == "Strong":
        reasoning = (
            f"Strong authority coverage ({authority_pct:.0%}), "
            f"good corroboration ({corr['High']}H/{corr['Medium']}M), "
            f"and {'fresh' if fresh['Fresh'] > 0 else 'adequate'} evidence"
        )
    elif level == "Weak":
        weaknesses = []
        if authority_pct < 0.2:
            weaknesses.append(f"low authority coverage ({authority_pct:.0%})")
        if corr["Low"] / n > 0.5:
            weaknesses.append(f"weak corroboration ({corr['Low']}/{n} low-agreement)")
        if coverage_pct < 0.3:
            weaknesses.append(f"poor evidence coverage ({coverage_pct:.0%})")
        reasoning = (
            "Weak due to " + ", ".join(weaknesses)
            if weaknesses
            else "Weak overall signal strength"
        )
    else:
        strengths = []
        weaknesses = []
        if authority_pct >= 0.4:
            strengths.append("authority")
        else:
            weaknesses.append("authority")
        if corr_good_pct >= 0.6:
            strengths.append("corroboration")
        else:
            weaknesses.append("corroboration")
        if fresh_good_pct >= 0.6:
            strengths.append("freshness")
        else:
            weaknesses.append("freshness")
        if coverage_pct >= 0.5:
            strengths.append("coverage")
        else:
            weaknesses.append("coverage")
        if strengths and weaknesses:
            reasoning = (
                f"Strong on {', '.join(strengths)}; weak on {', '.join(weaknesses)}"
            )
        else:
            reasoning = "Mixed signal strength across all dimensions"

    tooltip_parts = [
        f"Authority: {authority_pct:.0%} of assessments cite tier 1/2 sources",
        f"Corroboration: {corr['High']}H {corr['Medium']}M {corr['Low']}L",
        f"Freshness: {fresh['Fresh']}F {fresh['Aging']}A {fresh['Stale']}S",
        f"Evidence coverage: {coverage_pct:.0%}",
    ]

    return {
        "level": level,
        "authority_pct": round(authority_pct, 3),
        "corroboration": corr,
        "freshness": fresh,
        "coverage_pct": round(coverage_pct, 3),
        "tooltip": " · ".join(tooltip_parts),
        "reasoning": reasoning,
    }
