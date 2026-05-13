"""Shared retrieval helpers — DRY patterns extracted from curated_sqlite.py.

These helpers encapsulate the repeated BM25 fetch, RRF re-fusion, authority
multiplier application, and Source/Chunk result-building patterns that appear
multiple times inside ``curated_retrieve()``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import defaultdict
from typing import TYPE_CHECKING

from app.evidence import Source, Chunk, derive_authority_sub_tier
from app.text_utils import sanitize_chunk, is_garbled
from app.retrievers.rrf_fusion import (
    RRFContribution,
    _fuse_bounded_weighted_rrf,
)
from app.retrievers.query_pipeline import (
    _FTS_SOURCE_SELECT_COLS,
    _SOURCE_SELECT_COLS,
    _row_to_chunk_data,
)

if TYPE_CHECKING:
    pass

log = logging.getLogger(__name__)


# ── BM25 fetch ──────────────────────────────────────────────────────────────


def _bm25_query(con: sqlite3.Connection, fts_query: str, fetch_k: int) -> list:
    """Execute a BM25 FTS query against chunks_fts and return rows."""
    return con.execute(
        f"""SELECT {_FTS_SOURCE_SELECT_COLS}
            FROM chunks_fts f
            JOIN chunks c ON c.rowid = f.rowid
            JOIN sources s ON s.source_id = c.source_id
            WHERE chunks_fts MATCH ?
            ORDER BY bm25(chunks_fts)
            LIMIT ?""",
        (fts_query, fetch_k),
    ).fetchall()


def _collect_bm25_results(
    rows: list,
    chunk_data: dict[str, dict],
) -> list[str]:
    """Extract chunk IDs from BM25 rows and populate *chunk_data* in-place."""
    chunk_ids: list[str] = []
    for r in rows:
        cid = r["chunk_id"]
        chunk_ids.append(cid)
        if cid not in chunk_data:
            chunk_data[cid] = _row_to_chunk_data(r, cid)
    return chunk_ids


# ── Batch-fetch missing chunk data ──────────────────────────────────────────


def _batch_fetch_missing(
    con: sqlite3.Connection,
    all_contribs: list[RRFContribution],
    chunk_data: dict[str, dict],
) -> None:
    """Fetch chunk_data for any contribution chunk IDs not already loaded."""
    all_cids = {c.chunk_id for c in all_contribs}
    missing = [cid for cid in all_cids if cid not in chunk_data]
    if not missing:
        return
    ph = ",".join("?" for _ in missing)
    rows = con.execute(
        f"""SELECT {_SOURCE_SELECT_COLS}
            FROM chunks c JOIN sources s ON s.source_id = c.source_id
            WHERE c.chunk_id IN ({ph})""",
        missing,
    ).fetchall()
    for row in rows:
        cid = row["chunk_id"]
        chunk_data[cid] = _row_to_chunk_data(row, cid)


# ── RRF re-fusion + merged rebuild ──────────────────────────────────────────


def _fuse_rebuild(
    all_contribs: list[RRFContribution],
    max_lists: int,
    chunk_data: dict[str, dict],
) -> tuple[dict[str, float], dict[str, list], int, dict[str, dict]]:
    """Re-fuse RRF contributions and rebuild the merged dict.

    Returns (rrf_scores, contrib_trace, n_rrf_capped, merged).
    """
    rrf_scores, contrib_trace, n_capped = _fuse_bounded_weighted_rrf(
        all_contribs,
        max_lists,
    )
    merged: dict[str, dict] = {}
    for cid, score in rrf_scores.items():
        if cid in chunk_data:
            merged[cid] = {**chunk_data[cid], "hybrid_score": score}
    return rrf_scores, contrib_trace, n_capped, merged


# ── Authority multiplier application ────────────────────────────────────────


def _apply_authority_multipliers(
    merged: dict[str, dict],
    *,
    tier1_source_ids: set[str],
    tier2_source_ids: set[str],
    doc_type_source_ids: set[str],
    expr_type_source_ids: set[str],
    nation_authored_ids: set[str],
    floor: float,
    tier1_mult: float,
    tier2_mult: float,
    doc_type_mult: float,
    expr_type_mult: float,
    op_mult: float,
) -> tuple[dict[str, int], list[dict], int]:
    """Apply conditional authority multipliers to *merged* in-place.

    Returns (counts_dict, top3_examples, floor_dropped_count).
    """
    counts: dict[str, int] = {
        "tier1": 0,
        "tier2": 0,
        "tier3": 0,
        "doc_type": 0,
        "expression_type": 0,
        "perspective": 0,
        "below_floor": 0,
    }
    examples: list[dict] = []
    floor_dropped = 0

    # Collect below-floor chunk IDs for removal after iteration
    _below_floor_ids: list[str] = []
    for cid, entry in merged.items():
        base_score = entry["hybrid_score"]
        if base_score < floor:
            counts["below_floor"] += 1
            floor_dropped += 1
            _below_floor_ids.append(cid)
            continue

        sid = entry["source_id"]
        multiplier = 1.0

        if sid in tier1_source_ids:
            multiplier *= tier1_mult
            counts["tier1"] += 1
        elif sid in tier2_source_ids:
            multiplier *= tier2_mult
            counts["tier2"] += 1
        else:
            counts["tier3"] += 1

        if doc_type_source_ids and sid in doc_type_source_ids:
            multiplier *= doc_type_mult
            counts["doc_type"] += 1

        if expr_type_source_ids and sid in expr_type_source_ids:
            multiplier *= expr_type_mult
            counts["expression_type"] += 1

        if nation_authored_ids and sid in nation_authored_ids:
            multiplier *= op_mult
            counts["perspective"] += 1

        entry["hybrid_score"] = base_score * multiplier

        if multiplier > 1.0 and len(examples) < 10:
            examples.append(
                {
                    "chunk_id": cid,
                    "base": round(base_score, 6),
                    "multiplier": round(multiplier, 4),
                    "post": round(base_score * multiplier, 6),
                    "components": {
                        "tier": round(
                            (
                                tier1_mult
                                if sid in tier1_source_ids
                                else (tier2_mult if sid in tier2_source_ids else 1.0)
                            ),
                            2,
                        ),
                        "doc_type": round(
                            doc_type_mult if sid in doc_type_source_ids else 1.0,
                            2,
                        ),
                        "expression_type": round(
                            expr_type_mult if sid in expr_type_source_ids else 1.0,
                            2,
                        ),
                        "perspective": round(
                            op_mult if sid in nation_authored_ids else 1.0,
                            2,
                        ),
                    },
                }
            )

    # Hard gate: remove below-floor chunks so they can't occupy top-k slots
    for cid in _below_floor_ids:
        del merged[cid]

    examples.sort(key=lambda x: x["base"], reverse=True)
    examples = examples[:3]
    return counts, examples, floor_dropped


# ── Result pack builder ─────────────────────────────────────────────────────


def _build_result_pack(
    sorted_results: list[dict],
    effective_k: int,
    profile: dict,
    con: sqlite3.Connection,
) -> tuple[dict[str, Source], list[Chunk], dict[str, dict]]:
    """Build Source map, Chunk list, and source_authority_meta from sorted results.

    Returns (sources_map, chunks, source_authority_meta).
    """
    MAX_PER_SOURCE = profile.get(
        "pre_rerank_max_per_src",
        profile.get("max_per_source", 4),
    )
    source_counts: dict[str, int] = defaultdict(int)
    sources_map: dict[str, Source] = {}
    chunks: list[Chunk] = []
    seen_chunks: set[str] = set()

    for r in sorted_results:
        if len(chunks) >= effective_k:
            break
        sid = r.get("source_id", "")
        cid = r.get("chunk_id", "")
        if not sid or not cid:
            continue
        if cid in seen_chunks:
            continue
        if source_counts[sid] >= MAX_PER_SOURCE:
            continue

        clean_text = sanitize_chunk(r.get("text", ""))
        if not clean_text or len(clean_text) < 20 or is_garbled(clean_text):
            continue

        seen_chunks.add(cid)
        source_counts[sid] += 1
        _pub_year = r.get("published_year")
        _pub_date = f"{_pub_year}-07-01" if _pub_year else None
        _fetched = r.get("fetched_at")

        # ── Runtime classification sanity check ──
        # Prevent analytical papers from inheriting official_primary /
        # treaty_text / legal_instrument classifications that inflate authority.
        _r_perspective = r.get("source_perspective") or "unknown"
        _r_pet = r.get("policy_expression_type")
        _r_doc_type = (r.get("doc_type") or "").lower().strip()
        _r_pub_type = (r.get("publisher_type") or "").lower().strip()
        _r_title = (r.get("title") or "").lower()

        _ANALYTICAL_SIGNALS = (
            "analysis",
            "report",
            "assessment",
            "commentary",
            "review",
            "study",
            "paper",
            "brief",
        )
        _ANALYTICAL_PUB_TYPES = ("think_tank", "academic", "media", "opinion", "ngo")
        _is_likely_analytical = (
            _r_pub_type in _ANALYTICAL_PUB_TYPES
            or _r_doc_type in ("analysis", "report", "opinion", "commentary", "news")
            or any(sig in _r_title for sig in _ANALYTICAL_SIGNALS)
        )
        if _is_likely_analytical:
            if _r_perspective == "official_primary":
                _r_perspective = "analytical_secondary"
            if _r_pet in ("treaty_text", "legal_instrument", "official_policy_text"):
                _r_pet = "analysis"

        sources_map.setdefault(
            sid,
            Source(
                source_id=sid,
                title=r.get("title") or sid,
                canonical_url=r.get("canonical_url") or "",
                tier="curated",
                publish_date=_pub_date,
                fetched_at=_fetched,
                source_perspective=_r_perspective,
                source_country=r.get("country"),
                published_year=_pub_year,
                publisher_country=r.get("publisher_country"),
                publisher_entity=r.get("publisher_entity"),
                publisher_type=r.get("publisher_type"),
                subject_countries=r.get("subject_countries"),
                authorship_role=r.get("authorship_role"),
                policy_expression_type=_r_pet,
                nation_position_strength=r.get("nation_position_strength"),
                nation_position_confidence=r.get("nation_position_confidence"),
                evidence_class=r.get("evidence_class"),
                is_policy_attributable=bool(r.get("is_policy_attributable")),
                authority_sub_tier=derive_authority_sub_tier(
                    r.get("authority_tier"),
                    _r_pet,
                ),
                effective_date=r.get("effective_date"),
                supersedes_source_id=r.get("supersedes_source_id"),
                policy_state=r.get("policy_state"),
            ),
        )
        try:
            _loc_raw = r.get("location")
            loc = json.loads(_loc_raw) if _loc_raw else {"type": "html"}
        except (ValueError, json.JSONDecodeError, TypeError):
            loc = {"type": "html"}
        chunks.append(
            Chunk(
                source_id=sid,
                chunk_id=cid,
                text=clean_text,
                location=loc,
                section_path=r.get("section_path"),
                heading=r.get("heading"),
            ),
        )

    # Build source authority metadata for the reranker (treaty exception)
    source_authority_meta: dict[str, dict] = {}
    final_sids = {r["source_id"] for r in sorted_results}
    if final_sids:
        try:
            ph = ",".join("?" for _ in final_sids)
            rows = con.execute(
                f"SELECT source_id, authority_tier, doc_type FROM sources WHERE source_id IN ({ph})",
                list(final_sids),
            ).fetchall()
            for row in rows:
                source_authority_meta[row["source_id"]] = {
                    "authority_tier": row["authority_tier"],
                    "doc_type": (row["doc_type"] or "").lower().strip(),
                }
        except sqlite3.Error as exc:
            # Authority metadata is advisory — reranker falls back to default
            # tier handling if it's missing. But the retrieval pipeline just
            # ran fine, so an error here means the sources table is either
            # malformed or the schema has drifted.
            log.warning(
                "reranker authority-meta lookup failed (%s): %s",
                type(exc).__name__,
                exc,
            )

    return sources_map, chunks, source_authority_meta
