"""Structured evidence gap model for decision-maker-readable gap reporting."""

from __future__ import annotations

from dataclasses import dataclass


# ── Canonical source constants (prevents typo-driven grouping fragmentation) ──

GAP_SOURCE_LAW_FORMAT = "law_format_check"
GAP_SOURCE_PROVENANCE = "snippet_provenance"
GAP_SOURCE_TIER = "authority_tier"
GAP_SOURCE_NO_PRIMARY = "no_primary_authority"
GAP_SOURCE_FINDINGS_CORRECTION = "unsupported_findings"
GAP_SOURCE_BLUF_REWRITE = "bluf_rewrite"
GAP_SOURCE_SRC_PROVENANCE = "source_provenance"

# Stable display ordering for UI rendering
GAP_SOURCE_ORDER = [
    GAP_SOURCE_NO_PRIMARY,
    GAP_SOURCE_TIER,
    GAP_SOURCE_PROVENANCE,
    GAP_SOURCE_LAW_FORMAT,
    GAP_SOURCE_FINDINGS_CORRECTION,
    GAP_SOURCE_BLUF_REWRITE,
    GAP_SOURCE_SRC_PROVENANCE,
]

# ── Canonical gap type constants ──

GAP_TYPE_PRIMARY_AUTHORITY_MISSING = "PRIMARY_AUTHORITY_MISSING"
GAP_TYPE_QUOTE_UNVERIFIED = "QUOTE_UNVERIFIED"
GAP_TYPE_LOW_TIER_ONLY = "LOW_TIER_ONLY"
GAP_TYPE_FORMAT_VIOLATION = "FORMAT_VIOLATION"
GAP_TYPE_UNSUPPORTED_CLAIM = "UNSUPPORTED_CLAIM"
GAP_TYPE_BLUF_UNSUPPORTED = "BLUF_UNSUPPORTED"
GAP_TYPE_NO_OFFICIAL_PRIMARY = "NO_OFFICIAL_PRIMARY"


@dataclass
class EvidenceGap:
    """A structured evidence gap for non-technical decision-makers.

    Attributes:
        gap_statement: What's missing (plain English).
        significance: Why it matters for the decision-maker.
        resolution_hint: What evidence would resolve it (doc type + instrument + source hints).
        source: Which enforcement gate generated this (use GAP_SOURCE_* constants).
        gap_type: Classification of the gap (use GAP_TYPE_* constants).
        related_finding_index: Index into key_findings[] that triggered this gap, or None.
    """

    gap_statement: str
    significance: str
    resolution_hint: str
    source: str
    gap_type: str = ""
    related_finding_index: int | None = None

    def to_dict(self) -> dict:
        d = {
            "gap_statement": self.gap_statement,
            "significance": self.significance,
            "resolution_hint": self.resolution_hint,
            "source": self.source,
            "gap_type": self.gap_type,
        }
        if self.related_finding_index is not None:
            d["related_finding_index"] = self.related_finding_index
        return d


def dedup_gaps(gaps: list[EvidenceGap]) -> list[EvidenceGap]:
    """Deduplicate gaps by (gap_type, source), keeping stable insertion order."""
    seen: set[tuple[str, str]] = set()
    result: list[EvidenceGap] = []
    for g in gaps:
        key = (g.gap_type, g.source)
        if key in seen:
            continue
        seen.add(key)
        result.append(g)
    return result
