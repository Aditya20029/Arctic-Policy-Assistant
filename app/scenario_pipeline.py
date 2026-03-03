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
    SCENARIO_TIMEOUT_S, RERANK_ENABLED, EVAL_TIMEOUT_S, EVAL_CONCURRENCY,
    EVAL_BATCH_SIZE, SCENARIO_MAX_CHUNKS, MAX_OBJ_PER_COUNTRY, MIN_CONFIDENCE, MAX_WEB_QUERIES,
    load_allowlist_domains, VALID_COUNTRIES, normalize_country,
    CLAIM_AUDIT_ENABLED, CLAIM_AUDIT_TIMEOUT_S,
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
from app.evidence_gap import (
    EvidenceGap, dedup_gaps,
    GAP_SOURCE_BLUF_REWRITE,
    GAP_TYPE_BLUF_UNSUPPORTED,
)
from app.llm.evidence_summarizer import summarize_evidence_for_country
from app.llm.claim_audit import audit_claims, rewrite_bluf_supported_only, correct_unsupported_findings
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


def _build_fallback_report(scenario_summary, assessments, structured_conflicts, stakeholders, actions):
    """Build a deterministic report when the LLM composer fails."""
    from collections import Counter

    by_country = {}
    for a in assessments:
        by_country.setdefault(a["country"], []).append(a)

    verdict_counts = Counter(a["verdict"] for a in assessments)
    n_satisfied = verdict_counts.get("SATISFIED", 0)
    n_conflict = verdict_counts.get("CONFLICT", 0)
    n_insuff = verdict_counts.get("INSUFFICIENT_EVIDENCE", 0)
    n_total = len(assessments)
    countries_list = sorted(by_country.keys())

    # Build executive summary
    exec_parts = [f"SITUATION: {scenario_summary}"]
    exec_parts.append(
        f"ASSESSMENT: Across {n_total} objectives evaluated for {len(countries_list)} countries "
        f"({', '.join(countries_list)}), {n_satisfied} were satisfied, {n_conflict} showed conflicts, "
        f"and {n_insuff} had insufficient evidence."
    )
    if n_conflict > 0:
        conflict_countries = set()
        for a in assessments:
            if a["verdict"] == "CONFLICT":
                conflict_countries.add(a["country"])
        exec_parts.append(
            f"RISK: Conflicts were identified involving {', '.join(sorted(conflict_countries))}. "
            "Review the detailed assessments below for specific legal authorities and operational constraints."
        )
    executive_summary = "\n\n".join(exec_parts)

    # Build BLUF
    if n_conflict > 0:
        bluf = (
            f"This scenario raises legal concerns across {len(countries_list)} Arctic nations. "
            f"Of {n_total} objectives assessed, {n_conflict} show potential conflicts requiring attention. "
            "Commanders should review the country-specific assessments for applicable legal authorities and constraints."
        )
    else:
        bluf = (
            f"This scenario appears largely compliant across {len(countries_list)} Arctic nations. "
            f"Of {n_total} objectives assessed, {n_satisfied} were satisfied. "
            "Continue monitoring for changes in the operational environment."
        )

    # Build key findings from top conflict assessments
    key_findings = []
    for a in assessments:
        if a["verdict"] == "CONFLICT" and a.get("reasoning"):
            finding = f"[FACT] {a['country']} — {a['agency']}: {a['reasoning'][:200]}"
            key_findings.append(finding)
            if len(key_findings) >= 6:
                break
    if not key_findings:
        key_findings.append("[FACT] No significant legal conflicts were identified in this scenario.")

    # Build cross-country impacts from structured conflicts
    cross_country_impacts = []
    for cf in structured_conflicts:
        cross_country_impacts.append({
            "description": cf.description if hasattr(cf, 'description') else cf.get("description", ""),
            "countries_affected": [
                cf.country_a if hasattr(cf, 'country_a') else cf.get("country_a", ""),
                cf.country_b if hasattr(cf, 'country_b') else cf.get("country_b", ""),
            ],
            "citations": (cf.citations if hasattr(cf, 'citations') else cf.get("citations", []))[:3],
        })

    # Build basic decision matrix
    decision_matrix = []
    for a in assessments:
        if a["verdict"] == "CONFLICT" and a.get("reasoning"):
            decision_matrix.append({
                "condition": f"{a['country']} — {a['agency']}",
                "legal_regime": a.get("objective_text", "")[:120],
                "action_required": "Review and ensure compliance with stated objective",
                "risk_if_violated": a.get("reasoning", "")[:150],
            })
            if len(decision_matrix) >= 6:
                break

    return {
        "status": "ok",
        "bluf": bluf,
        "executive_summary": executive_summary,
        "authorities_and_constraints": [],
        "recommended_actions": [],
        "cross_country_impacts": cross_country_impacts,
        "key_findings": key_findings,
        "decision_matrix": decision_matrix,
        "legal_caveats": [
            "This report was generated deterministically due to a report composition failure. "
            "It may lack detailed legal analysis. Re-run the scenario for a full AI-composed report."
        ],
    }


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


