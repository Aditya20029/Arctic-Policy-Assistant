"""
Full ingestion: read source_registry.csv (single source of truth for all URLs),
then run the standard ingest pipeline.

Historical per-country/per-batch CSVs have been archived to data/archive/.
To add new sources, append rows to data/source_registry.csv directly.
"""
import csv
import os
import sys

DATA = "data"
REGISTRY = os.path.join(DATA, "source_registry.csv")


def collect_urls():
    """Read all unique URLs from the source registry."""
    if not os.path.exists(REGISTRY):
        print(f"ERROR: {REGISTRY} not found.")
        sys.exit(1)

    urls = {}
    with open(REGISTRY, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        url_col = None
        for col in (reader.fieldnames or []):
            if col.strip().lower() in ("url", "canonical_url", "link", "source_url"):
                url_col = col
                break
        if not url_col:
            print(f"ERROR: No URL column in {REGISTRY}")
            sys.exit(1)
        for row in reader:
            u = (row.get(url_col) or "").strip()
            if u and u.startswith("http") and u not in urls:
                urls[u] = row

    print(f"Source registry: {len(urls)} unique URLs from {REGISTRY}")
    return urls


if __name__ == "__main__":
    print("=== Reading source registry ===")
    urls = collect_urls()
