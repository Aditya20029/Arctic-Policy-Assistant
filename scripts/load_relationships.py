"""
Load relationship seed CSV into the relationships table in SQLite.

Usage:
    python scripts/load_relationships.py data/relationship_seed.csv
"""

import csv
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH
from app.text_utils import sanitize_text


def load_relationships(db_path: str, csv_path: str) -> int:
    if not os.path.exists(csv_path):
        print(f"ERROR: {csv_path} not found.")
        raise SystemExit(1)

    con = sqlite3.connect(db_path)
    cur = con.cursor()

    cur.execute("DELETE FROM relationships")

    count = 0
    with open(csv_path, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            cur.execute(
                "INSERT OR REPLACE INTO relationships(rel_id, country_a, country_b, relationship_type, basis_text, source_id) VALUES(?,?,?,?,?,?)",
                (
                    row["rel_id"],
                    row["country_a"].strip(),
                    row["country_b"].strip(),
                    row["relationship_type"].strip(),
                    sanitize_text(row["basis_text"]),
                    row["source_id"].strip(),
                ),
            )
            count += 1

    con.commit()
    con.close()
    return count


def main():
    if len(sys.argv) < 2:
        csv_path = "data/relationship_seed.csv"
    else:
        csv_path = sys.argv[1]

    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} not found. Run init_db.py first.")
        raise SystemExit(1)

    count = load_relationships(CURATED_DB_PATH, csv_path)
    print(f"Loaded {count} relationships from {csv_path}")


if __name__ == "__main__":
    main()
