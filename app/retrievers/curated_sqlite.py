"""Curated SQLite hybrid retrieval — main entry point.

This module was decomposed into submodules for maintainability:
- app.retrievers.rrf_fusion      — RRF contribution types and fusion logic
- app.retrievers.faiss_index     — FAISS index singleton and vector search
- app.retrievers.embedding       — OpenAI client singleton and embedding cache
- app.retrievers.query_pipeline  — Query understanding, classification, pre-gate, filters

All public symbols are re-exported below for backward compatibility.
New code should import from the specific submodule.
"""

import functools
import json
import logging
import os
import re
import sqlite3
import time as _time_module
from collections import defaultdict

from app.evidence import EvidencePack, Source, Chunk, derive_authority_sub_tier
from app.text_utils import sanitize_chunk, is_garbled
from app.query_expansion import (
    expand_query as _expand_query,
    sanitize_fts_query as _sanitize_fts_query,
    sanitize_fts_query_idf as _sanitize_fts_query_idf,
    selective_expand_query as _selective_expand_query,
    COUNTRY_ALIASES as _COUNTRY_ALIASES,
)

log = logging.getLogger(__name__)

# ── Backward-compatible re-exports ──────────────────────────────────────
# Tests and other modules import these symbols from this module.
# New code should import from the specific submodule.

from app.retrievers.rrf_fusion import (  # noqa: F401, E402
    Lane,
    RRFContribution,
    _LANE_WEIGHT_BM25,
    _LANE_WEIGHT_VEC,
    _PRIMARY_Q_WEIGHT,
    _SUB_Q_WEIGHT,
    _env_float,
    _MAX_RRF_LISTS_BY_TYPE,
    _DEFAULT_MAX_RRF_LISTS,
    _make_rrf_contribs,
    _fuse_bounded_weighted_rrf,
    _summarize_rrf_diagnostics,
)

from app.retrievers.faiss_index import (  # noqa: F401, E402
    EMBED_DIM,
    _blob_to_array,
    _faiss_index,
    _faiss_chunk_ids,
    _faiss_cache_key,
    _faiss_lock,
    _source_to_vector_ids,
    _selector_cache,
    _SELECTOR_CACHE_MAX,
    _IVF_THRESHOLD,
    _load_faiss_index,
    _vector_search,
    _get_selector_ids,
    _filtered_vector_search,
)

from app.retrievers.embedding import (  # noqa: F401, E402
    _sync_openai_client,
    _sync_openai_lock,
    _get_sync_openai_client,
    _embedding_cache,
    _embedding_cache_lock,
    _EMBEDDING_CACHE_TTL,
    _EMBEDDING_CACHE_MAX,
    _get_query_embedding,
)

from app.retrievers.query_pipeline import (  # noqa: F401, E402
    _LEGAL_ANCHORS,
    _KW_STOP,
    _CANONICAL_COUNTRIES,
    _COMPARISON_WORDS,
    _extract_comparison_entities,
    _extract_comparison_topic,
    _keyword_rewrite,
    _legal_anchor_rewrite,
    _rewrite_queries_fallback,
    _HYDE_TEMPLATES,
    _build_fallback_hyde,
    _QUERY_UNDERSTANDING_PROMPT,
    _QUERY_UNDERSTANDING_SCHEMA,
    _VALID_QUERY_TYPES,
    _query_understanding_cache,
    _query_understanding_cache_lock,
    _QU_CACHE_TTL,
    _QU_CACHE_MAX,
    _QU_TIMEOUT,
    _query_understanding,
    _evidence_pre_gate,
    _TYPE_ACCEPTANCE_BANDS,
    _gate_quality_assessment,
    _resolve_country_source_ids,
    _apply_country_filter,
    _QUERY_INSTRUMENT_PATTERNS,
    _INSTRUMENT_BOOST,
    _AUTHORITY_MULTIPLIER_TIER1,
    _AUTHORITY_TIER1_OVERRIDE,
    _EXPRESSION_TYPE_MULTIPLIER,
    _EXPRESSION_TYPE_PREFERENCE,
    _resolve_expression_type_source_ids,
    _AUTHORITY_MULTIPLIER_TIER2,
    _AUTHORITY_MULTIPLIER_TIER3,
    _AUTHORITY_MULTIPLIER_CURATED,
    _DOC_TYPE_MULTIPLIER,
    _OFFICIAL_PRIMARY_MULTIPLIER,
    _AUTHORITY_FLOOR_ABSOLUTE,
    _AUTHORITY_FLOOR_FRACTION,
    _LEGAL_PROVISION_PATTERN,
    _COMPARISON_PATTERN,
    _FACTUAL_PATTERN,
    _classify_query_type_fallback,
    _TIMEFRAME_PATTERN,
    _JURISDICTION_PATTERNS,
    _extract_constraints_fallback,
    _check_hyde_drift,
    _QUERY_ROUTING_PROFILES,
    _SECONDARY_TYPE,
    _SECONDARY_RRF_WEIGHT,
    _extract_query_constraints,
    _resolve_instrument_source_ids,
    _resolve_doc_type_source_ids,
    _resolve_authority_tier_source_ids,
    _DOC_TYPE_PREFERENCE,
    _RRF_K,
    _OP_BOOST_QUERY_TYPES,
    _FRESHNESS_WEIGHTS,
    _FRESHNESS_FOUNDATIONAL_TYPES,
    _FRESHNESS_FLOOR,
    _RECENCY_QUERY_SIGNALS,
    _official_primary_cache,
    _official_primary_cache_ts,
    _PERSPECTIVE_CACHE_TTL,
    _get_official_primary_ids,
    _AUTHORITY_FIRST_MIN_K,
    _AUTHORITY_FIRST_DOC_TYPES,
    _EXPANSION_TRIGGERS,
    _TRUNCATION_SIGNALS,
    _needs_expansion,
    _LEGAL_REF_PATTERN,
    _LEGAL_REF_MULTI,
    _LEGAL_REF_FLEXIBLE,
    _extract_legal_references,
    _chunk_has_legal_ref,
    _PRIMARY_SOURCE_DOC_TYPES,
    _has_legal_anchor,
    _build_anchor_corrective_query,
    _VEC_RRF_WEIGHT,
    _corrective_reformulate,
    _row_to_chunk_data,
    _SOURCE_SELECT_COLS,
    _FTS_SOURCE_SELECT_COLS,
)

