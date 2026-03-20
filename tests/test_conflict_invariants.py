"""Conflict detection structural invariants.

Tests guarantees about conflict classification:
- Intra-country conflicts have country_a == country_b
- Interstate conflicts have country_a != country_b
- Confidence labels are consistent with scores
- Severity downgrade fires when evidence is insufficient
- CountryEvidenceProfile sufficiency states are exhaustive
- Policy gaps require minimum affected countries
"""

from app.analysis.conflict_detection import (
    compute_country_evidence_profile,
    detect_cross_country_conflicts,
    detect_policy_gaps,
)


# ── Fixtures ────────────────────────────────────────────────────


def _make_assessment(
    country: str,
    verdict: str,
    confidence: float = 0.75,
    agency: str = "TestAgency",
    objective_text: str = "Test objective about Arctic sovereignty",
    citations: list[str] | None = None,
    evidence_quote: str = "Evidence text here.",
    reasoning: str = "Test reasoning.",
    objective_id: str = "",
) -> dict:
    return {
        "country": country,
        "verdict": verdict,
        "confidence": confidence,
        "agency": agency,
        "objective_text": objective_text,
        "citations": citations or ["src1"],
        "evidence_quote": evidence_quote,
        "reasoning": reasoning,
        "objective_id": objective_id or f"{country}_{agency}_obj",
    }


def _conflict_pair():
    """Two countries with opposing assessments on related topics."""
    return [
        _make_assessment(
            "Russia",
            "CONFLICT",
            0.85,
            "MoD",
            "Arctic military buildup in disputed waters",
        ),
        _make_assessment(
            "Russia", "CONFLICT", 0.80, "MFA", "Territorial claim sovereignty assertion"
        ),
        _make_assessment(
            "USA", "SATISFIED", 0.80, "DoD", "Arctic military buildup deterrence"
        ),
        _make_assessment(
            "USA", "SATISFIED", 0.75, "State", "Territorial sovereignty response"
        ),
        _make_assessment(
            "Norway", "CONFLICT", 0.70, "MFA", "Arctic sovereignty fishing dispute"
        ),
        _make_assessment(
            "Norway", "SATISFIED", 0.65, "Defense", "Arctic military cooperation"
        ),
    ]


def _intra_country_pair():
    """Same country with conflicting agencies."""
    return [
        _make_assessment(
            "Russia", "CONFLICT", 0.8, "MoD", "Arctic military expansion sovereignty"
        ),
        _make_assessment(
            "Russia",
            "SATISFIED",
            0.75,
            "Trade",
            "Arctic economic cooperation sovereignty",
        ),
        _make_assessment(
            "Russia", "CONFLICT", 0.7, "MFA", "Diplomatic sovereignty assertion Arctic"
        ),
    ]


# ── Intra-country vs interstate separation ──────────────────────


class TestConflictTypeSeparation:
    """Intra-country and interstate conflicts must be properly classified."""

    def test_interstate_conflicts_have_different_countries(self):
        assessments = _conflict_pair()
        conflicts = detect_cross_country_conflicts(assessments)
        interstate = [c for c in conflicts if c.tension_type != "intra_country_tension"]
        for c in interstate:
            assert c.country_a != c.country_b, (
                f"Interstate conflict has same country: {c.country_a}"
            )

    def test_intra_country_conflicts_have_same_country(self):
        assessments = _intra_country_pair()
        conflicts = detect_cross_country_conflicts(assessments)
        intra = [c for c in conflicts if c.tension_type == "intra_country_tension"]
        for c in intra:
            assert c.country_a == c.country_b, (
                f"Intra-country conflict has different countries: {c.country_a} vs {c.country_b}"
            )

    def test_no_self_conflicts_in_interstate(self):
        """No interstate conflict should have country_a == country_b."""
        assessments = _conflict_pair() + _intra_country_pair()
        conflicts = detect_cross_country_conflicts(assessments)
        interstate = [
            c
            for c in conflicts
            if c.tension_type
            in ("strategic_tension", "shared_friction", "domain_clash")
        ]
        for c in interstate:
            assert c.country_a != c.country_b


# ── Confidence label consistency ────────────────────────────────


class TestConfidenceLabels:
    """Confidence labels must be consistent with numeric scores."""

    def test_confirmed_requires_high_score(self):
        """Confirmed conflicts should have confidence >= 0.65."""
        assessments = _conflict_pair()
        tiers = {"src1": 1}
        conflicts = detect_cross_country_conflicts(assessments, source_tiers=tiers)
        for c in conflicts:
            if c.conflict_confidence_label == "Confirmed":
                assert c.conflict_confidence >= 0.65, (
                    f"Confirmed conflict with score {c.conflict_confidence}"
                )

    def test_insufficient_has_low_score(self):
        """Insufficient conflicts should have confidence < 0.50."""
        # Weak assessments with no citations
        weak = [
            _make_assessment(
                "X",
                "CONFLICT",
                0.2,
                citations=[],
                evidence_quote="",
                objective_text="Arctic claim sovereignty",
            ),
            _make_assessment(
                "Y",
                "SATISFIED",
                0.2,
                citations=[],
                evidence_quote="",
                objective_text="Arctic claim sovereignty",
            ),
        ]
        conflicts = detect_cross_country_conflicts(weak)
        for c in conflicts:
            if c.conflict_confidence_label == "Insufficient":
                assert c.conflict_confidence < 0.50

    def test_valid_confidence_labels(self):
        """All conflict confidence labels must be from the allowed set."""
        assessments = _conflict_pair()
        conflicts = detect_cross_country_conflicts(assessments)
        allowed = {"Confirmed", "Tentative", "Insufficient"}
        for c in conflicts:
            assert c.conflict_confidence_label in allowed, (
                f"Unknown label: {c.conflict_confidence_label}"
            )

    def test_confidence_score_bounded(self):
        """All confidence scores must be in [0, 1]."""
        assessments = _conflict_pair()
        conflicts = detect_cross_country_conflicts(assessments)
        for c in conflicts:
            assert 0.0 <= c.conflict_confidence <= 1.0, (
                f"Confidence {c.conflict_confidence} out of bounds"
            )


