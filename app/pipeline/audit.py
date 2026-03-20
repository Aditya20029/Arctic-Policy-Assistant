"""Post-composition claim audit and grounding.

Extracted from scenario_pipeline.py. Handles:
- Evidence-first path: support-map validation, BLUF repair, authority discipline, deterministic grounding
- Classic path: LLM-based combined audit + grounding with BLUF rewrite fallback
"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field

from app.config import (
    OPENAI_API_KEY,
    SCENARIO_TIMEOUT_S,
    CLAIM_AUDIT_TIMEOUT_S,
)
from app.evidence import EvidencePack, ClaimGrounding
from app.evidence_gap import (
    EvidenceGap,
    GAP_SOURCE_BLUF_REWRITE,
    GAP_TYPE_BLUF_UNSUPPORTED,
)
from app.llm.claim_audit import (
    rewrite_bluf_supported_only,
    validate_assertion_references,
    build_groundings_from_structured_findings,
    audit_and_ground_claims,
)

logger = logging.getLogger(__name__)


@dataclass
class AuditResult:
    """Results from the claim audit / grounding phase."""

    claim_audit_result: dict | None = None
    claim_groundings: list = field(default_factory=list)
    bluf_structured_gaps: list = field(default_factory=list)
    sm_validation: dict = field(default_factory=dict)
    auth_discipline: dict = field(default_factory=dict)
    ef_validation: dict = field(default_factory=dict)
    ef_fallback: bool = False
    ef_fallback_stage: str | None = None
    original_bluf_sentence_count: int = 0


async def run_claim_audit(
    report: dict,
    pack: EvidencePack,
    evidence_bundle,
    t_start: float,
    ef_fallback: bool = False,
    ef_fallback_stage: str | None = None,
) -> AuditResult:
    """Run the claim audit + grounding phase (evidence-first or classic path).

    Mutates `report` in place (BLUF rewrites, caveat additions).
    Returns AuditResult with all grounding/validation outcomes.
    """
    from app.llm.report_validator import split_bluf_sentences

    result = AuditResult(ef_fallback=ef_fallback, ef_fallback_stage=ef_fallback_stage)

    # Capture original BLUF sentence count BEFORE any rewrite
    bluf_sents_orig = report.get("bluf_sentences")
    if isinstance(bluf_sents_orig, list) and bluf_sents_orig:
        result.original_bluf_sentence_count = len(bluf_sents_orig)
    else:
        original_bluf = (report.get("bluf", "") or "").strip()
        result.original_bluf_sentence_count = len(split_bluf_sentences(original_bluf))

    evidence_first_active = evidence_bundle is not None and report.get(
        "structured_findings"
    )
    elapsed_for_audit = time.time() - t_start

    if evidence_first_active:
        result = await _run_evidence_first_audit(
            report,
            pack,
            evidence_bundle,
            result,
        )
    elif elapsed_for_audit < (SCENARIO_TIMEOUT_S * 0.95):
        result = await _run_classic_audit(report, pack, result)

    return result


async def _run_evidence_first_audit(
    report: dict,
    pack: EvidencePack,
    evidence_bundle,
    result: AuditResult,
) -> AuditResult:
    """Evidence-first path: deterministic validation + grounding."""
    from app.llm.report_validator import validate_support_map, repair_bluf
    from app.llm.report_validator import validate_authorities_source_discipline
    from app.config import EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN

    # Assertion reference validation
    result.ef_validation = validate_assertion_references(report, evidence_bundle)
    if result.ef_validation["corrections"]:
        logger.info(
            f"  ├ Evidence-first validation: {len(result.ef_validation['corrections'])} corrections applied"
        )

    # Support map validation
    result.sm_validation = validate_support_map(report, evidence_bundle)
    if result.sm_validation["issues"]:
        logger.info(
            f"  ├ Support map: {len(result.sm_validation['issues'])} issue(s), "
            f"coverage={result.sm_validation['coverage_ratio']:.2f}"
        )

    # Soft-repair vs hard-fallback split
    bluf_issues = [i for i in result.sm_validation["issues"] if "BLUF sentence" in i]
    finding_issues = [
        i for i in result.sm_validation["issues"] if "BLUF sentence" not in i
    ]
    has_hard_failure = (
        result.sm_validation["coverage_ratio"] < EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN
        or len(finding_issues) > 0
    )
    has_bluf_only_issues = len(bluf_issues) > 0 and not has_hard_failure

    if has_bluf_only_issues:
        repair_result = repair_bluf(report, evidence_bundle)
        if repair_result["repaired"]:
            logger.info(
                f"  ├ BLUF repair: dropped {repair_result['dropped_sentences']} sentence(s), "
                f"final={repair_result['final_count']}"
            )
        # Re-validate after repair
        result.sm_validation = validate_support_map(report, evidence_bundle)
        bluf_issues_after = [
            i for i in result.sm_validation["issues"] if "BLUF sentence" in i
        ]
        if bluf_issues_after:
            logger.warning(
                f"  ├ BLUF repair insufficient ({len(bluf_issues_after)} issues remain) — fallback triggered"
            )
            result.ef_fallback = True
            result.ef_fallback_stage = "support_map_validation:bluf_repair_failed"
        else:
            logger.info("  ├ BLUF repair resolved all BLUF support issues")

    elif has_hard_failure:
        logger.warning(
            f"  ├ Support map hard failure (coverage={result.sm_validation['coverage_ratio']:.2f}, "
            f"finding_issues={len(finding_issues)}) — fallback triggered"
        )
        result.ef_fallback = True
        result.ef_fallback_stage = f"support_map_validation:coverage={result.sm_validation['coverage_ratio']:.2f}"

    # Authority source discipline
    result.auth_discipline = validate_authorities_source_discipline(
        report, evidence_bundle
    )
    if result.auth_discipline["violations"]:
        logger.info(
            f"  ├ Authority discipline: {len(result.auth_discipline['violations'])} violation(s), "
            f"caveat_added={result.auth_discipline['caveat_added']}"
        )

    # Deterministic grounding
    result.claim_groundings = build_groundings_from_structured_findings(
        report, evidence_bundle
    )
    logger.info(
        f"  ├ Evidence-first grounding: {len(result.claim_groundings)} groundings built deterministically"
    )

    return result


async def _run_classic_audit(
    report: dict,
    pack: EvidencePack,
    result: AuditResult,
) -> AuditResult:
    """Classic path: LLM-based combined audit + grounding."""
    from app.config import VERIFY_MODEL as claim_audit_model

    try:
        _combined = await asyncio.wait_for(
            audit_and_ground_claims(
                OPENAI_API_KEY, report, pack, model=claim_audit_model
            ),
            timeout=CLAIM_AUDIT_TIMEOUT_S,
        )
        # audit_and_ground_claims returns a single dict with audit fields + "groundings" list
        raw_groundings = _combined.pop("groundings", [])
        result.claim_audit_result = _combined
        # Convert grounding dicts to ClaimGrounding objects for downstream .support_type access
        groundings = []
        for g in raw_groundings:
            if isinstance(g, dict):
                try:
                    groundings.append(ClaimGrounding(**g))
                except TypeError:
                    # Unknown fields — create with defaults
                    groundings.append(
                        ClaimGrounding(
                            claim_id=g.get("claim_id", ""),
                            claim_text=g.get("claim_text", ""),
                            source_id=g.get("source_id", ""),
                            chunk_id=g.get("chunk_id", ""),
                            support_type=g.get("support_type", "UNRELATED"),
                        )
                    )
            else:
                groundings.append(g)
        result.claim_groundings = groundings
        if result.claim_audit_result and result.claim_audit_result.get(
            "any_unsupported_bluf"
        ):
            await _handle_bluf_rewrite(report, result)
        elif result.claim_audit_result:
            logger.info(
                f"  ├ Claim audit: {result.claim_audit_result.get('audit_summary', 'ok')}"
            )

        if result.claim_groundings:
            grounded = sum(
                1
                for g in result.claim_groundings
                if g.support_type in ("SUPPORTS", "PARTIALLY_SUPPORTS")
            )
            skipped = sum(
                1 for g in result.claim_groundings if g.support_type == "SKIPPED"
            )
            logger.info(
                f"  ├ Claim grounding: {len(result.claim_groundings)} claims, {grounded} grounded, {skipped} skipped"
            )
    except (asyncio.TimeoutError, OSError, ConnectionError, RuntimeError) as e:
        logger.info(f"  ├ Combined audit+grounding: skipped ({type(e).__name__}: {e})")
    except Exception as e:
        logger.error(
            f"  ├ Combined audit+grounding unexpected error (likely a bug): {type(e).__name__}: {e}",
            exc_info=True,
        )
        if os.environ.get("TESTING"):
            raise

    return result


async def _handle_bluf_rewrite(report: dict, result: AuditResult):
    """Handle BLUF rewrite when audit finds unsupported claims."""
    try:
        rewrite = await asyncio.wait_for(
            rewrite_bluf_supported_only(
                OPENAI_API_KEY, report, result.claim_audit_result
            ),
            timeout=6.0,
        )
        report["bluf_original"] = report.get("bluf", "")
        report["bluf"] = rewrite.get("bluf_rewritten", report["bluf_original"])
        gaps = rewrite.get("evidence_gaps", [])
        existing_caveats = report.get("legal_caveats", []) or []
        report["legal_caveats"] = existing_caveats + [
            f"[EVIDENCE GAP] {g}" for g in gaps
        ]
        for g in gaps:
            result.bluf_structured_gaps.append(
                EvidenceGap(
                    gap_statement=f"BLUF claim unsupported: {g[:120]}",
                    significance="A claim in the executive summary (BLUF) could not be verified against cited evidence and was removed during corrective rewrite.",
                    resolution_hint=f"Retrieve authoritative sources that directly support this BLUF claim: {g[:80]}",
                    source=GAP_SOURCE_BLUF_REWRITE,
                    gap_type=GAP_TYPE_BLUF_UNSUPPORTED,
                )
            )
        logger.info(f"  ├ Claim audit: corrected BLUF, {len(gaps)} evidence gaps added")
    except (
        asyncio.TimeoutError,
        OSError,
        ConnectionError,
        RuntimeError,
    ) as rewrite_err:
        bluf = report.get("bluf", "")
        if bluf and not bluf.startswith("[CAUTION]"):
            report["bluf"] = f"[CAUTION] {bluf}"
        logger.info(
            f"  ├ Claim audit: rewrite failed ({type(rewrite_err).__name__}), fell back to CAUTION"
        )
    except Exception as rewrite_err:
        logger.error(
            f"  ├ BLUF rewrite unexpected error: {type(rewrite_err).__name__}: {rewrite_err}",
            exc_info=True,
        )
        if os.environ.get("TESTING"):
            raise
        bluf = report.get("bluf", "")
        if bluf and not bluf.startswith("[CAUTION]"):
            report["bluf"] = f"[CAUTION] {bluf}"
