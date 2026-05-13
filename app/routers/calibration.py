"""Calibration status and feedback endpoints."""

from fastapi import APIRouter

from app.analysis.calibration_eval import (
    get_calibration_status,
    refresh_knots_from_feedback,
)

router = APIRouter(tags=["calibration"])


@router.get("/calibration/report")
async def calibration_report():
    """Return current calibration system status: knots, feedback count, provenance."""
    return get_calibration_status()


@router.post("/calibration/refresh")
async def calibration_refresh():
    """Attempt to refresh calibration knots from collected feedback data.

    Requires >= 50 feedback samples. Returns ECE before/after if successful.
    """
    import asyncio

    result = await asyncio.to_thread(refresh_knots_from_feedback)
    return result
