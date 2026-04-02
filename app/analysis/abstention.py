"""
Phase 2.3: Calibrated Abstention Layer

Determines when the system should abstain from making a claim rather than
producing a low-confidence assertion. Abstention is triggered when:

1. Evidence is insufficient for the query's attribution sensitivity level
2. Policy attribution gate returns NO_POLICY_BASIS for a policy-position query
3. Confidence decomposition shows critical weakness in a required dimension
4. Superseded/stale evidence is the only available evidence

Abstention outputs:
  - ABSTAIN: System refuses to answer this specific aspect
  - HEDGE: System provides answer but with strong caveats
  - PROCEED: System has sufficient evidence to answer confidently
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

log = logging.getLogger(__name__)


class AbstentionLevel(str, Enum):
    """How the system should handle an evidence gap."""

    ABSTAIN = "ABSTAIN"  # Do not make claims — insufficient evidence
    HEDGE = "HEDGE"  # Make claims with strong caveats
    PROCEED = "PROCEED"  # Sufficient evidence to proceed


@dataclass
class AbstentionDecision:
    """Abstention decision for a specific claim/aspect of the report."""

    level: AbstentionLevel
    reason: str
    aspect: str = ""  # "Russia_policy", "legal_basis", etc.
    evidence_signals: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "level": self.level.value,
            "reason": self.reason,
            "aspect": self.aspect,
            "evidence_signals": self.evidence_signals,
        }


@dataclass
class ConfidenceDecomposition:
    """Phase 2.4: Multi-dimensional confidence breakdown.

    Instead of a single confidence number, decompose into dimensions:
    - retrieval: How well did we find relevant evidence?
    - attribution: Can we attribute claims to authoritative sources?
    - temporal: Is the evidence current enough?
    - diversity: Do multiple independent sources agree?
    - legal_anchor: Is there primary legal authority?
    """

    retrieval: float = 0.5  # 0.0-1.0
    attribution: float = 0.5  # 0.0-1.0
    temporal: float = 0.5  # 0.0-1.0
    diversity: float = 0.5  # 0.0-1.0
    legal_anchor: float = 0.5  # 0.0-1.0

    @property
    def composite(self) -> float:
        """Weighted composite score."""
        weights = {
            "retrieval": 0.28,
            "attribution": 0.27,
            "temporal": 0.10,
            "diversity": 0.15,
            "legal_anchor": 0.20,
        }
        total = sum(getattr(self, dim) * w for dim, w in weights.items())
        return round(min(1.0, max(0.0, total)), 3)

    @property
    def weakest_dimension(self) -> str:
        """Return the name of the weakest dimension."""
        dims = {
            "retrieval": self.retrieval,
            "attribution": self.attribution,
            "temporal": self.temporal,
            "diversity": self.diversity,
            "legal_anchor": self.legal_anchor,
        }
        return min(dims, key=dims.get)

    @property
    def top_drivers(self) -> list[dict]:
        """Return dimensions sorted by impact (weakest first), with labels."""
        _LABELS = {
            "retrieval": "Evidence retrieval depth",
            "attribution": "Source authority & attribution",
            "temporal": "Evidence recency",
            "diversity": "Source independence & diversity",
            "legal_anchor": "Primary legal authority",
        }
        dims = [
            {"dimension": d, "score": round(getattr(self, d), 3), "label": _LABELS[d]}
            for d in (
                "retrieval",
                "attribution",
                "temporal",
                "diversity",
                "legal_anchor",
            )
        ]
        dims.sort(key=lambda x: x["score"])
        return dims

    @property
    def confidence_summary(self) -> str:
        """Human-readable summary of confidence drivers."""
        drivers = self.top_drivers
        weakest = drivers[0]
        strongest = drivers[-1]
        comp = self.composite
        level = "HIGH" if comp >= 0.70 else ("MODERATE" if comp >= 0.45 else "LOW")
        parts = [f"Overall confidence: {level} ({comp:.0%})."]
        if weakest["score"] < 0.40:
            parts.append(f"Weakest: {weakest['label']} ({weakest['score']:.0%}).")
        if strongest["score"] >= 0.70:
            parts.append(f"Strongest: {strongest['label']} ({strongest['score']:.0%}).")
        return " ".join(parts)

    def to_dict(self) -> dict:
        return {
            "retrieval": self.retrieval,
            "attribution": self.attribution,
            "temporal": self.temporal,
            "diversity": self.diversity,
            "legal_anchor": self.legal_anchor,
            "composite": self.composite,
            "weakest_dimension": self.weakest_dimension,
            "top_drivers": self.top_drivers,
            "summary": self.confidence_summary,
        }


def compute_confidence_decomposition(
    pack_diagnostics: dict,
    policy_attribution_results: dict | None = None,
    evidence_quality: dict | None = None,
    temporal_data: dict | None = None,
    query_intent=None,
) -> ConfidenceDecomposition:
    """Compute multi-dimensional confidence breakdown.

    Args:
        pack_diagnostics: Evidence pack diagnostics (from retrieval).
        policy_attribution_results: From the policy attribution gate.
        evidence_quality: From compute_evidence_quality().
        temporal_data: From analyze_temporal_context().
        query_intent: From classify_query_intent().
    """
    evidence_quality = evidence_quality or {}
    temporal_data = temporal_data or {}

    # ── Retrieval confidence (continuous) ──
    chunk_count = pack_diagnostics.get("total_chunks_after_rrf", 0) or len(
        pack_diagnostics.get("chunk_ids", [])
    )
    pre_gate = pack_diagnostics.get("evidence_pre_gate", {})
    gate_score = pre_gate.get("score", 0.0) if pre_gate else 0.0
    agreement = pre_gate.get("agreement_blended", 0.0) if pre_gate else 0.0

    # Continuous: blend chunk saturation (0-25 → 0-1), gate quality, and agreement
    # Wider range: 0.1 (nothing) to 0.95 (excellent)
    chunk_saturation = min(1.0, chunk_count / 25.0)
    retrieval = (
        0.1
        + 0.45 * chunk_saturation
        + 0.25 * min(1.0, gate_score / 0.5)
        + 0.15 * min(1.0, agreement / 0.25)
    )
    retrieval = min(0.95, max(0.1, retrieval))

    # ── Attribution confidence (weighted by country coverage) ──
    attribution = 0.5  # default
    if policy_attribution_results:
        from app.guardrails.policy_attribution_gate import PolicyAttributionLevel

        _level_scores = {
            PolicyAttributionLevel.DIRECT_POLICY_EVIDENCE: 0.90,
            PolicyAttributionLevel.MIXED_ATTRIBUTION: 0.65,
            PolicyAttributionLevel.STALE_PRIMARY_POLICY: 0.40,
            PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE: 0.30,
            PolicyAttributionLevel.NO_POLICY_BASIS: 0.10,
        }
        # Average across countries instead of taking best
        _attr_scores = [
            _level_scores.get(r.level, 0.5) for r in policy_attribution_results.values()
        ]
        if _attr_scores:
            attribution = sum(_attr_scores) / len(_attr_scores)

    # ── Temporal confidence ──
    recency_score = temporal_data.get("recency_score")
    _ev_dates = temporal_data.get("evidence_dates", [])
    n_evidence_dates = len(_ev_dates) if isinstance(_ev_dates, list) else 0
    if recency_score is not None:
        temporal = min(1.0, recency_score)
    else:
        # No temporal data: use moderate default (0.5) rather than penalizing —
        # many policy documents are undated, which is a corpus property not an
        # evidence quality signal.
        temporal = 0.5

    staleness_warnings = temporal_data.get("staleness_warnings", [])
    if staleness_warnings and n_evidence_dates > 0:
        # Normalize warnings by evidence count — 3 stale out of 30 is fine,
        # 3 stale out of 3 is concerning.
        stale_ratio = len(staleness_warnings) / max(n_evidence_dates, 1)
        # Diminishing penalty based on ratio, not raw count.
        # ratio 0.3 → -0.05, ratio 0.5 → -0.10, ratio 0.8 → -0.15, ratio 1.0 → -0.18
        staleness_penalty = 0.20 * stale_ratio / (1 + 0.1 * stale_ratio)
        temporal = max(0.20, temporal - staleness_penalty)
    elif staleness_warnings:
        # No evidence dates to normalize against — light flat penalty
        staleness_penalty = min(0.15, len(staleness_warnings) * 0.03)
        temporal = max(0.20, temporal - staleness_penalty)

    # ── Diversity confidence (continuous) ──
    source_count = len(pack_diagnostics.get("source_ids", []))
    tier_mix = pack_diagnostics.get("source_tier_breakdown", {})
    curated_count = tier_mix.get("curated", 0)
    web_count = tier_mix.get("web", 0)
    has_both_tiers = curated_count > 0 and web_count > 0

    # Continuous: source saturation + tier bonus
    source_saturation = min(1.0, source_count / 15.0)
    tier_bonus = 0.1 if has_both_tiers else 0.0
    # Penalize single-perspective evidence
    perspective_balance = min(curated_count, web_count) / max(
        max(curated_count, web_count), 1
    )
    diversity = 0.15 + 0.55 * source_saturation + tier_bonus + 0.2 * perspective_balance
    diversity = min(0.95, max(0.15, diversity))

    # ── Legal anchor confidence (continuous) ──
    has_primary = evidence_quality.get("primary_authority_present", False)
    authority_mix = evidence_quality.get("authority_mix", {})
    # Handle multiple key formats: int (1), str ("1"), or named ("tier1")
    tier1_count = (
        authority_mix.get(1, 0)
        + authority_mix.get("1", 0)
        + authority_mix.get("tier1", 0)
    )
    tier2_count = (
        authority_mix.get(2, 0)
        + authority_mix.get("2", 0)
        + authority_mix.get("tier2", 0)
    )
    tier3_count = (
        authority_mix.get(3, 0)
        + authority_mix.get("3", 0)
        + authority_mix.get("tier3", 0)
    )

    # Phase 5: Sub-tier breakdown (1A binding vs 1B official non-binding)
    tier1a_count = authority_mix.get("tier1a", 0)
    tier1b_count = authority_mix.get("tier1b", 0)

    # If sub-tier data available, use refined formula; otherwise fall back to original
    if tier1a_count > 0 or tier1b_count > 0:
        # Phase 5: Authority-aware legal anchor with 1A/1B distinction
        legal_anchor = 0.15  # base
        legal_anchor += min(
            0.35, tier1a_count * 0.06
        )  # 1A binding authority (saturates at 6)
        legal_anchor += min(
            0.15, tier1b_count * 0.05
        )  # 1B official non-binding (saturates at 3)
        legal_anchor += min(0.10, tier2_count * 0.04)  # think tanks/academic
        legal_anchor += min(0.03, tier3_count * 0.005)  # generic web (minimal)
    else:
        # Original formula (backward compat for curated-only evidence)
        legal_anchor = 0.15
        legal_anchor += min(0.45, tier1_count * 0.22)
        legal_anchor += min(0.25, tier2_count * 0.12)
        legal_anchor += min(0.08, tier3_count * 0.02)

    if has_primary and tier1_count == 0 and tier2_count == 0:
        legal_anchor = max(legal_anchor, 0.30)  # floor for having any primary

    # Phase 5: Authority diversity bonus (max 0.10)
    distinct_institutions = evidence_quality.get("distinct_institutions", set())
    distinct_authority_types = evidence_quality.get("distinct_authority_types", set())
    distinct_countries = evidence_quality.get("distinct_countries", set())

    if distinct_institutions or distinct_authority_types or distinct_countries:
        institution_div = min(1.0, len(distinct_institutions) / 5.0)
        type_div = min(1.0, len(distinct_authority_types) / 3.0)
        country_div = min(1.0, len(distinct_countries) / 3.0)

        # Country diversity weighted by query type: weaker for domestic queries
        _qi = query_intent or {}
        _attr_sens = (
            _qi.get("attribution_sensitivity", 0.5)
            if isinstance(_qi, dict)
            else getattr(_qi, "attribution_sensitivity", 0.5)
        )
        _n_countries = (
            len(pack_diagnostics.get("countries", []))
            if isinstance(pack_diagnostics, dict)
            else 0
        )
        is_domestic = _n_countries <= 1 and _attr_sens < 0.6
        country_weight = 0.3 if is_domestic else 1.0

        diversity_bonus = 0.10 * (
            0.4 * institution_div + 0.3 * type_div + country_weight * country_div
        )
        # Normalize if country_weight < 1.0
        total_w = 0.4 + 0.3 + country_weight
        diversity_bonus = (
            0.10
            * (0.4 * institution_div + 0.3 * type_div + country_weight * country_div)
            / (total_w if total_w != 1.0 else 1.0)
        )

        # Cross-confirmation bonus: multiple independent sources corroborating
        cross_confirm = (
            0.05 if len(distinct_institutions) >= 3 and tier1a_count >= 2 else 0.0
        )
        legal_anchor += diversity_bonus + cross_confirm

    # Inflation guard: legal_anchor > 0.80 requires strong justification
    if legal_anchor > 0.80:
        strong_justification = tier1a_count >= 2 or (  # ≥2 distinct 1A sources
            tier1a_count >= 1 and len(distinct_institutions) >= 3
        )  # 1A + cross-institution
        if not strong_justification:
            legal_anchor = min(legal_anchor, 0.80)

    legal_anchor = min(0.95, max(0.15, legal_anchor))

    decomp = ConfidenceDecomposition(
        retrieval=round(retrieval, 3),
        attribution=round(attribution, 3),
        temporal=round(temporal, 3),
        diversity=round(diversity, 3),
        legal_anchor=round(legal_anchor, 3),
    )

    log.info(
        "confidence_decomposition: ret=%.2f attr=%.2f temp=%.2f div=%.2f legal=%.2f → composite=%.2f (weakest=%s)",
        decomp.retrieval,
        decomp.attribution,
        decomp.temporal,
        decomp.diversity,
        decomp.legal_anchor,
        decomp.composite,
        decomp.weakest_dimension,
    )

    return decomp


def evaluate_abstention(
    confidence: ConfidenceDecomposition,
    query_intent=None,
    policy_attribution_results: dict | None = None,
) -> list[AbstentionDecision]:
    """Determine whether the system should abstain, hedge, or proceed.

    Returns a list of abstention decisions — one per flagged aspect.
    """
    decisions: list[AbstentionDecision] = []

    # Global abstention: composite too low
    if confidence.composite < 0.25:
        decisions.append(
            AbstentionDecision(
                level=AbstentionLevel.ABSTAIN,
                reason="Overall confidence is critically low across all dimensions.",
                aspect="global",
                evidence_signals=confidence.to_dict(),
            )
        )
        return decisions

    # Check each dimension against thresholds
    _ABSTAIN_THRESHOLD = 0.30
    _HEDGE_THRESHOLD = 0.45

    # "Clear recommend" override: if the evidence-quality dimensions
    # (retrieval, attribution, diversity) are all strong, don't let
    # structurally-weak dimensions (temporal, legal_anchor) force hedging.
    # Those dimensions reflect corpus properties, not analysis quality.
    _strong_evidence = (
        confidence.retrieval >= 0.65
        and confidence.attribution >= 0.60
        and confidence.diversity >= 0.55
    )
    # Dimensions exempt from hedge (not abstain) when evidence is strong
    _structural_dims = {"temporal", "legal_anchor"}

    for dim_name in (
        "retrieval",
        "attribution",
        "temporal",
        "diversity",
        "legal_anchor",
    ):
        dim_val = getattr(confidence, dim_name)

        if dim_val < _ABSTAIN_THRESHOLD:
            # Abstention still fires even for structural dims — truly absent
            # evidence should always trigger a warning
            decisions.append(
                AbstentionDecision(
                    level=AbstentionLevel.ABSTAIN,
                    reason=f"{dim_name} confidence ({dim_val:.2f}) is below abstention threshold.",
                    aspect=dim_name,
                    evidence_signals={dim_name: dim_val},
                )
            )
        elif dim_val < _HEDGE_THRESHOLD:
            # Skip hedge for structural dims when evidence is otherwise strong
            if _strong_evidence and dim_name in _structural_dims:
                log.info(
                    "abstention: skipping hedge for %s (%.2f) — strong evidence override (ret=%.2f, attr=%.2f, div=%.2f)",
                    dim_name,
                    dim_val,
                    confidence.retrieval,
                    confidence.attribution,
                    confidence.diversity,
                )
                continue
            decisions.append(
                AbstentionDecision(
                    level=AbstentionLevel.HEDGE,
                    reason=f"{dim_name} confidence ({dim_val:.2f}) is low — claims should be hedged.",
                    aspect=dim_name,
                    evidence_signals={dim_name: dim_val},
                )
            )

    # Attribution-sensitive queries need higher thresholds
    if query_intent:
        sensitivity = getattr(query_intent, "attribution_sensitivity", 0.0)
        if sensitivity >= 0.8 and confidence.attribution < 0.5:
            decisions.append(
                AbstentionDecision(
                    level=AbstentionLevel.HEDGE,
                    reason=f"Query requires high attribution confidence but attribution score is {confidence.attribution:.2f}.",
                    aspect="attribution_sensitivity",
                    evidence_signals={
                        "attribution": confidence.attribution,
                        "query_sensitivity": sensitivity,
                    },
                )
            )

    # Policy attribution gate checks
    if policy_attribution_results:
        from app.guardrails.policy_attribution_gate import PolicyAttributionLevel

        for country, result in policy_attribution_results.items():
            if result.level == PolicyAttributionLevel.NO_POLICY_BASIS:
                decisions.append(
                    AbstentionDecision(
                        level=AbstentionLevel.ABSTAIN,
                        reason=f"No policy-attributable evidence found for {country}.",
                        aspect=f"{country}_policy",
                        evidence_signals=result.signals,
                    )
                )
            elif result.level == PolicyAttributionLevel.STALE_PRIMARY_POLICY:
                decisions.append(
                    AbstentionDecision(
                        level=AbstentionLevel.HEDGE,
                        reason=f"Primary policy evidence for {country} is stale — current position may differ.",
                        aspect=f"{country}_temporal",
                        evidence_signals=result.signals,
                    )
                )

    # If no issues found, PROCEED
    if not decisions:
        decisions.append(
            AbstentionDecision(
                level=AbstentionLevel.PROCEED,
                reason="Sufficient evidence across all dimensions.",
                aspect="global",
                evidence_signals=confidence.to_dict(),
            )
        )

    return decisions


# ── Domain-specific abstention templates ──
# Pre-written caveats for common Arctic legal analysis gaps.

DOMAIN_ABSTENTION_TEMPLATES: dict[str, str] = {
    "treaty_ambiguity": (
        "Competing interpretations of the applicable treaty provisions exist. "
        "The evidence supports multiple plausible readings of {treaty_name}, "
        "and no authoritative judicial or arbitral ruling resolves the ambiguity. "
        "Legal counsel should consider both interpretations when advising."
    ),
    "evolving_practice": (
        "State practice regarding {practice_area} is actively evolving. "
        "Recent developments may have altered the legal landscape since the "
        "evidence was collected. Confirm current practice before relying on "
        "this analysis for operational planning."
    ),
    "no_binding_precedent": (
        "No binding judicial or arbitral precedent directly addresses {legal_issue}. "
        "The analysis relies on analogous rulings and scholarly commentary, which "
        "carry persuasive but not binding authority."
    ),
    "sparse_official_sources": (
        "Official policy documents from {country} on this topic are limited or "
        "unavailable in the evidence base. The analysis of {country}'s position "
        "draws on secondary sources and may not reflect the government's current "
        "stated policy."
    ),
    "conflicting_authority": (
        "Authoritative sources disagree on {issue}. {source_a} and {source_b} "
        "reach materially different conclusions. The analysis presents both "
        "positions but cannot resolve the conflict without additional authority."
    ),
}


def render_abstention_template(template_key: str, **kwargs) -> str | None:
    """Render a domain-specific abstention template with provided context.

    Args:
        template_key: One of the DOMAIN_ABSTENTION_TEMPLATES keys
        **kwargs: Template variables (e.g., treaty_name, country, legal_issue)

    Returns:
        Rendered template string, or None if template_key is unknown.
    """
    template = DOMAIN_ABSTENTION_TEMPLATES.get(template_key)
    if template is None:
        return None
    try:
        return template.format(**kwargs)
    except KeyError:
        # Return template with unfilled placeholders rather than failing
        return template
