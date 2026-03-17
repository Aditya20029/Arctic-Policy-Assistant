"""History endpoints — CRUD for analysis run history."""

import asyncio
import re

from fastapi import APIRouter, HTTPException

router = APIRouter()

_RUN_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")


@router.get("/history")
async def list_history(limit: int = 50, offset: int = 0):
    from app.history import list_analyses

    entries = await asyncio.to_thread(list_analyses, limit=limit, offset=offset)
    return {"entries": entries}


@router.get("/history/{run_id}")
async def get_history(run_id: str):
    if not _RUN_ID_RE.match(run_id):
        raise HTTPException(400, "Invalid run_id format")
    from app.history import get_analysis

    result = await asyncio.to_thread(get_analysis, run_id)
    if result is None:
        raise HTTPException(404, "Analysis not found")
    return result


@router.delete("/history/{run_id}")
async def delete_history(run_id: str):
    if not _RUN_ID_RE.match(run_id):
        raise HTTPException(400, "Invalid run_id format")
    from app.history import delete_analysis

    deleted = await asyncio.to_thread(delete_analysis, run_id)
    if not deleted:
        raise HTTPException(404, "Analysis not found")
    return {"status": "ok"}


@router.delete("/history")
async def clear_history():
    from app.history import clear_all

    count = await asyncio.to_thread(clear_all)
    return {"status": "ok", "deleted": count}
