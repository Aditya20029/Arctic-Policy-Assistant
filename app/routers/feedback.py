"""Feedback endpoints — POST /feedback, GET /feedback/summary."""

import asyncio
import logging
import os
import sqlite3
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import OPS_DB_PATH
from app.text_utils import sanitize_text, safe_truncate

logger = logging.getLogger(__name__)
router = APIRouter()


class FeedbackRequest(BaseModel):
    endpoint: str = Field(
        ..., pattern="^(chat|scenario)$", description="Endpoint: 'chat' or 'scenario'"
    )
    request_text: str = Field(..., min_length=1, max_length=10000)
    response_json: str = Field("", max_length=50000)
    rating: int = Field(..., ge=1, le=5, description="Rating from 1 to 5")
    comment: str = Field("", max_length=2000)


def _save_feedback_sync(
    endpoint: str, request_text: str, response_json: str, rating: int, comment: str
):
    """Sync helper — runs in thread pool via asyncio.to_thread()."""
    from app.db_pool import get_connection

    con = get_connection(OPS_DB_PATH)
    con.execute(
        "CREATE TABLE IF NOT EXISTS feedback("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint TEXT, request_text TEXT, "
        "response_json TEXT, rating INTEGER, comment TEXT, created_at TEXT)"
    )
    con.execute(
        "INSERT INTO feedback(endpoint, request_text, response_json, rating, comment, created_at) VALUES(?,?,?,?,?,?)",
        (
            endpoint,
            safe_truncate(sanitize_text(request_text), 5000),
            response_json[:50000],
            rating,
            safe_truncate(sanitize_text(comment), 2000),
            time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )
    con.commit()


@router.post("/feedback")
async def submit_feedback(req: FeedbackRequest):
    # Rating range now enforced by Pydantic Field(ge=1, le=5)
    if not os.path.exists(OPS_DB_PATH):
        raise HTTPException(500, "Operations database not initialized.")

    try:
        await asyncio.to_thread(
            _save_feedback_sync,
            req.endpoint,
            req.request_text,
            req.response_json,
            req.rating,
            req.comment,
        )
    except (sqlite3.Error, OSError):
        logger.exception("Feedback save failed")
        raise HTTPException(500, "Failed to save feedback. Please try again.")

    return {"status": "ok", "message": "Feedback recorded. Thank you."}


def _get_feedback_summary_sync():
    """Sync helper — runs in thread pool via asyncio.to_thread()."""
    from app.db_pool import get_connection

    con = get_connection(OPS_DB_PATH)
    _total_row = con.execute("SELECT COUNT(*) FROM feedback").fetchone()
    total = _total_row[0] if _total_row else 0
    _avg_row = con.execute("SELECT AVG(rating) FROM feedback").fetchone()
    avg = (_avg_row[0] if _avg_row else 0) or 0
    by_ep = con.execute(
        "SELECT endpoint, COUNT(*) as cnt, AVG(rating) as avg_r FROM feedback GROUP BY endpoint"
    ).fetchall()
    low = con.execute(
        "SELECT endpoint, request_text, comment, rating, created_at FROM feedback WHERE rating <= 2 ORDER BY created_at DESC LIMIT 10"
    ).fetchall()
    return total, avg, by_ep, low


_EMPTY_FEEDBACK_SUMMARY = {
    "total": 0,
    "avg_rating": 0,
    "by_endpoint": {},
    "low_ratings": [],
}


@router.get("/feedback/summary")
async def feedback_summary():
    if not os.path.exists(OPS_DB_PATH):
        return dict(_EMPTY_FEEDBACK_SUMMARY)
    try:
        total, avg, by_ep, low = await asyncio.to_thread(_get_feedback_summary_sync)
    except (sqlite3.Error, OSError):
        # Use warning, not debug — silent failures here hide real DB problems
        # and the caller cannot distinguish "no data yet" from "broken backend".
        logger.warning("Feedback summary query failed, returning empty", exc_info=True)
        return dict(_EMPTY_FEEDBACK_SUMMARY)

    return {
        "total": total,
        "avg_rating": round(avg, 2) if avg is not None else 0,
        "by_endpoint": {
            r["endpoint"]: {
                "count": r["cnt"],
                "avg_rating": round(r["avg_r"], 2) if r["avg_r"] is not None else 0,
            }
            for r in by_ep
        },
        "low_ratings": [dict(r) for r in low],
    }


@router.get("/feedback/source-quality")
async def feedback_source_quality():
    """Analyze which sources appear most frequently in low-rated responses.

    Sources that consistently appear in poorly-rated answers may need review
    or demotion in retrieval ranking.
    """
    if not os.path.exists(OPS_DB_PATH):
        return {"sources": [], "sample_size": 0}

    import json as _json

    def _analyze_sync():
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        rows = con.execute(
            "SELECT response_json, rating FROM feedback WHERE rating IS NOT NULL"
        ).fetchall()
        source_ratings: dict[str, list[int]] = {}
        for row in rows:
            try:
                resp = _json.loads(row["response_json"])
            except (ValueError, TypeError):
                continue
            citations = resp.get("citations", [])
            rating = row["rating"]
            for sid in citations:
                source_ratings.setdefault(sid, []).append(rating)
        # Build quality report
        sources = []
        for sid, ratings in source_ratings.items():
            avg = sum(ratings) / len(ratings)
            low_count = sum(1 for r in ratings if r <= 2)
            sources.append(
                {
                    "source_id": sid,
                    "avg_rating": round(avg, 2),
                    "total_appearances": len(ratings),
                    "low_rated_count": low_count,
                    "low_rated_pct": round(low_count / len(ratings), 2)
                    if ratings
                    else 0,
                }
            )
        sources.sort(key=lambda s: s["avg_rating"])
        return sources, len(rows)

    try:
        sources, sample_size = await asyncio.to_thread(_analyze_sync)
    except (sqlite3.Error, OSError, ValueError):
        logger.warning("Source quality analysis failed, returning empty", exc_info=True)
        return {"sources": [], "sample_size": 0}

    return {
        "sources": sources[:20],
        "sample_size": sample_size,
        "note": "Sources with consistently low ratings may need review or demotion.",
    }
