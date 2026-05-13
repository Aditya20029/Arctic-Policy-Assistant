"""
Tests for evidence-aware conflict detection.

Validates:
- Per-country evidence profiling (CountryEvidenceProfile, sufficiency_state)
- Evidence balance classification (symmetric / asymmetric / weak)
- Conflict confidence scoring (Confirmed / Tentative / Insufficient)
- Severity downgrade when evidence is insufficient
- Backward compatibility with no source_tiers
"""

from app.analysis.conflict_detection import (
    CrossCountryConflict,
    CountryEvidenceProfile,
    compute_country_evidence_profile,
    detect_cross_country_conflicts,
    detect_policy_gaps,
    _assess_evidence_balance,
    _compute_conflict_confidence,
    _enrich_conflict,
)


# ── Fixtures ──


def _make_assessment(
    country: str,
    verdict: str,
    confidence: float = 0.75,
    citations: list[str] | None = None,
    evidence_quote: str = "Some evidence text here.",
    objective_text: str = "Test objective",
    reasoning: str = "Test reasoning",
    objective_id: str = "",
    agency: str = "TestAgency",
) -> dict:
    return {
        "country": country,
        "verdict": verdict,
        "confidence": confidence,
        "citations": citations or [],
        "evidence_quote": evidence_quote,
        "objective_text": objective_text,
        "reasoning": reasoning,
        "objective_id": objective_id or f"{country}-{verdict}-{id(citations)}",
        "agency": agency,
    }


TIER_MAP = {
    "S001": 1,  # Treaty text (tier 1)
    "S002": 1,  # Statute (tier 1)
    "S003": 2,  # Official policy (tier 2)
    "S004": 3,  # Analytical (tier 3)
    "S005": 3,  # News (tier 3)
    "W001": 3,  # Web source (tier 3)
}


# ── CountryEvidenceProfile ──


class TestCountryEvidenceProfile:
    def test_empty_assessments_returns_decline(self):
        profile = compute_country_evidence_profile("Russia", [], TIER_MAP)
        assert profile.sufficiency_state == "DECLINE"
        assert profile.assessment_count == 0
        assert profile.avg_confidence == 0.0

    def test_strong_evidence_returns_full(self):
        assessments = [
            _make_assessment("Russia", "CONFLICT", 0.85, ["S001", "S003"]),
            _make_assessment("Russia", "SATISFIED", 0.78, ["S002"]),
        ]
        profile = compute_country_evidence_profile("Russia", assessments, TIER_MAP)
        assert profile.sufficiency_state == "FULL"
        assert profile.primary_authority_present is True
        assert profile.tier1_citations >= 2
        assert profile.assessment_count == 2
        assert profile.evidence_quote_coverage == 1.0

    def test_weak_evidence_returns_qualified(self):
        assessments = [
            _make_assessment("Denmark", "CONFLICT", 0.50, ["S004"]),
        ]
        profile = compute_country_evidence_profile("Denmark", assessments, TIER_MAP)
        assert profile.sufficiency_state == "QUALIFIED"
        assert profile.primary_authority_present is False

    def test_very_low_confidence_returns_decline(self):
        assessments = [
            _make_assessment("Sweden", "CONFLICT", 0.20, []),
            _make_assessment("Sweden", "SATISFIED", 0.15, [], evidence_quote=""),
        ]
        profile = compute_country_evidence_profile("Sweden", assessments, TIER_MAP)
        assert profile.sufficiency_state == "DECLINE"

    def test_insufficient_evidence_not_counted_in_assessment_count(self):
        assessments = [
            _make_assessment("Norway", "INSUFFICIENT_EVIDENCE", 0.30, []),
            _make_assessment("Norway", "CONFLICT", 0.70, ["S003"]),
        ]
        profile = compute_country_evidence_profile("Norway", assessments, TIER_MAP)
        assert profile.assessment_count == 1  # Only CONFLICT counted
        assert profile.insufficient_count == 1

    def test_unique_sources_counted_correctly(self):
        assessments = [
            _make_assessment("Canada", "CONFLICT", 0.80, ["S001", "S003"]),
            _make_assessment("Canada", "SATISFIED", 0.75, ["S001", "S004"]),
        ]
        profile = compute_country_evidence_profile("Canada", assessments, TIER_MAP)
        assert profile.unique_sources == 3  # S001, S003, S004

    def test_to_dict_includes_all_fields(self):
        profile = CountryEvidenceProfile(
            country="USA", assessment_count=5, avg_confidence=0.82
        )
        d = profile.to_dict()
        assert d["country"] == "USA"
        assert d["sufficiency_state"] in ("FULL", "QUALIFIED", "DECLINE")
        assert "tier1_citations" in d
        assert "evidence_quote_coverage" in d

    def test_no_source_tiers_defaults_to_tier3(self):
        assessments = [
            _make_assessment("Finland", "CONFLICT", 0.65, ["X001", "X002"]),
        ]
        profile = compute_country_evidence_profile("Finland", assessments, None)
        assert profile.tier3_citations == 2
        assert profile.primary_authority_present is False


