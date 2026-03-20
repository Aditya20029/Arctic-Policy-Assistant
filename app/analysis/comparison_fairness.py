"""
Phase 3.4: Comparison Fairness Enforcement

When a scenario involves comparing multiple countries, ensures:
1. Evidence coverage is roughly balanced across countries
2. Source quality is comparable (not all primary for A, all secondary for B)
3. The report composer is informed of imbalances

Produces warnings that the composer uses to add caveats like:
"Note: Evidence for Russia's position is primarily from official sources,
while evidence for Canada's position relies on third-party analysis."
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class CountryEvidenceCoverage:
    """Evidence coverage stats for a single country."""

    country: str
    total_chunks: int = 0
    primary_chunks: int = 0
    secondary_chunks: int = 0
    nation_authored_chunks: int = 0
    assessment_count: int = 0
    avg_confidence: float = 0.0
    source_ids: set = field(default_factory=set)

    @property
    def primary_ratio(self) -> float:
        return self.primary_chunks / max(1, self.total_chunks)

    @property
    def nation_authored_ratio(self) -> float:
        return self.nation_authored_chunks / max(1, self.total_chunks)


@dataclass
class FairnessReport:
    """Comparison fairness analysis results."""

    is_comparison_query: bool = False
    countries_analyzed: list[str] = field(default_factory=list)
    coverage: dict[str, dict] = field(default_factory=dict)
    imbalances: list[str] = field(default_factory=list)
    fairness_score: float = 1.0  # 0.0-1.0, lower = more imbalanced
    recommendation: str = ""

    def to_dict(self) -> dict:
        return {
            "is_comparison_query": self.is_comparison_query,
            "countries_analyzed": self.countries_analyzed,
            "coverage": self.coverage,
            "imbalances": self.imbalances,
            "fairness_score": round(self.fairness_score, 3),
            "recommendation": self.recommendation,
        }


def assess_comparison_fairness(
    countries: list[str],
    evidence_chunks: list[dict],
    assessments: list[dict],
    query_intent=None,
) -> FairnessReport:
    """Assess whether evidence coverage is fair across countries.

    Args:
        countries: Countries being compared.
        evidence_chunks: All evidence chunks with metadata.
        assessments: Assessment results per objective.
        query_intent: From classify_query_intent() (optional).
    """
    is_comparison = False
    if query_intent:
        is_comparison = getattr(query_intent, "requires_balanced_attribution", False)
    if not is_comparison and len(countries) >= 2:
        is_comparison = True  # Multi-country scenario is implicitly a comparison

    if not is_comparison or len(countries) < 2:
        return FairnessReport(is_comparison_query=False)

    # Compute per-country coverage
    coverage_map: dict[str, CountryEvidenceCoverage] = {}
    for c in countries:
        coverage_map[c] = CountryEvidenceCoverage(country=c)

    country_lower_map = {c.lower(): c for c in countries}

    for chunk in evidence_chunks:
        text_lower = chunk.get("text", "").lower()
        pub_country = (chunk.get("publisher_country") or "").strip().lower()
        subj = chunk.get("subject_countries") or ""
        subjects = {sc.strip().lower() for sc in subj.split(",") if sc.strip()}
        ev_class = chunk.get("evidence_class", "secondary") or "secondary"

        # Attribute chunk to countries
        for c_lower, c_name in country_lower_map.items():
            if c_lower in text_lower or c_lower in subjects or pub_country == c_lower:
                cov = coverage_map[c_name]
                cov.total_chunks += 1
                if ev_class == "primary":
                    cov.primary_chunks += 1
                else:
                    cov.secondary_chunks += 1
                if pub_country == c_lower:
                    cov.nation_authored_chunks += 1
                sid = chunk.get("source_id", "")
                if sid:
                    cov.source_ids.add(sid)

    # Compute assessment stats
    for a in assessments:
        c_name = a.get("country", "")
        if c_name in coverage_map:
            cov = coverage_map[c_name]
            cov.assessment_count += 1
            cov.avg_confidence += a.get("confidence", 0.0)

    for cov in coverage_map.values():
        if cov.assessment_count > 0:
            cov.avg_confidence /= cov.assessment_count

    # Detect imbalances
    imbalances = []
    fairness_score = 1.0

    chunk_counts = [cov.total_chunks for cov in coverage_map.values()]
    if chunk_counts:
        max_chunks = max(chunk_counts)
        min_chunks = min(chunk_counts)

        # Coverage volume imbalance
        if max_chunks > 0 and min_chunks / max(1, max_chunks) < 0.3:
            low_countries = [
                c
                for c, cov in coverage_map.items()
                if cov.total_chunks < max_chunks * 0.3
            ]
            imbalances.append(
                f"Evidence volume imbalance: {', '.join(low_countries)} have significantly fewer "
                f"evidence chunks than other countries."
            )
            fairness_score -= 0.2

    # Primary evidence imbalance
    primary_ratios = {
        c: cov.primary_ratio for c, cov in coverage_map.items() if cov.total_chunks > 0
    }
    if primary_ratios and len(primary_ratios) >= 2:
        max_ratio = max(primary_ratios.values())
        min_ratio = min(primary_ratios.values())
        if max_ratio - min_ratio > 0.4:
            high_primary = [c for c, r in primary_ratios.items() if r > 0.5]
            low_primary = [c for c, r in primary_ratios.items() if r < 0.2]
            if high_primary and low_primary:
                imbalances.append(
                    f"Primary source imbalance: {', '.join(high_primary)} have strong primary evidence "
                    f"while {', '.join(low_primary)} rely on secondary sources."
                )
                fairness_score -= 0.15

    # Nation-authored imbalance
    authored_counts = {c: cov.nation_authored_chunks for c, cov in coverage_map.items()}
    has_authored = {c for c, n in authored_counts.items() if n > 0}
    no_authored = {c for c in countries if c not in has_authored}
    if has_authored and no_authored:
        imbalances.append(
            f"Nation-authored evidence gap: {', '.join(has_authored)} have nation-authored sources "
            f"but {', '.join(no_authored)} do not."
        )
        fairness_score -= 0.15

    fairness_score = max(0.0, fairness_score)

    # Build recommendation
    recommendation = ""
    if imbalances:
        recommendation = (
            "The report should acknowledge evidence coverage differences between countries. "
            "Claims about countries with weaker evidence should use hedged language."
        )
    else:
        recommendation = "Evidence coverage appears balanced across compared countries."

    report = FairnessReport(
        is_comparison_query=True,
        countries_analyzed=countries,
        coverage={
            c: {
                "total_chunks": cov.total_chunks,
                "primary_chunks": cov.primary_chunks,
                "secondary_chunks": cov.secondary_chunks,
                "nation_authored_chunks": cov.nation_authored_chunks,
                "unique_sources": len(cov.source_ids),
                "assessment_count": cov.assessment_count,
                "avg_confidence": round(cov.avg_confidence, 3),
            }
            for c, cov in coverage_map.items()
        },
        imbalances=imbalances,
        fairness_score=fairness_score,
        recommendation=recommendation,
    )

    log.info(
        "comparison_fairness: countries=%s fairness=%.2f imbalances=%d",
        countries,
        fairness_score,
        len(imbalances),
    )

    return report
