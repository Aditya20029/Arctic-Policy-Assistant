"""
RSS/Atom feed ingestion pipeline — auto-discovers and ingests new articles
from authoritative Arctic policy feeds.

Pipeline:
  RSS/Atom feed → parse entries → canonicalize URLs → dedupe by URL+hash →
  fetch new/changed pages → sanitize → chunk → index into SQLite + FTS5

Usage:
    python scripts/rss_ingest.py [--feeds data/rss_feeds.yaml] [--db-path data/curated.db]
    python scripts/rss_ingest.py --dry-run  # show what would be ingested
"""

import argparse
import asyncio
import datetime
import hashlib
import io
import logging
import os
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import httpx
import yaml

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import CURATED_DB_PATH
from app.text_utils import (
    sanitize_text,
    sanitize_chunk,
    is_garbled,
    canonicalize_url as _shared_canonicalize_url,
    canonical_source_id,
)

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")

FETCH_TIMEOUT = 20.0
MAX_CONCURRENT = 8

# ── Chunking constants (match ingest_curated.py) ──
PARENT_MAX_CHARS = 2048
PARENT_OVERLAP_CHARS = 400
CHILD_MAX_CHARS = 512
CHILD_OVERLAP_CHARS = 100

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# UTM and tracking params to strip during URL canonicalization
_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref",
        "source",
    }
)


# ── URL canonicalization (delegates to shared utility) ──


def canonicalize_url(url: str) -> str:
    """Normalize URL — delegates to shared canonicalize_url() in app/text_utils.py."""
    return _shared_canonicalize_url(url)


