"""Post-fusion policy: scoring multipliers, freshness, and authority-first boost.

Pure functions that operate on pre-resolved metadata sets. The executor
(curated_sqlite.py) resolves DB lookups, then calls these functions to
apply policy scoring to the merged candidate dict.

Extracted from curated_sqlite.py to separate data retrieval from policy.
"""

import logging
import re
from datetime import datetime, timezone

log = logging.getLogger(__name__)


def apply_authority_multipliers(
    merged: dict[str, dict],
    tier1_source_ids: set[str],
    tier2_source_ids: set[str],
    doc_type_source_ids: set[str],
    expr_type_source_ids: set[str],
    nation_authored_ids: set[str],
    authority_floor: float,
    *,
    tier1_mult: float,
    tier2_mult: float,
    tier3_mult: float = 1.0,
    doc_type_mult: float,
    expr_type_mult: float,
    official_primary_mult: float,
) -> tuple[dict[str, int], list[dict], int]:
    """Apply conditional authority multipliers to merged candidates.

    Returns (counts_dict, top3_examples, floor_dropped_count).
    Mutates merged entries' hybrid_score in place.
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

    for cid, entry in merged.items():
        base_score = entry["hybrid_score"]

        if base_score < authority_floor:
            counts["below_floor"] += 1
            floor_dropped += 1
            continue

        sid = entry["source_id"]
        multiplier = 1.0

        # Authority tier
        if sid in tier1_source_ids:
            multiplier *= tier1_mult
            counts["tier1"] += 1
        elif sid in tier2_source_ids:
            multiplier *= tier2_mult
            counts["tier2"] += 1
        else:
            counts["tier3"] += 1

        # Doc-type preference
        if doc_type_source_ids and sid in doc_type_source_ids:
            multiplier *= doc_type_mult
            counts["doc_type"] += 1

        # Expression-type preference
        if expr_type_source_ids and sid in expr_type_source_ids:
            multiplier *= expr_type_mult
            counts["expression_type"] += 1

        # Nation-authored official_primary
        if nation_authored_ids and sid in nation_authored_ids:
            multiplier *= official_primary_mult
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
                            tier1_mult
                            if sid in tier1_source_ids
                            else (
                                tier2_mult if sid in tier2_source_ids else tier3_mult
                            ),
                            2,
                        ),
                        "doc_type": round(
                            doc_type_mult if sid in doc_type_source_ids else 1.0, 2
                        ),
                        "expression_type": round(
                            expr_type_mult if sid in expr_type_source_ids else 1.0, 2
                        ),
                        "perspective": round(
                            official_primary_mult
                            if sid in nation_authored_ids
                            else 1.0,
                            2,
                        ),
                    },
                }
            )

    # Keep top-3 by base score
    examples.sort(key=lambda x: x["base"], reverse=True)
    examples = examples[:3]

    log.debug("authority_multipliers: floor=%.4f, counts=%s", authority_floor, counts)
    return counts, examples, floor_dropped


# ── Freshness scoring constants ──
_RECENCY_SIGNAL_RE = re.compile(
    r"\b(recent|latest|current|update|new|2024|2025|2026|this year|last year)\b",
    re.IGNORECASE,
)


def apply_freshness_scoring(
    merged: dict[str, dict],
    source_freshness: dict[str, tuple[str, str]],
    freshness_weights: dict[str, float],
    freshness_floor: float,
    foundational_types: frozenset[str],
) -> None:
    """Apply freshness-aware score multipliers for recency-intent queries.

    Args:
        merged: The merged candidate dict (mutated in place).
        source_freshness: source_id -> (freshness_tier, doc_type)
        freshness_weights: tier -> weight mapping
        freshness_floor: minimum weight
        foundational_types: doc_types exempt from downweighting
    """
    for cid, entry in merged.items():
        freshness_info = source_freshness.get(entry["source_id"])
        if freshness_info:
            tier, doc_type = freshness_info
            weight = freshness_weights.get(tier, 0.75)
            if doc_type in foundational_types:
                weight = max(weight, 0.70)
            weight = max(weight, freshness_floor)
            entry["hybrid_score"] *= weight

    log.debug("freshness_scoring: applied to %d sources", len(source_freshness))


def classify_source_freshness(
    published_year: int | None,
    current_year: int | None = None,
) -> str:
    """Classify a source's freshness tier based on publication year."""
    if current_year is None:
        current_year = datetime.now(timezone.utc).year
    if not published_year:
        return "unknown"
    try:
        age = current_year - int(published_year)
        if age < 1:
            return "current"
        elif age < 3:
            return "aging"
        elif age < 7:
            return "stale"
        else:
            return "outdated"
    except (ValueError, TypeError):
        return "unknown"
