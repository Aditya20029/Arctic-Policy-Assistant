"""Post-composition report validation and repair — re-export shim.

All gate/validation functions now live in report_gates.py (single source of truth).
This module re-exports them for backward compatibility.
REPORT_SCHEMA and REPORT_PROMPT live in report_composer.py (composition constants).
"""

from app.llm.report_gates import (  # noqa: F401
    URL_RE,
    split_bluf_sentences,
    check_law_tag_compliance,
    _normalize_for_matching,
    verify_snippet_provenance,
    verify_law_authority_tier,
    _normalize_entity,
    _ENTITY_CANONICAL,
    compute_evidence_quality,
    apply_no_primary_authority_policy,
    _MILITARY_ESCALATION_KEYWORDS,
    gate_recommendation_evidence,
    validate_support_map,
    repair_bluf,
    validate_authorities_source_discipline,
    build_deterministic_summary,
)
from app.llm.report_composer import REPORT_SCHEMA, REPORT_PROMPT  # noqa: F401, E402

__all__ = [
    "URL_RE",
    "split_bluf_sentences",
    "check_law_tag_compliance",
    "verify_snippet_provenance",
    "verify_law_authority_tier",
    "compute_evidence_quality",
    "apply_no_primary_authority_policy",
    "gate_recommendation_evidence",
    "validate_support_map",
    "repair_bluf",
    "validate_authorities_source_discipline",
    "build_deterministic_summary",
]
