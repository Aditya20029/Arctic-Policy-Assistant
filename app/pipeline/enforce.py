"""Post-composition deterministic enforcement checks.

These are pure validation/repair functions that run AFTER the report is
generated but BEFORE claim audit. They enforce quality rules like LAW tag
compliance, snippet provenance, authority tiers, and recommendation gating.

Extracted from scenario_pipeline.py to separate generation from enforcement.
"""

import logging
from dataclasses import dataclass, field

from app.evidence import EvidencePack

logger = logging.getLogger(__name__)


@dataclass
class SourceMetaMaps:
    """Pre-fetched source metadata maps used by enforcement checks."""
    authority_tiers: dict[str, int] = field(default_factory=dict)
    authority_sub_tiers: dict[str, str] = field(default_factory=dict)
    perspectives: dict[str, str] = field(default_factory=dict)
    countries: dict[str, str] = field(default_factory=dict)
    doc_types: dict[str, str] = field(default_factory=dict)


@dataclass
class EnforcementResult:
    """Results from all deterministic enforcement checks."""
    law_check: dict = field(default_factory=dict)
    snippet_check: dict = field(default_factory=dict)
    tier_check: dict = field(default_factory=dict)
    evidence_quality: dict = field(default_factory=dict)
    no_primary_policy: dict = field(default_factory=dict)
    rec_gate: dict = field(default_factory=dict)


def build_source_meta_maps(
    source_meta_by_id: dict[str, dict],
    pack: EvidencePack,
    evidence_bundle=None,
) -> SourceMetaMaps:
    """Build authority/perspective/country/doc_type maps from pre-fetched metadata."""
    maps = SourceMetaMaps()

    for sid, meta in source_meta_by_id.items():
        maps.authority_tiers[sid] = meta.get("authority_tier") or 3
        maps.perspectives[sid] = meta.get("source_perspective") or "unknown"
        maps.countries[sid] = meta.get("country") or ""
        maps.doc_types[sid] = meta.get("doc_type") or ""

    # Build authority sub-tier map from Source objects
    for s in pack.sources:
        if s.authority_sub_tier:
            maps.authority_sub_tiers[s.source_id] = s.authority_sub_tier
        else:
            sid_meta = source_meta_by_id.get(s.source_id, {})
            sid_doc_type = sid_meta.get("doc_type") or ""
            sid_perspective = sid_meta.get("source_perspective") or ""
            from app.config import TIER_1A_DOC_TYPES

            if sid_perspective == "official_primary":
                maps.authority_sub_tiers[s.source_id] = "1A" if sid_doc_type in TIER_1A_DOC_TYPES else "1B"
            elif sid_perspective in ("analytical_secondary", "academic_research"):
                maps.authority_sub_tiers[s.source_id] = "2"
            else:
                maps.authority_sub_tiers[s.source_id] = "3"

    # Backfill from evidence assertions (evidence-first path)
    if evidence_bundle is not None:
        for ea in evidence_bundle.assertions:
            ea_tier = ea.best_authority_sub_tier
            if not ea_tier or ea_tier == "3":
                continue
            for span in ea.evidence_spans:
                span_sid = span.get("source_id", "")
                if not span_sid:
                    continue
                existing = maps.authority_sub_tiers.get(span_sid, "3")
                tier_rank = {"1A": 0, "1B": 1, "2": 2, "3": 3}
                if tier_rank.get(ea_tier, 3) < tier_rank.get(existing, 3):
                    maps.authority_sub_tiers[span_sid] = ea_tier
                    maps.authority_tiers[span_sid] = min(
                        maps.authority_tiers.get(span_sid, 3),
                        1 if ea_tier in ("1A", "1B") else 2 if ea_tier == "2" else 3,
                    )

    return maps


def run_deterministic_enforcement(
    report: dict,
    pack: EvidencePack,
    meta_maps: SourceMetaMaps,
    policy_attribution_results: dict | None = None,
) -> EnforcementResult:
    """Run all deterministic post-composition enforcement checks.

    Mutates `report` in place (downgrades findings, adds caveats).
    Returns an EnforcementResult with check outcomes for diagnostics.
    """
    from app.llm.report_validator import (
        check_law_tag_compliance,
        verify_snippet_provenance,
        verify_law_authority_tier,
        compute_evidence_quality,
        apply_no_primary_authority_policy,
        gate_recommendation_evidence,
    )

    result = EnforcementResult()

    # D4: [LAW] tag compliance
    result.law_check = check_law_tag_compliance(report)
    if result.law_check["downgrades_applied"] > 0:
        logger.info(f"  ├ [LAW] compliance: {result.law_check['downgrades_applied']} finding(s) downgraded to [INFERENCE]")

    # D3: Snippet provenance verification
    result.snippet_check = verify_snippet_provenance(report, pack.chunks)
    if result.snippet_check["provenance_downgrades"] > 0:
        logger.info(
            f"  ├ Snippet provenance: {result.snippet_check['provenance_downgrades']} finding(s) downgraded"
        )

    # D1: Authority tier validation
    result.tier_check = verify_law_authority_tier(
        report, meta_maps.authority_tiers, meta_maps.authority_sub_tiers,
    )
    if result.tier_check["tier_downgrades"] > 0:
        logger.info(
            f"  ├ Authority tier: {result.tier_check['tier_downgrades']} finding(s) downgraded"
        )

    # D2: Evidence quality summary
    result.evidence_quality = compute_evidence_quality(
        pack.chunks,
        meta_maps.authority_tiers,
        sources=pack.sources,
        authority_sub_tiers=meta_maps.authority_sub_tiers,
    )

    # E2: No-primary-authority policy
    query_type = pack.diagnostics.get("query_type")
    result.no_primary_policy = apply_no_primary_authority_policy(
        report, result.evidence_quality, query_type,
    )
    if result.no_primary_policy["no_primary_authority_policy_applied"]:
        logger.info(
            f"  ├ No-primary-authority policy: "
            f"{result.no_primary_policy['no_primary_authority_law_downgrades']} [LAW] finding(s) disallowed"
        )

    # E3: Recommendation evidence gating
    result.rec_gate = gate_recommendation_evidence(
        report,
        result.evidence_quality,
        [c.__dict__ if hasattr(c, "__dict__") else c for c in pack.chunks[:30]],
        policy_attribution_results=policy_attribution_results,
    )
    if result.rec_gate["recommendations_gated"] > 0:
        logger.info(
            f"  ├ Recommendation gate: {result.rec_gate['recommendations_gated']} recommendation(s) flagged"
        )

    return result
