"""
Generate embeddings for all chunks using OpenAI text-embedding-3-small.
Stores embeddings as numpy arrays in chunk_embeddings table.

Usage:
    python scripts/build_embeddings.py [--batch-size 100]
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
    return struct.pack(f'{len(floats)}f', *floats)


def _blob_to_float_list(blob: bytes) -> list[float]:
    """Unpack a binary blob into a list of floats."""
    n = len(blob) // 4
    return list(struct.unpack(f'{n}f', blob))


def build_embeddings(db_path: str, batch_size: int = 100):
    client = OpenAI(api_key=OPENAI_API_KEY)
    con = sqlite3.connect(db_path)
    try:
        con.row_factory = sqlite3.Row

        # Get all chunks that don't have embeddings yet
        existing = {r[0] for r in con.execute("SELECT chunk_id FROM chunk_embeddings").fetchall()}
        all_chunks = con.execute("SELECT chunk_id, text FROM chunks").fetchall()
        to_embed = [(r["chunk_id"], r["text"]) for r in all_chunks if r["chunk_id"] not in existing]

        print(f"Chunks: {len(all_chunks)} total, {len(existing)} already embedded, {len(to_embed)} to process")

        if not to_embed:
            print("All chunks already have embeddings.")
            return

        total = 0
        for i in range(0, len(to_embed), batch_size):
            batch = to_embed[i:i + batch_size]
            texts = [text[:8000] for _, text in batch]  # OpenAI limit

            t0 = time.time()
            resp = client.embeddings.create(model=EMBED_MODEL, input=texts)
            elapsed = time.time() - t0

            # Guard against API returning fewer embeddings than inputs (content filtering)
            if len(resp.data) != len(texts):
                print(f"  WARNING: API returned {len(resp.data)} embeddings for {len(texts)} inputs — skipping batch")
                continue

            cur = con.cursor()
            for j, emb_data in enumerate(resp.data):
                chunk_id = batch[j][0]
                blob = _float_list_to_blob(emb_data.embedding)
                cur.execute(
                    "INSERT OR REPLACE INTO chunk_embeddings(chunk_id, embedding) VALUES(?, ?)",
                    (chunk_id, blob),
                )
            con.commit()

            total += len(batch)
            print(f"  Embedded {total}/{len(to_embed)} ({elapsed:.1f}s for batch of {len(batch)})")

        # Update ingestion metadata
        con.execute(
            "INSERT OR REPLACE INTO ingestion_meta(key, value) VALUES(?, ?)",
            ("last_embedding_build", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        )
        con.commit()
        print(f"\nDone: {total} embeddings generated ({EMBED_MODEL})")
    finally:
        con.close()


def build_objective_embeddings(db_path: str, batch_size: int = 100):
    """Build embeddings for objectives (semantic objective retrieval)."""
    client = OpenAI(api_key=OPENAI_API_KEY)
    con = sqlite3.connect(db_path)
    try:
        con.row_factory = sqlite3.Row

        # Ensure table exists
        con.execute("CREATE TABLE IF NOT EXISTS objective_embeddings(objective_id TEXT PRIMARY KEY, embedding BLOB)")

        existing = {r[0] for r in con.execute("SELECT objective_id FROM objective_embeddings").fetchall()}
        all_objs = con.execute("SELECT objective_id, objective_text FROM objectives").fetchall()
        to_embed = [(r["objective_id"], r["objective_text"]) for r in all_objs if r["objective_id"] not in existing and r["objective_text"]]

        print(f"Objectives: {len(all_objs)} total, {len(existing)} already embedded, {len(to_embed)} to process")

        if not to_embed:
            print("All objectives already have embeddings.")
            return

        total = 0
        for i in range(0, len(to_embed), batch_size):
            batch = to_embed[i:i + batch_size]
            texts = [text[:8000] for _, text in batch]

            t0 = time.time()
            resp = client.embeddings.create(model=EMBED_MODEL, input=texts)
            elapsed = time.time() - t0

            # Guard against API returning fewer embeddings than inputs (content filtering)
            if len(resp.data) != len(texts):
                print(f"  WARNING: API returned {len(resp.data)} embeddings for {len(texts)} inputs — skipping batch")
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
            print(f"  Embedded {total}/{len(to_embed)} ({elapsed:.1f}s for batch of {len(batch)})")

        print(f"\nDone: {total} objective embeddings generated ({EMBED_MODEL})")
    finally:
        con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build chunk embeddings")
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--objectives-only", action="store_true", help="Only build objective embeddings")
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found.")
        raise SystemExit(1)

    if args.objectives_only:
        build_objective_embeddings(CURATED_DB_PATH, args.batch_size)
    else:
        build_embeddings(CURATED_DB_PATH, args.batch_size)
        build_objective_embeddings(CURATED_DB_PATH, args.batch_size)
