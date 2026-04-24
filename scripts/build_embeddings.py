"""
Generate embeddings for all chunks using OpenAI text-embedding-3-small.
Stores embeddings as numpy arrays in chunk_embeddings table.

Uses Contextual Chunk Headers (CCH): prepends document context
(source title, section path, heading) to each chunk before embedding.
This improves retrieval quality by ~67% (Anthropic research).

Usage:
    python scripts/build_embeddings.py [--batch-size 100]
    python scripts/build_embeddings.py --force   # re-embed all chunks (required after CCH change)
"""

import argparse
import os
import sys
import sqlite3
import struct
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from openai import OpenAI
from app.config import OPENAI_API_KEY, CURATED_DB_PATH

EMBED_MODEL = "text-embedding-3-small"
EMBED_DIM = 1536


def _float_list_to_blob(floats: list[float]) -> bytes:
    """Pack a list of floats into a compact binary blob."""
    return struct.pack(f"{len(floats)}f", *floats)


def _blob_to_float_list(blob: bytes) -> list[float]:
    """Unpack a binary blob into a list of floats."""
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def _build_chunk_header(row) -> str:
    """Build a contextual header from document metadata.

    Prepends source title, section path, and heading to give the embedding
    model document-level context for each chunk (Contextual Chunk Headers).
    """
    parts = []
    # Prefer parent-level metadata (more structured), fall back to chunk-level
    title = row["source_title"]
    section = row["parent_section_path"] or row["chunk_section_path"]
    heading = row["parent_heading"] or row["chunk_heading"]
    if title:
        parts.append(str(title))
    if section:
        parts.append(str(section))
    if heading:
        parts.append(str(heading))
    return " | ".join(parts)


