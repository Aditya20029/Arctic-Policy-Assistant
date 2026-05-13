"""
Remove near-duplicate chunks from the curated DB.
Uses SHA-256 hash of normalized text to detect exact duplicates,
and Jaccard similarity of word sets to detect near-duplicates.

Usage:
    python scripts/dedup_chunks.py [--threshold 0.85]
"""

import argparse
import hashlib
import logging
import os
import sqlite3
import sys

log = logging.getLogger(__name__)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def _word_set(text: str) -> set[str]:
    return set(text.lower().split())


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def dedup_chunks(db_path: str, threshold: float = 0.85) -> int:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    chunks = con.execute(
        "SELECT rowid, chunk_id, source_id, text FROM chunks"
    ).fetchall()
    print(f"Scanning {len(chunks)} chunks for duplicates (threshold={threshold})...")

    # Phase 1: Exact hash dedup
    seen_hashes: dict[str, int] = {}  # hash -> first rowid
    exact_dupes: list[int] = []

    for c in chunks:
        h = hashlib.sha256(_normalize(c["text"]).encode()).hexdigest()
        if h in seen_hashes:
            exact_dupes.append(c["rowid"])
        else:
            seen_hashes[h] = c["rowid"]

    # Phase 2: Near-duplicate detection (Jaccard on word sets)
    # Only check within same source to avoid O(n^2) across all chunks
    by_source: dict[str, list] = {}
    for c in chunks:
        if c["rowid"] not in set(exact_dupes):
            by_source.setdefault(c["source_id"], []).append(c)

    near_dupes: list[int] = []
    for source_id, source_chunks in by_source.items():
        word_sets = [(c, _word_set(c["text"])) for c in source_chunks]
        for i in range(len(word_sets)):
            for j in range(i + 1, len(word_sets)):
                if _jaccard(word_sets[i][1], word_sets[j][1]) >= threshold:
                    # Keep the longer chunk, remove the shorter
                    if len(word_sets[i][0]["text"]) >= len(word_sets[j][0]["text"]):
                        near_dupes.append(word_sets[j][0]["rowid"])
                    else:
                        near_dupes.append(word_sets[i][0]["rowid"])

    all_dupes = set(exact_dupes) | set(near_dupes)
    if not all_dupes:
        print("No duplicates found.")
        con.close()
        return 0

    # Delete duplicates from chunks and FTS
    cur = con.cursor()
    for rowid in all_dupes:
        cur.execute("DELETE FROM chunks_fts WHERE rowid = ?", (rowid,))
        cur.execute("DELETE FROM chunks WHERE rowid = ?", (rowid,))

    # Also clean up orphaned embeddings
    try:
        remaining_ids = {
            r[0] for r in con.execute("SELECT chunk_id FROM chunks").fetchall()
        }
        emb_ids = {
            r[0]
            for r in con.execute("SELECT chunk_id FROM chunk_embeddings").fetchall()
        }
        orphaned = emb_ids - remaining_ids
        for cid in orphaned:
            cur.execute("DELETE FROM chunk_embeddings WHERE chunk_id = ?", (cid,))
    except Exception as e:
        log.warning("Failed to clean up orphaned embeddings: %s", e)

    con.commit()
    con.close()

    print(
        f"Removed {len(all_dupes)} duplicates ({len(exact_dupes)} exact, {len(near_dupes)} near-duplicate)"
    )
    return len(all_dupes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Deduplicate chunks")
    parser.add_argument(
        "--threshold", type=float, default=0.85, help="Jaccard similarity threshold"
    )
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found.")
        raise SystemExit(1)

    dedup_chunks(CURATED_DB_PATH, args.threshold)
