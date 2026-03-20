"""
Full ingestion pipeline orchestrator.

Runs all pipeline stages in order:
  0. DB init        — create tables if DB doesn't exist
  1. Country backfill — populate sources.country from metadata
  2. Web ingest     — fetch and chunk all URLs from source_registry.csv
  3. Local ingest   — parse PDFs/DOCX/TXT from data/docx/
  4. Embeddings     — generate text-embedding-3-small for all new chunks
  5. Objectives     — heuristic extraction of country objectives

Usage:
    python scripts/full_ingest.py                 # incremental (skip existing)
    python scripts/full_ingest.py --full          # re-ingest everything
    python scripts/full_ingest.py --skip-embed    # skip embeddings step (fast re-index)
    python scripts/full_ingest.py --skip-obj      # skip objectives rebuild
    python scripts/full_ingest.py --local-dir /path/to/docs
"""

import argparse
import os
import subprocess
import sys
import time

# Resolve project root regardless of cwd
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

PYTHON = sys.executable


def _run(label: str, args: list[str], *, cwd: str = _ROOT) -> bool:
    """Run a subprocess step, stream output, return True on success."""
    print(f"\n{'=' * 60}")
    print(f"  STEP: {label}")
    print(f"{'=' * 60}")
    t0 = time.time()
    result = subprocess.run(
        [PYTHON] + args,
        cwd=cwd,
    )
    elapsed = time.time() - t0
    status = "OK" if result.returncode == 0 else f"FAILED (exit {result.returncode})"
    print(f"  [{label}] {status} in {elapsed:.1f}s")
    return result.returncode == 0


def main():
    parser = argparse.ArgumentParser(
        description="Full Arctic Policy Engine ingestion pipeline",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Re-ingest all sources even if already in DB (default: incremental)",
    )
    parser.add_argument(
        "--skip-embed",
        action="store_true",
        help="Skip the embedding generation step",
    )
    parser.add_argument(
        "--skip-obj",
        action="store_true",
        help="Skip the objectives rebuild step",
    )
    parser.add_argument(
        "--local-dir",
        default=None,
        help="Override local files directory (default: data/docx/)",
    )
    parser.add_argument(
        "--migrate-only",
        action="store_true",
        help="Run schema migration + country backfill only, then exit",
    )
    args = parser.parse_args()

    t_start = time.time()
    failures: list[str] = []

    # ── Step 0: DB init ──────────────────────────────────────────────────────
    db_path = os.path.join(_ROOT, "data", "curated.db")
    if not os.path.exists(db_path):
        ok = _run("DB Init", ["scripts/init_db.py"])
        if not ok:
            failures.append("DB Init")
            _summary(t_start, failures)
            sys.exit(1)
    else:
        print(f"\n  DB exists at {db_path} — skipping init")

    # ── Step 1: Country backfill ────────────────────────────────────────────
    # Schema columns are added by init_db.py; backfill populates them.
    ok = _run("Country Backfill", ["scripts/backfill_country.py"])
    if not ok:
        failures.append("Country Backfill")
    if args.migrate_only:
        _summary(t_start, failures)
        sys.exit(0 if not failures else 1)

    # ── Step 2: Curated web ingest ───────────────────────────────────────────
    ingest_args = ["scripts/ingest_curated.py"]
    if args.full:
        ingest_args.append("--full")
    ok = _run("Curated Web Ingest", ingest_args)
    if not ok:
        failures.append("Curated Web Ingest")

    # ── Step 3: Local file ingest ────────────────────────────────────────────
    local_args = ["scripts/ingest_local_files.py"]
    if args.full:
        local_args.append("--full")
    if args.local_dir:
        local_args += ["--dir", args.local_dir]
    ok = _run("Local File Ingest", local_args)
    if not ok:
        failures.append("Local File Ingest")

    # ── Step 4: Embeddings ───────────────────────────────────────────────────
    if not args.skip_embed:
        ok = _run(
            "Build Embeddings", ["scripts/build_embeddings.py", "--batch-size", "100"]
        )
        if not ok:
            failures.append("Build Embeddings")
    else:
        print("\n  Skipping embeddings (--skip-embed)")

    # ── Step 5: Objectives ───────────────────────────────────────────────────
    if not args.skip_obj:
        ok = _run(
            "Build Objectives", ["scripts/build_objectives.py", "--mode", "heuristic"]
        )
        if not ok:
            failures.append("Build Objectives")
    else:
        print("\n  Skipping objectives (--skip-obj)")

    _summary(t_start, failures)
    sys.exit(0 if not failures else 1)


def _summary(t_start: float, failures: list[str]) -> None:
    elapsed = time.time() - t_start
    print(f"\n{'=' * 60}")
    print(f"  PIPELINE COMPLETE  ({elapsed:.1f}s total)")
    if failures:
        print(f"  FAILED STEPS: {', '.join(failures)}")
    else:
        print("  All steps succeeded.")
    print(f"{'=' * 60}\n")


if __name__ == "__main__":
    main()
