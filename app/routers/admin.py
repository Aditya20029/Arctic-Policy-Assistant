"""Admin endpoints — corpus, treaties, freshness, languages, data-status."""

import asyncio
import logging
import os
import sqlite3

from fastapi import APIRouter, HTTPException

from app.config import CURATED_DB_PATH

logger = logging.getLogger(__name__)
router = APIRouter()


def _get_corpus_sync(offset: int = 0, limit: int = 50):
    """Sync helper — runs in thread pool via asyncio.to_thread(). Supports pagination."""
    from app.db_pool import get_connection

    con = get_connection(CURATED_DB_PATH)
    _total_sources_row = con.execute("SELECT COUNT(*) FROM sources").fetchone()
    total_sources = _total_sources_row[0] if _total_sources_row else 0
    sources = con.execute(
        "SELECT source_id, title, country, instrument, authority_tier, doc_type FROM sources LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    _chunks_count_row = con.execute("SELECT COUNT(*) FROM chunks").fetchone()
    chunks_count = _chunks_count_row[0] if _chunks_count_row else 0
    countries = sorted(
        set(
            r[0]
            for r in con.execute(
                "SELECT DISTINCT country FROM sources WHERE country IS NOT NULL AND country != ''"
            ).fetchall()
        )
    )
    instruments = sorted(
        set(
            r[0]
            for r in con.execute(
                "SELECT DISTINCT instrument FROM sources WHERE instrument IS NOT NULL AND instrument != ''"
            ).fetchall()
        )
    )
    return (
        [dict(r) for r in sources],
        chunks_count,
        countries,
        instruments,
        total_sources,
    )


@router.get("/admin/corpus")
async def admin_corpus(offset: int = 0, limit: int = 50):
    if not os.path.exists(CURATED_DB_PATH):
        return {"status": "no_database"}
    # Clamp limit to prevent abuse
    limit = min(max(1, limit), 200)
    offset = max(0, offset)
    try:
        (
            sources,
            chunks_count,
            countries,
            instruments,
            total_sources,
        ) = await asyncio.to_thread(_get_corpus_sync, offset, limit)
        return {
            "status": "ok",
            "summary": {
                "total_sources": total_sources,
                "total_chunks": chunks_count,
                "countries": countries,
                "instruments": instruments,
            },
            "sources": sources,
            "pagination": {
                "offset": offset,
                "limit": limit,
                "total": total_sources,
                "has_more": offset + limit < total_sources,
            },
        }
    except (sqlite3.Error, OSError) as e:
        logger.exception("admin_corpus failed")
        raise HTTPException(500, "Corpus query failed.") from e


def _get_treaties_sync():
    """Sync helper — runs in thread pool via asyncio.to_thread()."""
    from app.db_pool import get_connection

    con = get_connection(CURATED_DB_PATH)
    table_check = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='treaty_signatories'"
    ).fetchone()
    if not table_check:
        rows = con.execute(
            "SELECT DISTINCT instrument, country FROM sources WHERE instrument IS NOT NULL AND instrument != ''"
        ).fetchall()
        treaties: dict[str, list[dict]] = {}
        for r in rows:
            name = r["instrument"]
            if name not in treaties:
                treaties[name] = []
            treaties[name].append(
                {"country": r["country"], "signed_date": None, "ratified_date": None}
            )
        total = sum(len(v) for v in treaties.values())
        return {"status": "ok", "total_entries": total, "treaties": treaties}

    rows = con.execute(
        "SELECT instrument, country, status, date, notes FROM treaty_signatories"
    ).fetchall()
    treaties = {}
    for r in rows:
        name = r["instrument"]
        if name not in treaties:
            treaties[name] = []
        treaties[name].append(
            {
                "country": r["country"],
                "status": r["status"],
                "date": r["date"],
                "notes": r["notes"],
            }
        )
    return {"status": "ok", "total_entries": len(rows), "treaties": treaties}


