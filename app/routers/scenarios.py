"""Scenario analysis and job management endpoints.

Extracted from app/main.py — human-in-the-loop 2-phase flow
(parse -> confirm) plus the legacy single-shot /scenario/analyze.
"""

import asyncio
import json
import logging
import os
import re as _re_country
import sqlite3
import threading
import time
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from langfuse import observe
from pydantic import BaseModel, Field

from app.config import (
    OPENAI_API_KEY,
    PARSER_MODEL,
    SCENARIO_TIMEOUT_S,
    VALID_COUNTRIES,
    normalize_country,
    COUNTRY_NORMALIZATION,
    CURATED_DB_PATH,
    DEMO_MODE,
    SESSION_TTL_S,
    MAX_SESSIONS,
    WEB_RETRIEVAL_ENABLED,
)
from app.llm.scenario_parser import parse_scenario
from app.llm.cost_tracker import reset_tracker
from app.text_utils import sanitize_text, safe_truncate
from app.checkpoint import cleanup_old_checkpoints
from app.main_shared import _job_manager, _wait_for_job_result
from app.sse_tickets import mint_ticket, verify_ticket

logger = logging.getLogger(__name__)

router = APIRouter(tags=["scenarios"])

# ── Session store for intermediate parse results (TTL = 10 min) ──
_SESSION_TTL = SESSION_TTL_S
_MAX_SESSIONS = MAX_SESSIONS
_scenario_sessions: dict[str, dict] = {}
_session_lock = threading.Lock()


async def _prune_sessions():
    """Remove expired sessions, enforce max session limit, and clean stale checkpoints."""
    now = time.time()
    with _session_lock:
        expired = [
            sid
            for sid, s in _scenario_sessions.items()
            if now - s["created_at"] > _SESSION_TTL
        ]
        for sid in expired:
            del _scenario_sessions[sid]
        # If still over limit, evict oldest sessions
        if len(_scenario_sessions) > _MAX_SESSIONS:
            sorted_sessions = sorted(
                _scenario_sessions.items(), key=lambda x: x[1]["created_at"]
            )
            excess = len(_scenario_sessions) - _MAX_SESSIONS
            for sid, _ in sorted_sessions[:excess]:
                del _scenario_sessions[sid]
    # Also clean up orphaned checkpoints from crashed runs (off event loop)
    try:
        await asyncio.to_thread(cleanup_old_checkpoints)
    except Exception as e:
        logger.debug("Checkpoint cleanup failed (non-fatal): %s", e)


# ── Pydantic models ──


class ScenarioRequest(BaseModel):
    scenario_text: str = Field(
        ..., min_length=1, max_length=10000, description="The scenario to analyze"
    )
    use_web: bool = True
    include_evidence: bool = False


class ScenarioParseRequest(BaseModel):
    scenario_text: str = Field(
        ..., min_length=1, max_length=10000, description="The scenario to parse"
    )


class ScenarioConfirmRequest(BaseModel):
    session_id: str = Field(
        ..., min_length=1, max_length=128, description="Session ID from /scenario/parse"
    )
    # Countries/actions lists are capped so a crafted request can't force
    # the pipeline to allocate unbounded memory or fan out to the LLM per
    # element (countries drive per-country evaluation; actions feed into
    # the composer). 32 / 64 comfortably cover any legitimate scenario.
    countries: list[str] = Field(
        ...,
        min_length=1,
        max_length=32,
        description="Confirmed/edited list of countries to evaluate",
    )
    actions: list[dict] = Field(
        ...,
        max_length=64,
        description="Confirmed/edited list of actions",
    )
    scenario_summary: str = Field(
        "", max_length=10000, description="Optionally edited scenario summary"
    )
    use_web: bool = True
    include_evidence: bool = False
    risk_profile: str = Field(
        "balanced",
        description="Risk tolerance preset: conservative, balanced, or aggressive",
    )


# ── Helpers ──


def _render_citation_details_from_db(source_ids: list[str]) -> list[dict]:
    """Look up source metadata from the DB for server-side citation rendering."""
    if not source_ids or not os.path.exists(CURATED_DB_PATH):
        return []
    try:
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        placeholders = ",".join("?" for _ in source_ids)
        rows = con.execute(
            f"SELECT source_id, title, canonical_url, tier FROM sources WHERE source_id IN ({placeholders})",
            source_ids,
        ).fetchall()
    except sqlite3.Error:
        logger.exception("Failed to render citation details from DB")
        return []
    return [
        {
            "source_id": r["source_id"],
            "title": r["title"],
            "url": r["canonical_url"],
            "tier": r["tier"],
        }
        for r in rows
    ]


