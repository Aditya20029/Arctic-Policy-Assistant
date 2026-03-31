"""Tests for the LLM circuit breaker in app/llm/client.py."""

import time
import pytest
from app.llm.client import (
    _cb_record_success,
    _cb_record_failure,
    _cb_is_open,
    _reset_circuit_breakers,
    _CB_THRESHOLD,
    _CB_COOLDOWN_S,
    _cb_states,
    _cb_lock,
)

_TEST_SCOPE = "test:circuit_breaker"


@pytest.fixture(autouse=True)
def reset_circuit_breaker():
    """Reset circuit breaker state before each test."""
    _reset_circuit_breakers()
    yield
    _reset_circuit_breakers()


class TestCircuitBreaker:
    def test_initially_closed(self):
        is_open, _ = _cb_is_open(_TEST_SCOPE)
        assert not is_open

    def test_single_failure_stays_closed(self):
        _cb_record_failure(_TEST_SCOPE)
        is_open, _ = _cb_is_open(_TEST_SCOPE)
        assert not is_open

    def test_threshold_failures_trips_breaker(self):
        for _ in range(_CB_THRESHOLD):
            _cb_record_failure(_TEST_SCOPE)
        is_open, _ = _cb_is_open(_TEST_SCOPE)
        assert is_open

    def test_success_resets_counter(self):
        for _ in range(_CB_THRESHOLD - 1):
            _cb_record_failure(_TEST_SCOPE)
        _cb_record_success(_TEST_SCOPE)
        # Even one more failure shouldn't trip it now
        _cb_record_failure(_TEST_SCOPE)
        is_open, _ = _cb_is_open(_TEST_SCOPE)
        assert not is_open

    def test_cooldown_expires(self):
        for _ in range(_CB_THRESHOLD):
            _cb_record_failure(_TEST_SCOPE)
        is_open, _ = _cb_is_open(_TEST_SCOPE)
        assert is_open

        # Simulate cooldown expiry by backdating trip time
        with _cb_lock:
            _cb_states[_TEST_SCOPE].tripped_at = time.time() - _CB_COOLDOWN_S - 1
        is_open, _ = _cb_is_open(_TEST_SCOPE)
        assert not is_open

    def test_threshold_is_five(self):
        assert _CB_THRESHOLD == 5

    def test_cooldown_is_30s(self):
        assert _CB_COOLDOWN_S == 30.0

    def test_scopes_are_independent(self):
        """Different scope keys have independent failure counters."""
        scope_a = "test:scope_a"
        scope_b = "test:scope_b"
        for _ in range(_CB_THRESHOLD):
            _cb_record_failure(scope_a)
        is_open_a, _ = _cb_is_open(scope_a)
        is_open_b, _ = _cb_is_open(scope_b)
        assert is_open_a
        assert not is_open_b

    def test_is_open_returns_failure_count(self):
        """_cb_is_open returns the current consecutive failure count."""
        _cb_record_failure(_TEST_SCOPE)
        _cb_record_failure(_TEST_SCOPE)
        _, count = _cb_is_open(_TEST_SCOPE)
        assert count == 2

    def test_reset_clears_specific_scope(self):
        """_reset_circuit_breakers with scope_key only clears that scope."""
        scope_a = "test:reset_a"
        scope_b = "test:reset_b"
        _cb_record_failure(scope_a)
        _cb_record_failure(scope_b)
        _reset_circuit_breakers(scope_a)
        _, count_a = _cb_is_open(scope_a)
        _, count_b = _cb_is_open(scope_b)
        assert count_a == 0
        assert count_b == 1