@router.get("/admin/treaties")
async def admin_treaties():
    if not os.path.exists(CURATED_DB_PATH):
        return {"status": "no_database", "total_entries": 0, "treaties": {}}
    try:
        return await asyncio.to_thread(_get_treaties_sync)
    except (sqlite3.Error, OSError) as e:
        logger.exception("admin_treaties failed")
        raise HTTPException(500, "Treaty query failed.") from e


@router.get("/corpus/freshness")
async def corpus_freshness():
    try:
        from app.corpus_freshness import scan_corpus_freshness

        report = await asyncio.to_thread(scan_corpus_freshness)
        return report.to_dict()
    except (sqlite3.Error, OSError, ValueError) as e:
        logger.exception("corpus_freshness failed")
        raise HTTPException(500, "Freshness scan failed.") from e


def _get_corpus_languages_sync():
    """Sync helper — runs in thread pool via asyncio.to_thread()."""
    from app.multilang import analyze_corpus_languages
    from app.db_pool import get_connection

    con = get_connection(CURATED_DB_PATH)
    rows = con.execute("SELECT chunk_id, text FROM chunks LIMIT 500").fetchall()
    chunks = [{"chunk_id": r["chunk_id"], "text": r["text"]} for r in rows]
    report = analyze_corpus_languages(chunks)
    return report.to_dict()


@router.get("/corpus/languages")
async def corpus_languages():
    try:
        return await asyncio.to_thread(_get_corpus_languages_sync)
    except (sqlite3.Error, OSError, ValueError) as e:
        logger.exception("corpus_languages failed")
        raise HTTPException(500, "Language analysis failed.") from e


def _get_data_status_sync():
    """Sync helper — runs in thread pool via asyncio.to_thread()."""
    from app.db_pool import get_connection

    con = get_connection(CURATED_DB_PATH)
    _chunks_row = con.execute("SELECT COUNT(*) FROM chunks").fetchone()
    chunks = _chunks_row[0] if _chunks_row else 0
    _sources_row = con.execute("SELECT COUNT(*) FROM sources").fetchone()
    sources = _sources_row[0] if _sources_row else 0
    try:
        _obj_row = con.execute("SELECT COUNT(*) FROM objectives").fetchone()
        objectives = _obj_row[0] if _obj_row else 0
    except sqlite3.Error:
        logger.debug("objectives table missing or inaccessible")
        objectives = 0
    try:
        _emb_row = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()
        embeddings = _emb_row[0] if _emb_row else 0
    except sqlite3.Error:
        logger.debug("chunk_embeddings table missing or inaccessible")
        embeddings = 0
    try:
        meta = {
            r[0]: r[1]
            for r in con.execute("SELECT key, value FROM ingestion_meta").fetchall()
        }
    except sqlite3.Error:
        logger.debug("ingestion_meta table missing or inaccessible")
        meta = {}
    return chunks, sources, objectives, embeddings, meta


@router.get("/admin/data-status")
async def data_status():
    if not os.path.exists(CURATED_DB_PATH):
        return {"status": "no_database", "needs_reingest": True}

    try:
        chunks, sources, objectives, embeddings, meta = await asyncio.to_thread(
            _get_data_status_sync
        )
    except (sqlite3.Error, OSError):
        logger.exception("data_status failed")
        return {"status": "error", "error": "Internal data-status query failed."}

    needs_objectives = objectives == 0 and chunks > 0
    needs_embeddings = embeddings == 0 and chunks > 0
    needs_reingest = chunks == 0

    return {
        "status": "ok",
        "chunks": chunks,
        "sources": sources,
        "objectives": objectives,
        "embeddings": embeddings,
        "ingestion_meta": meta,
        "needs_reingest": needs_reingest,
        "needs_objectives": needs_objectives,
        "needs_embeddings": needs_embeddings,
        "recommendations": (
            (["Run: python scripts/ingest_curated.py"] if needs_reingest else [])
            + (
                ["Run: python scripts/build_objectives.py --mode heuristic"]
                if needs_objectives
                else []
            )
            + (["Run: python scripts/build_embeddings.py"] if needs_embeddings else [])
        ),
    }
