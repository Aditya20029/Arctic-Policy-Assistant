"""
Shared scenario evaluation pipeline.

Extracts the common retrieve → rerank → summarize → evaluate → re-search → 
stakeholders → compose → risk → citations pipeline used by both
/scenario/analyze and /scenario/confirm endpoints.
"""

import asyncio
import logging
import time
from collections import defaultdict

from langfuse import observe

from app.config import (
    OPENAI_API_KEY, CURATED_DB_PATH,
    EVALUATOR_MODEL, COMPOSER_MODEL,
    COMPOSER_REASONING_EFFORT, EVALUATOR_REASONING_EFFORT,
    SCENARIO_TIMEOUT_S, RERANK_ENABLED,
    EVAL_BATCH_SIZE, SCENARIO_MAX_CHUNKS, MAX_OBJ_PER_COUNTRY, MIN_CONFIDENCE, MAX_WEB_QUERIES,
    load_allowlist_domains, VALID_COUNTRIES, normalize_country,
)
from app.retrievers.web_search import get_web_api_key
from app.evidence import EvidencePack, merge_packs
from app.retrievers.curated_sqlite import curated_retrieve
from app.retrievers.objectives_sqlite import retrieve_objectives
from app.retrievers.reranker import rerank_chunks
from app.retrievers.relationships import get_allies_opponents, get_relationship_queries
from app.retrievers.objective_web_search import objective_aware_web_search
from app.retrievers.multi_query_web import multi_query_web_search
from app.retrievers.source_quality import boost_evidence_by_source_quality
from app.llm.objective_evaluator import evaluate_objectives
from app.llm.report_composer import compose_report
from app.llm.evidence_summarizer import summarize_evidence_for_country
from app.llm.cost_tracker import reset_tracker
from app.analysis.risk_scoring import compute_risk
from app.analysis.conflict_detection import detect_cross_country_conflicts, detect_policy_gaps
from app.text_utils import sanitize_chunk, safe_truncate
from app.checkpoint import save_checkpoint, delete_checkpoint, cleanup_old_checkpoints
from app.audit import log_run
import app.response_cache as response_cache

logger = logging.getLogger(__name__)


# ── Helpers ──

def rank_evidence_for_country(country: str, all_evidence: list[dict], max_chunks: int = 30) -> list[dict]:
    """Reorder evidence to prioritize chunks relevant to this country."""
    from app.config import COUNTRY_NORMALIZATION
    country_lower = country.lower()
    aliases = {country_lower}
    for alias, canonical in COUNTRY_NORMALIZATION.items():
        if canonical.lower() == country_lower or canonical == country:
            aliases.add(alias)
    relevant = []
    other = []
    for chunk in all_evidence:
        text_lower = chunk.get("text", "").lower()
        if any(a in text_lower for a in aliases):
            relevant.append(chunk)
        else:
            other.append(chunk)
    return (relevant + other)[:max_chunks]


def build_search_query(scenario_summary: str, actions: list[dict]) -> str:
    """Build a search query from scenario summary + first 3 action terms."""
    action_terms = " ".join(a.get("action", "") for a in actions[:3])
    return f"{scenario_summary} {action_terms}"


def build_reasoning_trace(
    parser_reasoning: list,
    reranker_reasoning: list,
    summarizer_reasoning: list,
    evaluator_reasoning: list,
    composer_reasoning: list,
) -> list[dict]:
    """Assemble the reasoning trace from all LLM pipeline stages."""
    from app.config import PARSER_MODEL, VERIFY_MODEL, EVALUATOR_MODEL, COMPOSER_MODEL
    trace = []
    if parser_reasoning:
        trace.append({"stage": "Scenario Parsing", "model": PARSER_MODEL, "thoughts": parser_reasoning})
    if reranker_reasoning:
        trace.append({"stage": "Evidence Reranking", "model": VERIFY_MODEL, "thoughts": reranker_reasoning})
    if summarizer_reasoning:
        trace.append({"stage": "Evidence Summarization", "model": VERIFY_MODEL, "thoughts": summarizer_reasoning})
    if evaluator_reasoning:
        trace.append({"stage": "Objective Evaluation", "model": EVALUATOR_MODEL, "thoughts": evaluator_reasoning})
    if composer_reasoning:
        trace.append({"stage": "Report Composition", "model": COMPOSER_MODEL, "thoughts": composer_reasoning})
    return trace


