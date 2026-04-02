"""Failure mode classification for scenario analysis responses.

Categorizes WHY an answer failed or degraded, enabling failure rate
tracking and systematic quality improvement. Assigns one or more
failure tags to each response based on diagnostic signals.
"""

import logging

log = logging.getLogger(__name__)


# Failure mode definitions — each has a tag, detection logic, and severity
FAILURE_MODES = {
    "retrieval_empty": {
        "severity": "critical",
        "description": "No evidence chunks retrieved",
    },
    "retrieval_thin": {
        "severity": "high",
        "description": "Fewer than 6 evidence chunks retrieved",
    },
    "corpus_gap": {
        "severity": "high",
        "description": "One or more countries has thin curated coverage (<10 sources)",
    },
    "eval_timeout": {
        "severity": "high",
        "description": "One or more evaluation batches timed out",
    },
    "all_insufficient": {
        "severity": "high",
        "description": "All assessments are INSUFFICIENT_EVIDENCE",
    },
    "low_confidence_all": {
        "severity": "medium",
        "description": "All verdicts below confidence threshold",
    },
    "conflicting_evidence": {
        "severity": "medium",
        "description": "Evidence sources contradict each other",
    },
    "composition_fallback": {
        "severity": "medium",
        "description": "Evidence-first composition failed, fell back to classic",
    },
    "grounding_failed": {
        "severity": "medium",
        "description": "Grounding lint found ungrounded claims",
    },
    "single_source": {
        "severity": "low",
        "description": "All evidence from a single source",
    },
    "stale_evidence": {
        "severity": "low",
        "description": "More than half of evidence sources are stale (>3 years old)",
    },
}


def classify_failure_modes(response: dict) -> list[dict]:
    """Classify failure modes present in a scenario analysis response.

    Args:
        response: the full scenario pipeline response dict.

    Returns:
        List of failure mode dicts: [{"mode": str, "severity": str, "detail": str}]
    """
    modes: list[dict] = []
    diag = response.get("diagnostics", {})
    assessments = response.get("assessments", [])

    # retrieval_empty
    if diag.get("evidence_chunks", 0) == 0:
        modes.append(
            {
                "mode": "retrieval_empty",
                "severity": "critical",
                "detail": "Zero evidence chunks retrieved",
            }
        )
        return modes  # No point checking further

    # retrieval_thin
    if diag.get("evidence_chunks", 0) < 6:
        modes.append(
            {
                "mode": "retrieval_thin",
                "severity": "high",
                "detail": f"Only {diag.get('evidence_chunks', 0)} chunks retrieved",
            }
        )

    # corpus_gap
    coverage = diag.get("scenario_coverage", {})
    thin = coverage.get("thin_countries", [])
    if thin:
        modes.append(
            {
                "mode": "corpus_gap",
                "severity": "high",
                "detail": f"Thin coverage for: {', '.join(thin)}",
            }
        )

    # eval_timeout
    timeout_count = sum(
        1
        for a in assessments
        if a.get("_timeout") or "timed out" in (a.get("reasoning") or "").lower()
    )
    if timeout_count > 0:
        modes.append(
            {
                "mode": "eval_timeout",
                "severity": "high",
                "detail": f"{timeout_count} assessment(s) timed out",
            }
        )

    # all_insufficient
    real_assessments = [
        a
        for a in assessments
        if not a.get("_timeout") and not a.get("_floor_placeholder")
    ]
    if real_assessments and all(
        a.get("verdict") == "INSUFFICIENT_EVIDENCE" for a in real_assessments
    ):
        modes.append(
            {
                "mode": "all_insufficient",
                "severity": "high",
                "detail": f"All {len(real_assessments)} real assessments are INSUFFICIENT_EVIDENCE",
            }
        )

    # low_confidence_all
    confident = [
        a
        for a in real_assessments
        if a.get("verdict") in ("CONFLICT", "SATISFIED", "CONSISTENT_WITH")
        and a.get("confidence", 0) >= 0.5
    ]
    verdicted = [
        a
        for a in real_assessments
        if a.get("verdict") in ("CONFLICT", "SATISFIED", "CONSISTENT_WITH")
    ]
    if verdicted and not confident:
        modes.append(
            {
                "mode": "low_confidence_all",
                "severity": "medium",
                "detail": f"All {len(verdicted)} verdicts below 0.5 confidence",
            }
        )

    # conflicting_evidence
    conflict_sniff = diag.get("conflict_sniff", {})
    if conflict_sniff.get("conflict_detected"):
        modes.append(
            {
                "mode": "conflicting_evidence",
                "severity": "medium",
                "detail": f"{len(conflict_sniff.get('conflicts', []))} evidence contradictions",
            }
        )

    # composition_fallback
    if diag.get("evidence_first_fallback"):
        modes.append(
            {
                "mode": "composition_fallback",
                "severity": "medium",
                "detail": f"EF fallback at stage: {diag.get('evidence_first_fallback_stage', '?')}",
            }
        )

    # grounding_failed
    grounding = diag.get("grounding_lint", {})
    if grounding and not grounding.get("passed", True):
        modes.append(
            {
                "mode": "grounding_failed",
                "severity": "medium",
                "detail": f"{len(grounding.get('issues', []))} grounding issues",
            }
        )

    # single_source
    unique_sources = set()
    for a in assessments:
        for cid in a.get("citations", []):
            unique_sources.add(cid.split(":")[0] if ":" in cid else cid)
    if len(unique_sources) == 1 and verdicted:
        modes.append(
            {
                "mode": "single_source",
                "severity": "low",
                "detail": f"All evidence from source {next(iter(unique_sources))}",
            }
        )

    # stale_evidence
    stale_count = diag.get("staleness_warnings_count", 0)
    total_sources = diag.get("evidence_chunks", 1)
    if stale_count > total_sources * 0.5 and stale_count > 3:
        modes.append(
            {
                "mode": "stale_evidence",
                "severity": "low",
                "detail": f"{stale_count} stale sources out of {total_sources}",
            }
        )

    return modes
