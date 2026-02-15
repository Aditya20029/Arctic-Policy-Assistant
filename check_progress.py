#!/usr/bin/env python3
"""Check build progress by querying the metadata database."""
import sqlite3

conn = sqlite3.connect("data/indexes/metadata.db")
cur = conn.cursor()

# List tables
print("Tables:")
for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'"):
    print(f"  {r[0]}")

# Count statements
try:
    cur.execute("SELECT COUNT(*) FROM statements")
    print(f"\nStatements indexed: {cur.fetchone()[0]}")
except Exception as e:
    print(f"Error reading statements: {e}")

# Count by country
try:
    print("\nStatements by country:")
    for row in cur.execute("SELECT country, COUNT(*) FROM statements GROUP BY country ORDER BY COUNT(*) DESC"):
        print(f"  {row[0] or '(no country)'}: {row[1]}")
except Exception as e:
    print(f"Error: {e}")

conn.close()
