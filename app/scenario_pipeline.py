"""
Shared scenario evaluation pipeline.

Extracts the common retrieve → rerank → summarize → evaluate → re-search →
stakeholders → compose → risk → citations pipeline used by both
/scenario/analyze and /scenario/confirm endpoints.
"""

import asyncio
import logging
import os
import subprocess as _sp
import time
from collections import defaultdict
from datetime import datetime

from langfuse import observe

from app.config import (
    OPENAI_API_KEY,
    CURATED_DB_PATH,
    EVALUATOR_MODEL,
    COMPOSER_MODEL,
    COMPOSER_REASONING_EFFORT,
    EVALUATOR_REASONING_EFFORT,
    SCENARIO_TIMEOUT_S,
    EVAL_TIMEOUT_S,
    EVAL_CONCURRENCY,
    EVAL_BATCH_SIZE,
    SCENARIO_MAX_CHUNKS,
    MAX_OBJ_PER_COUNTRY,
    MIN_CONFIDENCE,
    MAX_WEB_QUERIES,
    load_allowlist_domains,
    VALID_COUNTRIES,
    normalize_country,
    CLAIM_AUDIT_TIMEOUT_S,
    WEB_RETRIEVAL_ENABLED,
)
from app.retrievers.web_search import get_web_api_key
from app.evidence import EvidencePack, merge_packs, is_nation_authored, ClaimGrounding
from app.retrievers.curated_sqlite import curated_retrieve
from app.retrievers.objectives_sqlite import retrieve_objectives
from app.retrievers.reranker import rerank_chunks
from app.retrievers.relationships import get_allies_opponents, get_relationship_queries
from app.retrievers.objective_web_search import objective_aware_web_search
from app.retrievers.multi_query_web import multi_query_web_search
from app.retrievers.source_quality import boost_evidence_by_source_quality
from app.llm.objective_evaluator import evaluate_objectives
from app.llm.report_composer import compose_report
from app.evidence_gap import (
    EvidenceGap,
    dedup_gaps,
    GAP_SOURCE_BLUF_REWRITE,
    GAP_TYPE_BLUF_UNSUPPORTED,
    GAP_SOURCE_SRC_PROVENANCE,
    GAP_TYPE_NO_OFFICIAL_PRIMARY,
)
from app.llm.evidence_summarizer import summarize_evidence_for_country
from app.llm.claim_audit import (
    rewrite_bluf_supported_only,
    correct_unsupported_findings,
    grounding_to_dict,
    validate_assertion_references,
    build_groundings_from_structured_findings,
    audit_and_ground_claims,
)
from app.llm.cost_tracker import reset_tracker
from app.analysis.risk_scoring import compute_risk, apply_thresholds
from app.analysis.confidence_labels import enrich_assessments_with_labels, compute_trust_summary
from app.analysis.org_normalization import normalize_agencies_batch
from app.analysis.conflict_detection import detect_cross_country_conflicts, detect_policy_gaps
from app.text_utils import sanitize_chunk, safe_truncate
from app.temporal import analyze_temporal_context
from app.trust_map import get_trust_map_summary
from app.analysis.policy_graph import build_policy_graph
from app.analysis.calibration_eval import compute_calibration_from_assessments
from app.checkpoint import save_checkpoint, delete_checkpoint, cleanup_old_checkpoints
from app.audit import log_run, build_metrics_json
from app.job_manager import PipelineCancelled
import app.response_cache as response_cache

logger = logging.getLogger(__name__)

__all__ = [
    # Main pipeline
    "run_scenario_pipeline",
    # Re-exported from app.pipeline.helpers
    "rank_evidence_for_country",
    "build_search_query",
    "build_reasoning_trace",
    "prepare_objectives_by_country",
    "_build_fallback_report",
    "_sync_fetch_source_rows",
    "collect_cited_sources",
    # Re-exported from app.pipeline.re_search
    "compute_re_search_score",
    "RESEARCH_WEIGHT_INSUFFICIENT",
    "RESEARCH_WEIGHT_AUTHORITY_GAP",
    "RESEARCH_WEIGHT_INSTRUMENT_MISMATCH",
    "RESEARCH_WEIGHT_SOURCE_DIVERSITY",
    "RESEARCH_THRESHOLD",
    "RESEARCH_MIN_CANDIDATES",
    # Re-exported from app.pipeline.retrieval
    "retrieve_scenario_evidence",
]

# Cache git SHA at module load — avoids subprocess on every pipeline response
try:
    _GIT_SHA = _sp.check_output(["git", "rev-parse", "--short", "HEAD"], stderr=_sp.DEVNULL, timeout=2).decode().strip()
except Exception:
    _GIT_SHA = "unknown"


# ── Backward-compatible re-exports ──────────────────────────────────────
from app.pipeline.helpers import (  # noqa: E402, F401
    rank_evidence_for_country,
    build_search_query,
    build_reasoning_trace,
    prepare_objectives_by_country,
    _build_fallback_report,
    _sync_fetch_source_rows,
    collect_cited_sources,
)


from app.pipeline.re_search import (  # noqa: E402, F401
    compute_re_search_score,
    RESEARCH_WEIGHT_INSUFFICIENT,
    RESEARCH_WEIGHT_AUTHORITY_GAP,
    RESEARCH_WEIGHT_INSTRUMENT_MISMATCH,
    RESEARCH_WEIGHT_SOURCE_DIVERSITY,
    RESEARCH_THRESHOLD,
    RESEARCH_MIN_CANDIDATES,
)


from app.pipeline.retrieval import retrieve_scenario_evidence  # noqa: E402, F401


# ── Attribution confidence cap helper ──


def _apply_attribution_confidence_caps(
    assessments: list[dict],
    policy_attribution_results: dict,
    query_intent,
) -> dict:
    """Cap per-assessment confidence when nation-authored sources are missing.

    When *query_intent.requires_nation_authored* is True AND a country has
    ONLY_SECONDARY_EVIDENCE or NO_POLICY_BASIS, cap all assessments for that
    country at 0.50 (producing a "Low" confidence label).

    Returns ``{"nation_authored_cap_applied": {country: count}}``.
    """
    from app.guardrails.policy_attribution_gate import PolicyAttributionLevel

    result: dict[str, int] = {}
    if query_intent is None or not getattr(query_intent, "requires_nation_authored", False):
        return {"nation_authored_cap_applied": result}

    _WEAK_LEVELS = {
        PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE,
        PolicyAttributionLevel.NO_POLICY_BASIS,
    }
    weak_countries: set[str] = set()
    for country, par in (policy_attribution_results or {}).items():
        if par.level in _WEAK_LEVELS:
            weak_countries.add(country)

    if not weak_countries:
        return {"nation_authored_cap_applied": result}

    _CAP = 0.50
    for a in assessments:
        c = a.get("country", "")
        if c not in weak_countries:
            continue
        old_conf = a.get("confidence", 0)
        if old_conf <= _CAP:
            continue  # already below cap
        a["confidence"] = _CAP
        # Recalculate label
        from app.analysis.confidence_labels import confidence_label, evidence_strength

        a["confidence_label"] = confidence_label(_CAP)
        drivers = a.get("confidence_drivers")
        if drivers and isinstance(drivers, dict):
            drivers["label"] = confidence_label(_CAP)
            drivers["strength"] = evidence_strength(_CAP)
        # Annotate reasoning
        note = f" [No {c} primary sources \u2014 confidence capped]"
        reasoning = a.get("reasoning", "")
        if note not in reasoning:
            a["reasoning"] = reasoning + note
        result[c] = result.get(c, 0) + 1

    return {"nation_authored_cap_applied": result}


# ── Main Pipeline ──


