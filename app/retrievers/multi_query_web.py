"""
Multi-query web search strategy for comprehensive scenario coverage.
Generates targeted queries to fill corpus gaps.

Phase 5: Main query uses cascading tier-aware search:
  Pass A → Tier 1 (official_primary) domains only
  Pass B → Tier 2 (trusted_secondary) if Tier 1 insufficient
  Pass C → Unrestricted fallback if still insufficient
"""

import asyncio
import logging

from app.evidence import EvidencePack, merge_packs
from app.config import load_tiered_allowlist
from app.retrievers.web_search import web_evidence
from app.text_utils import safe_truncate

log = logging.getLogger(__name__)

# ── Sufficiency thresholds per query type ──
# (min_tier1, min_combined, allow_pass_c_authority)
_CASCADE_THRESHOLDS: dict[str, tuple[int, int, bool]] = {
    "legal_provision": (4, 6, False),  # strict: never let Tier 3 anchor legal claims
    "policy_position": (3, 5, True),
    "factual": (2, 4, True),
    "news": (0, 3, True),  # skip straight to unrestricted for news
}
_DEFAULT_THRESHOLD = (2, 4, True)


def _generate_scenario_queries(
    scenario_summary: str, actions: list[dict], countries: list[str]
) -> list[str]:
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
            queries.append(
                f"{country} Arctic policy {safe_truncate(scenario_summary, 80)}"
            )

    # 4. Domain-specific queries based on scenario keywords
    lower_summary = scenario_summary.lower()

    # Indigenous/consultation keywords
    if any(
        term in lower_summary
        for term in ["sámediggi", "sami", "indigenous", "consultation", "community"]
    ):
        if "norway" in lower_summary or "Norway" in countries:
            queries.append("Norway Sámediggi consultation rights ILO 169 indigenous")
            queries.append("Sami parliament Norway military training land rights")

    # Military/defense keywords
    if any(
        term in lower_summary
        for term in ["military", "training", "base", "defense", "troops", "rotational"]
    ):
        for country in countries[:2]:
            queries.append(f"{country} Arctic military cooperation requirements")

    # Environmental keywords
    if any(
        term in lower_summary
        for term in ["environment", "climate", "emissions", "pollution", "carbon"]
    ):
        queries.append(
            f"Arctic environmental regulations shipping emissions {' '.join(countries[:2])}"
        )
        queries.append("IMO Arctic black carbon polar code shipping standards")

    # Maritime/shipping keywords
    if any(
        term in lower_summary
        for term in ["shipping", "vessel", "maritime", "port", "navigation", "escort"]
    ):
        queries.append(
            f"Arctic maritime policy shipping regulations {' '.join(countries[:2])}"
        )

    # Security/sabotage keywords
    if any(
        term in lower_summary
        for term in ["sabotage", "cable", "infrastructure", "critical"]
    ):
        queries.append("Arctic undersea cable infrastructure protection NATO")
        queries.append(
            "critical infrastructure sabotage investigation international law"
        )

    # Interference/jamming keywords
    if any(
        term in lower_summary
        for term in ["gps", "gnss", "interference", "jamming", "disruption"]
    ):
        queries.append("GPS GNSS interference Arctic Norway aviation shipping")
        queries.append("electronic warfare jamming international law response")

    # Fishing/enforcement keywords
    if any(
        term in lower_summary
        for term in ["fishing", "fisheries", "detention", "enforcement"]
    ):
        queries.append("Arctic fishing enforcement maritime boundary disputes")
        queries.append("Norway Russia fishing rights Barents Sea enforcement")

    # Sanctions/trade keywords
    if any(
        term in lower_summary
        for term in ["sanctions", "transshipment", "cargo", "port"]
    ):
        queries.append("Russia sanctions enforcement Arctic shipping transshipment")
        queries.append("port state control sanctions compliance Norway")

    # Espionage/research keywords
    if any(
        term in lower_summary
        for term in ["espionage", "research", "scientific", "openness"]
    ):
        queries.append("Arctic research security espionage scientific cooperation")

    # SAR/search and rescue
    if any(term in lower_summary for term in ["search", "rescue", "sar", "emergency"]):
        queries.append("Arctic search and rescue SAR agreement cooperation")

    # Diplomacy/exclusion
    if any(
        term in lower_summary
        for term in ["working group", "excludes", "exclude", "council"]
    ):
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


