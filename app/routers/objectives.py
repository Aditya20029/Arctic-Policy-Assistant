"""Custom objectives management — lets analysts add policy objectives for evaluation."""

import asyncio
import logging
import os
import sqlite3
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import CURATED_DB_PATH

logger = logging.getLogger(__name__)

log = logging.getLogger(__name__)

router = APIRouter(tags=["objectives"])


class CustomObjective(BaseModel):
    country: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Country this objective belongs to",
    )
    agency: str = Field(
        "Custom",
        max_length=200,
        description="Agency or institution (default: 'Custom')",
    )
    objective: str = Field(
        ..., min_length=10, max_length=2000, description="The policy objective text"
    )
    source_note: str = Field(
        "",
        max_length=500,
        description="Optional note about where this objective comes from",
    )


class CustomObjectiveResponse(BaseModel):
    id: int
    country: str
    agency: str
    objective: str
    source_note: str
    created_at: str


@router.post("/objectives/custom")
async def add_custom_objective(req: CustomObjective):
    """Add a user-defined policy objective for future scenario evaluations.

    Custom objectives are stored in the same objectives table and will be
    included in country-specific objective retrieval during analysis.
    """
    if not os.path.exists(CURATED_DB_PATH):
        raise HTTPException(500, "Curated database not initialized.")

    from app.config import normalize_country, VALID_COUNTRIES

    country = normalize_country(req.country.strip())
    if not country or country not in VALID_COUNTRIES:
        raise HTTPException(
            400,
            f"Unknown country: '{req.country}'. Valid: {sorted(VALID_COUNTRIES)[:10]}...",
        )

    def _insert_sync():
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        cur = con.execute(
            "INSERT INTO objectives(country, agency, objective, source_id) VALUES(?, ?, ?, ?)",
            (
                country,
                req.agency or "Custom",
                req.objective,
                f"custom_{int(time.time())}",
            ),
        )
        con.commit()
        return cur.lastrowid

    try:
        row_id = await asyncio.to_thread(_insert_sync)
    except Exception as e:
        log.error("Failed to insert custom objective: %s", e)
        raise HTTPException(500, "Failed to save objective.")

    log.info(
        "Custom objective added: country=%s agency=%s id=%d",
        country,
        req.agency,
        row_id,
    )

    return {
        "status": "ok",
        "objective_id": row_id,
        "country": country,
        "agency": req.agency or "Custom",
        "message": f"Objective added for {country}. It will be included in future scenario evaluations.",
    }


@router.get("/objectives/custom")
async def list_custom_objectives(country: str | None = None):
    """List user-defined objectives, optionally filtered by country."""
    if not os.path.exists(CURATED_DB_PATH):
        return {"objectives": []}

    def _list_sync():
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        if country:
            from app.config import normalize_country

            norm = normalize_country(country)
            rows = con.execute(
                "SELECT rowid, country, agency, objective, source_id FROM objectives "
                "WHERE source_id LIKE 'custom_%' AND country = ? ORDER BY rowid DESC LIMIT 100",
                (norm,),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT rowid, country, agency, objective, source_id FROM objectives "
                "WHERE source_id LIKE 'custom_%' ORDER BY rowid DESC LIMIT 100"
            ).fetchall()
        return [dict(r) for r in rows]

    try:
        objectives = await asyncio.to_thread(_list_sync)
    except (sqlite3.Error, OSError):
        # Bare `except Exception` here previously hid programming bugs
        # (KeyError, AttributeError, etc.) behind a clean empty response.
        # Narrow it to expected DB/IO errors and surface anything else.
        logger.warning("List custom objectives failed", exc_info=True)
        return {"objectives": [], "count": 0}

    return {"objectives": objectives, "count": len(objectives)}


@router.delete("/objectives/custom/{objective_id}")
async def delete_custom_objective(objective_id: int):
    """Delete a user-defined objective by its row ID."""
    if not os.path.exists(CURATED_DB_PATH):
        raise HTTPException(500, "Database not initialized.")

    def _delete_sync():
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        result = con.execute(
            "DELETE FROM objectives WHERE rowid = ? AND source_id LIKE 'custom_%'",
            (objective_id,),
        )
        con.commit()
        return result.rowcount

    try:
        deleted = await asyncio.to_thread(_delete_sync)
    except Exception as e:
        log.error("Failed to delete objective %d: %s", objective_id, e)
        raise HTTPException(500, "Failed to delete objective.")

    if deleted == 0:
        raise HTTPException(404, f"Custom objective {objective_id} not found.")

    return {"status": "ok", "deleted": objective_id}
