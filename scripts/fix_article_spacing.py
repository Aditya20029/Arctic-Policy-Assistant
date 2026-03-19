"""Fix PDF parsing artifact: 'Article76' -> 'Article 76' in treaty text chunks.

This fixes a widespread BM25 retrieval failure where user queries like
"Article 76" can't match treaty text chunks containing "Article76" (no space).

Affects: chunks.text, parent_chunks.text, chunks_fts
"""

import re
import sqlite3
import sys

DB_PATH = sys.argv[1] if len(sys.argv) > 1 else "data/curated.db"

# Pattern: "Article" immediately followed by digits, NOT already followed by space+digit
ARTICLE_RE = re.compile(r"\bArticle(\d+)\b")


def fix_article_spacing(text: str) -> str:
    """Insert space between 'Article' and number: 'Article76' -> 'Article 76'."""
    return ARTICLE_RE.sub(r"Article \1", text)


def main():
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA journal_mode=WAL")

    # 1. Fix chunks.text
    rows = con.execute(
        "SELECT chunk_id, text FROM chunks WHERE text GLOB '*Article[0-9]*'"
    ).fetchall()
    print(f"Chunks to fix: {len(rows)}")

    fixed_chunks = 0
    for chunk_id, text in rows:
        new_text = fix_article_spacing(text)
        if new_text != text:
            con.execute(
                "UPDATE chunks SET text = ? WHERE chunk_id = ?", (new_text, chunk_id)
            )
            fixed_chunks += 1

    print(f"  Fixed {fixed_chunks} chunks")

    # 2. Fix parent_chunks.text
    parent_rows = con.execute(
        "SELECT chunk_id, text FROM parent_chunks WHERE text GLOB '*Article[0-9]*'"
    ).fetchall()
    print(f"Parent chunks to fix: {len(parent_rows)}")

    fixed_parents = 0
    for chunk_id, text in parent_rows:
        new_text = fix_article_spacing(text)
        if new_text != text:
            con.execute(
                "UPDATE parent_chunks SET text = ? WHERE chunk_id = ?",
                (new_text, chunk_id),
            )
            fixed_parents += 1

    print(f"  Fixed {fixed_parents} parent chunks")

    # 3. Rebuild FTS index from chunks
    print("Rebuilding FTS index...")
    con.execute("DELETE FROM chunks_fts")
    con.execute(
        "INSERT INTO chunks_fts(rowid, text) SELECT rowid, text FROM chunks"
    )

    con.commit()

    # Verify
    remaining = con.execute(
        "SELECT COUNT(*) FROM chunks WHERE text GLOB '*Article[0-9]*'"
    ).fetchone()[0]
    fts_remaining = con.execute(
        "SELECT COUNT(*) FROM chunks_fts WHERE text GLOB '*Article[0-9]*'"
    ).fetchone()[0]
    print(f"\nPost-fix: {remaining} chunks still have ArticleNN, {fts_remaining} FTS entries")

    # Quick spot check
    test = con.execute(
        "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'Article 76 continental shelf'"
    ).fetchone()[0]
    print(f"FTS match for 'Article 76 continental shelf': {test} hits")

    con.close()
    print("Done.")


if __name__ == "__main__":
    main()
