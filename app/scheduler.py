"""
Background task scheduler for periodic maintenance jobs.

Runs RSS feed ingestion and incremental embedding on a configurable interval.
Integrated into the FastAPI lifespan — starts on boot, stops on shutdown.

Usage:
    Enabled by default. Set RSS_SCHEDULE_HOURS=0 to disable.
    Default interval: every 6 hours.
"""

import logging
import os
import subprocess
import sys

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

log = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None

# Interval in hours between RSS checks (0 = disabled)
RSS_SCHEDULE_HOURS = float(os.getenv("RSS_SCHEDULE_HOURS", "6"))


def _run_rss_ingest():
    """Execute RSS ingestion as a subprocess (non-blocking, isolated)."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(project_root, "scripts", "rss_ingest.py")

    if not os.path.exists(script):
        log.warning("RSS ingest script not found at %s", script)
        return

    feeds_path = os.path.join(project_root, "data", "rss_feeds.yaml")
    if not os.path.exists(feeds_path):
        log.info("No RSS feeds configured (data/rss_feeds.yaml not found), skipping")
        return

    log.info("Starting scheduled RSS ingestion...")
    try:
        result = subprocess.run(
            [sys.executable, script, "--feeds", feeds_path],
            capture_output=True,
            text=True,
            timeout=300,  # 5 min max
            cwd=project_root,
        )
        if result.returncode == 0:
            log.info("RSS ingestion completed successfully")
            if result.stdout:
                # Log summary line (usually last line of output)
                lines = result.stdout.strip().split("\n")
                log.info("  └ %s", lines[-1] if lines else "done")
        else:
            log.warning(
                "RSS ingestion failed (exit %d): %s",
                result.returncode,
                result.stderr[:500],
            )
    except subprocess.TimeoutExpired:
        log.warning("RSS ingestion timed out after 300s")
    except Exception as e:
        log.warning("RSS ingestion error: %s", e)


def _run_incremental_embeddings():
    """Generate embeddings for any chunks missing them (incremental, not full rebuild)."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(project_root, "scripts", "build_embeddings.py")

    if not os.path.exists(script):
        return

    log.info("Starting incremental embedding generation...")
    try:
        result = subprocess.run(
            [sys.executable, script],  # default mode skips existing embeddings
            capture_output=True,
            text=True,
            timeout=600,  # 10 min max
            cwd=project_root,
        )
        if result.returncode == 0:
            log.info("Incremental embeddings completed")
        else:
            log.warning("Embedding generation failed (exit %d)", result.returncode)
    except subprocess.TimeoutExpired:
        log.warning("Embedding generation timed out after 600s")
    except Exception as e:
        log.warning("Embedding generation error: %s", e)


def _scheduled_refresh():
    """Combined RSS + embedding job (runs sequentially)."""
    _run_rss_ingest()
    _run_incremental_embeddings()


def start_scheduler():
    """Start the background scheduler. Call during FastAPI lifespan startup."""
    global _scheduler

    if RSS_SCHEDULE_HOURS <= 0:
        log.info("RSS scheduler disabled (RSS_SCHEDULE_HOURS=0)")
        return

    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        _scheduled_refresh,
        trigger=IntervalTrigger(hours=RSS_SCHEDULE_HOURS),
        id="rss_refresh",
        name="RSS Feed Refresh + Incremental Embeddings",
        replace_existing=True,
    )
    _scheduler.start()
    log.info(
        "Background scheduler started: RSS refresh every %.1f hours",
        RSS_SCHEDULE_HOURS,
    )


def stop_scheduler():
    """Stop the background scheduler. Call during FastAPI lifespan shutdown."""
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        log.info("Background scheduler stopped")


def get_scheduler_status() -> dict:
    """Return scheduler status for health/admin endpoints."""
    if _scheduler is None:
        return {"enabled": False, "reason": "RSS_SCHEDULE_HOURS=0 or not started"}

    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append(
            {
                "id": job.id,
                "name": job.name,
                "next_run": str(job.next_run_time) if job.next_run_time else None,
            }
        )

    return {
        "enabled": True,
        "interval_hours": RSS_SCHEDULE_HOURS,
        "running": _scheduler.running,
        "jobs": jobs,
    }
