"""
Tests for demo mode caching.

Validates:
- Cache key generation is deterministic
- Parse and confirm results can be saved/loaded
- Cache miss returns None
- Cache handles whitespace normalization
"""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Setting DEMO_RUNS_PATH at module level is unreliable: app.demo reads it once
# at import time, and conftest may have already imported app.* by then. Instead
# we monkeypatch app.demo._demo_dir directly via an autouse fixture.

import app.demo as _demo_mod
from app.demo import (
    _cache_key,
    get_cached_parse,
    save_parse_cache,
    get_cached_confirm,
    save_confirm_cache,
    list_cached_scenarios,
)


@pytest.fixture(autouse=True)
def _isolated_demo_dir(monkeypatch):
    tmpdir = Path(tempfile.mkdtemp(prefix="test_demo_runs_"))
    monkeypatch.setenv("DEMO_RUNS_PATH", str(tmpdir))
    monkeypatch.setattr(_demo_mod, "_demo_dir", tmpdir)
    try:
        yield tmpdir
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


class TestCacheKey:
    def test_deterministic(self):
        assert _cache_key("Hello World") == _cache_key("Hello World")

    def test_case_insensitive(self):
        assert _cache_key("Hello World") == _cache_key("hello world")

    def test_whitespace_normalized(self):
        assert _cache_key("Hello   World") == _cache_key("Hello World")
        assert _cache_key("  Hello World  ") == _cache_key("Hello World")

    def test_different_text_different_key(self):
        assert _cache_key("Scenario A") != _cache_key("Scenario B")

    def test_returns_string(self):
        key = _cache_key("test")
        assert isinstance(key, str)
        assert len(key) == 16


class TestParseCache:
    def test_miss_returns_none(self):
        result = get_cached_parse("nonexistent scenario xyz123")
        assert result is None

    def test_save_and_load(self):
        scenario = "Russia closes Northern Sea Route"
        data = {"session_id": "abc123", "countries": ["Russia"], "actions": []}
        save_parse_cache(scenario, data)
        loaded = get_cached_parse(scenario)
        assert loaded is not None
        assert loaded["session_id"] == "abc123"
        assert loaded["countries"] == ["Russia"]

    def test_case_insensitive_lookup(self):
        scenario = "Norway disputes fishing rights"
        save_parse_cache(scenario, {"session_id": "xyz"})
        loaded = get_cached_parse("NORWAY DISPUTES FISHING RIGHTS")
        assert loaded is not None
        assert loaded["session_id"] == "xyz"


class TestConfirmCache:
    def test_miss_returns_none(self):
        result = get_cached_confirm("nonexistent confirm xyz789")
        assert result is None

    def test_save_and_load(self):
        scenario = "Canada claims Northwest Passage"
        data = {
            "scenario_summary": "Canada NW Passage",
            "status": "complete",
            "diagnostics": {"countries": ["Canada"]},
        }
        save_confirm_cache(scenario, data)
        loaded = get_cached_confirm(scenario)
        assert loaded is not None
        assert loaded["status"] == "complete"
        assert loaded["diagnostics"]["countries"] == ["Canada"]


class TestListCached:
    def test_lists_saved_scenarios(self):
        # Save a confirm cache entry
        save_confirm_cache(
            "Denmark Greenland minerals",
            {
                "scenario_summary": "Greenland rare earth dispute",
                "diagnostics": {"countries": ["Denmark"]},
            },
        )
        entries = list_cached_scenarios()
        assert len(entries) >= 1
        summaries = [e.get("scenario_summary", "") for e in entries]
        assert any("Greenland" in s for s in summaries)