# ── Severity downgrade invariant ────────────────────────────────


class TestSeverityDowngrade:
    """High severity + insufficient evidence → downgrade to medium."""

    def test_insufficient_evidence_caps_severity(self):
        """When confidence label is Insufficient, severity cannot be 'high'."""
        # Use very weak assessments
        weak = [
            _make_assessment(
                "A",
                "CONFLICT",
                0.15,
                citations=[],
                evidence_quote="",
                objective_text="Arctic sovereignty",
            ),
            _make_assessment(
                "B",
                "SATISFIED",
                0.15,
                citations=[],
                evidence_quote="",
                objective_text="Arctic sovereignty",
            ),
        ]
        conflicts = detect_cross_country_conflicts(weak)
        for c in conflicts:
            if c.conflict_confidence_label == "Insufficient":
                assert c.severity != "high", (
                    "Insufficient evidence conflict has severity='high'"
                )


# ── Evidence balance classification ─────────────────────────────


class TestEvidenceBalance:
    """Evidence balance must be one of symmetric/asymmetric/weak."""

    def test_valid_balance_values(self):
        assessments = _conflict_pair()
        conflicts = detect_cross_country_conflicts(assessments)
        allowed = {"symmetric", "asymmetric", "weak"}
        for c in conflicts:
            assert c.evidence_balance in allowed, (
                f"Unknown balance: {c.evidence_balance}"
            )


# ── CountryEvidenceProfile invariants ───────────────────────────


class TestCountryEvidenceProfile:
    """Structural properties of evidence profiles."""

    def test_sufficiency_state_exhaustive(self):
        """Sufficiency must be one of FULL, QUALIFIED, DECLINE."""
        assessments = _conflict_pair()
        for country in ["Russia", "USA", "Norway"]:
            profile = compute_country_evidence_profile(country, assessments)
            assert profile.sufficiency_state in ("FULL", "QUALIFIED", "DECLINE")

    def test_counts_nonnegative(self):
        assessments = _conflict_pair()
        profile = compute_country_evidence_profile("Russia", assessments)
        assert profile.assessment_count >= 0
        assert profile.conflict_count >= 0
        assert profile.satisfied_count >= 0
        assert profile.insufficient_count >= 0
        assert profile.tier1_citations >= 0
        assert profile.tier2_citations >= 0
        assert profile.tier3_citations >= 0

    def test_confidence_bounded(self):
        assessments = _conflict_pair()
        profile = compute_country_evidence_profile("Russia", assessments)
        assert 0.0 <= profile.avg_confidence <= 1.0
        assert 0.0 <= profile.evidence_quote_coverage <= 1.0

    def test_assessment_count_matches(self):
        """Total assessment counts should add up."""
        assessments = _conflict_pair()
        profile = compute_country_evidence_profile("Russia", assessments)
        total = (
            profile.conflict_count
            + profile.satisfied_count
            + profile.insufficient_count
        )
        assert total == profile.assessment_count


# ── Policy gap invariants ───────────────────────────────────────


class TestPolicyGaps:
    """Policy gaps have minimum requirements."""

    def test_policy_gaps_have_countries(self):
        """Each policy gap must list at least one affected country."""
        assessments = [
            _make_assessment(
                "X",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic maritime policy",
            ),
            _make_assessment(
                "X",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic environmental policy",
            ),
            _make_assessment(
                "X",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic sovereignty policy",
            ),
            _make_assessment(
                "Y",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic maritime dispute",
            ),
            _make_assessment(
                "Y",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic environmental concern",
            ),
        ]
        gaps = detect_policy_gaps(assessments)
        for gap in gaps:
            assert len(gap.countries_affected) >= 1

    def test_policy_gap_has_domain(self):
        """Each policy gap must have a domain string."""
        assessments = [
            _make_assessment(
                "X",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic maritime policy",
            ),
            _make_assessment(
                "X",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic maritime dispute",
            ),
            _make_assessment(
                "X", "INSUFFICIENT_EVIDENCE", 0.2, objective_text="Arctic maritime law"
            ),
            _make_assessment(
                "Y",
                "INSUFFICIENT_EVIDENCE",
                0.2,
                objective_text="Arctic maritime concern",
            ),
        ]
        gaps = detect_policy_gaps(assessments)
        for gap in gaps:
            assert isinstance(gap.domain, str) and len(gap.domain) > 0

    def test_no_gaps_with_all_satisfied(self):
        """If all assessments are SATISFIED, there should be no policy gaps."""
        assessments = [
            _make_assessment(
                "X", "SATISFIED", 0.8, objective_text="Arctic cooperation"
            ),
            _make_assessment(
                "Y", "SATISFIED", 0.8, objective_text="Arctic cooperation"
            ),
        ]
        gaps = detect_policy_gaps(assessments)
        assert len(gaps) == 0