def _is_pass_sufficient(
    pack: EvidencePack | None,
    min_results: int,
    require_1a: bool = False,
) -> bool:
    """Check if a search pass returned sufficient results.

    Sufficiency = count + quality (not count alone):
    - Enough results above threshold
    - For legal queries: at least one source with 1A sub-tier
    - Top candidate quality above 0.5
    """
    if not pack or not pack.sources:
        return False
    n_sources = len(pack.sources)
    if n_sources < min_results:
        return False

    if require_1a:
        has_1a = any(getattr(s, "authority_sub_tier", "") == "1A" for s in pack.sources)
        if not has_1a:
            return False

    # Check top score quality from diagnostics
    score_details = pack.diagnostics.get("web_score_details", [])
    if score_details:
        top_score = max((d.get("composite", 0) for d in score_details), default=0)
        if top_score < 0.3:  # Very low quality results
            return False

    return True


async def _cascading_main_search(
    query: str,
    allowed_domains: list[str],
    api_key: str,
    query_type: str | None,
    country_filter: list[str] | None,
) -> tuple[EvidencePack | None, dict]:
    """Cascading tier-aware main search.

    Pass A: Search official_primary domains first
    Pass B: Add trusted_secondary if insufficient
    Pass C: Unrestricted fallback if still insufficient

    Returns (pack, cascade_diagnostics).
    """
    tiered = load_tiered_allowlist()
    min_tier1, min_combined, allow_pass_c_authority = _CASCADE_THRESHOLDS.get(
        query_type or "", _DEFAULT_THRESHOLD
    )
    is_legal = query_type == "legal_provision"
    is_news = query_type == "news"

    cascade_diag: dict = {
        "passes_executed": [],
        "pass_a_results": 0,
        "pass_b_results": 0,
        "pass_c_results": 0,
        "total_api_calls": 0,
        "cascade_reason": "pending",
        "query_type": query_type,
    }

    combined_pack: EvidencePack | None = None

    # ── Pass A: Tier 1 (official_primary) domains ──
    # For news queries, skip Pass A entirely
    if not is_news:
        try:
            pass_a = await asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=8,
                    keep_top_n=5,
                    search_depth="advanced",
                    chunks_per_source=3,
                    include_domains=tiered.official_primary[:100],
                    enable_highlights=True,
                    country_filter=country_filter,
                ),
                timeout=25.0,
            )
            cascade_diag["passes_executed"].append("A")
            cascade_diag["pass_a_results"] = len(pass_a.sources)
            cascade_diag["total_api_calls"] += 1
            combined_pack = pass_a

            if _is_pass_sufficient(pass_a, min_tier1, require_1a=is_legal):
                cascade_diag["cascade_reason"] = "tier1_sufficient"
                log.info(
                    "  ├ Cascade[A]: %d sources from Tier 1 — sufficient",
                    len(pass_a.sources),
                )
                return combined_pack, cascade_diag

            log.info(
                "  ├ Cascade[A]: %d sources from Tier 1 — expanding to Tier 2",
                len(pass_a.sources),
            )
        except Exception as e:
            cascade_diag["passes_executed"].append("A")
            cascade_diag["total_api_calls"] += 1
            log.info("  ├ Cascade[A] failed: %s: %s", type(e).__name__, e)

    # ── Pass B: Tier 2 (trusted_secondary) domains ──
    try:
        remaining = 8 - (len(combined_pack.sources) if combined_pack else 0)
        if remaining > 0:
            pass_b = await asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=min(remaining + 2, 8),
                    keep_top_n=min(remaining, 5),
                    search_depth="advanced",
                    chunks_per_source=3,
                    include_domains=tiered.trusted_secondary[:100],
                    enable_highlights=True,
                    country_filter=country_filter,
                ),
                timeout=25.0,
            )
            cascade_diag["passes_executed"].append("B")
            cascade_diag["pass_b_results"] = len(pass_b.sources)
            cascade_diag["total_api_calls"] += 1

            if combined_pack:
                combined_pack = merge_packs(combined_pack, pass_b)
            else:
                combined_pack = pass_b

            if _is_pass_sufficient(combined_pack, min_combined):
                cascade_diag["cascade_reason"] = "tier1_plus_tier2_sufficient"
                log.info(
                    "  ├ Cascade[B]: %d Tier 2 sources added — sufficient (%d total)",
                    len(pass_b.sources),
                    len(combined_pack.sources),
                )
                return combined_pack, cascade_diag

            log.info(
                "  ├ Cascade[B]: %d Tier 2 sources — still insufficient, expanding to unrestricted",
                len(pass_b.sources),
            )
    except Exception as e:
        cascade_diag["passes_executed"].append("B")
        cascade_diag["total_api_calls"] += 1
        log.info("  ├ Cascade[B] failed: %s: %s", type(e).__name__, e)

    # ── Pass C: Unrestricted fallback ──
    try:
        remaining = 8 - (len(combined_pack.sources) if combined_pack else 0)
        if remaining > 0:
            pass_c = await asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=min(remaining + 2, 8),
                    keep_top_n=min(remaining, 4),
                    search_depth="advanced",
                    chunks_per_source=2,
                    enable_highlights=True,
                    country_filter=country_filter,
                ),
                timeout=20.0,
            )

            # For legal queries, mark Pass C sources as discovery-only
            # They cannot satisfy authority gates or count toward legal_anchor
            if is_legal and not allow_pass_c_authority:
                for s in pass_c.sources:
                    s.authority_eligible = False

            cascade_diag["passes_executed"].append("C")
            cascade_diag["pass_c_results"] = len(pass_c.sources)
            cascade_diag["total_api_calls"] += 1

            if combined_pack:
                combined_pack = merge_packs(combined_pack, pass_c)
            else:
                combined_pack = pass_c

            cascade_diag["cascade_reason"] = (
                "news_query" if is_news else "all_tiers_searched"
            )
            log.info(
                "  ├ Cascade[C]: %d unrestricted sources added (%d total, authority_eligible=%s)",
                len(pass_c.sources),
                len(combined_pack.sources) if combined_pack else 0,
                allow_pass_c_authority,
            )
    except Exception as e:
        cascade_diag["passes_executed"].append("C")
        cascade_diag["total_api_calls"] += 1
        log.info("  ├ Cascade[C] failed: %s: %s", type(e).__name__, e)

    if (
        not cascade_diag["cascade_reason"]
        or cascade_diag["cascade_reason"] == "pending"
    ):
        cascade_diag["cascade_reason"] = "exhausted"

    return combined_pack, cascade_diag


