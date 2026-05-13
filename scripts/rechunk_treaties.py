#!/usr/bin/env python3
"""Re-chunk treaty/legal sources at article level.

Finds sources with doc_type='treaty_text' or authority_tier=1 that have
fewer than 5 chunks, then re-splits their full text by article/section
boundaries for better granularity.

Usage:
    python scripts/rechunk_treaties.py [--db data/curated.db] [--dry-run]
"""

import argparse
import re
import sqlite3


# Article/section boundary patterns for legal documents
_ARTICLE_SPLIT = re.compile(
    r"\n\s*(?=Article\s+\d+|ARTICLE\s+\d+|Section\s+\d+|SECTION\s+\d+|"
    r"Part\s+[IVXLC]+|PART\s+[IVXLC]+|Chapter\s+\d+|CHAPTER\s+\d+|"
    r"Annex\s+[IVXLC\d]+|ANNEX\s+[IVXLC\d]+)",
    re.MULTILINE,
)

_MIN_CHUNK_LEN = 100  # Skip chunks shorter than this
_MAX_CHUNK_LEN = 3500  # Split chunks longer than this


def find_thin_treaty_sources(con: sqlite3.Connection) -> list[dict]:
    """Find treaty sources with fewer than 5 chunks."""
    rows = con.execute(
        """
        SELECT s.source_id, s.title, s.doc_type, s.authority_tier,
               COUNT(c.chunk_id) as chunk_count
        FROM sources s
        LEFT JOIN chunks c ON s.source_id = c.source_id
        WHERE (s.doc_type IN ('treaty_text', 'statute_regulation', 'convention')
               OR s.authority_tier = 1)
        GROUP BY s.source_id
        HAVING chunk_count < 5
        ORDER BY chunk_count ASC
        """
    ).fetchall()
    return [
        {
            "source_id": r[0],
            "title": r[1],
            "doc_type": r[2],
            "authority_tier": r[3],
            "chunk_count": r[4],
        }
        for r in rows
    ]


def get_source_text(con: sqlite3.Connection, source_id: str) -> str:
    """Get concatenated text of all chunks for a source."""
    rows = con.execute(
        "SELECT text FROM chunks WHERE source_id = ? ORDER BY chunk_id",
        (source_id,),
    ).fetchall()
    return "\n\n".join(r[0] for r in rows if r[0])


def split_by_articles(text: str) -> list[str]:
    """Split text by article/section boundaries."""
    parts = _ARTICLE_SPLIT.split(text)
    # Re-attach the split boundary to each part
    result = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if len(part) < _MIN_CHUNK_LEN:
            # Too short — merge with previous
            if result:
                result[-1] = result[-1] + "\n\n" + part
            else:
                result.append(part)
        elif len(part) > _MAX_CHUNK_LEN:
            # Too long — split by paragraph
            paragraphs = part.split("\n\n")
            current = ""
            for para in paragraphs:
                if len(current) + len(para) > _MAX_CHUNK_LEN and current:
                    result.append(current.strip())
                    current = para
                else:
                    current = (current + "\n\n" + para).strip()
            if current.strip():
                result.append(current.strip())
        else:
            result.append(part)
    return result


def rechunk_source(
    con: sqlite3.Connection, source_id: str, dry_run: bool = True
) -> int:
    """Re-chunk a single source. Returns number of new chunks created."""
    text = get_source_text(con, source_id)
    if not text or len(text) < 200:
        return 0

    new_chunks = split_by_articles(text)
    if len(new_chunks) <= 1:
        # No article boundaries found — try paragraph split
        paragraphs = text.split("\n\n")
        new_chunks = []
        current = ""
        for para in paragraphs:
            if len(current) + len(para) > _MAX_CHUNK_LEN and current:
                new_chunks.append(current.strip())
                current = para
            else:
                current = (current + "\n\n" + para).strip()
        if current.strip():
            new_chunks.append(current.strip())

    # Filter out too-short chunks
    new_chunks = [c for c in new_chunks if len(c) >= _MIN_CHUNK_LEN]

    if len(new_chunks) <= 1:
        return 0  # Can't improve

    if dry_run:
        return len(new_chunks)

    # Delete old chunks
    con.execute("DELETE FROM chunks WHERE source_id = ?", (source_id,))

    # Insert new chunks
    for idx, chunk_text in enumerate(new_chunks):
        chunk_id = f"{source_id}:C{idx + 1}:S1"
        con.execute(
            "INSERT INTO chunks (chunk_id, source_id, text) VALUES (?, ?, ?)",
            (chunk_id, source_id, chunk_text),
        )

    return len(new_chunks)


def main():
    parser = argparse.ArgumentParser(description="Re-chunk treaty sources")
    parser.add_argument("--db", default="data/curated.db", help="Database path")
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview without modifying"
    )
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    thin = find_thin_treaty_sources(con)

    print(f"Found {len(thin)} treaty sources with < 5 chunks:")
    print()

    total_before = 0
    total_after = 0

    for src in thin:
        old_count = src["chunk_count"]
        new_count = rechunk_source(con, src["source_id"], dry_run=args.dry_run)
        action = "would create" if args.dry_run else "created"
        if new_count > old_count:
            print(
                f"  {src['source_id']}: {old_count} → {new_count} chunks  "
                f"({action})  {src['title'][:60]}"
            )
            total_before += old_count
            total_after += new_count
        else:
            print(
                f"  {src['source_id']}: {old_count} chunks (no improvement)  {src['title'][:60]}"
            )

    print()
    if args.dry_run:
        print(
            f"DRY RUN: Would expand {total_before} → {total_after} chunks across {len(thin)} sources"
        )
        print("Run without --dry-run to apply changes.")
    else:
        con.commit()
        print(f"APPLIED: {total_before} → {total_after} chunks")
        print("NOTE: You may need to rebuild FAISS embeddings for the new chunks.")

    con.close()


if __name__ == "__main__":
    main()
