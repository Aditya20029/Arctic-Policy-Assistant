"""Bounded Weighted Reciprocal Rank Fusion (RRF).

Each retrieval list (BM25 or vector, per query variant) produces
contributions for each chunk it contains.  Fusion keeps only the best
N contributions per chunk (type-dependent), preventing ubiquitous-but-
weakly-relevant chunks from winning by appearing in many lists.
"""

import logging
import os
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

log = logging.getLogger(__name__)

# ── Type alias ──
Lane = Literal["bm25", "vec"]


@dataclass(frozen=True, slots=True)
class RRFContribution:
    """One retrieval-list contribution to a chunk's fused score."""

    chunk_id: str
    lane: Lane
    q_idx: int  # 0 = primary, 1..n = subqueries, 100+ = dual-profile, 200+ = corrective
    rank: int  # 0-based rank within the list
    weight: float  # lane_weight * query_weight
    raw: float  # 1 / (K + rank + 1)
    contrib: float  # weight * raw


# Sane bounds for fusion weights. Outside this range RRF math degenerates:
# very small values silently zero out a lane, very large values let one
# typo (LANE_WEIGHT_VEC_OVERRIDE=1e6) dominate the fusion and produce
# garbage rankings.
_LANE_WEIGHT_MIN = 0.1
_LANE_WEIGHT_MAX = 10.0


def _env_float(name: str) -> float | None:
    """Safely parse an env var as float. Returns None if unset or invalid."""
    raw = os.environ.get(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        log.warning("Invalid env override %s=%r (not a number), ignoring", name, raw)
        return None


def _clamped_env_float(name: str, default: float, lo: float, hi: float) -> float:
    """Read a numeric env override and clamp to [lo, hi].

    Returns ``default`` if unset or unparseable. Logs when clamping fires so
    a typo'd override is visible in startup logs instead of silently
    breaking retrieval ranking.
    """
    value = _env_float(name)
    if value is None:
        return default
    if value < lo or value > hi:
        clamped = max(lo, min(hi, value))
        log.warning(
            "Env override %s=%s out of bounds [%s, %s] — clamped to %s",
            name,
            value,
            lo,
            hi,
            clamped,
        )
        return clamped
    return value


# Lane weights — global defaults used as fallback when no profile weight is set.
# Per-profile weights in _QUERY_ROUTING_PROFILES take precedence (see below).
# Env var overrides take highest precedence (for eval sweeps via scripts/eval_ndcg.py).
_LANE_WEIGHT_BM25 = _clamped_env_float(
    "LANE_WEIGHT_BM25_OVERRIDE", 1.0, _LANE_WEIGHT_MIN, _LANE_WEIGHT_MAX
)
_LANE_WEIGHT_VEC = _clamped_env_float(
    "LANE_WEIGHT_VEC_OVERRIDE", 1.2, _LANE_WEIGHT_MIN, _LANE_WEIGHT_MAX
)

# Query weights (tuned via nDCG sweep — sub_weight=0.35 won on nDCG@5)
_PRIMARY_Q_WEIGHT = 1.0
_SUB_Q_WEIGHT = _clamped_env_float(
    "SUB_Q_WEIGHT_OVERRIDE", 0.35, 0.0, 5.0
)


# Per-chunk contribution cap by query type
_MAX_RRF_LISTS_BY_TYPE: dict[str, int] = {
    "factual": 2,
    "legal_provision": 3,
    "analytical": 3,
    "comparison": 4,
}
_DEFAULT_MAX_RRF_LISTS = 3


def _make_rrf_contribs(
    chunk_ids: list[str],
    lane: Lane,
    q_idx: int,
    rrf_k: int,
    lane_weight: float,
    query_weight: float,
    max_rank: int | None = None,
) -> list[RRFContribution]:
    """Convert a ranked list of chunk IDs into RRF contributions."""
    cutoff = len(chunk_ids) if max_rank is None else min(len(chunk_ids), max_rank)
    weight = lane_weight * query_weight
    return [
        RRFContribution(
            chunk_id=chunk_ids[rank],
            lane=lane,
            q_idx=q_idx,
            rank=rank,
            weight=weight,
            raw=1.0 / (rrf_k + rank + 1),
            contrib=weight / (rrf_k + rank + 1),
        )
        for rank in range(cutoff)
    ]


def _fuse_bounded_weighted_rrf(
    all_contribs: list[RRFContribution],
    max_lists_per_chunk: int,
) -> tuple[dict[str, float], dict[str, list[RRFContribution]], int]:
    """Fuse contributions keeping only the best N per chunk.

    Returns:
        (final_scores, kept_contribs, n_capped)
        - final_scores: chunk_id -> fused score
        - kept_contribs: chunk_id -> list of contributions actually used
        - n_capped: number of chunks that had contributions dropped
    """
    by_chunk: dict[str, list[RRFContribution]] = defaultdict(list)
    for c in all_contribs:
        by_chunk[c.chunk_id].append(c)

    final_scores: dict[str, float] = {}
    kept_contribs: dict[str, list[RRFContribution]] = {}
    n_capped = 0

    for cid, clist in by_chunk.items():
        clist_sorted = sorted(clist, key=lambda x: x.contrib, reverse=True)
        if len(clist_sorted) > max_lists_per_chunk:
            n_capped += 1
        top = clist_sorted[:max_lists_per_chunk]
        final_scores[cid] = sum(x.contrib for x in top)
        kept_contribs[cid] = top

    return final_scores, kept_contribs, n_capped


def _summarize_rrf_diagnostics(
    contrib_trace: dict[str, list[RRFContribution]],
    rrf_scores: dict[str, float],
    topn: int = 5,
) -> list[dict]:
    """Build human-readable diagnostics for the top-N ranked chunks."""
    ranked = sorted(rrf_scores.items(), key=lambda x: x[1], reverse=True)
    out: list[dict] = []
    for cid, score in ranked[:topn]:
        cs = contrib_trace.get(cid, [])
        out.append(
            {
                "chunk_id": cid,
                "score": round(score, 6),
                "n_contribs": len(cs),
                "contribs": [
                    {
                        "lane": c.lane,
                        "q_idx": c.q_idx,
                        "rank": c.rank,
                        "w": round(c.weight, 3),
                        "c": round(c.contrib, 6),
                    }
                    for c in cs
                ],
            }
        )
    return out