# ═══════════════════════════════════════════════════════════════════════
#  Phase 1: Parse scenario and return for human review
# ═══════════════════════════════════════════════════════════════════════


@router.post("/scenario/parse")
@observe(name="scenario-parse")
async def scenario_parse(req: ScenarioParseRequest):
    """Parse scenario into actions + countries -- fast (~3s). Returns session_id for /scenario/confirm."""
    await _prune_sessions()
    cost = reset_tracker()
    t_start = time.time()

    scenario_text = sanitize_text(req.scenario_text)
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")

    # ── Prompt injection defense ──
    from app.text_utils import strip_prompt_injection

    scenario_text, _injections = strip_prompt_injection(scenario_text)
    if _injections:
        logger.warning("  ├ Prompt injection patterns stripped: %s", _injections)

    # ── Demo Mode: return cached parse if available ──
    if DEMO_MODE:
        from app.demo import get_cached_parse, list_cached_scenarios

        cached = get_cached_parse(scenario_text)
        if cached is not None:
            # Re-create session entry so /confirm works
            session_id = cached.get("session_id", uuid.uuid4().hex[:16])
            with _session_lock:
                _scenario_sessions[session_id] = {
                    "created_at": time.time(),
                    "scenario_text": scenario_text,
                    "scenario_summary": cached.get("scenario_summary", ""),
                    "actions": cached.get("actions", []),
                    "countries": cached.get("countries", []),
                    "reasoning": [],
                    "parse_ms": 0,
                }
            cached["session_id"] = session_id  # fresh session_id
            cached["demo_cached"] = True
            return cached
        # Cache miss in demo mode without a valid API key -- refuse gracefully
        if not OPENAI_API_KEY or not OPENAI_API_KEY.startswith("sk-"):
            cached_list = list_cached_scenarios()
            raise HTTPException(
                400,
                f"Demo mode: this scenario is not cached. "
                f"Please use one of the {len(cached_list)} pre-loaded example scenarios, "
                f"or set OPENAI_API_KEY to run new analyses.",
            )

    logger.info(f"▶ SCENARIO PARSE  text={scenario_text[:80]}...")

    try:
        parsed = await asyncio.wait_for(
            parse_scenario(OPENAI_API_KEY, PARSER_MODEL, scenario_text),
            timeout=SCENARIO_TIMEOUT_S
            * 0.25,  # parsing should be fast relative to full pipeline
        )
    except (asyncio.TimeoutError, ValueError, KeyError, OSError) as e:
        logger.error(f"  ├ Parser failed: {e}")
        raise HTTPException(500, "Scenario parsing failed. Please try again.")

    scenario_summary = parsed.get("scenario_summary", safe_truncate(scenario_text, 200))
    actions = parsed.get("actions", [])
    raw_countries = parsed.get("countries_involved", [])

    # Normalize country names
    countries = []
    for c in raw_countries:
        key = c.strip()
        if len(key) > 40:
            for vc in VALID_COUNTRIES:
                if vc.lower() in key.lower() and vc not in countries:
                    countries.append(vc)
            continue
        norm = normalize_country(key)
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)

    # When normalization yields no usable countries, fall back to the canonical
    # Arctic trio so the pipeline can still produce a report — but log a warning
    # AND surface the fallback in the response so the caller can prompt the user
    # to correct the input instead of silently analysing the wrong jurisdiction.
    countries_fallback_applied = False
    if not countries:
        logger.warning(
            "Country normalization yielded no matches from raw=%r — "
            "falling back to default Arctic trio. User input may be misclassified.",
            raw_countries,
        )
        countries = ["US", "Russia", "Norway"]
        countries_fallback_applied = True

    parse_ms = round((time.time() - t_start) * 1000)
    logger.info(
        f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries  ({parse_ms}ms)"
    )

    # Store in session for Phase 2
    session_id = uuid.uuid4().hex[:16]
    with _session_lock:
        _scenario_sessions[session_id] = {
            "created_at": time.time(),
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
            "reasoning": parsed.get("_reasoning", []),
            "parse_ms": parse_ms,
            "is_generic_scenario": parsed.get("is_generic_scenario", False),
            "country_inference_reasoning": parsed.get(
                "country_inference_reasoning", ""
            ),
        }

    # Surface generic scenario detection and country inference reasoning
    _is_generic = parsed.get("is_generic_scenario", False)
    _inference_reasoning = parsed.get("country_inference_reasoning", "")

    parse_result = {
        "session_id": session_id,
        "scenario_summary": scenario_summary,
        "actions": actions,
        "countries": countries,
        "available_countries": sorted(VALID_COUNTRIES),
        "is_generic_scenario": _is_generic,
        "country_inference_reasoning": _inference_reasoning if _is_generic else "",
        "countries_fallback_applied": countries_fallback_applied,
        "parse_ms": parse_ms,
        "cost": cost.summary(),
    }

    # ── Demo Mode: cache the parse result ──
    if DEMO_MODE:
        from app.demo import save_parse_cache

        save_parse_cache(scenario_text, parse_result)

    return parse_result


