#!/usr/bin/env python3
"""Build + write the artifact manifest for a curated DB.

Called after ``ingest_curated.py`` and ``build_embeddings.py`` finish,
so the runtime has a pinned reference to compare against at startup.

Usage::

    python scripts/build_artifact_manifest.py
    python scripts/build_artifact_manifest.py --db-path data/curated.db
    python scripts/build_artifact_manifest.py --skip-hash   # fast; counts only

Writes ``<db-path>.manifest.json`` atomically via ``os.replace`` so a
half-written manifest can never be read by the runtime.

Exit codes:
  0 — manifest written
  1 — DB missing / unreadable (manifest not written)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.ingestion.manifest import (  # noqa: E402
    build_artifact_manifest,
    write_manifest,
)


def main() -> int:
    p = argparse.ArgumentParser(
        description="Build + write artifact manifest for curated DB"
    )
    p.add_argument(
        "--db-path",
        default="data/curated.db",
        help="Path to curated SQLite DB (default: data/curated.db)",
    )
    p.add_argument(
        "--skip-hash",
        action="store_true",
        help="Skip full-file SHA-256 (fast, but loses tamper detection)",
    )
    args = p.parse_args()

    manifest = build_artifact_manifest(args.db_path, include_hash=not args.skip_hash)
    if manifest.get("status") != "ok":
        print(
            f"ERROR: cannot build manifest — status={manifest.get('status')!r} "
            f"reason={manifest.get('reason')!r}",
            file=sys.stderr,
        )
        return 1

    out = write_manifest(args.db_path, manifest)
    # Small human summary; machine-readable content is in the manifest
    # file itself.
    print(f"Wrote manifest: {out}")
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
