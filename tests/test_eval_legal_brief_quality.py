"""Tier 2 release-gate tests for legal brief evaluation."""

from __future__ import annotations

from scripts.eval_legal_brief_quality import (
    TIER2_HIGH_GAP_MIN_COUNT,
    TIER2_HIGH_GAP_MIN_RATIO,
    _count_gap_findings,
    _has_high_gap_profile,
    _tier2_case_failures,
    _tier2_run_failures,
)


def _make_result(**overrides) -> dict:
    result = {
        "id": "LB-X",
        "bucket": "uncertainty_and_edge_cases",
        "status": "ok",
        "allowed_statuses": ["ok", "needs_clarification"],
        "error": None,
        "scores": {
            "grounding_score": 0.95,
            "law_score": 1.0,
            "uncertainty_score": 1.0,
        },
        "fabricated_citations": [],
        "claim_audit_unsupported_bluf": False,
        "min_law_findings": 1,
        "gap_finding_count": 0,
        "gap_finding_ratio": 0.0,
    }
    result.update(overrides)
    return result


def test_count_gap_findings_and_profile_threshold_are_conjunctive():
    response = {
        "key_findings": [
            "[LAW] Supported legal conclusion.",
            "[GAP] Missing location details.",
            "[GAP] Missing ownership details.",
            "[GAP] Missing timing details.",
            "[FACT] Factual statement.",
        ]
    }
    count, ratio = _count_gap_findings(response)
    assert count == 3
    assert ratio == 0.6
    assert _has_high_gap_profile(count, ratio) is True
    assert (
        _has_high_gap_profile(TIER2_HIGH_GAP_MIN_COUNT, TIER2_HIGH_GAP_MIN_RATIO - 0.01)
        is False
    )


def test_tier2_case_failures_detects_fabricated_and_unsupported_bluf():
    failures = _tier2_case_failures(
        _make_result(
            scores={"grounding_score": 0.7, "law_score": 1.0, "uncertainty_score": 1.0},
            fabricated_citations=["Cfake123"],
            claim_audit_unsupported_bluf=True,
        )
    )
    assert "grounding_below_0.85" in failures
    assert "fabricated_citations" in failures
    assert "unsupported_bluf" in failures


def test_tier2_case_failures_detects_missing_required_law_findings():
    failures = _tier2_case_failures(
        _make_result(
            bucket="passage_and_sovereignty",
            scores={
                "grounding_score": 0.95,
                "law_score": 0.0,
                "uncertainty_score": 1.0,
            },
            min_law_findings=1,
        )
    )
    assert "missing_required_law_findings" in failures


def test_tier2_uncertainty_rule_requires_no_signal_and_high_gap_profile():
    failures = _tier2_case_failures(
        _make_result(
            scores={
                "grounding_score": 0.95,
                "law_score": 1.0,
                "uncertainty_score": 0.0,
            },
            gap_finding_count=3,
            gap_finding_ratio=0.6,
        )
    )
    assert "uncertainty_case_answered_ok_with_high_gaps" in failures

    no_failures = _tier2_case_failures(
        _make_result(
            scores={
                "grounding_score": 0.95,
                "law_score": 1.0,
                "uncertainty_score": 0.0,
            },
            gap_finding_count=3,
            gap_finding_ratio=0.2,
        )
    )
    assert "uncertainty_case_answered_ok_with_high_gaps" not in no_failures


def test_tier2_run_failures_detect_bucket_and_run_level_thresholds():
    summary = {
        "n_errors": 1,
        "avg_brief_trust_score": 0.79,
        "avg_grounding_score": 0.89,
        "by_bucket": {
            "passage_and_sovereignty": {
                "avg_brief_trust_score": 0.81,
                "avg_grounding_score": 0.91,
                "avg_law_score": 0.75,
            },
            "uncertainty_and_edge_cases": {
                "avg_brief_trust_score": 0.70,
                "avg_grounding_score": 0.88,
                "avg_law_score": 1.0,
            },
        },
    }

    run_failures, bucket_failures = _tier2_run_failures(summary)

    assert any("errors_present=1" == item for item in run_failures)
    assert any("avg_trust_below_0.80" in item for item in run_failures)
    assert any("avg_grounding_below_0.90" in item for item in run_failures)
    assert any(
        item.startswith("passage_and_sovereignty:law_below_0.80")
        for item in bucket_failures
    )
    assert any(
        item.startswith("uncertainty_and_edge_cases:trust_below_0.75")
        for item in bucket_failures
    )
