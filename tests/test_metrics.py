"""Tests for Prometheus metrics integration."""

import pytest
import pytest_asyncio
import httpx
from httpx import ASGITransport

from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    LLM_CALLS_TOTAL,
    LLM_TOKENS_TOTAL,
    BUILD_INFO,
    status_class,
    route_label,
    init_build_info,
)


class TestStatusClass:
    """Test HTTP status code bucketing."""

    def test_2xx(self):
        assert status_class(200) == "2xx"
        assert status_class(201) == "2xx"
        assert status_class(204) == "2xx"

    def test_4xx(self):
        assert status_class(400) == "4xx"
        assert status_class(401) == "4xx"
        assert status_class(404) == "4xx"
        assert status_class(429) == "4xx"

    def test_5xx(self):
        assert status_class(500) == "5xx"
        assert status_class(502) == "5xx"
        assert status_class(503) == "5xx"

    def test_1xx(self):
        assert status_class(100) == "1xx"
        assert status_class(101) == "1xx"

    def test_3xx(self):
        assert status_class(301) == "3xx"
        assert status_class(304) == "3xx"


class TestRouteLabel:
    """Test route label extraction from requests."""

    def test_unknown_when_no_route(self):
        class FakeRequest:
            scope = {}

        assert route_label(FakeRequest()) == "__unknown__"

    def test_extracts_route_path(self):
        class FakeRoute:
            path = "/scenario/jobs/{job_id}"

        class FakeRequest:
            scope = {"route": FakeRoute()}

        assert route_label(FakeRequest()) == "/scenario/jobs/{job_id}"


class TestCostTrackerMetrics:
    """Test that CostTracker records Prometheus counters."""

    def test_record_increments_prometheus_counters(self):
        from app.llm.cost_tracker import CostTracker, Stage

        # Get baseline values — metrics now carry a ``stage`` label too.
        before_calls = LLM_CALLS_TOTAL.labels(
            model="gpt-5-nano", stage=Stage.VERIFY
        )._value.get()
        before_input = LLM_TOKENS_TOTAL.labels(
            model="gpt-5-nano", direction="input", stage=Stage.VERIFY
        )._value.get()
        before_output = LLM_TOKENS_TOTAL.labels(
            model="gpt-5-nano", direction="output", stage=Stage.VERIFY
        )._value.get()

        tracker = CostTracker()
        tracker.record(
            "gpt-5-nano", input_tokens=100, output_tokens=50, stage=Stage.VERIFY
        )

        assert (
            LLM_CALLS_TOTAL.labels(
                model="gpt-5-nano", stage=Stage.VERIFY
            )._value.get()
            == before_calls + 1
        )
        assert (
            LLM_TOKENS_TOTAL.labels(
                model="gpt-5-nano", direction="input", stage=Stage.VERIFY
            )._value.get()
            == before_input + 100
        )
        assert (
            LLM_TOKENS_TOTAL.labels(
                model="gpt-5-nano", direction="output", stage=Stage.VERIFY
            )._value.get()
            == before_output + 50
        )


class TestBuildInfo:
    """Test build info initialization."""

    def test_init_build_info(self):
        init_build_info(version="test-1.0.0")
        # Info metric stores as a gauge with label values
        # Just verify it doesn't raise
        assert BUILD_INFO is not None


@pytest.mark.asyncio
class TestMetricsEndpoint:
    """Test the /metrics endpoint returns valid Prometheus format."""

    @pytest_asyncio.fixture
    async def client(self):
        from app.main import app

        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c

    async def test_metrics_returns_prometheus_format(self, client):
        response = await client.get("/metrics/")
        assert response.status_code == 200
        body = response.text
        # Prometheus text format has TYPE and HELP lines
        assert "# HELP" in body
        assert "# TYPE" in body
        # Our custom metrics should be present
        assert "http_requests_total" in body
        assert "http_request_duration_seconds" in body
        assert "requests_in_flight" in body
        assert "llm_calls_total" in body
        assert "llm_tokens_total" in body
        assert "cache_hits_total" in body
        assert "build_info" in body

    async def test_health_increments_request_counter(self, client):
        # Hit /health which should be recorded by the metrics middleware
        before = HTTP_REQUESTS_TOTAL.labels(
            endpoint="/health", status_class="2xx"
        )._value.get()
        await client.get("/health")
        after = HTTP_REQUESTS_TOTAL.labels(
            endpoint="/health", status_class="2xx"
        )._value.get()
        assert after == before + 1
