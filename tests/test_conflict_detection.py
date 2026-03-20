"""Tests for conflict detection heuristic branches."""

from app.analysis.conflict_detection import detect_cross_country_conflicts


class TestIntraCountryConflict:
    """Test that detect_cross_country_conflicts correctly handles
    within-country assessments — the function only produces cross-country
    conflicts, never intra-country tensions.
    """

    def _make_assessment(
        self, country, verdict, agency="", confidence=0.8, objective_text="obj"
    ):
        return {
            "country": country,
            "verdict": verdict,
            "agency": agency,
            "confidence": confidence,
            "objective_text": objective_text,
            "citations": ["S001"],
        }

    def test_cross_country_conflict_detected(self):
        """When one country has CONFLICT and another has SATISFIED, a cross-country tension is created."""
        assessments = [
            self._make_assessment(
                "Russia", "CONFLICT", agency="Ministry of Environment"
            ),
            self._make_assessment("Norway", "SATISFIED", agency="MFA"),
        ]
        conflicts = detect_cross_country_conflicts(assessments)
        strategic = [c for c in conflicts if c.tension_type == "strategic_tension"]
        assert len(strategic) >= 1
        countries_involved = {strategic[0].country_a, strategic[0].country_b}
        assert countries_involved == {"Russia", "Norway"}

    def test_no_intra_conflict_when_same_agency_both_sides(self):
        """When the same agency has both CONFLICT and SATISFIED, no intra-country tension
        should be created because there are no *opposing* agencies."""
        assessments = [
            self._make_assessment("Russia", "CONFLICT", agency="MFA"),
            self._make_assessment("Russia", "SATISFIED", agency="MFA"),
            self._make_assessment("Norway", "SATISFIED", agency="MFA"),
        ]
        conflicts = detect_cross_country_conflicts(assessments)
        intra = [c for c in conflicts if c.country_a == c.country_b]
        assert len(intra) == 0

    def test_no_intra_conflict_when_only_conflicts_no_satisfied(self):
        """When a country only has CONFLICT verdicts and no SATISFIED, skip."""
        assessments = [
            self._make_assessment("Russia", "CONFLICT", agency="MoD"),
            self._make_assessment("Russia", "CONFLICT", agency="MFA"),
            self._make_assessment("Norway", "SATISFIED", agency="MFA"),
        ]
        conflicts = detect_cross_country_conflicts(assessments)
        intra = [c for c in conflicts if c.country_a == c.country_b]
        assert len(intra) == 0

    def test_no_intra_conflict_when_no_agency_set(self):
        """When assessments have no agency field, no intra-country tension is created."""
        assessments = [
            self._make_assessment("Russia", "CONFLICT", agency=""),
            self._make_assessment("Russia", "SATISFIED", agency=""),
            self._make_assessment("Norway", "SATISFIED", agency="MFA"),
        ]
        conflicts = detect_cross_country_conflicts(assessments)
        intra = [c for c in conflicts if c.country_a == c.country_b]
        assert len(intra) == 0

    def test_single_country_returns_empty(self):
        """Function returns empty when fewer than 2 countries present."""
        assessments = [
            self._make_assessment("Russia", "CONFLICT"),
            self._make_assessment("Russia", "SATISFIED"),
        ]
        conflicts = detect_cross_country_conflicts(assessments)
        assert conflicts == []
