from scripts.backfill_source_perspective import (
    _classify_mirror_override,
    _classify_source,
    _pass3_path,
)


def test_classify_source_prefers_secondary_title_over_policy_words():
    result, method = _classify_source(
        "Sweden's Arctic Strategy: An Overview | The Arctic Institute – Center for Circumpolar Security Studies",
        "file://High_Confidence_Gov_Docs/Sweden/sweden-arctic-strategy-overview.html",
        "official_policy_strategy",
        "Sweden",
    )

    assert method == "title"
    assert result is not None
    assert result["source_perspective"] == "analytical_secondary"


def test_classify_mirror_override_downgrades_law_firm_mirror_and_doc_type():
    result, method = _classify_mirror_override(
        "Norway has exclusive rights to Continental Shelf off Svalbard - Haavind EN",
        "file://High_Confidence_Gov_Docs/Norway/norway-has-exclusive-rights-to-continental-shelf-off-svalbard.html",
    )

    assert method == "mirror_override"
    assert result is not None
    assert result["source_perspective"] == "analytical_secondary"
    assert result["doc_type"] == "analysis_report"


def test_pass3_path_requires_explicit_official_hints():
    assert (
        _pass3_path(
            "A Sámi Community Wins Case against the Swedish State in the Supreme Court",
            "file://High_Confidence_Gov_Docs/Sweden/4031.html",
        )
        is None
    )

    result = _pass3_path(
        "The Norwegian Government's Arctic Policy - regjeringen.no",
        "file://High_Confidence_Gov_Docs/Norway/Norway_2026_The_Norwegian_Governments_Arctic_Policy_-_regjeringenno.html",
    )
    assert result is not None
    assert result["source_perspective"] == "official_primary"
