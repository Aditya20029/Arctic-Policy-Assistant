"""Tests for risk scoring heuristic branches."""

from app.analysis.risk_scoring import compute_risk


class TestScenarioTextNotBlendedIntoRiskText:
    """Regression test: scenario_text must NOT be blended into risk_text (line 869).

    Previously, scenario_text was appended to risk_text, which inflated risk scores
    via keyword matching on user-authored descriptions. This was removed.
    """

    def test_scenario_keywords_do_not_inflate_risk(self):
        """A scenario loaded with high-risk keywords but zero assessments should
        produce low risk scores because risk_text is derived from assessments only."""
        scenario_text = (
            "sovereignty annexation military escalation treaty violation "
            "sanctions blockade territorial dispute nuclear weapons "
            "occupation invasion armed conflict war declaration"
        )
        # No assessments = no risk_text content
        result = compute_risk(
            assessments=[],
            cross_country_impacts=[],
            scenario_text=scenario_text,
        )
        # With scenario_text excluded from risk_text, dimensions should be near-zero
        for dim in result.dimensions:
            assert dim.score < 0.25, (
                f"Dimension '{dim.name}' has score {dim.score} — scenario text is leaking into risk scoring"
            )

    def test_risk_comes_from_assessments_not_scenario(self):
        """Assessments with conflict keywords should drive risk; scenario text should not."""
        assessments = [
            {
                "verdict": "CONFLICT",
                "confidence": 0.9,
                "reasoning": "sovereignty dispute over territorial claims in Arctic waters",
                "country": "Russia",
                "citations": ["S001"],
                "objective_text": "Protect sovereignty over continental shelf",
            }
        ]
        result_with_scenario = compute_risk(
            assessments=assessments,
            cross_country_impacts=[],
            scenario_text="This is a benign scenario about Arctic cooperation and science",
        )
        result_without_scenario = compute_risk(
            assessments=assessments,
            cross_country_impacts=[],
            scenario_text="",
        )
        # Scores should be identical since scenario_text is not used
        for d1, d2 in zip(
            result_with_scenario.dimensions, result_without_scenario.dimensions
        ):
            assert d1.score == d2.score, (
                f"Dimension '{d1.name}' differs: {d1.score} vs {d2.score} — scenario_text is influencing risk"
            )


class TestDiplomaticFloorRemoved:
    """Test that the diplomatic dimension floor was removed (line 1059).

    When there are no conflicts and no diplomatic keywords in the risk text,
    the diplomatic score should be 0.0 (no floor).
    """

    def test_diplomatic_score_zero_with_no_conflicts_no_keywords(self):
        """With no assessments and bland scenario text, diplomatic score should be 0."""
        result = compute_risk(
            assessments=[],
            cross_country_impacts=[],
            scenario_text="A routine weather observation in the Arctic.",
        )
        dip = next((d for d in result.dimensions if d.name == "diplomatic"), None)
        assert dip is not None
        assert dip.score == 0.0, (
            f"Diplomatic score is {dip.score} — expected 0.0 with no conflicts and no diplomatic keywords"
        )

    def test_diplomatic_score_zero_with_only_satisfied(self):
        """Even with SATISFIED assessments (no CONFLICT), diplomatic should be 0 when
        there are no diplomatic keywords and no cross-country tensions."""
        assessments = [
            {
                "verdict": "SATISFIED",
                "confidence": 0.9,
                "reasoning": "Objective is fully met by scenario actions",
                "country": "Norway",
                "citations": ["S001"],
                "objective_text": "Promote Arctic scientific research",
            },
            {
                "verdict": "SATISFIED",
                "confidence": 0.85,
                "reasoning": "Objective is consistent with scenario",
                "country": "Canada",
                "citations": ["S002"],
                "objective_text": "Support environmental monitoring programs",
            },
        ]
        result = compute_risk(
            assessments=assessments,
            cross_country_impacts=[],
            scenario_text="",
        )
        dip = next((d for d in result.dimensions if d.name == "diplomatic"), None)
        assert dip is not None
        assert dip.score == 0.0, (
            f"Diplomatic score is {dip.score} — expected 0.0 with only SATISFIED verdicts"
        )
