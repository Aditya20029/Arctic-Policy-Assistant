"""Pipeline lifecycle invariants.

Tests structural guarantees of the scenario pipeline:
- Function signature accepts required/optional params
- Early return on insufficient evidence has expected shape
- Diagnostics always include timing fields
- Status is one of the allowed values
"""

import inspect

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.scenario_pipeline import run_scenario_pipeline


# ── Fixtures ────────────────────────────────────────────────────


def _base_kwargs():
    """Minimal valid kwargs for run_scenario_pipeline."""
    return {
        "scenario_text": "Test scenario about Arctic sovereignty dispute between nations.",
        "scenario_summary": "Arctic sovereignty dispute",
        "actions": [
            {"action": "territorial claim", "domain": "legal", "actor": "Russia"}
        ],
        "countries": ["Russia", "USA"],
        "use_web": False,
        "include_evidence": False,
        "run_id": "test-invariant-001",
        "risk_profile": "balanced",
    }


# Keys that must exist in the early-return (insufficient evidence) response
INSUFFICIENT_EVIDENCE_KEYS = {
    "status",
    "scenario_summary",
    "parsed_actions",
    "assessments",
    "violations_by_country",
    "executive_summary",
    "key_findings",
    "diagnostics",
}

ALLOWED_STATUSES = {"ok", "insufficient_evidence", "needs_clarification"}


# ── Pipeline parameter validation ───────────────────────────────


class TestPipelineParams:
    """Basic parameter contract validation."""

    def test_required_kwargs_documented(self):
        """Verify the function signature accepts the known required params."""
        sig = inspect.signature(run_scenario_pipeline)
        param_names = set(sig.parameters.keys())
        required = {
            "scenario_text",
            "scenario_summary",
            "actions",
            "countries",
            "use_web",
            "include_evidence",
            "run_id",
        }
        assert required.issubset(param_names), (
            f"Missing required params: {required - param_names}"
        )

    def test_optional_params_have_defaults(self):
        """Optional params should have default values."""
        sig = inspect.signature(run_scenario_pipeline)
        optional = {
            "parser_reasoning",
            "parse_ms",
            "endpoint_name",
            "risk_profile",
            "progress_callback",
            "cancel_check",
        }
        for name in optional:
            if name in sig.parameters:
                param = sig.parameters[name]
                assert param.default is not inspect.Parameter.empty, (
                    f"{name} should have a default value"
                )

    def test_is_async(self):
        """run_scenario_pipeline must be an async function."""
        assert inspect.iscoroutinefunction(run_scenario_pipeline)


# ── Insufficient evidence response shape ────────────────────────


class TestInsufficientEvidenceShape:
    """When retrieval finds nothing, the early return has the right shape."""

    @pytest.fixture
    def empty_pack(self):
        pack = MagicMock()
        pack.chunks = []
        pack.sources = []
        pack.diagnostics = {"curated": "ok"}
        return pack

    @pytest.mark.asyncio
    async def test_insufficient_evidence_has_required_keys(self, empty_pack):
        """Mocking retrieval to return empty → early exit with correct shape."""
        with (
            patch(
                "app.scenario_pipeline.retrieve_scenario_evidence",
                new_callable=AsyncMock,
            ) as mock_retrieve,
            patch("app.scenario_pipeline.delete_checkpoint"),
            patch("app.scenario_pipeline.cleanup_old_checkpoints"),
            patch("app.scenario_pipeline.save_checkpoint"),
            patch(
                "app.scenario_pipeline.build_search_query", return_value="test query"
            ),
        ):
            mock_retrieve.return_value = ([], empty_pack)

            result = await run_scenario_pipeline(**_base_kwargs())

        assert result["status"] == "insufficient_evidence"
        for key in INSUFFICIENT_EVIDENCE_KEYS:
            assert key in result, (
                f"Missing key '{key}' in insufficient_evidence response"
            )

    @pytest.mark.asyncio
    async def test_insufficient_evidence_empty_assessments(self, empty_pack):
        """Insufficient evidence response must have empty assessments."""
        with (
            patch(
                "app.scenario_pipeline.retrieve_scenario_evidence",
                new_callable=AsyncMock,
            ) as mock_retrieve,
            patch("app.scenario_pipeline.delete_checkpoint"),
            patch("app.scenario_pipeline.cleanup_old_checkpoints"),
            patch("app.scenario_pipeline.save_checkpoint"),
            patch(
                "app.scenario_pipeline.build_search_query", return_value="test query"
            ),
        ):
            mock_retrieve.return_value = ([], empty_pack)

            result = await run_scenario_pipeline(**_base_kwargs())

        assert result["assessments"] == []
        assert result["violations_by_country"] == {}

    @pytest.mark.asyncio
    async def test_insufficient_evidence_diagnostics_have_timing(self, empty_pack):
        """Even early return must have total_ms in diagnostics."""
        with (
            patch(
                "app.scenario_pipeline.retrieve_scenario_evidence",
                new_callable=AsyncMock,
            ) as mock_retrieve,
            patch("app.scenario_pipeline.delete_checkpoint"),
            patch("app.scenario_pipeline.cleanup_old_checkpoints"),
            patch("app.scenario_pipeline.save_checkpoint"),
            patch(
                "app.scenario_pipeline.build_search_query", return_value="test query"
            ),
        ):
            mock_retrieve.return_value = ([], empty_pack)

            result = await run_scenario_pipeline(**_base_kwargs())

        diag = result["diagnostics"]
        assert "total_ms" in diag
        assert isinstance(diag["total_ms"], (int, float))
        assert diag["total_ms"] >= 0

    @pytest.mark.asyncio
    async def test_status_is_allowed(self, empty_pack):
        """Status field must be one of the allowed values."""
        with (
            patch(
                "app.scenario_pipeline.retrieve_scenario_evidence",
                new_callable=AsyncMock,
            ) as mock_retrieve,
            patch("app.scenario_pipeline.delete_checkpoint"),
            patch("app.scenario_pipeline.cleanup_old_checkpoints"),
            patch("app.scenario_pipeline.save_checkpoint"),
            patch(
                "app.scenario_pipeline.build_search_query", return_value="test query"
            ),
        ):
            mock_retrieve.return_value = ([], empty_pack)

            result = await run_scenario_pipeline(**_base_kwargs())

        assert result["status"] in ALLOWED_STATUSES, (
            f"Unexpected status: {result['status']}"
        )
