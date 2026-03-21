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
        for i in range(0, len(to_embed), batch_size):
            batch = to_embed[i : i + batch_size]

            # Build contextual text for each chunk: [header]\ntext
            texts = []
            for row in batch:
                header = _build_chunk_header(row)
                text = row["text"] or ""
                if header:
                    text_to_embed = f"[{header}]\n{text}"
                else:
                    text_to_embed = text
                texts.append(text_to_embed[:8000])  # OpenAI limit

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
                chunk_id = batch[j]["chunk_id"]
                blob = _float_list_to_blob(emb_data.embedding)
                cur.execute(
                    "INSERT OR REPLACE INTO chunk_embeddings(chunk_id, embedding) VALUES(?, ?)",
                    (chunk_id, blob),
                )
            con.commit()

            total += len(batch)
            # Show header sample for first batch
            if i == 0 and batch:
                sample_header = _build_chunk_header(batch[0])
                print(f"  Sample header: [{sample_header}]")
            print(
                f"  Embedded {total}/{len(to_embed)} ({elapsed:.1f}s for batch of {len(batch)})"
            )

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
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found.")
        raise SystemExit(1)

    if args.objectives_only:
        build_objective_embeddings(CURATED_DB_PATH, args.batch_size)
    else:
        build_embeddings(CURATED_DB_PATH, args.batch_size, force=args.force)
        build_objective_embeddings(CURATED_DB_PATH, args.batch_size)
