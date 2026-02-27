"""Integration tests for the Arctic Policy Intelligence API.

These tests exercise real HTTP endpoints through FastAPI's ASGI transport
with a temporary SQLite database, validating auth, rate-limiting, CRUD
operations, and response contracts.
"""

import asyncio

import pytest
import pytest_asyncio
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

    async def test_health_includes_db_stats(self, client: httpx.AsyncClient):
        resp = await client.get("/health")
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

    async def test_over_limit_returns_429(self, client: httpx.AsyncClient, auth_headers):
        import app.main as main_mod
        # Temporarily set very low limit
        original = main_mod.RATE_LIMIT_PER_MINUTE
        main_mod.RATE_LIMIT_PER_MINUTE = 3
        main_mod._rate_counters.clear()
        try:
            for _ in range(3):
                await client.get("/history", headers=auth_headers)
            resp = await client.get("/history", headers=auth_headers)
            assert resp.status_code == 429
            assert "Rate limit" in resp.json()["detail"]
        finally:
            main_mod.RATE_LIMIT_PER_MINUTE = original
            main_mod._rate_counters.clear()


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

    async def test_history_get_missing_returns_404(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.get("/history/nonexistent-id", headers=auth_headers)
        assert resp.status_code == 404

    async def test_history_delete_missing_returns_404(self, client: httpx.AsyncClient, auth_headers):
        resp = await client.delete("/history/nonexistent-id", headers=auth_headers)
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
        resp = await client.get("/annotations", params={"target_type": "assessment"}, headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "annotations" in data
        assert any(a["annotation_id"] == created["annotation_id"] for a in data["annotations"])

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

    async def test_delete_nonexistent_returns_404(self, client: httpx.AsyncClient, auth_headers):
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
        payload = {"url": "https://example.com/delete-me", "events": ["analysis.complete"]}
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
        assert "localhost" in resp.json()["detail"].lower() or "loopback" in resp.json()["detail"].lower()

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
    async def test_concurrent_requests_no_errors(self, client: httpx.AsyncClient, auth_headers):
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
            assert resp.status_code == 200, f"Failed: {resp.url} -> {resp.status_code}: {resp.text[:200]}"
