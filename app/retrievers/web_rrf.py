"""
Bounded weighted RRF fusion for multi-query web search results.

Mirrors the curated retrieval pipeline's multi-query RRF approach but
adapted for web results: single "web" lane (no BM25/vector split),
source-level fusion identity, one representative chunk per fused source.

Fusion identity uses ``source_id`` (stable document identity) so the same
article recovered by different sub-queries is recognized as agreement even
when chunk_ids differ.  Fallback: canonical URL → normalized raw URL.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from app.config import RRF_K as WEB_RRF_K  # single source of truth
from app.evidence import Chunk, Source

log = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────

WEB_PRIMARY_WEIGHT = 1.0
WEB_SUB_WEIGHT = 0.35
WEB_MAX_LISTS = 3  # max contributions per source (bounded fusion)


@dataclass(frozen=True, slots=True)
class WebRRFContribution:
    """One query-branch contribution to a source's fused score."""

    source_id: str
    q_idx: int  # 0=primary, 1..n=sub-queries
    rank: int  # 0-based position in that query's scored result list
    weight: float  # query_weight (primary=1.0, sub=0.35)
    raw: float  # 1 / (K + rank + 1)
    contrib: float  # weight * raw


# ── Helpers ────────────────────────────────────────────────────────────


def _canonicalize_source_id(source: Source) -> str:
    """Derive a stable identity for a web source.

    Priority: source_id → canonical_url → normalized raw URL.
    """
    if source.source_id:
        return source.source_id

    url = source.canonical_url or ""
    if url:
        try:
            parsed = urlparse(url)
            return f"W_{parsed.netloc}{parsed.path}".rstrip("/")
        except (ValueError, AttributeError):
            # urlparse is tolerant — but a non-string URL slips through here.
            # Fall through to the id-based identity fingerprint below.
            pass
    return f"W_{id(source)}"


def _best_chunk_for_source(
    chunks: list[Chunk],
    source_id: str,
    web_scores: dict[str, float],
) -> Chunk | None:
    """Select the highest-scored chunk belonging to a source."""
    candidates = [c for c in chunks if c.source_id == source_id]
    if not candidates:
        return None
    # Sort by _web_score if available on location metadata, else by original order
    candidates.sort(key=lambda c: web_scores.get(c.chunk_id, 0.0), reverse=True)
    return candidates[0]


# ── Main fusion ────────────────────────────────────────────────────────


@dataclass
class BranchResult:
    """Captures one query branch's results for fusion."""

    q_idx: int
    query: str
    ok: bool
    chunks: list[Chunk] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    error: str = ""
    # Per-chunk web scores (chunk_id → _web_score), used for representative selection
    chunk_scores: dict[str, float] = field(default_factory=dict)