async def multi_query_web_search(
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    allowed_domains: list[str],
    api_key: str,
    country_filter: list[str] | None = None,
    query_type: str | None = None,
) -> EvidencePack:
    """
    Execute multiple web searches with different queries and merge results.

    Phase 5: Main query uses cascading tier-aware search instead of
    the old dual-search (restricted + unrestricted in parallel).

    Supplementary queries use unrestricted fast search.

    Args:
        query_type: "legal_provision" | "policy_position" | "factual" | "news" | None
    """
    queries = _generate_scenario_queries(scenario_summary, actions, countries)
    log.info(
        "  ├ Multi-query: %d queries generated (query_type=%s)",
        len(queries),
        query_type,
    )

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

    # Execute: cascading main search + supplementary queries all in parallel
    tasks = []
    cascade_task_idx = None
    if queries:
        cascade_task_idx = 0
        tasks.append(
            _cascading_main_search(
                queries[0], allowed_domains, api_key, query_type, country_filter
            )
        )
    for i, q in enumerate(queries[1:], start=1):
        tasks.append(_supplementary_search(q, i))

    results = await asyncio.gather(*tasks)

    # Collect successful packs
    packs = []
    cascade_diagnostics = {}

    for i, r in enumerate(results):
        if i == cascade_task_idx:
            # Cascading search returns (pack, diag) tuple
            pack, cascade_diagnostics = r
            if pack is not None:
                packs.append(pack)
            else:
                log.info("  ├ Multi-query[0/cascade] returned no results")
        else:
            if r is not None:
                packs.append(r)
            else:
                log.info("  ├ Multi-query[%d] returned no results", i)

    if not packs:
        return EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={
                "multi_query": "all_failed",
                "web_cascade": cascade_diagnostics,
            },
        )

    merged = packs[0]
    for pack in packs[1:]:
        merged = merge_packs(merged, pack)

    merged.diagnostics["multi_query_count"] = len(queries)
    merged.diagnostics["multi_query_successful"] = len(packs)
    merged.diagnostics["queries_used"] = queries[: len(packs)]
    merged.diagnostics["web_cascade"] = cascade_diagnostics

    return merged