__all__ = [
    # rrf_fusion
    "Lane",
    "RRFContribution",
    "_LANE_WEIGHT_BM25",
    "_LANE_WEIGHT_VEC",
    "_PRIMARY_Q_WEIGHT",
    "_SUB_Q_WEIGHT",
    "_env_float",
    "_MAX_RRF_LISTS_BY_TYPE",
    "_DEFAULT_MAX_RRF_LISTS",
    "_make_rrf_contribs",
    "_fuse_bounded_weighted_rrf",
    "_summarize_rrf_diagnostics",
    # faiss_index
    "EMBED_DIM",
    "_blob_to_array",
    "_faiss_index",
    "_faiss_chunk_ids",
    "_faiss_cache_key",
    "_faiss_lock",
    "_source_to_vector_ids",
    "_selector_cache",
    "_SELECTOR_CACHE_MAX",
    "_IVF_THRESHOLD",
    "_load_faiss_index",
    "_vector_search",
    "_get_selector_ids",
    "_filtered_vector_search",
    # embedding
    "_sync_openai_client",
    "_sync_openai_lock",
    "_get_sync_openai_client",
    "_embedding_cache",
    "_embedding_cache_lock",
    "_EMBEDDING_CACHE_TTL",
    "_EMBEDDING_CACHE_MAX",
    "_get_query_embedding",
    # query_pipeline
    "_LEGAL_ANCHORS",
    "_KW_STOP",
    "_CANONICAL_COUNTRIES",
    "_COMPARISON_WORDS",
    "_extract_comparison_entities",
    "_extract_comparison_topic",
    "_keyword_rewrite",
    "_legal_anchor_rewrite",
    "_rewrite_queries_fallback",
    "_HYDE_TEMPLATES",
    "_build_fallback_hyde",
    "_QUERY_UNDERSTANDING_PROMPT",
    "_QUERY_UNDERSTANDING_SCHEMA",
    "_VALID_QUERY_TYPES",
    "_query_understanding",
    "_evidence_pre_gate",
    "_TYPE_ACCEPTANCE_BANDS",
    "_gate_quality_assessment",
    "_resolve_country_source_ids",
    "_apply_country_filter",
    "_QUERY_INSTRUMENT_PATTERNS",
    "_INSTRUMENT_BOOST",
    "_AUTHORITY_MULTIPLIER_TIER1",
    "_AUTHORITY_TIER1_OVERRIDE",
    "_EXPRESSION_TYPE_MULTIPLIER",
    "_EXPRESSION_TYPE_PREFERENCE",
    "_resolve_expression_type_source_ids",
    "_AUTHORITY_MULTIPLIER_TIER2",
    "_AUTHORITY_MULTIPLIER_TIER3",
    "_AUTHORITY_MULTIPLIER_CURATED",
    "_DOC_TYPE_MULTIPLIER",
    "_OFFICIAL_PRIMARY_MULTIPLIER",
    "_AUTHORITY_FLOOR_ABSOLUTE",
    "_AUTHORITY_FLOOR_FRACTION",
    "_classify_query_type_fallback",
    "_extract_constraints_fallback",
    "_check_hyde_drift",
    "_QUERY_ROUTING_PROFILES",
    "_extract_query_constraints",
    "_resolve_instrument_source_ids",
    "_resolve_doc_type_source_ids",
    "_resolve_authority_tier_source_ids",
    "_DOC_TYPE_PREFERENCE",
    "_AUTHORITY_FIRST_MIN_K",
    "_AUTHORITY_FIRST_DOC_TYPES",
    "_needs_expansion",
    "_has_legal_anchor",
    "_build_anchor_corrective_query",
    "_VEC_RRF_WEIGHT",
    "_corrective_reformulate",
    "_COMPARISON_PATTERN",
    "_SECONDARY_TYPE",
    "_SECONDARY_RRF_WEIGHT",
    # main entry point
    "curated_retrieve",
]


