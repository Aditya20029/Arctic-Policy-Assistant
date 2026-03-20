"""
Extract URLs from DOCX link directories.
Outputs:
  data/source_registry.csv   — one URL per row
  data/allowlist_domains.yaml — unique domains found
"""

import re
import csv
import sys
import os
from urllib.parse import urlparse

from docx import Document
import yaml

URL_RE = re.compile(r"https?://[^\s)>\"']+")


def extract_urls(docx_path: str) -> set[str]:
    doc = Document(docx_path)
    urls = set()

    for p in doc.paragraphs:
        for m in URL_RE.findall(p.text or ""):
            urls.add(m.strip().rstrip(".,;"))

    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                for m in URL_RE.findall(cell.text or ""):
                    urls.add(m.strip().rstrip(".,;"))

    return urls


def domain_of(u: str) -> str:
    try:
        return urlparse(u).netloc.lower()
    except Exception:
        return ""


def main():
    files = sys.argv[1:]
    if not files:
        print(
            "Usage: python scripts/extract_links_from_docx.py file1.docx file2.docx ..."
        )
        raise SystemExit(2)

    all_urls = set()
    for f in files:
        if not os.path.exists(f):
            print(f"WARNING: {f} not found, skipping")
            continue
        print(f"Extracting from {f} ...")
        all_urls |= extract_urls(f)

    os.makedirs("data", exist_ok=True)

    with open("data/source_registry.csv", "w", newline="", encoding="utf-8") as out:
        w = csv.DictWriter(out, fieldnames=["url"])
        w.writeheader()
        for u in sorted(all_urls):
            w.writerow({"url": u})

    domains = sorted({domain_of(u) for u in all_urls if domain_of(u)})
    with open("data/allowlist_domains.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump({"domains": domains}, f, sort_keys=False)

    print(f"URLs: {len(all_urls)}")
    print(f"Domains: {len(domains)}")
    print("Wrote: data/source_registry.csv and data/allowlist_domains.yaml")


if __name__ == "__main__":
    main()
