from app.guardrails.policy_attribution_gate import (
    PolicyAttributionLevel,
    PolicyAttributionResult,
    build_policy_attribution_summary,
)


def test_build_policy_attribution_summary_for_secondary_only_evidence():
    result = PolicyAttributionResult(
        country="China",
        level=PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE,
        primary_source_count=0,
        secondary_source_count=3,
        nation_authored_count=0,
        avg_attribution_confidence=0.42,
    )

    summary = build_policy_attribution_summary({"China": result})

    assert len(summary) == 1
    assert summary[0]["country"] == "China"
    assert summary[0]["attribution_label"] == "External analysis only"
    assert (
        summary[0]["strength_cap"]
        == "Do not present this as official policy; attribute it to external analysis."
    )
    assert (
        "External analysis characterizes China's position as"
        in summary[0]["required_wording"]
    )
    assert summary[0]["secondary_source_count"] == 3
    assert summary[0]["attribution_confidence"] == 0.42


def test_build_policy_attribution_summary_marks_stale_primary_as_historical():
    result = PolicyAttributionResult(
        country="Norway",
        level=PolicyAttributionLevel.STALE_PRIMARY_POLICY,
        primary_source_count=1,
        secondary_source_count=1,
        nation_authored_count=1,
        avg_attribution_confidence=0.66,
        has_stale_primary=True,
        has_current_primary=False,
    )

    summary = build_policy_attribution_summary({"Norway": result})

    assert summary[0]["attribution_label"] == "Historical official policy only"
    assert (
        summary[0]["strength_cap"]
        == "Use historical framing and state that the current position may differ."
    )
    assert (
        "Historical Norway policy documents indicate" in summary[0]["required_wording"]
    )
    assert "primary evidence is stale" in summary[0]["basis_note"]
