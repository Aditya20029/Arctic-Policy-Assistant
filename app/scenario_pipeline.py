"""
Shared scenario evaluation pipeline.

Extracts the common retrieve → rerank → summarize → evaluate → re-search →
stakeholders → compose → risk → citations pipeline used by both
/scenario/analyze and /scenario/confirm endpoints.
"""

import asyncio
import logging
import os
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
    RERANK_ENABLED,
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
    CLAIM_AUDIT_ENABLED,
    CLAIM_AUDIT_TIMEOUT_S,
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
    audit_claims,
    rewrite_bluf_supported_only,
    correct_unsupported_findings,
    ground_claims,
    grounding_to_dict,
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


# ── Helpers ──


def rank_evidence_for_country(country: str, all_evidence: list[dict], max_chunks: int = 30) -> list[dict]:
    """Reorder evidence to prioritize chunks relevant to this country.

    Phase 2.1 upgrade: 3-tier ranking:
      1. Country-AUTHORED sources (publisher_country matches) — strongest evidence
      2. Country-MENTIONED in subject_countries field — good relevance
      3. Country name appears in text — basic relevance
      4. Other — background context

    Within each tier, original ordering (reranking score) is preserved.
    """
    from app.config import COUNTRY_NORMALIZATION

    country_lower = country.lower()
    aliases = {country_lower}
    for alias, canonical in COUNTRY_NORMALIZATION.items():
        if canonical.lower() == country_lower or canonical == country:
            aliases.add(alias)

    authored = []  # Tier 1: published BY this country
    subject_of = []  # Tier 2: explicitly about this country (subject_countries)
    mentioned = []  # Tier 3: country name appears in text
    other = []  # Tier 4: everything else

    for chunk in all_evidence:
        # Check publisher_country (Phase 1.1 field)
        pub_country = (chunk.get("publisher_country") or "").strip().lower()
        if pub_country and pub_country in aliases:
            authored.append(chunk)
            continue

        # Check subject_countries (Phase 1.1 field)
        subj = chunk.get("subject_countries") or ""
        subjects = {sc.strip().lower() for sc in subj.split(",") if sc.strip()}
        if subjects & aliases:
            subject_of.append(chunk)
            continue

        # Check text mention
        text_lower = chunk.get("text", "").lower()
        if any(a in text_lower for a in aliases):
            mentioned.append(chunk)
        else:
            other.append(chunk)

    return (authored + subject_of + mentioned + other)[:max_chunks]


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
    """Prepare objectives grouped by country with evidence.

    Applies agency-diverse selection: guarantees at least one objective per
    unique agency before filling remaining slots by retrieval rank.  This
    prevents high-volume agencies from crowding out smaller but relevant ones
    (e.g. Finland/MFA drowning out Governor of Svalbard).
    """
    valid_source_ids = {s.source_id for s in pack.sources} | {obj.source_id for obj in objectives}
    perspective_map = {s.source_id: s.source_perspective for s in pack.sources}
    evidence_chunks_dicts = [
        {
            "source_id": c.source_id,
            "text": sanitize_chunk(c.text),
            "section_path": c.section_path or "",
            "heading": c.heading or "",
            "source_perspective": perspective_map.get(c.source_id, "unknown"),
        }
        for c in pack.chunks
    ]
    combined_evidence = boost_evidence_by_source_quality(evidence_chunks_dicts, pack.sources)

    by_country: dict[str, list[dict]] = defaultdict(list)
    for obj in objectives:
        by_country[obj.country].append(
            {
                "objective_id": obj.objective_id,
                "country": obj.country,
                "agency": obj.agency,
                "objective_text": obj.objective_text,
                "source_id": obj.source_id,
            }
        )

    # Agency-diverse capping: guarantee ≥1 objective per unique agency,
    # then fill remaining slots by retrieval rank (preserves quality).
    for c in list(by_country):
        objs = by_country[c]
        if len(objs) <= MAX_OBJ_PER_COUNTRY:
            continue  # Already within budget

        seen_agencies: set[str] = set()
        selected: list[dict] = []

        # Pass 1: pick the highest-ranked objective for each unique agency
        for obj in objs:
            agency = obj["agency"]
            if agency not in seen_agencies:
                seen_agencies.add(agency)
                selected.append(obj)
                if len(selected) >= MAX_OBJ_PER_COUNTRY:
                    break

        # Pass 2: fill remaining slots by retrieval rank (skip already-selected)
        if len(selected) < MAX_OBJ_PER_COUNTRY:
            selected_ids = {o["objective_id"] for o in selected}
            for obj in objs:
                if obj["objective_id"] not in selected_ids:
                    selected.append(obj)
                    if len(selected) >= MAX_OBJ_PER_COUNTRY:
                        break

        by_country[c] = selected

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
        cross_country_impacts.append(
            {
                "description": cf.description if hasattr(cf, "description") else cf.get("description", ""),
                "countries_affected": [
                    cf.country_a if hasattr(cf, "country_a") else cf.get("country_a", ""),
                    cf.country_b if hasattr(cf, "country_b") else cf.get("country_b", ""),
                ],
                "citations": (cf.citations if hasattr(cf, "citations") else cf.get("citations", []))[:3],
            }
        )

    # Build basic decision matrix
    decision_matrix = []
    for a in assessments:
        if a["verdict"] == "CONFLICT" and a.get("reasoning"):
            decision_matrix.append(
                {
                    "condition": f"{a['country']} — {a['agency']}",
                    "legal_regime": a.get("objective_text", "")[:120],
                    "action_required": "Review and ensure compliance with stated objective",
                    "risk_if_violated": a.get("reasoning", "")[:150],
                }
            )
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