# ── Evidence Balance ──


class TestEvidenceBalance:
    def test_both_full_symmetric(self):
        a = CountryEvidenceProfile(
            country="Russia",
            assessment_count=3,
            avg_confidence=0.80,
            tier1_citations=2,
            primary_authority_present=True,
            evidence_quote_coverage=0.8,
        )
        b = CountryEvidenceProfile(
            country="USA",
            assessment_count=3,
            avg_confidence=0.78,
            tier1_citations=1,
            tier2_citations=1,
            primary_authority_present=True,
            evidence_quote_coverage=0.7,
        )
        assert _assess_evidence_balance(a, b) == "symmetric"

    def test_both_decline_weak(self):
        a = CountryEvidenceProfile(country="A", assessment_count=0)
        b = CountryEvidenceProfile(country="B", assessment_count=0)
        assert _assess_evidence_balance(a, b) == "weak"

    def test_one_decline_asymmetric(self):
        a = CountryEvidenceProfile(
            country="Russia",
            assessment_count=3,
            avg_confidence=0.80,
            tier1_citations=2,
            primary_authority_present=True,
            evidence_quote_coverage=0.8,
        )
        b = CountryEvidenceProfile(country="Denmark", assessment_count=0)
        assert _assess_evidence_balance(a, b) == "asymmetric"

    def test_large_confidence_gap_asymmetric(self):
        """Even if both FULL, a large confidence gap → asymmetric."""
        a = CountryEvidenceProfile(
            country="A",
            assessment_count=3,
            avg_confidence=0.90,
            tier1_citations=2,
            primary_authority_present=True,
            evidence_quote_coverage=0.9,
        )
        b = CountryEvidenceProfile(
            country="B",
            assessment_count=2,
            avg_confidence=0.58,
            tier2_citations=1,
            primary_authority_present=True,
            evidence_quote_coverage=0.6,
        )
        assert _assess_evidence_balance(a, b) == "asymmetric"

    def test_both_qualified_symmetric(self):
        a = CountryEvidenceProfile(
            country="A",
            assessment_count=1,
            avg_confidence=0.55,
            tier3_citations=2,
            evidence_quote_coverage=0.3,
        )
        b = CountryEvidenceProfile(
            country="B",
            assessment_count=1,
            avg_confidence=0.52,
            tier3_citations=1,
            evidence_quote_coverage=0.4,
        )
        assert _assess_evidence_balance(a, b) == "symmetric"


# ── Conflict Confidence Scoring ──