def build_embeddings(db_path: str, batch_size: int = 100, force: bool = False):
    client = OpenAI(api_key=OPENAI_API_KEY)
    con = sqlite3.connect(db_path)
    try:
        con.row_factory = sqlite3.Row

        # Get all chunks with contextual metadata (CCH)
        all_chunks = con.execute(
            """
            SELECT c.chunk_id, c.text,
                   c.heading AS chunk_heading, c.section_path AS chunk_section_path,
                   p.heading AS parent_heading, p.section_path AS parent_section_path,
                   s.title AS source_title
            FROM chunks c
            LEFT JOIN parent_chunks p ON c.parent_chunk_id = p.chunk_id
            LEFT JOIN sources s ON c.source_id = s.source_id
        """
        ).fetchall()

        if force:
            # Force re-embed: delete all existing embeddings
            con.execute("DELETE FROM chunk_embeddings")
            con.commit()
            print("Force mode: deleted all existing embeddings")
            existing = set()
        else:
            existing = {
                r[0]
                for r in con.execute("SELECT chunk_id FROM chunk_embeddings").fetchall()
            }

        to_embed = [r for r in all_chunks if r["chunk_id"] not in existing]

        print(
            f"Chunks: {len(all_chunks)} total, {len(existing)} already embedded, {len(to_embed)} to process"
        )
        print("Using Contextual Chunk Headers (CCH) for embedding enrichment")

        if not to_embed:
            print("All chunks already have embeddings.")
            return

        total = 0
        total_tokens = 0
        dropped_ids: list[str] = []  # track chunks we failed to embed so we can retry singly

        def _embed_batch(batch_rows) -> tuple[list, float]:
            texts = []
            for row in batch_rows:
                header = _build_chunk_header(row)
                text = row["text"] or ""
                text_to_embed = f"[{header}]\n{text}" if header else text
                texts.append(text_to_embed[:8000])  # OpenAI input limit
            t0 = time.time()
            resp = client.embeddings.create(model=EMBED_MODEL, input=texts)
            return resp, time.time() - t0

        for i in range(0, len(to_embed), batch_size):
            batch = to_embed[i : i + batch_size]

            try:
                resp, elapsed = _embed_batch(batch)
            except Exception as e:
                print(f"  WARNING: batch {i} failed ({e}); retrying per-chunk")
                resp = None
                elapsed = 0.0

            # If the API returned fewer embeddings than inputs (content
            # filtering / partial failure) OR the whole batch raised,
            # fall back to embedding each chunk individually so we can
            # record exactly which chunk_ids failed instead of silently
            # dropping the full batch of N items.
            usable = False
            if resp is not None and len(resp.data) == len(batch):
                usable = True

            cur = con.cursor()
            if usable:
                for j, emb_data in enumerate(resp.data):
                    chunk_id = batch[j]["chunk_id"]
                    blob = _float_list_to_blob(emb_data.embedding)
                    cur.execute(
                        "INSERT OR REPLACE INTO chunk_embeddings(chunk_id, embedding) VALUES(?, ?)",
                        (chunk_id, blob),
                    )
                if getattr(resp, "usage", None):
                    total_tokens += int(getattr(resp.usage, "total_tokens", 0) or 0)
            else:
                # Bisect retry: recursively split the failing batch in half
                # until the bad chunk(s) are isolated in batches of size 1.
                # For one poison-pill chunk in a batch of 100 this costs
                # ~log2(100) ≈ 7 API calls instead of 100 per-chunk calls.
                # A batch with K bad chunks spread across it takes up to
                # K * log2(N) calls in the worst case — still far better
                # than the old O(N) strategy.
                mid = len(batch) // 2
                worklist = [batch[mid:], batch[:mid]]
                while worklist:
                    sub = worklist.pop()
                    if not sub:
                        continue
                    try:
                        r_sub, _ = _embed_batch(sub)
                    except Exception as sub_exc:
                        r_sub = None
                        if len(sub) == 1:
                            print(
                                f"    drop chunk_id={sub[0]['chunk_id']}: {sub_exc}"
                            )
                    if r_sub is not None and len(r_sub.data) == len(sub):
                        for j, emb_data in enumerate(r_sub.data):
                            cur.execute(
                                "INSERT OR REPLACE INTO chunk_embeddings(chunk_id, embedding) VALUES(?, ?)",
                                (sub[j]["chunk_id"], _float_list_to_blob(emb_data.embedding)),
                            )
                        if getattr(r_sub, "usage", None):
                            total_tokens += int(
                                getattr(r_sub.usage, "total_tokens", 0) or 0
                            )
                    elif len(sub) == 1:
                        dropped_ids.append(sub[0]["chunk_id"])
                    else:
                        m = len(sub) // 2
                        worklist.append(sub[m:])
                        worklist.append(sub[:m])
            con.commit()

            total += len(batch)
            if i == 0 and batch:
                sample_header = _build_chunk_header(batch[0])
                print(f"  Sample header: [{sample_header}]")
            print(
                f"  Embedded {total}/{len(to_embed)} ({elapsed:.1f}s for batch of {len(batch)})"
            )

        if dropped_ids:
            # Persist the drop list so ops can reconcile later. This used to
            # be silently lost at the warning-and-continue path.
            drop_path = os.path.join(
                os.path.dirname(db_path) or ".", "embedding_drops.log"
            )
            with open(drop_path, "a", encoding="utf-8") as fh:
                for cid in dropped_ids:
                    fh.write(f"{int(time.time())}\t{cid}\n")
            print(
                f"  WARNING: {len(dropped_ids)} chunks failed to embed; see {drop_path}"
            )
        if total_tokens:
            print(f"  Embedding tokens used: {total_tokens:,}")

        # Update ingestion metadata — track model + dimensions for staleness detection
        _meta_pairs = [
            (
                "last_embedding_build",
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            ),
            ("embedding_cch_enabled", "true"),
            ("embedding_model", EMBED_MODEL),
            ("embedding_dim", str(EMBED_DIM)),
        ]
        for k, v in _meta_pairs:
            con.execute(
                "INSERT OR REPLACE INTO ingestion_meta(key, value) VALUES(?, ?)",
                (k, v),
            )
        con.commit()
        print(
            f"\nDone: {total} embeddings generated ({EMBED_MODEL}, dim={EMBED_DIM}) with CCH headers"
        )
    finally:
        con.close()


