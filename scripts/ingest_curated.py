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

# Parent-child chunking: parents for LLM context, children for retrieval
PARENT_MAX_CHARS = 2048
PARENT_OVERLAP_CHARS = 400
CHILD_MAX_CHARS = 512
CHILD_OVERLAP_CHARS = 100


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


_URL_COUNTRY_PATTERNS = [
    (re.compile(r'regjeringen\.no|\.no/|barents|svalbard|sysselmesteren|sodir\.no|imr\.no', re.I), 'Norway'),
    (re.compile(r'\.gc\.ca|canada|cirnac|rcaanc|international\.gc', re.I), 'Canada'),
    (re.compile(r'kremlin|mid\.ru|rosatom|tass\.com|usnwc.*russia', re.I), 'Russia'),
    (re.compile(r'government\.is|althingi|iceland', re.I), 'Iceland'),
    (re.compile(r'um\.dk|\.dk/|naalakkersuisut|greenland|paartoq\.gl|stm\.dk', re.I), 'Denmark'),
    (re.compile(r'\.se/|sweden|umu\.se', re.I), 'Sweden'),
    (re.compile(r'\.fi/|finland|vttresearch', re.I), 'Finland'),
    (re.compile(r'arctic\.gov|state\.gov|whitehouse|noaa\.gov|nsf\.gov|doi\.gov|dni\.gov|treasury\.gov|defense\.gov|usni\.org|csis\.org|tedstevens', re.I), 'US'),
    (re.compile(r'gov\.uk|parliament\.uk|rusi\.org', re.I), 'UK'),
    (re.compile(r'china|mfa\.gov\.cn|xinhua', re.I), 'China'),
]


def _detect_source_country(url: str) -> str | None:
    """Detect country from source URL patterns."""
    for pat, country in _URL_COUNTRY_PATTERNS:
        if pat.search(url):
            return country
    return None


def _detect_language(text: str) -> str:
    """Detect language from text content heuristically."""
    non_ascii = sum(1 for c in text if ord(c) > 127)
    ratio = non_ascii / max(len(text), 1)
    if ratio <= 0.3:
        return 'en'
    if any(c in text for c in '\u0430\u0431\u0432\u0433\u0434\u0435\u0436\u0437\u0438\u0439\u043a\u043b\u043c\u043d\u043e\u043f\u0440\u0441\u0442\u0443\u0444\u0445\u0446\u0447\u0448\u0449\u044a\u044b\u044c\u044d\u044e\u044f'):
        return 'ru'
    if any(c in text for c in '\u7684\u662f\u4e86\u4e0d\u5728\u6709\u8fd9\u4e2a\u4eba\u6211'):
        return 'zh'
    return 'unknown'


