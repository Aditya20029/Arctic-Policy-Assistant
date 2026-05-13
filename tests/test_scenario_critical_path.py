"""Scenario pipeline critical-path tests.

Tests key orchestration boundaries without LLM calls:
- Fallback report construction and status
- Status override logic
- audit_and_ground_claims return contract
- EF fallback gate logic

No API keys required.
"""

from collections import namedtuple
from unittest.mock import AsyncMock, patch

import pytest

from app.pipeline.helpers import _build_fallback_report
from app.pipeline.response import compute_status_override
from app.scenario_pipeline import _bounded_stage_timeout, _remaining_stage_budget
from app.analysis.abstention import AbstentionDecision, AbstentionLevel


# ── Fallback report ──────────────────────────────────────────────────────────


class TestFallbackReport:
    """_build_fallback_report should produce a valid degraded report."""

    def _make_assessments(self, n=5):
        return [
            {
                "country": f"Country-{i % 3}",
                "agency": f"Agency-{i}",
                "verdict": ["SATISFIED", "CONFLICT", "INSUFFICIENT_EVIDENCE"][i % 3],
                "objective_text": f"Objective {i}",
                "reasoning": f"Reasoning for objective {i}",
                "evidence_quote": f"Quote {i}",
                "citations": [f"src-{i}"],
            }
            for i in range(n)
        ]

    def test_returns_degraded_status(self):
        report = _build_fallback_report(
            "A vessel transits the NSR",
            self._make_assessments(),
            [],
            ["Russia", "Norway"],
            ["transit", "escort"],
        )
        assert report["status"] == "degraded"

    def test_has_required_keys(self):
        report = _build_fallback_report(
            "A vessel transits the NSR",
            self._make_assessments(),
            [],
            ["Russia"],
            ["transit"],
        )
        for key in ("bluf", "executive_summary", "key_findings", "legal_caveats"):
            assert key in report, f"Missing key: {key}"

    def test_legal_caveats_warn_about_fallback(self):
        report = _build_fallback_report(
            "Test scenario", self._make_assessments(), [], [], []
        )
        caveats = report.get("legal_caveats", [])
        assert any(
            "deterministically" in c.lower()
            or "fallback" in c.lower()
            or "composition failure" in c.lower()
            for c in caveats
        )

    def test_empty_assessments(self):
        """Should not crash with zero assessments."""
        report = _build_fallback_report("Test", [], [], [], [])
        assert report["status"] == "degraded"
        assert report["bluf"]  # should still produce some text


# ── Status override ──────────────────────────────────────────────────────────


class TestStatusOverride:
    """compute_status_override deterministic logic."""

    def _make_supported_assessments(self, n=6):
        return [
            {
                "verdict": "SATISFIED",
                "evidence_quote": f"Evidence text {i}",
                "citations": [f"src-{i}"],
            }
            for i in range(n)
        ]

    def test_ok_passes_through(self):
        report = {"status": "ok"}
        result = compute_status_override(report, [], [])
        assert result == "ok"

    def test_degraded_passes_through(self):
        report = {"status": "degraded"}
        result = compute_status_override(report, self._make_supported_assessments(), [])
        assert result == "degraded"

    def test_insufficient_evidence_overridden_when_majority_supported(self):
        report = {"status": "insufficient_evidence"}
        assessments = self._make_supported_assessments(6)
        result = compute_status_override(report, assessments, [])
        assert result == "ok"

    def test_insufficient_evidence_not_overridden_when_few_assessments(self):
        report = {"status": "insufficient_evidence"}
        assessments = self._make_supported_assessments(3)
        result = compute_status_override(report, assessments, [])
        assert result == "insufficient_evidence"

    def test_not_overridden_when_critical_gaps(self):
        report = {"status": "needs_clarification"}
        assessments = self._make_supported_assessments(6)
        Gap = namedtuple("Gap", ["gap_type"])
        gaps = [Gap(gap_type="FABRICATED_CLAIM")]
        result = compute_status_override(report, assessments, gaps)
        assert result == "needs_clarification"

    def test_ok_not_downgraded_on_hedge(self):
        """HEDGE is a mild signal — should NOT trigger status downgrade."""
        report = {"status": "ok"}
        abstention = [
            AbstentionDecision(
                level=AbstentionLevel.HEDGE,
                reason="Legal basis remains fact-dependent.",
                aspect="legal_basis",
            )
        ]
        result = compute_status_override(
            report,
            self._make_supported_assessments(),
            [],
            abstention_decisions=abstention,
        )
        assert result == "ok"

    def test_ok_downgraded_when_abstention_enum_abstain_present(self):
        """ABSTAIN is a strong signal — should trigger status downgrade."""
        report = {"status": "ok"}
        abstention = [
            AbstentionDecision(
                level=AbstentionLevel.ABSTAIN,
                reason="Evidence is insufficient.",
                aspect="evidence_coverage",
            )
        ]
        result = compute_status_override(
            report,
            self._make_supported_assessments(),
            [],
            abstention_decisions=abstention,
        )
        assert result == "needs_clarification"

    def test_needs_clarification_upgraded_on_mixed_trust_with_strong_evidence(self):
        """Mixed trust with strong evidence support allows upgrade to ok."""
        report = {"status": "needs_clarification"}
        assessments = self._make_supported_assessments(6)
        result = compute_status_override(
            report,
            assessments,
            [],
            trust_summary={
                "level": "Mixed",
                "coverage_pct": 0.75,
                "authority_pct": 0.5,
            },
        )
        assert result == "ok"