def build_objective_embeddings(db_path: str, batch_size: int = 100):
    """Build embeddings for objectives (semantic objective retrieval)."""
    client = OpenAI(api_key=OPENAI_API_KEY)
    con = sqlite3.connect(db_path)
    try:
        con.row_factory = sqlite3.Row

        # Ensure table exists
        con.execute(
            "CREATE TABLE IF NOT EXISTS objective_embeddings(objective_id TEXT PRIMARY KEY, embedding BLOB)"
        )

        existing = {
            r[0]
            for r in con.execute(
                "SELECT objective_id FROM objective_embeddings"
            ).fetchall()
        }
        all_objs = con.execute(
            "SELECT objective_id, objective_text FROM objectives"
        ).fetchall()
        to_embed = [
            (r["objective_id"], r["objective_text"])
            for r in all_objs
            if r["objective_id"] not in existing and r["objective_text"]
        ]

        print(
            f"Objectives: {len(all_objs)} total, {len(existing)} already embedded, {len(to_embed)} to process"
        )

        if not to_embed:
            print("All objectives already have embeddings.")
            return

        total = 0
        for i in range(0, len(to_embed), batch_size):
            batch = to_embed[i : i + batch_size]
            texts = [text[:8000] for _, text in batch]

            t0 = time.time()
            resp = client.embeddings.create(model=EMBED_MODEL, input=texts)
            elapsed = time.time() - t0

            # Guard against API returning fewer embeddings than inputs (content filtering)
            if len(resp.data) != len(texts):
                print(
                    f"  WARNING: API returned {len(resp.data)} embeddings for {len(texts)} inputs — skipping batch"
                )
                continue

            cur = con.cursor()
            for j, emb_data in enumerate(resp.data):
                oid = batch[j][0]
                blob = _float_list_to_blob(emb_data.embedding)
                cur.execute(
                    "INSERT OR REPLACE INTO objective_embeddings(objective_id, embedding) VALUES(?, ?)",
                    (oid, blob),
                )
            con.commit()

            total += len(batch)
            print(
                f"  Embedded {total}/{len(to_embed)} ({elapsed:.1f}s for batch of {len(batch)})"
            )

        print(f"\nDone: {total} objective embeddings generated ({EMBED_MODEL})")
    finally:
        con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build chunk embeddings with Contextual Chunk Headers (CCH)"
    )
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument(
        "--objectives-only", action="store_true", help="Only build objective embeddings"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-embed all chunks (required after CCH change)",
    )
    parser.add_argument(
        "--skip-manifest-hash",
        action="store_true",
        help=(
            "Skip full-file SHA-256 when refreshing the artifact manifest. "
            "Always run a full build before prod deploy."
        ),
    )
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found.")
        raise SystemExit(1)

    if args.objectives_only:
        build_objective_embeddings(CURATED_DB_PATH, args.batch_size)
    else:
        build_embeddings(CURATED_DB_PATH, args.batch_size, force=args.force)
        build_objective_embeddings(CURATED_DB_PATH, args.batch_size)

    # Refresh the artifact manifest so the new embedding counts + meta
    # are pinned for the runtime's readiness probe. Missing helpers
    # degrade to a WARN rather than failing the embed run.
    try:
        from app.ingestion.manifest import (
            build_artifact_manifest,
            write_manifest,
        )

        manifest = build_artifact_manifest(
            CURATED_DB_PATH, include_hash=not args.skip_manifest_hash
        )
        if manifest.get("status") == "ok":
            out = write_manifest(CURATED_DB_PATH, manifest)
            print(
                f"\nArtifact manifest refreshed: {out}\n"
                f"  sources={manifest.get('sources')}  "
                f"chunks={manifest.get('chunks')}  "
                f"embeddings={manifest.get('embeddings')}"
            )
        else:
            print(
                f"WARN: cannot refresh manifest — status={manifest.get('status')!r}"
            )
    except ImportError as exc:
        print(f"WARN: manifest writer unavailable ({exc})")
