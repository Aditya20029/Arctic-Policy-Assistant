"""Inspect and compare two SQLite databases."""

import sqlite3
import os


def inspect(path, label):
    print(f"\n{'=' * 50}")
    print(f"  {label}: {path}")
    print(f"  Size: {os.path.getsize(path) / 1024 / 1024:.1f} MB")
    print(f"{'=' * 50}")
    con = sqlite3.connect(path)
    tables = [
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    ]
    for t in sorted(tables):
        try:
            c = con.execute(f"SELECT COUNT(*) FROM [{t}]").fetchone()[0]
            print(f"  {t:30s} {c:>10,}")
        except Exception as e:
            print(f"  {t:30s} ERROR: {e}")
    con.close()


if __name__ == "__main__":
    inspect("data/gdrive_db/curated.db", "DOWNLOADED DB")
    inspect("data/curated.db", "CURRENT DB")
