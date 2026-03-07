"""
Demo mode: cached scenario results for reliable offline demonstrations.

When DEMO_MODE=true:
  - /scenario/parse and /scenario/confirm check the cache first
  - If a cached result exists, it is returned instantly (no LLM calls)
  - If no cache exists, the pipeline runs normally and the result is saved
  - /health includes demo_mode: true so the frontend can show a badge

Cache is keyed by a hash of the scenario text (normalized).
Files are stored as JSON in DEMO_RUNS_PATH (default: data/demo_runs/).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

from app.config import DEMO_RUNS_PATH

logger = logging.getLogger(__name__)

_demo_dir = Path(DEMO_RUNS_PATH)


def _ensure_dir() -> None:
    _demo_dir.mkdir(parents=True, exist_ok=True)


def _cache_key(scenario_text: str) -> str:
    """Deterministic key from scenario text (lowercased, stripped)."""
    normalized = " ".join(scenario_text.lower().split())
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def _cache_path(key: str, stage: str) -> Path:
    """Path for a cache file: <key>_<stage>.json"""
    return _demo_dir / f"{key}_{stage}.json"


def get_cached_parse(scenario_text: str) -> dict | None:
    """Return cached parse result, or None."""
    key = _cache_key(scenario_text)
    path = _cache_path(key, "parse")
    if path.exists():
        try:
            data = json.loads(path.read_text())
            logger.info(f"DEMO: serving cached parse for key={key}")
            return data
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"DEMO: failed to read parse cache {path}: {e}")
    return None


def save_parse_cache(scenario_text: str, result: dict) -> None:
    """Save a parse result to cache."""
    _ensure_dir()
    key = _cache_key(scenario_text)
    path = _cache_path(key, "parse")
    try:
        path.write_text(json.dumps(result, default=str, indent=2))
        logger.info(f"DEMO: saved parse cache for key={key}")
    except OSError as e:
        logger.warning(f"DEMO: failed to write parse cache: {e}")


def get_cached_confirm(scenario_text: str) -> dict | None:
    """Return cached confirm/analysis result, or None."""
    key = _cache_key(scenario_text)
    path = _cache_path(key, "confirm")
    if path.exists():
        try:
            data = json.loads(path.read_text())
            logger.info(f"DEMO: serving cached confirm for key={key}")
            return data
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"DEMO: failed to read confirm cache {path}: {e}")
    return None


def save_confirm_cache(scenario_text: str, result: dict) -> None:
    """Save a confirm/analysis result to cache."""
    _ensure_dir()
    key = _cache_key(scenario_text)
    path = _cache_path(key, "confirm")
    try:
        path.write_text(json.dumps(result, default=str, indent=2))
        logger.info(f"DEMO: saved confirm cache for key={key}")
    except OSError as e:
        logger.warning(f"DEMO: failed to write confirm cache: {e}")


def list_cached_scenarios() -> list[dict]:
    """List all cached scenario files for diagnostics."""
    if not _demo_dir.exists():
        return []
    entries = []
    seen_keys = set()
    for f in sorted(_demo_dir.glob("*_confirm.json")):
        key = f.stem.replace("_confirm", "")
        if key in seen_keys:
            continue
        seen_keys.add(key)
        try:
            data = json.loads(f.read_text())
            entries.append(
                {
                    "key": key,
                    "scenario_summary": data.get("scenario_summary", "")[:120],
                    "countries": data.get("diagnostics", {}).get("countries", []),
                    "size_kb": round(f.stat().st_size / 1024, 1),
                }
            )
        except Exception:
            entries.append({"key": key, "error": "unreadable"})
    return entries