def _sync_fetch_source_rows(source_ids: list[str], columns: str = "*") -> list[dict]:
    """Fetch source metadata from curated.db. MUST be called via asyncio.to_thread()."""
    if not source_ids or not os.path.exists(CURATED_DB_PATH):
        return []
    try:
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        placeholders = ",".join("?" for _ in source_ids)
        rows = con.execute(
            f"SELECT {columns} FROM sources WHERE source_id IN ({placeholders})",
            source_ids,
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.warning("_sync_fetch_source_rows failed (non-fatal): %s", e)
        return []


def collect_cited_sources(
    relevant_assessments,
    report,
    stakeholders,
    structured_conflicts,
    pack,
    *,
    _prefetched_rows: list[dict] | None = None,
):
    """Collect all cited source_ids and render citation details.

    If _prefetched_rows is provided, uses those instead of hitting the DB.
    """
    all_cited = set()
    for a in relevant_assessments:
        all_cited.update(a.get("citations", []))
    for impact in report.get("cross_country_impacts", []):
        all_cited.update(impact.get("citations", []))
    for entry in stakeholders.get("allies", []) + stakeholders.get("opponents", []):
        all_cited.update(entry.get("citations", []))
    for cf in structured_conflicts:
        all_cited.update(cf.citations)

    # Render from prefetched rows or empty
    citation_details = []
    if _prefetched_rows is not None:
        cited_set = all_cited
        citation_details = [
            {
                "source_id": r["source_id"],
                "title": r.get("title", ""),
                "url": r.get("canonical_url", ""),
                "tier": r.get("tier", ""),
                "source_perspective": r.get("source_perspective") or "unknown",
            }
            for r in _prefetched_rows
            if r["source_id"] in cited_set
        ]

    db_ids = {cd["source_id"] for cd in citation_details}
    for s in pack.sources:
        if s.source_id in all_cited and s.source_id not in db_ids:
            citation_details.append(
                {
                    "source_id": s.source_id,
                    "title": s.title,
                    "url": s.canonical_url,
                    "tier": s.tier,
                    "source_perspective": s.source_perspective,
                }
            )

    return all_cited, citation_details


def compute_re_search_score(
    relevant_assessments: list[dict],
    pack,
    query_constraints: dict,
    *,
    _prefetched_rows: list[dict] | None = None,
) -> tuple[float, dict]:
    """Compute a severity-weighted re-search score using 4 metadata-based signals.

    Returns (score, signals_dict). Trigger re-search when score > 0.35 AND len(insuf) >= 2.

    If _prefetched_rows is provided, uses those instead of hitting the DB.

    Signals:
        insufficient_weighted (0.40): Fraction of INSUFFICIENT verdicts
        authority_gap (0.25): Fraction of top chunks from low-authority (tier > 2) sources
        instrument_mismatch (0.20): 1 - (chunks matching detected instrument / total)
        source_diversity (0.15): 1 - (unique_sources / total_chunks)
    """
    if not relevant_assessments:
        return 0.0, {
            "insufficient_weighted": 0.0,
            "authority_gap": 0.0,
            "instrument_mismatch": 0.0,
            "source_diversity": 0.0,
        }

    # Signal 1: insufficient_weighted
    insuf_count = sum(1 for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE")
    insufficient_weighted = insuf_count / max(len(relevant_assessments), 1)

    # Build metadata maps from pre-fetched rows
    authority_tiers = {}
    source_instruments = {}
    source_perspectives = {}
    source_countries = {}

    for r in _prefetched_rows or []:
        sid = r.get("source_id", "")
        authority_tiers[sid] = r.get("authority_tier") or 3
        source_instruments[sid] = r.get("instrument")
        source_perspectives[sid] = r.get("source_perspective") or "unknown"
        source_countries[sid] = r.get("country") or ""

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
    score = 0.40 * insufficient_weighted + 0.25 * authority_gap + 0.20 * instrument_mismatch + 0.15 * source_diversity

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
    except Exception as e:
        logger.debug("Relationship query expansion failed (non-fatal): %s", e)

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
                multi_query_web_search(
                    scenario_summary, actions, countries, allowlist, get_web_api_key(), country_filter=countries
                ),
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
            obj_dicts = [
                {"country": o.country, "agency": o.agency, "objective_text": o.objective_text} for o in objectives
            ]
            _ev_persp_map = {s.source_id: s.source_perspective for s in pack.sources}
            ev_dicts = [
                {
                    "source_id": c.source_id,
                    "text": sanitize_chunk(c.text),
                    "source_perspective": _ev_persp_map.get(c.source_id, "unknown"),
                }
                for c in pack.chunks
            ]
            obj_web_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    obj_dicts,
                    ev_dicts,
                    load_allowlist_domains(),
                    get_web_api_key(),
                    max_queries=min(MAX_WEB_QUERIES, 2),
                ),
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

    if RERANK_ENABLED:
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
            # Phase 4: Authority context hint for reranker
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
    relevant_assessments = [
        a
        for a in relevant_assessments
        if a.get("confidence", 0) >= MIN_CONFIDENCE or a["verdict"] == "INSUFFICIENT_EVIDENCE"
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

    if use_web and time_budget_ok and re_search_score > 0.35 and len(insuf_assessments) >= 2:
        logger.info(
            f"  ├ ⟳ Adaptive re-search triggered: score={re_search_score:.2f}, {len(insuf_assessments)}/{len(relevant_assessments)} INSUFFICIENT, signals={re_search_signals}"
        )
        t_research = time.time()

        research_objectives = [
            {
                "country": a.get("country", ""),
                "agency": a.get("agency", ""),
                "objective_text": a.get("objective_text", ""),
            }
            for a in insuf_assessments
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
                timeout=SCENARIO_TIMEOUT_S * 0.3,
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
    # so the composer can hedge appropriately
    _pre_authority_tiers: dict[str, int] = {}
    for _sid, _meta in _source_meta_by_id.items():
        _pre_authority_tiers[_sid] = _meta.get("authority_tier") or 3

    from app.llm.report_composer import compute_evidence_quality

    pre_evidence_quality = compute_evidence_quality(pack.chunks, _pre_authority_tiers)

    # Build evidence chunks with Phase 1.1 metadata + balanced country budget
    _source_meta = {s.source_id: s for s in pack.sources}
    _all_evidence_dicts = []
    for c in pack.chunks:
        _src = _source_meta.get(c.source_id)
        _chunk_dict = {
            "source_id": c.source_id,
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

    try:
        report = await asyncio.wait_for(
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
            ),
            timeout=remaining_budget,
        )
    except asyncio.TimeoutError:
        logger.warning(
            f"  ├ Report composer TIMED OUT after {remaining_budget:.0f}s (pipeline elapsed={time.time()-t_start:.0f}s)"
        )
        report = _build_fallback_report(
            scenario_summary,
            relevant_assessments,
            structured_conflicts,
            stakeholders,
            actions,
        )
    except Exception as e:
        logger.warning(f"  ├ Report composer failed: {type(e).__name__}: {e}", exc_info=True)
        # Build a deterministic fallback report from the assessment data
        report = _build_fallback_report(
            scenario_summary,
            relevant_assessments,
            structured_conflicts,
            stakeholders,
            actions,
        )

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

    tier_check = verify_law_authority_tier(report, _d1_authority_tiers)
    if tier_check["tier_downgrades"] > 0:
        logger.info(
            f"  ├ Authority tier: {tier_check['tier_downgrades']} finding(s) downgraded — no primary authority cited"
        )

    # ── D2: Evidence quality summary ──
    evidence_quality = compute_evidence_quality(pack.chunks, _d1_authority_tiers)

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
    from app.analysis.abstention import compute_confidence_decomposition, evaluate_abstention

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

    # ── E2: No-primary-authority hard policy for legal_provision queries ──
    _e2_query_type = pack.diagnostics.get("query_type")
    no_primary_policy = apply_no_primary_authority_policy(report, evidence_quality, _e2_query_type)
    if no_primary_policy["no_primary_authority_policy_applied"]:
        logger.info(
            f"  ├ No-primary-authority policy: {no_primary_policy['no_primary_authority_law_downgrades']} "
            f"[LAW] finding(s) disallowed — no tier≤2 sources for legal_provision query"
        )

    # ── Claim↔citation audit + claim-to-span grounding (gated by feature flag + time budget) ──
    bluf_structured_gaps: list[EvidenceGap] = []
    claim_audit_result = None
    claim_groundings: list = []
    elapsed_for_audit = time.time() - t_start
    # Capture original BLUF sentence count BEFORE any rewrite so that
    # correct_unsupported_findings() maps claim indices correctly.
    import re as _re_mod

    _bluf_split = _re_mod.compile(r"(?<=[.!?])\s+")
    _original_bluf = (report.get("bluf", "") or "").strip()
    _original_bluf_sentence_count = len(_bluf_split.split(_original_bluf)) if _original_bluf else 0

    if CLAIM_AUDIT_ENABLED and elapsed_for_audit < (SCENARIO_TIMEOUT_S * 0.8):
        # Launch claim audit and claim grounding in parallel
        from app.config import VERIFY_MODEL as _claim_audit_model

        _audit_task = asyncio.create_task(
            asyncio.wait_for(
                audit_claims(OPENAI_API_KEY, report, pack, model=_claim_audit_model),
                timeout=CLAIM_AUDIT_TIMEOUT_S,
            )
        )
        _grounding_task = asyncio.create_task(
            asyncio.wait_for(
                ground_claims(OPENAI_API_KEY, report, pack, model=_claim_audit_model),
                timeout=CLAIM_AUDIT_TIMEOUT_S,
            )
        )

        # Await audit result
        try:
            claim_audit_result = await _audit_task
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

        # Await grounding result (independent of audit)
        try:
            claim_groundings = await _grounding_task
            _grounded_count = sum(1 for g in claim_groundings if g.support_type in ("SUPPORTS", "PARTIALLY_SUPPORTS"))
            _skipped_count = sum(1 for g in claim_groundings if g.support_type == "SKIPPED")
            logger.info(
                f"  ├ Claim grounding: {len(claim_groundings)} claims, {_grounded_count} grounded, {_skipped_count} skipped"
            )
        except Exception as e:
            logger.info(f"  ├ Claim grounding: timed out ({type(e).__name__}), marking all claims SKIPPED")
            # Extract claims to produce SKIPPED entries instead of empty list
            from app.llm.claim_audit import _extract_claims, _claim_section, _claim_section_index

            _timeout_claims = _extract_claims(report)
            claim_groundings = [
                ClaimGrounding(
                    claim_id=f"claim_{i}",
                    claim_text=c,
                    source_id="",
                    chunk_id="",
                    support_type="SKIPPED",
                    confidence=0.0,
                    report_section=_claim_section(i, report),
                    report_index=_claim_section_index(i, report),
                )
                for i, c in enumerate(_timeout_claims)
            ]

    # ── Corrective key_findings re-tagging (deterministic, no LLM) ──
    findings_correction = {"findings_corrected": 0, "findings_moved_to_gaps": []}
    if claim_audit_result:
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

    # ── Stage 4: Analyze (risk scoring) ──
    _report("analyze", f"{len(structured_conflicts)} conflicts, risk scoring")
    all_cross_impacts = report.get("cross_country_impacts", []) + [c.to_dict() for c in structured_conflicts]
    risk = compute_risk(relevant_assessments, all_cross_impacts, scenario_text=scenario_text, actions=actions)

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
        if _pa.get("verdict") not in ("SATISFIED", "CONFLICT"):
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
            if a.get("verdict") in ("SATISFIED", "CONFLICT")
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
            {"source_id": s.source_id, "title": s.title, "publish_date": s.publish_date, "fetched_at": s.fetched_at}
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
            "timeline": temporal_context.timeline[:15],
            "temporal_range": temporal_context.temporal_range,
        }
    except Exception as e:
        logger.warning(f"  ├ Temporal analysis failed (non-fatal): {e}")
        temporal_data = {}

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
                "country": _s.source_country or "",
                "perspective": _s.source_perspective,
                "last_checked": _s.fetched_at,
            }
            for _s in pack.sources[:30]  # cap to avoid huge payloads
        ],
    }

    # ── Run Manifest / Receipt (reproducibility + auditability) ──
    import subprocess as _sp

    _git_sha = "unknown"
    try:
        _git_sha = (
            _sp.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                stderr=_sp.DEVNULL,
                timeout=2,
            )
            .decode()
            .strip()
        )
    except Exception:
        pass

    response["run_manifest"] = {
        "run_id": run_id,
        "timestamp": datetime.now().isoformat()[:19],
        "git_sha": _git_sha,
        "models": {
            "evaluator": EVALUATOR_MODEL,
            "composer": COMPOSER_MODEL,
        },
        "config": {
            "scenario_timeout_s": SCENARIO_TIMEOUT_S,
            "rerank_enabled": RERANK_ENABLED,
            "claim_audit_enabled": CLAIM_AUDIT_ENABLED,
            "max_chunks": SCENARIO_MAX_CHUNKS,
            "max_obj_per_country": MAX_OBJ_PER_COUNTRY,
            "min_confidence": MIN_CONFIDENCE,
            "eval_concurrency": EVAL_CONCURRENCY,
            "eval_batch_size": EVAL_BATCH_SIZE,
            "db_path": str(CURATED_DB_PATH),
            "risk_profile": risk_profile,
            "use_web": use_web,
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
    log_run(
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
