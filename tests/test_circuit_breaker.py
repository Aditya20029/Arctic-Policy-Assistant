"""Tests for the LLM circuit breaker in app/llm/client.py."""

import time
import pytest
from unittest.mock import patch
from app.llm.client import (
    _cb_record_success,
    _cb_record_failure,
    _cb_is_open,
    _CB_THRESHOLD,
    _CB_COOLDOWN_S,
)


@pytest.fixture(autouse=True)
def reset_circuit_breaker():
    """Reset circuit breaker state before each test."""
    import app.llm.client as client_mod
    with client_mod._cb_lock:
        client_mod._cb_consecutive_failures = 0
        client_mod._cb_tripped_at = 0.0
    yield
    with client_mod._cb_lock:
        client_mod._cb_consecutive_failures = 0
        client_mod._cb_tripped_at = 0.0


class TestCircuitBreaker:
    def test_initially_closed(self):
        assert not _cb_is_open()

    def test_single_failure_stays_closed(self):
        _cb_record_failure()
        assert not _cb_is_open()

    def test_threshold_failures_trips_breaker(self):
        for _ in range(_CB_THRESHOLD):
            _cb_record_failure()
        assert _cb_is_open()

    def test_success_resets_counter(self):
        for _ in range(_CB_THRESHOLD - 1):
            _cb_record_failure()
        _cb_record_success()
        # Even one more failure shouldn't trip it now
        _cb_record_failure()
        assert not _cb_is_open()

    def test_cooldown_expires(self):
        import app.llm.client as client_mod
        for _ in range(_CB_THRESHOLD):
            _cb_record_failure()
        assert _cb_is_open()

        # Simulate cooldown expiry by backdating trip time
        with client_mod._cb_lock:
            client_mod._cb_tripped_at = time.time() - _CB_COOLDOWN_S - 1
        assert not _cb_is_open()

    def test_threshold_is_five(self):
        assert _CB_THRESHOLD == 5

    def test_cooldown_is_30s(self):
        assert _CB_COOLDOWN_S == 30.0
