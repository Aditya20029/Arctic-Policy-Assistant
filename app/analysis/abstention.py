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
            "retrieval": 0.25,
            "attribution": 0.25,
            "temporal": 0.15,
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

    def to_dict(self) -> dict:
        return {
            "retrieval": self.retrieval,
            "attribution": self.attribution,
            "temporal": self.temporal,
            "diversity": self.diversity,
            "legal_anchor": self.legal_anchor,
            "composite": self.composite,
            "weakest_dimension": self.weakest_dimension,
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

    # ── Retrieval confidence ──
    chunk_count = pack_diagnostics.get("total_chunks_after_rrf", 0) or len(pack_diagnostics.get("chunk_ids", []))
    pre_gate = pack_diagnostics.get("evidence_pre_gate", {})
    gate_score = pre_gate.get("score", 0.0) if pre_gate else 0.0

    if chunk_count >= 15 and gate_score >= 0.6:
        retrieval = 0.9
    elif chunk_count >= 8 and gate_score >= 0.4:
        retrieval = 0.7
    elif chunk_count >= 3:
        retrieval = 0.5
    elif chunk_count > 0:
        retrieval = 0.3
    else:
        retrieval = 0.1

    # ── Attribution confidence ──
    attribution = 0.5  # default
    if policy_attribution_results:
        from app.guardrails.policy_attribution_gate import PolicyAttributionLevel

        levels = [r.level for r in policy_attribution_results.values()]
        if any(lvl == PolicyAttributionLevel.DIRECT_POLICY_EVIDENCE for lvl in levels):
            attribution = 0.95
        elif any(lvl == PolicyAttributionLevel.MIXED_ATTRIBUTION for lvl in levels):
            attribution = 0.7
        elif any(lvl == PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE for lvl in levels):
            attribution = 0.4
        elif any(lvl == PolicyAttributionLevel.STALE_PRIMARY_POLICY for lvl in levels):
            attribution = 0.35
        elif all(lvl == PolicyAttributionLevel.NO_POLICY_BASIS for lvl in levels):
            attribution = 0.1

    # ── Temporal confidence ──
    recency_score = temporal_data.get("recency_score")
    if recency_score is not None:
        temporal = min(1.0, recency_score)
    else:
        temporal = 0.5  # no data → neutral

    staleness_warnings = temporal_data.get("staleness_warnings", [])
    if len(staleness_warnings) > 2:
        temporal = max(0.1, temporal - 0.2)

    # ── Diversity confidence ──
    source_count = len(pack_diagnostics.get("source_ids", []))
    tier_mix = pack_diagnostics.get("source_tier_breakdown", {})
    has_both_tiers = tier_mix.get("curated", 0) > 0 and tier_mix.get("web", 0) > 0

    if source_count >= 10 and has_both_tiers:
        diversity = 0.9
    elif source_count >= 5:
        diversity = 0.7
    elif source_count >= 3:
        diversity = 0.5
    else:
        diversity = max(0.2, source_count * 0.15)

    # ── Legal anchor confidence ──
    has_primary = evidence_quality.get("primary_authority_present", False)
    authority_mix = evidence_quality.get("authority_mix", {})
    tier1_count = authority_mix.get(1, 0) + authority_mix.get("1", 0)
    tier2_count = authority_mix.get(2, 0) + authority_mix.get("2", 0)

    if tier1_count >= 2:
        legal_anchor = 0.95
    elif tier1_count >= 1:
        legal_anchor = 0.8
    elif tier2_count >= 2:
        legal_anchor = 0.6
    elif tier2_count >= 1:
        legal_anchor = 0.4
    elif has_primary:
        legal_anchor = 0.5
    else:
        legal_anchor = 0.2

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
    _ABSTAIN_THRESHOLD = 0.15
    _HEDGE_THRESHOLD = 0.35

    for dim_name in ("retrieval", "attribution", "temporal", "diversity", "legal_anchor"):
        dim_val = getattr(confidence, dim_name)

        if dim_val < _ABSTAIN_THRESHOLD:
            decisions.append(
                AbstentionDecision(
                    level=AbstentionLevel.ABSTAIN,
                    reason=f"{dim_name} confidence ({dim_val:.2f}) is below abstention threshold.",
                    aspect=dim_name,
                    evidence_signals={dim_name: dim_val},
                )
            )
        elif dim_val < _HEDGE_THRESHOLD:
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
