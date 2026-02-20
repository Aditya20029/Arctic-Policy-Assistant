"""
Fetch allowlisted URLs from source_registry.csv, extract HTML/PDF content,
chunk text, and insert into SQLite + FTS5.

Two async worker pools:
  - HTML pipeline (I/O-bound): fetch + BeautifulSoup parse
  - PDF pipeline  (CPU-bound): fetch + pypdf page extraction in thread pool
"""
import asyncio
import csv
import hashlib
import datetime
import io
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader
import sqlite3
import yaml

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH, SOURCE_REGISTRY_PATH, ALLOWLIST_PATH
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled

# Concurrency limits
HTML_WORKERS = 15
PDF_WORKERS = 6
FETCH_TIMEOUT = 20.0


def cid(url: str) -> str:
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    return f"C{h}"


_SENTENCE_END = re.compile(r'(?<=[.!?])\s+')


def _chunk_text(text: str, max_chars: int = 2048, overlap_chars: int = 400) -> list[str]:
    """Split text into chunks respecting sentence boundaries with overlap."""
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    # Split into sentences first
    sentences = _SENTENCE_END.split(text)
    chunks = []
    current = ""

    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        # If adding this sentence would exceed max, finalize current chunk
        if current and len(current) + len(sent) + 1 > max_chars:
            chunks.append(current.strip())
            # Overlap: carry the last ~overlap_chars from current chunk
            if overlap_chars > 0 and len(current) > overlap_chars:
                # Find a sentence boundary near the overlap point
                tail = current[-(overlap_chars + 200):]
                boundary = tail.find('. ')
                if boundary >= 0:
                    current = tail[boundary + 2:]
                else:
                    current = current[-overlap_chars:]
            else:
                current = ""
        current = (current + " " + sent).strip() if current else sent

    if current.strip():
        chunks.append(current.strip())

    return chunks


def _extract_html_sections(html: str) -> tuple[list[str], str]:
    """
    Section-aware HTML extraction. Returns (sections, title).
    Splits on heading tags (h1-h4) so each section stays together as a chunk candidate.
    Falls back to flat text if no headings found.
    """
    soup = BeautifulSoup(html, "html.parser")
    title_tag = soup.find("title")
    title = (title_tag.get_text(strip=True) if title_tag else "") or ""
    if not title or len(title) < 5:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(strip=True)[:200]
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    # Try section-aware extraction
    headings = soup.find_all(re.compile(r'^h[1-4]$', re.IGNORECASE))
    if len(headings) >= 2:
        sections = []
        for i, h in enumerate(headings):
            section_text = h.get_text(" ", strip=True)
            # Collect all siblings until next heading
            for sib in h.find_next_siblings():
                if sib.name and re.match(r'^h[1-4]$', sib.name, re.IGNORECASE):
                    break
                text = sib.get_text(" ", strip=True)
                if text:
                    section_text += " " + text
            section_text = sanitize_text(section_text)
            if len(section_text) > 30 and not is_garbled(section_text):
                sections.append(section_text)
        if sections:
            return sections, sanitize_text(title[:200])

    # Fallback: flat text
    flat = sanitize_text(soup.get_text(" ", strip=True))
    return [flat] if flat else [], sanitize_text(title[:200])


def _extract_pdf_pages(data: bytes, max_pages: int = 80) -> tuple[list[tuple[int, str]], str]:
    """Extract pages and title from PDF. Returns (pages, title)."""
    reader = PdfReader(io.BytesIO(data))
    title = ""
    if reader.metadata and reader.metadata.title:
        title = sanitize_text(str(reader.metadata.title).strip()[:200])
    out = []
    for i, p in enumerate(reader.pages[:max_pages], start=1):
        page_text = sanitize_text(p.extract_text() or "")
        # Skip pages that are mostly garbled (OCR failures, corrupted pages)
        if page_text and not is_garbled(page_text):
            out.append((i, page_text))
        elif page_text:
            out.append((i, ""))  # Preserve page numbering but drop garbled text
    # Fallback: use first non-empty line of first page as title
    if not title and out:
        first_text = out[0][1].strip()
        first_line = first_text.split('\n')[0].strip() if first_text else ""
        if 5 < len(first_line) < 200:
            title = sanitize_text(first_line)
    return out, title