class TestConflictConfidence:
    def test_both_strong_confirmed(self):
        a = CountryEvidenceProfile(
            country="Russia",
            assessment_count=4,
            avg_confidence=0.85,
            tier1_citations=3,
            tier2_citations=1,
            primary_authority_present=True,
            evidence_quote_coverage=0.9,
            unique_sources=4,
        )
        b = CountryEvidenceProfile(
            country="USA",
            assessment_count=3,
            avg_confidence=0.80,
            tier1_citations=2,
            tier2_citations=1,
            primary_authority_present=True,
            evidence_quote_coverage=0.8,
            unique_sources=3,
        )
        score, label, explanation = _compute_conflict_confidence(
            a, b, "symmetric", "strategic_tension"
        )
        assert label == "Confirmed"
        assert score >= 0.75
        assert (
            "well-supported" in explanation.lower()
            or "both cite" in explanation.lower()
        )

    def test_asymmetric_tentative(self):
        a = CountryEvidenceProfile(
            country="Russia",
            assessment_count=3,
            avg_confidence=0.82,
            tier1_citations=2,
            primary_authority_present=True,
            evidence_quote_coverage=0.8,
            unique_sources=3,
        )
        b = CountryEvidenceProfile(
            country="Denmark",
            assessment_count=1,
            avg_confidence=0.50,
            tier3_citations=1,
            primary_authority_present=False,
            evidence_quote_coverage=0.5,
            unique_sources=1,
        )
        score, label, explanation = _compute_conflict_confidence(
            a, b, "asymmetric", "strategic_tension"
        )
        assert label == "Tentative"
        assert 0.45 <= score <= 0.70
        assert "imbalanced" in explanation.lower() or "weaker" in explanation.lower()

    def test_both_weak_insufficient(self):
        a = CountryEvidenceProfile(country="A", assessment_count=0, avg_confidence=0.0)
        b = CountryEvidenceProfile(country="B", assessment_count=0, avg_confidence=0.0)
        score, label, explanation = _compute_conflict_confidence(
            a, b, "weak", "strategic_tension"
        )
        assert label == "Insufficient"
        assert score <= 0.40
        assert "hypothesis" in explanation.lower()

    def test_one_decline_insufficient(self):
        a = CountryEvidenceProfile(
            country="USA",
            assessment_count=3,
            avg_confidence=0.85,
            tier1_citations=2,
            primary_authority_present=True,
            unique_sources=3,
            evidence_quote_coverage=0.9,
        )
        b = CountryEvidenceProfile(country="China", assessment_count=0)
        score, label, explanation = _compute_conflict_confidence(
            a, b, "asymmetric", "strategic_tension"
        )
        assert label == "Insufficient"
        assert (
            "weak/missing" in explanation.lower() or "tentative" in explanation.lower()
        )

    def test_shared_friction_capped_at_075(self):
        """Shared friction inherently less direct → cap at 0.75."""
        a = CountryEvidenceProfile(
            country="A",
            assessment_count=4,
            avg_confidence=0.90,
            tier1_citations=3,
            primary_authority_present=True,
            evidence_quote_coverage=0.95,
            unique_sources=5,
        )
        b = CountryEvidenceProfile(
            country="B",
            assessment_count=3,
            avg_confidence=0.88,
            tier1_citations=2,
            primary_authority_present=True,
            evidence_quote_coverage=0.9,
            unique_sources=4,
        )
        score, label, _ = _compute_conflict_confidence(
            a, b, "symmetric", "shared_friction"
        )
        assert score <= 0.76  # Slight tolerance

    def test_confidence_score_bounded(self):
        """Score must always be between 0 and 1."""
        for avg in [0.0, 0.3, 0.5, 0.8, 1.0]:
            a = CountryEvidenceProfile(
                country="A",
                assessment_count=2,
                avg_confidence=avg,
                tier1_citations=1 if avg > 0.5 else 0,
                primary_authority_present=avg > 0.5,
                evidence_quote_coverage=avg,
            )
            b = CountryEvidenceProfile(
                country="B",
                assessment_count=2,
                avg_confidence=avg * 0.9,
                primary_authority_present=avg > 0.6,
                evidence_quote_coverage=avg * 0.8,
            )
            balance = _assess_evidence_balance(a, b)
            score, _, _ = _compute_conflict_confidence(
                a, b, balance, "strategic_tension"
            )
            assert 0.0 <= score <= 1.0, f"Score {score} out of bounds for avg={avg}"


# ── Severity Downgrade ──


class TestSeverityDowngrade:
    def test_high_severity_downgraded_when_insufficient(self):
        """A 'high' severity conflict should be capped at 'medium' when evidence is insufficient."""
        conflict = CrossCountryConflict(
            country_a="Russia",
            country_b="Denmark",
            tension_type="strategic_tension",
            description="Test",
            severity="high",
            citations=["S001"],
        )
        by_country = {
            "Russia": [_make_assessment("Russia", "CONFLICT", 0.80, ["S001"])],
            "Denmark": [],  # No assessments at all
        }
        enriched = _enrich_conflict(conflict, by_country, TIER_MAP)
        assert enriched.severity == "medium"  # Downgraded from high
        assert enriched.conflict_confidence_label in ("Insufficient", "Tentative")

    def test_high_severity_preserved_when_confirmed(self):
        by_country = {
            "Russia": [
                _make_assessment("Russia", "CONFLICT", 0.85, ["S001", "S002"]),
                _make_assessment("Russia", "CONFLICT", 0.80, ["S003"]),
            ],
            "USA": [
                _make_assessment("USA", "SATISFIED", 0.82, ["S001", "S003"]),
                _make_assessment("USA", "SATISFIED", 0.78, ["S002"]),
            ],
        }
        conflict = CrossCountryConflict(
            country_a="Russia",
            country_b="USA",
            tension_type="strategic_tension",
            description="Test",
            severity="high",
            citations=["S001"],
        )
        enriched = _enrich_conflict(conflict, by_country, TIER_MAP)
        assert enriched.severity == "high"  # Preserved


# ── Full Integration: detect_cross_country_conflicts ──


