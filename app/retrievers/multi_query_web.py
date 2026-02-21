"""
Multi-query web search strategy for comprehensive scenario coverage.
Generates targeted queries to fill corpus gaps.
"""
import asyncio
import logging

from app.evidence import EvidencePack, merge_packs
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
    
    return unique_queries[:5]  # Cap at 5 (was 7) — diminishing returns beyond this


async def multi_query_web_search(
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    allowed_domains: list[str],
    api_key: str,
) -> EvidencePack:
    """
    Execute multiple web searches with different queries and merge results.
    Provides comprehensive coverage for scenarios with corpus gaps.
    """
    queries = _generate_scenario_queries(scenario_summary, actions, countries)
    log.info("  ├ Multi-query: %d queries generated", len(queries))

    # Execute all queries in parallel — each with its own timeout
    # Main query (first) uses advanced depth + longer timeout; supplementary use basic for speed
    async def _search_with_timeout(query: str, idx: int, is_main: bool) -> EvidencePack | None:
        try:
            return await asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=8 if is_main else 5,
                    fetch_top_n=5 if is_main else 3,
                    search_depth="advanced" if is_main else "basic",
                    chunks_per_source=3 if is_main else 2,
                ),
                timeout=25.0 if is_main else 15.0,
            )
        except Exception as e:
            log.info("  ├ Multi-query[%d] %s: %s", idx, type(e).__name__, e)
            return None

    results = await asyncio.gather(
        *[_search_with_timeout(q, i, i == 0) for i, q in enumerate(queries)]
    )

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
    merged.diagnostics["queries_used"] = queries[:len(packs)]

    return merged
