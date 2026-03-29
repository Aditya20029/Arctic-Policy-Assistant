"""Tests for new functionality added during codebase audit remediation.

Covers:
- Custom exception hierarchy (app/exceptions.py)
- Config centralization (RRF_K, EMBED_DIM, etc.)
- Calibration feedback collection and knot refresh
- Citation utils extraction
"""

import pytest


# ── Exception hierarchy tests ──


class TestExceptionHierarchy:
    def test_retrieval_error_is_exception(self):
        from app.exceptions import RetrievalError

        assert issubclass(RetrievalError, Exception)
        with pytest.raises(RetrievalError):
            raise RetrievalError("test retrieval failure")

    def test_llm_error_is_exception(self):
        from app.exceptions import LLMError

        assert issubclass(LLMError, Exception)

    def test_evidence_validation_error_is_value_error(self):
        from app.exceptions import EvidenceValidationError

        assert issubclass(EvidenceValidationError, ValueError)
        with pytest.raises(ValueError):
            raise EvidenceValidationError("empty pack")

    def test_citation_validation_error_is_value_error(self):
        from app.exceptions import CitationValidationError

        assert issubclass(CitationValidationError, ValueError)


# ── Config centralization tests ──


class TestConfigCentralization:
    def test_rrf_k_is_integer(self):
        from app.config import RRF_K

        assert isinstance(RRF_K, int)
        assert RRF_K > 0

    def test_embed_dim_default(self):
        from app.config import EMBED_DIM

        assert EMBED_DIM == 1536

    def test_faiss_nprobe_default(self):
        from app.config import FAISS_NPROBE

        assert FAISS_NPROBE == 10

    def test_dedup_similarity_threshold_range(self):
        from app.config import DEDUP_SIMILARITY_THRESHOLD

        assert 0.0 < DEDUP_SIMILARITY_THRESHOLD <= 1.0

    def test_session_ttl_default(self):
        from app.config import SESSION_TTL_S

        assert SESSION_TTL_S == 600

    def test_max_sessions_default(self):
        from app.config import MAX_SESSIONS

        assert MAX_SESSIONS == 200

    def test_cb_failure_threshold_default(self):
        from app.config import CB_FAILURE_THRESHOLD

        assert CB_FAILURE_THRESHOLD == 5

    def test_cb_reset_timeout_default(self):
        from app.config import CB_RESET_TIMEOUT_S

        assert CB_RESET_TIMEOUT_S == 30.0

    def test_chat_exa_budget_default(self):
        from app.config import CHAT_EXA_BUDGET

        assert CHAT_EXA_BUDGET == 4

    def test_max_provenance_citations_default(self):
        from app.config import MAX_PROVENANCE_CITATIONS

        assert MAX_PROVENANCE_CITATIONS == 8


# ── Calibration feedback tests ──


class TestCalibrationFeedback:
    def test_calibrate_confidence_boundary(self):
        from app.analysis.calibration_eval import calibrate_confidence

        # Below min knot → returns min value
        assert calibrate_confidence(0.0) == 0.0
        # Above max knot → returns max value
        assert calibrate_confidence(1.0) == 0.95
        # Mid-range value → within [0, 1]
        result = calibrate_confidence(0.5)
        assert 0.0 <= result <= 1.0

    def test_calibrate_confidence_clamps(self):
        from app.analysis.calibration_eval import calibrate_confidence

        # Negative input → clamped to 0
        assert calibrate_confidence(-0.5) == 0.0
        # >1 input → clamped to knot max
        assert calibrate_confidence(1.5) == 0.95

    def test_calibrate_confidence_batch(self):
        from app.analysis.calibration_eval import calibrate_confidence_batch

        results = calibrate_confidence_batch([0.0, 0.5, 1.0])
        assert len(results) == 3
        assert all(0.0 <= r <= 1.0 for r in results)

    def test_get_calibration_status(self):
        from app.analysis.calibration_eval import get_calibration_status

        status = get_calibration_status()
        assert "knots_count" in status
        assert "knots_updated_at" in status
        assert status["knots_count"] >= 5

    def test_refresh_knots_insufficient_data(self):
        from app.analysis.calibration_eval import refresh_knots_from_feedback

        result = refresh_knots_from_feedback(min_samples=9999)
        assert result["status"] in ("insufficient_data", "error")

    def test_log_calibration_feedback_does_not_raise(self):
        """log_calibration_feedback should never raise, even if DB is missing."""
        from app.analysis.calibration_eval import log_calibration_feedback

        # Should not raise even with invalid state
        log_calibration_feedback(0.5, 0.6, True)
        log_calibration_feedback(0.0, 0.0, False)


# ── Citation utils tests ──


class TestCitationUtils:
    def test_chunk_text_overlap_basic(self):
        from app.citation_utils import _chunk_text_overlap

        answer = "The Northern Sea Route is controlled by Russia under domestic law."
        chunk = "The Northern Sea Route is controlled by Russia under domestic law and UNCLOS provisions."
        overlap = _chunk_text_overlap(answer, chunk)
        assert overlap > 0.0

    def test_chunk_text_overlap_empty(self):
        from app.citation_utils import _chunk_text_overlap

        assert _chunk_text_overlap("", "some text") == 0.0
        assert _chunk_text_overlap("some text", "") == 0.0

    def test_citation_pattern_matches(self):
        from app.citation_utils import _CITATION_PATTERN

        assert _CITATION_PATTERN.search("According to Ca579680c21")
        assert _CITATION_PATTERN.search("Source W2405592c75 states")
        assert not _CITATION_PATTERN.search("No citations here")


# ── Health router tests ──


class TestHealthRouter:
    def test_health_router_exists(self):
        from app.routers.health import router

        routes = [r.path for r in router.routes]
        assert "/health" in routes
        assert "/version" in routes


# ── Scenarios router tests ──


class TestScenariosRouter:
    def test_scenarios_router_exists(self):
        from app.routers.scenarios import router

        paths = [r.path for r in router.routes]
        assert "/scenario/parse" in paths
        assert "/scenario/confirm" in paths
        assert "/scenario/analyze" in paths

    def test_scenario_pydantic_models(self):
        from app.routers.scenarios import (
            ScenarioRequest,
            ScenarioParseRequest,
            ScenarioConfirmRequest,
        )

        # Verify models can be instantiated
        req = ScenarioParseRequest(scenario_text="Test scenario")
        assert req.scenario_text == "Test scenario"

        confirm = ScenarioConfirmRequest(
            session_id="abc123",
            countries=["US"],
            actions=[{"actor": "US", "action": "transit"}],
        )
        assert confirm.session_id == "abc123"


# ── Calibration router tests ──


class TestCalibrationRouter:
    def test_calibration_router_exists(self):
        from app.routers.calibration import router

        paths = [r.path for r in router.routes]
        assert "/calibration/report" in paths
        assert "/calibration/refresh" in paths
