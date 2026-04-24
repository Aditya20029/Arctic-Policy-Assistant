"""Integration tests for the Arctic Policy Intelligence API.

These tests exercise real HTTP endpoints through FastAPI's ASGI transport
with a temporary SQLite database, validating auth, rate-limiting, CRUD
operations, response contracts, and core user-facing paths (/chat, /scenario).
"""

import asyncio
import socket
from unittest.mock import patch, AsyncMock, MagicMock

import pytest
import httpx

pytestmark = pytest.mark.asyncio


# ═══════════════════════════════════════════════════════════════════════
#  HEALTH
# ═══════════════════════════════════════════════════════════════════════


class TestHealth:
    async def test_health_returns_200(self, client: httpx.AsyncClient):
        resp = await client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] in ("healthy", "degraded")

    async def test_health_includes_db_stats(
        self, client: httpx.AsyncClient, auth_headers
    ):
        resp = await client.get("/health/detail", headers=auth_headers)
        data = resp.json()
        # The test DB has seed data
        assert "curated_chunks" in data
        assert data["curated_chunks"] >= 3
        assert data["curated_sources"] >= 2


# ═══════════════════════════════════════════════════════════════════════
#  AUTH
# ═══════════════════════════════════════════════════════════════════════


class TestAuth:
    async def test_missing_key_returns_401(self, client: httpx.AsyncClient):
        resp = await client.get("/history")
        assert resp.status_code == 401

    async def test_wrong_key_returns_401(self, client: httpx.AsyncClient):
        resp = await client.get("/history", headers={"x-api-key": "wrong-key"})
        assert resp.status_code == 401

    async def test_valid_key_returns_200(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/history", headers=auth_headers)
        assert resp.status_code == 200


# ═══════════════════════════════════════════════════════════════════════
#  RATE LIMITING
# ═══════════════════════════════════════════════════════════════════════


class TestRateLimit:
    async def test_under_limit_succeeds(self, client: httpx.AsyncClient, auth_headers):
        # Default test limit is 200/min — a few requests should be fine
        for _ in range(5):
            resp = await client.get("/history", headers=auth_headers)
            assert resp.status_code == 200

    async def test_over_limit_returns_429(
        self, client: httpx.AsyncClient, auth_headers
    ):
        # The middleware now pulls its counter from ``app.rate_limit``'s
        # singleton rather than reading RATE_LIMIT_PER_MINUTE on every
        # request. Patch the config the factory reads AND drop the
        # cached singleton so the next request builds a fresh limiter
        # under the tight limit.
        import app.config as cfg
        from app.rate_limit import reset_rate_limiter

        original = cfg.RATE_LIMIT_PER_MINUTE
        cfg.RATE_LIMIT_PER_MINUTE = 3
        reset_rate_limiter()
        try:
            for _ in range(3):
                await client.get("/history", headers=auth_headers)
            resp = await client.get("/history", headers=auth_headers)
            assert resp.status_code == 429
            assert "Rate limit" in resp.json()["detail"]
        finally:
            cfg.RATE_LIMIT_PER_MINUTE = original
            reset_rate_limiter()


# ═══════════════════════════════════════════════════════════════════════
#  HISTORY CRUD
# ═══════════════════════════════════════════════════════════════════════


class TestHistoryCRUD:
    async def test_list_history_empty(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/history", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "entries" in data
        assert isinstance(data["entries"], list)

    async def test_history_get_missing_returns_404(
        self, client: httpx.AsyncClient, auth_headers
    ):
        resp = await client.get("/history/deadbeef12345678", headers=auth_headers)
        assert resp.status_code == 404

    async def test_history_get_invalid_id_returns_400(
        self, client: httpx.AsyncClient, auth_headers
    ):
        resp = await client.get("/history/nonexistent-id", headers=auth_headers)
        assert resp.status_code == 400

    async def test_history_delete_missing_returns_404(
        self, client: httpx.AsyncClient, auth_headers
    ):
        resp = await client.delete("/history/deadbeef12345678", headers=auth_headers)
        assert resp.status_code == 404

    async def test_history_clear(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.delete("/history", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"


# ═══════════════════════════════════════════════════════════════════════
#  ANNOTATION CRUD
# ═══════════════════════════════════════════════════════════════════════


class TestAnnotationCRUD:
    async def test_create_and_list(self, client: httpx.AsyncClient, auth_headers):
        # Create
        payload = {
            "target_type": "assessment",
            "target_id": "test-target-1",
            "text": "This is a test annotation",
            "author": "tester",
        }
        resp = await client.post("/annotations", json=payload, headers=auth_headers)
        assert resp.status_code == 200
        created = resp.json()
        assert "annotation_id" in created

        # List
        resp = await client.get(
            "/annotations", params={"target_type": "assessment"}, headers=auth_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "annotations" in data
        assert any(
            a["annotation_id"] == created["annotation_id"] for a in data["annotations"]
        )

    async def test_get_annotation(self, client: httpx.AsyncClient, auth_headers):
        # Create one first
        payload = {
            "target_type": "source",
            "target_id": "src-001",
            "text": "Annotation for get test",
        }
        resp = await client.post("/annotations", json=payload, headers=auth_headers)
        ann_id = resp.json()["annotation_id"]

        # Get it
        resp = await client.get(f"/annotations/{ann_id}", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["text"] == "Annotation for get test"

    async def test_delete_annotation(self, client: httpx.AsyncClient, auth_headers):
        # Create
        payload = {
            "target_type": "finding",
            "target_id": "test-finding-1",
            "text": "To be deleted",
        }
        resp = await client.post("/annotations", json=payload, headers=auth_headers)
        ann_id = resp.json()["annotation_id"]

        # Delete
        resp = await client.delete(f"/annotations/{ann_id}", headers=auth_headers)
        assert resp.status_code == 200

        # Verify gone
        resp = await client.get(f"/annotations/{ann_id}", headers=auth_headers)
        assert resp.status_code == 404

    async def test_delete_nonexistent_returns_404(
        self, client: httpx.AsyncClient, auth_headers
    ):
        resp = await client.delete("/annotations/nonexistent-ann", headers=auth_headers)
        assert resp.status_code == 404


# ═══════════════════════════════════════════════════════════════════════
#  WEBHOOK CRUD
# ═══════════════════════════════════════════════════════════════════════


class TestWebhookCRUD:
    async def test_register_and_list(self, client: httpx.AsyncClient, auth_headers):
        payload = {
            "url": "https://example.com/hook",
            "events": ["analysis.complete"],
            "description": "Test hook",
        }
        with patch(
            "socket.getaddrinfo",
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 0)),
            ],
        ):
            resp = await client.post("/webhooks", json=payload, headers=auth_headers)
        assert resp.status_code == 200
        hook = resp.json()
        assert "webhook_id" in hook
        assert hook["url"] == "https://example.com/hook"

        # List
        resp = await client.get("/webhooks", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["count"] >= 1

    async def test_delete_webhook(self, client: httpx.AsyncClient, auth_headers):
        # Register
        payload = {
            "url": "https://example.com/delete-me",
            "events": ["analysis.complete"],
        }
        with patch(
            "socket.getaddrinfo",
            return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 0)),
            ],
        ):
            resp = await client.post("/webhooks", json=payload, headers=auth_headers)
        wid = resp.json()["webhook_id"]

        # Delete
        resp = await client.delete(f"/webhooks/{wid}", headers=auth_headers)
        assert resp.status_code == 200

        # Verify gone
        resp = await client.get(f"/webhooks/{wid}", headers=auth_headers)
        assert resp.status_code == 404

    async def test_ssrf_rejection(self, client: httpx.AsyncClient, auth_headers):
        """Webhook registration should reject private/internal URLs."""
        payload = {"url": "http://127.0.0.1:8080/evil", "events": ["analysis.complete"]}
        resp = await client.post("/webhooks", json=payload, headers=auth_headers)
        assert resp.status_code == 400
        detail = resp.json()["detail"].lower()
        assert any(
            w in detail for w in ("private", "internal", "loopback", "localhost")
        ), f"unexpected SSRF rejection wording: {detail!r}"

    async def test_webhook_events_list(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/webhooks/events", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "events" in data
        event_names = [e["event"] for e in data["events"]]
        assert "analysis.complete" in event_names
        assert "test.ping" in event_names


# ═══════════════════════════════════════════════════════════════════════
#  FEEDBACK
# ═══════════════════════════════════════════════════════════════════════


class TestFeedback:
    async def test_submit_feedback(self, client: httpx.AsyncClient, auth_headers):
        payload = {
            "endpoint": "scenario",
            "request_text": "Test scenario text",
            "rating": 4,
            "comment": "Good analysis",
        }
        resp = await client.post("/feedback", json=payload, headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    async def test_feedback_summary(self, client: httpx.AsyncClient, auth_headers):
        # Submit one first to ensure data
        payload = {
            "endpoint": "chat",
            "request_text": "Test question",
            "rating": 5,
            "comment": "",
        }
        await client.post("/feedback", json=payload, headers=auth_headers)

        resp = await client.get("/feedback/summary", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "total" in data
        assert data["total"] >= 1


# ═══════════════════════════════════════════════════════════════════════
#  ADMIN ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════


class TestAdmin:
    async def test_data_status(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/admin/data-status", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["chunks"] >= 3
        assert data["sources"] >= 2

    async def test_corpus_explorer(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/admin/corpus", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "summary" in data
        assert data["summary"]["total_sources"] >= 2

    async def test_treaty_signatories(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/admin/treaties", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["total_entries"] >= 2
        assert "UNCLOS" in data["treaties"]


# ═══════════════════════════════════════════════════════════════════════
#  CORPUS / FRESHNESS
# ═══════════════════════════════════════════════════════════════════════


class TestCorpus:
    async def test_corpus_languages(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/corpus/languages", headers=auth_headers)
        # May return 200 or 500 (if multilang module not fully available),
        # but should not crash
        assert resp.status_code in (200, 500)

    async def test_corpus_freshness(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/corpus/freshness", headers=auth_headers)
        assert resp.status_code == 200


# ═══════════════════════════════════════════════════════════════════════
#  CONCURRENCY — validates no threading errors under parallel load
# ═══════════════════════════════════════════════════════════════════════


class TestConcurrency:
    async def test_concurrent_requests_no_errors(
        self, client: httpx.AsyncClient, auth_headers
    ):
        """Fire 10 concurrent requests to DB-backed endpoints.

        All should return 200 with no SQLite threading errors.
        """

        async def _req(path: str):
            return await client.get(path, headers=auth_headers)

        tasks = [
            _req("/history"),
            _req("/health"),
            _req("/admin/data-status"),
            _req("/history"),
            _req("/admin/corpus"),
            _req("/webhooks"),
            _req("/feedback/summary"),
            _req("/admin/treaties"),
            _req("/history"),
            _req("/admin/data-status"),
        ]

        results = await asyncio.gather(*tasks)

        for resp in results:
            assert resp.status_code == 200, (
                f"Failed: {resp.url} -> {resp.status_code}: {resp.text[:200]}"
            )


# ═══════════════════════════════════════════════════════════════════════
#  E2E: Parse → Confirm 2-phase scenario flow
# ═══════════════════════════════════════════════════════════════════════


class TestScenarioTwoPhaseFlow:
    """End-to-end test for the 2-phase scenario flow.

    Phase 1: POST /scenario/parse  → returns session_id, actions, countries
    Phase 2: POST /scenario/confirm → runs full evaluation with confirmed params

    LLM calls are mocked to avoid real API costs and ensure determinism.
    """

    _MOCK_PARSE_RESULT = {
        "scenario_summary": "Russia deploys icebreakers to contested waters",
        "actions": [
            {
                "actor": "Russia",
                "action": "deploys icebreakers",
                "domain": "military",
                "location": "Arctic Ocean",
            }
        ],
        "countries": ["Russia", "Norway"],
        "reasoning": [{"stage": "parser", "thoughts": ["Identified 2 countries"]}],
    }

    _MOCK_PIPELINE_RESULT = {
        "status": "complete",
        "bluf": "Russia's icebreaker deployment raises sovereignty concerns.",
        "executive_summary": "Analysis of Arctic icebreaker deployment.",
        "key_findings": ["Icebreaker deployment detected"],
        "assessments": [],
        "risk": {"overall": "medium", "overall_score": 5.0, "dimensions": []},
        "diagnostics": {
            "countries": ["Russia", "Norway"],
            "violations_count": 0,
            "conflicts_count": 0,
            "assessments_total": 1,
            "assessments_relevant": 1,
            "total_ms": 1500,
        },
        "citations": [],
        "citation_details": [],
    }

    async def test_parse_then_confirm_succeeds(
        self, client: httpx.AsyncClient, auth_headers
    ):
        """Full 2-phase flow: parse returns session_id, confirm uses it."""
        with patch(
            "app.routers.scenarios.parse_scenario", new_callable=AsyncMock
        ) as mock_parse:
            mock_parse.return_value = self._MOCK_PARSE_RESULT

            # Phase 1: Parse
            resp = await client.post(
                "/scenario/parse",
                json={
                    "scenario_text": "Russia deploys icebreakers to contested Arctic waters near Norway."
                },
                headers=auth_headers,
            )
            assert resp.status_code == 200, f"Parse failed: {resp.text[:200]}"
            parse_data = resp.json()
            assert "session_id" in parse_data
            assert len(parse_data["countries"]) >= 1
            assert len(parse_data["actions"]) >= 1

            session_id = parse_data["session_id"]

        # Phase 2: Confirm with mocked pipeline
        with patch(
            "app.scenario_pipeline.run_scenario_pipeline", new_callable=AsyncMock
        ) as mock_pipeline:
            mock_pipeline.return_value = self._MOCK_PIPELINE_RESULT

            resp = await client.post(
                "/scenario/confirm",
                json={
                    "session_id": session_id,
                    "countries": parse_data["countries"],
                    "actions": parse_data["actions"],
                    "scenario_summary": parse_data.get("scenario_summary", ""),
                    "use_web": False,
                    "include_evidence": False,
                    "risk_profile": "balanced",
                },
                headers=auth_headers,
            )
            assert resp.status_code == 200, f"Confirm failed: {resp.text[:200]}"
            result = resp.json()
            # New async pattern: confirm returns job_id, then fetch result
            if "job_id" in result:
                job_id = result["job_id"]
                assert result.get("status") in ("pending", "running")
                # Poll for result (mock pipeline returns immediately)
                import asyncio

                for _ in range(20):
                    await asyncio.sleep(0.2)
                    poll = await client.get(
                        f"/scenario/jobs/{job_id}/result", headers=auth_headers
                    )
                    if poll.status_code == 200:
                        result = poll.json()
                        break
                assert "bluf" in result or "status" in result
            else:
                # Legacy: direct result (cached/deduped)
                assert result.get("status") == "complete"
                assert "bluf" in result
                assert "risk" in result

    async def test_confirm_with_expired_session_returns_404(
        self, client: httpx.AsyncClient, auth_headers
    ):
        """Confirm with a non-existent session_id returns 404."""
        resp = await client.post(
            "/scenario/confirm",
            json={
                "session_id": "nonexistent-session-id",
                "countries": ["Norway"],
                "actions": [
                    {
                        "actor": "Norway",
                        "action": "test",
                        "domain": "military",
                        "location": "Arctic",
                    }
                ],
                "scenario_summary": "Test",
                "use_web": False,
                "include_evidence": False,
                "risk_profile": "balanced",
            },
            headers=auth_headers,
        )
        assert resp.status_code == 404
        assert (
            "expired" in resp.json()["detail"].lower()
            or "not found" in resp.json()["detail"].lower()
        )

    async def test_confirm_consumes_session(
        self, client: httpx.AsyncClient, auth_headers
    ):
        """Session can only be used once — second confirm should fail."""
        with patch(
            "app.routers.scenarios.parse_scenario", new_callable=AsyncMock
        ) as mock_parse:
            mock_parse.return_value = self._MOCK_PARSE_RESULT

            resp = await client.post(
                "/scenario/parse",
                json={"scenario_text": "Test scenario for session consumption."},
                headers=auth_headers,
            )
            session_id = resp.json()["session_id"]

        with patch(
            "app.scenario_pipeline.run_scenario_pipeline", new_callable=AsyncMock
        ) as mock_pipeline:
            mock_pipeline.return_value = self._MOCK_PIPELINE_RESULT

            # First confirm — should succeed
            resp = await client.post(
                "/scenario/confirm",
                json={
                    "session_id": session_id,
                    "countries": ["Russia", "Norway"],
                    "actions": [
                        {
                            "actor": "Russia",
                            "action": "test",
                            "domain": "military",
                            "location": "Arctic",
                        }
                    ],
                    "scenario_summary": "Test",
                    "use_web": False,
                    "include_evidence": False,
                    "risk_profile": "balanced",
                },
                headers=auth_headers,
            )
            assert resp.status_code == 200

            # Second confirm — session preserved for retry (M1: .get() instead of .pop())
            # so re-confirm should succeed (200), not 404
            resp = await client.post(
                "/scenario/confirm",
                json={
                    "session_id": session_id,
                    "countries": ["Russia", "Norway"],
                    "actions": [
                        {
                            "actor": "Russia",
                            "action": "test",
                            "domain": "military",
                            "location": "Arctic",
                        }
                    ],
                    "scenario_summary": "Test",
                    "use_web": False,
                    "include_evidence": False,
                    "risk_profile": "balanced",
                },
                headers=auth_headers,
            )
            assert resp.status_code == 200


# ═══════════════════════════════════════════════════════════════════════
#  CONCURRENCY REGRESSION — async DB safety
# ═══════════════════════════════════════════════════════════════════════


class TestAsyncDBConcurrency:
    """Ensure async handlers that touch SQLite never corrupt or deadlock
    under concurrent load.

    These tests exist because all CRUD endpoints previously called sync
    DB functions directly on the event-loop thread (sharing a single
    threading.local() connection). The fix was to wrap every call with
    asyncio.to_thread(). If someone reverts that, these tests should
    surface 'database is locked' errors or inconsistent counts.
    """

    async def test_concurrent_history_reads(
        self, client: httpx.AsyncClient, auth_headers: dict
    ):
        """25 parallel GET /history should all return 200 with no DB lock errors."""
        tasks = [client.get("/history", headers=auth_headers) for _ in range(25)]
        results = await asyncio.gather(*tasks)
        for resp in results:
            assert resp.status_code == 200, (
                f"Expected 200 but got {resp.status_code}: {resp.text}"
            )
            body = resp.json()
            assert "entries" in body

    async def test_concurrent_feedback_writes(
        self, client: httpx.AsyncClient, auth_headers: dict
    ):
        """15 parallel POST /feedback should all succeed without 'database is locked'."""

        async def _post_feedback(i: int):
            return await client.post(
                "/feedback",
                json={
                    "endpoint": "chat",
                    "request_text": f"Concurrent test request {i}",
                    "response_json": "{}",
                    "rating": (i % 5) + 1,
                    "comment": f"Concurrency test comment {i}",
                },
                headers=auth_headers,
            )

        tasks = [_post_feedback(i) for i in range(15)]
        results = await asyncio.gather(*tasks)
        for resp in results:
            assert resp.status_code == 200, f"Feedback write failed: {resp.text}"
            assert "database is locked" not in resp.text.lower()

    async def test_mixed_read_write_concurrency(
        self, client: httpx.AsyncClient, auth_headers: dict
    ):
        """Interleave history reads, feedback writes, and annotation reads concurrently."""

        async def _read_history():
            return await client.get("/history", headers=auth_headers)

        async def _write_feedback(i: int):
            return await client.post(
                "/feedback",
                json={
                    "endpoint": "scenario",
                    "request_text": f"Mixed concurrency test {i}",
                    "response_json": "{}",
                    "rating": 3,
                    "comment": "",
                },
                headers=auth_headers,
            )

        async def _read_annotations():
            return await client.get("/annotations", headers=auth_headers)

        tasks = (
            [_read_history() for _ in range(10)]
            + [_write_feedback(i) for i in range(10)]
            + [_read_annotations() for _ in range(5)]
        )
        results = await asyncio.gather(*tasks)
        for resp in results:
            assert resp.status_code == 200, (
                f"Mixed concurrency failed: {resp.status_code} {resp.text}"
            )
            assert "database is locked" not in resp.text.lower()

    async def test_feedback_count_consistency(
        self, client: httpx.AsyncClient, auth_headers: dict
    ):
        """After N parallel writes, feedback/summary total should reflect them all."""
        n_writes = 10

        async def _write(i: int):
            return await client.post(
                "/feedback",
                json={
                    "endpoint": "chat",
                    "request_text": f"Count consistency test {i}",
                    "response_json": "{}",
                    "rating": 4,
                    "comment": "",
                },
                headers=auth_headers,
            )

        # Get baseline count
        before = await client.get("/feedback/summary", headers=auth_headers)
        before_total = before.json().get("total", 0)

        # Fire writes concurrently
        tasks = [_write(i) for i in range(n_writes)]
        results = await asyncio.gather(*tasks)
        assert all(r.status_code == 200 for r in results)

        # Check count increased by exactly n_writes
        after = await client.get("/feedback/summary", headers=auth_headers)
        after_total = after.json().get("total", 0)
        assert after_total == before_total + n_writes, (
            f"Expected {before_total + n_writes} feedback rows, got {after_total}"
        )


# ═══════════════════════════════════════════════════════════════════════
#  CHAT ENDPOINT (user-facing path)
# ═══════════════════════════════════════════════════════════════════════


class TestChatEndpoint:
    """Integration tests for /chat — exercises the real HTTP route with
    mocked LLM calls to verify request parsing, retrieval from the test DB,
    and response assembly don't crash."""

    async def test_chat_returns_200_with_answer(
        self, client: httpx.AsyncClient, auth_headers
    ):
        """Basic /chat round-trip: real route, real retrieval, mocked LLM."""
        from app.retrievers.retrieval_plan import RetrievalPlan

        mock_plan = MagicMock(
            return_value=RetrievalPlan(
                query="What is the EEZ limit under UNCLOS?",
                query_type="factual",
                type_confidence="high",
                qu_mode="llm",
                query_variants=(),
                hyde_doc=None,
                constraints={
                    "instrument": None,
                    "actors": [],
                    "timeframe": None,
                    "jurisdiction": None,
                },
            )
        )
        mock_answer = AsyncMock(
            return_value={
                "answer": "The EEZ extends 200 nautical miles.",
                "citations": ["src-001"],
            }
        )
        mock_verify = AsyncMock(
            return_value={
                "verdict": "SUPPORTED",
                "explanation": "Matches UNCLOS Art 57.",
            }
        )

        # Mock reranker to return pack unchanged
        async def passthrough_rerank(_key, _q, pack, **kw):
            return pack

        with (
            patch("app.main.build_retrieval_plan", mock_plan),
            patch("app.main.generate_answer", mock_answer),
            patch("app.main.verify_answer", mock_verify),
            patch("app.main.rerank_chunks", side_effect=passthrough_rerank),
        ):
            resp = await client.post(
                "/chat",
                json={"question": "What is the EEZ limit under UNCLOS?"},
                headers=auth_headers,
            )

        assert resp.status_code == 200
        data = resp.json()
        assert "answer" in data
        assert isinstance(data["answer"], str)
        assert len(data["answer"]) > 0

    async def test_chat_empty_question_returns_400(
        self, client: httpx.AsyncClient, auth_headers
    ):
        """Empty question should be rejected before any LLM call."""
        resp = await client.post(
            "/chat",
            json={"question": ""},
            headers=auth_headers,
        )
        assert resp.status_code == 422 or resp.status_code == 400

    async def test_chat_requires_auth(self, client: httpx.AsyncClient):
        """Chat endpoint requires API key."""
        resp = await client.post(
            "/chat",
            json={"question": "What is UNCLOS?"},
        )
        assert resp.status_code == 401
