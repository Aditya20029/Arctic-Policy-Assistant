"""Tests for military escalation gate in gate_recommendation_evidence."""

from types import SimpleNamespace
from enum import Enum

from app.llm.report_validator import gate_recommendation_evidence


class MockLevel(str, Enum):
    DIRECT_POLICY_EVIDENCE = "DIRECT_POLICY_EVIDENCE"
    MIXED_ATTRIBUTION = "MIXED_ATTRIBUTION"
    ONLY_SECONDARY_EVIDENCE = "ONLY_SECONDARY_EVIDENCE"
    NO_POLICY_BASIS = "NO_POLICY_BASIS"


def _make_par(level: MockLevel):
    return SimpleNamespace(level=level, signals={})


def _make_report(actions):
    return {"recommended_actions": actions}


def _make_evidence_quality(has_primary=True, tier1=0, tier2=1, unique_sources=3):
    return {
        "primary_authority_present": has_primary,
        "authority_mix": {"tier1": tier1, "tier2": tier2},
        "unique_sources": unique_sources,
    }


class TestMilitaryRecommendationGate:
    def test_military_rec_without_primary_gets_escalation_flag(self):
        report = _make_report(
            [
                {
                    "action": "Elevate to allied security response and pursue interdiction",
                    "legal_basis": "UN Charter Art. 51",
                    "risk_level": "high",
                }
            ]
        )
        eq = _make_evidence_quality(has_primary=True, tier1=0)

        gate_recommendation_evidence(report, eq)

        rec = report["recommended_actions"][0]
        assert rec["confidence_flag"] == "escalation_requires_primary_verification"
        assert "binding treaty/statute authority" in rec["risk_note"]

    def test_military_rec_with_weak_attribution_gets_flagged(self):
        report = _make_report(
            [
                {
                    "action": "Deploy forces to intercept the vessel",
                    "legal_basis": "UNCLOS Art. 77",
                    "risk_level": "high",
                }
            ]
        )
        eq = _make_evidence_quality(has_primary=True, tier1=2)
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}

        gate_recommendation_evidence(report, eq, policy_attribution_results=policy)

        rec = report["recommended_actions"][0]
        assert rec["confidence_flag"] == "escalation_requires_primary_verification"
        assert "nation-authored sources" in rec["risk_note"]

    def test_military_rec_high_risk_capped_to_medium(self):
        report = _make_report(
            [
                {
                    "action": "Seize equipment and detain personnel",
                    "legal_basis": "",
                    "risk_level": "high",
                }
            ]
        )
        eq = _make_evidence_quality(has_primary=False, tier1=0)

        gate_recommendation_evidence(report, eq)

        assert report["recommended_actions"][0]["risk_level"] == "medium"

    def test_nonmilitary_rec_unchanged(self):
        report = _make_report(
            [
                {
                    "action": "Engage in diplomatic consultations with China",
                    "legal_basis": "Svalbard Treaty",
                    "risk_level": "low",
                }
            ]
        )
        eq = _make_evidence_quality(has_primary=True, tier1=0)
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}

        gate_recommendation_evidence(report, eq, policy_attribution_results=policy)

        rec = report["recommended_actions"][0]
        # Not a military keyword, so escalation gate should NOT trigger
        assert rec["confidence_flag"] != "escalation_requires_primary_verification"

    def test_military_rec_with_binding_authority_and_good_attribution_passes(self):
        report = _make_report(
            [
                {
                    "action": "Intercept and inspect the survey vessel",
                    "legal_basis": "UNCLOS Art. 77 C12345",
                    "risk_level": "high",
                }
            ]
        )
        eq = _make_evidence_quality(has_primary=True, tier1=2)
        policy = {
            "Norway": _make_par(MockLevel.DIRECT_POLICY_EVIDENCE),
            "China": _make_par(MockLevel.MIXED_ATTRIBUTION),
        }
        chunks = [{"source_id": "C12345"}]

        gate_recommendation_evidence(
            report, eq, chunks, policy_attribution_results=policy
        )

        rec = report["recommended_actions"][0]
        assert rec["confidence_flag"] == "supported"

    def test_backward_compat_no_policy_attribution_param(self):
        """Calling without policy_attribution_results still works."""
        report = _make_report(
            [
                {
                    "action": "Seek diplomatic resolution through Arctic Council",
                    "legal_basis": "Arctic Council mandate",
                    "risk_level": "low",
                }
            ]
        )
        eq = _make_evidence_quality(has_primary=True, tier1=1)

        # No policy_attribution_results — should not crash
        result = gate_recommendation_evidence(report, eq)

        assert "recommendations_gated" in result

    def test_multiple_recs_mixed_military_and_diplomatic(self):
        report = _make_report(
            [
                {
                    "action": "Request coordinates and activity logs from China",
                    "legal_basis": "Svalbard Treaty",
                    "risk_level": "low",
                },
                {
                    "action": "Order cessation of unauthorized surveys",
                    "legal_basis": "UNCLOS Art. 77",
                    "risk_level": "medium",
                },
                {
                    "action": "Pursue interdiction or removal under national security authorities",
                    "legal_basis": "UN Charter Art. 51",
                    "risk_level": "high",
                },
            ]
        )
        eq = _make_evidence_quality(has_primary=True, tier1=0)
        policy = {"Norway": _make_par(MockLevel.ONLY_SECONDARY_EVIDENCE)}

        gate_recommendation_evidence(report, eq, policy_attribution_results=policy)

        recs = report["recommended_actions"]
        # First two are not military escalation keywords
        assert recs[0]["confidence_flag"] != "escalation_requires_primary_verification"
        assert recs[1]["confidence_flag"] != "escalation_requires_primary_verification"
        # Third has "interdiction" + "removal"
        assert recs[2]["confidence_flag"] == "escalation_requires_primary_verification"
        assert recs[2]["risk_level"] == "medium"  # capped from high