# ═══════════════════════════════════════════════════════════════════════
#  Phase 2: User confirms/edits, then run full evaluation
# ═══════════════════════════════════════════════════════════════════════


@router.post("/scenario/confirm")
@observe(name="scenario-confirm")
async def scenario_confirm(req: ScenarioConfirmRequest):
    """Run full evaluation with user-confirmed countries/actions from /scenario/parse."""
    from app.scenario_pipeline import run_scenario_pipeline

    await _prune_sessions()

    with _session_lock:
        session = _scenario_sessions.get(req.session_id)
    if not session:
        raise HTTPException(
            404, "Session expired or not found. Please re-parse the scenario."
        )

    scenario_text = session["scenario_text"]
    scenario_summary = (
        req.scenario_summary.strip()
        if req.scenario_summary.strip()
        else session["scenario_summary"]
    )
    actions = req.actions if req.actions else session["actions"]
    parser_reasoning = session.get("reasoning", [])
    original_parse_ms = session.get("parse_ms", 0)

    countries = []
    for c in req.countries:
        norm = normalize_country(c.strip())
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)
    if not countries:
        countries = session["countries"]

    # ── Demo Mode: return cached result if available ──
    if DEMO_MODE:
        from app.demo import get_cached_confirm

        cached = get_cached_confirm(scenario_text)
        if cached is not None:
            cached["mode"] = "demo"
            cached["demo_cached"] = True
            return cached
        if not OPENAI_API_KEY or not OPENAI_API_KEY.startswith("sk-"):
            raise HTTPException(
                400,
                "Demo mode: this scenario is not cached. "
                "Please use one of the pre-loaded example scenarios.",
            )

    run_id = uuid.uuid4().hex[:16]

    _use_web = req.use_web if WEB_RETRIEVAL_ENABLED else False

    logger.info(
        f"▶ SCENARIO CONFIRM  run={run_id}  countries={countries}  actions={len(actions)}  web={_use_web}"
    )

    from app.cache_keys import corpus_version_for_path, make_cache_key

    pipeline_kwargs = dict(
        scenario_text=scenario_text,
        scenario_summary=scenario_summary,
        actions=actions,
        countries=countries,
        use_web=_use_web,
        include_evidence=req.include_evidence,
        run_id=run_id,
        parser_reasoning=parser_reasoning,
        parse_ms=original_parse_ms,
        endpoint_name="scenario_interactive",
        risk_profile=req.risk_profile,
        is_generic_scenario=session.get("is_generic_scenario", False),
        country_inference_reasoning=session.get("country_inference_reasoning", ""),
    )

    request_hash = make_cache_key(
        scenario_text=scenario_text,
        countries=countries,
        use_web=_use_web,
        risk_profile=req.risk_profile,
        corpus_version=corpus_version_for_path(CURATED_DB_PATH),
        scenario_summary=scenario_summary,
        actions=actions,
        include_evidence=req.include_evidence,
    )
    job_id, deduped = await _job_manager.submit(
        request_hash, run_scenario_pipeline, **pipeline_kwargs
    )
    if deduped:
        result = await _job_manager.get_result(job_id)
        if result:
            logger.info("  └ Deduped to job %s — returning existing result", job_id)
            result["mode"] = "interactive"
            return result

    # Return job_id immediately — frontend streams progress via SSE
    # and fetches the result via /scenario/jobs/{job_id}/result
    return {
        "job_id": job_id,
        "status": "pending",
        "deduped": deduped,
        "stream_url": f"/scenario/jobs/{job_id}/stream",
    }


# ═══════════════════════════════════════════════════════════════════════
#  Legacy single-shot endpoint
# ═══════════════════════════════════════════════════════════════════════


