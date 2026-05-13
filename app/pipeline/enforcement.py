"""Post-composition enforcement gates.

Runs deterministic validation on the composed report: LAW-tag compliance,
snippet provenance, authority-tier checks, evidence quality, confidence
decomposition, abstention, recommendation gating, and evidence gap assembly.

All functions are called from the main orchestrator in ``scenario_pipeline.py``.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

from app.evidence import is_nation_authored
from app.evidence_gap import (
    EvidenceGap,
    dedup_gaps,
    GAP_SOURCE_SRC_PROVENANCE,
    GAP_TYPE_NO_OFFICIAL_PRIMARY,
)
from app.llm.report_gates import (
    check_law_tag_compliance,
    verify_snippet_provenance,
    verify_law_authority_tier,
    compute_evidence_quality,
    apply_no_primary_authority_policy,
    gate_recommendation_evidence,
    check_bluf_decisiveness,
    check_findings_quality,
)
from app.analysis.abstention import (
    compute_confidence_decomposition,
    evaluate_abstention,
    render_abstention_template,
)
from app.config import TIER_1A_DOC_TYPES

logger = logging.getLogger(__name__)


# ── Authority classification maps ──────────────────────────────────────


@dataclass
class AuthorityMaps:
    """Source-level authority classification used by enforcement gates
    and the legal-defensibility scorecard."""

    authority_tiers: dict[str, int] = field(default_factory=dict)
    authority_sub_tiers: dict[str, str] = field(default_factory=dict)
    perspectives: dict[str, str] = field(default_factory=dict)
    countries: dict[str, str] = field(default_factory=dict)
    doc_types: dict[str, str] = field(default_factory=dict)


def build_authority_maps(
    pack,
    source_meta_by_id: dict[str, dict],
    evidence_bundle=None,
) -> AuthorityMaps:
    """Build authority tier / sub-tier maps from source metadata.

    Combines curated DB metadata, Source-object sub-tiers, and (optionally)
    evidence-synthesis assertion sub-tiers (upgrade-only backfill).
    """
    maps = AuthorityMaps()

    # From curated DB metadata
    for sid, meta in source_meta_by_id.items():
        maps.authority_tiers[sid] = meta.get("authority_tier") or 3
        maps.perspectives[sid] = meta.get("source_perspective") or "unknown"
        maps.countries[sid] = meta.get("country") or ""
        maps.doc_types[sid] = meta.get("doc_type") or ""

    # From Source objects — populate sub-tiers
    for s in pack.sources:
        if s.authority_sub_tier:
            maps.authority_sub_tiers[s.source_id] = s.authority_sub_tier
        else:
            sid_meta = source_meta_by_id.get(s.source_id, {})
            sid_doc_type = sid_meta.get("doc_type") or ""
            sid_perspective = sid_meta.get("source_perspective") or ""
            if sid_perspective == "official_primary":
                maps.authority_sub_tiers[s.source_id] = (
                    "1A" if sid_doc_type in TIER_1A_DOC_TYPES else "1B"
                )
            elif sid_perspective in ("analytical_secondary", "academic_research"):
                maps.authority_sub_tiers[s.source_id] = "2"
            else:
                maps.authority_sub_tiers[s.source_id] = "3"

    # Backfill sub-tier from evidence assertions (upgrade-only)
    if evidence_bundle is not None:
        _tier_rank = {"1A": 0, "1B": 1, "2": 2, "3": 3}
        for ea in evidence_bundle.assertions:
            ea_tier = ea.best_authority_sub_tier
            if not ea_tier or ea_tier == "3":
                continue
            for span in ea.evidence_spans:
                span_sid = span.get("source_id", "")
                if not span_sid:
                    continue
                existing = maps.authority_sub_tiers.get(span_sid, "3")
                if _tier_rank.get(ea_tier, 3) < _tier_rank.get(existing, 3):
                    maps.authority_sub_tiers[span_sid] = ea_tier
                    maps.authority_tiers[span_sid] = min(
                        maps.authority_tiers.get(span_sid, 3),
                        1 if ea_tier in ("1A", "1B") else 2 if ea_tier == "2" else 3,
                    )

    return maps


# ── Enforcement result container ───────────────────────────────────────


@dataclass
class EnforcementResult:
    """Aggregated output from all post-composition enforcement gates."""

    law_check: dict = field(default_factory=dict)
    snippet_check: dict = field(default_factory=dict)
    tier_check: dict = field(default_factory=dict)
    evidence_quality: dict = field(default_factory=dict)
    confidence_decomp: Any = None
    abstention_decisions: list = field(default_factory=list)
    no_primary_policy: dict = field(default_factory=dict)
    rec_gate: dict = field(default_factory=dict)
    bluf_quality: dict = field(default_factory=dict)
    findings_quality: dict = field(default_factory=dict)
    law_findings_before: int = 0


# ── Main enforcement entry-point ───────────────────────────────────────


def run_enforcement_gates(
    report: dict,
    pack,
    authority_maps: AuthorityMaps,
    query_intent,
    policy_attribution_results: dict,
) -> EnforcementResult:
    """Run all post-composition enforcement gates.

    **Side effects**: modifies *report* in place (downgrades findings, adds
    legal caveats) and populates ``pack.diagnostics`` entries needed by
    the confidence decomposition.

    Returns an :class:`EnforcementResult` with diagnostics from each gate.
    """
    result = EnforcementResult()

    # Capture [LAW] findings count before enforcement
    result.law_findings_before = sum(
        1
        for f in (report.get("key_findings") or [])
        if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )

    # ── LAW tag compliance ──
    result.law_check = check_law_tag_compliance(report)
    if result.law_check["downgrades_applied"] > 0:
        logger.info(
            "  ├ [LAW] compliance: %d finding(s) downgraded to [INFERENCE]",
            result.law_check["downgrades_applied"],
        )

    # ── Snippet provenance ──
    result.snippet_check = verify_snippet_provenance(report, pack.chunks)
    if result.snippet_check["provenance_downgrades"] > 0:
        logger.info(
            "  ├ Snippet provenance: %d finding(s) downgraded — snippet not in cited chunk",
            result.snippet_check["provenance_downgrades"],
        )

    # ── Authority tier validation ──
    result.tier_check = verify_law_authority_tier(
        report,
        authority_maps.authority_tiers,
        authority_maps.authority_sub_tiers,
    )
    if result.tier_check["tier_downgrades"] > 0:
        logger.info(
            "  ├ Authority tier: %d finding(s) downgraded — no primary authority cited",
            result.tier_check["tier_downgrades"],
        )

    # ── Evidence quality ──
    result.evidence_quality = compute_evidence_quality(
        pack.chunks,
        authority_maps.authority_tiers,
        sources=pack.sources,
        authority_sub_tiers=authority_maps.authority_sub_tiers,
    )

    # ── Populate confidence-required diagnostics ──
    _populate_confidence_diagnostics(pack)

    # ── Confidence decomposition & abstention ──
    result.confidence_decomp = compute_confidence_decomposition(
        pack_diagnostics=pack.diagnostics,
        policy_attribution_results=policy_attribution_results,
        evidence_quality=result.evidence_quality,
        temporal_data={},
        query_intent=query_intent,
    )
    result.abstention_decisions = list(
        evaluate_abstention(
            result.confidence_decomp,
            query_intent=query_intent,
            policy_attribution_results=policy_attribution_results,
        )
    )

    _abstain = sum(1 for d in result.abstention_decisions if d.level.value == "ABSTAIN")
    _hedge = sum(1 for d in result.abstention_decisions if d.level.value == "HEDGE")
    if _abstain or _hedge:
        logger.info(
            "  ├ Abstention: %d ABSTAIN, %d HEDGE aspects (composite=%.2f, weakest=%s)",
            _abstain,
            _hedge,
            result.confidence_decomp.composite,
            result.confidence_decomp.weakest_dimension,
        )

    # ── Abstention template injection ──
    _inject_abstention_templates(report, result, query_intent)

    # ── No-primary-authority policy ──
    query_type = pack.diagnostics.get("query_type")
    result.no_primary_policy = apply_no_primary_authority_policy(
        report, result.evidence_quality, query_type
    )
    if result.no_primary_policy["no_primary_authority_policy_applied"]:
        logger.info(
            "  ├ No-primary-authority policy: %d [LAW] finding(s) disallowed — no tier≤2 sources for legal_provision query",
            result.no_primary_policy["no_primary_authority_law_downgrades"],
        )

    # ── Recommendation evidence gating ──
    result.rec_gate = gate_recommendation_evidence(
        report,
        result.evidence_quality,
        [c.__dict__ if hasattr(c, "__dict__") else c for c in pack.chunks[:30]],
        policy_attribution_results=policy_attribution_results,
    )
    if result.rec_gate["recommendations_gated"] > 0:
        logger.info(
            "  ├ Recommendation gate: %d recommendation(s) flagged for weak evidence",
            result.rec_gate["recommendations_gated"],
        )

    # ── BLUF decisiveness check ──
    result.bluf_quality = check_bluf_decisiveness(report)
    if not result.bluf_quality.get("decisive", True):
        logger.info(
            "  ├ BLUF quality: score=%d/10, issues=%s",
            result.bluf_quality.get("score", 0),
            result.bluf_quality.get("issues", []),
        )

    # ── Findings quality check ──
    result.findings_quality = check_findings_quality(report)
    _fq_score = result.findings_quality.get("score", 0)
    if _fq_score < 8.0:
        logger.info(
            "  ├ Findings quality: avg=%.1f/10, issues=%s",
            _fq_score,
            result.findings_quality.get("issues", []),
        )

    return result


# ── Private helpers ────────────────────────────────────────────────────


def _populate_confidence_diagnostics(pack) -> None:
    """Fill ``pack.diagnostics`` entries needed by confidence decomposition.

    Computes a normalized 0-1 gate quality score from the raw 3-signal
    evidence pre-gate data.
    """
    pack.diagnostics["total_chunks_after_rrf"] = len(pack.chunks)
    pack.diagnostics["chunk_ids"] = [c.chunk_id for c in pack.chunks]
    pack.diagnostics["source_ids"] = list({s.source_id for s in pack.sources})

    tier_counts: dict[str, int] = {}
    for s in pack.sources:
        tier_counts[s.tier] = tier_counts.get(s.tier, 0) + 1
    pack.diagnostics["source_tier_breakdown"] = tier_counts

    gate_sigs = pack.diagnostics.get("gate_signals", {})
    gate_qual = pack.diagnostics.get("gate_quality", {})
    gate_reason = pack.diagnostics.get("gate_reason", "ok")

    if gate_reason != "ok":
        norm_score = 0.15
    elif gate_qual.get("within_band"):
        norm_score = 0.85 if len(pack.chunks) >= 15 else 0.75
    else:
        healthy = 0
        total_signals = 3
        if not gate_sigs.get("score_weak", True):
            healthy += 1
        if not gate_sigs.get("diversity_weak", True):
            healthy += 1
        if gate_sigs.get("bm25_vec_jaccard", 0) >= 0.15:
            healthy += 1
        norm_score = 0.3 + (healthy / total_signals) * 0.4

    pack.diagnostics["evidence_pre_gate"] = {"score": round(norm_score, 3)}


def _inject_abstention_templates(
    report: dict,
    enforcement: "EnforcementResult",
    query_intent,
) -> None:
    """Inject domain-specific abstention caveats into ``report["legal_caveats"]``."""
    legal_caveats = report.get("legal_caveats") or []
    injected = 0

    # Sparse official sources
    for d in enforcement.abstention_decisions:
        if d.level.value in ("ABSTAIN", "HEDGE") and d.aspect == "source_authority":
            caveat = render_abstention_template(
                "sparse_official_sources", country="one or more parties"
            )
            if caveat and caveat not in legal_caveats:
                legal_caveats.append(caveat)
                injected += 1
                break

    # No binding precedent
    if not enforcement.evidence_quality.get("binding_authority_present", False):
        intent_val = getattr(query_intent, "intent", None)
        intent_str = intent_val.value if intent_val else ""
        if intent_str in ("LEGAL_INTERPRETATION",):
            caveat = render_abstention_template(
                "no_binding_precedent", legal_issue="this specific legal question"
            )
            if caveat and caveat not in legal_caveats:
                legal_caveats.append(caveat)
                injected += 1

    if injected:
        report["legal_caveats"] = legal_caveats
        logger.info("  ├ Abstention templates: %d domain caveat(s) injected", injected)


# ── Evidence gap assembly ──────────────────────────────────────────────


def assemble_evidence_gaps(
    enforcement: EnforcementResult,
    findings_correction: dict,
    bluf_structured_gaps: list,
    pack,
    relevant_assessments: list[dict],
    countries: list[str],
    authority_maps: AuthorityMaps,
) -> list[EvidenceGap]:
    """Merge evidence gaps from all enforcement gates, provenance checks,
    and automatic quality signals into a single de-duplicated list.
    """
    all_gaps: list[EvidenceGap] = []

    # Gather gaps from each enforcement gate
    all_gaps.extend(enforcement.law_check.get("structured_gaps", []))
    all_gaps.extend(enforcement.snippet_check.get("structured_gaps", []))
    all_gaps.extend(enforcement.tier_check.get("structured_gaps", []))
    all_gaps.extend(enforcement.no_primary_policy.get("structured_gaps", []))
    all_gaps.extend(enforcement.rec_gate.get("structured_gaps", []))
    all_gaps.extend(findings_correction.get("structured_gaps", []))
    all_gaps.extend(bluf_structured_gaps)
    all_gaps = dedup_gaps(all_gaps)

    # Per-country provenance gap — flag nations lacking nation-authored OP sources
    _add_provenance_gaps(
        all_gaps, pack, relevant_assessments, countries, authority_maps
    )
    all_gaps = dedup_gaps(all_gaps)

    # Always check for weak-support signal gaps regardless of other gaps
    _add_quality_signal_gaps(all_gaps, pack, enforcement)

    return all_gaps


def _add_provenance_gaps(
    gaps: list[EvidenceGap],
    pack,
    relevant_assessments: list[dict],
    countries: list[str],
    authority_maps: AuthorityMaps,
) -> None:
    """Append provenance gaps for discussed countries missing nation-authored OP sources."""
    discussed = set(countries or [])
    for a in relevant_assessments:
        ac = a.get("country")
        if ac:
            discussed.add(ac)

    for dc in discussed:
        has_nation_authored = any(
            is_nation_authored(
                authority_maps.perspectives.get(s.source_id, s.source_perspective),
                authority_maps.countries.get(s.source_id, ""),
                dc,
            )
            for s in pack.sources
        )
        if has_nation_authored:
            continue

        any_op = any(
            authority_maps.perspectives.get(s.source_id, s.source_perspective)
            == "official_primary"
            for s in pack.sources
        )
        if any_op:
            gap_msg = (
                f"Official primary (OP) sources are present but none are authored by {dc}. "
                f"Policy-position claims about {dc} rely on third-party analysis/reporting."
            )
        else:
            gap_msg = (
                f"No official primary (OP) sources found for {dc}. "
                f"All policy-position claims rest on analytical/news sources."
            )
        gaps.append(
            EvidenceGap(
                gap_statement=gap_msg,
                significance=(
                    f"Claims about {dc}'s policy positions cannot be verified "
                    f"against that nation's own official documents."
                ),
                resolution_hint=(
                    f"Retrieve official government documents from {dc} "
                    f"(e.g., national strategy, policy statements, government websites)."
                ),
                source=GAP_SOURCE_SRC_PROVENANCE,
                gap_type=GAP_TYPE_NO_OFFICIAL_PRIMARY,
            )
        )


def _add_quality_signal_gaps(
    gaps: list[EvidenceGap],
    pack,
    enforcement: EnforcementResult,
) -> None:
    """Append mandatory evidence gaps when weak-support quality signals exist."""
    low_source_count = len(pack.sources) < 8
    low_chunk_count = len(pack.chunks) < 10
    has_hedge = any(d.level.value == "HEDGE" for d in enforcement.abstention_decisions)
    has_abstain = any(
        d.level.value == "ABSTAIN" for d in enforcement.abstention_decisions
    )
    mixed_trust = enforcement.confidence_decomp.composite < 0.65

    if low_source_count:
        gaps.append(
            EvidenceGap(
                gap_statement=f"Only {len(pack.sources)} unique sources were retrieved for this analysis.",
                significance="A narrow source base increases the risk of unrepresentative conclusions.",
                resolution_hint="Broaden the search to include additional government, academic, and news sources.",
                source="auto_quality_check",
                gap_type="low_source_diversity",
            )
        )
    if low_chunk_count:
        gaps.append(
            EvidenceGap(
                gap_statement=f"Only {len(pack.chunks)} evidence chunks were available for synthesis.",
                significance="Limited evidence volume may result in incomplete policy coverage.",
                resolution_hint="Retrieve additional documents relevant to the scenario's key actions and countries.",
                source="auto_quality_check",
                gap_type="low_evidence_volume",
            )
        )
    if has_hedge or has_abstain:
        weak_dims = [
            d.aspect
            for d in enforcement.abstention_decisions
            if d.level.value in ("HEDGE", "ABSTAIN")
        ]
        gaps.append(
            EvidenceGap(
                gap_statement=f"Confidence is below threshold on: {', '.join(weak_dims)}.",
                significance="Findings in these areas should be treated as preliminary rather than definitive.",
                resolution_hint="Supplement with targeted retrieval for the weak dimensions.",
                source="auto_quality_check",
                gap_type="low_confidence_dimension",
            )
        )
    if mixed_trust and not has_hedge and not has_abstain:
        gaps.append(
            EvidenceGap(
                gap_statement=f"Composite confidence is moderate ({enforcement.confidence_decomp.composite:.2f}).",
                significance="The analysis draws on a mix of strong and weak signals.",
                resolution_hint="Review cited sources for authoritative corroboration of key claims.",
                source="auto_quality_check",
                gap_type="moderate_confidence",
            )
        )
