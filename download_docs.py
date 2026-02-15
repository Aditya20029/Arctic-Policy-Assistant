#!/usr/bin/env python3
"""Download policy documents from URL manifest and build the knowledge base index."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

import json
from pipeline.ingestion.url_downloader import URLDownloader

def main():
    manifest_path = "data/manifests/url_manifest.json"
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    
    print(f"Manifest has {len(manifest)} URLs")
    
    dl = URLDownloader(download_dir="data/raw")
    results = dl.download_all(manifest)
    dl.save_report(results)
    
    s = sum(1 for r in results if r["status"] == "success")
    f = sum(1 for r in results if r["status"] == "failed")
    sk = sum(1 for r in results if r["status"] == "skipped")
    print(f"\nDone: {s} succeeded, {f} failed, {sk} skipped")

if __name__ == "__main__":
    main()