def _content_hash(text: str) -> str:
    """SHA-256 hash of content for freshness tracking."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


def _store_source(cur, source_id: str, title: str, final_url: str, fetched_at: str, content_hash: str = ""):
    country = _detect_source_country(final_url)
    cur.execute(
        "INSERT OR REPLACE INTO sources(source_id,title,canonical_url,tier,fetched_at,country,content_hash,last_checked) VALUES(?,?,?,?,?,?,?,?)",
        (source_id, title or final_url, final_url, "curated", fetched_at, country, content_hash, fetched_at),
    )


def _store_parent_and_children(cur, source_id: str, parent_id: str, parent_text: str, loc_repr: str) -> int:
    """Store a parent chunk and its child sub-chunks for retrieval.

    Parent (2048 chars) goes into parent_chunks for LLM context.
    Children (512 chars) go into chunks + chunks_fts for BM25/vector search.
    Returns the number of child chunks stored.
    """
    clean_parent = sanitize_chunk(parent_text)
    if not clean_parent or len(clean_parent) < 80 or is_garbled(clean_parent):
        return 0

    # Store parent with language detection
    lang = _detect_language(clean_parent)
    cur.execute(
        "INSERT OR REPLACE INTO parent_chunks(chunk_id, source_id, text, location, language) VALUES(?,?,?,?,?)",
        (parent_id, source_id, clean_parent, loc_repr, lang),
    )

    # Split into children (skip FTS for non-English to avoid polluting search)
    children = _chunk_text(clean_parent, max_chars=CHILD_MAX_CHARS, overlap_chars=CHILD_OVERLAP_CHARS)
    count = 0
    for sub_idx, child_text in enumerate(children, 1):
        child_clean = sanitize_chunk(child_text)
        if not child_clean or len(child_clean) < 50 or is_garbled(child_clean):
            continue
        child_id = f"{parent_id}:S{sub_idx}"
        cur.execute(
            "INSERT INTO chunks(source_id, chunk_id, text, location, parent_chunk_id) VALUES(?,?,?,?,?)",
            (source_id, child_id, child_clean, loc_repr, parent_id),
        )
        if lang == 'en':
            cur.execute(
                "INSERT INTO chunks_fts(rowid, text) VALUES(last_insert_rowid(), ?)",
                (child_clean,),
            )
        count += 1
    return count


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

    async with stats.lock:
        cur = con.cursor()
        c_hash = _content_hash(r.text)
        _store_source(cur, source_id, title, final_url, fetched_at, c_hash)
        parent_idx = 0
        for section in sections:
            for parent_text in _chunk_text(section, max_chars=PARENT_MAX_CHARS, overlap_chars=PARENT_OVERLAP_CHARS):
                parent_idx += 1
                parent_id = f"{source_id}:C{parent_idx}"
                _store_parent_and_children(cur, source_id, parent_id, parent_text, repr({"type": "html"}))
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

    async with stats.lock:
        cur = con.cursor()
        c_hash = _content_hash(r.content.hex())
        _store_source(cur, source_id, title, final_url, fetched_at, c_hash)
        for page_num, page_text in pages:
            if not page_text.strip():
                continue
            for idx, parent_text in enumerate(_chunk_text(page_text, max_chars=PARENT_MAX_CHARS, overlap_chars=PARENT_OVERLAP_CHARS)):
                parent_id = f"{source_id}:P{page_num}:C{idx + 1}"
                _store_parent_and_children(cur, source_id, parent_id, parent_text, repr({"type": "pdf", "page": page_num}))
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

    executor.shutdown(wait=True)


def _get_existing_urls(con: sqlite3.Connection) -> set[str]:
    """Get URLs already ingested in the DB."""
    try:
        return {r[0] for r in con.execute("SELECT canonical_url FROM sources").fetchall() if r[0]}
    except Exception:
        return set()


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Ingest curated sources")
    parser.add_argument("--full", action="store_true", help="Re-ingest all URLs (default: incremental, skip existing)")
    parser.add_argument("--retry", action="store_true", help="Only retry URLs that failed last time (not in DB)")
    args = parser.parse_args()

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

    # Incremental mode: skip already-ingested URLs (default behavior)
    if not args.full:
        existing = _get_existing_urls(con)
        before = len(urls)
        urls = [u for u in urls if u not in existing]
        skipped_existing = before - len(urls)
        if skipped_existing:
            print(f"Incremental: skipping {skipped_existing} already-ingested URLs ({len(urls)} new)")
    else:
        print("Full mode: re-ingesting all URLs")

    print(f"Registry: {len(all_urls)} URLs ({filtered} filtered by allowlist, {len(urls)} to process)")

    if not urls:
        print("Nothing to ingest — all URLs already in DB. Use --full to re-ingest.")
        con.close()
        return

    stats = Stats()
    try:
        asyncio.run(_run_pipeline(urls, con, stats))

        # Update freshness metadata
        import time
        con.execute(
            "INSERT OR REPLACE INTO ingestion_meta(key, value) VALUES(?, ?)",
            ("last_ingest_run", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        )
        con.execute(
            "INSERT OR REPLACE INTO ingestion_meta(key, value) VALUES(?, ?)",
            ("last_ingest_new_sources", str(stats.html_ok + stats.pdf_ok)),
        )
        con.commit()
    finally:
        con.close()
    total = stats.html_ok + stats.pdf_ok
    print(f"\nDone: {total} ingested (HTML: {stats.html_ok}, PDF: {stats.pdf_ok}), {stats.skipped} skipped")


if __name__ == "__main__":
    main()