@router.post("/scenario/analyze")
@observe(name="scenario-analyze")
async def scenario_analyze(req: ScenarioRequest):
    reset_tracker()
    # For scenarios: sanitize input, collapse whitespace, do NOT strip trailing punctuation
    # (sentences like "Russia deploys icebreakers." need the period for LLM context)
    scenario_text = sanitize_text(req.scenario_text)
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")

    logger.info(f"▶ SCENARIO  text={scenario_text[:80]}...")

    # ── Stage 1: Parse scenario ──
    t_parse = time.time()
    try:
        parsed = await asyncio.wait_for(
            parse_scenario(OPENAI_API_KEY, PARSER_MODEL, scenario_text),
            timeout=SCENARIO_TIMEOUT_S
            * 0.25,  # parsing should be fast relative to full pipeline
        )
    except (asyncio.TimeoutError, ValueError, KeyError, OSError) as e:
        logger.error(f"  ├ Parser failed: {e}")
        raise HTTPException(500, "Scenario parsing failed. Please try again.")

    scenario_summary = parsed.get("scenario_summary", safe_truncate(scenario_text, 200))
    actions = parsed.get("actions", [])
    raw_countries = parsed.get("countries_involved", [])

    # Normalize country names using shared config (single source of truth)
    countries = []
    for c in raw_countries:
        key = c.strip()
        # Skip long parenthetical meta-strings from the parser
        if len(key) > 40:
            for vc in VALID_COUNTRIES:
                if vc.lower() in key.lower() and vc not in countries:
                    countries.append(vc)
            continue
        norm = normalize_country(key)
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)

    # ── Deterministic country pruning ─────────────────────────────────────
    # The parser often returns 8-9 countries when only 2-3 are actual actors.
    # Prune to countries that appear as actor/target in parsed actions,
    # plus any explicitly mentioned in the scenario text as standalone words.
    _action_countries: set[str] = set()
    for _act in actions:
        for _field in ("actor", "target"):
            _val = (_act.get(_field) or "").strip()
            if _val:
                _norm = normalize_country(_val)
                if _norm and _norm in VALID_COUNTRIES:
                    _action_countries.add(_norm)
                # Also try partial match for multi-word values like "US Coast Guard"
                for _vc in VALID_COUNTRIES:
                    _vc_patterns = [_vc.lower()]
                    for _alias, _canon in COUNTRY_NORMALIZATION.items():
                        if _canon == _vc:
                            _vc_patterns.append(_alias)
                    for _pat in _vc_patterns:
                        if _re_country.search(
                            r"\b" + _re_country.escape(_pat) + r"\b", _val.lower()
                        ):
                            _action_countries.add(_vc)
                            break

    if _action_countries:
        # Keep only countries that are actors/targets in parsed actions
        # Also keep any country from the parser list that appears as a
        # standalone word in the first 200 chars (likely the user's focus)
        _text_head = scenario_text[:200].lower()
        _pruned: list[str] = []
        for _c in countries:
            if _c in _action_countries:
                _pruned.append(_c)
            elif len(_pruned) < 5:
                # Check if country appears in the scenario head text
                _c_patterns = [_c.lower()]
                for _alias, _canon in COUNTRY_NORMALIZATION.items():
                    if _canon == _c:
                        _c_patterns.append(_alias)
                if any(
                    _re_country.search(
                        r"\b" + _re_country.escape(_p) + r"\b", _text_head
                    )
                    for _p in _c_patterns
                ):
                    _pruned.append(_c)
        # Ensure at least the action countries are present
        for _ac in _action_countries:
            if _ac not in _pruned:
                _pruned.append(_ac)
        if len(_pruned) >= 2:
            countries = _pruned[:6]  # hard cap at 6

    # Safety net: if still fewer than 2, scan for countries in full text
    if len(countries) < 2:
        _text_lower = scenario_text.lower()
        for _vc in VALID_COUNTRIES:
            if _vc in countries:
                continue
            _patterns = [_vc.lower()]
            for _alias, _canon in COUNTRY_NORMALIZATION.items():
                if _canon == _vc:
                    _patterns.append(_alias)
            for _pat in _patterns:
                if _re_country.search(
                    r"\b" + _re_country.escape(_pat) + r"\b", _text_lower
                ):
                    countries.append(_vc)
                    break
            if len(countries) >= 4:
                break

    logger.info(
        f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries (pruned from {len(raw_countries)})  ({time.time() - t_parse:.2f}s)"
    )

    if not countries:
        logger.warning(
            "Chat country extraction yielded no matches from raw=%r — "
            "falling back to default Arctic trio.",
            raw_countries,
        )
        countries = ["US", "Russia", "Norway"]

    _use_web = req.use_web if WEB_RETRIEVAL_ENABLED else False

    # ── Stage 0: Response cache DISABLED (re-enable when ready) ──
    # cached = response_cache.get(
    #     scenario_text,
    #     countries,
    #     _use_web,
    #     include_evidence=req.include_evidence,
    #     risk_profile=getattr(req, "risk_profile", "balanced"),
    # )
    # if cached:
    #     logger.info(
    #         f"  └ Cache HIT — returning cached result  ({round((time.time() - t_start) * 1000)}ms)"
    #     )
    #     cached["diagnostics"]["cached"] = True
    #     cached["diagnostics"]["total_ms"] = round((time.time() - t_start) * 1000)
    #     return cached

    run_id = uuid.uuid4().hex[:16]
    parser_reasoning = parsed.get("_reasoning", [])
    parse_ms = round((time.time() - t_parse) * 1000)

    from app.scenario_pipeline import run_scenario_pipeline
    from app.cache_keys import corpus_version_for_path, make_cache_key

    pipeline_kwargs = dict(
        scenario_text=scenario_text,
        scenario_summary=scenario_summary,
        actions=actions,
        countries=countries,
        use_web=_use_web,
        include_evidence=req.include_evidence,
        run_id=run_id,
        parser_reasoning=parser_reasoning,
        parse_ms=parse_ms,
        endpoint_name="scenario",
        is_generic_scenario=parsed.get("is_generic_scenario", False),
        country_inference_reasoning=parsed.get("country_inference_reasoning", ""),
    )

    # Submit through JobManager for backpressure, dedupe, retry, and durable state
    request_hash = make_cache_key(
        scenario_text=scenario_text,
        countries=countries,
        use_web=_use_web,
        risk_profile="balanced",
        corpus_version=corpus_version_for_path(CURATED_DB_PATH),
        scenario_summary=scenario_summary,
        actions=actions,
        include_evidence=req.include_evidence,
    )
    job_id, deduped = await _job_manager.submit(
        request_hash, run_scenario_pipeline, **pipeline_kwargs
    )
    if deduped:
        # Existing job -- wait for its result
        result = await _job_manager.get_result(job_id)
        if result:
            logger.info("  └ Deduped to job %s — returning existing result", job_id)
            return result

    # Wait for the job to complete (with timeout)
    try:
        result = await asyncio.wait_for(
            _wait_for_job_result(job_id),
            timeout=SCENARIO_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        logger.error(
            "Scenario pipeline timed out after %.0fs  job=%s run=%s",
            SCENARIO_TIMEOUT_S,
            job_id,
            run_id,
        )
        raise HTTPException(
            504,
            f"Analysis timed out after {int(SCENARIO_TIMEOUT_S)}s. Please try a simpler scenario.",
        )
    return result


# ═══════════════════════════════════════════════════════════════════════
#  JOB MANAGEMENT ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════


@router.get("/scenario/jobs/{job_id}")
async def get_job_detail(job_id: str):
    """Get detailed job info including stage results, last error, and checkpoint summary."""
    detail = await _job_manager.get_job_detail(job_id)
    if not detail:
        raise HTTPException(404, f"Job {job_id} not found")
    return detail


@router.post("/scenario/jobs/{job_id}/retry")
async def retry_job(job_id: str):
    """Retry a FAILED job by creating a new pipeline run with the same request hash.

    Returns the new job_id or 409 if the original job is not in a retriable state.
    """
    from app.scenario_pipeline import run_scenario_pipeline

    result = await _job_manager.retry_job(
        job_id,
        run_scenario_pipeline,
    )
    if result is None:
        raise HTTPException(
            409, f"Job {job_id} is not in a retriable state (must be 'failed')"
        )

    new_job_id, _ = result
    return {"job_id": new_job_id, "retried_from": job_id, "status": "pending"}


@router.post("/scenario/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    """Request cancellation of a running or pending job. Idempotent."""
    result = await _job_manager.request_cancel(job_id)
    if result is None:
        raise HTTPException(404, f"Job {job_id} not found or not cancellable")
    return result


@router.get("/scenario/jobs/{job_id}/result")
async def get_job_result(job_id: str):
    """Fetch the completed result for a job. Returns 404 if not found, 202 if still running."""
    snapshot = await _job_manager.get_status(job_id)
    if not snapshot:
        raise HTTPException(404, f"Job {job_id} not found")

    status = snapshot.get("status")
    if status == "completed":
        result = await _job_manager.get_result(job_id)
        if result is not None:
            return result
        raise HTTPException(500, f"Job {job_id} completed but result is missing")
    if status in ("failed", "cancelled"):
        # Log the internal error message; do not echo it back to the client
        # since job errors can carry stack traces and infra detail.
        import logging as _logging

        _logging.getLogger(__name__).warning(
            "job %s ended with status=%s: %s",
            job_id,
            status,
            snapshot.get("error", "<no error recorded>"),
        )
        raise HTTPException(500, f"Job {job_id} {status}.")
    # Still running/pending — return 202 Accepted with status info
    return JSONResponse(
        status_code=202,
        content={
            "status": status,
            "job_id": job_id,
            "message": f"Job is still {status}",
        },
    )


@router.post("/scenario/jobs/{job_id}/stream-ticket")
async def mint_stream_ticket(job_id: str):
    """Mint a short-lived HMAC ticket so the browser can open an SSE stream
    without embedding the raw API_KEY in a URL (where it would leak into
    logs, browser history, and referer headers).
    """
    snapshot = await _job_manager.get_status(job_id)
    if not snapshot:
        raise HTTPException(404, f"Job {job_id} not found")
    return {"ticket": mint_ticket(job_id)}


@router.get("/scenario/jobs/{job_id}/stream")
async def stream_job_events(job_id: str, ticket: str | None = None):
    """SSE endpoint that streams real-time stage progress for a running job.

    Events are JSON objects with shape:
        {"event": "stage"|"complete"|"error", "data": <status_snapshot>}

    The stream ends when the job reaches a terminal state.

    Auth: middleware accepts either a standard x-api-key header or a
    short-lived ``?ticket=<hmac>`` scoped to this job_id. The ticket flow
    keeps the API_KEY out of the URL.
    """
    snapshot = await _job_manager.get_status(job_id)
    if not snapshot:
        raise HTTPException(404, f"Job {job_id} not found")

    queue = await _job_manager.subscribe(job_id)

    async def event_generator():
        try:
            # Send the current snapshot immediately so the client has initial state
            yield f"data: {json.dumps({'event': 'stage', 'data': snapshot})}\n\n"

            # If already terminal, close immediately
            if snapshot.get("status") in ("completed", "failed", "cancelled"):
                return

            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=30.0)
                except asyncio.TimeoutError:
                    # Send keepalive comment to prevent connection timeout
                    yield ": keepalive\n\n"
                    continue

                if msg is None:
                    # Sentinel — job finished, queue closed
                    # Send final snapshot
                    final = await _job_manager.get_status(job_id)
                    if final:
                        yield f"data: {json.dumps({'event': 'complete', 'data': final})}\n\n"
                    return

                yield f"data: {json.dumps(msg)}\n\n"

                # Stop streaming on terminal events
                event_type = msg.get("event", "")
                status = (msg.get("data") or {}).get("status", "")
                if event_type in ("complete", "error") or status in (
                    "completed",
                    "failed",
                    "cancelled",
                ):
                    return
        finally:
            # Sync unsubscribe: on client disconnect Starlette cancels this
            # generator, and any `await` inside the finally can re-raise
            # CancelledError and leave the queue registered — causing an
            # unbounded leak in _job_manager._subscribers[job_id] across
            # reconnects. unsubscribe_sync does a GIL-atomic list.remove.
            _job_manager.unsubscribe_sync(job_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ── Scenario comparison ──


class CompareRequest(BaseModel):
    result_a: dict = Field(..., description="First scenario analysis result")
    result_b: dict = Field(..., description="Second scenario analysis result")


@router.post("/scenario/compare")
async def compare_scenarios_endpoint(req: CompareRequest):
    """Compare two scenario analysis results and return a structured diff.

    Highlights risk deltas, finding differences, verdict changes,
    and key divergences between scenarios.
    """
    from app.analysis.scenario_compare import compare_scenarios

    try:
        diff = compare_scenarios(req.result_a, req.result_b)
    except (ValueError, KeyError, TypeError):
        logger.exception("Scenario comparison failed")
        raise HTTPException(500, "Comparison failed.")

    return diff
