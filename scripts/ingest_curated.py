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
import json
import logging
import os
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

log = logging.getLogger(__name__)

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader
import sqlite3
import yaml

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH, SOURCE_REGISTRY_PATH, ALLOWLIST_PATH
from app.text_utils import (
    sanitize_text,
    sanitize_chunk,
    is_garbled,
    canonicalize_url,
    canonical_source_id,
    detect_language,
)
from app.section_segmenter import segment_document, build_fts_text
from app.ocr import is_ocr_available, ocr_pdf_pages, needs_ocr
from app.table_extraction import extract_and_merge_tables
from scripts.backfill_source_metadata import _derive_source_perspective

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
    """Generate source ID — delegates to shared canonical_source_id()."""
    return canonical_source_id(url)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Legal structure boundaries — prefer splitting BEFORE these patterns
# so articles/sections stay intact within a single chunk.
_LEGAL_BOUNDARY = re.compile(
    r"\n\s*(?:Article|ARTICLE|Section|SECTION|Chapter|CHAPTER|Part|PART)"
    r"\s+(?:\d+|[IVXLC]+)\b",
)


def _force_split_oversized(chunks: list[str], max_chars: int) -> list[str]:
    """Hard cap: split any chunk longer than max_chars at a word boundary.

    The boundary-aware paths below can return oversized chunks when a single
    legal segment or sentence exceeds max_chars, which pushes downstream
    embeddings past OpenAI's input limit and blows token budgets in
    retrieval. This final pass guarantees the invariant len(c) <= max_chars.
    """
    out: list[str] = []
    for c in chunks:
        if len(c) <= max_chars:
            out.append(c)
            continue
        i = 0
        while i < len(c):
            end = min(i + max_chars, len(c))
            if end < len(c):
                # Prefer a word boundary within the last 10% of the window
                window_start = max(i, end - max_chars // 10)
                space = c.rfind(" ", window_start, end)
                if space > i:
                    end = space
            piece = c[i:end].strip()
            if piece:
                out.append(piece)
            i = end + 1 if end < len(c) and c[end : end + 1] == " " else end
    return out


def _chunk_text(
    text: str, max_chars: int = 2048, overlap_chars: int = 400
) -> list[str]:
    """Split text into chunks respecting sentence and legal article boundaries with overlap.

    Legal-aware: if the text contains Article/Section/Chapter markers, these are
    used as preferred split points to keep legal provisions intact.

    Post-condition: every returned chunk satisfies len(chunk) <= max_chars.
    """
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    # If text has legal structure markers, pre-split on article boundaries
    # then merge small segments, respecting max_chars.
    legal_parts = _LEGAL_BOUNDARY.split(text)
    if len(legal_parts) > 1:
        # Re-attach the boundary markers (they were consumed by split)
        boundaries = _LEGAL_BOUNDARY.findall(text)
        segments = [legal_parts[0]]
        for i, boundary in enumerate(boundaries):
            if i + 1 < len(legal_parts):
                segments.append(boundary.strip() + " " + legal_parts[i + 1])
            else:
                segments.append(boundary.strip())

        # Merge small segments until they approach max_chars
        merged_chunks = []
        current = ""
        for seg in segments:
            seg = seg.strip()
            if not seg:
                continue
            if current and len(current) + len(seg) + 1 > max_chars:
                merged_chunks.append(current.strip())
                current = seg
            else:
                current = (current + " " + seg).strip() if current else seg
        if current.strip():
            merged_chunks.append(current.strip())

        # If legal splitting produced reasonable chunks, use them
        if len(merged_chunks) > 1:
            return _force_split_oversized(merged_chunks, max_chars)

    # Fallback: sentence-boundary splitting (original logic)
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
            # Overlap: carry the last ~overlap_chars from current chunk.
            if overlap_chars > 0 and len(current) > overlap_chars:
                # Window is overlap_chars of desired carry plus 200 chars of
                # slop at the front for boundary alignment. Search only the
                # slop window for a sentence break (using rfind so we take
                # the boundary closest to the overlap_chars target), which
                # bounds the carry to roughly overlap_chars. The previous
                # tail.find(". ") anywhere in the window could balloon the
                # carry to overlap_chars + 200 when an early sentence ended
                # near position 0.
                tail = current[-(overlap_chars + 200) :]
                boundary = tail[:200].rfind(". ")
                if boundary >= 0:
                    current = tail[boundary + 2 :]
                else:
                    current = current[-overlap_chars:]
            else:
                current = ""
        current = (current + " " + sent).strip() if current else sent

    if current.strip():
        chunks.append(current.strip())

    return _force_split_oversized(chunks, max_chars)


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
    headings = soup.find_all(re.compile(r"^h[1-4]$", re.IGNORECASE))
    if len(headings) >= 2:
        sections = []
        for i, h in enumerate(headings):
            section_text = h.get_text(" ", strip=True)
            # Collect all siblings until next heading
            for sib in h.find_next_siblings():
                if sib.name and re.match(r"^h[1-4]$", sib.name, re.IGNORECASE):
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


_PDF_EXTRACT_TIMEOUT_S = int(os.getenv("PDF_EXTRACT_TIMEOUT_S", "120"))


def _extract_pdf_pages(
    data: bytes, max_pages: int = 80
) -> tuple[list[tuple[int, str]], str]:
    """Extract pages and title from PDF. Returns (pages, title).

    Phase 4.1: Falls back to OCR for image-only pages when pytesseract is available.

    Hard timeout (default 120s, override via PDF_EXTRACT_TIMEOUT_S) — a
    corrupt or maliciously-crafted PDF could otherwise hang pypdf's parser
    indefinitely and stall the entire ingest run on a single document.
    """
    return _run_with_timeout(
        _extract_pdf_pages_inner, _PDF_EXTRACT_TIMEOUT_S, data, max_pages
    )


def _run_with_timeout(fn, timeout_s, *args, **kwargs):
    """Run fn in a daemon thread; raise TimeoutError if it overruns.

    Pure-Python timeout fallback — signal.alarm only works on the main
    thread on Unix and we already use threading-based concurrency in the
    ingest pipeline. A hung thread can't be cancelled, but the caller can
    move on and the worker will be reaped at process exit.
    """
    import threading

    result: list = []
    error: list[BaseException] = []

    def _runner():
        try:
            result.append(fn(*args, **kwargs))
        except BaseException as e:  # noqa: BLE001
            error.append(e)

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        raise TimeoutError(
            f"{fn.__name__} exceeded {timeout_s}s timeout — likely corrupt PDF"
        )
    if error:
        raise error[0]
    return result[0] if result else None


def _extract_pdf_pages_inner(
    data: bytes, max_pages: int = 80
) -> tuple[list[tuple[int, str]], str]:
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

    # Phase 4.1: OCR fallback for image-only PDFs
    if is_ocr_available():
        total_pages = min(max_pages, len(reader.pages))
        pages_with_text = sum(1 for _, t in out if t.strip() and not needs_ocr(t))
        empty_or_thin = total_pages - pages_with_text

        if total_pages > 0 and empty_or_thin > total_pages * 0.5:
            log.info(
                "  OCR fallback: %d/%d pages empty/thin, running OCR",
                empty_or_thin,
                total_pages,
            )
            ocr_pages = ocr_pdf_pages(data, max_pages=max_pages, pypdf_texts=out)
            if ocr_pages:
                out = [
                    (pn, sanitize_text(t))
                    for pn, t in ocr_pages
                    if t.strip() and not is_garbled(t)
                ]

    # Phase 4.2: Table-aware extraction
    out = extract_and_merge_tables(data, out, max_pages=max_pages)

    # Fallback: use first non-empty line of first page as title
    if not title and out:
        first_text = out[0][1].strip()
        first_line = first_text.split("\n")[0].strip() if first_text else ""
        if 5 < len(first_line) < 200:
            title = sanitize_text(first_line)
    return out, title


def _load_allowlist_domains() -> set[str]:
    try:
        with open(ALLOWLIST_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return {d.lower() for d in (data.get("domains") or [])}
    except Exception as e:
        log.warning("Failed to load allowlist domains: %s", e)
        return set()


def _domain(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception as e:
        log.warning("Failed to parse domain from URL %s: %s", url, e)
        return ""


_URL_COUNTRY_PATTERNS = [
    (
        re.compile(
            r"regjeringen\.no|\.no/|barents|svalbard|sysselmesteren|sodir\.no|imr\.no|andoyaspace\.no|framsenteret\.no|folkogforsvar\.no|haavind\.no|mosj\.no|amap\.no|fni\.no|forsvaret\.no|domstol\.no",
            re.I,
        ),
        "Norway",
    ),
    (
        re.compile(
            r"\.gc\.ca|canada|canadian|cirnac|rcaanc|international\.gc|cigionline|gordonfoundation|opencanada|conferenceboard\.ca",
            re.I,
        ),
        "Canada",
    ),
    (
        re.compile(
            r"kremlin|mid\.ru|rosatom|tass\.com|usnwc.*russia|russiancouncil", re.I
        ),
        "Russia",
    ),
    (
        re.compile(
            r"government\.is|althingi|iceland|icelandic|rannis\.is|lhg\.is|svs\.is|ams\.hi\.is|sjavarklasinn|caff\.is|pame\.is",
            re.I,
        ),
        "Iceland",
    ),
    (
        re.compile(
            r"um\.dk|\.dk/|naalakkersuisut|greenland|greenlandic|paartoq\.gl|stm\.dk|geus\.dk|forsvaret\.dk|polsci\.ku\.dk|polarportal\.dk|dmi\.dk|kingdom of denmark|danish",
            re.I,
        ),
        "Denmark",
    ),
    (
        re.compile(
            r"\.se/|sweden|swedish|umu\.se|government\.se|riksdag|naturvardsverket|riksrevisionen|domstol\.se|lup\.lub\.lu\.se",
            re.I,
        ),
        "Sweden",
    ),
    (
        re.compile(
            r"\.fi/|finland|finnish|vttresearch|valtioneuvosto\.fi|defmin\.fi|eduskunta\.fi|arcticfinland|vtt\.fi|helsinki\.fi|bof\.fi|fiia\.fi|ulapland\.fi|raja\.fi",
            re.I,
        ),
        "Finland",
    ),
    (
        re.compile(
            r"arctic\.gov|state\.gov|whitehouse|noaa\.gov|nsf\.gov|doi\.gov|dni\.gov|treasury\.gov|defense\.gov|usni\.org|csis\.org|tedstevens|uscg\.mil|army\.mil|af\.mil|gao\.gov|usgs\.gov|boem\.gov|federalregister\.gov|\.alaska\.gov|cmts\.gov|sullivan\.senate|murkowski\.senate|uaf\.edu|energy\.gov|cisa\.gov|dhs\.gov|cfr\.org|irp\.fas\.org|wilson.*center|belfercenter|truman.*project|iarpccollaborations",
            re.I,
        ),
        "US",
    ),
    (
        re.compile(
            r"gov\.uk|parliament\.uk|rusi\.org|bas\.ac\.uk|chathamhouse|ukdefencejournal|mod\.uk",
            re.I,
        ),
        "UK",
    ),
    (re.compile(r"china|chinese|mfa\.gov\.cn|gov\.cn|xinhua|prc", re.I), "China"),
]

# Title-based patterns for local docs (file:// URLs) where URL gives no country signal
_TITLE_COUNTRY_PATTERNS = [
    (
        re.compile(
            r"\bDOD\b|Department of Defense|Air Force|Coast Guard|USCG|U\.S\.|GAO-|NOAA|BOEM|USGS|NSF|Ted Stevens|Alaska|Congress\.gov|NSPD|DHS\b|CMTS|Blue\s*Arctic|IARPC",
            re.I,
        ),
        "US",
    ),
    (re.compile(r"\bRussia|Russian|Moscow|Kremlin", re.I), "Russia"),
    (re.compile(r"\bNorway|Norwegian", re.I), "Norway"),
    (re.compile(r"\bDenmark|Danish|Greenland", re.I), "Denmark"),
    (re.compile(r"\bSweden|Swedish", re.I), "Sweden"),
    (re.compile(r"\bFinland|Finnish", re.I), "Finland"),
    (re.compile(r"\bIceland|Icelandic", re.I), "Iceland"),
    (re.compile(r"\bCanada|Canadian", re.I), "Canada"),
    (re.compile(r"\bChina|Chinese|PRC\b|Beijing", re.I), "China"),
    (re.compile(r"\bUnited Kingdom|Britain|British|UK\b", re.I), "UK"),
]


# ── Document type classification ──
_DOC_TYPE_PATTERNS = [
    (re.compile(r"treaty|convention|protocol|agreement|accord", re.I), "treaty"),
    (
        re.compile(
            r"\bact\b|statute|regulation|code of|law\b|decree|executive\s*order|directive|proclamation",
            re.I,
        ),
        "legislation",
    ),
    (
        re.compile(
            r"strategy|strategic|policy|white\s*paper|doctrine|framework|plan\b|roadmap|national\s*security",
            re.I,
        ),
        "strategy",
    ),
    (
        re.compile(
            r"journal|review|research|study|working\s*paper|thesis|dissertation", re.I
        ),
        "academic",
    ),
    (
        re.compile(
            r"analysis|commentary|brief|assessment|evaluation|overview|fact\s*sheet|testimony",
            re.I,
        ),
        "commentary",
    ),
    (
        re.compile(
            r"news|press|release|statement|announcement|reuters|tass|xinhua", re.I
        ),
        "news",
    ),
]

_INSTRUMENT_PATTERNS = [
    (
        re.compile(
            r"unclos|law\s*of\s*the\s*sea|montego\s*bay|article\s*\d+.*unclos", re.I
        ),
        "UNCLOS",
    ),
    (
        re.compile(
            r"\bnato\b|north\s*atlantic|collective\s*defense|allied\s*command", re.I
        ),
        "NATO",
    ),
    (re.compile(r"arctic\s*council|caff|eppr|pame|sdwg|amap", re.I), "Arctic Council"),
    (re.compile(r"\bimo\b|marpol|solas|polar\s*code|stcw|mepc", re.I), "IMO"),
    (re.compile(r"ilo\s*(convention)?\s*169|indigenous.*convention", re.I), "ILO 169"),
    (re.compile(r"svalbard|spitsbergen", re.I), "Svalbard Treaty"),
    (re.compile(r"un\s*charter|united\s*nations\s*charter", re.I), "UN Charter"),
    (
        re.compile(r"paris\s*agreement|unfccc|climate\s*convention", re.I),
        "Paris Agreement",
    ),
    (
        re.compile(r"search\s*and\s*rescue|sar\s*agreement|aeronautical.*sar", re.I),
        "SAR Agreement",
    ),
    (re.compile(r"continental\s*shelf\s*commission|clcs|outer\s*limits", re.I), "CLCS"),
]


def _classify_doc_type(title: str, url: str) -> str | None:
    """Classify document type from title and URL patterns."""
    combined = f"{title} {url}".lower()
    for pat, doc_type in _DOC_TYPE_PATTERNS:
        if pat.search(combined):
            return doc_type
    return None


def _classify_instrument(title: str, url: str, content_preview: str = "") -> str | None:
    """Classify which legal instrument/framework a document relates to."""
    combined = f"{title} {url} {content_preview}".lower()
    for pat, instrument in _INSTRUMENT_PATTERNS:
        if pat.search(combined):
            return instrument
    return None


def _detect_source_country(url: str, title: str = "") -> str | None:
    """Detect country from source URL patterns, falling back to title patterns.

    URL patterns are tried first (highest confidence).  If no URL match is found,
    title patterns are used as a fallback for ALL sources — not just local files —
    so web-hosted docs on CDNs or generic domains are tagged when the title is
    unambiguous (e.g. "NOAA Arctic Strategy" hosted on an unknown domain → US).
    """
    for pat, country in _URL_COUNTRY_PATTERNS:
        if pat.search(url):
            return country
    if title:
        for pat, country in _TITLE_COUNTRY_PATTERNS:
            if pat.search(title):
                return country
    return None


def _detect_language(text: str) -> str:
    """Detect language — delegates to shared detect_language() in text_utils.

    Uses Unicode script analysis instead of naive non-ASCII ratio, so Nordic
    text (Norwegian ø/å, Swedish ä/ö) is correctly classified as Latin-script
    and fully indexed for BM25 search.
    """
    return detect_language(text)


def _content_hash(text: str) -> str:
    """SHA-256 hash of content for freshness tracking."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _store_source(
    cur,
    source_id: str,
    title: str,
    final_url: str,
    fetched_at: str,
    content_hash: str = "",
    content_preview: str = "",
):
    country = _detect_source_country(final_url, title=title or "")
    doc_type = _classify_doc_type(title or "", final_url)
    instrument = _classify_instrument(title or "", final_url, content_preview)
    source_perspective = _derive_source_perspective(doc_type, final_url, title or "")
    cur.execute(
        "INSERT INTO sources(source_id,title,canonical_url,tier,fetched_at,country,content_hash,last_checked,doc_type,instrument,source_perspective) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(source_id) DO UPDATE SET "
        "title=excluded.title, canonical_url=excluded.canonical_url, "
        "content_hash=excluded.content_hash, last_checked=excluded.last_checked, "
        "doc_type=excluded.doc_type, instrument=excluded.instrument, "
        "source_perspective=excluded.source_perspective",
        (
            source_id,
            title or final_url,
            final_url,
            "curated",
            fetched_at,
            country,
            content_hash,
            fetched_at,
            doc_type,
            instrument,
            source_perspective,
        ),
    )


def _store_parent_and_children(
    cur,
    source_id: str,
    parent_id: str,
    parent_text: str,
    loc_repr: str,
    section_path: str = "",
    heading: str = "",
    ordinal_in_section: int = 0,
) -> int:
    """Store a parent chunk and its child sub-chunks for retrieval.

    Parent (2048 chars) goes into parent_chunks for LLM context.
    Children (512 chars) go into chunks + chunks_fts for BM25/vector search.
    FTS5 indexes enriched text (heading | section_path: body) for richer BM25.
    Returns the number of child chunks stored.
    """
    clean_parent = sanitize_chunk(parent_text)
    if not clean_parent or len(clean_parent) < 80 or is_garbled(clean_parent):
        return 0

    # Store parent with language detection + section metadata
    lang = _detect_language(clean_parent)
    cur.execute(
        "INSERT OR REPLACE INTO parent_chunks"
        "(chunk_id, source_id, text, location, language, section_path, heading) "
        "VALUES(?,?,?,?,?,?,?)",
        (parent_id, source_id, clean_parent, loc_repr, lang, section_path, heading),
    )

    # On re-ingest, delete existing children + FTS rows for this parent
    # so stale chunks don't persist when parent text changes.
    existing_child_rowids = [
        row[0]
        for row in cur.execute(
            "SELECT rowid FROM chunks WHERE parent_chunk_id = ?", (parent_id,)
        ).fetchall()
    ]
    if existing_child_rowids:
        placeholders = ",".join("?" * len(existing_child_rowids))
        cur.execute(
            f"DELETE FROM chunks_fts WHERE rowid IN ({placeholders})",
            existing_child_rowids,
        )
        cur.execute("DELETE FROM chunks WHERE parent_chunk_id = ?", (parent_id,))

    # Split into children — FTS indexes ALL languages.
    # Non-English body text is indexed with English heading/section_path so BM25
    # can discover the chunk via its English metadata. The original text is preserved
    # for the LLM, and vector search already handles multilingual retrieval.
    children = _chunk_text(
        clean_parent, max_chars=CHILD_MAX_CHARS, overlap_chars=CHILD_OVERLAP_CHARS
    )
    count = 0
    for sub_idx, child_text in enumerate(children, 1):
        child_clean = sanitize_chunk(child_text)
        if not child_clean or len(child_clean) < 50 or is_garbled(child_clean):
            continue
        child_id = f"{parent_id}:S{sub_idx}"
        cur.execute(
            "INSERT INTO chunks"
            "(source_id, chunk_id, text, location, parent_chunk_id, section_path, heading, ordinal_in_section) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                source_id,
                child_id,
                child_clean,
                loc_repr,
                parent_id,
                section_path,
                heading,
                ordinal_in_section + sub_idx - 1,
            ),
        )
        # Index in FTS for BM25 search
        if lang == "en":
            fts_text = build_fts_text(heading, section_path, child_clean)
        else:
            fts_text = build_fts_text(heading, section_path, "")
        cur.execute(
            "INSERT INTO chunks_fts(rowid, text) VALUES(last_insert_rowid(), ?)",
            (fts_text,),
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


async def _fetch_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    method: str = "GET",
    max_retries: int = 3,
    base_delay: float = 1.0,
) -> httpx.Response:
    """GET/HEAD with exponential backoff on 429/5xx + network errors.

    The previous code treated every transient httpx error as terminal and
    dropped the URL forever (incremental mode won't retry it). Real-world
    crawls need at least a few retries because public sites rate-limit
    bursts and transiently 5xx during reloads.
    """
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            r = (
                await client.head(url, follow_redirects=True)
                if method == "HEAD"
                else await client.get(url)
            )
            if r.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError(
                    f"{r.status_code} {r.reason_phrase}",
                    request=r.request,
                    response=r,
                )
            r.raise_for_status()
            return r
        except (
            httpx.HTTPStatusError,
            httpx.ConnectError,
            httpx.ReadTimeout,
            httpx.ConnectTimeout,
            httpx.RemoteProtocolError,
        ) as exc:
            last_exc = exc
            if attempt >= max_retries:
                break
            # 429 Retry-After header when the server tells us how long to wait
            retry_after = 0.0
            resp = getattr(exc, "response", None)
            if resp is not None:
                ra = resp.headers.get("retry-after")
                if ra:
                    try:
                        retry_after = float(ra)
                    except ValueError:
                        retry_after = 0.0
            delay = max(
                retry_after,
                base_delay * (2**attempt) + random.uniform(0, 0.25),
            )
            await asyncio.sleep(delay)
    assert last_exc is not None
    raise last_exc


# ── HTML worker ──
async def _process_html(
    client: httpx.AsyncClient, url: str, con: sqlite3.Connection, stats: Stats
):
    r = await _fetch_with_retry(client, url)
    r.raise_for_status()
    final_url = canonicalize_url(str(r.url))

    source_id = cid(final_url)
    fetched_at = datetime.datetime.now(datetime.UTC).isoformat()
    sections, title = _extract_html_sections(r.text)

    async with stats.lock:
        cur = con.cursor()
        c_hash = _content_hash(r.text)
        full_text = "\n\n".join(sections)
        _store_source(
            cur,
            source_id,
            title,
            final_url,
            fetched_at,
            c_hash,
            content_preview=full_text[:2000],
        )
        # Segment by legal/policy structure
        doc_sections = segment_document(full_text, title)
        parent_idx = 0
        for sec in doc_sections:
            for parent_text in _chunk_text(
                sec.text, max_chars=PARENT_MAX_CHARS, overlap_chars=PARENT_OVERLAP_CHARS
            ):
                parent_idx += 1
                parent_id = f"{source_id}:C{parent_idx}"
                _store_parent_and_children(
                    cur,
                    source_id,
                    parent_id,
                    parent_text,
                    json.dumps(
                        {
                            "type": "html",
                            "section": sec.heading[:80] if sec.heading else "",
                        }
                    ),
                    section_path=sec.section_path,
                    heading=sec.heading,
                    ordinal_in_section=sec.ordinal,
                )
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
    r = await _fetch_with_retry(client, url)
    r.raise_for_status()
    final_url = canonicalize_url(str(r.url))

    source_id = cid(final_url)
    fetched_at = datetime.datetime.now(datetime.UTC).isoformat()

    # Offload CPU-bound PDF parsing to thread pool
    loop = asyncio.get_running_loop()
    pages, title = await loop.run_in_executor(executor, _extract_pdf_pages, r.content)

    async with stats.lock:
        cur = con.cursor()
        c_hash = _content_hash(r.content.hex())
        # Build content preview from first few pages for instrument classification
        pdf_preview = " ".join(text for _, text in pages[:3])[:2000]
        _store_source(
            cur,
            source_id,
            title,
            final_url,
            fetched_at,
            c_hash,
            content_preview=pdf_preview,
        )
        for page_num, page_text in pages:
            if not page_text.strip():
                continue
            # Segment each page by legal/policy structure then chunk within sections
            page_sections = segment_document(page_text, title)
            for sec in page_sections:
                for idx, parent_text in enumerate(
                    _chunk_text(
                        sec.text,
                        max_chars=PARENT_MAX_CHARS,
                        overlap_chars=PARENT_OVERLAP_CHARS,
                    )
                ):
                    parent_id = f"{source_id}:P{page_num}:C{idx + 1}"
                    _store_parent_and_children(
                        cur,
                        source_id,
                        parent_id,
                        parent_text,
                        json.dumps(
                            {
                                "type": "pdf",
                                "page": page_num,
                                "section": sec.heading[:80] if sec.heading else "",
                            }
                        ),
                        section_path=sec.section_path,
                        heading=sec.heading,
                        ordinal_in_section=sec.ordinal,
                    )
        con.commit()
        stats.pdf_ok += 1
        print(f"  PDF  [{stats.pdf_ok}] {final_url}")


# ── Classify URLs by content type (HEAD request) ──
async def _classify_url(client: httpx.AsyncClient, url: str) -> tuple[str, str]:
    """Returns (url, 'html' | 'pdf' | 'skip')."""
    try:
        r = await _fetch_with_retry(client, url, method="HEAD", max_retries=2)
        ctype = (r.headers.get("content-type") or "").lower()
        final = str(r.url).lower()
        if "application/pdf" in ctype or final.endswith(".pdf"):
            return (url, "pdf")
        return (url, "html")
    except Exception as e:
        log.warning(
            "URL classification failed for %s, falling back to extension heuristic: %s",
            url,
            e,
        )
        # Fall back to extension heuristic
        if url.lower().endswith(".pdf"):
            return (url, "pdf")
        return (url, "html")


async def _run_pipeline(urls: list[str], con: sqlite3.Connection, stats: Stats):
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

        all_tasks = [html_worker(u) for u in html_urls] + [
            pdf_worker(u) for u in pdf_urls
        ]
        await asyncio.gather(*all_tasks)

    executor.shutdown(wait=True)


def _get_existing_urls(con: sqlite3.Connection) -> set[str]:
    """Get URLs already ingested in the DB."""
    try:
        return {
            r[0]
            for r in con.execute("SELECT canonical_url FROM sources").fetchall()
            if r[0]
        }
    except Exception as e:
        log.warning("Failed to query existing URLs from DB: %s", e)
        return set()


def _sweep_fts_orphans(con: sqlite3.Connection) -> int:
    """Delete chunks_fts rows whose rowid no longer maps to any chunks row.

    Runs cheaply as a LEFT JOIN; self-heals orphans left behind by prior
    partial failures (the original _clear_curated_url_sources committed per
    batch of 500 and could leave FTS rows behind on error).
    """
    cur = con.cursor()
    try:
        cur.execute(
            "DELETE FROM chunks_fts "
            "WHERE rowid IN ("
            "  SELECT f.rowid FROM chunks_fts f "
            "  LEFT JOIN chunks c ON c.rowid = f.rowid "
            "  WHERE c.rowid IS NULL"
            ")"
        )
        removed = cur.rowcount
        con.commit()
        if removed:
            print(f"  Swept {removed} orphan chunks_fts rows")
        return int(removed or 0)
    except Exception as e:
        con.rollback()
        print(f"  WARN: FTS orphan sweep failed: {e}")
        return 0


def _clear_curated_url_sources(con: sqlite3.Connection) -> int:
    """Delete all URL-sourced (non-local) data before a full re-ingest.

    Clears chunks, parent_chunks, chunk_embeddings, chunks_fts, and sources
    for every source with tier != 'local'. This prevents UNIQUE constraint
    errors and FTS5 rowid orphans when re-inserting the same chunk_ids.

    The entire cleanup runs in a single transaction so any failure rolls
    back to a consistent state — a prior implementation committed per batch
    of 500, which left the DB half-cleared (and FTS5 orphaned) on error.
    Returns the number of sources cleared.
    """
    cur = con.cursor()
    url_source_ids = [
        r[0]
        for r in cur.execute(
            "SELECT source_id FROM sources WHERE tier != 'local'"
        ).fetchall()
    ]
    if not url_source_ids:
        return 0

    print(
        f"  Clearing {len(url_source_ids)} existing URL sources before full re-ingest..."
    )
    # Batch size only bounds SQL parameter count per statement; the whole
    # operation commits or rolls back as one transaction.
    BATCH = 500
    cleared = 0
    try:
        cur.execute("BEGIN IMMEDIATE")
        for i in range(0, len(url_source_ids), BATCH):
            batch = url_source_ids[i : i + BATCH]
            ph = ",".join("?" for _ in batch)
            # chunks_fts is a plain FTS5 virtual table (no content=chunks),
            # so deletes don't cascade. Collect the rowids for this batch
            # BEFORE deleting chunks and remove the matching FTS rows first.
            chunk_rowids = [
                r[0]
                for r in cur.execute(
                    f"SELECT rowid FROM chunks WHERE source_id IN ({ph})",
                    batch,
                ).fetchall()
            ]
            if chunk_rowids:
                rph = ",".join("?" for _ in chunk_rowids)
                cur.execute(
                    f"DELETE FROM chunks_fts WHERE rowid IN ({rph})",
                    chunk_rowids,
                )
            cur.execute(
                f"DELETE FROM chunk_embeddings WHERE chunk_id IN "
                f"(SELECT chunk_id FROM chunks WHERE source_id IN ({ph}))",
                batch,
            )
            cur.execute(f"DELETE FROM chunks WHERE source_id IN ({ph})", batch)
            cur.execute(f"DELETE FROM parent_chunks WHERE source_id IN ({ph})", batch)
            cur.execute(f"DELETE FROM sources WHERE source_id IN ({ph})", batch)
            cleared += len(batch)
            print(
                f"  Prepared {min(cleared, len(url_source_ids))}/{len(url_source_ids)} sources"
            )
        con.commit()
        print(f"  Committed cleanup of {cleared} sources")
    except Exception as e:
        con.rollback()
        print(f"  ERROR: Cleanup rolled back (no partial state left behind): {e}")
        raise

    return cleared


def _run_metadata_validation(con: sqlite3.Connection, *, strict: bool) -> None:
    """Run the canonical source-row validator over the corpus + print a
    compact report. In ``strict`` mode, raise ``SystemExit(1)`` if any
    rows fail so CI / release pipelines can block a bad ingest."""
    try:
        from app.ingestion.validators import validate_rows
    except ImportError as exc:
        print(f"WARN: validator unavailable ({exc}) — skipping metadata check")
        return

    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM sources").fetchall()]
    finally:
        con.row_factory = None

    report = validate_rows(rows)
    print(
        f"\nMetadata validation: {report['invalid']}/{report['total']} invalid"
    )
    if report["invalid"]:
        print("  Violations by field:")
        for field, count in report["violations_by_field"].items():
            print(f"    {field:<22s} {count}")
        if report["examples"]:
            print("  Examples (up to 20):")
            for ex in report["examples"][:5]:
                print(f"    {ex['source_id']}: {ex['violations']}")
            if len(report["examples"]) > 5:
                print(f"    …and {len(report['examples']) - 5} more")
        if strict:
            raise SystemExit(
                f"STRICT: refusing to finalize ingest — {report['invalid']} invalid rows"
            )


def _write_artifact_manifest(db_path: str, *, include_hash: bool) -> None:
    """Pin the curated DB's row counts + SHA-256 next to the file so the
    runtime's readiness probe can verify the index it loaded matches the
    one we just built."""
    try:
        from app.ingestion.manifest import (
            build_artifact_manifest,
            write_manifest,
        )
    except ImportError as exc:
        print(f"WARN: manifest writer unavailable ({exc}) — skipping")
        return
    manifest = build_artifact_manifest(db_path, include_hash=include_hash)
    if manifest.get("status") != "ok":
        print(
            f"WARN: cannot write manifest — status={manifest.get('status')!r} "
            f"reason={manifest.get('reason')!r}"
        )
        return
    out = write_manifest(db_path, manifest)
    print(f"\nArtifact manifest written: {out}")
    print(
        f"  sources={manifest.get('sources')}  "
        f"chunks={manifest.get('chunks')}  "
        f"embeddings={manifest.get('embeddings')}"
    )


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Ingest curated sources")
    parser.add_argument(
        "--full",
        action="store_true",
        help="Re-ingest all URLs (default: incremental, skip existing)",
    )
    parser.add_argument(
        "--retry",
        action="store_true",
        help="Only retry URLs that failed last time (not in DB)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Fail with exit 1 if post-ingest metadata validation finds any "
            "invalid rows. Default: log violations but continue."
        ),
    )
    parser.add_argument(
        "--skip-manifest-hash",
        action="store_true",
        help=(
            "Skip full-file SHA-256 when writing the artifact manifest "
            "(fast iteration; always run a full build before prod deploy)."
        ),
    )
    args = parser.parse_args()

    if not os.path.exists(SOURCE_REGISTRY_PATH):
        print(
            f"ERROR: {SOURCE_REGISTRY_PATH} not found. Run extract_links_from_docx.py first."
        )
        raise SystemExit(1)

    allow = _load_allowlist_domains()
    print(f"Allowlist: {len(allow)} domains")

    # check_same_thread=False because the async pipeline below shares this
    # connection across HTML/PDF worker tasks. busy_timeout absorbs WAL lock
    # contention so concurrent writes wait instead of failing with
    # SQLITE_BUSY mid-batch and rolling back partial commits.
    con = sqlite3.connect(CURATED_DB_PATH, check_same_thread=False)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error as e:
        print(f"WARN: ingest PRAGMA setup failed: {e}")

    # Self-heal any accumulated FTS orphans from prior partial failures
    # before starting a new ingest run.
    _sweep_fts_orphans(con)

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
            print(
                f"Incremental: skipping {skipped_existing} already-ingested URLs ({len(urls)} new)"
            )
    else:
        print(
            "Full mode: this will DELETE all existing URL sources and re-ingest from scratch."
        )
        confirm = input("Are you sure? Type 'yes' to continue: ").strip().lower()
        if confirm != "yes":
            print("Aborted.")
            con.close()
            return
        print("Clearing existing URL sources...")
        _clear_curated_url_sources(con)

    print(
        f"Registry: {len(all_urls)} URLs ({filtered} filtered by allowlist, {len(urls)} to process)"
    )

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

        # ── Post-ingest metadata validation ────────────────────────────
        # Runs the canonical validator against every ``sources`` row so a
        # broken classifier (e.g. one that emits an unknown instrument)
        # surfaces at ingest time, not at query time. Non-strict by
        # default so legacy rows don't block a new ingest; ``--strict``
        # promotes violations to a non-zero exit.
        _run_metadata_validation(con, strict=args.strict)
    finally:
        con.close()

    total = stats.html_ok + stats.pdf_ok
    print(
        f"\nDone: {total} ingested (HTML: {stats.html_ok}, PDF: {stats.pdf_ok}), {stats.skipped} skipped"
    )

    # ── Artifact manifest ──────────────────────────────────────────────
    # Pins counts + ingestion meta for the readiness probe. We skip the
    # full-file SHA-256 when the caller passes ``--skip-manifest-hash``
    # because a 4 GB hash adds minutes to each ingest; the hash is only
    # needed before prod deploy, not during iteration.
    _write_artifact_manifest(CURATED_DB_PATH, include_hash=not args.skip_manifest_hash)


if __name__ == "__main__":
    main()
