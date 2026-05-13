"""Annotation endpoints — CRUD for analyst annotations."""

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


class AnnotationCreate(BaseModel):
    target_type: str = Field(
        ..., pattern="^(assessment|finding|conflict|run|source|recommendation)$"
    )
    target_id: str
    text: str
    run_id: str | None = None
    author: str = "analyst"
    tags: list[str] | None = None
    severity: str = Field("info", pattern="^(info|warning|correction|dispute)$")


@router.post("/annotations")
async def create_annotation(req: AnnotationCreate):
    from app.annotations import create_annotation as _create

    try:
        result = await asyncio.to_thread(
            _create,
            target_type=req.target_type,
            target_id=req.target_id,
            text=req.text,
            run_id=req.run_id,
            author=req.author,
            tags=req.tags,
            severity=req.severity,
        )
        return result
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/annotations")
async def list_annotations(
    target_type: str | None = None,
    target_id: str | None = None,
    run_id: str | None = None,
    limit: int = 100,
):
    from app.annotations import list_annotations as _list

    annotations = await asyncio.to_thread(
        _list, target_type=target_type, target_id=target_id, run_id=run_id, limit=limit
    )
    return {"annotations": annotations}


@router.get("/annotations/{annotation_id}")
async def get_annotation(annotation_id: str):
    from app.annotations import get_annotation as _get

    result = await asyncio.to_thread(_get, annotation_id)
    if result is None:
        raise HTTPException(404, "Annotation not found")
    return result


@router.delete("/annotations/{annotation_id}")
async def delete_annotation(annotation_id: str):
    from app.annotations import delete_annotation as _delete

    deleted = await asyncio.to_thread(_delete, annotation_id)
    if not deleted:
        raise HTTPException(404, "Annotation not found")
    return {"status": "ok"}
