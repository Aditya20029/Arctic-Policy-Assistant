"""Phase 4 — eval gate smoke tests.

These guard the PR-mode gate itself: the smoke script has to reject a broken
gold file and broken eval script. Without these tests, a regression in the
smoke script would silently start allowing bad gold data through.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SMOKE = PROJECT_ROOT / "scripts" / "eval_smoke.py"


def _run_smoke(cwd: Path) -> subprocess.CompletedProcess:
    """Run the smoke script from ``cwd`` (expected to contain eval/ + scripts/)."""
    return subprocess.run(
        [sys.executable, str(SMOKE)],
        cwd=cwd,
        capture_output=True,
        text=True,
    )


def test_smoke_passes_on_committed_gold_files():
    """Committed repo state must pass the smoke script — otherwise every PR
    would be red and the gate is effectively disabled."""
    proc = _run_smoke(PROJECT_ROOT)
    assert proc.returncode == 0, (
        f"eval smoke failed on HEAD:\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "eval smoke PASSED" in proc.stdout


def _load_smoke_module():
    """Import eval_smoke as a module for direct-call testing.

    This avoids subprocessing with a fake project root — the app config
    layer validates paths against the project root and would reject any
    tempdir-based fake layout.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location("eval_smoke_under_test", SMOKE)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_smoke_check_jsonl_flags_broken_json():
    """The JSONL check must surface a decode error, not silently skip it."""
    mod = _load_smoke_module()
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "broken.jsonl"
        p.write_text('{"id":"x","query":"ok"}\n{broken json\n')
        errs = mod._check_jsonl(p, required={"id", "query"})
        joined = "\n".join(errs)
        assert "JSON decode failed" in joined


def test_smoke_check_jsonl_flags_missing_field():
    """Entries missing a required field must be reported with field name +
    line number so a reviewer can fix it in one jump."""
    mod = _load_smoke_module()
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "short.jsonl"
        p.write_text(
            '{"id":"GQ-01","query":"ok"}\n'   # clean
            '{"notes":"forgot fields"}\n'      # missing id + query
        )
        errs = mod._check_jsonl(p, required={"id", "query"})
        assert len(errs) == 1
        assert "missing required fields" in errs[0]
        assert "short.jsonl:2" in errs[0]


def test_smoke_check_jsonl_reports_missing_file():
    mod = _load_smoke_module()
    errs = mod._check_jsonl(Path("/definitely/nope.jsonl"), required={"id"})
    assert any("file missing" in e for e in errs)


def test_smoke_reports_counts_on_success():
    """Smoke output must include per-file counts so reviewers can eyeball
    gold-set growth without opening each file."""
    proc = _run_smoke(PROJECT_ROOT)
    assert proc.returncode == 0
    # Committed counts — will stay stable unless the gold sets change.
    assert "golden_queries.jsonl: 35 entries" in proc.stdout
    assert "chat_gold.jsonl: 20 entries" in proc.stdout
    assert "legal_brief_eval.jsonl: 50 entries" in proc.stdout


# ── Workflow file sanity checks ─────────────────────────────────────


def test_eval_gates_workflow_exists_and_parses():
    """Guard the CI config itself: the workflow must be present and parse as YAML."""
    yaml = pytest.importorskip("yaml")
    wf = PROJECT_ROOT / ".github" / "workflows" / "eval-gates.yml"
    assert wf.exists(), "eval-gates.yml workflow is missing"
    # Safe-load: we don't execute any of the workflow's Python/bash.
    parsed = yaml.safe_load(wf.read_text())
    # GitHub Actions requires these top-level sections. Note: YAML parses
    # the ``on:`` key as boolean True in some dialects — accept either.
    assert "name" in parsed
    trigger_key = "on" if "on" in parsed else True
    assert trigger_key in parsed
    assert "jobs" in parsed
    assert "smoke" in parsed["jobs"]
    assert "release" in parsed["jobs"]
    # The release job must be secret-gated — check that guard step exists.
    steps = parsed["jobs"]["release"].get("steps", [])
    joined = json.dumps(steps)
    assert "OPENAI_API_KEY" in joined and "CURATED_DB_URL" in joined
    assert "missing" in joined.lower() or "exit 1" in joined