def fuse_web_rrf(
    branches: list[BranchResult],
    max_lists_per_source: int = WEB_MAX_LISTS,
) -> tuple[list[Chunk], list[Source], dict[str, Any]]:
    """Fuse web results from multiple query branches using bounded weighted RRF.

    Fusion operates at **source/document level**: the same article recovered
    by different sub-queries counts as agreement.  One highest-ranked
    representative chunk is selected per fused source for the output list.

    Args:
        branches: Results from each query branch (successful or failed).
        max_lists_per_source: Max contributions kept per source.

    Returns:
        (ranked_chunks, deduped_sources, diagnostics)
    """
    successful = [b for b in branches if b.ok]

    # ── Per-branch diagnostics ──
    branch_diag = []
    for b in branches:
        entry: dict[str, Any] = {
            "q_idx": b.q_idx,
            "query": b.query[:120],
            "ok": b.ok,
        }
        if b.ok:
            entry["chunks"] = len(b.chunks)
            entry["sources"] = len(b.sources)
        else:
            entry["error"] = b.error[:200]
        branch_diag.append(entry)

    total_chunks_before = sum(len(b.chunks) for b in successful)
    total_sources_before_ids: set[str] = set()
    for b in successful:
        for s in b.sources:
            total_sources_before_ids.add(_canonicalize_source_id(s))

    if not successful:
        return (
            [],
            [],
            {
                "web_rrf_queries": len(branches),
                "web_rrf_sources_before": 0,
                "web_rrf_sources_after": 0,
                "web_rrf_chunks_before": 0,
                "web_rrf_chunks_after": 0,
                "web_rrf_multi_query_sources": 0,
                "web_rrf_capped": 0,
                "web_query_branches": branch_diag,
                "web_rrf_agreement_top5": {},
            },
        )

    # ── Single-branch passthrough ──
    if len(successful) == 1:
        b = successful[0]
        # Dedup chunks by source: one representative per source
        seen_sources: set[str] = set()
        out_chunks: list[Chunk] = []
        out_sources_map: dict[str, Source] = {}
        all_chunk_scores: dict[str, float] = b.chunk_scores

        for s in b.sources:
            sid = _canonicalize_source_id(s)
            out_sources_map[sid] = s

        # Sort chunks by score descending, pick one per source
        sorted_chunks = sorted(
            b.chunks,
            key=lambda c: all_chunk_scores.get(c.chunk_id, 0.0),
            reverse=True,
        )
        for c in sorted_chunks:
            sid = _canonicalize_source_id(
                out_sources_map.get(
                    c.source_id,
                    Source(
                        source_id=c.source_id, title="", canonical_url="", tier="web"
                    ),
                )
            )
            if sid not in seen_sources:
                seen_sources.add(sid)
                # Attach metadata
                c.location = dict(c.location) if c.location else {}
                c.location["web_query_ids"] = [b.q_idx]
                c.location["web_query_count"] = 1
                c.location["web_fused_score"] = all_chunk_scores.get(c.chunk_id, 0.0)
                out_chunks.append(c)

        return (
            out_chunks,
            list(out_sources_map.values()),
            {
                "web_rrf_queries": len(branches),
                "web_rrf_sources_before": len(total_sources_before_ids),
                "web_rrf_sources_after": len(out_sources_map),
                "web_rrf_chunks_before": total_chunks_before,
                "web_rrf_chunks_after": len(out_chunks),
                "web_rrf_multi_query_sources": 0,
                "web_rrf_capped": 0,
                "web_query_branches": branch_diag,
                "web_rrf_agreement_top5": {},
            },
        )

    # ── Multi-branch RRF fusion ──

    # 1. Build source-level contributions
    #    Each branch's sources are ranked by their best chunk's _web_score
    all_contribs: list[WebRRFContribution] = []
    # Track all sources and chunks across branches
    source_registry: dict[str, Source] = {}  # canonical_id → Source
    source_chunks: dict[
        str, list[tuple[Chunk, float]]
    ] = {}  # canonical_id → [(chunk, score)]
    source_branch_queries: dict[str, list[int]] = {}  # canonical_id → [q_idx, ...]

    for b in successful:
        # Build source_id → canonical mapping for this branch
        branch_source_map: dict[str, str] = {}  # original source_id → canonical_id
        for s in b.sources:
            cid = _canonicalize_source_id(s)
            branch_source_map[s.source_id] = cid
            if cid not in source_registry:
                source_registry[cid] = s

        # Group chunks by canonical source, track best score per source
        source_best_score: dict[str, float] = {}
        for c in b.chunks:
            cid = branch_source_map.get(c.source_id, c.source_id)
            score = b.chunk_scores.get(c.chunk_id, 0.0)
            if cid not in source_chunks:
                source_chunks[cid] = []
            source_chunks[cid].append((c, score))
            if cid not in source_best_score or score > source_best_score[cid]:
                source_best_score[cid] = score

            # Track which branches found this source
            if cid not in source_branch_queries:
                source_branch_queries[cid] = []
            if b.q_idx not in source_branch_queries[cid]:
                source_branch_queries[cid].append(b.q_idx)

        # Rank sources within this branch by best chunk score → assign rank
        ranked_sources = sorted(
            source_best_score.items(), key=lambda x: x[1], reverse=True
        )
        q_weight = WEB_PRIMARY_WEIGHT if b.q_idx == 0 else WEB_SUB_WEIGHT

        for rank, (cid, _score) in enumerate(ranked_sources):
            raw = 1.0 / (WEB_RRF_K + rank + 1)
            all_contribs.append(
                WebRRFContribution(
                    source_id=cid,
                    q_idx=b.q_idx,
                    rank=rank,
                    weight=q_weight,
                    raw=raw,
                    contrib=q_weight * raw,
                )
            )

    # 2. Bounded fusion: keep top N contributions per source
    from collections import defaultdict

    by_source: dict[str, list[WebRRFContribution]] = defaultdict(list)
    for c in all_contribs:
        by_source[c.source_id].append(c)

    fused_scores: dict[str, float] = {}
    n_capped = 0
    for cid, clist in by_source.items():
        clist_sorted = sorted(clist, key=lambda x: x.contrib, reverse=True)
        if len(clist_sorted) > max_lists_per_source:
            n_capped += 1
        top = clist_sorted[:max_lists_per_source]
        fused_scores[cid] = sum(x.contrib for x in top)

    # 3. Rank sources by fused score, select one representative chunk per source
    ranked_source_ids = sorted(
        fused_scores.keys(), key=lambda x: fused_scores[x], reverse=True
    )

    out_chunks: list[Chunk] = []
    out_sources: list[Source] = []
    all_contributing_chunk_ids: dict[str, list[str]] = {}  # canonical_id → [chunk_ids]

    for cid in ranked_source_ids:
        # Select representative chunk (highest scored across all branches)
        chunk_candidates = source_chunks.get(cid, [])
        if not chunk_candidates:
            continue

        chunk_candidates.sort(key=lambda x: x[1], reverse=True)
        representative = chunk_candidates[0][0]

        # Collect all contributing chunk_ids for diagnostics
        all_contributing_chunk_ids[cid] = list(
            {c.chunk_id for c, _ in chunk_candidates}
        )

        # Attach fusion metadata to chunk
        representative.location = (
            dict(representative.location) if representative.location else {}
        )
        query_ids = sorted(source_branch_queries.get(cid, []))
        representative.location["web_query_ids"] = query_ids
        representative.location["web_query_count"] = len(query_ids)
        representative.location["web_fused_score"] = round(fused_scores[cid], 6)

        out_chunks.append(representative)

        if cid in source_registry:
            out_sources.append(source_registry[cid])

    # 4. Build agreement diagnostics (top 5 by query count, then fused score)
    multi_query_sources = {
        cid: ids for cid, ids in source_branch_queries.items() if len(ids) > 1
    }
    agreement_top5_items = sorted(
        multi_query_sources.items(),
        key=lambda x: (len(x[1]), fused_scores.get(x[0], 0.0)),
        reverse=True,
    )[:5]
    agreement_top5 = {
        cid: {
            "matched_subqueries": len(qids),
            "matched_query_ids": sorted(qids),
            "fused_score": round(fused_scores.get(cid, 0.0), 6),
            "contributing_chunk_ids": all_contributing_chunk_ids.get(cid, []),
        }
        for cid, qids in agreement_top5_items
    }

    diagnostics: dict[str, Any] = {
        "web_rrf_queries": len(branches),
        "web_rrf_sources_before": len(total_sources_before_ids),
        "web_rrf_sources_after": len(out_sources),
        "web_rrf_chunks_before": total_chunks_before,
        "web_rrf_chunks_after": len(out_chunks),
        "web_rrf_multi_query_sources": len(multi_query_sources),
        "web_rrf_capped": n_capped,
        "web_query_branches": branch_diag,
        "web_rrf_agreement_top5": agreement_top5,
    }

    log.info(
        "web_rrf: %d branches → %d sources fused (%d multi-query, %d capped) → %d representative chunks",
        len(successful),
        len(out_sources),
        len(multi_query_sources),
        n_capped,
        len(out_chunks),
    )

    return out_chunks, out_sources, diagnostics
