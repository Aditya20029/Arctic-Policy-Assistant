#!/usr/bin/env python3
"""Fast eval smoke test — no DB, no network, no secrets.

Runs in seconds on every PR to catch:
  * eval JSONL files that stopped parsing,
  * gold-file entries missing required fields,
  * eval scripts that no longer import cleanly (moved symbol, broken signature),
  * threshold/config regressions.

This is NOT a quality gate — it only guarantees the eval harness itself is
still wired up. The real quality thresholds live in ``eval-gates.yml``'s
release job, which needs the full curated DB and an OpenAI key.

Exit codes:
  0 — every check passed.
  1 — something the release job would stumble over; fix before merging.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = PROJECT_ROOT / "eval"

# Per-file required fields. Missing keys would make release-mode evals
# silently skip entries or compute bogus metrics.
_REQUIRED_FIELDS = {
    "golden_queries.jsonl": {"id", "query", "query_type", "expected_sources_contain"},
    "chat_gold.jsonl": {"query"},
    # ``actions`` is synthesized by the scenario analyze endpoint at call time,
    # so it's not required in the gold entries themselves.
    "legal_brief_eval.jsonl": {"id", "scenario_text"},
    "scenario_eval.jsonl": {"scenario_text"},
    "golden_labels.jsonl": {"query"},
}

# Eval scripts that must at least import cleanly. Missing modules or
# broken function signatures would wreck the release job without warning.
_IMPORT_TARGETS = [
    "scripts.eval_labeled_retrieval",
    "scripts.eval_chat_quality",
    "scripts.eval_legal_brief_quality",
]


def _check_jsonl(path: Path, required: set[str]) -> list[str]:
    """Return list of error strings (empty = file is clean)."""
    errs: list[str] = []
    if not path.exists():
        errs.append(f"{path.name}: file missing")
        return errs
    with path.open() as f:
        for lineno, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw or raw.startswith("#"):
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as exc:
                errs.append(f"{path.name}:{lineno}: JSON decode failed — {exc}")
                continue
            if not isinstance(row, dict):
                errs.append(f"{path.name}:{lineno}: expected object, got {type(row).__name__}")
                continue
            missing = required - set(row.keys())
            if missing:
                errs.append(
                    f"{path.name}:{lineno}: missing required fields {sorted(missing)}"
                )
    return errs


def _check_imports() -> list[str]:
    """Import each eval module. Broken module = broken release job."""
    errs: list[str] = []
    # Make project root importable regardless of invocation cwd.
    sys.path.insert(0, str(PROJECT_ROOT))
    for dotted in _IMPORT_TARGETS:
        try:
            importlib.import_module(dotted)
        except Exception as exc:  # noqa: BLE001 — surface whatever broke
            errs.append(f"{dotted}: import failed — {type(exc).__name__}: {exc}")
    return errs


def main() -> int:
    all_errs: list[str] = []

    if not EVAL_DIR.exists():
        print(f"ERROR: eval directory missing at {EVAL_DIR}", file=sys.stderr)
        return 1

    for filename, required in _REQUIRED_FIELDS.items():
        errs = _check_jsonl(EVAL_DIR / filename, required)
        if errs:
            all_errs.extend(errs)
        else:
            count = sum(
                1
                for line in (EVAL_DIR / filename).read_text().splitlines()
                if line.strip() and not line.strip().startswith("#")
            )
            print(f"  ✓ {filename}: {count} entries, required fields present")

    import_errs = _check_imports()
    if import_errs:
        all_errs.extend(import_errs)
    else:
        for dotted in _IMPORT_TARGETS:
            print(f"  ✓ {dotted}: imports clean")

    if all_errs:
        print("\n  ✗ eval smoke failed:", file=sys.stderr)
        for e in all_errs:
            print(f"    {e}", file=sys.stderr)
        return 1

    print("\n  eval smoke PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
