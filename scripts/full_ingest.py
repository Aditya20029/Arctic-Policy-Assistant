"""
Full ingestion: merge ALL CSV source files into source_registry.csv,
extract links from ALL DOCX files, then run the standard ingest pipeline.
"""
import csv
import os
import sys
import sqlite3

DATA = "data"
REGISTRY = os.path.join(DATA, "source_registry.csv")

# All CSV files that contain URLs to ingest
CSV_FILES = [
    "source_registry.csv",
    "source_registry_unique.csv",
    "comprehensive_unique.csv",
    "comprehensive_dept_sources.csv",
    "final_push_unique.csv",
    "final_push_sources.csv",
    "priority2_unique.csv",
    "priority2_sources.csv",
    "priority3_unique.csv",
    "priority3_sources.csv",
    "new_sources_to_ingest.csv",
    "temp_Norway_Arctic_Policy_All_Links.csv",
    "temp_Sweden_Arctic_Policy_Complete_Source_Directory.csv",
    "uk_china_finland_sources.csv",
    "canada_arctic_sources.csv",
    "iceland_arctic_sources.csv",
    "russia_arctic_sources.csv",
    "treaty_legal_framework_sources.csv",
    "denmark_greenland_sources.csv",
]

def collect_urls():
    """Collect all unique URLs from all CSV files."""
    urls = {}  # url -> row dict
    for fname in CSV_FILES:
        path = os.path.join(DATA, fname)
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                continue
            # Find the URL column
            url_col = None
            for col in reader.fieldnames:
                if col.strip().lower() in ("url", "canonical_url", "link", "source_url"):
                    url_col = col
                    break
            if not url_col:
                print(f"  SKIP {fname} — no URL column found in {reader.fieldnames}")
                continue
            count = 0
            for row in reader:
                u = (row.get(url_col) or "").strip()
                if u and u.startswith("http") and u not in urls:
                    urls[u] = row
                    count += 1
            print(f"  {fname}: +{count} new URLs")
    return urls

def write_merged_registry(urls):
    """Write merged registry with all unique URLs."""
    with open(REGISTRY, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["url"])
        for u in sorted(urls.keys()):
            writer.writerow([u])
    print(f"\nMerged registry: {len(urls)} unique URLs -> {REGISTRY}")

def check_old_indexes():
    """Check what's in the old data/indexes/ databases."""
    old_meta = os.path.join(DATA, "indexes", "metadata.db")
    if os.path.exists(old_meta):
        try:
            c = sqlite3.connect(old_meta)
            tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            print(f"\nOld metadata.db tables: {tables}")
            for t in tables:
                try:
                    # Table name comes from sqlite_master, bracket-escaped for safety
                    safe_name = t.replace("]", "]]")
                    cnt = c.execute(f"SELECT COUNT(*) FROM [{safe_name}]").fetchone()[0]
                    print(f"  {t}: {cnt} rows")
                except Exception:
                    pass
            # Check if there's a chunks or documents table we can import from
            if "chunks" in tables:
                cnt = c.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
                cols = [desc[0] for desc in c.execute("SELECT * FROM chunks LIMIT 0").description]
                print(f"  chunks columns: {cols}")
            c.close()
        except Exception as e:
            print(f"  Error reading old metadata.db: {e}")

if __name__ == "__main__":
    print("=== Collecting URLs from all CSV files ===")
    urls = collect_urls()
    write_merged_registry(urls)
    check_old_indexes()
