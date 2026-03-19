"""Post-composition report validation and repair.

This module provides the clean import path for all deterministic enforcement
functions that validate/repair a generated report. The composer (report_composer.py)
should only generate; this module should only validate and repair.

Currently these functions still live in report_composer.py for backward
compatibility. New validation logic should be added HERE, not in the composer.

Validation functions (deterministic, no LLM):
- check_law_tag_compliance: Enforce [LAW] tag format (verbatim quote + citation)
- verify_snippet_provenance: Verify quoted snippets exist in cited chunks
- verify_law_authority_tier: Validate authority tier for [LAW] findings
- compute_evidence_quality: Compute evidence quality metrics
- apply_no_primary_authority_policy: Downgrade [LAW] findings without primary authority
- gate_recommendation_evidence: Gate recommendations on evidence strength
- validate_support_map: Validate evidence-first support map consistency
- repair_bluf: Repair BLUF sentences lacking evidence support
- validate_authorities_source_discipline: Enforce source discipline rules

Utility:
- split_bluf_sentences: Canonical BLUF sentence splitter (single source of truth)
- build_deterministic_summary: Build deterministic summary from assessments
"""

# Re-export validation functions from report_composer (migration in progress)
from app.llm.report_composer import (  # noqa: F401
    # Validation / enforcement
    check_law_tag_compliance,
    verify_snippet_provenance,
    verify_law_authority_tier,
    compute_evidence_quality,
    apply_no_primary_authority_policy,
    gate_recommendation_evidence,
    validate_support_map,
    repair_bluf,
    validate_authorities_source_discipline,
    # Utility
    split_bluf_sentences,
    build_deterministic_summary,
)

__all__ = [
    "check_law_tag_compliance",
    "verify_snippet_provenance",
    "verify_law_authority_tier",
    "compute_evidence_quality",
    "apply_no_primary_authority_policy",
    "gate_recommendation_evidence",
    "validate_support_map",
    "repair_bluf",
    "validate_authorities_source_discipline",
    "split_bluf_sentences",
    "build_deterministic_summary",
]
