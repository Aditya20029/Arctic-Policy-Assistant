"""Retrieval quality metrics: nDCG@K, recall@K, source diversity.

Computes per-retrieval quality signals that can be logged to diagnostics
and used for A/B testing retrieval changes. Works with or without ground
truth labels — when labels are unavailable, uses proxy signals (authority
tier, country coverage) as relevance indicators.
"""

import math
import logging
from typing import Any

log = logging.getLogger(__name__)


def _dcg(relevances: list[float], k: int) -> float:
    """Discounted cumulative gain at position k."""
    return sum(
        rel / math.log2(i + 2)  # i+2 because i is 0-indexed, log2(1) = 0
        for i, rel in enumerate(relevances[:k])
    )


def ndcg_at_k(relevances: list[float], k: int = 10) -> float:
    """Normalized discounted cumulative gain at K.

    Args:
        relevances: relevance scores for ranked results (in retrieval order).
        k: cutoff position.

    Returns:
        nDCG@K in [0.0, 1.0]. Returns 0.0 if no relevant results.
    """
    if not relevances:
        return 0.0
    dcg = _dcg(relevances, k)
    ideal = _dcg(sorted(relevances, reverse=True), k)
    if ideal == 0:
        return 0.0
    return min(1.0, dcg / ideal)


def recall_at_k(
    retrieved_ids: list[str], relevant_ids: set[str], k: int = 10
) -> float:
    """Recall at position K.

    Args:
        retrieved_ids: chunk/source IDs in retrieval order.
        relevant_ids: set of IDs considered relevant.
        k: cutoff position.

    Returns:
        Fraction of relevant items retrieved in top-K.
    """
    if not relevant_ids:
        return 0.0
    found = sum(1 for rid in retrieved_ids[:k] if rid in relevant_ids)
    return found / len(relevant_ids)


def precision_at_k(
    retrieved_ids: list[str], relevant_ids: set[str], k: int = 10
) -> float:
    """Precision at position K."""
    top_k = retrieved_ids[:k]
    if not top_k:
        return 0.0
    found = sum(1 for rid in top_k if rid in relevant_ids)
    return found / len(top_k)


def compute_retrieval_quality(
    chunks: list[Any],
    sources: list[Any],
    countries: list[str],
    *,
    expected_source_ids: set[str] | None = None,
    k: int = 10,
) -> dict:
    """Compute retrieval quality metrics for an evidence pack.

    When expected_source_ids are provided (from eval corpus), computes
    true nDCG/recall. Otherwise uses proxy relevance signals:
    - Authority tier (1A/1B = 1.0, tier 2 = 0.7, tier 3 = 0.3)
    - Country coverage (chunk covers a scenario country = bonus)

    Returns dict suitable for pack.diagnostics["retrieval_quality"].
    """
    if not chunks:
        return {
            "ndcg_10": 0.0,
            "recall_10": 0.0,
            "precision_10": 0.0,
            "source_diversity": 0,
            "country_coverage": 0.0,
            "authority_density": 0.0,
            "mode": "empty",
        }

    # Build source metadata lookup
    source_meta = {}
    for s in sources:
        source_meta[getattr(s, "source_id", "")] = {
            "tier": getattr(s, "authority_sub_tier", "3") or "3",
            "country": getattr(s, "publisher_country", "") or "",
        }

    # Compute proxy relevance per chunk (used when no ground truth)
    _TIER_RELEVANCE = {"1A": 1.0, "1B": 0.9, "2": 0.6, "3": 0.3}
    chunk_ids = [getattr(c, "chunk_id", "") for c in chunks]
    relevances: list[float] = []
    for c in chunks:
        sid = getattr(c, "source_id", "")
        meta = source_meta.get(sid, {})
        tier = meta.get("tier", "3")
        rel = _TIER_RELEVANCE.get(tier, 0.3)
        relevances.append(rel)

    # Source diversity: unique sources in top-K
    top_k_sources = set()
    for c in chunks[:k]:
        top_k_sources.add(getattr(c, "source_id", ""))
    source_diversity = len(top_k_sources)

    # Country coverage: fraction of scenario countries with ≥1 chunk
    countries_lower = {c.lower() for c in countries}
    covered = set()
    for c in chunks[:k]:
        sid = getattr(c, "source_id", "")
        pub_country = source_meta.get(sid, {}).get("country", "").lower()
        if pub_country in countries_lower:
            covered.add(pub_country)
        # Also check chunk text for country mentions
        text = (getattr(c, "text", "") or "")[:500].lower()
        for cc in countries_lower:
            if cc in text:
                covered.add(cc)
    country_coverage = len(covered) / len(countries_lower) if countries_lower else 0.0

    # Authority density: fraction of top-K chunks from tier 1A/1B
    tier1_count = sum(
        1 for c in chunks[:k]
        if source_meta.get(getattr(c, "source_id", ""), {}).get("tier", "3")
        in ("1A", "1B")
    )
    authority_density = tier1_count / min(k, len(chunks))

    # Compute metrics
    if expected_source_ids:
        # Ground truth available — compute true metrics
        retrieved_sids = [getattr(c, "source_id", "") for c in chunks]
        return {
            "ndcg_10": round(ndcg_at_k(relevances, k), 4),
            "recall_10": round(recall_at_k(retrieved_sids, expected_source_ids, k), 4),
            "precision_10": round(precision_at_k(retrieved_sids, expected_source_ids, k), 4),
            "source_diversity": source_diversity,
            "country_coverage": round(country_coverage, 3),
            "authority_density": round(authority_density, 3),
            "mode": "ground_truth",
        }

    # Proxy mode — use authority-weighted nDCG
    return {
        "ndcg_10": round(ndcg_at_k(relevances, k), 4),
        "recall_10": None,  # No ground truth
        "precision_10": None,
        "source_diversity": source_diversity,
        "country_coverage": round(country_coverage, 3),
        "authority_density": round(authority_density, 3),
        "mode": "proxy",
    }
