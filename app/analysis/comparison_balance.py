"""Comparison balance validator — checks that comparative answers cover all entities equally.

For queries like "How do Russia and Norway differ on X?", validates that
the answer discusses both countries with roughly equal depth. Flags
imbalanced answers where one entity dominates.
"""

import re
import logging

log = logging.getLogger(__name__)


def check_comparison_balance(
    answer: str,
    entities: list[str],
    min_mentions: int = 2,
    max_imbalance_ratio: float = 3.0,
) -> dict:
    """Check if a comparative answer covers all entities with reasonable balance.

    Args:
        answer: the answer text
        entities: list of entity names to check (countries, organizations)
        min_mentions: minimum mentions per entity
        max_imbalance_ratio: max ratio between most-mentioned and least-mentioned entity

    Returns:
        {
            "balanced": bool,
            "entity_mentions": {entity: count},
            "issues": list[str],
            "most_covered": str,
            "least_covered": str,
        }
    """
    if not answer or len(entities) < 2:
        return {
            "balanced": True,
            "entity_mentions": {},
            "issues": [],
            "most_covered": "",
            "least_covered": "",
        }

    answer_lower = answer.lower()
    mentions: dict[str, int] = {}

    for entity in entities:
        # Count word-boundary matches for the entity name
        pattern = r"\b" + re.escape(entity.lower()) + r"\b"
        count = len(re.findall(pattern, answer_lower))
        mentions[entity] = count

    issues: list[str] = []

    # Check minimum mentions
    for entity, count in mentions.items():
        if count < min_mentions:
            issues.append(
                f"{entity} mentioned only {count} time(s) (minimum: {min_mentions})"
            )

    # Check imbalance
    counts = [c for c in mentions.values() if c > 0]
    most_covered = max(mentions, key=mentions.get) if mentions else ""
    least_covered = min(mentions, key=mentions.get) if mentions else ""

    if counts and min(counts) > 0:
        ratio = max(counts) / min(counts)
        if ratio > max_imbalance_ratio:
            issues.append(
                f"Imbalanced: {most_covered} ({max(counts)} mentions) vs "
                f"{least_covered} ({min(counts)} mentions), ratio {ratio:.1f}x"
            )
    elif counts and min(mentions.values()) == 0:
        missing = [e for e, c in mentions.items() if c == 0]
        issues.append(f"Missing entities: {', '.join(missing)}")

    return {
        "balanced": len(issues) == 0,
        "entity_mentions": mentions,
        "issues": issues,
        "most_covered": most_covered,
        "least_covered": least_covered,
    }
