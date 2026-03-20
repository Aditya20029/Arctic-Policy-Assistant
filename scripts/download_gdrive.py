"""Download ALL files from a public Google Drive folder.

Uses multiple strategies to overcome the 50-file listing limit:
  1. Embedded folder view (simple HTML)
  2. Main folder page JS data extraction
  3. gdown folder listing as fallback
Then downloads each file individually.
"""

import re
import os
import time
import requests
import gdown

FOLDER_ID = "1XF0FW7rst1zKYDkidwnvqTb-xMFw7ELp"
OUTPUT_DIR = os.path.join("data", "gdrive_docs")


def extract_from_embedded_view(folder_id: str) -> dict:
    """Try the embedded folder view which returns simpler HTML."""
    results = {}
    session = requests.Session()
    session.headers.update(
        {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    )
    url = f"https://drive.google.com/embeddedfolderview?id={folder_id}#list"
    resp = session.get(url)
    print(f"  Embedded view: status={resp.status_code}, len={len(resp.text)}")
    # Pattern: flip-entry with data-id and data-target
    for m in re.finditer(r'data-id="([^"]+)"', resp.text):
        fid = m.group(1)
        if fid != folder_id and len(fid) > 15:
            results[fid] = None
    # Try to extract names from nearby elements
    for m in re.finditer(
        r'data-id="([^"]+)"[^>]*>.*?<div class="flip-entry-title">([^<]+)',
        resp.text,
        re.DOTALL,
    ):
        fid, fname = m.group(1), m.group(2).strip()
        if fid != folder_id:
            results[fid] = fname
    return results


def extract_from_main_page(folder_id: str) -> dict:
    """Extract file IDs from the main folder page's JS data."""
    results = {}
    session = requests.Session()
    session.headers.update(
        {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    )
    url = f"https://drive.google.com/drive/folders/{folder_id}?usp=sharing"
    resp = session.get(url, timeout=30)
    print(f"  Main page: status={resp.status_code}, len={len(resp.text)}")

    # Google Drive embeds file data in the page as encoded JS
    # Look for file ID patterns (33-char base64url strings)
    id_pattern = re.compile(r'["\[,](1[a-zA-Z0-9_-]{10,50})["\],]')
    potential_ids = set()
    for m in id_pattern.finditer(resp.text):
        fid = m.group(1)
        if 20 <= len(fid) <= 50 and fid != folder_id:
            potential_ids.add(fid)

    # Filter: real file IDs are ~33 chars and appear multiple times
    for fid in potential_ids:
        count = resp.text.count(fid)
        if count >= 2 and len(fid) >= 28:
            results[fid] = None

    return results


def download_file(file_id: str, filename: str, output_dir: str) -> bool:
    """Download a single file from Google Drive by ID."""
    output_path = os.path.join(output_dir, filename)
    if os.path.exists(output_path) and os.path.getsize(output_path) > 100:
        return True

    url = f"https://drive.google.com/uc?id={file_id}"
    try:
        gdown.download(url, output_path, quiet=True)
        if os.path.exists(output_path) and os.path.getsize(output_path) > 100:
            size = os.path.getsize(output_path)
            print(f"  [{file_id[:8]}] {filename} ({size / 1024:.0f} KB)")
            return True
        return False
    except Exception as e:
        print(f"  ERROR [{file_id[:8]}]: {e}")
        return False


def download_by_id_only(file_id: str, output_dir: str) -> str:
    """Download when we only have the ID, not the filename."""
    temp_path = os.path.join(output_dir, f"temp_{file_id}")
    url = f"https://drive.google.com/uc?id={file_id}"
    try:
        result = gdown.download(url, temp_path, quiet=True)
        if result and os.path.exists(result):
            # gdown may have renamed the file
            final_name = os.path.basename(result)
            print(
                f"  [{file_id[:8]}] {final_name} ({os.path.getsize(result) / 1024:.0f} KB)"
            )
            return final_name
        return ""
    except Exception as e:
        print(f"  ERROR [{file_id[:8]}]: {e}")
        if os.path.exists(temp_path):
            os.remove(temp_path)
        return ""


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    existing = set()
    for f in os.listdir(OUTPUT_DIR):
        fp = os.path.join(OUTPUT_DIR, f)
        if os.path.isfile(fp) and os.path.getsize(fp) > 100:
            existing.add(f)
    print(f"Already downloaded: {len(existing)} files")

    # Strategy 1: Embedded folder view
    print("\nStrategy 1: Embedded folder view...")
    all_files = extract_from_embedded_view(FOLDER_ID)
    print(f"  Found: {len(all_files)} file IDs")

    # Strategy 2: Main page JS extraction
    print("\nStrategy 2: Main page JS data...")
    page_files = extract_from_main_page(FOLDER_ID)
    print(f"  Found: {len(page_files)} file IDs")

    # Merge
    for fid, fname in page_files.items():
        if fid not in all_files:
            all_files[fid] = fname

    print(f"\nTotal unique file IDs: {len(all_files)}")

    if len(all_files) == 0:
        print("Could not extract file list. Using gdown --remaining-ok as fallback.")
        gdown.download_folder(
            f"https://drive.google.com/drive/folders/{FOLDER_ID}",
            output=OUTPUT_DIR,
            remaining_ok=True,
            quiet=False,
        )
        final = len([f for f in os.listdir(OUTPUT_DIR) if not f.startswith(".")])
        print(f"\nTotal files after fallback: {final}")
        return

    # Download files
    downloaded, skipped, failed = 0, 0, 0
    for file_id, filename in all_files.items():
        if filename and filename in existing:
            skipped += 1
            continue
        if filename:
            filename = filename.replace("/", "_").replace("\\", "_")
            ok = download_file(file_id, filename, OUTPUT_DIR)
        else:
            name = download_by_id_only(file_id, OUTPUT_DIR)
            ok = bool(name)
        if ok:
            downloaded += 1
        else:
            failed += 1
        time.sleep(0.2)  # Rate limit

    total = len(
        [
            f
            for f in os.listdir(OUTPUT_DIR)
            if os.path.isfile(os.path.join(OUTPUT_DIR, f)) and not f.startswith(".")
        ]
    )
    print(f"\nDone: {downloaded} new, {skipped} already had, {failed} failed")
    print(f"Total files in {OUTPUT_DIR}: {total}")


if __name__ == "__main__":
    main()