class TestDetectConflictsWithEvidence:
    def test_basic_conflict_detection_still_works(self):
        """Existing behavior preserved: strategic_tension detected when A=CONFLICT, B=SATISFIED."""
        assessments = [
            _make_assessment(
                "Russia",
                "CONFLICT",
                0.80,
                ["S001"],
                objective_text="Northern Sea Route sovereignty",
            ),
            _make_assessment(
                "USA",
                "SATISFIED",
                0.75,
                ["S003"],
                objective_text="Freedom of navigation operations",
            ),
        ]
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=TIER_MAP)
        assert len(conflicts) >= 1
        c = conflicts[0]
        assert c.tension_type == "strategic_tension"
        assert {c.country_a, c.country_b} == {"Russia", "USA"}

    def test_conflicts_have_evidence_fields(self):
        assessments = [
            _make_assessment("Russia", "CONFLICT", 0.82, ["S001"]),
            _make_assessment("USA", "SATISFIED", 0.78, ["S003"]),
        ]
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=TIER_MAP)
        assert len(conflicts) >= 1
        c = conflicts[0]
        d = c.to_dict()
        assert "evidence_balance" in d
        assert "conflict_confidence" in d
        assert "conflict_confidence_label" in d
        assert d["conflict_confidence_label"] in (
            "Confirmed",
            "Tentative",
            "Insufficient",
        )
        assert "evidence_explanation" in d
        assert "country_a_evidence" in d
        assert "country_b_evidence" in d

    def test_backward_compatible_without_source_tiers(self):
        """detect_cross_country_conflicts still works without source_tiers."""
        assessments = [
            _make_assessment("Russia", "CONFLICT", 0.80, ["S001"]),
            _make_assessment("USA", "SATISFIED", 0.75, ["S003"]),
        ]
        conflicts = detect_cross_country_conflicts(assessments)
        assert len(conflicts) >= 1
        c = conflicts[0]
        assert c.conflict_confidence_label in ("Confirmed", "Tentative", "Insufficient")

    def test_no_confirmed_without_primary_authority(self):
        """Acceptance criterion: no Confirmed if either side lacks tier 1/2."""
        assessments = [
            _make_assessment("A", "CONFLICT", 0.80, ["S004", "S005"]),
            _make_assessment("B", "SATISFIED", 0.78, ["W001"]),
        ]
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=TIER_MAP)
        assert len(conflicts) >= 1
        for c in conflicts:
            assert c.conflict_confidence_label != "Confirmed", (
                f"Conflict {c.country_a} vs {c.country_b} should not be Confirmed without tier 1/2 sources"
            )

    def test_asymmetric_evidence_labeled(self):
        """Acceptance criterion: asymmetric evidence is explicitly labeled."""
        assessments = [
            _make_assessment("Russia", "CONFLICT", 0.88, ["S001", "S002"]),
            _make_assessment("Russia", "CONFLICT", 0.85, ["S003"]),
            _make_assessment("Denmark", "SATISFIED", 0.40, ["S005"]),
        ]
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=TIER_MAP)
        assert len(conflicts) >= 1
        c = conflicts[0]
        assert c.evidence_balance in ("asymmetric", "weak")

    def test_to_dict_serialization(self):
        assessments = [
            _make_assessment("Russia", "CONFLICT", 0.80, ["S001"]),
            _make_assessment("USA", "SATISFIED", 0.75, ["S003"]),
        ]
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=TIER_MAP)
        for c in conflicts:
            d = c.to_dict()
            # Verify all new fields are serialized
            assert isinstance(d["evidence_balance"], str)
            assert isinstance(d["conflict_confidence"], float)
            assert isinstance(d["conflict_confidence_label"], str)
            assert isinstance(d["evidence_explanation"], str)
            assert isinstance(d["country_a_evidence"], dict)
            assert isinstance(d["country_b_evidence"], dict)

    def test_shared_friction_also_enriched(self):
        """Shared friction conflicts also get evidence-aware metadata."""
        assessments = [
            _make_assessment(
                "Russia",
                "CONFLICT",
                0.70,
                ["S001"],
                objective_text="Maritime sovereignty northern waters",
                reasoning="Violation of territorial claims in maritime zone",
            ),
            _make_assessment(
                "Norway",
                "CONFLICT",
                0.65,
                ["S003"],
                objective_text="Maritime jurisdiction arctic zone",
                reasoning="Dispute over maritime boundaries in northern region",
            ),
        ]
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=TIER_MAP)
        friction = [c for c in conflicts if c.tension_type == "shared_friction"]
        if friction:
            f = friction[0]
            assert f.evidence_balance in ("symmetric", "asymmetric", "weak")
            assert f.conflict_confidence_label in (
                "Confirmed",
                "Tentative",
                "Insufficient",
            )


# ── Policy gaps unaffected ──


class TestPolicyGapsUnchanged:
    def test_policy_gaps_still_work(self):
        assessments = [
            _make_assessment(
                "A",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                [],
                objective_text="Arctic fisheries regulation",
            ),
            _make_assessment(
                "B",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                [],
                objective_text="Arctic fisheries management",
            ),
            _make_assessment(
                "A",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                [],
                objective_text="Fishing quota enforcement",
            ),
        ]
        gaps = detect_policy_gaps(assessments)
        assert len(gaps) >= 1