def prepare_objectives_by_country(objectives, pack: EvidencePack):
    """Prepare objectives grouped by country with evidence."""
    valid_source_ids = {s.source_id for s in pack.sources} | {obj.source_id for obj in objectives}
    evidence_chunks_dicts = [{
        "source_id": c.source_id,
        "text": sanitize_chunk(c.text),
        "section_path": c.section_path or "",
        "heading": c.heading or "",
    } for c in pack.chunks]
    combined_evidence = boost_evidence_by_source_quality(evidence_chunks_dicts, pack.sources)

    by_country: dict[str, list[dict]] = defaultdict(list)
    for obj in objectives:
        by_country[obj.country].append({
            "objective_id": obj.objective_id,
            "country": obj.country,
            "agency": obj.agency,
            "objective_text": obj.objective_text,
            "source_id": obj.source_id,
        })
    # Cap per country
    for c in list(by_country):
        by_country[c] = by_country[c][:MAX_OBJ_PER_COUNTRY]

    return valid_source_ids, combined_evidence, by_country


def collect_cited_sources(relevant_assessments, report, stakeholders, structured_conflicts, pack):
    """Collect all cited source_ids and render citation details."""
    import os, sqlite3
    all_cited = set()
    for a in relevant_assessments:
        all_cited.update(a.get("citations", []))
    for impact in report.get("cross_country_impacts", []):
        all_cited.update(impact.get("citations", []))
    for entry in stakeholders.get("allies", []) + stakeholders.get("opponents", []):
        all_cited.update(entry.get("citations", []))
    for cf in structured_conflicts:
        all_cited.update(cf.citations)

    # Render from DB
    citation_details = []
    if all_cited and os.path.exists(CURATED_DB_PATH):
        try:
            from app.db_pool import get_connection
            con = get_connection(CURATED_DB_PATH)
            placeholders = ','.join('?' for _ in all_cited)
            rows = con.execute(
                f"SELECT source_id, title, canonical_url, tier FROM sources WHERE source_id IN ({placeholders})",
                sorted(all_cited),
            ).fetchall()
            citation_details = [{"source_id": r["source_id"], "title": r["title"], "url": r["canonical_url"], "tier": r["tier"]} for r in rows]
        except Exception as e:
            logger.warning("Failed to look up citation sources from DB: %s", e)

    db_ids = {cd["source_id"] for cd in citation_details}
    for s in pack.sources:
        if s.source_id in all_cited and s.source_id not in db_ids:
            citation_details.append({"source_id": s.source_id, "title": s.title, "url": s.canonical_url, "tier": s.tier})

    return all_cited, citation_details


# ── Retrieval ──

