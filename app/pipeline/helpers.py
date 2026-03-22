"""
Pipeline helper functions extracted from app.scenario_pipeline.

These helpers are used by run_scenario_pipeline() but do not depend
heavily on pipeline local state.
"""

import logging
import os
from collections import Counter, defaultdict

from app.config import (
    CURATED_DB_PATH,
    MAX_OBJ_PER_COUNTRY,
)
from app.evidence import EvidencePack
from app.retrievers.source_quality import boost_evidence_by_source_quality
from app.text_utils import sanitize_chunk

logger = logging.getLogger(__name__)

# ── Column whitelist for _sync_fetch_source_rows ──

_ALLOWED_SOURCE_COLUMNS = {
    "*",
    "source_id",
    "title",
    "canonical_url",
    "published_year",
    "fetched_at",
    "source_perspective",
    "country",
    "publisher_country",
    "publisher_entity",
    "publisher_type",
    "subject_countries",
    "authorship_role",
    "policy_expression_type",
    "nation_position_strength",
    "nation_position_confidence",
    "evidence_class",
    "is_policy_attributable",
    "effective_date",
    "supersedes_source_id",
    "policy_state",
    "authority_sub_tier",
    "doc_type",
    "source_type",
    "tier",
    "authority_tier",
    "instrument",
}


def rank_evidence_for_country(
    country: str, all_evidence: list[dict], max_chunks: int = 30
) -> list[dict]:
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
        trace.append(
            {
                "stage": "Scenario Parsing",
                "model": PARSER_MODEL,
                "thoughts": parser_reasoning,
            }
        )
    if reranker_reasoning:
        trace.append(
            {
                "stage": "Evidence Reranking",
                "model": VERIFY_MODEL,
                "thoughts": reranker_reasoning,
            }
        )
    if summarizer_reasoning:
        trace.append(
            {
                "stage": "Evidence Summarization",
                "model": VERIFY_MODEL,
                "thoughts": summarizer_reasoning,
            }
        )
    if evaluator_reasoning:
        trace.append(
            {
                "stage": "Objective Evaluation",
                "model": EVALUATOR_MODEL,
                "thoughts": evaluator_reasoning,
            }
        )
    if composer_reasoning:
        trace.append(
            {
                "stage": "Report Composition",
                "model": COMPOSER_MODEL,
                "thoughts": composer_reasoning,
            }
        )
    return trace


def prepare_objectives_by_country(objectives, pack: EvidencePack):
    """Prepare objectives grouped by country with evidence.

    Applies agency-diverse selection: guarantees at least one objective per
    unique agency before filling remaining slots by retrieval rank.  This
    prevents high-volume agencies from crowding out smaller but relevant ones
    (e.g. Finland/MFA drowning out Governor of Svalbard).
    """
    valid_source_ids = {s.source_id for s in pack.sources} | {
        obj.source_id for obj in objectives
    }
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
    combined_evidence = boost_evidence_by_source_quality(
        evidence_chunks_dicts, pack.sources
    )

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

    # Agency-diverse capping: guarantee >=1 objective per unique agency,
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


def _build_fallback_report(
    scenario_summary, assessments, structured_conflicts, stakeholders, actions
):
    """Build a deterministic report when the LLM composer fails."""

    by_country = {}
    for a in assessments:
        by_country.setdefault(a["country"], []).append(a)

    verdict_counts = Counter(a["verdict"] for a in assessments)
    n_satisfied = verdict_counts.get("SATISFIED", 0) + verdict_counts.get(
        "CONSISTENT_WITH", 0
    )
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
        key_findings.append(
            "[FACT] No significant legal conflicts were identified in this scenario."
        )

    # Build cross-country impacts from structured conflicts
    cross_country_impacts = []
    for cf in structured_conflicts:
        cross_country_impacts.append(
            {
                "description": cf.description
                if hasattr(cf, "description")
                else cf.get("description", ""),
                "countries_affected": [
                    cf.country_a
                    if hasattr(cf, "country_a")
                    else cf.get("country_a", ""),
                    cf.country_b
                    if hasattr(cf, "country_b")
                    else cf.get("country_b", ""),
                ],
                "citations": (
                    cf.citations
                    if hasattr(cf, "citations")
                    else cf.get("citations", [])
                )[:3],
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
        "status": "degraded",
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
    # Validate columns against whitelist to prevent SQL injection
    if columns != "*":
        for col in columns.split(","):
            col_stripped = col.strip()
            if col_stripped and col_stripped not in _ALLOWED_SOURCE_COLUMNS:
                logger.error(
                    "_sync_fetch_source_rows: disallowed column %r", col_stripped
                )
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

    Citation IDs may be chunk IDs (``C...``) or source IDs (``src-...``,
    ``W...``).  We normalise chunk IDs → source IDs using the pack's
    chunk→source mapping so the returned set only contains source-level IDs
    that match ``evidence_sources[].source_id``.

    If _prefetched_rows is provided, uses those instead of hitting the DB.
    """
    raw_cited: set[str] = set()
    for a in relevant_assessments:
        raw_cited.update(a.get("citations", []))
    for impact in report.get("cross_country_impacts", []):
        raw_cited.update(impact.get("citations", []))
    for entry in stakeholders.get("allies", []) + stakeholders.get("opponents", []):
        raw_cited.update(entry.get("citations", []))
    for cf in structured_conflicts:
        raw_cited.update(cf.citations)

    # Build chunk_id → source_id mapping for normalisation
    chunk_to_source: dict[str, str] = {}
    for c in pack.chunks:
        chunk_to_source[c.chunk_id] = c.source_id

    # Normalise: convert chunk IDs to source IDs, drop hallucinated IDs.
    # The LLM sometimes fabricates source_id-shaped strings that don't
    # correspond to any real source or chunk.  Including them would cause
    # the grounding check to flag them as "fabricated citations."
    all_cited: set[str] = set()
    known_source_ids = {s.source_id for s in pack.sources}
    _dropped_ids: list[str] = []
    for cid in raw_cited:
        if not cid:
            continue
        if cid in known_source_ids:
            all_cited.add(cid)
        elif cid in chunk_to_source:
            all_cited.add(chunk_to_source[cid])
        else:
            # Unknown ID — likely hallucinated by the LLM.  Drop it.
            _dropped_ids.append(cid)
    if _dropped_ids:
        import logging

        logging.getLogger(__name__).info(
            "collect_cited_sources: dropped %d unrecognised citation IDs: %s",
            len(_dropped_ids),
            _dropped_ids[:5],
        )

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