@observe(name="scenario-pipeline")
async def run_scenario_pipeline(
    scenario_text: str,
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    use_web: bool,
    include_evidence: bool,
    run_id: str,
    parser_reasoning: list | None = None,
    parse_ms: int = 0,
    endpoint_name: str = "scenario",
    risk_profile: str = "balanced",
    progress_callback=None,
    cancel_check=None,
) -> dict:
    """Run the full scenario evaluation pipeline: retrieve → rerank → eval → compose → risk.

    This is the shared pipeline used by both /scenario/analyze and /scenario/confirm.
    Returns the complete response dict.

    Optional job orchestration hooks:
      progress_callback(stage_name, detail) — called at each of the 7 stage boundaries
      cancel_check() → bool — checked at each boundary; raises PipelineCancelled if True
    """

    def _report(stage_name: str, detail: str | None = None):
        """Report stage entry and check for cancellation."""
        if cancel_check and cancel_check():
            raise PipelineCancelled()
        if progress_callback:
            progress_callback(stage_name, detail)

    cost = reset_tracker()
    t_start = time.time()
    parser_reasoning = parser_reasoning or []

    # ── Phase 2.2: Query Intent Classification (runs immediately, no LLM) ──
    from app.analysis.query_intent import classify_query_intent

    query_intent = classify_query_intent(scenario_text, actions)
    logger.info(
        "  ├ Query intent: %s (sensitivity=%.1f, countries=%s)",
        query_intent.intent.value,
        query_intent.attribution_sensitivity,
        query_intent.detected_countries,
    )

    save_checkpoint(
        run_id,
        "started",
        {
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
        },
    )

    # ── Stage 0: Retrieve ──
    _report("retrieve")
    t_ret = time.time()
    search_query = build_search_query(scenario_summary, actions)
    objectives, pack = await retrieve_scenario_evidence(
        search_query,
        scenario_summary,
        actions,
        countries,
        use_web,
    )

    logger.info(
        f"  ├ Retrieval: {len(objectives)} objectives, {len(pack.chunks)} evidence chunks  ({time.time()-t_ret:.2f}s)"
    )

    save_checkpoint(
        run_id,
        "retrieved",
        {
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
            "objectives_count": len(objectives),
            "evidence_chunks": len(pack.chunks),
        },
    )

    if not pack.chunks and not objectives:
        delete_checkpoint(run_id)
        total_ms = round((time.time() - t_start) * 1000)
        return {
            "status": "insufficient_evidence",
            "scenario_summary": scenario_summary,
            "parsed_actions": actions,
            "assessments": [],
            "violations_by_country": {},
            "executive_summary": "Insufficient evidence to analyze this scenario.",
            "key_findings": [],
            "diagnostics": {
                "total_ms": total_ms,
                "countries": countries,
                "evidence_chunks": 0,
                "objectives_retrieved": 0,
            },
        }

    # ── Curated-vs-web conflict detection (runs in parallel with reranker) ──
    conflict_sniff_task = None
    if use_web and pack.chunks:
        try:
            from app.evidence import (
                detect_tier_overlap,
                prepare_conflict_sniff_input,
                CONFLICT_SNIFF_SCHEMA,
                CONFLICT_SNIFF_PROMPT,
            )

            tier_overlap = detect_tier_overlap(pack)
            pack.diagnostics["tier_overlap"] = tier_overlap
            if tier_overlap.get("has_overlap"):
                sniff_input = prepare_conflict_sniff_input(pack)
                if sniff_input:

                    async def _sniff_conflicts():
                        try:
                            from app.llm.client import get_openai_client, extract_response_text, llm_call_with_retry
                            import json as _j

                            client = get_openai_client(OPENAI_API_KEY)
                            user_msg = (
                                f"CURATED EVIDENCE (authoritative baseline):\n{sniff_input['curated_text']}\n\n"
                                f"WEB EVIDENCE (recent):\n{sniff_input['web_text']}"
                            )
                            from app.config import VERIFY_MODEL as _sniff_model

                            resp = await llm_call_with_retry(
                                lambda: client.responses.create(
                                    model=_sniff_model,
                                    input=[
                                        {"role": "system", "content": CONFLICT_SNIFF_PROMPT},
                                        {"role": "user", "content": user_msg},
                                    ],
                                    reasoning={"effort": "minimal"},
                                    max_output_tokens=400,
                                    text={
                                        "format": {
                                            "type": "json_schema",
                                            "name": "conflict_sniff",
                                            "strict": True,
                                            "schema": CONFLICT_SNIFF_SCHEMA,
                                        }
                                    },
                                )
                            )
                            return _j.loads(extract_response_text(resp))
                        except Exception as e:
                            logger.warning(f"  ├ Conflict sniff failed: {e}")
                            return {"conflict_detected": False, "conflicts": []}

                    conflict_sniff_task = asyncio.create_task(asyncio.wait_for(_sniff_conflicts(), timeout=8.0))
                    logger.info(
                        f"  ├ Tier overlap detected: {tier_overlap.get('overlap_topics', [])[:3]} — sniffing conflicts"
                    )
        except Exception as e:
            logger.warning(f"  ├ Tier overlap detection failed: {e}")

    # ── Stage 1: Rerank ──
    _report("rerank", f"{len(pack.chunks)} chunks")
    reranker_reasoning = []
    # Start stakeholder retrieval early (DB-only, fast) to overlap with LLM work
    stakeholders_task = asyncio.create_task(asyncio.to_thread(get_allies_opponents, CURATED_DB_PATH, countries))

    from app._ablations import RERANK_ENABLED as _rerank_on

    if _rerank_on:
        try:
            country_hint = ", ".join(countries) if countries else None
            if not country_hint:
                _qu_actors = pack.diagnostics.get("query_constraints", {}).get("actors", [])
                if _qu_actors:
                    country_hint = ", ".join(_qu_actors[:4])
            _query_type = pack.diagnostics.get("query_type")
            _instrument_hint = pack.diagnostics.get("instrument_detected")
            _qc = pack.diagnostics.get("query_constraints", {})
            _timeframe_hint = _qc.get("timeframe")
            _jurisdiction_hint = _qc.get("jurisdiction")
            _post_max = pack.diagnostics.get("post_rerank_max_per_src")
            _AUTHORITY_HINTS = {
                "legal_provision": "This query targets primary legal text. Treaties and official provisions are more authoritative than secondary analysis.",
                "factual": "Official government sources and primary documents are preferred over commentary.",
            }
            _authority_hint = _AUTHORITY_HINTS.get(_query_type)
            pack = await asyncio.wait_for(
                rerank_chunks(
                    OPENAI_API_KEY,
                    search_query,
                    pack,
                    country_hint=country_hint,
                    query_type=_query_type,
                    instrument_hint=_instrument_hint,
                    timeframe_hint=_timeframe_hint,
                    jurisdiction_hint=_jurisdiction_hint,
                    post_rerank_max_per_src=_post_max,
                    authority_hint=_authority_hint,
                ),
                timeout=10.0,
            )
            reranker_reasoning = pack.diagnostics.get("reranker_reasoning", [])
        except Exception as e:
            logger.warning(f"  ├ Reranker failed/timed out: {e} — using original order")

    # Collect conflict sniff result (launched in parallel with reranker)
    if conflict_sniff_task:
        try:
            conflict_result = await conflict_sniff_task
            pack.diagnostics["conflict_sniff"] = conflict_result
            if conflict_result.get("conflict_detected"):
                logger.info(
                    f"  ├ Conflict detected: {len(conflict_result.get('conflicts', []))} curated-vs-web contradictions"
                )
        except Exception as e:
            logger.warning(f"  ├ Conflict sniff timed out: {e}")
            pack.diagnostics["conflict_sniff"] = {"conflict_detected": False, "conflicts": []}

    # ── Stage 2: Evaluate ──
    _report("evaluate", f"{len(objectives)} objectives")
    t_eval = time.time()
    valid_source_ids, combined_evidence, by_country = prepare_objectives_by_country(objectives, pack)

    # ── Detect underrepresented countries ──
    # Countries from the parser that got 0 objectives represent a structural
    # coverage gap. This commonly happens for:
    # - Flag states (Spain in a Norwegian detention scenario)
    # - Non-Arctic-8 countries with treaty rights (EU members under Svalbard Treaty)
    # - Target/affected parties vs. the acting state
    _countries_with_objectives = set(by_country.keys())
    _parsed_countries_set = {normalize_country(c) or c for c in countries}
    _underrepresented_countries = []
    for c in countries:
        c_norm = normalize_country(c) or c
        if c_norm not in _countries_with_objectives:
            _underrepresented_countries.append(c_norm)
            logger.warning(
                "Country '%s' detected by parser but has 0 objectives retrieved — "
                "analysis will lack this country's perspective", c_norm
            )

    # Also flag countries with very few objectives (<3) vs the max
    _max_obj_count = max((len(objs) for objs in by_country.values()), default=0)
    _thin_countries = []
    if _max_obj_count >= 5:
        for c, objs in by_country.items():
            if len(objs) < 3 and len(objs) < _max_obj_count * 0.3:
                _thin_countries.append({"country": c, "objectives": len(objs), "max": _max_obj_count})

    # Evidence summarization (parallel per country)
    country_evidence_cache = {}
    summarizer_reasoning = []
    summarize_tasks = {}
    for country in by_country:
        ranked = rank_evidence_for_country(country, combined_evidence)
        summarize_tasks[country] = asyncio.create_task(
            summarize_evidence_for_country(OPENAI_API_KEY, scenario_summary, country, ranked)
        )
    summarize_countries = list(summarize_tasks.keys())
    summarize_results = await asyncio.gather(
        *[asyncio.wait_for(summarize_tasks[c], timeout=8.0) for c in summarize_countries],
        return_exceptions=True,
    )
    for country, result in zip(summarize_countries, summarize_results):
        if isinstance(result, Exception):
            logger.info(f"  ├ Summarization for {country}: skipped ({result})")
            country_evidence_cache[country] = rank_evidence_for_country(country, combined_evidence)
        else:
            chunks_list, reasoning_list = result
            country_evidence_cache[country] = chunks_list
            if reasoning_list:
                summarizer_reasoning.extend([f"[{country}] {r}" for r in reasoning_list])

    # Evaluate in batches — semaphore limits concurrency to avoid API rate-limit cascades
    logger.info(
        f"  ├ Eval config: batch_size={EVAL_BATCH_SIZE}, concurrency={EVAL_CONCURRENCY}, timeout={EVAL_TIMEOUT_S}s, countries={len(by_country)}"
    )
    eval_semaphore = asyncio.Semaphore(EVAL_CONCURRENCY)

    async def _eval_with_timeout(batch, country_evidence, batch_label: str):
        async with eval_semaphore:
            try:
                return await asyncio.wait_for(
                    evaluate_objectives(
                        OPENAI_API_KEY,
                        EVALUATOR_MODEL,
                        scenario_summary,
                        actions,
                        batch,
                        country_evidence[:15],
                        valid_source_ids,
                    ),
                    timeout=EVAL_TIMEOUT_S,
                )
            except Exception as e:
                logger.info(f"  ├ Eval batch [{batch_label}] {type(e).__name__}: {e}")
                # Return INSUFFICIENT_EVIDENCE for all objectives in the timed-out batch
                fallback = [
                    {
                        "objective_id": obj["objective_id"],
                        "country": obj["country"],
                        "agency": obj["agency"],
                        "objective_text": obj["objective_text"],
                        "verdict": "INSUFFICIENT_EVIDENCE",
                        "confidence": 0.0,
                        "evidence_quote": "",
                        "citations": [],
                        "reasoning": f"Evaluation timed out ({type(e).__name__}).",
                    }
                    for obj in batch
                ]
                return fallback, [], len(batch)

    eval_tasks = []
    for country, country_objs in by_country.items():
        country_evidence = country_evidence_cache.get(country, rank_evidence_for_country(country, combined_evidence))
        for batch_start in range(0, len(country_objs), EVAL_BATCH_SIZE):
            batch = country_objs[batch_start : batch_start + EVAL_BATCH_SIZE]
            eval_tasks.append(_eval_with_timeout(batch, country_evidence, f"{country}/{batch_start}"))

    eval_results = await asyncio.gather(*eval_tasks)

    all_assessments = []
    evaluator_reasoning = []
    assessments_backfilled_count = 0
    for res in eval_results:
        if isinstance(res, Exception):
            logger.warning(f"  ├ Eval batch failed: {res}")
            continue
        assessments_batch, reasoning_batch, batch_backfilled = res
        all_assessments.extend(assessments_batch)
        evaluator_reasoning.extend(reasoning_batch)
        assessments_backfilled_count += batch_backfilled

    relevant_assessments = [a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"]
    before_thresh = len(relevant_assessments)

    # Asymmetric confidence thresholds:
    # CONFLICT verdicts need higher bar (false CONFLICT = bad for JAG officers)
    _CONFLICT_MIN_CONFIDENCE = max(MIN_CONFIDENCE + 0.1, 0.5)

    relevant_assessments = [
        a
        for a in relevant_assessments
        if a["verdict"] == "INSUFFICIENT_EVIDENCE"
        or (a["verdict"] == "CONFLICT" and a.get("confidence", 0) >= _CONFLICT_MIN_CONFIDENCE)
        or (a["verdict"] != "CONFLICT" and a.get("confidence", 0) >= MIN_CONFIDENCE)
    ]
    filtered_by_conf = before_thresh - len(relevant_assessments)
    logger.info(
        f"  ├ Evaluated: {len(all_assessments)} total, {len(relevant_assessments)} relevant, {filtered_by_conf} filtered  ({time.time()-t_eval:.2f}s)"
    )

    save_checkpoint(
        run_id,
        "evaluated",
        {
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
            "assessments_total": len(all_assessments),
            "relevant": len(relevant_assessments),
        },
    )

    # ── Adaptive re-search ──
    re_search_performed = False
    insuf_assessments = [a for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE"]
    # Also target weak CONFLICT verdicts (confidence < 0.5) — these need stronger evidence
    weak_conflict_assessments = [
        a for a in relevant_assessments if a["verdict"] == "CONFLICT" and a.get("confidence", 0) < 0.5
    ]
    re_search_candidates = insuf_assessments + weak_conflict_assessments

    # Time budget gate: skip re-search if we've already used >60% of total timeout
    elapsed_so_far = time.time() - t_start
    time_budget_ok = elapsed_so_far < (SCENARIO_TIMEOUT_S * 0.6)

    # Compute severity-weighted re-search score using metadata signals
    query_constraints = pack.diagnostics.get("query_constraints", {})
    _pre_research_ids = sorted({c.source_id for c in pack.chunks})
    _pre_research_rows = await asyncio.to_thread(
        _sync_fetch_source_rows,
        _pre_research_ids,
        "source_id, authority_tier, instrument, source_perspective, country",
    )
    re_search_score, re_search_signals = compute_re_search_score(
        relevant_assessments,
        pack,
        query_constraints,
        _prefetched_rows=_pre_research_rows,
    )

    _re_search_gate = (
        use_web
        and time_budget_ok
        and re_search_score > RESEARCH_THRESHOLD
        and len(re_search_candidates) >= RESEARCH_MIN_CANDIDATES
    )
    if not _re_search_gate and re_search_score > RESEARCH_THRESHOLD:
        # Log why re-search didn't fire despite score being above threshold
        logger.info(
            f"  ├ ⟳ Re-search NOT triggered despite score={re_search_score:.2f} > {RESEARCH_THRESHOLD}: "
            f"use_web={use_web}, time_budget_ok={time_budget_ok} (elapsed={elapsed_so_far:.0f}s), "
            f"candidates={len(re_search_candidates)} (min={RESEARCH_MIN_CANDIDATES})"
        )
    if _re_search_gate:
        logger.info(
            f"  ├ ⟳ Adaptive re-search triggered: score={re_search_score:.2f}, "
            f"{len(insuf_assessments)} INSUFFICIENT + {len(weak_conflict_assessments)} weak CONFLICT "
            f"out of {len(relevant_assessments)} relevant, signals={re_search_signals}"
        )
        t_research = time.time()

        research_objectives = [
            {
                "country": a.get("country", ""),
                "agency": a.get("agency", ""),
                "objective_text": a.get("objective_text", ""),
            }
            for a in re_search_candidates
        ]

        try:
            research_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    research_objectives,
                    [
                        {
                            "source_id": c.source_id,
                            "text": sanitize_chunk(c.text),
                            "source_perspective": {s.source_id: s.source_perspective for s in pack.sources}.get(
                                c.source_id, "unknown"
                            ),
                        }
                        for c in pack.chunks
                    ],
                    load_allowlist_domains(),
                    get_web_api_key(),
                    max_queries=min(len(insuf_assessments), 3),
                ),
                timeout=SCENARIO_TIMEOUT_S * 0.15,  # Tightened from 0.3 (90s→45s max)
            )
            if research_pack.chunks:
                pack = merge_packs(pack, research_pack)
                logger.info(f"  ├ ⟳ Re-search: {len(research_pack.chunks)} new chunks")

                _re_persp_map = {s.source_id: s.source_perspective for s in pack.sources}
                evidence_chunks_dicts = [
                    {
                        "source_id": c.source_id,
                        "text": sanitize_chunk(c.text),
                        "source_perspective": _re_persp_map.get(c.source_id, "unknown"),
                    }
                    for c in pack.chunks
                ]
                combined_evidence = boost_evidence_by_source_quality(evidence_chunks_dicts, pack.sources)
                valid_source_ids = {s.source_id for s in pack.sources} | {obj.source_id for obj in objectives}

                insuf_obj_ids = {a["objective_id"] for a in insuf_assessments}
                retry_objs_by_country = defaultdict(list)
                for od in [o for objs in by_country.values() for o in objs]:
                    if od["objective_id"] in insuf_obj_ids:
                        retry_objs_by_country[od["country"]].append(od)

                retry_tasks = []
                for country, retry_objs in retry_objs_by_country.items():
                    country_evidence = rank_evidence_for_country(country, combined_evidence)
                    for batch_start in range(0, len(retry_objs), EVAL_BATCH_SIZE):
                        batch = retry_objs[batch_start : batch_start + EVAL_BATCH_SIZE]
                        retry_tasks.append(
                            evaluate_objectives(
                                OPENAI_API_KEY,
                                EVALUATOR_MODEL,
                                scenario_summary,
                                actions,
                                batch,
                                country_evidence,
                                valid_source_ids,
                            )
                        )

                retry_results = await asyncio.gather(*retry_tasks, return_exceptions=True)
                retry_map = {}
                for res in retry_results:
                    if isinstance(res, Exception):
                        continue
                    retry_batch, retry_reasoning, _retry_backfilled = res
                    evaluator_reasoning.extend(retry_reasoning)
                    for a in retry_batch:
                        if a["verdict"] != "INSUFFICIENT_EVIDENCE":
                            retry_map[a["objective_id"]] = a

                upgraded = 0
                for i, a in enumerate(relevant_assessments):
                    if a["objective_id"] in retry_map:
                        relevant_assessments[i] = retry_map[a["objective_id"]]
                        upgraded += 1
                for i, a in enumerate(all_assessments):
                    if a.get("objective_id") in retry_map:
                        all_assessments[i] = retry_map[a["objective_id"]]

                re_search_performed = True
                logger.info(
                    f"  ├ ⟳ Re-search complete: {upgraded} upgraded  ({round((time.time()-t_research)*1000)}ms)"
                )
        except Exception as e:
            logger.info(f"  ├ ⟳ Re-search failed: {type(e).__name__}: {e}")

    # ── Batch DB fetch for source metadata (thread-safe) ──
    # All downstream code uses _source_meta_rows instead of calling get_connection() directly.
    _all_source_ids = sorted({c.source_id for c in pack.chunks} | {s.source_id for s in pack.sources})
    _source_meta_rows: list[dict] = await asyncio.to_thread(
        _sync_fetch_source_rows,
        _all_source_ids,
        "source_id, title, canonical_url, tier, authority_tier, instrument, source_perspective, country, doc_type",
    )
    _source_meta_by_id: dict[str, dict] = {r["source_id"]: r for r in _source_meta_rows}

    # ── Structured analysis (stakeholders already fetching in background) ──
    t_analysis = time.time()
    violations_by_country = defaultdict(list)
    for a in relevant_assessments:
        if a["verdict"] == "CONFLICT":
            violations_by_country[a["country"]].append(a)

    # Build source tier map early — used by both conflict detection and confidence labels
    _source_tiers: dict[str, int] = {}
    _source_dates: dict[str, str] = {}
    # Perspective-aware tier mapping for web sources:
    _WEB_PERSPECTIVE_TIERS = {
        "official_primary": 1,  # gov sites, treaty bodies, IGOs
        "official_adjacent": 2,  # official but not primary policy
        "analytical_secondary": 2,  # think tanks, research institutes
        "academic_research": 2,  # .edu, .ac.uk, etc.
    }
    for _s in pack.sources:
        _s_tier = getattr(_s, "tier", "")
        if _s_tier == "curated":
            _tier_val = 1
        elif _s_tier == "web":
            _persp = getattr(_s, "source_perspective", "unknown") or "unknown"
            _tier_val = _WEB_PERSPECTIVE_TIERS.get(_persp, 3)
        else:
            _tier_val = 2
        _source_tiers[_s.source_id] = _tier_val
        _date_val = getattr(_s, "publish_date", None) or getattr(_s, "fetched_at", None)
        if _date_val:
            _source_dates[_s.source_id] = str(_date_val)

    structured_conflicts = detect_cross_country_conflicts(relevant_assessments, actions, source_tiers=_source_tiers)
    policy_gaps = detect_policy_gaps(all_assessments, actions)

    # ── Phase 3.4: Comparison fairness enforcement ──
    from app.analysis.comparison_fairness import assess_comparison_fairness

    fairness_report = assess_comparison_fairness(
        countries,
        combined_evidence,
        relevant_assessments,
        query_intent=query_intent,
    )
    if fairness_report.imbalances:
        logger.info(
            "  ├ Comparison fairness: %.2f (%d imbalances)",
            fairness_report.fairness_score,
            len(fairness_report.imbalances),
        )

    try:
        stakeholders = await stakeholders_task
    except Exception as e:
        logger.warning("Stakeholders retrieval failed: %s", e)
        stakeholders = {"allies": [], "opponents": []}

    # ── Phase 1.3: Policy Attribution Gate ──
    from app.guardrails.policy_attribution_gate import evaluate_policy_attribution_batch

    policy_attribution_results = evaluate_policy_attribution_batch(countries, pack.sources)
    logger.info("  ├ Policy attribution gate: %s", {c: r.level.value for c, r in policy_attribution_results.items()})

    # ── Phase 1.6: Policy Timeline / Supersession ──
    from app.guardrails.policy_timeline import build_policy_timelines_batch, enrich_evidence_with_timeline

    policy_timelines = build_policy_timelines_batch(countries, pack.sources)
    _tl_summary = {
        c: f"{len(tl.entries)} entries ({len(tl.current_policy_source_ids)} current)"
        for c, tl in policy_timelines.items()
    }
    logger.info("  ├ Policy timelines: %s", _tl_summary)

    # ── Stage 3: Compose ──
    _report("compose", f"{len(relevant_assessments)} assessments")
    t_compose = time.time()
    remaining_budget = max(45.0, SCENARIO_TIMEOUT_S - (t_compose - t_start))

    # Pre-compute authority tiers and evidence quality BEFORE composition
    # so the composer can hedge appropriately and routing can decide EF vs classic
    _pre_authority_tiers: dict[str, int] = {}
    _pre_authority_sub_tiers: dict[str, str] = {}
    for _sid, _meta in _source_meta_by_id.items():
        _pre_authority_tiers[_sid] = _meta.get("authority_tier") or 3
    # Extract sub-tiers from Source objects (populated by retriever/ingestion)
    for _s in pack.sources:
        if _s.authority_sub_tier:
            _pre_authority_sub_tiers[_s.source_id] = _s.authority_sub_tier

    from app.llm.report_composer import compute_evidence_quality

    pre_evidence_quality = compute_evidence_quality(
        pack.chunks,
        _pre_authority_tiers,
        sources=pack.sources,
        authority_sub_tiers=_pre_authority_sub_tiers,
    )
    # Inject underrepresented country info so the composer can hedge recommendations
    pre_evidence_quality["underrepresented_countries"] = _underrepresented_countries
    pre_evidence_quality["thin_countries"] = _thin_countries

    # Build evidence chunks with Phase 1.1 metadata + balanced country budget
    _source_meta = {s.source_id: s for s in pack.sources}
    _all_evidence_dicts = []
    for c in pack.chunks:
        _src = _source_meta.get(c.source_id)
        _chunk_dict = {
            "source_id": c.source_id,
            "chunk_id": c.chunk_id,
            "text": sanitize_chunk(c.text),
            "section_path": c.section_path or "",
            "heading": c.heading or "",
            "source_perspective": _src.source_perspective if _src else "unknown",
            "evidence_class": getattr(_src, "evidence_class", "secondary") if _src else "secondary",
            "nation_position_strength": getattr(_src, "nation_position_strength", "unknown") if _src else "unknown",
            "publisher_country": getattr(_src, "publisher_country", None) if _src else None,
            "publisher_type": getattr(_src, "publisher_type", None) if _src else None,
        }
        _all_evidence_dicts.append(_chunk_dict)

    # Balanced evidence budget: reserve slots per country, fill remainder with top-scored
    _MAX_EVIDENCE = 25
    if len(countries) >= 2 and len(_all_evidence_dicts) > _MAX_EVIDENCE:
        _per_country_budget = max(3, _MAX_EVIDENCE // len(countries))
        _balanced: list[dict] = []
        _used_indices: set[int] = set()
        for _country in countries:
            _cl = _country.lower()
            _count = 0
            for _i, _cd in enumerate(_all_evidence_dicts):
                if _i in _used_indices:
                    continue
                _pc = (_cd.get("publisher_country") or "").lower()
                _text_l = _cd.get("text", "").lower()
                if _pc == _cl or _cl in _text_l:
                    _balanced.append(_cd)
                    _used_indices.add(_i)
                    _count += 1
                    if _count >= _per_country_budget:
                        break
        # Fill remaining slots with top-ranked unused chunks
        for _i, _cd in enumerate(_all_evidence_dicts):
            if _i not in _used_indices and len(_balanced) < _MAX_EVIDENCE:
                _balanced.append(_cd)
                _used_indices.add(_i)
        _evidence_chunks_for_composer = _balanced[:_MAX_EVIDENCE]
    else:
        _evidence_chunks_for_composer = _all_evidence_dicts[:_MAX_EVIDENCE]

    # Enrich evidence chunks with timeline metadata (supersession markers)
    _evidence_chunks_for_composer = enrich_evidence_with_timeline(
        _evidence_chunks_for_composer,
        policy_timelines,
    )

    # ── Evidence-first routing decision ──
    from app.config import (
        EVIDENCE_FIRST_ENABLED,
        EVIDENCE_FIRST_TIER1A_THRESHOLD,
        EVIDENCE_FIRST_MIN_CHUNKS,
        EVIDENCE_FIRST_MIN_ASSERTIONS,
    )

    def _should_use_evidence_first() -> tuple[bool, str, str | None]:
        """Per-request routing: decide whether to use evidence-first composition.

        Returns (use_ef, reason_code, blocker_code).
        """
        if not EVIDENCE_FIRST_ENABLED:
            return False, "disabled", "kill_switch_off"

        total_chunks = len(pack.chunks)
        if total_chunks < EVIDENCE_FIRST_MIN_CHUNKS:
            return False, "disabled", "insufficient_chunks"

        # Check for severe evidence sparsity (no tier 1/2 sources)
        eq = pre_evidence_quality
        _amix = eq.get("authority_mix", {})
        tier1_count = _amix.get("tier1", 0)
        tier2_count = _amix.get("tier2", 0)
        tier1a_count = _amix.get("tier1a", 0)
        tier1b_count = _amix.get("tier1b", 0)
        # Use sub-tier counts as fallback when integer tiers disagree
        effective_authority = tier1_count + tier2_count + tier1a_count + tier1b_count
        if effective_authority == 0:
            return False, "disabled", "no_authority_sources"

        # Positive triggers (any one suffices)
        _query_type = pack.diagnostics.get("query_type")
        _intent = getattr(query_intent, "intent", None)
        _intent_val = _intent.value if _intent else ""

        # Trigger 1: Strong Tier 1A coverage (or 1B as secondary signal)
        if tier1a_count >= EVIDENCE_FIRST_TIER1A_THRESHOLD:
            return True, "tier1a_threshold", None
        # Also trigger if enough 1B sources (official non-binding)
        if tier1b_count >= EVIDENCE_FIRST_TIER1A_THRESHOLD + 1:
            return True, "tier1b_threshold", None

        # Trigger 2: Legal interpretation / legal provision query
        if _query_type == "legal_provision" or _intent_val == "legal_interpretation":
            return True, "legal_interpretation", None

        # Trigger 3: Conflict detected WITH sufficient authority
        conflict_sniff = pack.diagnostics.get("conflict_sniff", {})
        if conflict_sniff.get("conflict_detected") and effective_authority >= 2:
            return True, "conflict_with_authority", None

        # No triggers matched — check if binding authority absent and intent is not legal/policy
        if not eq.get("binding_authority_present") and _intent_val not in (
            "legal_interpretation",
            "policy_position",
            "policy_comparison",
        ):
            return False, "disabled", "no_binding_authority_non_legal"

        return False, "disabled", "no_trigger_matched"

    _use_ef, _ef_reason, _ef_blocker = _should_use_evidence_first()
    _ef_attempted = _use_ef
    _ef_fallback = False
    _ef_fallback_stage = None

    logger.info(
        "  ├ Evidence-first routing: use=%s reason=%s blocker=%s",
        _use_ef,
        _ef_reason,
        _ef_blocker,
    )

    evidence_bundle = None

    # ── Evidence-first synthesis + Report composition ──
    async def _run_synthesis():
        from app.llm.evidence_synthesis import synthesize_evidence_bundle
        from app.evidence import EvidencePack as _EP

        # Total synthesis budget: 25% of remaining, capped at 45s.
        # Must leave enough for composition (~60s) + audit (~15s).
        _synthesis_timeout = min(45.0, remaining_budget * 0.25)

        try:
            bundle = await asyncio.wait_for(
                synthesize_evidence_bundle(
                    OPENAI_API_KEY,
                    pack,
                    scenario_summary,
                    actions,
                    query_intent=query_intent,
                ),
                timeout=_synthesis_timeout,
            )
            logger.info(
                f"  ├ Evidence synthesis: {len(bundle.assertions)} assertions, "
                f"{len(bundle.gap_topics)} gaps in {bundle.diagnostics.get('synthesis_time_s', 0):.1f}s"
            )
            return bundle
        except Exception as e:
            # Check if enough budget remains for retry + composition
            _elapsed_now = time.time() - t_start
            _budget_left = SCENARIO_TIMEOUT_S - _elapsed_now
            if _budget_left < 90:
                # Not enough time for retry (~40s) + composition (~60s) — skip retry
                logger.warning(
                    f"  ├ Evidence synthesis failed: {type(e).__name__}: {e} — "
                    f"insufficient budget ({_budget_left:.0f}s left), falling back to classic path"
                )
                return None

            logger.warning(f"  ├ Evidence synthesis failed: {type(e).__name__}: {e} — retrying with reduced chunks ({_budget_left:.0f}s left)")

            # ── Retry with reduced chunk count ──
            try:
                _trimmed_chunks = pack.chunks[:25]
                _trimmed_pack = _EP(
                    sources=pack.sources,
                    chunks=_trimmed_chunks,
                    diagnostics={**pack.diagnostics, "synthesis_retry": True},
                )
                _retry_timeout = min(35.0, _budget_left * 0.30)
                bundle = await asyncio.wait_for(
                    synthesize_evidence_bundle(
                        OPENAI_API_KEY,
                        _trimmed_pack,
                        scenario_summary,
                        actions,
                        query_intent=query_intent,
                    ),
                    timeout=_retry_timeout,
                )
                logger.info(
                    f"  ├ Evidence synthesis (retry, {len(_trimmed_chunks)} chunks): "
                    f"{len(bundle.assertions)} assertions in {bundle.diagnostics.get('synthesis_time_s', 0):.1f}s"
                )
                return bundle
            except Exception as e2:
                logger.warning(f"  ├ Evidence synthesis retry also failed: {type(e2).__name__}: {e2} — falling back to classic path")
                return None

    def _check_bundle_sufficiency(bundle) -> tuple[bool, str | None]:
        """Post-synthesis check: is the bundle strong enough for evidence-first?"""
        if bundle is None or not bundle.assertions:
            return False, "synthesis_failed"
        if len(bundle.assertions) < EVIDENCE_FIRST_MIN_ASSERTIONS:
            return False, "too_few_assertions"
        # For legal queries, require at least one LAW/POLICY-eligible assertion
        _intent_val = getattr(query_intent, "intent", None)
        _intent_str = _intent_val.value if _intent_val else ""
        if _intent_str in ("legal_interpretation", "policy_position"):
            has_law_policy = any(
                "LAW" in ea.eligible_labels or "POLICY" in ea.eligible_labels for ea in bundle.assertions
            )
            if not has_law_policy:
                return False, "no_law_policy_assertions"
        return True, None

    async def _run_compose(ef_bundle=None):
        try:
            return await asyncio.wait_for(
                compose_report(
                    OPENAI_API_KEY,
                    COMPOSER_MODEL,
                    scenario_summary,
                    actions,
                    relevant_assessments,
                    stakeholders,
                    sorted(valid_source_ids),
                    structured_conflicts=[c.to_dict() for c in structured_conflicts],
                    reasoning_effort=COMPOSER_REASONING_EFFORT,
                    evidence_chunks=_evidence_chunks_for_composer,
                    policy_attribution_results=policy_attribution_results,
                    fairness_report=fairness_report,
                    evidence_quality=pre_evidence_quality,
                    evidence_bundle=ef_bundle,
                    evidence_pack=pack if ef_bundle is not None else None,
                ),
                timeout=remaining_budget,
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"  ├ Report composer TIMED OUT after {remaining_budget:.0f}s (pipeline elapsed={time.time()-t_start:.0f}s)"
            )
            return _build_fallback_report(
                scenario_summary,
                relevant_assessments,
                structured_conflicts,
                stakeholders,
                actions,
            )
        except (OSError, ConnectionError, RuntimeError) as e:
            # Expected infrastructure failures — degrade to fallback report
            logger.warning(f"  ├ Report composer infra error: {type(e).__name__}: {e}")
            return _build_fallback_report(
                scenario_summary,
                relevant_assessments,
                structured_conflicts,
                stakeholders,
                actions,
            )
        except Exception as e:
            # Unexpected bugs — fail loudly in tests, degrade in production
            logger.error(f"  ├ Report composer unexpected error (likely a bug): {type(e).__name__}: {e}", exc_info=True)
            if os.environ.get("TESTING"):
                raise
            return _build_fallback_report(
                scenario_summary,
                relevant_assessments,
                structured_conflicts,
                stakeholders,
                actions,
            )

    if _use_ef:
        # Sequential: synthesis first, then compose with bundle (or fallback)
        evidence_bundle = await _run_synthesis()
        _sufficient, _insuf_reason = _check_bundle_sufficiency(evidence_bundle)
        if _sufficient:
            report = await _run_compose(ef_bundle=evidence_bundle)
        else:
            logger.info(f"  ├ Bundle insufficiency ({_insuf_reason}), falling back to classic composition")
            _ef_fallback = True
            _ef_fallback_stage = f"bundle_sufficiency:{_insuf_reason}"
            report = await _run_compose(ef_bundle=None)
    else:
        # Classic path only
        report = await _run_compose(ef_bundle=None)

    compose_ms = round((time.time() - t_compose) * 1000)

    # Capture [LAW] findings count before enforcement gates
    _law_findings_before = sum(
        1 for f in (report.get("key_findings") or []) if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )

    # ── Deterministic [LAW] tag compliance check ──
    from app.llm.report_composer import (
        check_law_tag_compliance,
        verify_snippet_provenance,
        verify_law_authority_tier,
        compute_evidence_quality,
        apply_no_primary_authority_policy,
    )

    law_check = check_law_tag_compliance(report)
    if law_check["downgrades_applied"] > 0:
        logger.info(f"  ├ [LAW] compliance: {law_check['downgrades_applied']} finding(s) downgraded to [INFERENCE]")

    # ── D3: Snippet provenance verification ──
    snippet_check = verify_snippet_provenance(report, pack.chunks)
    if snippet_check["provenance_downgrades"] > 0:
        logger.info(
            f"  ├ Snippet provenance: {snippet_check['provenance_downgrades']} finding(s) downgraded — snippet not in cited chunk"
        )

    # ── D1: Authority tier validation for remaining [LAW] findings ──
    # Use pre-fetched _source_meta_by_id (batch DB lookup done above via asyncio.to_thread)
    _d1_authority_tiers: dict[str, int] = {}
    _d1_perspectives: dict[str, str] = {}
    _d1_countries: dict[str, str] = {}
    _d1_doc_types: dict[str, str] = {}
    for _sid, _meta in _source_meta_by_id.items():
        _d1_authority_tiers[_sid] = _meta.get("authority_tier") or 3
        _d1_perspectives[_sid] = _meta.get("source_perspective") or "unknown"
        _d1_countries[_sid] = _meta.get("country") or ""
        _d1_doc_types[_sid] = _meta.get("doc_type") or ""

    # Build authority sub-tier map from Source objects (Phase 5: tier-aware retrieval)
    _d1_authority_sub_tiers: dict[str, str] = {}
    for _s in pack.sources:
        if _s.authority_sub_tier:
            _d1_authority_sub_tiers[_s.source_id] = _s.authority_sub_tier
        else:
            # Fallback: derive from curated metadata if Source object lacks sub-tier
            _sid_meta = _source_meta_by_id.get(_s.source_id, {})
            _sid_doc_type = _sid_meta.get("doc_type") or ""
            _sid_perspective = _sid_meta.get("source_perspective") or ""
            from app.config import TIER_1A_DOC_TYPES

            if _sid_perspective == "official_primary":
                _d1_authority_sub_tiers[_s.source_id] = "1A" if _sid_doc_type in TIER_1A_DOC_TYPES else "1B"
            elif _sid_perspective in ("analytical_secondary", "academic_research"):
                _d1_authority_sub_tiers[_s.source_id] = "2"
            else:
                _d1_authority_sub_tiers[_s.source_id] = "3"

    # Phase B3: backfill sub-tier map from evidence assertions
    # Evidence synthesis may have derived sub-tiers (e.g., for web sources) that
    # aren't in the Source objects or the curated DB. Use the assertion's
    # best_authority_sub_tier to upgrade the map for sources referenced by assertions.
    if evidence_bundle is not None:
        for _ea in evidence_bundle.assertions:
            ea_tier = _ea.best_authority_sub_tier
            if not ea_tier or ea_tier == "3":
                continue
            for _span in _ea.evidence_spans:
                _span_sid = _span.get("source_id", "")
                if not _span_sid:
                    continue
                existing = _d1_authority_sub_tiers.get(_span_sid, "3")
                # Only upgrade, never downgrade
                _tier_rank = {"1A": 0, "1B": 1, "2": 2, "3": 3}
                if _tier_rank.get(ea_tier, 3) < _tier_rank.get(existing, 3):
                    _d1_authority_sub_tiers[_span_sid] = ea_tier
                    # Also update the authority_tiers int map
                    _d1_authority_tiers[_span_sid] = min(
                        _d1_authority_tiers.get(_span_sid, 3),
                        1 if ea_tier in ("1A", "1B") else 2 if ea_tier == "2" else 3,
                    )

    tier_check = verify_law_authority_tier(report, _d1_authority_tiers, _d1_authority_sub_tiers)
    if tier_check["tier_downgrades"] > 0:
        logger.info(
            f"  ├ Authority tier: {tier_check['tier_downgrades']} finding(s) downgraded — no primary authority cited"
        )

    # ── D2: Evidence quality summary ──
    evidence_quality = compute_evidence_quality(
        pack.chunks,
        _d1_authority_tiers,
        sources=pack.sources,
        authority_sub_tiers=_d1_authority_sub_tiers,
    )

    # ── Populate confidence-required diagnostics from live pack data ──
    pack.diagnostics["total_chunks_after_rrf"] = len(pack.chunks)
    pack.diagnostics["chunk_ids"] = [c.chunk_id for c in pack.chunks]
    pack.diagnostics["source_ids"] = list({s.source_id for s in pack.sources})
    _tier_counts: dict[str, int] = {}
    for _s in pack.sources:
        _tier_counts[_s.tier] = _tier_counts.get(_s.tier, 0) + 1
    pack.diagnostics["source_tier_breakdown"] = _tier_counts
    # Compute normalized 0-1 gate quality score for confidence decomposition.
    # Raw RRF scores (~0.03) are NOT on 0-1 scale, so we derive quality from
    # gate signals, score distribution, and acceptance band assessment.
    _gate_sigs = pack.diagnostics.get("gate_signals", {})
    _gate_qual = pack.diagnostics.get("gate_quality", {})
    _gate_reason = pack.diagnostics.get("gate_reason", "ok")
    _score_dist = pack.diagnostics.get("gate_score_distribution", {})

    if _gate_reason != "ok":
        # Gate fired as insufficient
        _norm_gate_score = 0.15
    elif _gate_qual.get("within_band"):
        # All acceptance bands met — strong retrieval
        _n_chunks = len(pack.chunks)
        _norm_gate_score = 0.85 if _n_chunks >= 15 else 0.75
    else:
        # Partial — count how many signals are healthy
        _healthy = 0
        _total_signals = 3
        if not _gate_sigs.get("score_weak", True):
            _healthy += 1
        if not _gate_sigs.get("diversity_weak", True):
            _healthy += 1
        if _gate_sigs.get("bm25_vec_jaccard", 0) >= 0.15:
            _healthy += 1
        _norm_gate_score = 0.3 + (_healthy / _total_signals) * 0.4  # range: 0.3-0.7

    pack.diagnostics["evidence_pre_gate"] = {
        "score": round(_norm_gate_score, 3),
    }

    # ── Phase 2.3 + 2.4: Confidence Decomposition & Calibrated Abstention ──
    from app.analysis.abstention import (
        compute_confidence_decomposition,
        evaluate_abstention,
        AbstentionDecision,
        AbstentionLevel,
    )

    confidence_decomp = compute_confidence_decomposition(
        pack_diagnostics=pack.diagnostics,
        policy_attribution_results=policy_attribution_results,
        evidence_quality=evidence_quality,
        temporal_data={},
        query_intent=query_intent,
    )
    abstention_decisions = evaluate_abstention(
        confidence_decomp,
        query_intent=query_intent,
        policy_attribution_results=policy_attribution_results,
    )
    _abstain_count = sum(1 for d in abstention_decisions if d.level.value == "ABSTAIN")
    _hedge_count = sum(1 for d in abstention_decisions if d.level.value == "HEDGE")
    if _abstain_count or _hedge_count:
        logger.info(
            "  ├ Abstention: %d ABSTAIN, %d HEDGE aspects (composite=%.2f, weakest=%s)",
            _abstain_count,
            _hedge_count,
            confidence_decomp.composite,
            confidence_decomp.weakest_dimension,
        )

    # ── Domain-specific abstention template injection ──
    from app.analysis.abstention import render_abstention_template

    _legal_caveats = report.get("legal_caveats") or []
    _templates_injected = 0

    # Sparse official sources: check for countries with weak evidence
    for d in abstention_decisions:
        if d.level.value in ("ABSTAIN", "HEDGE") and d.aspect == "source_authority":
            # Try to extract country from reason if available
            caveat = render_abstention_template("sparse_official_sources", country="one or more parties")
            if caveat and caveat not in _legal_caveats:
                _legal_caveats.append(caveat)
                _templates_injected += 1
                break

    # No binding precedent: check if legal query lacks primary authority
    if not evidence_quality.get("binding_authority_present", False):
        _intent_val = getattr(query_intent, "intent", None)
        _intent_str = _intent_val.value if _intent_val else ""
        _e2_qt = pack.diagnostics.get("query_type")
        if _intent_str in ("legal_interpretation",) or _e2_qt == "legal_provision":
            _instrument_name = pack.diagnostics.get("instrument") or "applicable treaties"
            caveat = render_abstention_template(
                "no_binding_precedent",
                legal_issue=f"this legal question (instrument: {_instrument_name})",
            )
            if caveat and caveat not in _legal_caveats:
                _legal_caveats.append(caveat)
                _templates_injected += 1

    if _templates_injected:
        report["legal_caveats"] = _legal_caveats
        logger.info(f"  ├ Abstention templates: {_templates_injected} domain caveat(s) injected")

    # ── E2: No-primary-authority hard policy for legal_provision queries ──
    _e2_query_type = pack.diagnostics.get("query_type")
    no_primary_policy = apply_no_primary_authority_policy(report, evidence_quality, _e2_query_type)
    if no_primary_policy["no_primary_authority_policy_applied"]:
        logger.info(
            f"  ├ No-primary-authority policy: {no_primary_policy['no_primary_authority_law_downgrades']} "
            f"[LAW] finding(s) disallowed — no tier≤2 sources for legal_provision query"
        )

    # ── E3: Recommendation evidence gating ──
    from app.llm.report_composer import gate_recommendation_evidence

    rec_gate = gate_recommendation_evidence(
        report,
        evidence_quality,
        [c.__dict__ if hasattr(c, "__dict__") else c for c in pack.chunks[:30]],
        policy_attribution_results=policy_attribution_results,
    )
    if rec_gate["recommendations_gated"] > 0:
        logger.info(
            f"  ├ Recommendation gate: {rec_gate['recommendations_gated']} recommendation(s) flagged for weak evidence"
        )

    # ── Claim↔citation audit + claim-to-span grounding (gated by feature flag + time budget) ──
    bluf_structured_gaps: list[EvidenceGap] = []
    claim_audit_result = None
    claim_groundings: list = []
    elapsed_for_audit = time.time() - t_start
    # Capture original BLUF sentence count BEFORE any rewrite so that
    # correct_unsupported_findings() maps claim indices correctly.
    from app.llm.report_composer import split_bluf_sentences as _split_bluf_fn

    _bluf_sents_orig = report.get("bluf_sentences")
    if isinstance(_bluf_sents_orig, list) and _bluf_sents_orig:
        _original_bluf_sentence_count = len(_bluf_sents_orig)
    else:
        _original_bluf = (report.get("bluf", "") or "").strip()
        _original_bluf_sentence_count = len(_split_bluf_fn(_original_bluf))

    _evidence_first_active = evidence_bundle is not None and report.get("structured_findings")
    _sm_validation: dict = {}
    _auth_discipline: dict = {}
    _ef_validation: dict = {}

    if _evidence_first_active:
        # ── Evidence-first path: deterministic validation + grounding ──
        _ef_validation = validate_assertion_references(report, evidence_bundle)
        if _ef_validation["corrections"]:
            logger.info(f"  ├ Evidence-first validation: {len(_ef_validation['corrections'])} corrections applied")

        # ── Support map validation ──
        from app.llm.report_composer import validate_support_map, repair_bluf

        _sm_validation = validate_support_map(report, evidence_bundle)
        if _sm_validation["issues"]:
            logger.info(
                f"  ├ Support map: {len(_sm_validation['issues'])} issue(s), "
                f"coverage={_sm_validation['coverage_ratio']:.2f}"
            )

        # ── Soft-repair vs hard-fallback split ──
        from app.config import EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN

        _bluf_issues = [i for i in _sm_validation["issues"] if "BLUF sentence" in i]
        _finding_issues = [i for i in _sm_validation["issues"] if "BLUF sentence" not in i]
        _has_hard_failure = (
            _sm_validation["coverage_ratio"] < EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN or len(_finding_issues) > 0
        )
        _has_bluf_only_issues = len(_bluf_issues) > 0 and not _has_hard_failure

        if _has_bluf_only_issues:
            # ── Soft repair: BLUF-only problems, findings are valid ──
            _repair_result = repair_bluf(report, evidence_bundle)
            if _repair_result["repaired"]:
                logger.info(
                    f"  ├ BLUF repair: dropped {_repair_result['dropped_sentences']} sentence(s), "
                    f"final={_repair_result['final_count']}"
                )
            # Re-validate after repair
            _sm_validation = validate_support_map(report, evidence_bundle)
            _bluf_issues_after = [i for i in _sm_validation["issues"] if "BLUF sentence" in i]
            if _bluf_issues_after:
                logger.warning(
                    f"  ├ BLUF repair insufficient ({len(_bluf_issues_after)} issues remain) — fallback triggered"
                )
                _ef_fallback = True
                _ef_fallback_stage = "support_map_validation:bluf_repair_failed"
            else:
                logger.info("  ├ BLUF repair resolved all BLUF support issues")

        elif _has_hard_failure:
            # ── Hard fallback: finding-level support failures ──
            logger.warning(
                f"  ├ Support map hard failure (coverage={_sm_validation['coverage_ratio']:.2f}, "
                f"finding_issues={len(_finding_issues)}) — fallback triggered"
            )
            _ef_fallback = True
            _ef_fallback_stage = f"support_map_validation:coverage={_sm_validation['coverage_ratio']:.2f}"

        # ── Authorities source discipline ──
        from app.llm.report_composer import validate_authorities_source_discipline

        _auth_discipline = validate_authorities_source_discipline(report, evidence_bundle)
        if _auth_discipline["violations"]:
            logger.info(
                f"  ├ Authority discipline: {len(_auth_discipline['violations'])} violation(s), "
                f"caveat_added={_auth_discipline['caveat_added']}"
            )

        claim_groundings = build_groundings_from_structured_findings(report, evidence_bundle)
        _grounded_count = len(claim_groundings)
        logger.info(f"  ├ Evidence-first grounding: {_grounded_count} groundings built deterministically")

    elif elapsed_for_audit < (SCENARIO_TIMEOUT_S * 0.95):
        # ── Classic path: Combined audit + grounding (single LLM call) ──
        from app.config import VERIFY_MODEL as _claim_audit_model

        try:
            claim_audit_result, claim_groundings = await asyncio.wait_for(
                audit_and_ground_claims(OPENAI_API_KEY, report, pack, model=_claim_audit_model),
                timeout=CLAIM_AUDIT_TIMEOUT_S,
            )
            if claim_audit_result and claim_audit_result.get("any_unsupported_bluf"):
                # Corrective rewrite instead of [CAUTION] flag
                try:
                    rewrite = await asyncio.wait_for(
                        rewrite_bluf_supported_only(OPENAI_API_KEY, report, claim_audit_result),
                        timeout=6.0,
                    )
                    report["bluf_original"] = report.get("bluf", "")
                    report["bluf"] = rewrite.get("bluf_rewritten", report["bluf_original"])
                    # Append evidence gaps to legal_caveats
                    gaps = rewrite.get("evidence_gaps", [])
                    existing_caveats = report.get("legal_caveats", []) or []
                    report["legal_caveats"] = existing_caveats + [f"[EVIDENCE GAP] {g}" for g in gaps]
                    # Structured gaps for BLUF rewrite
                    for g in gaps:
                        bluf_structured_gaps.append(
                            EvidenceGap(
                                gap_statement=f"BLUF claim unsupported: {g[:120]}",
                                significance="A claim in the executive summary (BLUF) could not be verified against cited evidence and was removed during corrective rewrite.",
                                resolution_hint=f"Retrieve authoritative sources that directly support this BLUF claim: {g[:80]}",
                                source=GAP_SOURCE_BLUF_REWRITE,
                                gap_type=GAP_TYPE_BLUF_UNSUPPORTED,
                            )
                        )
                    logger.info(f"  ├ Claim audit: corrected BLUF, {len(gaps)} evidence gaps added")
                except (asyncio.TimeoutError, OSError, ConnectionError, RuntimeError) as rewrite_err:
                    # Expected infra failures — fall back to [CAUTION]
                    bluf = report.get("bluf", "")
                    if bluf and not bluf.startswith("[CAUTION]"):
                        report["bluf"] = f"[CAUTION] {bluf}"
                    logger.info(f"  ├ Claim audit: rewrite failed ({type(rewrite_err).__name__}), fell back to CAUTION")
                except Exception as rewrite_err:
                    # Unexpected bugs — fail loudly in tests
                    logger.error(f"  ├ BLUF rewrite unexpected error: {type(rewrite_err).__name__}: {rewrite_err}", exc_info=True)
                    if os.environ.get("TESTING"):
                        raise
                    bluf = report.get("bluf", "")
                    if bluf and not bluf.startswith("[CAUTION]"):
                        report["bluf"] = f"[CAUTION] {bluf}"
            elif claim_audit_result:
                logger.info(f"  ├ Claim audit: {claim_audit_result.get('audit_summary', 'ok')}")
            # Log grounding stats from combined result
            if claim_groundings:
                _grounded_count = sum(
                    1 for g in claim_groundings if g.support_type in ("SUPPORTS", "PARTIALLY_SUPPORTS")
                )
                _skipped_count = sum(1 for g in claim_groundings if g.support_type == "SKIPPED")
                logger.info(
                    f"  ├ Claim grounding: {len(claim_groundings)} claims, {_grounded_count} grounded, {_skipped_count} skipped"
                )
        except (asyncio.TimeoutError, OSError, ConnectionError, RuntimeError) as e:
            # Expected infra/timeout failures — skip audit gracefully
            logger.info(f"  ├ Combined audit+grounding: skipped ({type(e).__name__}: {e})")
        except Exception as e:
            # Unexpected bugs — fail loudly in tests, skip in production
            logger.error(f"  ├ Combined audit+grounding unexpected error (likely a bug): {type(e).__name__}: {e}", exc_info=True)
            if os.environ.get("TESTING"):
                raise

    # ── Post-grounding abstention feedback ──
    if claim_groundings:
        _non_skipped = [g for g in claim_groundings if g.support_type != "SKIPPED"]
        if _non_skipped:
            _grounding_rate = sum(
                1 for g in _non_skipped if g.support_type in ("SUPPORTS", "PARTIALLY_SUPPORTS")
            ) / len(_non_skipped)
            if _grounding_rate < 0.1:
                abstention_decisions.append(
                    AbstentionDecision(
                        level=AbstentionLevel.ABSTAIN,
                        reason=f"Claim grounding rate is critically low ({_grounding_rate:.0%}) — most claims lack evidence support.",
                        aspect="claim_grounding",
                        evidence_signals={"grounding_rate": round(_grounding_rate, 3)},
                    )
                )
            elif _grounding_rate < 0.3:
                abstention_decisions.append(
                    AbstentionDecision(
                        level=AbstentionLevel.HEDGE,
                        reason=f"Claim grounding rate is low ({_grounding_rate:.0%}) — many claims are not directly supported by retrieved evidence.",
                        aspect="claim_grounding",
                        evidence_signals={"grounding_rate": round(_grounding_rate, 3)},
                    )
                )

    # ── Corrective key_findings re-tagging (deterministic, no LLM) ──
    # Skip in evidence-first mode — labels are constrained at composition time
    findings_correction = {"findings_corrected": 0, "findings_moved_to_gaps": []}
    if claim_audit_result and not _evidence_first_active:
        try:
            findings_correction = correct_unsupported_findings(
                report,
                claim_audit_result,
                original_bluf_sentence_count=_original_bluf_sentence_count,
            )
            if findings_correction["findings_corrected"] > 0:
                logger.info(
                    f"  ├ Key findings: {findings_correction['findings_corrected']} unsupported finding(s) re-tagged to [GAP]"
                )
        except Exception as e:
            logger.info(f"  ├ Key findings correction: skipped ({type(e).__name__}: {e})")

    # ── F: Assemble structured evidence gaps from all enforcement gates ──
    all_structured_gaps: list[EvidenceGap] = []
    all_structured_gaps.extend(law_check.get("structured_gaps", []))
    all_structured_gaps.extend(snippet_check.get("structured_gaps", []))
    all_structured_gaps.extend(tier_check.get("structured_gaps", []))
    all_structured_gaps.extend(no_primary_policy.get("structured_gaps", []))
    all_structured_gaps.extend(rec_gate.get("structured_gaps", []))
    all_structured_gaps.extend(findings_correction.get("structured_gaps", []))
    all_structured_gaps.extend(bluf_structured_gaps)
    all_structured_gaps = dedup_gaps(all_structured_gaps)

    # ── F2: Per-country provenance gap — flag discussed nations lacking nation-authored OP sources ──
    _discussed_countries = set(countries or [])
    for _a in relevant_assessments:
        _ac = _a.get("country")
        if _ac:
            _discussed_countries.add(_ac)
    for _dc in _discussed_countries:
        _has_nation_authored = any(
            is_nation_authored(
                _d1_perspectives.get(s.source_id, s.source_perspective),
                _d1_countries.get(s.source_id, ""),
                _dc,
            )
            for s in pack.sources
        )
        if not _has_nation_authored:
            # Check if we have any OP sources at all (just not for this nation)
            _any_op = any(
                _d1_perspectives.get(s.source_id, s.source_perspective) == "official_primary" for s in pack.sources
            )
            if _any_op:
                _gap_msg = f"Official primary (OP) sources are present but none are authored by {_dc}. Policy-position claims about {_dc} rely on third-party analysis/reporting."
            else:
                _gap_msg = f"No official primary (OP) sources found for {_dc}. All policy-position claims rest on analytical/news sources."
            all_structured_gaps.append(
                EvidenceGap(
                    gap_statement=_gap_msg,
                    significance=f"Claims about {_dc}'s policy positions cannot be verified against that nation's own official documents.",
                    resolution_hint=f"Retrieve official government documents from {_dc} (e.g., national strategy, policy statements, government websites).",
                    source=GAP_SOURCE_SRC_PROVENANCE,
                    gap_type=GAP_TYPE_NO_OFFICIAL_PRIMARY,
                )
            )
    all_structured_gaps = dedup_gaps(all_structured_gaps)

    # ── F2b: Missing/underrepresented country gaps ──
    # Flag countries detected by the parser that have 0 objectives (completely missing
    # from analysis) or very few relative to other countries (structurally underrepresented).
    for _uc in _underrepresented_countries:
        all_structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{_uc} was identified as a relevant party but has no policy objectives in the corpus. The analysis lacks {_uc}'s perspective entirely.",
                significance=f"Without {_uc}'s objectives, the assessment cannot evaluate how this scenario affects {_uc}'s interests, which may understate diplomatic or legal risk.",
                resolution_hint=f"Retrieve {_uc} government policy documents, treaty positions, or diplomatic statements relevant to the scenario.",
                source="country_coverage",
                gap_type="MISSING_COUNTRY_OBJECTIVES",
            )
        )
    for _tc in _thin_countries:
        all_structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{_tc['country']} has only {_tc['objectives']} objective(s) vs. {_tc['max']} for the most-represented country. Coverage is structurally imbalanced.",
                significance=f"Thin coverage for {_tc['country']} may cause the analysis to underweight this country's interests and overweight the better-represented party.",
                resolution_hint=f"Supplement with additional {_tc['country']}-specific policy sources to balance the assessment.",
                source="country_coverage",
                gap_type="THIN_COUNTRY_COVERAGE",
            )
        )
    all_structured_gaps = dedup_gaps(all_structured_gaps)

    # ── F3: Mandatory evidence gaps when weak-support signals exist ──
    # Ensures evidence_gaps is always non-empty when the system detects weakness
    if not all_structured_gaps:
        _low_source_count = len(pack.sources) < 8
        _low_chunk_count = len(pack.chunks) < 10
        _has_hedge = any(d.level.value == "HEDGE" for d in abstention_decisions)
        _has_abstain = any(d.level.value == "ABSTAIN" for d in abstention_decisions)
        _mixed_trust = confidence_decomp.composite < 0.65
        _low_grounding = confidence_decomp.attribution < 0.5

        if _low_source_count:
            all_structured_gaps.append(
                EvidenceGap(
                    gap_statement=f"Only {len(pack.sources)} unique sources were retrieved for this analysis.",
                    significance="A narrow source base increases the risk of unrepresentative conclusions.",
                    resolution_hint="Broaden the search to include additional government, academic, and news sources.",
                    source="auto_quality_check",
                    gap_type="low_source_diversity",
                )
            )
        if _low_chunk_count:
            all_structured_gaps.append(
                EvidenceGap(
                    gap_statement=f"Only {len(pack.chunks)} evidence chunks were available for synthesis.",
                    significance="Limited evidence volume may result in incomplete policy coverage.",
                    resolution_hint="Retrieve additional documents relevant to the scenario's key actions and countries.",
                    source="auto_quality_check",
                    gap_type="low_evidence_volume",
                )
            )
        if _has_hedge or _has_abstain:
            _weak_dims = [d.aspect for d in abstention_decisions if d.level.value in ("HEDGE", "ABSTAIN")]
            all_structured_gaps.append(
                EvidenceGap(
                    gap_statement=f"Confidence is below threshold on: {', '.join(_weak_dims)}.",
                    significance="Findings in these areas should be treated as preliminary rather than definitive.",
                    resolution_hint="Supplement with targeted retrieval for the weak dimensions.",
                    source="auto_quality_check",
                    gap_type="low_confidence_dimension",
                )
            )
        if _mixed_trust and not _has_hedge and not _has_abstain:
            all_structured_gaps.append(
                EvidenceGap(
                    gap_statement=f"Composite confidence is moderate ({confidence_decomp.composite:.2f}).",
                    significance="The analysis draws on a mix of strong and weak signals.",
                    resolution_hint="Review cited sources for authoritative corroboration of key claims.",
                    source="auto_quality_check",
                    gap_type="moderate_confidence",
                )
            )

    # ── F4: Legal-anchor insufficient gap ──
    # When the query is clearly legal but no binding treaty text was surfaced,
    # add an explicit evidence gap so the report doesn't silently lack LAW findings.
    _f4_query_type = pack.diagnostics.get("query_type")
    _f4_instrument = pack.diagnostics.get("instrument")
    _f4_binding = evidence_quality.get("binding_authority_present", False)
    _f4_law_count = sum(
        1 for f in (report.get("key_findings") or [])
        if isinstance(f, str) and f.strip().startswith("[LAW]")
    )
    if _f4_query_type == "legal_provision" and _f4_instrument and not _f4_binding and _f4_law_count == 0:
        all_structured_gaps.append(
            EvidenceGap(
                gap_statement=(
                    f"This scenario raises legal questions under {_f4_instrument}, but binding treaty/statutory "
                    f"text was not surfaced strongly enough in retrieval. Legal conclusions rely on secondary "
                    f"interpretation rather than direct legal authority."
                ),
                significance=(
                    "Without binding treaty text, [LAW] findings cannot be confidently stated. "
                    "Recommendations should be treated as policy-informed rather than legally authoritative."
                ),
                resolution_hint=(
                    f"Retrieve primary {_f4_instrument} treaty articles and statutory text directly. "
                    f"Verify that the corpus contains the relevant instrument text and that it is tagged "
                    f"as legal_instrument with authority_tier=1."
                ),
                source="legal_anchor_check",
                gap_type="no_binding_legal_authority",
            )
        )
        logger.info(
            "  ├ Legal-anchor gap: query_type=%s instrument=%s but tier1a=0, law_findings=0",
            _f4_query_type,
            _f4_instrument,
        )

    # ── Stage 4: Analyze (risk scoring) ──
    _report("analyze", f"{len(structured_conflicts)} conflicts, risk scoring")
    all_cross_impacts = report.get("cross_country_impacts", []) + [c.to_dict() for c in structured_conflicts]
    risk = compute_risk(
        relevant_assessments, all_cross_impacts,
        scenario_text=scenario_text, actions=actions,
        countries=countries, underrepresented_countries=_underrepresented_countries,
    )

    # ── Items 23 + 25: Calibration eval + Policy graph ──
    calibration_report = compute_calibration_from_assessments(relevant_assessments)
    policy_graph = build_policy_graph(
        countries,
        all_cross_impacts,
        relevant_assessments,
        policy_timelines=policy_timelines,
    )

    analysis_ms = round((time.time() - t_analysis) * 1000)
    logger.info(
        f"  ├ Analysis: {len(structured_conflicts)} conflicts, {len(policy_gaps)} gaps, risk={risk.overall.value} ({risk.overall_score:.2f})  ({analysis_ms}ms)"
    )

    # ── Enrich assessments with qualitative confidence labels ──
    # _source_tiers already built above (before conflict detection)
    enrich_assessments_with_labels(relevant_assessments, _source_tiers, _source_dates)

    # ── Attribution confidence caps for missing nation-authored sources ──
    _attr_caps = _apply_attribution_confidence_caps(relevant_assessments, policy_attribution_results, query_intent)
    if _attr_caps.get("nation_authored_cap_applied"):
        logger.info("  ├ Attribution confidence caps: %s", _attr_caps["nation_authored_cap_applied"])

    trust_summary = compute_trust_summary(relevant_assessments)
    normalize_agencies_batch(relevant_assessments)

    # ── Stage 5: Audit ──
    _report("audit")

    # ── Stage 6: Finalize ──
    _report("finalize")
    all_cited, citation_details = collect_cited_sources(
        relevant_assessments,
        report,
        stakeholders,
        structured_conflicts,
        pack,
        _prefetched_rows=_source_meta_rows,
    )

    total_ms = round((time.time() - t_start) * 1000)
    n_viols = sum(len(v) for v in violations_by_country.values())
    logger.info(
        f"  └ Done  {total_ms}ms  assessments={len(all_assessments)}  violations={n_viols}  risk={risk.overall.value}"
    )

    delete_checkpoint(run_id)
    cleanup_old_checkpoints()

    composer_reasoning = report.pop("_reasoning", [])
    reasoning_trace = build_reasoning_trace(
        parser_reasoning,
        reranker_reasoning,
        summarizer_reasoning,
        evaluator_reasoning,
        composer_reasoning,
    )
    if claim_audit_result:
        from app.config import VERIFY_MODEL as _audit_model

        reasoning_trace.append(
            {
                "stage": "Claim Audit",
                "model": _audit_model,
                "thoughts": [claim_audit_result.get("audit_summary", "")],
            }
        )

    # ── E1: Legal Defensibility Scorecard (deterministic assembly) ──
    _law_findings_after = sum(
        1 for f in (report.get("key_findings") or []) if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )
    _evidence_gap_count = len(
        [c for c in (report.get("legal_caveats") or []) if isinstance(c, str) and c.startswith("[EVIDENCE GAP]")]
    )
    _bluf_corrected = "bluf_original" in report
    _unsupported_bluf = claim_audit_result.get("any_unsupported_bluf", False) if claim_audit_result else False

    # Source perspective mix from pack sources
    _perspective_counts: dict[str, int] = {}
    for _ps in pack.sources:
        _p = _ps.source_perspective or "unknown"
        _perspective_counts[_p] = _perspective_counts.get(_p, 0) + 1

    defensibility_scorecard = {
        "primary_authority_present": evidence_quality.get("primary_authority_present", False),
        "authority_mix": evidence_quality.get("authority_mix", {}),
        "source_perspective_mix": _perspective_counts,
        "has_official_primary": _perspective_counts.get("official_primary", 0) > 0,
        "law_findings_before": _law_findings_before,
        "law_findings_after": _law_findings_after,
        "law_tag_downgrades": law_check.get("downgrades_applied", 0),
        "law_tag_violations": len(law_check.get("violations", [])),
        "snippet_provenance_failures": snippet_check.get("provenance_downgrades", 0),
        "law_tier_downgrades": tier_check.get("tier_downgrades", 0),
        "claim_audit_unsupported_bluf": _unsupported_bluf,
        "bluf_corrected": _bluf_corrected,
        "findings_corrected": findings_correction.get("findings_corrected", 0),
        "evidence_gaps_count": _evidence_gap_count,
        "instrument_detected": pack.diagnostics.get("instrument_detected"),
        "instrument_hard_filter": pack.diagnostics.get("instrument_hard_filter", False),
        "authority_first_pass": pack.diagnostics.get("authority_first_pass", 0),
        "no_primary_authority_policy_applied": no_primary_policy.get("no_primary_authority_policy_applied", False),
        "no_primary_authority_law_downgrades": no_primary_policy.get("no_primary_authority_law_downgrades", 0),
        "recommendations_gated": rec_gate.get("recommendations_gated", 0),
        "nation_authored_confidence_caps": _attr_caps.get("nation_authored_cap_applied", {}),
    }

    # ── E1b: Policy-authorship coverage metric (scoped to policy-position claims) ──
    import re as _re_mod

    _POLICY_POSITION_KEYWORDS = _re_mod.compile(
        r"\b(policy|strategy|position|commitment|obligation|shall|must|"
        r"declares?|affirms?|asserts?|maintains?|pledges?)\b",
        _re_mod.I,
    )
    _POLICY_DOC_TYPES = frozenset({"official_policy_strategy", "treaty_text", "statute_regulation"})

    _total_policy_assessments = 0
    _nation_grounded_assessments = 0

    for _pa in all_assessments:
        if _pa.get("verdict") not in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"):
            continue

        _pa_obj_text = _pa.get("objective_text", "")
        _pa_instrument = _pa.get("instrument", "")
        _pa_cited_sids = _pa.get("citations", [])
        _pa_cited_doc_types = {_d1_doc_types.get(sid, "") for sid in _pa_cited_sids}

        _is_policy_claim = (
            _POLICY_POSITION_KEYWORDS.search(_pa_obj_text) or _pa_instrument or _pa_cited_doc_types & _POLICY_DOC_TYPES
        )
        if not _is_policy_claim:
            continue

        _total_policy_assessments += 1
        _pa_country = _pa.get("country", "")

        # Nation-authored = official_primary + country matches
        _grounded = any(
            (_d1_perspectives.get(sid, "unknown") == "official_primary")
            and (_d1_countries.get(sid, "") or "").strip().lower() == _pa_country.strip().lower()
            for sid in _pa_cited_sids
        )
        if _grounded:
            _nation_grounded_assessments += 1

    _policy_coverage = (_nation_grounded_assessments / _total_policy_assessments) if _total_policy_assessments else 0.0
    defensibility_scorecard["policy_authorship_coverage"] = round(_policy_coverage, 3)
    defensibility_scorecard["policy_assessments_total"] = _total_policy_assessments
    defensibility_scorecard["policy_assessments_grounded"] = _nation_grounded_assessments

    # Phase 1.6: Timeline staleness in scorecard
    _all_timeline_warnings = []
    _supersession_count = 0
    for _tl_c, _tl in policy_timelines.items():
        _all_timeline_warnings.extend(_tl.staleness_warnings)
        if _tl.has_supersession:
            _supersession_count += 1
    defensibility_scorecard["policy_timeline_warnings"] = len(_all_timeline_warnings)
    defensibility_scorecard["policy_supersessions_detected"] = _supersession_count

    # Compact one-line summary for Langfuse trace scanning
    _sc = defensibility_scorecard
    _scorecard_summary = (
        f"LAW {_sc['law_findings_after']}/{_sc['law_findings_before']} survived"
        f" | Primary authority: {'yes' if _sc['primary_authority_present'] else 'NO'}"
        f" | OP sources: {'yes' if _sc['has_official_primary'] else 'NO'}"
        f" | Policy coverage: {_sc.get('policy_authorship_coverage', 0):.0%} ({_sc.get('policy_assessments_grounded', 0)}/{_sc.get('policy_assessments_total', 0)})"
        f" | Gaps: {_sc['evidence_gaps_count']}"
        f" | BLUF corrected: {'yes' if _sc['bluf_corrected'] else 'no'}"
    )
    logger.info(f"  ├ Scorecard: {_scorecard_summary}")

    # ── F: Evidence gap diagnostics summary ──
    _evidence_gaps_total = len(all_structured_gaps)
    _evidence_gaps_by_source: dict[str, int] = {}
    _evidence_gaps_by_type: dict[str, int] = {}
    for _g in all_structured_gaps:
        _evidence_gaps_by_source[_g.source] = _evidence_gaps_by_source.get(_g.source, 0) + 1
        if _g.gap_type:
            _evidence_gaps_by_type[_g.gap_type] = _evidence_gaps_by_type.get(_g.gap_type, 0) + 1
    if _evidence_gaps_total:
        _src_parts = ", ".join(f"{k}:{_evidence_gaps_by_source[k]}" for k in sorted(_evidence_gaps_by_source))
        _evidence_gaps_summary = f"{_evidence_gaps_total} total | {_src_parts}"
    else:
        _evidence_gaps_summary = "0 total"

    # ── Aggregate status override ────────────────────────────────────────
    # The LLM composer may set needs_clarification / insufficient_evidence
    # even when evidence is abundant.  Apply a deterministic majority-evidence
    # rule so that a healthy analysis (enough supported verdicts, no
    # fabrication) keeps status = "ok" — preserving integrity while avoiding
    # over-refusals.
    _raw_status = report.get("status", "ok")
    if _raw_status in ("needs_clarification", "insufficient_evidence") and relevant_assessments:
        _supported = sum(
            1
            for a in relevant_assessments
            if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT")
            and (a.get("evidence_quote", "").strip() or a.get("citations"))
        )
        _total = len(relevant_assessments)
        _supported_ratio = _supported / _total if _total else 0
        # Check for critical faults from verifier / claim audit
        _has_critical = any(
            g.gap_type in ("UNGROUNDED_CLAIM", "FABRICATED_CLAIM", "FABRICATED_CITATION") for g in all_structured_gaps
        )
        if _supported >= 5 and _supported_ratio >= 0.5 and not _has_critical:
            _final_status = "ok"
            logger.info(
                f"  ├ Status override: {_raw_status} → ok "
                f"(supported={_supported}/{_total}, ratio={_supported_ratio:.2f}, no critical faults)"
            )
        else:
            _final_status = _raw_status
    else:
        _final_status = _raw_status

    # ── Temporal intelligence (lightweight, no LLM) ──
    try:
        _sources_for_temporal = [
            {
                "source_id": s.source_id,
                "title": s.title,
                "publish_date": s.publish_date,
                "fetched_at": s.fetched_at,
                # Authority metadata for legal-instrument-aware staleness scoring
                "authority_tier": (
                    int(s.authority_sub_tier[0]) if s.authority_sub_tier and s.authority_sub_tier[0].isdigit() else 3
                ),
                "policy_state": s.policy_state,
                "doc_type": s.policy_expression_type,
            }
            for s in pack.sources
        ]
        _evidence_texts = [c.text for c in pack.chunks[:20]]
        temporal_context = analyze_temporal_context(
            scenario_text=scenario_text,
            sources=_sources_for_temporal,
            evidence_texts=_evidence_texts,
            assessments=relevant_assessments,
        )
        temporal_data = {
            "recency_score": temporal_context.recency_score,
            "staleness_warnings": temporal_context.staleness_warnings,
            "evidence_dates": temporal_context.evidence_dates,
            "timeline": temporal_context.timeline[:15],
            "temporal_range": temporal_context.temporal_range,
        }
    except Exception as e:
        logger.warning(f"  ├ Temporal analysis failed (non-fatal): {e}")
        temporal_data = {}

    # ── Late-stage confidence update with temporal + conflict signals ──
    if temporal_data or structured_conflicts:
        confidence_decomp = compute_confidence_decomposition(
            pack_diagnostics=pack.diagnostics,
            policy_attribution_results=policy_attribution_results,
            evidence_quality=evidence_quality,
            temporal_data=temporal_data,
            query_intent=query_intent,
        )
        # Conflict penalty: reduce composite confidence when confirmed conflicts exist
        _confirmed_conflicts = sum(
            1 for c in structured_conflicts if getattr(c, "conflict_confidence_label", "") == "Confirmed"
        )
        if _confirmed_conflicts > 0:
            # Each confirmed conflict reduces attribution confidence by 0.05 (capped)
            _conflict_penalty = min(0.15, _confirmed_conflicts * 0.05)
            confidence_decomp.attribution = max(0.2, confidence_decomp.attribution - _conflict_penalty)
            logger.info(
                f"  ├ Conflict penalty: -{_conflict_penalty:.2f} attribution for {_confirmed_conflicts} confirmed conflict(s)"
            )

    # ── Generation quality metrics (Phase D1) ──
    _findings = report.get("key_findings", [])
    # Use canonical bluf_sentences if available, else fall back to splitter
    from app.llm.report_composer import split_bluf_sentences as _split_bluf

    _bluf_sents_arr = report.get("bluf_sentences")
    if isinstance(_bluf_sents_arr, list) and _bluf_sents_arr:
        _bluf_sents = _bluf_sents_arr
    else:
        _bluf_text = (report.get("bluf", "") or "").strip()
        _bluf_sents = _split_bluf(_bluf_text)

    # Phase F: Hard BLUF cap — truncate to 3 sentences on ALL paths
    _BLUF_MAX_SENTENCES = 3
    if len(_bluf_sents) > _BLUF_MAX_SENTENCES:
        logger.info(f"  ├ BLUF hard cap: {len(_bluf_sents)} → {_BLUF_MAX_SENTENCES} sentences")
        _bluf_sents = _bluf_sents[:_BLUF_MAX_SENTENCES]
        report["bluf_sentences"] = _bluf_sents
        report["bluf"] = " ".join(_bluf_sents)

    _gen_quality: dict = {
        "path": "evidence_first" if _evidence_first_active else "classic",
        "ef_routing_reason": _ef_reason if _ef_attempted else None,
        "ef_routing_blocker": _ef_blocker if _ef_attempted else None,
        "evidence_first_attempted": _ef_attempted,
        "evidence_first_fallback_to_classic": _ef_fallback,
        "fallback_reason": _ef_fallback_stage,
        "bluf_sentence_count": len(_bluf_sents),
        "finding_count": len(_findings),
        "gap_count": sum(1 for f in _findings if isinstance(f, str) and f.strip().upper().startswith("[GAP]")),
        "law_downgrades": law_check.get("downgrades_applied", 0),
        "label_downgrades": 0,
        "unsupported_claims": (
            claim_audit_result.get("audit_summary", {}).get("unsupported", 0) if claim_audit_result else 0
        ),
        "quote_failures": snippet_check.get("provenance_downgrades", 0),
        "authority_violations": 0,
    }

    if _evidence_first_active:
        _gen_quality["label_downgrades"] = _ef_validation.get("label_downgrades", 0)
        _gen_quality["support_coverage_ratio"] = _sm_validation.get("coverage_ratio", 0.0)
        _gen_quality["authority_violations"] = len(_auth_discipline.get("violations", []))

        # ── LAW opportunity vs usage metrics ──
        if evidence_bundle is not None:
            _law_eligible = [ea for ea in evidence_bundle.assertions if "LAW" in ea.eligible_labels]
            _gen_quality["law_eligible_assertion_count"] = len(_law_eligible)
            _gen_quality["law_candidate_count"] = min(len(_law_eligible), 8)  # matches _build_evidence_first_input cap
            # Count LAW findings drafted by the model
            _sf_list = report.get("structured_findings", [])
            _law_drafted = sum(1 for f in _sf_list if f.get("draft_label") == "LAW")
            _gen_quality["law_draft_count"] = _law_drafted
            # Count LAW findings that survived validation (in key_findings)
            _law_final = sum(1 for f in _findings if isinstance(f, str) and f.strip().upper().startswith("[LAW]"))
            _gen_quality["law_final_count"] = _law_final
            # LAW downgrades from validation (label_downgrades that specifically hit LAW)
            _gen_quality["law_downgrade_count"] = _ef_validation.get("law_downgrades", 0)

        # BLUF support coverage — use canonical bluf_sentences count
        _sm = report.get("support_map", {})
        _bluf_supports = _sm.get("bluf_supports", [])
        _bluf_covered = sum(1 for bs in _bluf_supports if bs.get("assertion_ids"))
        _bluf_count_for_metric = len(_bluf_sents)
        _gen_quality["bluf_support_coverage_ratio"] = (
            round(_bluf_covered / _bluf_count_for_metric, 3) if _bluf_count_for_metric else 1.0
        )

        # Structured finding ref validity
        _sf = report.get("structured_findings", [])
        _sf_valid = sum(1 for f in _sf if f.get("evidence_ids") or f.get("draft_label") == "GAP")
        _gen_quality["structured_finding_ref_validity_rate"] = round(_sf_valid / len(_sf), 3) if _sf else 1.0

    # Classic path metrics too
    _gen_quality["abstention_rate"] = round(
        sum(1 for d in abstention_decisions if d.level.value in ("ABSTAIN", "HEDGE"))
        / max(len(abstention_decisions), 1),
        3,
    )

    pack.diagnostics["generation_quality"] = _gen_quality

    response = {
        "status": _final_status,
        "scenario_summary": scenario_summary,
        "parsed_actions": actions,
        "assessments": relevant_assessments,
        "violations_by_country": dict(violations_by_country),
        "cross_country_impacts": report.get("cross_country_impacts", []),
        "structured_conflicts": [c.to_dict() for c in structured_conflicts],
        "policy_gaps": [g.to_dict() for g in policy_gaps],
        "risk": apply_thresholds(
            risk, preset=risk_profile, assessments=relevant_assessments, source_tiers=_source_tiers
        ),
        "bluf": report.get("bluf", ""),
        "bluf_sentences": report.get("bluf_sentences", []),
        "executive_summary": report.get("executive_summary", ""),
        "authorities_and_constraints": report.get("authorities_and_constraints", []),
        "recommended_actions": report.get("recommended_actions", []),
        "key_findings": report.get("key_findings", []),
        "decision_matrix": report.get("decision_matrix", []),
        "legal_caveats": report.get("legal_caveats", []),
        "evidence_gaps": [g.to_dict() for g in all_structured_gaps],
        "temporal_context": temporal_data,
        "defensibility_scorecard": defensibility_scorecard,
        "trust_summary": trust_summary,
        "generation_quality": pack.diagnostics.get("generation_quality", {}),
        "policy_attribution": {
            c: {"level": r.level.value, "signals": r.signals} for c, r in policy_attribution_results.items()
        },
        "claim_groundings": [grounding_to_dict(g) for g in claim_groundings],
        "policy_timelines": {c: tl.to_dict() for c, tl in policy_timelines.items()},
        "query_intent": query_intent.to_dict(),
        "confidence_decomposition": confidence_decomp.to_dict(),
        "abstention_decisions": [d.to_dict() for d in abstention_decisions],
        "comparison_fairness": fairness_report.to_dict(),
        "policy_graph": policy_graph.to_dict(),
        "calibration": calibration_report.to_dict(),
        "stakeholders": stakeholders,
        "citations": sorted(all_cited),
        "citation_details": citation_details,
        "reasoning_trace": reasoning_trace,
        "diagnostics": {
            "total_ms": total_ms,
            "parse_ms": parse_ms,
            "retrieval_ms": round((t_eval - t_ret) * 1000),
            "evaluation_ms": round((t_compose - t_eval) * 1000),
            "composition_ms": compose_ms,
            "analysis_ms": analysis_ms,
            "countries": countries,
            "underrepresented_countries": _underrepresented_countries,
            "thin_countries": _thin_countries,
            "objectives_retrieved": len(objectives),
            "evidence_chunks": len(pack.chunks),
            "assessments_total": len(all_assessments),
            "assessments_backfilled": assessments_backfilled_count,
            "assessments_relevant": len(relevant_assessments),
            "violations_count": n_viols,
            "conflicts_count": len(structured_conflicts),
            "gaps_count": len(policy_gaps),
            "risk_level": risk.overall.value,
            "risk_score": round(risk.overall_score, 3),
            "re_search": re_search_performed,
            "re_search_score": re_search_score,
            "re_search_signals": re_search_signals,
            "claim_audit": claim_audit_result.get("audit_summary") if claim_audit_result else None,
            "claim_audit_unsupported_bluf": (
                claim_audit_result.get("any_unsupported_bluf") if claim_audit_result else None
            ),
            "claim_audit_corrected": "bluf_original" in report,
            "evidence_gaps_added": len(
                [c for c in (report.get("legal_caveats") or []) if c.startswith("[EVIDENCE GAP]")]
            ),
            "law_tag_violations": law_check.get("violations", []),
            "law_tag_downgrades": law_check.get("downgrades_applied", 0),
            "snippet_provenance_checks": snippet_check.get("provenance_checks", 0),
            "snippet_provenance_failures": snippet_check.get("provenance_failures", []),
            "snippet_provenance_downgrades": snippet_check.get("provenance_downgrades", 0),
            "law_tier_checks": tier_check.get("tier_checks", 0),
            "law_tier_downgrades": tier_check.get("tier_downgrades", 0),
            "evidence_quality": evidence_quality,
            "web_cascade": pack.diagnostics.get("web_cascade", {}),
            "web_policy": pack.diagnostics.get("web_policy", {}),
            "multi_query_count": pack.diagnostics.get("multi_query_count"),
            "multi_query_successful": pack.diagnostics.get("multi_query_successful"),
            "findings_corrected": findings_correction.get("findings_corrected", 0),
            "no_primary_authority_policy_applied": no_primary_policy.get("no_primary_authority_policy_applied", False),
            "no_primary_authority_law_downgrades": no_primary_policy.get("no_primary_authority_law_downgrades", 0),
            "defensibility_scorecard_summary": _scorecard_summary,
            "evidence_gaps_total": _evidence_gaps_total,
            "evidence_gaps_by_source": _evidence_gaps_by_source,
            "evidence_gaps_by_type": _evidence_gaps_by_type,
            "evidence_gaps_summary": _evidence_gaps_summary,
            "recency_score": temporal_data.get("recency_score", None),
            "staleness_warnings_count": len(temporal_data.get("staleness_warnings", [])),
            "numerical_issues": claim_audit_result.get("numerical_issues", []) if claim_audit_result else [],
            "temporal_issues": claim_audit_result.get("temporal_issues", []) if claim_audit_result else [],
            "claim_grounding_total": len(claim_groundings),
            "claim_grounding_supported": sum(1 for g in claim_groundings if g.support_type == "SUPPORTS"),
            "claim_grounding_partial": sum(1 for g in claim_groundings if g.support_type == "PARTIALLY_SUPPORTS"),
            "claim_grounding_unrelated": sum(1 for g in claim_groundings if g.support_type == "UNRELATED"),
            "claim_grounding_with_offsets": sum(1 for g in claim_groundings if g.start_char is not None),
            "trust_map": get_trust_map_summary(),
            "cost": cost.summary(),
        },
    }

    # ── Source Manifest (P3: "show your cards") ──
    _country_coverage: dict[str, dict] = {}
    for _s in pack.sources:
        _sc = _s.source_country or "Unknown"
        if _sc not in _country_coverage:
            _country_coverage[_sc] = {"count": 0, "tiers": {}, "max_year": None}
        _country_coverage[_sc]["count"] += 1
        _t = _s.tier or "unknown"
        _country_coverage[_sc]["tiers"][_t] = _country_coverage[_sc]["tiers"].get(_t, 0) + 1
        _py = _s.published_year
        if _py and (not _country_coverage[_sc]["max_year"] or _py > _country_coverage[_sc]["max_year"]):
            _country_coverage[_sc]["max_year"] = _py

    _tier_mix: dict[str, int] = {}
    _max_evidence_year = None
    for _s in pack.sources:
        _t = _s.tier or "unknown"
        _tier_mix[_t] = _tier_mix.get(_t, 0) + 1
        _py = _s.published_year
        if _py and (not _max_evidence_year or _py > _max_evidence_year):
            _max_evidence_year = _py

    # ── Evidence-first response fields ──
    if evidence_bundle is not None:
        response["structured_findings"] = report.get("structured_findings", [])
        response["evidence_assertions"] = [a.to_dict() for a in evidence_bundle.assertions]
        response["diagnostics"]["evidence_synthesis"] = evidence_bundle.diagnostics

    response["source_manifest"] = {
        "total_sources": len(pack.sources),
        "total_chunks": len(pack.chunks),
        "tier_mix": _tier_mix,
        "max_evidence_year": _max_evidence_year,
        "country_coverage": _country_coverage,
        "sources": [
            {
                "source_id": _s.source_id,
                "title": _s.title,
                "tier": _s.tier or "unknown",
                "authority_sub_tier": _s.authority_sub_tier,
                "authority_eligible": _s.authority_eligible,
                "url": _s.canonical_url or "",
                "country": _s.source_country or "",
                "perspective": _s.source_perspective,
                "publisher_entity": _s.publisher_entity or "",
                "last_checked": _s.fetched_at,
            }
            for _s in pack.sources[:30]  # cap to avoid huge payloads
        ],
    }

    # ── Run Manifest / Receipt (reproducibility + auditability) ──
    response["run_manifest"] = {
        "run_id": run_id,
        "timestamp": datetime.now().isoformat()[:19],
        "git_sha": _GIT_SHA,
        "models": {
            "evaluator": EVALUATOR_MODEL,
            "composer": COMPOSER_MODEL,
        },
        "config": {
            "scenario_timeout_s": SCENARIO_TIMEOUT_S,
            "max_chunks": SCENARIO_MAX_CHUNKS,
            "max_obj_per_country": MAX_OBJ_PER_COUNTRY,
            "min_confidence": MIN_CONFIDENCE,
            "eval_concurrency": EVAL_CONCURRENCY,
            "eval_batch_size": EVAL_BATCH_SIZE,
            "db_path": str(CURATED_DB_PATH),
            "risk_profile": risk_profile,
            "use_web": use_web,
            "web_retrieval_enabled": WEB_RETRIEVAL_ENABLED,
        },
        "evidence": {
            "source_ids": sorted(s.source_id for s in pack.sources),
            "chunk_ids": sorted(c.chunk_id for c in pack.chunks),
            "total_sources": len(pack.sources),
            "total_chunks": len(pack.chunks),
        },
        "trust_summary": trust_summary["level"],
    }

    cost_info = cost.summary()
    await asyncio.to_thread(
        log_run,
        endpoint=endpoint_name,
        request_text=scenario_text,
        response_status=report.get("status", "ok"),
        total_ms=total_ms,
        llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0),
        evidence_chunks=len(pack.chunks),
        assessments=len(all_assessments),
        violations=n_viols,
        metrics_json=build_metrics_json(pack.diagnostics),
    )

    if include_evidence:
        # Rebuild from current pack state to ensure consistency after potential re-search
        _final_persp_map = {s.source_id: s.source_perspective for s in pack.sources}
        evidence_chunks_final = [
            {
                "source_id": c.source_id,
                "text": sanitize_chunk(c.text),
                "source_perspective": _final_persp_map.get(c.source_id, "unknown"),
            }
            for c in pack.chunks
        ]
        final_evidence = boost_evidence_by_source_quality(evidence_chunks_final, pack.sources)
        response["evidence_sources"] = [
            {
                "source_id": s.source_id,
                "title": s.title,
                "url": s.canonical_url,
                "tier": s.tier,
                "source_perspective": s.source_perspective,
            }
            for s in pack.sources
        ]
        response["evidence_chunks"] = final_evidence

    # Cache successful response
    if response.get("status") == "ok":
        response_cache.put(scenario_text, countries, use_web, response)

    return response
