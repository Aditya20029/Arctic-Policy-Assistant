"""
Multi-query web search strategy for comprehensive scenario coverage.
Generates targeted queries to fill corpus gaps.

Main query uses dual-search: one restricted to allowlist domains (policy
sources) + one unrestricted (general web), merged for best coverage.
"""

import asyncio
import logging

from app.evidence import EvidencePack, merge_packs
from app.config import load_tiered_allowlist
from app.retrievers.web_search import web_evidence
from app.text_utils import safe_truncate

log = logging.getLogger(__name__)


def _generate_scenario_queries(scenario_summary: str, actions: list[dict], countries: list[str]) -> list[str]:
    """
    Generate multiple targeted queries from scenario to maximize web coverage.
    Each query is truncated to 390 chars (safety limit for search APIs).
    """
    queries = []

    # 1. Main scenario query
    queries.append(scenario_summary)

    # 2. Per-action queries (more specific)
    for action in actions[:3]:
        actor = action.get("actor", "")
        desc = action.get("action", "") or action.get("description", "")
        if actor and desc:
            queries.append(f"{actor} {desc}")

    # 3. Country-specific policy queries
    for country in countries[:3]:
        if country:
            queries.append(f"{country} Arctic policy {safe_truncate(scenario_summary, 80)}")

    # 4. Domain-specific queries based on scenario keywords
    lower_summary = scenario_summary.lower()

    # Indigenous/consultation keywords
    if any(term in lower_summary for term in ["sámediggi", "sami", "indigenous", "consultation", "community"]):
        if "norway" in lower_summary or "Norway" in countries:
            queries.append("Norway Sámediggi consultation rights ILO 169 indigenous")
            queries.append("Sami parliament Norway military training land rights")

    # Military/defense keywords
    if any(term in lower_summary for term in ["military", "training", "base", "defense", "troops", "rotational"]):
        for country in countries[:2]:
            queries.append(f"{country} Arctic military cooperation requirements")

    # Environmental keywords
    if any(term in lower_summary for term in ["environment", "climate", "emissions", "pollution", "carbon"]):
        queries.append(f"Arctic environmental regulations shipping emissions {' '.join(countries[:2])}")
        queries.append("IMO Arctic black carbon polar code shipping standards")

    # Maritime/shipping keywords
    if any(term in lower_summary for term in ["shipping", "vessel", "maritime", "port", "navigation", "escort"]):
        queries.append(f"Arctic maritime policy shipping regulations {' '.join(countries[:2])}")

    # Security/sabotage keywords
    if any(term in lower_summary for term in ["sabotage", "cable", "infrastructure", "critical"]):
        queries.append("Arctic undersea cable infrastructure protection NATO")
        queries.append("critical infrastructure sabotage investigation international law")

    # Interference/jamming keywords
    if any(term in lower_summary for term in ["gps", "gnss", "interference", "jamming", "disruption"]):
        queries.append("GPS GNSS interference Arctic Norway aviation shipping")
        queries.append("electronic warfare jamming international law response")

    # Fishing/enforcement keywords
    if any(term in lower_summary for term in ["fishing", "fisheries", "detention", "enforcement"]):
        queries.append("Arctic fishing enforcement maritime boundary disputes")
        queries.append("Norway Russia fishing rights Barents Sea enforcement")

    # Sanctions/trade keywords
    if any(term in lower_summary for term in ["sanctions", "transshipment", "cargo", "port"]):
        queries.append("Russia sanctions enforcement Arctic shipping transshipment")
        queries.append("port state control sanctions compliance Norway")

    # Espionage/research keywords
    if any(term in lower_summary for term in ["espionage", "research", "scientific", "openness"]):
        queries.append("Arctic research security espionage scientific cooperation")

    # SAR/search and rescue
    if any(term in lower_summary for term in ["search", "rescue", "sar", "emergency"]):
        queries.append("Arctic search and rescue SAR agreement cooperation")

    # Diplomacy/exclusion
    if any(term in lower_summary for term in ["working group", "excludes", "exclude", "council"]):
        queries.append("Arctic Council working group Russia exclusion cooperation")

    # Remove duplicates while preserving order, truncate to search API limit
    seen = set()
    unique_queries = []
    for q in queries:
        q_truncated = safe_truncate(q, 390)
        q_lower = q_truncated.lower().strip()
        if q_lower and q_lower not in seen and len(q_truncated) > 20:
            seen.add(q_lower)
            unique_queries.append(q_truncated)

    return unique_queries[:5]  # Cap at 5 — diminishing returns beyond this


async def multi_query_web_search(
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    allowed_domains: list[str],
    api_key: str,
    country_filter: list[str] | None = None,
) -> EvidencePack:
    """
    Execute multiple web searches with different queries and merge results.

    Main query (idx 0) uses dual-search: one restricted to allowlist domains
    for better policy source coverage + one unrestricted for general web.
    Both run in parallel and are merged/deduped automatically.

    Supplementary queries use unrestricted fast search.
    """
    queries = _generate_scenario_queries(scenario_summary, actions, countries)
    log.info("  ├ Multi-query: %d queries generated", len(queries))

    tiered = load_tiered_allowlist()

    async def _dual_main_search(query: str) -> EvidencePack | None:
        """Main query: restricted + unrestricted in parallel, merged."""
        try:
            restricted_task = asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=8,
                    keep_top_n=5,
                    search_depth="advanced",
                    chunks_per_source=3,
                    include_domains=tiered.official_primary,
                    enable_highlights=True,
                    country_filter=country_filter,
                ),
                timeout=25.0,
            )
            unrestricted_task = asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=8,
                    keep_top_n=5,
                    search_depth="advanced",
                    chunks_per_source=3,
                    enable_highlights=True,
                    country_filter=country_filter,
                ),
                timeout=25.0,
            )
            results = await asyncio.gather(
                restricted_task,
                unrestricted_task,
                return_exceptions=True,
            )
            packs = [r for r in results if isinstance(r, EvidencePack)]
            if not packs:
                return None
            merged = packs[0]
            for p in packs[1:]:
                merged = merge_packs(merged, p)
            return merged
        except Exception as e:
            log.info("  ├ Multi-query[0/main] %s: %s", type(e).__name__, e)
            return None

    async def _supplementary_search(query: str, idx: int) -> EvidencePack | None:
        """Supplementary queries: unrestricted, fast."""
        try:
            return await asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=5,
                    keep_top_n=3,
                    search_depth="basic",
                    chunks_per_source=2,
                    country_filter=country_filter,
                ),
                timeout=15.0,
            )
        except Exception as e:
            log.info("  ├ Multi-query[%d] %s: %s", idx, type(e).__name__, e)
            return None

    # Execute: dual main search + supplementary queries all in parallel
    tasks = []
    if queries:
        tasks.append(_dual_main_search(queries[0]))
    for i, q in enumerate(queries[1:], start=1):
        tasks.append(_supplementary_search(q, i))

    results = await asyncio.gather(*tasks)

    # Collect successful packs
    packs = [r for r in results if r is not None]
    for i, r in enumerate(results):
        if r is None:
            log.info("  ├ Multi-query[%d] returned no results", i)

    if not packs:
        return EvidencePack(sources=[], chunks=[], diagnostics={"multi_query": "all_failed"})

    merged = packs[0]
    for pack in packs[1:]:
        merged = merge_packs(merged, pack)

    merged.diagnostics["multi_query_count"] = len(queries)
    merged.diagnostics["multi_query_successful"] = len(packs)
    merged.diagnostics["queries_used"] = queries[: len(packs)]

    return merged