@observe(name="retrieve-scenario-evidence")
async def retrieve_scenario_evidence(
    search_query: str,
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    use_web: bool,
) -> tuple[list, EvidencePack]:
    """Shared retrieval pipeline: objectives + curated (multi-vector) + web + relationship queries."""
    async def get_objectives():
        return await asyncio.to_thread(retrieve_objectives, CURATED_DB_PATH, search_query, countries, 40)

    # Multi-vector query decomposition
    sub_queries = [search_query]
    if len(actions) >= 2:
        for action in actions[:5]:
            action_text = action.get("action", "")
            if action_text and len(action_text) > 15:
                sub_q = f"{scenario_summary} {action_text}"
                if sub_q != search_query:
                    sub_queries.append(sub_q)

    # Relationship-aware retrieval
    try:
        rel_queries = get_relationship_queries(CURATED_DB_PATH, countries, max_queries=3)
        if rel_queries:
            sub_queries.extend(rel_queries)
            logger.info(f"  ├ Relationship queries: {len(rel_queries)} added")
    except Exception:
        pass

    async def get_curated(q: str, k: int):
        return await asyncio.to_thread(curated_retrieve, CURATED_DB_PATH, q, k, countries)

    main_k = SCENARIO_MAX_CHUNKS
    sub_k = max(6, SCENARIO_MAX_CHUNKS // 2)

    obj_task = asyncio.create_task(get_objectives())
    curated_tasks = [asyncio.create_task(get_curated(sub_queries[0], main_k))]
    for sq in sub_queries[1:]:
        curated_tasks.append(asyncio.create_task(get_curated(sq, sub_k)))

    web_task = None
    if use_web:
        allowlist = load_allowlist_domains()
        web_task = asyncio.create_task(
            asyncio.wait_for(
                multi_query_web_search(scenario_summary, actions, countries, allowlist, get_web_api_key()),
                timeout=SCENARIO_TIMEOUT_S * 0.5,
            )
        )

    try:
        objectives = await obj_task
    except Exception as e:
        logger.warning(f"  ├ Objectives retrieval failed: {e}")
        objectives = []

    curated_results = await asyncio.gather(*curated_tasks, return_exceptions=True)
    curated_pack = EvidencePack(sources=[], chunks=[], diagnostics={})
    for i, result in enumerate(curated_results):
        if isinstance(result, Exception):
            logger.warning(f"  ├ Curated sub-query {i} failed: {result}")
            continue
        curated_pack = merge_packs(curated_pack, result)

    if len(sub_queries) > 1:
        logger.info(f"  ├ Multi-query: {len(sub_queries)} sub-queries → {len(curated_pack.chunks)} merged chunks")

    pack = curated_pack
    if web_task:
        try:
            web_pack = await web_task
            pack = merge_packs(curated_pack, web_pack)
            logger.info(f"  ├ Web: {len(web_pack.chunks)} chunks merged")
        except Exception as e:
            logger.info(f"  ├ Web: failed ({type(e).__name__}: {e})")

    # Objective-aware web search — runs AFTER curated+web merge (needs both objectives and evidence)
    # but with a tighter timeout since it's supplemental
    if use_web and objectives and pack.chunks:
        try:
            obj_dicts = [{"country": o.country, "agency": o.agency, "objective_text": o.objective_text} for o in objectives]
            ev_dicts = [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks]
            obj_web_pack = await asyncio.wait_for(
                objective_aware_web_search(obj_dicts, ev_dicts, load_allowlist_domains(), get_web_api_key(), max_queries=min(MAX_WEB_QUERIES, 2)),
                timeout=SCENARIO_TIMEOUT_S * 0.25,
            )
            if obj_web_pack.chunks:
                pack = merge_packs(pack, obj_web_pack)
                logger.info(f"  ├ Objective-aware web: {len(obj_web_pack.chunks)} extra chunks")
        except Exception as e:
            logger.info(f"  ├ Objective-aware web: skipped ({type(e).__name__}: {e})")

    return objectives, pack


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
) -> dict:
    """Run the full scenario evaluation pipeline: retrieve → rerank → eval → compose → risk.

    This is the shared pipeline used by both /scenario/analyze and /scenario/confirm.
    Returns the complete response dict.
    """
    cost = reset_tracker()
    t_start = time.time()
    parser_reasoning = parser_reasoning or []

    save_checkpoint(run_id, "started", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
    })

    # ── Retrieve ──
    t_ret = time.time()
    search_query = build_search_query(scenario_summary, actions)
    objectives, pack = await retrieve_scenario_evidence(
        search_query, scenario_summary, actions, countries, use_web,
    )

    logger.info(f"  ├ Retrieval: {len(objectives)} objectives, {len(pack.chunks)} evidence chunks  ({time.time()-t_ret:.2f}s)")

    save_checkpoint(run_id, "retrieved", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
        "objectives_count": len(objectives), "evidence_chunks": len(pack.chunks),
    })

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
            "diagnostics": {"total_ms": total_ms, "countries": countries, "evidence_chunks": 0, "objectives_retrieved": 0},
        }

    # ── Rerank + pre-fetch stakeholders in parallel ──
    reranker_reasoning = []
    # Start stakeholder retrieval early (DB-only, fast) to overlap with LLM work
    stakeholders_task = asyncio.create_task(
        asyncio.to_thread(get_allies_opponents, CURATED_DB_PATH, countries)
    )

    if RERANK_ENABLED:
        try:
            country_hint = ", ".join(countries) if countries else None
            pack = await asyncio.wait_for(
                rerank_chunks(OPENAI_API_KEY, search_query, pack, country_hint=country_hint),
                timeout=10.0,
            )
            reranker_reasoning = pack.diagnostics.get("reranker_reasoning", [])
        except Exception as e:
            logger.warning(f"  ├ Reranker failed/timed out: {e} — using original order")

    # ── Evaluate ──
    t_eval = time.time()
    valid_source_ids, combined_evidence, by_country = prepare_objectives_by_country(objectives, pack)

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

    # Evaluate in parallel batches — each with its own timeout
    EVAL_TIMEOUT_S = 45.0  # per-batch timeout; prevents one slow batch from blocking the pipeline

    async def _eval_with_timeout(batch, country_evidence, batch_label: str):
        try:
            return await asyncio.wait_for(
                evaluate_objectives(OPENAI_API_KEY, EVALUATOR_MODEL, scenario_summary, actions, batch, country_evidence[:15], valid_source_ids),
                timeout=EVAL_TIMEOUT_S,
            )
        except Exception as e:
            logger.info(f"  ├ Eval batch [{batch_label}] {type(e).__name__}: {e}")
            # Return INSUFFICIENT_EVIDENCE for all objectives in the timed-out batch
            fallback = [{
                "objective_id": obj["objective_id"], "country": obj["country"],
                "agency": obj["agency"], "objective_text": obj["objective_text"],
                "verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.0,
                "evidence_quote": "", "citations": [],
                "reasoning": f"Evaluation timed out ({type(e).__name__}).",
            } for obj in batch]
            return fallback, []

    eval_tasks = []
    for country, country_objs in by_country.items():
        country_evidence = country_evidence_cache.get(country, rank_evidence_for_country(country, combined_evidence))
        for batch_start in range(0, len(country_objs), EVAL_BATCH_SIZE):
            batch = country_objs[batch_start:batch_start + EVAL_BATCH_SIZE]
            eval_tasks.append(
                _eval_with_timeout(batch, country_evidence, f"{country}/{batch_start}")
            )

    eval_results = await asyncio.gather(*eval_tasks)

    all_assessments = []
    evaluator_reasoning = []
    for res in eval_results:
        if isinstance(res, Exception):
            logger.warning(f"  ├ Eval batch failed: {res}")
            continue
        assessments_batch, reasoning_batch = res
        all_assessments.extend(assessments_batch)
        evaluator_reasoning.extend(reasoning_batch)

    relevant_assessments = [a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"]
    before_thresh = len(relevant_assessments)
    relevant_assessments = [
        a for a in relevant_assessments
        if a.get("confidence", 0) >= MIN_CONFIDENCE or a["verdict"] == "INSUFFICIENT_EVIDENCE"
    ]
    filtered_by_conf = before_thresh - len(relevant_assessments)
    logger.info(f"  ├ Evaluated: {len(all_assessments)} total, {len(relevant_assessments)} relevant, {filtered_by_conf} filtered  ({time.time()-t_eval:.2f}s)")

    save_checkpoint(run_id, "evaluated", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
        "assessments_total": len(all_assessments), "relevant": len(relevant_assessments),
    })

    # ── Adaptive re-search ──
    re_search_performed = False
    insuf_assessments = [a for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE"]
    insuf_ratio = len(insuf_assessments) / max(len(relevant_assessments), 1)

    # Time budget gate: skip re-search if we've already used >60% of total timeout
    elapsed_so_far = time.time() - t_start
    time_budget_ok = elapsed_so_far < (SCENARIO_TIMEOUT_S * 0.6)

    if use_web and time_budget_ok and insuf_ratio > 0.5 and len(insuf_assessments) >= 4:
        logger.info(f"  ├ ⟳ Adaptive re-search triggered: {len(insuf_assessments)}/{len(relevant_assessments)} INSUFFICIENT ({insuf_ratio:.0%})")
        t_research = time.time()

        research_objectives = [
            {"country": a.get("country", ""), "agency": a.get("agency", ""), "objective_text": a.get("objective_text", "")}
            for a in insuf_assessments
        ]

        try:
            research_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    research_objectives,
                    [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks],
                    load_allowlist_domains(), get_web_api_key(),
                    max_queries=min(len(insuf_assessments), 3),
                ),
                timeout=SCENARIO_TIMEOUT_S * 0.3,
            )
            if research_pack.chunks:
                pack = merge_packs(pack, research_pack)
                logger.info(f"  ├ ⟳ Re-search: {len(research_pack.chunks)} new chunks")

                evidence_chunks_dicts = [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks]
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
                        batch = retry_objs[batch_start:batch_start + EVAL_BATCH_SIZE]
                        retry_tasks.append(
                            evaluate_objectives(OPENAI_API_KEY, EVALUATOR_MODEL, scenario_summary, actions, batch, country_evidence, valid_source_ids)
                        )

                retry_results = await asyncio.gather(*retry_tasks, return_exceptions=True)
                retry_map = {}
                for res in retry_results:
                    if isinstance(res, Exception):
                        continue
                    retry_batch, retry_reasoning = res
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
                logger.info(f"  ├ ⟳ Re-search complete: {upgraded} upgraded  ({round((time.time()-t_research)*1000)}ms)")
        except Exception as e:
            logger.info(f"  ├ ⟳ Re-search failed: {type(e).__name__}: {e}")

    # ── Structured analysis (stakeholders already fetching in background) ──
    t_analysis = time.time()
    violations_by_country = defaultdict(list)
    for a in relevant_assessments:
        if a["verdict"] == "CONFLICT":
            violations_by_country[a["country"]].append(a)

    structured_conflicts = detect_cross_country_conflicts(relevant_assessments, actions)
    policy_gaps = detect_policy_gaps(all_assessments, actions)

    try:
        stakeholders = await stakeholders_task
    except Exception:
        stakeholders = {"allies": [], "opponents": []}

    # ── Compose report (with remaining time budget) ──
    t_compose = time.time()
    remaining_budget = max(45.0, SCENARIO_TIMEOUT_S - (t_compose - t_start))
    try:
        report = await asyncio.wait_for(
            compose_report(
                OPENAI_API_KEY, COMPOSER_MODEL, scenario_summary, actions, relevant_assessments,
                stakeholders, sorted(valid_source_ids),
                structured_conflicts=[c.to_dict() for c in structured_conflicts],
                reasoning_effort=COMPOSER_REASONING_EFFORT,
                evidence_chunks=[{"source_id": c.source_id, "text": sanitize_chunk(c.text), "section_path": c.section_path or "", "heading": c.heading or ""} for c in pack.chunks[:15]],
            ),
            timeout=remaining_budget,
        )
    except Exception as e:
        logger.warning(f"  ├ Report composer failed: {type(e).__name__}: {e}", exc_info=True)
        report = {
            "status": "ok",
            "executive_summary": "Report composition failed. Review individual assessments below.",
            "cross_country_impacts": [], "key_findings": [],
        }

    compose_ms = round((time.time() - t_compose) * 1000)

    all_cross_impacts = report.get("cross_country_impacts", []) + [c.to_dict() for c in structured_conflicts]
    risk = compute_risk(relevant_assessments, all_cross_impacts, scenario_text=scenario_text, actions=actions)

    analysis_ms = round((time.time() - t_analysis) * 1000)
    logger.info(f"  ├ Analysis: {len(structured_conflicts)} conflicts, {len(policy_gaps)} gaps, risk={risk.overall.value} ({risk.overall_score:.2f})  ({analysis_ms}ms)")

    all_cited, citation_details = collect_cited_sources(
        relevant_assessments, report, stakeholders, structured_conflicts, pack,
    )

    total_ms = round((time.time() - t_start) * 1000)
    n_viols = sum(len(v) for v in violations_by_country.values())
    logger.info(f"  └ Done  {total_ms}ms  assessments={len(all_assessments)}  violations={n_viols}  risk={risk.overall.value}")

    delete_checkpoint(run_id)
    cleanup_old_checkpoints()

    composer_reasoning = report.pop("_reasoning", [])
    reasoning_trace = build_reasoning_trace(
        parser_reasoning, reranker_reasoning, summarizer_reasoning, evaluator_reasoning, composer_reasoning,
    )

    response = {
        "status": report.get("status", "ok"),
        "scenario_summary": scenario_summary,
        "parsed_actions": actions,
        "assessments": relevant_assessments,
        "violations_by_country": dict(violations_by_country),
        "cross_country_impacts": report.get("cross_country_impacts", []),
        "structured_conflicts": [c.to_dict() for c in structured_conflicts],
        "policy_gaps": [g.to_dict() for g in policy_gaps],
        "risk": risk.to_dict(),
        "bluf": report.get("bluf", ""),
        "executive_summary": report.get("executive_summary", ""),
        "authorities_and_constraints": report.get("authorities_and_constraints", []),
        "recommended_actions": report.get("recommended_actions", []),
        "key_findings": report.get("key_findings", []),
        "decision_matrix": report.get("decision_matrix", []),
        "legal_caveats": report.get("legal_caveats", []),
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
            "objectives_retrieved": len(objectives),
            "evidence_chunks": len(pack.chunks),
            "assessments_total": len(all_assessments),
            "assessments_relevant": len(relevant_assessments),
            "violations_count": n_viols,
            "conflicts_count": len(structured_conflicts),
            "gaps_count": len(policy_gaps),
            "risk_level": risk.overall.value,
            "risk_score": round(risk.overall_score, 3),
            "re_search": re_search_performed,
            "cost": cost.summary(),
        },
    }

    cost_info = cost.summary()
    log_run(
        endpoint=endpoint_name, request_text=scenario_text, response_status=report.get("status", "ok"),
        total_ms=total_ms, llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0), evidence_chunks=len(pack.chunks),
        assessments=len(all_assessments), violations=n_viols,
    )

    if include_evidence:
        # Rebuild from current pack state to ensure consistency after potential re-search
        evidence_chunks_final = [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks]
        final_evidence = boost_evidence_by_source_quality(evidence_chunks_final, pack.sources)
        response["evidence_sources"] = [
            {"source_id": s.source_id, "title": s.title, "url": s.canonical_url, "tier": s.tier}
            for s in pack.sources
        ]
        response["evidence_chunks"] = final_evidence

    # Cache successful response
    if response.get("status") == "ok":
        response_cache.put(scenario_text, countries, use_web, response)

    return response