class TestTimeoutBudgetHelpers:
    def _make_supported_assessments(self, n=6):
        return [
            {
                "verdict": "SATISFIED",
                "evidence_quote": f"Evidence text {i}",
                "citations": [f"src-{i}"],
            }
            for i in range(n)
        ]

    def test_remaining_stage_budget_respects_reserve(self):
        remaining = _remaining_stage_budget(240.0, 210.0, reserve_s=20.0)
        assert remaining == 10.0

    def test_bounded_stage_timeout_never_exceeds_true_time_left(self):
        timeout = _bounded_stage_timeout(
            45.0,
            240.0,
            220.0,
            reserve_s=10.0,
            minimum_s=1.0,
        )
        assert timeout == 10.0

    def test_bounded_stage_timeout_returns_zero_when_below_minimum(self):
        timeout = _bounded_stage_timeout(
            45.0,
            240.0,
            236.0,
            reserve_s=2.0,
            minimum_s=5.0,
        )
        assert timeout == 0.0

    def test_needs_clarification_not_upgraded_on_mixed_trust_with_gaps(self):
        """Mixed trust with high GAP count blocks upgrade."""
        report = {
            "status": "needs_clarification",
            "key_findings": [
                "[GAP] Missing evidence.",
                "[GAP] Another gap.",
                "[GAP] Third gap.",
                "[GAP] Fourth gap.",
                "[FACT] Some fact.",
                "[FACT] Another fact.",
                "[FACT] Third fact.",
                "[FACT] Fourth fact.",
            ],
        }
        assessments = self._make_supported_assessments(6)
        result = compute_status_override(
            report,
            assessments,
            [],
            trust_summary={
                "level": "Mixed",
                "coverage_pct": 0.75,
                "authority_pct": 0.5,
            },
        )
        assert result == "needs_clarification"

    def test_needs_clarification_upgraded_when_gap_ratio_is_not_high_enough(self):
        report = {
            "status": "needs_clarification",
            "key_findings": [
                "[GAP] Missing evidence.",
                "[GAP] Another gap.",
                "[GAP] Third gap.",
                "[FACT] Some fact.",
                "[FACT] Another fact.",
                "[FACT] Third fact.",
                "[LAW] Legal finding survives.",
            ],
        }
        assessments = self._make_supported_assessments(6)
        result = compute_status_override(
            report,
            assessments,
            [],
            trust_summary={
                "level": "Mixed",
                "coverage_pct": 0.75,
                "authority_pct": 0.5,
            },
        )
        assert result == "ok"

    def test_needs_clarification_upgraded_when_gap_profile_is_not_severe(self):
        report = {
            "status": "needs_clarification",
            "key_findings": [
                "[LAW] Some legal finding.",
                "[GAP] Missing evidence on point A.",
                "[GAP] Missing evidence on point B.",
                "[FACT] Some factual finding.",
            ],
        }
        assessments = self._make_supported_assessments(6)
        result = compute_status_override(
            report,
            assessments,
            [],
            trust_summary={
                "level": "Strong",
                "coverage_pct": 0.8,
                "authority_pct": 0.5,
            },
        )
        assert result == "ok"


# ── audit_and_ground_claims return contract ──────────────────────────────────


class TestAuditReturnContract:
    """audit_and_ground_claims must return a single dict with 'groundings' key."""

    @pytest.mark.asyncio
    async def test_returns_dict_with_groundings_key(self):
        """The combined function should return a dict, not a tuple."""
        from app.llm.claim_audit import audit_and_ground_claims

        # Mock both sub-calls to avoid LLM
        with (
            patch(
                "app.llm.claim_audit.audit_claims", new_callable=AsyncMock
            ) as mock_audit,
            patch(
                "app.llm.claim_audit.ground_claims", new_callable=AsyncMock
            ) as mock_ground,
        ):
            mock_audit.return_value = {"claim_verdicts": [], "audit_summary": "ok"}
            mock_ground.return_value = []

            result = await audit_and_ground_claims("fake-key", {}, None)

        assert isinstance(result, dict)
        assert "groundings" in result
        assert isinstance(result["groundings"], list)
        # The audit fields should be present
        assert "claim_verdicts" in result

    @pytest.mark.asyncio
    async def test_handles_audit_exception(self):
        from app.llm.claim_audit import audit_and_ground_claims

        with (
            patch(
                "app.llm.claim_audit.audit_claims", new_callable=AsyncMock
            ) as mock_audit,
            patch(
                "app.llm.claim_audit.ground_claims", new_callable=AsyncMock
            ) as mock_ground,
        ):
            mock_audit.side_effect = RuntimeError("model error")
            mock_ground.return_value = []

            result = await audit_and_ground_claims("fake-key", {}, None)

        assert isinstance(result, dict)
        assert "error" in result
        assert "groundings" in result

    @pytest.mark.asyncio
    async def test_handles_ground_exception(self):
        from app.llm.claim_audit import audit_and_ground_claims

        with (
            patch(
                "app.llm.claim_audit.audit_claims", new_callable=AsyncMock
            ) as mock_audit,
            patch(
                "app.llm.claim_audit.ground_claims", new_callable=AsyncMock
            ) as mock_ground,
        ):
            mock_audit.return_value = {"claim_verdicts": []}
            mock_ground.side_effect = RuntimeError("model error")

            result = await audit_and_ground_claims("fake-key", {}, None)

        assert isinstance(result, dict)
        assert result["groundings"] == []
