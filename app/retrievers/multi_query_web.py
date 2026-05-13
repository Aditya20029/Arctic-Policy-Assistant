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


# ── Domain-specific web query expansion rules ──
# Each rule: keywords to trigger on, query templates to generate.
# Templates support {country} (per-country expansion) and {countries} (joined).
# Rules with country_required only fire when that country is in the scenario.
_DOMAIN_QUERY_RULES: list[dict] = [
    {
        "keywords": ["sámediggi", "sami", "indigenous", "consultation", "community"],
        "country_required": "Norway",
        "queries": [
            "Norway Sámediggi consultation rights ILO 169 indigenous",
            "Sami parliament Norway military training land rights",
        ],
    },
    {
        "keywords": ["military", "training", "base", "defense", "troops", "rotational"],
        "queries": ["{country} Arctic military cooperation requirements"],
    },
    {
        "keywords": ["environment", "climate", "emissions", "pollution", "carbon"],
        "queries": [
            "Arctic environmental regulations shipping emissions {countries}",
            "IMO Arctic black carbon polar code shipping standards",
        ],
    },
    {
        "keywords": ["shipping", "vessel", "maritime", "port", "navigation", "escort"],
        "queries": ["Arctic maritime policy shipping regulations {countries}"],
    },
    {
        "keywords": ["sabotage", "cable", "infrastructure", "critical"],
        "queries": [
            "Arctic undersea cable infrastructure protection NATO",
            "critical infrastructure sabotage investigation international law",
        ],
    },
    {
        "keywords": ["gps", "gnss", "interference", "jamming", "disruption"],
        "queries": [
            "GPS GNSS interference Arctic Norway aviation shipping",
            "electronic warfare jamming international law response",
        ],
    },
    {
        "keywords": ["fishing", "fisheries", "detention", "enforcement"],
        "queries": [
            "Arctic fishing enforcement maritime boundary disputes",
            "Norway Russia fishing rights Barents Sea enforcement",
        ],
    },
    {
        "keywords": [
            "sanctions",
            "transshipment",
            "cargo",
            "port",
            "embargo",
            "reflag",
            "flag of convenience",
            "export control",
            "dual-use",
            "trade restriction",
            "economic pressure",
        ],
        "queries": [
            "Russia sanctions enforcement Arctic shipping transshipment",
            "port state control sanctions compliance Norway",
            "OFAC sanctions Arctic energy LNG enforcement",
            "EU sanctions Russia Arctic shipping reflagging evasion",
            "Arctic sanctions economic impact supply chain",
        ],
    },
    {
        "keywords": ["espionage", "research", "scientific", "openness"],
        "queries": ["Arctic research security espionage scientific cooperation"],
    },
    {
        "keywords": ["search", "rescue", "sar", "emergency", "distress", "vessel fire"],
        "queries": [
            "Arctic SAR Agreement search rescue coordination area responsibility",
            "IAMSAR manual search rescue region coordination {countries}",
        ],
    },
    {
        "keywords": ["working group", "excludes", "exclude", "council"],
        "queries": ["Arctic Council working group Russia exclusion cooperation"],
    },
    # Airspace / overflight / intercept — ICAO is controlling, not UNCLOS
    {
        "keywords": ["aircraft", "overflight", "airspace", "intercept", "adiz", "flight"],
        "queries": [
            "Chicago Convention ICAO overflight rights sovereign airspace Article 1 2",
            "ICAO Annex 2 rules of the air intercept procedures",
            "{country} airspace sovereignty overflight authorization military aircraft",
        ],
    },
    # Military exercises / SOFA
    {
        "keywords": ["exercise", "sofa", "status of forces", "joint exercise", "bilateral"],
        "queries": [
            "NATO SOFA status of forces agreement jurisdiction military exercises",
            "Norway United States defense cooperation agreement SDCA military",
        ],
    },
    # Data sharing / export controls
    {
        "keywords": ["data sharing", "export control", "itar", "ear", "dual-use", "classified", "technology transfer"],
        "queries": [
            "Export Administration Regulations EAR dual-use technology sharing Arctic",
            "ITAR defense articles technology transfer international cooperation",
        ],
    },
    # Port state / domestic enforcement
    {
        "keywords": ["port access", "port restriction", "harbour", "harbor", "dock", "berth",
                      "port ban", "deny entry", "port detention", "vessel inspection"],
        "queries": [
            "port state control authority domestic law restriction {country}",
            "Norway harbour act port access restrictions sanctions vessels",
            "Paris MOU port state control inspection Arctic vessels",
        ],
    },
    # Influence campaigns / election interference
    {
        "keywords": ["influence", "election", "interference", "disinformation", "propaganda",
                      "information warfare", "info ops", "electoral", "foreign assistance"],
        "queries": [
            "UN Charter Article 2(7) sovereignty non-interference prohibition",
            "{country} election law foreign interference criminal statutes",
            "influence operations disinformation international law response",
        ],
    },
    # Energy / resource extraction
    {
        "keywords": ["oil", "gas", "petroleum", "mining", "mineral", "extraction",
                      "drilling", "LNG", "hydrocarbon", "rare earth", "critical minerals"],
        "queries": [
            "UNCLOS continental shelf resource extraction rights EEZ {country}",
            "Arctic oil gas development environmental impact assessment law",
            "{country} mining permits Arctic resource extraction regulation",
        ],
    },
    # Sovereignty / boundary disputes
    {
        "keywords": ["sovereignty", "territorial claim", "maritime boundary", "boundary dispute",
                      "continental shelf claim", "CLCS", "overlapping claims", "FONOP"],
        "queries": [
            "UNCLOS maritime boundary delimitation Arctic {countries}",
            "continental shelf submission CLCS Arctic {country}",
            "Arctic territorial sovereignty dispute international law",
        ],
    },
    # Cyber operations
    {
        "keywords": ["cyber", "cyberattack", "hacking", "malware", "ransomware",
                      "GPS jamming", "GPS spoofing", "GNSS", "cable cutting"],
        "queries": [
            "Tallinn Manual international law cyber operations state responsibility",
            "critical infrastructure protection cyber attack Arctic law",
            "Arctic undersea cable protection international law jurisdiction",
        ],
    },
    # Scientific data sharing / NOAA
    {
        "keywords": ["NOAA", "scientific data", "research data", "data sharing agreement",
                      "multinational science", "research cooperation", "scientific program"],
        "queries": [
            "NOAA Arctic data sharing policy scientific cooperation restrictions",
            "EAR export control scientific research data Arctic",
            "international scientific research data governance consortium Arctic",
        ],
    },
    # Oil spill / environmental incident response
    {
        "keywords": ["oil spill", "spill response", "pollution incident", "environmental emergency",
                      "marine casualty", "grounding", "maritime accident"],
        "queries": [
            "OPRC Convention oil spill response Arctic procedure",
            "Arctic environmental emergency response notification {countries}",
            "marine pollution liability oil spill Arctic international law",
        ],
    },
    # Cable / infrastructure monitoring (distinct from sabotage)
    {
        "keywords": ["cable monitoring", "undersea monitoring", "seabed sensor",
                      "fiber optic monitoring", "infrastructure monitoring", "subsea surveillance"],
        "queries": [
            "UNCLOS Articles 112 113 submarine cable protection jurisdiction",
            "coastal state maritime zone monitoring authority EEZ continental shelf",
            "submarine cable surveillance international law coastal state consent",
        ],
    },
]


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

    # 4. Domain-specific queries from rule table
    lower_summary = scenario_summary.lower()
    countries_joined = " ".join(countries[:2])

    for rule in _DOMAIN_QUERY_RULES:
        if not any(kw in lower_summary for kw in rule["keywords"]):
            continue
        req = rule.get("country_required")
        if req and req.lower() not in lower_summary and req not in countries:
            continue
        for template in rule["queries"]:
            if "{country}" in template:
                for country in countries[:2]:
                    queries.append(
                        template.format(country=country, countries=countries_joined)
                    )
            else:
                queries.append(template.format(countries=countries_joined))

    # 5. Strategic context queries (for strategic implications, escalation, alliance impact)
    queries.append(
        f"Arctic strategic implications escalation risk {countries_joined}"
    )
    queries.append(
        f"NATO Arctic alliance coordination {countries_joined} response"
    )

    # 6. Historical precedent queries (search for past similar incidents)
    # Extract the core action type for precedent search
    _action_types = []
    for _act in actions[:2]:
        _desc = (_act.get("action", "") or _act.get("description", ""))[:60]
        if _desc:
            _action_types.append(_desc)
    if _action_types:
        queries.append(
            f"Arctic {_action_types[0]} historical incident precedent case"
        )
    else:
        queries.append(
            f"Arctic {safe_truncate(scenario_summary, 60)} historical precedent"
        )

    # 7. US policy position / diplomatic framing (for talking points)
    queries.append(
        f"US Arctic policy position {safe_truncate(scenario_summary, 80)}"
    )

    # Remove duplicates while preserving order, truncate to search API limit
    seen: set[str] = set()
    unique_queries: list[str] = []
    for q in queries:
        q_truncated = safe_truncate(q, 390)
        q_lower = q_truncated.lower().strip()
        if q_lower and q_lower not in seen and len(q_truncated) > 20:
            seen.add(q_lower)
            unique_queries.append(q_truncated)

    return unique_queries[:10]  # Cap at 10 — budget raised to 24 calls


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
                    include_domains=tiered.official_primary,
                    enable_highlights=True,
                    country_filter=country_filter,
                    query_type=query_type,
                ),
                timeout=25.0,
            )
            cascade_diag["passes_executed"].append("A")
            cascade_diag["pass_a_results"] = len(pass_a.sources)
            cascade_diag["total_api_calls"] += int(
                pass_a.diagnostics.get("web_api_calls", 1)
            )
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
                    include_domains=tiered.trusted_secondary,
                    enable_highlights=True,
                    country_filter=country_filter,
                    query_type=query_type,
                ),
                timeout=25.0,
            )
            cascade_diag["passes_executed"].append("B")
            cascade_diag["pass_b_results"] = len(pass_b.sources)
            cascade_diag["total_api_calls"] += int(
                pass_b.diagnostics.get("web_api_calls", 1)
            )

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
                    query_type=query_type,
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
            cascade_diag["total_api_calls"] += int(
                pass_c.diagnostics.get("web_api_calls", 1)
            )
            # Pass C is the unrestricted fallback: the earlier passes
            # (allowlisted) didn't find enough. Count as a rescue so
            # dashboards can alert on heavy reliance on unrestricted web.
            try:
                from app.metrics import record_rescue as _record_rescue_mqw

                _record_rescue_mqw("web_fallback")
            except ImportError:
                pass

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
    instrument_hint: str | None = None,
) -> EvidencePack:
    """
    Execute multiple web searches with different queries and merge results.

    Main query uses cascading tier-aware search.  Supplementary queries
    run sequentially with early stopping when main results are sufficient.

    Domain profiles narrow the allowlist based on query_type and instrument
    hints, improving result relevance and reducing noise.

    Args:
        query_type: "legal_provision" | "policy_position" | "factual" | "news" | None
        instrument_hint: detected legal instrument (e.g., "UNCLOS", "NATO")
    """
    # Use domain profiles to narrow the allowlist for this query
    from app.retrievers.domain_profiles import select_domains

    profiled_domains = select_domains(
        query_type=query_type,
        countries=countries,
        instrument_hint=instrument_hint,
    )
    # Use profiled domains if available, fall back to full allowlist
    effective_domains = profiled_domains if profiled_domains else allowed_domains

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
                    effective_domains,
                    api_key,
                    max_results=5,
                    keep_top_n=3,
                    search_depth="basic",
                    chunks_per_source=2,
                    country_filter=country_filter,
                    query_type=query_type,
                ),
                timeout=15.0,
            )
        except Exception as e:
            log.info("  ├ Multi-query[%d] %s: %s", idx, type(e).__name__, e)
            return None

    # Execute: cascading main search FIRST, then sequential supplementary
    # queries with early stopping.  This preserves Exa budget by only
    # spending on supplementary queries when the main result is insufficient.
    packs = []
    cascade_diagnostics = {}
    supplementary_used = 0
    queries_with_results: list[str] = []

    if queries:
        main_pack, cascade_diagnostics = await _cascading_main_search(
            queries[0], effective_domains, api_key, query_type, country_filter
        )
        if main_pack is not None:
            packs.append(main_pack)
            queries_with_results.append(queries[0])
        else:
            log.info("  ├ Multi-query[0/cascade] returned no results")

    # Supplementary queries: run sequentially, stop when we have enough.
    # "Enough" = main search returned ≥3 good chunks AND at least 2 unique sources.
    _MIN_MAIN_CHUNKS = 3
    _MIN_MAIN_SOURCES = 2
    _main_sufficient = (
        packs
        and len(packs[0].chunks) >= _MIN_MAIN_CHUNKS
        and len(packs[0].sources) >= _MIN_MAIN_SOURCES
    )

    from app.retrievers.exa_web import exa_call_budget, exa_circuit_open

    for i, q in enumerate(queries[1:], start=1):
        # Stop early if main was sufficient or budget/circuit is exhausted
        if _main_sufficient and supplementary_used >= 1:
            log.info(
                "  ├ Multi-query: stopping supplementary (main sufficient, %d rescue used)",
                supplementary_used,
            )
            break
        if exa_call_budget.get() <= 0 or exa_circuit_open.get():
            log.info("  ├ Multi-query: stopping supplementary (budget/circuit)")
            break

        r = await _supplementary_search(q, i)
        supplementary_used += 1
        if r is not None:
            packs.append(r)
            queries_with_results.append(q)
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
    merged.diagnostics["multi_query_supplementary_used"] = supplementary_used
    merged.diagnostics["queries_used"] = queries_with_results
    merged.diagnostics["web_cascade"] = cascade_diagnostics
    merged.diagnostics["web_budget_remaining"] = exa_call_budget.get()

    return merged