def _content_hash(text: str) -> str:
    """SHA-256 content hash for deduplication."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _source_id(url: str) -> str:
    """Generate source ID — delegates to shared canonical_source_id()."""
    return canonical_source_id(url)


# ── RSS/Atom parsing ──


def parse_feed(xml_text: str) -> list[dict]:
    """Parse RSS 2.0 or Atom feed XML into a list of entry dicts.

    Returns list of: {"url": str, "title": str, "published": str|None, "summary": str|None}
    """
    entries = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("Feed XML parse error: %s", exc)
        return []

    # Strip namespace prefixes for easier traversal

    # RSS 2.0: <rss><channel><item>
    for item in root.iter("item"):
        link = _get_text(item, "link")
        title = _get_text(item, "title")
        pub_date = _get_text(item, "pubDate")
        summary = _get_text(item, "description")
        if link:
            entries.append(
                {
                    "url": link.strip(),
                    "title": (title or "").strip(),
                    "published": pub_date,
                    "summary": (summary or "")[:500],
                }
            )

    # Atom: <feed><entry>
    for entry in root.iter("{http://www.w3.org/2005/Atom}entry"):
        link_el = entry.find("{http://www.w3.org/2005/Atom}link[@rel='alternate']")
        if link_el is None:
            link_el = entry.find("{http://www.w3.org/2005/Atom}link")
        link = link_el.get("href", "") if link_el is not None else ""
        title_el = entry.find("{http://www.w3.org/2005/Atom}title")
        title = title_el.text if title_el is not None else ""
        pub_el = entry.find("{http://www.w3.org/2005/Atom}published")
        if pub_el is None:
            pub_el = entry.find("{http://www.w3.org/2005/Atom}updated")
        published = pub_el.text if pub_el is not None else None
        summary_el = entry.find("{http://www.w3.org/2005/Atom}summary")
        summary = summary_el.text if summary_el is not None else ""
        if link:
            entries.append(
                {
                    "url": link.strip(),
                    "title": (title or "").strip(),
                    "published": published,
                    "summary": (summary or "")[:500],
                }
            )

    return entries


def _get_text(element, tag: str) -> str | None:
    """Get text content of a child element."""
    el = element.find(tag)
    return el.text if el is not None else None


# ── Chunking (mirrors ingest_curated.py) ──


def _chunk_text(
    text: str, max_chars: int = 2048, overlap_chars: int = 400
) -> list[str]:
    """Split text into chunks respecting sentence boundaries."""
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    sentences = _SENTENCE_END.split(text)
    chunks = []
    current = ""

    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if current and len(current) + len(sent) + 1 > max_chars:
            chunks.append(current.strip())
            if overlap_chars > 0 and len(current) > overlap_chars:
                tail = current[-(overlap_chars + 200) :]
                boundary = tail.find(". ")
                current = tail[boundary + 2 :] if boundary >= 0 else tail
            else:
                current = ""
        current = current + " " + sent if current else sent

    if current.strip():
        chunks.append(current.strip())
    return chunks


def _extract_html_text(html: str) -> tuple[str, str]:
    """Extract title and main text from HTML using BeautifulSoup."""
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        log.warning("BeautifulSoup not installed — raw text extraction")
        return "", html[:5000]

    soup = BeautifulSoup(html, "html.parser")

    # Title
    title = ""
    title_el = soup.find("title")
    if title_el:
        title = title_el.get_text(strip=True)

    # Remove non-content elements
    for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
        tag.decompose()

    # Try article content first, fallback to body
    article = soup.find("article") or soup.find("main") or soup.find("body")
    text = (
        article.get_text(separator="\n", strip=True)
        if article
        else soup.get_text(separator="\n", strip=True)
    )

    return title, sanitize_text(text)


# ── Published date parsing ──


def _parse_published_year(date_str: str | None) -> int | None:
    """Extract year from RSS/Atom date string."""
    if not date_str:
        return None
    # Try to find a 4-digit year
    match = re.search(r"(20\d{2})", date_str)
    return int(match.group(1)) if match else None


def _do_chunk_and_index(cur, source_id: str, title: str, text: str) -> int:
    """Chunk text into parent/child chunks and index for FTS5. Returns child count."""
    parent_chunks = _chunk_text(
        text, max_chars=PARENT_MAX_CHARS, overlap_chars=PARENT_OVERLAP_CHARS
    )
    child_count = 0
    for p_idx, parent_text in enumerate(parent_chunks, 1):
        clean_parent = sanitize_chunk(parent_text)
        if not clean_parent or len(clean_parent) < 80 or is_garbled(clean_parent):
            continue

        parent_id = f"{source_id}:C{p_idx}"
        cur.execute(
            "INSERT OR REPLACE INTO parent_chunks"
            "(chunk_id, source_id, text, location, language, section_path, heading) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                parent_id,
                source_id,
                clean_parent,
                '{"type":"html"}',
                "en",
                "",
                title[:100],
            ),
        )

        children = _chunk_text(
            clean_parent, max_chars=CHILD_MAX_CHARS, overlap_chars=CHILD_OVERLAP_CHARS
        )
        for sub_idx, child_text in enumerate(children, 1):
            child_clean = sanitize_chunk(child_text)
            if not child_clean or len(child_clean) < 50 or is_garbled(child_clean):
                continue
            child_id = f"{parent_id}:S{sub_idx}"
            cur.execute(
                "INSERT OR IGNORE INTO chunks"
                "(source_id, chunk_id, text, location, parent_chunk_id, "
                "section_path, heading, ordinal_in_section) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    source_id,
                    child_id,
                    child_clean,
                    '{"type":"html"}',
                    parent_id,
                    "",
                    title[:100],
                    sub_idx,
                ),
            )
            if cur.rowcount > 0:
                # Index enriched text for BM25
                fts_text = f"{title[:100]}: {child_clean}" if title else child_clean
                cur.execute(
                    "INSERT INTO chunks_fts(rowid, text) VALUES(last_insert_rowid(), ?)",
                    (fts_text,),
                )
            child_count += 1
    return child_count


# ── Core ingestion ──


async def ingest_feed(
    client: httpx.AsyncClient,
    feed_config: dict,
    con: sqlite3.Connection,
    dry_run: bool = False,
) -> dict:
    """Process a single feed: fetch → parse → dedupe → ingest new entries.

    Returns stats dict: {new: int, skipped: int, updated: int, errors: int}
    """
    stats = {
        "new": 0,
        "skipped": 0,
        "updated": 0,
        "errors": 0,
        "not_modified_304": 0,
        "feed": feed_config["name"],
    }
    feed_url = feed_config["url"]
    tier = feed_config.get("tier", 2)
    default_country = feed_config.get("default_country")
    domain = feed_config.get("domain", "general")

    # Feed trust policy: cap ingestion per run for lower-tier feeds
    max_new_per_run = 50 if tier <= 1 else 10

    try:
        resp = await client.get(feed_url, timeout=FETCH_TIMEOUT)
        resp.raise_for_status()
    except Exception as exc:
        log.warning("Feed fetch failed [%s]: %s", feed_config["name"], exc)
        stats["errors"] = 1
        return stats

    entries = parse_feed(resp.text)
    log.info("Feed [%s]: %d entries found", feed_config["name"], len(entries))

    cur = con.cursor()

    for entry in entries:
        url = canonicalize_url(entry["url"])
        source_id = _source_id(url)

        # Check if source already exists (with etag/last_modified for conditional GET)
        existing = cur.execute(
            "SELECT content_hash, last_checked, etag, last_modified_header FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()

        if dry_run:
            if existing:
                stats["skipped"] += 1
            else:
                stats["new"] += 1
                log.info("  [NEW] %s — %s", entry["title"][:60], url[:80])
            continue

        now_iso = datetime.datetime.now(datetime.UTC).isoformat()[:19]

        if existing:
            # Check if stale enough to re-check (>24 h since last_checked)
            stale = False
            if existing["last_checked"]:
                try:
                    last_dt = datetime.datetime.fromisoformat(existing["last_checked"])
                    stale = (
                        datetime.datetime.now(datetime.UTC) - last_dt
                    ).total_seconds() > 86400
                except (ValueError, TypeError):
                    stale = True
            else:
                stale = True

            if not stale:
                # Recently checked — skip
                stats["skipped"] += 1
                continue

            # Stale source — conditional GET to check for updates
            fetch_headers = {}
            if existing["etag"]:
                fetch_headers["If-None-Match"] = existing["etag"]
            if existing["last_modified_header"]:
                fetch_headers["If-Modified-Since"] = existing["last_modified_header"]

            try:
                page_resp = await client.get(
                    url,
                    timeout=FETCH_TIMEOUT,
                    follow_redirects=True,
                    headers=fetch_headers,
                )
                if page_resp.status_code == 304:
                    # Not Modified — content unchanged, update last_checked
                    stats["not_modified_304"] += 1
                    cur.execute(
                        "UPDATE sources SET last_checked = ?, etag = COALESCE(?, etag), "
                        "last_modified_header = COALESCE(?, last_modified_header) "
                        "WHERE source_id = ?",
                        (
                            now_iso,
                            page_resp.headers.get("etag"),
                            page_resp.headers.get("last-modified"),
                            source_id,
                        ),
                    )
                    continue
                page_resp.raise_for_status()
            except Exception as exc:
                log.warning("  Conditional GET failed [%s]: %s", url[:60], exc)
                cur.execute(
                    "UPDATE sources SET last_checked = ? WHERE source_id = ?",
                    (now_iso, source_id),
                )
                stats["skipped"] += 1
                continue

            # Check if content actually changed
            new_hash = _content_hash(page_resp.text)
            if new_hash == existing["content_hash"]:
                # Same content — update last_checked + cache headers
                cur.execute(
                    "UPDATE sources SET last_checked = ?, etag = ?, last_modified_header = ? "
                    "WHERE source_id = ?",
                    (
                        now_iso,
                        page_resp.headers.get("etag"),
                        page_resp.headers.get("last-modified"),
                        source_id,
                    ),
                )
                stats["skipped"] += 1
                continue

            # Content changed — update source and re-chunk
            stats["updated"] += 1
            log.info("  [UPDATED] %s — content changed", url[:60])
            # Update source record with new hash and cache headers
            cur.execute(
                "UPDATE sources SET content_hash = ?, last_checked = ?, "
                "etag = ?, last_modified_header = ? WHERE source_id = ?",
                (
                    new_hash,
                    now_iso,
                    page_resp.headers.get("etag"),
                    page_resp.headers.get("last-modified"),
                    source_id,
                ),
            )
            # Delete old chunks and re-ingest below (fall through to chunking)
            cur.execute("DELETE FROM chunks WHERE source_id = ?", (source_id,))
            cur.execute("DELETE FROM parent_chunks WHERE source_id = ?", (source_id,))
            # Re-extract text for chunking
            content_type = page_resp.headers.get("content-type", "")
            if "pdf" in content_type.lower():
                try:
                    from pypdf import PdfReader

                    reader = PdfReader(io.BytesIO(page_resp.content))
                    text = "\n".join(p.extract_text() or "" for p in reader.pages)
                    title = (
                        entry["title"] or f"PDF: {urlparse(url).path.split('/')[-1]}"
                    )
                except Exception:
                    continue
            else:
                title, text = _extract_html_text(page_resp.text)
                if not title:
                    title = entry["title"]

            if not text or len(text.strip()) < 100:
                continue

            # Jump to chunking below (re-use the common chunking path)
            _do_chunk_and_index(cur, source_id, title, text)
            continue

        # ── New source ──

        # Feed trust policy: stop ingesting if cap reached
        if stats["new"] >= max_new_per_run:
            log.info(
                "  Feed trust cap reached (%d new for tier %d), stopping",
                max_new_per_run,
                tier,
            )
            break

        try:
            page_resp = await client.get(
                url, timeout=FETCH_TIMEOUT, follow_redirects=True
            )
            page_resp.raise_for_status()
        except Exception as exc:
            log.warning("  Page fetch failed [%s]: %s", url[:60], exc)
            stats["errors"] += 1
            continue

        final_url = str(page_resp.url)
        content_type = page_resp.headers.get("content-type", "")

        if "pdf" in content_type.lower():
            # PDF handling
            try:
                from pypdf import PdfReader

                reader = PdfReader(io.BytesIO(page_resp.content))
                text = "\n".join(p.extract_text() or "" for p in reader.pages)
                title = entry["title"] or f"PDF: {urlparse(url).path.split('/')[-1]}"
            except Exception as exc:
                log.warning("  PDF parse failed [%s]: %s", url[:60], exc)
                stats["errors"] += 1
                continue
        else:
            # HTML handling
            title, text = _extract_html_text(page_resp.text)
            if not title:
                title = entry["title"]

        if not text or len(text.strip()) < 100:
            log.debug(
                "  Skipping thin content [%s]: %d chars", url[:60], len(text or "")
            )
            stats["skipped"] += 1
            continue

        c_hash = _content_hash(text)
        fetched_at = datetime.datetime.now(datetime.UTC).isoformat()[:19]
        pub_year = _parse_published_year(entry.get("published"))

        # Determine doc_type from domain
        doc_type_map = {
            "governance": "official_policy_strategy",
            "diplomatic": "official_policy_strategy",
            "military": "official_policy_strategy",
            "maritime": "official_policy_strategy",
            "analytical": "analysis_commentary",
            "environmental": "academic_research",
            "general": "news_media",
        }
        doc_type = doc_type_map.get(domain, "news_media")

        # Authority tier based on feed tier
        authority_tier = min(tier, 2)

        # Extract cache headers for conditional GET on future runs
        resp_etag = page_resp.headers.get("etag")
        resp_last_modified = page_resp.headers.get("last-modified")

        # Insert source with cache headers and feed provenance
        cur.execute(
            "INSERT OR IGNORE INTO sources"
            "(source_id, title, canonical_url, tier, fetched_at, country, "
            "content_hash, last_checked, doc_type, authority_tier, published_year, "
            "source_perspective, etag, last_modified_header, discovered_via, feed_url) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                source_id,
                title[:200],
                final_url,
                "curated",
                fetched_at,
                default_country,
                c_hash,
                fetched_at,
                doc_type,
                authority_tier,
                pub_year,
                "official_primary" if tier == 1 else "foreign_analysis",
                resp_etag,
                resp_last_modified,
                "rss",
                feed_url,
            ),
        )

        # Chunk and index using shared helper
        child_count = _do_chunk_and_index(cur, source_id, title, text)

        stats["new"] += 1
        log.info(
            "  [INGESTED] %s — %d chunks from %s", title[:50], child_count, url[:60]
        )

    con.commit()
    return stats


async def run_ingestion(
    feeds_path: str,
    db_path: str,
    dry_run: bool = False,
) -> list[dict]:
    """Process all feeds from the YAML config."""
    with open(feeds_path, "r") as f:
        config = yaml.safe_load(f)

    feeds = config.get("feeds", [])
    if not feeds:
        log.warning("No feeds found in %s", feeds_path)
        return []

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    # Add discovered_via and feed_url columns if missing
    for col in ("discovered_via", "feed_url"):
        try:
            con.execute(f"ALTER TABLE sources ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass

    all_stats = []
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(FETCH_TIMEOUT),
        limits=httpx.Limits(max_connections=MAX_CONCURRENT),
    ) as client:
        for feed_config in feeds:
            stats = await ingest_feed(client, feed_config, con, dry_run=dry_run)
            all_stats.append(stats)

    con.close()
    return all_stats


def main():
    parser = argparse.ArgumentParser(
        description="RSS/Atom feed ingestion for Arctic policy corpus"
    )
    parser.add_argument(
        "--feeds",
        default=os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            "rss_feeds.yaml",
        ),
        help="Path to RSS feeds YAML config",
    )
    parser.add_argument("--db-path", default=CURATED_DB_PATH, help="Path to curated.db")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be ingested without writing",
    )
    args = parser.parse_args()

    if not os.path.exists(args.feeds):
        print(f"Feeds config not found: {args.feeds}")
        sys.exit(1)
    if not os.path.exists(args.db_path) and not args.dry_run:
        print(f"Database not found: {args.db_path}. Run scripts/init_db.py first.")
        sys.exit(1)

    stats = asyncio.run(run_ingestion(args.feeds, args.db_path, dry_run=args.dry_run))

    # Summary
    total_new = sum(s["new"] for s in stats)
    total_skipped = sum(s["skipped"] for s in stats)
    total_updated = sum(s["updated"] for s in stats)
    total_304 = sum(s["not_modified_304"] for s in stats)
    total_errors = sum(s["errors"] for s in stats)
    print("\nRSS Ingestion Summary:")
    print(f"  Feeds processed: {len(stats)}")
    print(f"  New sources: {total_new}")
    print(f"  Updated (changed): {total_updated}")
    print(f"  Not modified (304): {total_304}")
    print(f"  Skipped (existing): {total_skipped}")
    print(f"  Errors: {total_errors}")

    for s in stats:
        if s["new"] > 0 or s["updated"] > 0 or s["errors"] > 0:
            print(
                f"  [{s['feed']}] new={s['new']} upd={s['updated']} 304={s['not_modified_304']} skip={s['skipped']} err={s['errors']}"
            )


if __name__ == "__main__":
    main()