def _load_allowlist_domains() -> set[str]:
    try:
        with open(ALLOWLIST_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return {d.lower() for d in (data.get("domains") or [])}
    except Exception:
        return set()


def _domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def _store_source(cur, source_id: str, title: str, final_url: str, fetched_at: str):
    cur.execute(
        "INSERT OR REPLACE INTO sources(source_id,title,canonical_url,tier,fetched_at) VALUES(?,?,?,?,?)",
        (source_id, title or final_url, final_url, "curated", fetched_at),
    )


def _store_chunks(cur, source_id: str, chunks_data: list[tuple[str, str, str]]):
    for chunk_id, text, loc_repr in chunks_data:
        # Final sanitization before storage — defense-in-depth
        clean_text = sanitize_chunk(text)
        if not clean_text or len(clean_text) < 80 or is_garbled(clean_text):
            continue  # Skip empty, tiny, or garbled chunks
        cur.execute(
            "INSERT INTO chunks(source_id,chunk_id,text,location) VALUES(?,?,?,?)",
            (source_id, chunk_id, clean_text, loc_repr),
        )
        cur.execute(
            "INSERT INTO chunks_fts(rowid,text) VALUES(last_insert_rowid(),?)",
            (clean_text,),
        )


# ── Counters (shared across tasks) ──
class Stats:
    def __init__(self):
        self.html_ok = 0
        self.pdf_ok = 0
        self.skipped = 0
        self.lock = asyncio.Lock()


# ── HTML worker ──
async def _process_html(
    client: httpx.AsyncClient, url: str, con: sqlite3.Connection, stats: Stats
):
    r = await client.get(url)
    r.raise_for_status()
    final_url = str(r.url)

    source_id = cid(final_url)
    fetched_at = datetime.datetime.now(datetime.UTC).isoformat()
    sections, title = _extract_html_sections(r.text)

    chunks_data = []
    chunk_idx = 0
    for section in sections:
        for part in _chunk_text(section):
            chunk_idx += 1
            chunk_id = f"{source_id}:C{chunk_idx}"
            chunks_data.append((chunk_id, part, repr({"type": "html"})))

    async with stats.lock:
        cur = con.cursor()
        _store_source(cur, source_id, title, final_url, fetched_at)
        _store_chunks(cur, source_id, chunks_data)
        con.commit()
        stats.html_ok += 1
        print(f"  HTML [{stats.html_ok}] {final_url}")


# ── PDF worker (CPU-heavy extraction offloaded to thread pool) ──
async def _process_pdf(
    client: httpx.AsyncClient,
    url: str,
    con: sqlite3.Connection,
    stats: Stats,
    executor: ThreadPoolExecutor,
):
    r = await client.get(url)
    r.raise_for_status()
    final_url = str(r.url)

    source_id = cid(final_url)
    fetched_at = datetime.datetime.now(datetime.UTC).isoformat()

    # Offload CPU-bound PDF parsing to thread pool
    loop = asyncio.get_running_loop()
    pages, title = await loop.run_in_executor(executor, _extract_pdf_pages, r.content)

    chunks_data = []
    for page_num, page_text in pages:
        if not page_text.strip():
            continue
        for idx, part in enumerate(_chunk_text(page_text)):
            chunk_id = f"{source_id}:P{page_num}:C{idx + 1}"
            chunks_data.append((chunk_id, part, repr({"type": "pdf", "page": page_num})))

    async with stats.lock:
        cur = con.cursor()
        _store_source(cur, source_id, title, final_url, fetched_at)
        _store_chunks(cur, source_id, chunks_data)
        con.commit()
        stats.pdf_ok += 1
        print(f"  PDF  [{stats.pdf_ok}] {final_url}")


# ── Classify URLs by content type (HEAD request) ──
async def _classify_url(
    client: httpx.AsyncClient, url: str
) -> tuple[str, str]:
    """Returns (url, 'html' | 'pdf' | 'skip')."""
    try:
        r = await client.head(url, follow_redirects=True)
        r.raise_for_status()
        ctype = (r.headers.get("content-type") or "").lower()
        final = str(r.url).lower()
        if "application/pdf" in ctype or final.endswith(".pdf"):
            return (url, "pdf")
        return (url, "html")
    except Exception:
        # Fall back to extension heuristic
        if url.lower().endswith(".pdf"):
            return (url, "pdf")
        return (url, "html")


async def _run_pipeline(
    urls: list[str], con: sqlite3.Connection, stats: Stats
):
    html_sem = asyncio.Semaphore(HTML_WORKERS)
    pdf_sem = asyncio.Semaphore(PDF_WORKERS)
    executor = ThreadPoolExecutor(max_workers=PDF_WORKERS)

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=FETCH_TIMEOUT,
        headers={"User-Agent": "PolicyBot/0.1"},
        limits=httpx.Limits(max_connections=HTML_WORKERS + PDF_WORKERS),
    ) as client:

        # Phase 1: classify all URLs (lightweight HEAD requests)
        print(f"\nClassifying {len(urls)} URLs...")
        classify_tasks = [_classify_url(client, u) for u in urls]
        results = await asyncio.gather(*classify_tasks, return_exceptions=True)

        html_urls, pdf_urls = [], []
        for res in results:
            if isinstance(res, Exception):
                continue
            url, kind = res
            if kind == "pdf":
                pdf_urls.append(url)
            else:
                html_urls.append(url)

        print(f"  HTML: {len(html_urls)}  |  PDF: {len(pdf_urls)}")

        # Phase 2: process HTML and PDF in parallel pipelines
        async def html_worker(url: str):
            async with html_sem:
                try:
                    await _process_html(client, url, con, stats)
                except Exception as e:
                    async with stats.lock:
                        stats.skipped += 1
                    print(f"  Skip {url} -> {e}")

        async def pdf_worker(url: str):
            async with pdf_sem:
                try:
                    await _process_pdf(client, url, con, stats, executor)
                except Exception as e:
                    async with stats.lock:
                        stats.skipped += 1
                    print(f"  Skip {url} -> {e}")

        print(f"\nStarting HTML pipeline ({HTML_WORKERS} workers)...")
        print(f"Starting PDF pipeline  ({PDF_WORKERS} workers)...")

        all_tasks = (
            [html_worker(u) for u in html_urls]
            + [pdf_worker(u) for u in pdf_urls]
        )
        await asyncio.gather(*all_tasks)

    executor.shutdown(wait=False)


def main():
    if not os.path.exists(SOURCE_REGISTRY_PATH):
        print(f"ERROR: {SOURCE_REGISTRY_PATH} not found. Run extract_links_from_docx.py first.")
        raise SystemExit(1)

    allow = _load_allowlist_domains()
    print(f"Allowlist: {len(allow)} domains")

    con = sqlite3.connect(CURATED_DB_PATH)

    with open(SOURCE_REGISTRY_PATH, "r", encoding="utf-8") as f:
        all_urls = [row["url"] for row in csv.DictReader(f) if row.get("url")]

    # Filter by allowlist
    if allow:
        urls = [u for u in all_urls if _domain(u) in allow]
        filtered = len(all_urls) - len(urls)
    else:
        urls = all_urls
        filtered = 0

    print(f"Registry: {len(all_urls)} URLs ({filtered} filtered by allowlist, {len(urls)} to process)")

    stats = Stats()
    asyncio.run(_run_pipeline(urls, con, stats))

    con.close()
    total = stats.html_ok + stats.pdf_ok
    print(f"\nDone: {total} ingested (HTML: {stats.html_ok}, PDF: {stats.pdf_ok}), {stats.skipped} skipped")


if __name__ == "__main__":
    main()