def compute_re_search_score(
    relevant_assessments: list[dict],
    pack,
    query_constraints: dict,
) -> tuple[float, dict]:
    """Compute a severity-weighted re-search score using 4 metadata-based signals.

    Returns (score, signals_dict). Trigger re-search when score > 0.35 AND len(insuf) >= 2.

    Signals:
        insufficient_weighted (0.40): Fraction of INSUFFICIENT verdicts
        authority_gap (0.25): Fraction of top chunks from low-authority (tier > 2) sources
        instrument_mismatch (0.20): 1 - (chunks matching detected instrument / total)
        source_diversity (0.15): 1 - (unique_sources / total_chunks)
    """
    if not relevant_assessments:
        return 0.0, {"insufficient_weighted": 0.0, "authority_gap": 0.0,
                      "instrument_mismatch": 0.0, "source_diversity": 0.0}

    # Signal 1: insufficient_weighted
    insuf_count = sum(1 for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE")
    insufficient_weighted = insuf_count / max(len(relevant_assessments), 1)

    # Batch-lookup metadata for source_ids in the pack
    source_ids_in_pack = list({c.source_id for c in pack.chunks})
    authority_tiers = {}
    source_instruments = {}

    if source_ids_in_pack:
        try:
            import os, sqlite3
            from app.db_pool import get_connection
            if os.path.exists(CURATED_DB_PATH):
                con = get_connection(CURATED_DB_PATH)
                placeholders = ','.join('?' for _ in source_ids_in_pack)
                rows = con.execute(
                    f"SELECT source_id, authority_tier, instrument FROM sources WHERE source_id IN ({placeholders})",
                    source_ids_in_pack,
                ).fetchall()
                for r in rows:
                    authority_tiers[r["source_id"]] = r["authority_tier"] or 3
                    source_instruments[r["source_id"]] = r["instrument"]
        except Exception:
            pass

    # Signal 2: authority_gap — fraction of chunks from tier > 2 sources
    instrument_detected = query_constraints.get("instrument")
    query_type = query_constraints.get("query_type")
    if instrument_detected or query_type == "legal_provision":
        tier_values = [authority_tiers.get(c.source_id, 3) for c in pack.chunks[:20]]
        if tier_values:
            authority_gap = sum(1 for t in tier_values if t > 2) / len(tier_values)
        else:
            authority_gap = 0.0
    else:
        authority_gap = 0.0

    # Signal 3: instrument_mismatch — fraction of chunks NOT matching detected instrument
    if instrument_detected:
        matching = sum(1 for c in pack.chunks[:20] if source_instruments.get(c.source_id) == instrument_detected)
        total = min(len(pack.chunks), 20)
        instrument_mismatch = 1 - (matching / max(total, 1)) if total > 0 else 0.0
    else:
        instrument_mismatch = 0.0

    # Signal 4: source_diversity — low diversity = concentrated from few sources
    total_chunks = min(len(pack.chunks), 20)
    unique_sources = len({c.source_id for c in pack.chunks[:20]})
    source_diversity = 1 - (unique_sources / max(total_chunks, 1)) if total_chunks > 0 else 0.0

    # Weighted score
    score = (
        0.40 * insufficient_weighted +
        0.25 * authority_gap +
        0.20 * instrument_mismatch +
        0.15 * source_diversity
    )

    signals = {
        "insufficient_weighted": round(insufficient_weighted, 3),
        "authority_gap": round(authority_gap, 3),
        "instrument_mismatch": round(instrument_mismatch, 3),
        "source_diversity": round(source_diversity, 3),
    }

    return round(score, 3), signals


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
            if not country_hint:
                _qu_actors = pack.diagnostics.get("query_constraints", {}).get("actors", [])
                if _qu_actors:
                    country_hint = ", ".join(_qu_actors[:4])
            _query_type = pack.diagnostics.get("query_type")
            _instrument_hint = pack.diagnostics.get("instrument_detected")
            pack = await asyncio.wait_for(
                rerank_chunks(OPENAI_API_KEY, search_query, pack, country_hint=country_hint,
                              query_type=_query_type, instrument_hint=_instrument_hint),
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

    # Evaluate in batches — semaphore limits concurrency to avoid API rate-limit cascades
    logger.info(f"  ├ Eval config: batch_size={EVAL_BATCH_SIZE}, concurrency={EVAL_CONCURRENCY}, timeout={EVAL_TIMEOUT_S}s, countries={len(by_country)}")
    eval_semaphore = asyncio.Semaphore(EVAL_CONCURRENCY)

    async def _eval_with_timeout(batch, country_evidence, batch_label: str):
        async with eval_semaphore:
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

    # Time budget gate: skip re-search if we've already used >60% of total timeout
    elapsed_so_far = time.time() - t_start
    time_budget_ok = elapsed_so_far < (SCENARIO_TIMEOUT_S * 0.6)

    # Compute severity-weighted re-search score using metadata signals
    query_constraints = pack.diagnostics.get("query_constraints", {})
    re_search_score, re_search_signals = compute_re_search_score(
        relevant_assessments, pack, query_constraints,
    )

    if use_web and time_budget_ok and re_search_score > 0.35 and len(insuf_assessments) >= 2:
        logger.info(f"  ├ ⟳ Adaptive re-search triggered: score={re_search_score:.2f}, {len(insuf_assessments)}/{len(relevant_assessments)} INSUFFICIENT, signals={re_search_signals}")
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
    elapsed_so_far = t_compose - t_start
    remaining_budget = max(90.0, SCENARIO_TIMEOUT_S - elapsed_so_far)
    logger.info(f"  ├ Composing report (budget={remaining_budget:.0f}s, elapsed={elapsed_so_far:.0f}s, assessments={len(relevant_assessments)}, chunks={min(len(pack.chunks), 15)})")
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
    except asyncio.TimeoutError:
        logger.warning(f"  ├ Report composer TIMED OUT after {remaining_budget:.0f}s (pipeline elapsed={time.time()-t_start:.0f}s)")
        report = _build_fallback_report(
            scenario_summary, relevant_assessments, structured_conflicts, stakeholders, actions,
        )
    except Exception as e:
        logger.warning(f"  ├ Report composer failed: {type(e).__name__}: {e}", exc_info=True)
        # Build a deterministic fallback report from the assessment data
        report = _build_fallback_report(
            scenario_summary, relevant_assessments, structured_conflicts, stakeholders, actions,
        )

    compose_ms = round((time.time() - t_compose) * 1000)

    # Capture [LAW] findings count before enforcement gates
    _law_findings_before = sum(
        1 for f in (report.get("key_findings") or [])
        if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )

    # ── Deterministic [LAW] tag compliance check ──
    from app.llm.report_composer import (
        check_law_tag_compliance, verify_snippet_provenance,
        verify_law_authority_tier, compute_evidence_quality,
        apply_no_primary_authority_policy,
    )
    law_check = check_law_tag_compliance(report)
    if law_check["downgrades_applied"] > 0:
        logger.info(f"  ├ [LAW] compliance: {law_check['downgrades_applied']} finding(s) downgraded to [INFERENCE]")

    # ── D3: Snippet provenance verification ──
    snippet_check = verify_snippet_provenance(report, pack.chunks)
    if snippet_check["provenance_downgrades"] > 0:
        logger.info(f"  ├ Snippet provenance: {snippet_check['provenance_downgrades']} finding(s) downgraded — snippet not in cited chunk")

    # ── D1: Authority tier validation for remaining [LAW] findings ──
    # Build authority_tiers map (batch DB lookup)
    _d1_authority_tiers: dict[str, int] = {}
    _d1_source_ids = list({c.source_id for c in pack.chunks})
    if _d1_source_ids:
        try:
            import os as _d1_os
            from app.db_pool import get_connection as _d1_get_con
            if _d1_os.path.exists(CURATED_DB_PATH):
                _d1_con = _d1_get_con(CURATED_DB_PATH)
                _d1_ph = ','.join('?' for _ in _d1_source_ids)
                _d1_rows = _d1_con.execute(
                    f"SELECT source_id, authority_tier FROM sources WHERE source_id IN ({_d1_ph})",
                    _d1_source_ids,
                ).fetchall()
                for _d1_r in _d1_rows:
                    _d1_authority_tiers[_d1_r["source_id"]] = _d1_r["authority_tier"] or 3
        except Exception:
            pass

    tier_check = verify_law_authority_tier(report, _d1_authority_tiers)
    if tier_check["tier_downgrades"] > 0:
        logger.info(f"  ├ Authority tier: {tier_check['tier_downgrades']} finding(s) downgraded — no primary authority cited")

    # ── D2: Evidence quality summary ──
    evidence_quality = compute_evidence_quality(pack.chunks, _d1_authority_tiers)

    # ── E2: No-primary-authority hard policy for legal_provision queries ──
    _e2_query_type = pack.diagnostics.get("query_type")
    no_primary_policy = apply_no_primary_authority_policy(report, evidence_quality, _e2_query_type)
    if no_primary_policy["no_primary_authority_policy_applied"]:
        logger.info(
            f"  ├ No-primary-authority policy: {no_primary_policy['no_primary_authority_law_downgrades']} "
            f"[LAW] finding(s) disallowed — no tier≤2 sources for legal_provision query"
        )

    # ── Claim↔citation audit (gated by feature flag + time budget) ──
    bluf_structured_gaps: list[EvidenceGap] = []
    claim_audit_result = None
    elapsed_for_audit = time.time() - t_start
    if CLAIM_AUDIT_ENABLED and elapsed_for_audit < (SCENARIO_TIMEOUT_S * 0.8):
        try:
            claim_audit_result = await asyncio.wait_for(
                audit_claims(OPENAI_API_KEY, report, pack),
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
                        bluf_structured_gaps.append(EvidenceGap(
                            gap_statement=f"BLUF claim unsupported: {g[:120]}",
                            significance="A claim in the executive summary (BLUF) could not be verified against cited evidence and was removed during corrective rewrite.",
                            resolution_hint=f"Retrieve authoritative sources that directly support this BLUF claim: {g[:80]}",
                            source=GAP_SOURCE_BLUF_REWRITE,
                            gap_type=GAP_TYPE_BLUF_UNSUPPORTED,
                        ))
                    logger.info(f"  ├ Claim audit: corrected BLUF, {len(gaps)} evidence gaps added")
                except Exception as rewrite_err:
                    # Fallback to [CAUTION] if rewrite fails
                    bluf = report.get("bluf", "")
                    if bluf and not bluf.startswith("[CAUTION]"):
                        report["bluf"] = f"[CAUTION] {bluf}"
                    logger.info(f"  ├ Claim audit: rewrite failed ({type(rewrite_err).__name__}), fell back to CAUTION")
            elif claim_audit_result:
                logger.info(f"  ├ Claim audit: {claim_audit_result.get('audit_summary', 'ok')}")
        except Exception as e:
            logger.info(f"  ├ Claim audit: skipped ({type(e).__name__}: {e})")

    # ── Corrective key_findings re-tagging (deterministic, no LLM) ──
    findings_correction = {"findings_corrected": 0, "findings_moved_to_gaps": []}
    if claim_audit_result:
        try:
            findings_correction = correct_unsupported_findings(report, claim_audit_result)
            if findings_correction["findings_corrected"] > 0:
                logger.info(f"  ├ Key findings: {findings_correction['findings_corrected']} unsupported finding(s) re-tagged to [GAP]")
        except Exception as e:
            logger.info(f"  ├ Key findings correction: skipped ({type(e).__name__}: {e})")

    # ── F: Assemble structured evidence gaps from all enforcement gates ──
    all_structured_gaps: list[EvidenceGap] = []
    all_structured_gaps.extend(law_check.get("structured_gaps", []))
    all_structured_gaps.extend(snippet_check.get("structured_gaps", []))
    all_structured_gaps.extend(tier_check.get("structured_gaps", []))
    all_structured_gaps.extend(no_primary_policy.get("structured_gaps", []))
    all_structured_gaps.extend(findings_correction.get("structured_gaps", []))
    all_structured_gaps.extend(bluf_structured_gaps)
    all_structured_gaps = dedup_gaps(all_structured_gaps)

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
    if claim_audit_result:
        reasoning_trace.append({
            "stage": "Claim Audit",
            "model": "gpt-5-nano",
            "thoughts": [claim_audit_result.get("audit_summary", "")],
        })

    # ── E1: Legal Defensibility Scorecard (deterministic assembly) ──
    _law_findings_after = sum(
        1 for f in (report.get("key_findings") or [])
        if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )
    _evidence_gap_count = len([
        c for c in (report.get("legal_caveats") or [])
        if isinstance(c, str) and c.startswith("[EVIDENCE GAP]")
    ])
    _bluf_corrected = "bluf_original" in report
    _unsupported_bluf = claim_audit_result.get("any_unsupported_bluf", False) if claim_audit_result else False

    defensibility_scorecard = {
        "primary_authority_present": evidence_quality.get("primary_authority_present", False),
        "authority_mix": evidence_quality.get("authority_mix", {}),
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
    }

    # Compact one-line summary for Langfuse trace scanning
    _sc = defensibility_scorecard
    _scorecard_summary = (
        f"LAW {_sc['law_findings_after']}/{_sc['law_findings_before']} survived"
        f" | Primary authority: {'yes' if _sc['primary_authority_present'] else 'NO'}"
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
        "evidence_gaps": [g.to_dict() for g in all_structured_gaps],
        "defensibility_scorecard": defensibility_scorecard,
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
            "re_search_score": re_search_score,
            "re_search_signals": re_search_signals,
            "claim_audit": claim_audit_result.get("audit_summary") if claim_audit_result else None,
            "claim_audit_unsupported_bluf": claim_audit_result.get("any_unsupported_bluf") if claim_audit_result else None,
            "claim_audit_corrected": "bluf_original" in report,
            "evidence_gaps_added": len([c for c in (report.get("legal_caveats") or []) if c.startswith("[EVIDENCE GAP]")]),
            "law_tag_violations": law_check.get("violations", []),
            "law_tag_downgrades": law_check.get("downgrades_applied", 0),
            "snippet_provenance_checks": snippet_check.get("provenance_checks", 0),
            "snippet_provenance_failures": snippet_check.get("provenance_failures", []),
            "snippet_provenance_downgrades": snippet_check.get("provenance_downgrades", 0),
            "law_tier_checks": tier_check.get("tier_checks", 0),
            "law_tier_downgrades": tier_check.get("tier_downgrades", 0),
            "evidence_quality": evidence_quality,
            "findings_corrected": findings_correction.get("findings_corrected", 0),
            "no_primary_authority_policy_applied": no_primary_policy.get("no_primary_authority_policy_applied", False),
            "no_primary_authority_law_downgrades": no_primary_policy.get("no_primary_authority_law_downgrades", 0),
            "defensibility_scorecard_summary": _scorecard_summary,
            "evidence_gaps_total": _evidence_gaps_total,
            "evidence_gaps_by_source": _evidence_gaps_by_source,
            "evidence_gaps_by_type": _evidence_gaps_by_type,
            "evidence_gaps_summary": _evidence_gaps_summary,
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