def curated_retrieve(db_path: str, query: str, k: int = 20, country_filter: list[str] | None = None) -> EvidencePack:
    """
    Multi-query hybrid BM25 + vector retrieval with structure-aware ranking.

    Uses LLM-powered query understanding (HyDE + decomposition) when available,
    falling back to rule-based rewrites. All ranked lists are fused via RRF with
    vector results weighted 1.5x. A 3-signal pre-gate flags INSUFFICIENT_EVIDENCE
    before expensive LLM evaluation, with one corrective retrieval retry.
    Falls back to BM25-only if embeddings are not available.
    """
    # Import from submodules for mutable singleton access
    import app.retrievers.faiss_index as _fi
    import app.retrievers.embedding as _emb
    import app.retrievers.query_pipeline as _qp

    if not os.path.exists(db_path):
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "db_missing"})

    # Normalize query: strip trailing punctuation so "US policy?" == "US policy." == "US policy"
    query = re.sub(r"[\s?.!,;:]+$", "", query.strip())
    query = re.sub(r"\s{2,}", " ", query).strip()
    if not query:
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated": "empty_query"})

    # ── LLM query understanding (HyDE + decomposition + type classification) or rule-based fallback ──
    from app._ablations import (
        QUERY_UNDERSTANDING_ENABLED as _qu_on,
        QUERY_ROUTING_ENABLED as _routing_on,
        VECTOR_SEARCH_ENABLED as _vec_on,
        DUAL_PROFILE_ENABLED as _dual_on,
    )

    qu_result = _qp._query_understanding(query) if _qu_on else None
    hyde_doc = None
    type_confidence = "medium"
    qu_constraints = {"instrument": None, "actors": [], "timeframe": None, "jurisdiction": None}
    hyde_fallback_used = False
    hyde_fallback_reason: str | None = None
    hyde_llm_len = 0
    sub_queries_fallback_used = False
    if qu_result:
        query_variants = qu_result["sub_queries"]
        hyde_doc = qu_result.get("hypothetical_document")
        query_type = qu_result.get("query_type", "analytical")
        type_confidence = qu_result.get("type_confidence", "medium")
        qu_constraints = qu_result.get("constraints", qu_constraints)
        hyde_fallback_used = qu_result.get("hyde_fallback_used", False)
        hyde_fallback_reason = qu_result.get("hyde_fallback_reason")
        hyde_llm_len = qu_result.get("hyde_llm_len", len(hyde_doc) if hyde_doc else 0)
        sub_queries_fallback_used = qu_result.get("sub_queries_fallback_used", False)
        # Classify mode: "llm" if LLM provided useful output, "llm_degraded" if both
        # HyDE and sub-queries fell back, "rule_based" if QU returned None
        if hyde_fallback_used and sub_queries_fallback_used:
            qu_mode = "llm_degraded"
        else:
            qu_mode = "llm"
    else:
        query_type = _qp._classify_query_type_fallback(query)
        query_variants = _qp._rewrite_queries_fallback(query, query_type)
        qu_mode = "rule_based"

    # ── Constraint extraction: UNION LLM + rule-based actors, merge other fields ──
    regex_constraints = _qp._extract_constraints_fallback(query)
    full_constraints = {
        # LLM takes precedence for instrument/timeframe/jurisdiction; regex as fallback
        "instrument": qu_constraints.get("instrument") or regex_constraints.get("instrument"),
        "timeframe": qu_constraints.get("timeframe") or regex_constraints.get("timeframe"),
        "jurisdiction": qu_constraints.get("jurisdiction") or regex_constraints.get("jurisdiction"),
        # Actors: UNION of LLM + regex, deduplicated
        "actors": sorted(
            set(a.strip() for a in (qu_constraints.get("actors") or []) if a and a.strip())
            | set(regex_constraints.get("actors") or [])
        ),
    }

    # ── Legal scenario override: if fallback regex detects legal_provision but LLM
    # classified as analytical/comparison, prefer the regex for legal routing.
    # This prevents the LLM from masking clearly legal scenarios as policy comparisons.
    if query_type != "legal_provision":
        _fallback_type = _qp._classify_query_type_fallback(query)
        if _fallback_type == "legal_provision":
            log.info(
                "legal_override: LLM said %s but fallback says legal_provision — overriding",
                query_type,
            )
            query_type = "legal_provision"
            type_confidence = "high"

    if type_confidence == "low":
        log.info("type_confidence=low for query_type=%s — query=%r", query_type, query[:60])

    # ── Apply query-type routing profile ──
    if _routing_on:
        profile = _qp._QUERY_ROUTING_PROFILES.get(query_type, _qp._QUERY_ROUTING_PROFILES["analytical"])
    else:
        profile = _qp._QUERY_ROUTING_PROFILES["analytical"]

    effective_k = max(4, int(k * profile["k_multiplier"]))
    fetch_k = min(effective_k * profile["fetch_k_multiplier"], 80)

    # ── Per-profile RRF lane weights (precedence: env override > profile > global) ──
    _bm25_env = _env_float("LANE_WEIGHT_BM25_OVERRIDE")
    _vec_env = _env_float("LANE_WEIGHT_VEC_OVERRIDE")
    _subq_env = _env_float("SUB_Q_WEIGHT_OVERRIDE")

    eff_lane_bm25 = _bm25_env if _bm25_env is not None else profile.get("lane_weight_bm25", _LANE_WEIGHT_BM25)
    eff_lane_vec = _vec_env if _vec_env is not None else profile.get("lane_weight_vec", _LANE_WEIGHT_VEC)
    eff_sub_q_weight = _subq_env if _subq_env is not None else profile.get("sub_q_weight", _SUB_Q_WEIGHT)

    # Clamp to safe bounds (prevents runaway overrides)
    eff_lane_bm25 = max(0.1, min(2.0, eff_lane_bm25))
    eff_lane_vec = max(0.1, min(2.0, eff_lane_vec))
    eff_sub_q_weight = max(0.1, min(0.6, eff_sub_q_weight))

    # Determine weight origin for diagnostics
    _used_env = (_bm25_env is not None) or (_vec_env is not None) or (_subq_env is not None)
    _rrf_weights_origin = "env_override" if _used_env else "profile"

    log.debug(
        "query_type=%s k=%d->%d fetch_k=%d lane_bm25=%.2f lane_vec=%.2f sub_q=%.2f origin=%s",
        query_type,
        k,
        effective_k,
        fetch_k,
        eff_lane_bm25,
        eff_lane_vec,
        eff_sub_q_weight,
        _rrf_weights_origin,
    )

    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)

        # ── Check embeddings availability once ──
        has_embeddings = False
        if _vec_on:
            try:
                _emb_row = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()
                has_embeddings = (_emb_row[0] if _emb_row else 0) > 0
            except Exception:
                pass

        # ── Resolve country source IDs early (for pre-filtered vector search) ──
        country_source_ids: set[str] = set()
        _vec_filter_source_ids: frozenset[str] | None = None
        if country_filter:
            country_source_ids = _qp._resolve_country_source_ids(con, country_filter)
            if country_source_ids:
                _vec_filter_source_ids = frozenset(country_source_ids)

        # ── Multi-query retrieval: BM25 + vector per query variant ──
        RRF_K = 60
        all_contribs: list[RRFContribution] = []
        rrf_scores: dict[str, float] = {}  # populated by fusion
        contrib_trace: dict[str, list[RRFContribution]] = {}  # populated by fusion
        n_rrf_capped = 0
        chunk_data: dict[str, dict] = {}
        total_bm25_hits = 0
        total_vec_hits = 0
        primary_bm25_ids: list[str] = []
        primary_vec_ids: list[str] = []
        hyde_drift_detected = False
        hyde_drift_entities: list[str] = []

        from app.config import (
            BM25_TOP_IDF,
            BM25_MUST_TERMS,
            SYNONYM_ANCHOR_THRESHOLD,
        )

        idf_info_primary: dict = {}
        expansion_info_primary: dict = {}

        for q_idx, q_variant in enumerate(query_variants):
            # ── Selective synonym expansion (gate behind BM25 probe, first variant only) ──
            if q_idx == 0:
                expanded, expansion_info_primary = _selective_expand_query(
                    q_variant,
                    db_path,
                    anchor_threshold=SYNONYM_ANCHOR_THRESHOLD,
                )
            else:
                expanded = _expand_query(q_variant)

            # ── IDF-weighted BM25 token selection ──
            fts_q, _idf_info = _sanitize_fts_query_idf(
                expanded,
                db_path,
                top_idf=BM25_TOP_IDF,
                must_terms=BM25_MUST_TERMS,
            )
            if q_idx == 0:
                idf_info_primary = _idf_info

            # BM25 retrieval
            try:
                bm25_rows = con.execute(
                    """
                    SELECT s.source_id, s.title, s.canonical_url,
                           c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                    FROM chunks_fts f
                    JOIN chunks c ON c.rowid = f.rowid
                    JOIN sources s ON s.source_id = c.source_id
                    WHERE chunks_fts MATCH ?
                    ORDER BY bm25(chunks_fts)
                    LIMIT ?
                    """,
                    (fts_q, fetch_k),
                ).fetchall()
            except Exception as _bm25_err:
                log.warning("BM25 query failed (variant %d): %s", q_idx, _bm25_err)
                bm25_rows = []

            total_bm25_hits += len(bm25_rows)
            bm25_chunk_ids: list[str] = []
            for r in bm25_rows:
                cid = r["chunk_id"]
                bm25_chunk_ids.append(cid)
                if cid not in chunk_data:
                    chunk_data[cid] = _qp._row_to_chunk_data(r, cid)
            qw = _PRIMARY_Q_WEIGHT if q_idx == 0 else eff_sub_q_weight
            all_contribs += _make_rrf_contribs(bm25_chunk_ids, "bm25", q_idx, RRF_K, eff_lane_bm25, qw)
            if q_idx == 0:
                primary_bm25_ids = bm25_chunk_ids

            # ── HyDE drift check (first variant only, before vector embedding) ──
            if q_idx == 0 and hyde_doc:
                hyde_drift_detected, hyde_drift_entities = _qp._check_hyde_drift(hyde_doc, query, full_constraints)
                if hyde_drift_detected:
                    log.warning("hyde_drift: new entities %s — falling back to query embedding", hyde_drift_entities)
                    hyde_doc = None  # Fall back to embedding the original question

            # Vector retrieval — use HyDE embedding when available (first variant only)
            if has_embeddings:
                if q_idx == 0 and hyde_doc:
                    # HyDE: embed the hypothetical document for better semantic matching
                    q_emb = _emb._get_query_embedding(hyde_doc)
                else:
                    q_emb = _emb._get_query_embedding(q_variant)
                if q_emb is not None:
                    saved_factory = con.row_factory
                    try:
                        con.row_factory = None
                        if _vec_filter_source_ids:
                            vec_results = _fi._filtered_vector_search(
                                con, q_emb, db_path, _vec_filter_source_ids, k=fetch_k
                            )
                        else:
                            vec_results = _fi._vector_search(con, q_emb, db_path, k=fetch_k)
                    finally:
                        con.row_factory = saved_factory
                    total_vec_hits += len(vec_results)
                    vec_sorted = sorted(vec_results, key=lambda x: -x[1])
                    vec_chunk_ids = [cid for cid, _ in vec_sorted]
                    all_contribs += _make_rrf_contribs(vec_chunk_ids, "vec", q_idx, RRF_K, eff_lane_vec, qw)
                    if q_idx == 0:
                        primary_vec_ids = vec_chunk_ids

        # Batch-fetch any vector-only results not already in chunk_data
        _primary_cids = {c.chunk_id for c in all_contribs}
        missing_ids = [cid for cid in _primary_cids if cid not in chunk_data]
        if missing_ids:
            placeholders = ",".join("?" for _ in missing_ids)
            rows = con.execute(
                f"""SELECT {_qp._SOURCE_SELECT_COLS}
                    FROM chunks c JOIN sources s ON s.source_id = c.source_id
                    WHERE c.chunk_id IN ({placeholders})""",
                missing_ids,
            ).fetchall()
            for row in rows:
                cid = row["chunk_id"]
                chunk_data[cid] = _qp._row_to_chunk_data(row, cid)

        # ── Dual-profile secondary retrieval (low confidence -> try secondary type) ──
        dual_profile_used = False
        secondary_type = None
        secondary_added_candidates = 0

        if (
            _dual_on
            and type_confidence == "low"
            and query_type in _qp._SECONDARY_TYPE
        ):
            secondary_type = _qp._SECONDARY_TYPE[query_type]
            sec_profile = _qp._QUERY_ROUTING_PROFILES.get(secondary_type, _qp._QUERY_ROUTING_PROFILES["analytical"])
            sec_fetch_k = min(max(4, int(k * sec_profile["fetch_k_multiplier"])), 80)
            log.info(
                "dual_profile: confidence=%s, primary=%s, secondary=%s, sec_fetch_k=%d",
                type_confidence,
                query_type,
                secondary_type,
                sec_fetch_k,
            )

            # Run BM25 + vector with secondary profile's fetch_k, 0.5x RRF weight
            for sq_idx, sq_variant in enumerate(query_variants[:3]):  # cap at 3 variants
                s_expanded = _expand_query(sq_variant)
                s_fts_q = _sanitize_fts_query(s_expanded)
                try:
                    s_bm25_rows = con.execute(
                        """SELECT s.source_id, s.title, s.canonical_url,
                                  c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                           FROM chunks_fts f
                           JOIN chunks c ON c.rowid = f.rowid
                           JOIN sources s ON s.source_id = c.source_id
                           WHERE chunks_fts MATCH ?
                           ORDER BY bm25(chunks_fts)
                           LIMIT ?""",
                        (s_fts_q, sec_fetch_k),
                    ).fetchall()
                except Exception as e:
                    log.warning("Section BM25 query failed (sq_idx=%d): %s", sq_idx, e)
                    s_bm25_rows = []

                s_bm25_ids: list[str] = []
                for r in s_bm25_rows:
                    cid = r["chunk_id"]
                    s_bm25_ids.append(cid)
                    if cid not in chunk_data:
                        chunk_data[cid] = _qp._row_to_chunk_data(r, cid)
                        secondary_added_candidates += 1
                all_contribs += _make_rrf_contribs(
                    s_bm25_ids, "bm25", 100 + sq_idx, RRF_K, eff_lane_bm25, _qp._SECONDARY_RRF_WEIGHT
                )

                if has_embeddings:
                    s_emb = _emb._get_query_embedding(sq_variant)
                    if s_emb is not None:
                        saved_factory = con.row_factory
                        try:
                            con.row_factory = None
                            if _vec_filter_source_ids:
                                s_vec_results = _fi._filtered_vector_search(
                                    con, s_emb, db_path, _vec_filter_source_ids, k=sec_fetch_k
                                )
                            else:
                                s_vec_results = _fi._vector_search(con, s_emb, db_path, k=sec_fetch_k)
                        finally:
                            con.row_factory = saved_factory
                        s_vec_sorted = sorted(s_vec_results, key=lambda x: -x[1])
                        s_vec_ids = [cid for cid, _ in s_vec_sorted]
                        all_contribs += _make_rrf_contribs(
                            s_vec_ids, "vec", 100 + sq_idx, RRF_K, eff_lane_vec, _qp._SECONDARY_RRF_WEIGHT
                        )

            # Re-fetch any new chunk_data from secondary retrieval
            _all_cids = {c.chunk_id for c in all_contribs}
            s_missing = [cid for cid in _all_cids if cid not in chunk_data]
            if s_missing:
                s_ph = ",".join("?" for _ in s_missing)
                s_rows = con.execute(
                    f"""SELECT s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                        FROM chunks c JOIN sources s ON s.source_id = c.source_id
                        WHERE c.chunk_id IN ({s_ph})""",
                    s_missing,
                ).fetchall()
                for row in s_rows:
                    cid = row["chunk_id"]
                    chunk_data[cid] = _qp._row_to_chunk_data(row, cid)
                    secondary_added_candidates += 1

            # Use max(primary_k, secondary_k) for final effective_k
            sec_effective_k = max(4, int(k * sec_profile["k_multiplier"]))
            effective_k = max(effective_k, sec_effective_k)
            dual_profile_used = True
            log.info("dual_profile: added %d new candidates, effective_k=%d", secondary_added_candidates, effective_k)

        # ── Bounded weighted RRF fusion ──
        max_lists = _MAX_RRF_LISTS_BY_TYPE.get(query_type, _DEFAULT_MAX_RRF_LISTS)
        rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)

        # Build merged dict with RRF hybrid scores
        merged: dict[str, dict] = {}
        for cid, score in rrf_scores.items():
            if cid in chunk_data:
                merged[cid] = {**chunk_data[cid], "hybrid_score": score}

        # Use full_constraints (LLM + regex union) — backward-compatible "instrument" key
        query_constraints = full_constraints

        # Initialize authority-first diagnostics
        authority_first_mode = False
        authority_first_pass = 0  # 0=not eligible, 1=applied, 2=fallback
        authority_first_reason = "not_eligible"

        # ── Hard country filter (Pass 1 strict / Pass 2 fallback) ──
        # country_source_ids was resolved earlier (before retrieval loop) for pre-filtered vector search
        country_pass = "no_filter"
        if country_filter and country_source_ids:
            merged, country_pass = _qp._apply_country_filter(merged, country_source_ids)
            log.debug("country_filter=%s pass=%s chunks=%d", country_filter, country_pass, len(merged))

        # ── Authority-first hard filter (AFTER country filter) ──
        _af_instrument = query_constraints.get("instrument")

        if query_type == "legal_provision" and _af_instrument:
            authority_first_mode = True
            # Resolve authority sets
            af_tier1_ids = _qp._resolve_authority_tier_source_ids(con, 1)
            af_tier2_ids = _qp._resolve_authority_tier_source_ids(con, 2)
            af_authority_ids = af_tier1_ids | af_tier2_ids  # tier <= 2
            af_doctype_ids = _qp._resolve_doc_type_source_ids(con, list(_qp._AUTHORITY_FIRST_DOC_TYPES))
            af_primary_ids = af_authority_ids & af_doctype_ids  # must be BOTH authority AND primary doc_type

            # Further restrict by instrument if detected
            af_instrument_ids = _qp._resolve_instrument_source_ids(con, _af_instrument)
            if af_instrument_ids:
                af_primary_ids = af_primary_ids & af_instrument_ids

            # Phase 1: filter post-country merged to authority-only
            af_filtered = {cid: e for cid, e in merged.items() if e["source_id"] in af_primary_ids}

            if len(af_filtered) >= _qp._AUTHORITY_FIRST_MIN_K:
                merged = af_filtered
                authority_first_pass = 1
                authority_first_reason = "applied"
                log.info(
                    "authority_first: APPLIED — %d chunks from %d primary sources (post-country)",
                    len(af_filtered),
                    len({e["source_id"] for e in af_filtered.values()}),
                )
            else:
                # Phase 2: insufficient authority hits — keep post-country merged intact
                # but INJECT whatever authority chunks we found at the front (score-boosted)
                authority_first_pass = 2
                authority_first_reason = "insufficient_hits"
                if af_filtered:
                    # Boost authority chunks so they survive final top-K selection
                    _af_boost = 1.25  # strong enough to lift treaty text into top results
                    for _cid, _entry in af_filtered.items():
                        if _cid in merged:
                            merged[_cid]["hybrid_score"] = merged[_cid]["hybrid_score"] * _af_boost
                    log.info(
                        "authority_first: FALLBACK+INJECT — boosted %d authority chunks by %.2fx",
                        len(af_filtered),
                        _af_boost,
                    )
                else:
                    log.info(
                        "authority_first: FALLBACK — 0 authority chunks post-country (need %d)",
                        _qp._AUTHORITY_FIRST_MIN_K,
                    )

        # ── Conditional authority multipliers (MVP #2) ──────────────────────
        # Compute floor from query-type profile (max of absolute + relative)
        _authority_floor = max(
            _qp._AUTHORITY_FLOOR_ABSOLUTE,
            profile["pre_gate_threshold"] * _qp._AUTHORITY_FLOOR_FRACTION,
        )

        # ── Instrument boost (multiplicative, applied before floor) ──
        instrument_boosted = False
        instrument_source_ids: set[str] = set()
        if query_constraints.get("instrument"):
            target_instrument = query_constraints["instrument"]
            instrument_source_ids = _qp._resolve_instrument_source_ids(con, target_instrument)
            if instrument_source_ids:
                for cid, entry in merged.items():
                    if entry["source_id"] in instrument_source_ids:
                        entry["hybrid_score"] *= profile["instrument_boost"]
                instrument_boosted = True
                log.debug("instrument_boost=%s sources=%d", target_instrument, len(instrument_source_ids))

        # ── Hard instrument filter (legal_provision + explicit mention only) ──
        instrument_hard_filter = False
        instrument_hard_filter_reason = "no_instrument"
        if not query_constraints.get("instrument"):
            instrument_hard_filter_reason = "no_instrument"
        elif query_type != "legal_provision":
            instrument_hard_filter_reason = "not_legal_provision"
        elif instrument_boosted and instrument_source_ids:
            inst_matching = {cid: e for cid, e in merged.items() if e["source_id"] in instrument_source_ids}
            if len(inst_matching) >= 3:
                merged = inst_matching
                instrument_hard_filter = True
                instrument_hard_filter_reason = "applied"
                log.debug("instrument_hard_filter: kept %d chunks", len(merged))
            else:
                instrument_hard_filter_reason = "insufficient_hits"

        # ── Resolve authority metadata (used by all multiplier layers) ──
        doc_type_boosted = False
        authority_boosted = False
        perspective_boosted = False
        authority_floor_dropped = 0
        authority_multiplier_counts: dict[str, int] = {
            "tier1": 0,
            "tier2": 0,
            "tier3": 0,
            "doc_type": 0,
            "expression_type": 0,
            "perspective": 0,
            "below_floor": 0,
        }
        authority_examples: list[dict] = []  # top-3 examples of applied multipliers

        # ── Resolve authority metadata + apply multipliers ──
        tier1_source_ids = _qp._resolve_authority_tier_source_ids(con, 1)
        tier2_source_ids = _qp._resolve_authority_tier_source_ids(con, 2) - tier1_source_ids
        preferred_doc_types = _qp._DOC_TYPE_PREFERENCE.get(query_type, [])
        doc_type_source_ids = (
            _qp._resolve_doc_type_source_ids(con, preferred_doc_types) if preferred_doc_types else set()
        )

        # Expression-type preference (legal_instrument for legal_provision, etc.)
        preferred_expr_types = _qp._EXPRESSION_TYPE_PREFERENCE.get(query_type, [])
        expr_type_source_ids = (
            _qp._resolve_expression_type_source_ids(con, preferred_expr_types) if preferred_expr_types else set()
        )

        # Official primary (only for legal_provision/factual + single country)
        nation_authored_ids: set[str] = set()
        if query_type in _qp._OP_BOOST_QUERY_TYPES and country_filter and len(country_filter) == 1:
            op_ids = _qp._get_official_primary_ids(con)
            _cs_ids = country_source_ids if country_source_ids else set()
            nation_authored_ids = op_ids & _cs_ids

        # ── Apply conditional multipliers per chunk ──
        for cid, entry in merged.items():
            base_score = entry["hybrid_score"]

            # Floor gate: skip metadata boost for junk
            if base_score < _authority_floor:
                authority_multiplier_counts["below_floor"] += 1
                authority_floor_dropped += 1
                continue

            sid = entry["source_id"]
            multiplier = 1.0

            # Authority tier multiplier
            if sid in tier1_source_ids:
                multiplier *= _qp._AUTHORITY_MULTIPLIER_TIER1
                authority_multiplier_counts["tier1"] += 1
            elif sid in tier2_source_ids:
                multiplier *= _qp._AUTHORITY_MULTIPLIER_TIER2
                authority_multiplier_counts["tier2"] += 1
            else:
                authority_multiplier_counts["tier3"] += 1

            # Doc-type preference multiplier
            if doc_type_source_ids and sid in doc_type_source_ids:
                multiplier *= _qp._DOC_TYPE_MULTIPLIER
                authority_multiplier_counts["doc_type"] += 1

            # Expression-type preference multiplier (legal_instrument for legal_provision, etc.)
            if expr_type_source_ids and sid in expr_type_source_ids:
                multiplier *= _qp._EXPRESSION_TYPE_MULTIPLIER
                authority_multiplier_counts["expression_type"] += 1

            # Nation-authored official_primary multiplier
            if nation_authored_ids and sid in nation_authored_ids:
                multiplier *= _qp._OFFICIAL_PRIMARY_MULTIPLIER
                authority_multiplier_counts["perspective"] += 1

            entry["hybrid_score"] = base_score * multiplier

            # Collect top-3 multiplier examples (sorted by base_score desc later)
            if multiplier > 1.0 and len(authority_examples) < 10:
                authority_examples.append(
                    {
                        "chunk_id": cid,
                        "base": round(base_score, 6),
                        "multiplier": round(multiplier, 4),
                        "post": round(base_score * multiplier, 6),
                        "components": {
                            "tier": round(
                                (
                                    _qp._AUTHORITY_MULTIPLIER_TIER1
                                    if sid in tier1_source_ids
                                    else (
                                        _qp._AUTHORITY_MULTIPLIER_TIER2
                                        if sid in tier2_source_ids
                                        else _qp._AUTHORITY_MULTIPLIER_TIER3
                                    )
                                ),
                                2,
                            ),
                            "doc_type": round(_qp._DOC_TYPE_MULTIPLIER if sid in doc_type_source_ids else 1.0, 2),
                            "expression_type": round(
                                _qp._EXPRESSION_TYPE_MULTIPLIER if sid in expr_type_source_ids else 1.0, 2
                            ),
                            "perspective": round(
                                _qp._OFFICIAL_PRIMARY_MULTIPLIER if sid in nation_authored_ids else 1.0, 2
                            ),
                        },
                    }
                )

        # Keep only top-3 by base score (most interesting for debugging)
        authority_examples.sort(key=lambda x: x["base"], reverse=True)
        authority_examples = authority_examples[:3]

        authority_boosted = bool(tier1_source_ids or tier2_source_ids)
        doc_type_boosted = bool(doc_type_source_ids)
        perspective_boosted = bool(nation_authored_ids)

        log.debug(
            "authority_multipliers: floor=%.4f, counts=%s",
            _authority_floor,
            authority_multiplier_counts,
        )

        # ── Freshness-aware scoring (recency-intent queries) ──
        if _qp._RECENCY_QUERY_SIGNALS.search(query):
            try:
                _src_freshness: dict[str, tuple[str, str]] = {}  # source_id -> (freshness_tier, doc_type)
                _src_ids = {e["source_id"] for e in merged.values()}
                if _src_ids:
                    placeholders = ",".join("?" * len(_src_ids))
                    rows = con.execute(
                        f"SELECT source_id, published_year, doc_type FROM sources WHERE source_id IN ({placeholders})",
                        list(_src_ids),
                    ).fetchall()
                    from datetime import datetime, timezone

                    _now = datetime.now(timezone.utc)
                    _current_year = _now.year
                    for row in rows:
                        sid = row["source_id"]
                        pub_year = row["published_year"]
                        doc_type = row["doc_type"]
                        if pub_year:
                            try:
                                _age_years = _current_year - int(pub_year)
                                if _age_years < 1:
                                    tier = "current"
                                elif _age_years < 3:
                                    tier = "aging"
                                elif _age_years < 7:
                                    tier = "stale"
                                else:
                                    tier = "outdated"
                            except (ValueError, TypeError):
                                tier = "unknown"
                        else:
                            tier = "unknown"
                        _src_freshness[sid] = (tier, doc_type or "")

                    for cid, entry in merged.items():
                        freshness_info = _src_freshness.get(entry["source_id"])
                        if freshness_info:
                            tier, doc_type = freshness_info
                            weight = _qp._FRESHNESS_WEIGHTS.get(tier, 0.75)
                            # Don't downweight foundational law (treaties/statutes)
                            if doc_type in _qp._FRESHNESS_FOUNDATIONAL_TYPES:
                                weight = max(weight, 0.70)
                            weight = max(weight, _qp._FRESHNESS_FLOOR)
                            entry["hybrid_score"] *= weight
                    log.debug("freshness_scoring: applied to %d sources for recency query", len(_src_freshness))
            except Exception as e:
                log.warning("freshness_scoring: failed — %s", e)

        # ── 3-signal evidence pre-gate ──
        filtered_rrf = {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
        sorted_for_gate = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
        gate = _qp._evidence_pre_gate(
            filtered_rrf,
            primary_bm25_ids,
            primary_vec_ids,
            sorted_for_gate,
            top_rrf_threshold=profile["pre_gate_threshold"],
            chunk_data=chunk_data,
        )

        # ── Agreement-aware expansion signal ──
        _agreement_threshold = 0.18
        if (
            expansion_info_primary.get("reason") == "well_anchored"
            and gate["signals"].get("bm25_vec_jaccard", 1.0) < _agreement_threshold
        ):
            expansion_info_primary["agreement_override"] = True
            expansion_info_primary["reason"] = "anchored_but_disagree"
            log.info(
                "selective_expand: anchored but agreement=%.2f < %.2f — expansion would have helped",
                gate["signals"]["bm25_vec_jaccard"],
                _agreement_threshold,
            )

        if gate["insufficient"]:
            log.info("pre_gate: INSUFFICIENT_EVIDENCE reason=%s signals=%s", gate["reason"], gate["signals"])

            # ── Corrective retrieval (CRAG): reformulate and retry once ──
            corrective_query = _qp._corrective_reformulate(query, gate)
            corrective_succeeded = False

            if corrective_query and corrective_query.strip().lower() != query.strip().lower():
                log.info("pre_gate: trying corrective retrieval with: %s", corrective_query[:80])
                corrective_variants = _qp._rewrite_queries_fallback(corrective_query)

                for cq_idx, cq_variant in enumerate(corrective_variants):
                    c_expanded = _expand_query(cq_variant)
                    c_fts_q = _sanitize_fts_query(c_expanded)

                    # Corrective BM25
                    try:
                        c_bm25_rows = con.execute(
                            """
                            SELECT s.source_id, s.title, s.canonical_url,
                                   c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                            FROM chunks_fts f
                            JOIN chunks c ON c.rowid = f.rowid
                            JOIN sources s ON s.source_id = c.source_id
                            WHERE chunks_fts MATCH ?
                            ORDER BY bm25(chunks_fts)
                            LIMIT ?
                            """,
                            (c_fts_q, fetch_k),
                        ).fetchall()
                    except Exception as e:
                        log.warning("Chunk BM25 query failed (cq_idx=%d): %s", cq_idx, e)
                        c_bm25_rows = []

                    c_bm25_ids: list[str] = []
                    for r in c_bm25_rows:
                        cid = r["chunk_id"]
                        c_bm25_ids.append(cid)
                        if cid not in chunk_data:
                            chunk_data[cid] = _qp._row_to_chunk_data(r, cid)
                    c_qw = _PRIMARY_Q_WEIGHT if cq_idx == 0 else eff_sub_q_weight
                    all_contribs += _make_rrf_contribs(c_bm25_ids, "bm25", 200 + cq_idx, RRF_K, eff_lane_bm25, c_qw)

                    # Corrective vector search
                    if has_embeddings:
                        cq_emb = _emb._get_query_embedding(cq_variant)
                        if cq_emb is not None:
                            saved_factory = con.row_factory
                            try:
                                con.row_factory = None
                                if _vec_filter_source_ids:
                                    c_vec_results = _fi._filtered_vector_search(
                                        con, cq_emb, db_path, _vec_filter_source_ids, k=fetch_k
                                    )
                                else:
                                    c_vec_results = _fi._vector_search(con, cq_emb, db_path, k=fetch_k)
                            finally:
                                con.row_factory = saved_factory
                            c_vec_sorted = sorted(c_vec_results, key=lambda x: -x[1])
                            c_vec_ids = [cid for cid, _ in c_vec_sorted]
                            all_contribs += _make_rrf_contribs(
                                c_vec_ids, "vec", 200 + cq_idx, RRF_K, eff_lane_vec, c_qw
                            )

                # Re-fetch missing chunk data after corrective retrieval
                _corr_cids = {c.chunk_id for c in all_contribs}
                c_missing = [cid for cid in _corr_cids if cid not in chunk_data]
                if c_missing:
                    c_ph = ",".join("?" for _ in c_missing)
                    c_rows = con.execute(
                        f"""SELECT s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                            FROM chunks c JOIN sources s ON s.source_id = c.source_id
                            WHERE c.chunk_id IN ({c_ph})""",
                        c_missing,
                    ).fetchall()
                    for row in c_rows:
                        cid = row["chunk_id"]
                        chunk_data[cid] = _qp._row_to_chunk_data(row, cid)

                # Re-fuse with corrective contributions
                rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)
                # Rebuild merged with updated RRF scores
                merged = {}
                for cid, score in rrf_scores.items():
                    if cid in chunk_data:
                        merged[cid] = {**chunk_data[cid], "hybrid_score": score}

                # Re-apply authority multipliers to corrective chunks
                _corr_floor = max(
                    _qp._AUTHORITY_FLOOR_ABSOLUTE,
                    profile["pre_gate_threshold"] * _qp._AUTHORITY_FLOOR_FRACTION,
                )
                for cid, entry in merged.items():
                    base = entry["hybrid_score"]
                    if base < _corr_floor:
                        continue
                    sid = entry["source_id"]
                    mult = 1.0
                    if sid in tier1_source_ids:
                        mult *= _qp._AUTHORITY_MULTIPLIER_TIER1
                    elif sid in tier2_source_ids:
                        mult *= _qp._AUTHORITY_MULTIPLIER_TIER2
                    if doc_type_source_ids and sid in doc_type_source_ids:
                        mult *= _qp._DOC_TYPE_MULTIPLIER
                    if nation_authored_ids and sid in nation_authored_ids:
                        mult *= _qp._OFFICIAL_PRIMARY_MULTIPLIER
                    entry["hybrid_score"] = base * mult

                # Re-apply country filter if needed
                if country_filter:
                    merged, country_pass = _qp._apply_country_filter(merged, country_source_ids)

                # Re-check pre-gate
                c_filtered_rrf = (
                    {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
                )
                c_sorted_for_gate = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
                gate2 = _qp._evidence_pre_gate(
                    c_filtered_rrf,
                    primary_bm25_ids,
                    primary_vec_ids,
                    c_sorted_for_gate,
                    top_rrf_threshold=profile["pre_gate_threshold"],
                    chunk_data=chunk_data,
                )

                if not gate2["insufficient"]:
                    gate = gate2
                    corrective_succeeded = True
                    log.info("pre_gate: corrective retrieval SUCCEEDED — continuing with merged results")
                else:
                    log.info("pre_gate: corrective retrieval still insufficient")

            # ── Place 1: Anchor corrective rescue (last chance before insufficient_evidence) ──
            if not corrective_succeeded and query_type == "legal_provision":
                anchor_refs = _qp._extract_legal_references(query)
                if anchor_refs:
                    anchor_instrument = full_constraints.get("instrument")
                    anchor_query = _qp._build_anchor_corrective_query(anchor_instrument, anchor_refs)
                    anchor_fts = _sanitize_fts_query(anchor_query)
                    log.info("anchor_rescue: trying BM25 corrective with: %s", anchor_query[:80])
                    try:
                        anchor_rows = con.execute(
                            """SELECT s.source_id, s.title, s.canonical_url,
                                      c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                               FROM chunks_fts f
                               JOIN chunks c ON c.rowid = f.rowid
                               JOIN sources s ON s.source_id = c.source_id
                               WHERE chunks_fts MATCH ?
                               ORDER BY bm25(chunks_fts)
                               LIMIT ?""",
                            (anchor_fts, fetch_k),
                        ).fetchall()
                    except Exception as e:
                        log.warning("Anchor BM25 query failed: %s", e)
                        anchor_rows = []

                    if anchor_rows:
                        anch_ids: list[str] = []
                        for r in anchor_rows:
                            cid = r["chunk_id"]
                            anch_ids.append(cid)
                            if cid not in chunk_data:
                                chunk_data[cid] = _qp._row_to_chunk_data(r, cid)
                        all_contribs += _make_rrf_contribs(
                            anch_ids, "bm25", 300, RRF_K, eff_lane_bm25, _PRIMARY_Q_WEIGHT
                        )
                        # Re-fuse with anchor contributions
                        rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)
                        # Rebuild merged
                        merged = {}
                        for cid, score in rrf_scores.items():
                            if cid in chunk_data:
                                merged[cid] = {**chunk_data[cid], "hybrid_score": score}
                        if country_filter:
                            merged, country_pass = _qp._apply_country_filter(merged, country_source_ids)
                        # Re-check pre-gate
                        a_filtered_rrf = (
                            {cid: s for cid, s in rrf_scores.items() if cid in merged} if country_filter else rrf_scores
                        )
                        a_sorted = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
                        gate3 = _qp._evidence_pre_gate(
                            a_filtered_rrf,
                            primary_bm25_ids,
                            primary_vec_ids,
                            a_sorted,
                            top_rrf_threshold=profile["pre_gate_threshold"],
                            chunk_data=chunk_data,
                        )
                        if not gate3["insufficient"]:
                            gate = gate3
                            corrective_succeeded = True
                            log.info("anchor_rescue: SUCCEEDED — continuing with merged results")
                        else:
                            log.info("anchor_rescue: still insufficient after anchor corrective")

            if not corrective_succeeded:
                return EvidencePack(
                    sources=[],
                    chunks=[],
                    diagnostics={
                        "insufficient_evidence": True,
                        "gate_reason": gate["reason"],
                        "gate_signals": gate["signals"],
                        "query_variants": len(query_variants),
                        "corrective_attempted": bool(
                            corrective_query and corrective_query.strip().lower() != query.strip().lower()
                        ),
                    },
                )

        # ── Place 2: Anchor post-gate quality check (legal_provision with article refs) ──
        legal_anchor_result = {"applicable": False, "refs_found": [], "refs_missing": [], "anchor_found": True}
        legal_anchor_corrective = False
        if query_type == "legal_provision":
            sorted_for_anchor = sorted(merged.values(), key=lambda x: -x["hybrid_score"])
            legal_anchor_result = _qp._has_legal_anchor(query, sorted_for_anchor, con, top_k=10)
            if legal_anchor_result["applicable"] and not legal_anchor_result["anchor_found"]:
                # Missing anchor: run targeted BM25 corrective for missing refs
                missed_refs = legal_anchor_result["refs_missing"]
                anchor_instrument = full_constraints.get("instrument")
                anchor_q = _qp._build_anchor_corrective_query(anchor_instrument, missed_refs)
                anchor_fts = _sanitize_fts_query(anchor_q)
                log.info("anchor_postgate: missing refs=%s, corrective query=%s", missed_refs, anchor_q[:80])
                try:
                    a2_rows = con.execute(
                        """SELECT s.source_id, s.title, s.canonical_url,
                                  c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country,
                           s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries,
                           s.authorship_role, s.policy_expression_type, s.nation_position_strength,
                           s.nation_position_confidence, s.evidence_class, s.is_policy_attributable,
                           s.effective_date, s.supersedes_source_id, s.policy_state
                           FROM chunks_fts f
                           JOIN chunks c ON c.rowid = f.rowid
                           JOIN sources s ON s.source_id = c.source_id
                           WHERE chunks_fts MATCH ?
                           ORDER BY bm25(chunks_fts)
                           LIMIT ?""",
                        (anchor_fts, fetch_k),
                    ).fetchall()
                except Exception as e:
                    log.warning("Corrective anchor BM25 query failed: %s", e)
                    a2_rows = []

                if a2_rows:
                    a2_ids: list[str] = []
                    for r in a2_rows:
                        cid = r["chunk_id"]
                        a2_ids.append(cid)
                        if cid not in chunk_data:
                            chunk_data[cid] = _qp._row_to_chunk_data(r, cid)
                    all_contribs += _make_rrf_contribs(a2_ids, "bm25", 400, RRF_K, eff_lane_bm25, _PRIMARY_Q_WEIGHT)
                    # Re-fuse with post-gate anchor contributions
                    rrf_scores, contrib_trace, n_rrf_capped = _fuse_bounded_weighted_rrf(all_contribs, max_lists)
                    # Rebuild merged
                    merged = {}
                    for cid, score in rrf_scores.items():
                        if cid in chunk_data:
                            merged[cid] = {**chunk_data[cid], "hybrid_score": score}
                    if country_filter:
                        merged, country_pass = _qp._apply_country_filter(merged, country_source_ids)
                    legal_anchor_corrective = True
                    log.info("anchor_postgate: added %d corrective chunks", len(a2_rows))

        # ── Parent-child expansion: windowed context (heading + best child +/- 2 siblings) ──
        SIBLING_WINDOW = 2  # chunks either side of the best hit

        parent_best: dict[str, dict] = {}
        parent_best_child: dict[str, str] = {}
        for cid, entry in merged.items():
            pid = entry.get("parent_chunk_id") or cid
            if pid not in parent_best or entry["hybrid_score"] > parent_best[pid]["hybrid_score"]:
                parent_best[pid] = {**entry, "_parent_id": pid}
                parent_best_child[pid] = cid

        pids_to_fetch = list(parent_best.keys())
        if pids_to_fetch:
            ph = ",".join("?" for _ in pids_to_fetch)
            try:
                # ── Step 1: fetch heading/section_path from parent_chunks ──
                p_rows = con.execute(
                    f"SELECT chunk_id, section_path, heading FROM parent_chunks WHERE chunk_id IN ({ph})",
                    pids_to_fetch,
                ).fetchall()
                p_meta = {r["chunk_id"]: r for r in p_rows}

                # ── Step 2: fetch all sibling chunks ordered by ordinal_in_section ──
                sib_rows = con.execute(
                    f"""SELECT chunk_id, text, ordinal_in_section, parent_chunk_id
                        FROM chunks WHERE parent_chunk_id IN ({ph})
                        ORDER BY parent_chunk_id, ordinal_in_section""",
                    pids_to_fetch,
                ).fetchall()

                # Group siblings by parent
                siblings_by_parent: dict[str, list] = {}
                for row in sib_rows:
                    pid_key = row["parent_chunk_id"]
                    siblings_by_parent.setdefault(pid_key, []).append(row)

                for pid, entry in parent_best.items():
                    # Get heading from parent metadata
                    pmeta = p_meta.get(pid)
                    if pmeta:
                        entry["section_path"] = pmeta["section_path"] or None
                        entry["heading"] = pmeta["heading"] or None

                    sibs = siblings_by_parent.get(pid, [])
                    best_child_id = parent_best_child.get(pid)

                    # Get best child text for conditional expansion check
                    best_child_text = ""
                    if best_child_id:
                        best_child_data = chunk_data.get(best_child_id, {})
                        best_child_text = best_child_data.get("text", "")

                    # Conditional expansion: only expand if chunk has unresolved references
                    windowed = False
                    if sibs and best_child_id and _qp._needs_expansion(best_child_text):
                        has_ordinals = any(r["ordinal_in_section"] is not None for r in sibs)
                        if has_ordinals:
                            sibs_sorted = sorted(sibs, key=lambda r: (r["ordinal_in_section"] or 0))
                            idx = next((i for i, r in enumerate(sibs_sorted) if r["chunk_id"] == best_child_id), None)
                            if idx is not None:
                                lo = max(0, idx - SIBLING_WINDOW)
                                hi = min(len(sibs_sorted), idx + SIBLING_WINDOW + 1)
                                window = sibs_sorted[lo:hi]
                                texts = [sanitize_chunk(r["text"]) for r in window if r["text"]]
                                texts = [t for t in texts if t]
                                if texts:
                                    heading_prefix = f"[{entry['heading']}]\n" if entry.get("heading") else ""
                                    entry["text"] = heading_prefix + " [...] ".join(texts)
                                    entry["chunk_id"] = pid
                                    windowed = True
                    elif sibs and best_child_id and not _qp._needs_expansion(best_child_text):
                        heading_prefix = f"[{entry['heading']}]\n" if entry.get("heading") else ""
                        entry["text"] = heading_prefix + best_child_text
                        windowed = True

                    if not windowed:
                        full_p_rows = con.execute(
                            "SELECT chunk_id, text FROM parent_chunks WHERE chunk_id = ?", (pid,)
                        ).fetchall()
                        if full_p_rows:
                            row = full_p_rows[0]
                            entry["text"] = row["text"]
                            entry["chunk_id"] = pid

            except Exception as _pc_err:
                log.warning("Parent-child expansion failed (non-fatal): %s", _pc_err)

        # Replace merged with parent-level entries
        merged = {}
        for entry in parent_best.values():
            entry.pop("_parent_id", None)
            entry.pop("parent_chunk_id", None)
            merged[entry["chunk_id"]] = entry

    except (sqlite3.Error, OSError, TimeoutError, ConnectionError, RuntimeError) as e:
        # Expected infrastructure failures — degrade gracefully
        log.warning("curated_retrieve infrastructure error: %s", e)
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated_error": str(e)})
    except Exception as e:
        # Unexpected bugs (KeyError, TypeError, etc.) — fail loudly in dev/test,
        # degrade in production to keep the app up
        log.error("curated_retrieve unexpected error (likely a bug): %s: %s", type(e).__name__, e, exc_info=True)
        if os.environ.get("TESTING"):
            raise  # Let tests catch real bugs instead of hiding them
        return EvidencePack(sources=[], chunks=[], diagnostics={"curated_error": f"BUG: {type(e).__name__}: {e}"})

    # Sort by hybrid score descending
    sorted_results = sorted(merged.values(), key=lambda x: x["hybrid_score"], reverse=True)

    # ── Build source authority metadata for the reranker (treaty exception) ──
    _source_authority_meta: dict[str, dict] = {}
    _final_sids = {r["source_id"] for r in sorted_results}
    if _final_sids:
        try:
            _sa_ph = ",".join("?" for _ in _final_sids)
            _sa_rows = con.execute(
                f"SELECT source_id, authority_tier, doc_type FROM sources WHERE source_id IN ({_sa_ph})",
                list(_final_sids),
            ).fetchall()
            for _sa_r in _sa_rows:
                _source_authority_meta[_sa_r["source_id"]] = {
                    "authority_tier": _sa_r["authority_tier"],
                    "doc_type": (_sa_r["doc_type"] or "").lower().strip(),
                }
        except Exception:
            pass  # graceful degradation — reranker just won't use treaty exception

    # Source diversity: pre-rerank cap allows a broad candidate pool
    MAX_PER_SOURCE = profile.get("pre_rerank_max_per_src", profile.get("max_per_source", 4))
    source_counts: dict[str, int] = defaultdict(int)
    sources_map: dict[str, Source] = {}
    chunks: list[Chunk] = []
    seen_chunks: set[str] = set()

    for r in sorted_results:
        if len(chunks) >= effective_k:
            break
        sid = r["source_id"]
        cid = r["chunk_id"]
        if cid in seen_chunks:
            continue
        if source_counts[sid] >= MAX_PER_SOURCE:
            continue

        # Sanitize chunk text coming out of the DB
        clean_text = sanitize_chunk(r["text"])
        if not clean_text or len(clean_text) < 20 or is_garbled(clean_text):
            continue

        seen_chunks.add(cid)
        source_counts[sid] += 1
        _pub_year = r.get("published_year")
        _pub_date = f"{_pub_year}-07-01" if _pub_year else None
        _fetched = r.get("fetched_at")
        sources_map.setdefault(
            sid,
            Source(
                source_id=sid,
                title=r["title"],
                canonical_url=r["canonical_url"],
                tier="curated",
                publish_date=_pub_date,
                fetched_at=_fetched,
                source_perspective=r.get("source_perspective") or "unknown",
                source_country=r.get("country"),
                published_year=_pub_year,
                publisher_country=r.get("publisher_country"),
                publisher_entity=r.get("publisher_entity"),
                publisher_type=r.get("publisher_type"),
                subject_countries=r.get("subject_countries"),
                authorship_role=r.get("authorship_role"),
                policy_expression_type=r.get("policy_expression_type"),
                nation_position_strength=r.get("nation_position_strength"),
                nation_position_confidence=r.get("nation_position_confidence"),
                evidence_class=r.get("evidence_class"),
                is_policy_attributable=bool(r.get("is_policy_attributable")),
                authority_sub_tier=derive_authority_sub_tier(
                    r.get("authority_tier"),
                    r.get("policy_expression_type"),
                ),
                effective_date=r.get("effective_date"),
                supersedes_source_id=r.get("supersedes_source_id"),
                policy_state=r.get("policy_state"),
            ),
        )
        try:
            loc = json.loads(r["location"]) if r["location"] else {"type": "html"}
        except (ValueError, json.JSONDecodeError):
            loc = {"type": "html"}
        chunks.append(
            Chunk(
                source_id=sid,
                chunk_id=cid,
                text=clean_text,
                location=loc,
                section_path=r.get("section_path"),
                heading=r.get("heading"),
            )
        )

    retrieval_mode = "multi_query_rrf" if has_embeddings else "multi_query_bm25"

    top5 = sorted_results[:5]
    top5_info = [
        {
            "chunk_id": r["chunk_id"],
            "source_id": r["source_id"],
            "score": round(r["hybrid_score"], 4),
            "title": r["title"][:50],
        }
        for r in top5
    ]
    source_contrib = {sid: cnt for sid, cnt in source_counts.items() if cnt > 0}
    primary_expansion = _expand_query(query)
    expansion_terms = primary_expansion[len(query) :].strip() if primary_expansion != query else ""

    log.info(
        "curated_retrieve [%s/%s/%s] | query=%r | variants=%d bm25=%d vec=%d final=%d sources=%d | "
        "gate=%s | hyde=%s | top5=%s",
        retrieval_mode,
        qu_mode,
        query_type,
        query[:80],
        len(query_variants),
        total_bm25_hits,
        total_vec_hits,
        len(chunks),
        len(sources_map),
        gate["reason"],
        "yes" if hyde_doc else "no",
        top5_info,
    )

    return EvidencePack(
        sources=list(sources_map.values()),
        chunks=chunks,
        diagnostics={
            "curated_hits": total_bm25_hits,
            "curated_vec_hits": total_vec_hits,
            "curated_final": len(chunks),
            "curated_sources": len(sources_map),
            "retrieval_mode": retrieval_mode,
            "query_understanding": qu_mode,
            "query_type": query_type,
            "type_confidence": type_confidence,
            "instrument_detected": query_constraints.get("instrument"),
            "instrument_hard_filter": instrument_hard_filter,
            "instrument_hard_filter_reason": instrument_hard_filter_reason,
            "doc_type_boosted": doc_type_boosted,
            "authority_boosted": authority_boosted,
            "perspective_boosted": perspective_boosted,
            "authority_floor": round(_authority_floor, 6),
            "authority_floor_dropped": authority_floor_dropped,
            "authority_multiplier_counts": authority_multiplier_counts,
            "authority_multiplier_examples": authority_examples,
            "authority_first_mode": authority_first_mode,
            "authority_first_pass": authority_first_pass,
            "authority_first_reason": authority_first_reason,
            "query_constraints": query_constraints,
            "hyde_used": bool(hyde_doc),
            "hyde_available": bool(hyde_doc),
            "hyde_len": len(hyde_doc) if hyde_doc else 0,
            "hyde_llm_len": hyde_llm_len,
            "hyde_fallback_used": hyde_fallback_used,
            "hyde_fallback_reason": hyde_fallback_reason,
            "hyde_status": (
                "llm" if (hyde_doc and not hyde_fallback_used) else "fallback" if hyde_fallback_used else "unavailable"
            ),
            "sub_queries_fallback_used": sub_queries_fallback_used,
            "hyde_drift_detected": hyde_drift_detected,
            "hyde_drift_entities": hyde_drift_entities,
            "rrf_lane_weights": {"bm25": eff_lane_bm25, "vec": eff_lane_vec},
            "rrf_query_weights": {"primary": _PRIMARY_Q_WEIGHT, "sub": eff_sub_q_weight},
            "rrf_weights_origin": _rrf_weights_origin,
            "rrf_max_lists_per_chunk": max_lists,
            "rrf_chunks_capped": n_rrf_capped,
            "rrf_contrib_count_primary": (_n_primary := sum(1 for c in all_contribs if c.q_idx < 100)),
            "rrf_contrib_count_dual_profile": sum(1 for c in all_contribs if 100 <= c.q_idx < 200),
            "rrf_contrib_count_corrective": (_n_corrective := sum(1 for c in all_contribs if c.q_idx >= 200)),
            "rrf_corrective_dominance_risk": _n_primary > 0 and _n_corrective / _n_primary > 2.0,
            "rrf_top_contribs": _summarize_rrf_diagnostics(contrib_trace, rrf_scores, topn=5),
            "query_variants": len(query_variants),
            "expansion_terms": expansion_terms[:200] if expansion_terms else "",
            "top_chunks": top5_info,
            "source_contribution": source_contrib,
            "gate_reason": gate["reason"],
            "gate_signals": gate["signals"],
            "gate_score_distribution": gate.get("score_distribution", {}),
            "gate_quality": _qp._gate_quality_assessment(gate, query_type),
            "country_filter_pass": country_pass,
            "vector_pre_filter": bool(_vec_filter_source_ids),
            "vector_pre_filter_sources": len(_vec_filter_source_ids) if _vec_filter_source_ids else 0,
            "dual_profile_used": dual_profile_used,
            "secondary_type": secondary_type,
            "secondary_added_candidates": secondary_added_candidates,
            "secondary_weight": _qp._SECONDARY_RRF_WEIGHT if dual_profile_used else None,
            "legal_anchor_applicable": legal_anchor_result.get("applicable", False),
            "legal_anchor_found": legal_anchor_result.get("anchor_found", True),
            "legal_anchor_refs_found": legal_anchor_result.get("refs_found", []),
            "legal_anchor_refs_missing": legal_anchor_result.get("refs_missing", []),
            "legal_anchor_anchor_chunk_ids": legal_anchor_result.get("anchor_chunk_ids", []),
            "legal_anchor_corrective": legal_anchor_corrective,
            "idf_info": idf_info_primary,
            "expansion_info": expansion_info_primary,
            "pre_rerank_max_per_src": MAX_PER_SOURCE,
            "post_rerank_max_per_src": profile.get("post_rerank_max_per_src", profile.get("max_per_source", 4)),
            "source_authority_meta": _source_authority_meta,
        },
    )
