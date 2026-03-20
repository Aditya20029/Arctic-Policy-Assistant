"""
Import all pre-downloaded HTML/PDF files from data/raw/ into curated.db.
This processes local files — no network fetches needed.
"""

import hashlib
import os
import re
import sqlite3
import sys
import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled, safe_truncate

RAW_DIR = "data/raw"
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def cid(name: str) -> str:
    h = hashlib.sha256(name.encode("utf-8")).hexdigest()[:10]
    return f"C{h}"


def chunk_text(text: str, max_chars: int = 3500, overlap_chars: int = 200) -> list[str]:
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    sentences = SENTENCE_END.split(text)
    chunks = []
    current = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(current) + len(sent) + 1 > max_chars and current:
            chunks.append(current.strip())
            # overlap: keep last overlap_chars
            overlap = (
                current[-overlap_chars:] if len(current) > overlap_chars else current
            )
            current = overlap + " " + sent
        else:
            current = (current + " " + sent).strip()
    if current.strip():
        chunks.append(current.strip())
    return chunks


def extract_html(path: str) -> str:
    try:
        from bs4 import BeautifulSoup

        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            soup = BeautifulSoup(f.read(), "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
            tag.decompose()
        text = soup.get_text(separator=" ", strip=True)
        return text
    except Exception as e:
        print(f"  ERR html {path}: {e}")
        return ""


def extract_pdf(path: str) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(path)
        pages = []
        for page in reader.pages:
            t = page.extract_text()
            if t:
                pages.append(t)
        return " ".join(pages)
    except Exception as e:
        print(f"  ERR pdf {path}: {e}")
        return ""


def get_title_from_html(path: str) -> str:
    try:
        from bs4 import BeautifulSoup

        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            soup = BeautifulSoup(f.read()[:10000], "html.parser")
        title = soup.find("title")
        return title.get_text(strip=True) if title else os.path.basename(path)
    except Exception:
        return os.path.basename(path)


def main():
    if not os.path.exists(CURATED_DB_PATH):
        print(f"ERROR: {CURATED_DB_PATH} does not exist. Run init_db.py first.")
        sys.exit(1)

    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH)
    except Exception as e:
        print(f"ERROR: Cannot open database: {e}")
        sys.exit(1)
    cur = con.cursor()

    # Get existing source_ids to avoid duplicates
    existing = set(
        r[0] for r in cur.execute("SELECT source_id FROM sources").fetchall()
    )
    print(f"Existing sources in DB: {len(existing)}")

    total_chunks = cur.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    print(f"Existing chunks in DB: {total_chunks}")

    new_sources = 0
    new_chunks = 0
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    for country_dir in sorted(os.listdir(RAW_DIR)):
        dir_path = os.path.join(RAW_DIR, country_dir)
        if not os.path.isdir(dir_path):
            continue

        files = [f for f in os.listdir(dir_path) if f.endswith((".html", ".pdf"))]
        print(f"\n[{country_dir}] {len(files)} files")

        for fname in sorted(files):
            fpath = os.path.join(dir_path, fname)
            source_id = cid(f"{country_dir}/{fname}")

            if source_id in existing:
                continue

            ext = os.path.splitext(fname)[1].lower()
            if ext == ".html":
                text = extract_html(fpath)
                title = get_title_from_html(fpath)
            elif ext == ".pdf":
                text = extract_pdf(fpath)
                title = fname.replace(".pdf", "").replace("_", " ").replace("-", " ")
            else:
                continue

            if not text or len(text) < 50:
                continue

            # Sanitize extracted text before chunking
            text = sanitize_text(text)
            if not text or len(text) < 50 or is_garbled(text):
                continue

            chunks = chunk_text(text)
            if not chunks:
                continue

            # Insert source (sanitize title too)
            clean_title = safe_truncate(sanitize_text(title), 200)
            cur.execute(
                "INSERT OR IGNORE INTO sources(source_id, title, canonical_url, tier, fetched_at) VALUES(?,?,?,?,?)",
                (
                    source_id,
                    clean_title,
                    f"local://raw/{country_dir}/{fname}",
                    "curated",
                    now,
                ),
            )

            # Insert chunks — validate each before storage
            for i, chunk in enumerate(chunks):
                clean_chunk = sanitize_chunk(chunk)
                if not clean_chunk or len(clean_chunk) < 20 or is_garbled(clean_chunk):
                    continue  # Skip empty, tiny, or garbled chunks
                chunk_id = f"{source_id}_c{i}"
                cur.execute(
                    "INSERT INTO chunks(source_id, chunk_id, text, location) VALUES(?,?,?,?)",
                    (
                        source_id,
                        chunk_id,
                        clean_chunk,
                        f"{country_dir}/{fname}#chunk{i}",
                    ),
                )
                new_chunks += 1

            new_sources += 1
            existing.add(source_id)

            if new_sources % 50 == 0:
                con.commit()
                print(f"  ... {new_sources} sources, {new_chunks} chunks so far")

    con.commit()

    # Rebuild FTS index — drop and recreate to avoid corruption
    print("\nRebuilding FTS index...")
    cur.execute("DROP TABLE IF EXISTS chunks_fts")
    cur.execute(
        "CREATE VIRTUAL TABLE chunks_fts USING fts5(text, content='chunks', content_rowid='rowid')"
    )
    cur.execute("INSERT INTO chunks_fts(rowid, text) SELECT rowid, text FROM chunks")
    con.commit()

    final_chunks = cur.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    final_sources = cur.execute("SELECT COUNT(*) FROM sources").fetchone()[0]

    print(f"\nDone: +{new_sources} sources, +{new_chunks} chunks from raw files")
    print(f"Total: {final_sources} sources, {final_chunks} chunks")
    if con:
        con.close()


if __name__ == "__main__":
    main()
