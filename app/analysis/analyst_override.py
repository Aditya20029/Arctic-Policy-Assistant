"""
Item 29: Analyst Override Mechanism

Allows analysts to override system-generated confidence levels, risk scores,
and attribution judgments. Overrides are stored as annotations and
propagated to the final report.

Item 28: Provenance Badges

Generates provenance badge data for each finding/claim in the report,
indicating the quality and type of evidence behind it.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

log = logging.getLogger(__name__)


# ── Item 28: Provenance Badges ──

class ProvenanceBadge(str, Enum):
    """Evidence provenance badges for report findings."""
    OFFICIAL_PRIMARY = "official_primary"      # Green: Official government primary source
    OFFICIAL_ADJACENT = "official_adjacent"    # Blue: Official-adjacent source
    ANALYTICAL = "analytical"                   # Yellow: Think tank / academic analysis
    NEWS_REPORTING = "news_reporting"           # Orange: News reporting
    MIXED_SOURCES = "mixed_sources"             # Grey: Mix of source types
    INSUFFICIENT = "insufficient"               # Red: Weak or no evidence
    OVERRIDDEN = "overridden"                   # Purple: Analyst override applied


BADGE_DISPLAY = {
    ProvenanceBadge.OFFICIAL_PRIMARY: {"label": "Official", "color": "green", "icon": "shield-check"},
    ProvenanceBadge.OFFICIAL_ADJACENT: {"label": "Gov Adjacent", "color": "blue", "icon": "building"},
    ProvenanceBadge.ANALYTICAL: {"label": "Analysis", "color": "yellow", "icon": "microscope"},
    ProvenanceBadge.NEWS_REPORTING: {"label": "News", "color": "orange", "icon": "newspaper"},
    ProvenanceBadge.MIXED_SOURCES: {"label": "Mixed", "color": "gray", "icon": "layers"},
    ProvenanceBadge.INSUFFICIENT: {"label": "Weak Evidence", "color": "red", "icon": "alert-triangle"},
    ProvenanceBadge.OVERRIDDEN: {"label": "Analyst Override", "color": "purple", "icon": "user-check"},
}


@dataclass
class FindingProvenance:
    """Provenance information for a single finding/claim."""
    finding_id: str
    badge: ProvenanceBadge
    source_types: list[str] = field(default_factory=list)  # ["primary", "secondary"]
    publisher_countries: list[str] = field(default_factory=list)
    source_count: int = 0
    avg_confidence: float = 0.0
    has_official_source: bool = False
    override_applied: bool = False
    override_reason: str = ""

    def to_dict(self) -> dict:
        display = BADGE_DISPLAY.get(self.badge, {"label": "Unknown", "color": "gray", "icon": "help"})
        return {
            "finding_id": self.finding_id,
            "badge": self.badge.value,
            "badge_label": display["label"],
            "badge_color": display["color"],
            "badge_icon": display["icon"],
            "source_types": self.source_types,
            "publisher_countries": self.publisher_countries,
            "source_count": self.source_count,
            "avg_confidence": round(self.avg_confidence, 2),
            "has_official_source": self.has_official_source,
            "override_applied": self.override_applied,
            "override_reason": self.override_reason,
        }


def compute_provenance_badge(
    evidence_class_counts: dict[str, int],
    publisher_types: list[str],
    avg_confidence: float,
) -> ProvenanceBadge:
    """Determine the provenance badge for a finding based on its evidence sources.

    Args:
        evidence_class_counts: {"primary": N, "secondary": M}
        publisher_types: List of publisher_type values for cited sources.
        avg_confidence: Average confidence of supporting assessments.
    """
    n_primary = evidence_class_counts.get("primary", 0)
    n_secondary = evidence_class_counts.get("secondary", 0)
    total = n_primary + n_secondary

    if total == 0:
        return ProvenanceBadge.INSUFFICIENT

    has_gov = any(pt in ("government_ministry", "military", "parliament") for pt in publisher_types)
    has_io = "io" in publisher_types
    has_think_tank = "think_tank" in publisher_types or "academic" in publisher_types
    has_news = "media" in publisher_types

    # Priority: official primary > official adjacent > analytical > news > mixed > insufficient
    if n_primary > 0 and (has_gov or has_io):
        return ProvenanceBadge.OFFICIAL_PRIMARY
    elif n_primary > 0:
        return ProvenanceBadge.OFFICIAL_ADJACENT
    elif has_think_tank and avg_confidence >= 0.5:
        return ProvenanceBadge.ANALYTICAL
    elif has_news:
        return ProvenanceBadge.NEWS_REPORTING
    elif total >= 2:
        return ProvenanceBadge.MIXED_SOURCES
    elif avg_confidence < 0.4:
        return ProvenanceBadge.INSUFFICIENT
    else:
        return ProvenanceBadge.MIXED_SOURCES


def generate_provenance_badges(
    findings: list[dict],
    claim_groundings: list[dict],
    sources: list,
) -> list[FindingProvenance]:
    """Generate provenance badges for all findings in a report.

    Args:
        findings: List of finding dicts from the report.
        claim_groundings: Claim grounding results from Phase 1.5.
        sources: Source objects with metadata.

    Returns:
        List of FindingProvenance objects.
    """
    # Build source lookup
    source_map = {}
    for s in sources:
        sid = getattr(s, "source_id", "")
        source_map[sid] = s

    # Map groundings by claim index
    grounding_by_idx: dict[int, list[dict]] = {}
    for g in claim_groundings:
        idx = g.get("report_index", -1)
        if idx >= 0:
            grounding_by_idx.setdefault(idx, []).append(g)

    provenances = []
    for i, finding in enumerate(findings):
        groundings = grounding_by_idx.get(i, [])

        # Collect evidence metadata
        evidence_classes: dict[str, int] = {"primary": 0, "secondary": 0}
        publisher_types = []
        publisher_countries = []
        confidences = []

        for g in groundings:
            sid = g.get("source_id", "")
            src = source_map.get(sid)
            if src:
                ec = getattr(src, "evidence_class", "secondary") or "secondary"
                evidence_classes[ec] = evidence_classes.get(ec, 0) + 1
                pt = getattr(src, "publisher_type", "unknown") or "unknown"
                publisher_types.append(pt)
                pc = getattr(src, "publisher_country", "") or ""
                if pc:
                    publisher_countries.append(pc)
            conf = g.get("confidence", 0.5)
            confidences.append(conf)

        avg_conf = sum(confidences) / max(1, len(confidences))
        badge = compute_provenance_badge(evidence_classes, publisher_types, avg_conf)

        provenances.append(FindingProvenance(
            finding_id=f"finding-{i}",
            badge=badge,
            source_types=list(set(publisher_types)),
            publisher_countries=list(set(publisher_countries)),
            source_count=len(groundings),
            avg_confidence=avg_conf,
            has_official_source=any(pt in ("government_ministry", "military", "io") for pt in publisher_types),
        ))

    return provenances


# ── Item 29: Analyst Override ──

@dataclass
class AnalystOverride:
    """A single analyst override on a pipeline output."""
    override_id: str
    target_type: str     # "confidence" | "risk_dimension" | "finding" | "verdict" | "risk_level"
    target_id: str       # e.g., "assessment-5", "risk.sovereignty", "finding-2"
    original_value: Any
    override_value: Any
    reason: str
    analyst_id: str = ""
    timestamp: str = ""

    def to_dict(self) -> dict:
        return {
            "override_id": self.override_id,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "original_value": self.original_value,
            "override_value": self.override_value,
            "reason": self.reason,
            "analyst_id": self.analyst_id,
            "timestamp": self.timestamp,
        }


def apply_overrides(
    report: dict,
    overrides: list[AnalystOverride],
) -> dict:
    """Apply analyst overrides to a pipeline report.

    Modifies the report in-place and adds an _overrides_applied field.

    Args:
        report: The full pipeline response dict.
        overrides: List of analyst overrides to apply.

    Returns:
        Modified report dict with overrides applied.
    """
    applied = []

    for ov in overrides:
        try:
            if ov.target_type == "confidence" and "assessments" in report:
                # Override assessment confidence
                for a in report["assessments"]:
                    if a.get("assessment_id") == ov.target_id or a.get("objective_id") == ov.target_id:
                        a["_original_confidence"] = a.get("confidence")
                        a["confidence"] = ov.override_value
                        a["_override_reason"] = ov.reason
                        applied.append(ov.to_dict())

            elif ov.target_type == "risk_dimension" and "risk" in report:
                # Override a risk dimension score
                dim_name = ov.target_id.replace("risk.", "")
                for d in report["risk"].get("dimensions", []):
                    if d["name"] == dim_name:
                        d["_original_score"] = d.get("score")
                        d["score"] = ov.override_value
                        d["_override_reason"] = ov.reason
                        applied.append(ov.to_dict())

            elif ov.target_type == "risk_level" and "risk" in report:
                report["risk"]["_original_overall"] = report["risk"].get("overall")
                report["risk"]["overall"] = ov.override_value
                report["risk"]["_override_reason"] = ov.reason
                applied.append(ov.to_dict())

            elif ov.target_type == "verdict" and "assessments" in report:
                for a in report["assessments"]:
                    if a.get("assessment_id") == ov.target_id or a.get("objective_id") == ov.target_id:
                        a["_original_verdict"] = a.get("verdict")
                        a["verdict"] = ov.override_value
                        a["_override_reason"] = ov.reason
                        applied.append(ov.to_dict())

            elif ov.target_type == "finding":
                # Override a finding (e.g., remove or modify)
                findings = report.get("key_findings", [])
                try:
                    idx = int(ov.target_id.replace("finding-", ""))
                    if 0 <= idx < len(findings):
                        findings[idx]["_original"] = findings[idx].get("text", "")
                        findings[idx]["text"] = ov.override_value
                        findings[idx]["_override_reason"] = ov.reason
                        applied.append(ov.to_dict())
                except (ValueError, IndexError):
                    pass

        except Exception as e:
            log.warning("Failed to apply override %s: %s", ov.override_id, e)

    report["_overrides_applied"] = applied
    report["_override_count"] = len(applied)

    log.info("Applied %d analyst overrides", len(applied))
    return report
