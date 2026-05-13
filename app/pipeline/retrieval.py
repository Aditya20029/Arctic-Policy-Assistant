"""
Retrieval orchestration extracted from app.scenario_pipeline.

Contains the multi-source evidence retrieval pipeline:
objectives + curated (multi-vector) + web + relationship queries.
"""

import asyncio
import logging

from langfuse import observe

from app.config import (
    CURATED_DB_PATH,
    SCENARIO_MAX_CHUNKS,
    SCENARIO_TIMEOUT_S,
    MAX_WEB_QUERIES,
    LEGAL_ANCHOR_GATE_ENABLED,
    LEGAL_ANCHOR_GATE_MIN,
    load_allowlist_domains,
)
from app.evidence import EvidencePack, merge_packs
from app.guardrails.legal_anchor_gate import check_legal_anchors
from app.retrievers.curated_sqlite import curated_retrieve
from app.retrievers.query_pipeline import build_retrieval_plan
from app.retrievers.objectives_sqlite import retrieve_objectives
from app.retrievers.relationships import get_relationship_queries
from app.retrievers.objective_web_search import objective_aware_web_search
from app.retrievers.multi_query_web import multi_query_web_search
from app.retrievers.web_search import get_web_api_key
from app.pipeline.helpers import infer_legal_instrument_hint
from app.text_utils import sanitize_chunk

logger = logging.getLogger(__name__)


def _infer_instrument(scenario_summary: str) -> str | None:
    """Quick heuristic to detect a dominant legal instrument for domain profiling."""
    inferred = infer_legal_instrument_hint(scenario_summary)
    if inferred:
        return inferred
    lower = scenario_summary.lower()
    _INSTRUMENTS = [
        # UNCLOS — maritime law
        ("unclos", "UNCLOS"),
        ("law of the sea", "UNCLOS"),
        ("continental shelf", "UNCLOS"),
        ("exclusive economic zone", "UNCLOS"),
        ("eez", "UNCLOS"),
        ("territorial sea", "UNCLOS"),
        ("territorial waters", "UNCLOS"),
        ("high seas", "UNCLOS"),
        ("transit passage", "UNCLOS"),
        ("innocent passage", "UNCLOS"),
        ("freedom of navigation", "UNCLOS"),
        ("marine scientific research", "UNCLOS"),
        ("submarine cable", "UNCLOS"),
        ("undersea cable", "UNCLOS"),
        ("maritime boundary", "UNCLOS"),
        ("baseline", "UNCLOS"),
        # Svalbard
        ("svalbard treaty", "Svalbard Treaty"),
        ("spitsbergen", "Svalbard Treaty"),
        ("svalbard", "Svalbard Treaty"),
        # NATO
        ("nato", "NATO"),
        ("north atlantic treaty", "NATO"),
        ("article 5", "NATO"),
        ("allied", "NATO"),
        # IMO / Polar Code / MARPOL
        ("polar code", "Polar Code"),
        ("imo", "IMO"),
        ("marpol", "IMO"),
        ("mepc", "IMO"),
        ("shipping emissions", "IMO"),
        # ILO 169 / Indigenous
        ("ilo 169", "ILO 169"),
        ("indigenous", "ILO 169"),
        ("sami", "ILO 169"),
        ("sámi", "ILO 169"),
        ("fpic", "ILO 169"),
        ("consultation rights", "ILO 169"),
        # Arctic Council
        ("arctic council", "Arctic Council"),
        # UN Charter
        ("un charter", "UN Charter"),
        ("self-defense", "UN Charter"),
        ("self-defence", "UN Charter"),
        # Fisheries
        ("fisheries agreement", "CAOFA"),
        ("caofa", "CAOFA"),
        ("neafc", "CAOFA"),
        # ICAO / Airspace — MUST come after UNCLOS so airspace scenarios
        # match ICAO first (more specific) when both could apply
        ("chicago convention", "ICAO"),
        ("icao", "ICAO"),
        ("airspace", "ICAO"),
        ("overflight", "ICAO"),
        ("aircraft", "ICAO"),
        ("intercept", "ICAO"),
        ("adiz", "ICAO"),
        ("airspace violation", "ICAO"),
        ("airspace sovereignty", "ICAO"),
        # SAR
        ("search and rescue", "SAR Agreement"),
        ("sar agreement", "SAR Agreement"),
        ("rescue coordination", "SAR Agreement"),
        ("vessel fire", "SAR Agreement"),
        ("distress", "SAR Agreement"),
        ("emergency at sea", "SAR Agreement"),
        ("coast guard rescue", "SAR Agreement"),
        # Military / SOFA
        ("sofa", "NATO SOFA"),
        ("status of forces", "NATO SOFA"),
        ("military exercise", "NATO SOFA"),
        ("joint exercise", "NATO SOFA"),
        ("naval exercise", "NATO SOFA"),
        ("defense cooperation", "SDCA"),
        ("sdca", "SDCA"),
        ("bilateral defense", "SDCA"),
        ("supplementary defense", "SDCA"),
        # Export controls
        ("export control", "EAR"),
        ("itar", "ITAR"),
        ("arms export", "AECA"),
        ("dual-use", "EAR"),
        ("technology transfer", "EAR"),
        ("export license", "EAR"),
        ("classified data", "EAR"),
        ("data sharing", "EAR"),
        ("scientific data", "EAR"),
        ("noaa", "EAR"),
        ("wassenaar", "EAR"),
        # Sanctions
        ("sanctions", "OFAC"),
        ("ofac", "OFAC"),
        ("sanctioned vessel", "OFAC"),
        ("asset freeze", "OFAC"),
        # Port state
        ("port access", "UNCLOS"),
        ("port restriction", "UNCLOS"),
        ("harbour", "UNCLOS"),
        ("port ban", "UNCLOS"),
        ("port state control", "UNCLOS"),
        # Diplomatic
        ("vienna convention", "Vienna Convention"),
        ("diplomatic immunity", "Vienna Convention"),
        # Sovereignty / boundaries
        ("sovereignty dispute", "UNCLOS"),
        ("extended continental shelf", "UNCLOS"),
        ("clcs", "UNCLOS"),
    ]
    for kw, inst in _INSTRUMENTS:
        if kw in lower:
            return inst
    return None


def _infer_query_type(scenario_summary: str) -> str | None:
    """Quick heuristic to infer query_type for cascade thresholds.

    This runs before curated retrieval (which does full constraint extraction),
    so we use simple keyword matching for the cascade search policy.
    """
    lower = scenario_summary.lower()
    legal_kw = [
        "treaty",
        "law",
        "statute",
        "regulation",
        "convention",
        "unclos",
        "ilo 169",
        "legal",
        "jurisdiction",
        "sovereignty",
        "territorial",
    ]
    news_kw = ["breaking", "reported", "news", "media reports", "according to reports"]
    if any(kw in lower for kw in legal_kw):
        return "legal_provision"
    if any(kw in lower for kw in news_kw):
        return "news"
    return "factual"


def _tier1_density(pack: EvidencePack) -> float:
    """Fraction of sources with tier-1 authority (1A or 1B)."""
    if not pack.sources:
        return 0.0
    tier1 = sum(
        1
        for s in pack.sources
        if getattr(s, "authority_sub_tier", None) in ("1A", "1B")
    )
    return tier1 / len(pack.sources)


def _web_quality_guard(
    curated_pack: EvidencePack,
    merged_pack: EvidencePack,
    web_pack: EvidencePack,
) -> tuple[EvidencePack, bool]:
    """Suppress web results if they significantly dilute tier-1 evidence density.

    Returns (pack_to_use, was_suppressed).
    Suppression triggers when:
    - Curated tier-1 density is already strong (>= 0.5)
    - AND web dilutes it by more than 20 percentage points
    """
    curated_density = _tier1_density(curated_pack)
    merged_density = _tier1_density(merged_pack)
    dilution = curated_density - merged_density

    # Don't suppress if web brought in legal authority sources (treaty text, statutes)
    _web_has_legal = any(
        getattr(s, "doc_type", "") in ("treaty_text", "statute_regulation")
        or getattr(s, "authority_sub_tier", "") == "1A"
        for s in web_pack.sources
    )
    if curated_density >= 0.5 and dilution > 0.20 and not _web_has_legal:
        logger.info(
            f"  ├ Web quality guard: SUPPRESSED — tier-1 density "
            f"{curated_density:.0%} → {merged_density:.0%} (dilution={dilution:.0%})"
        )
        return curated_pack, True
    if curated_density >= 0.5 and dilution > 0.20 and _web_has_legal:
        logger.info(
            f"  ├ Web quality guard: KEPT despite dilution — web brought legal authority "
            f"(density {curated_density:.0%} → {merged_density:.0%})"
        )
        return merged_pack, False

    if dilution > 0:
        logger.info(
            f"  ├ Web quality guard: OK — tier-1 density "
            f"{curated_density:.0%} → {merged_density:.0%} (dilution={dilution:.0%}, within tolerance)"
        )
    return merged_pack, False


@observe(name="retrieve-scenario-evidence")
async def retrieve_scenario_evidence(
    search_query: str,
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    use_web: bool,
) -> tuple[list, EvidencePack]:
    """Shared retrieval pipeline: objectives + curated (multi-vector) + web + relationship queries."""
    # Set per-scenario Exa call budget
    if use_web:
        from app.config import EXA_MAX_CALLS_PER_SCENARIO
        from app.retrievers.exa_web import (
            exa_call_budget,
            exa_circuit_open,
            _consecutive_429s,
        )

        exa_call_budget.set(EXA_MAX_CALLS_PER_SCENARIO)
        exa_circuit_open.set(False)
        _consecutive_429s.set(0)

    async def get_objectives():
        main_objs = await asyncio.to_thread(
            retrieve_objectives, CURATED_DB_PATH, search_query, countries, 40
        )
        # Supplementary retrieval for acting countries — use the action
        # description as the query to surface objectives about what the
        # actor IS DOING (e.g., "Russia controls NSR transit") rather than
        # what the scenario means for the affected party.
        if actions:
            seen_ids = {o.objective_id for o in main_objs}
            for act in actions[:3]:
                actor = (act.get("actor") or "").strip()
                action_text = act.get("action") or ""
                if not actor or not action_text:
                    continue
                actor_query = f"{actor} {action_text} Arctic policy objectives"
                actor_objs = await asyncio.to_thread(
                    retrieve_objectives, CURATED_DB_PATH, actor_query, [actor], 8
                )
                for o in actor_objs:
                    if o.objective_id not in seen_ids:
                        main_objs.append(o)
                        seen_ids.add(o.objective_id)
        return main_objs

    # Scenario-level query fan-out: actions + bilateral relationships.
    # This is *orchestration* decomposition (scenario-specific), distinct from the
    # *linguistic* decomposition the planner does (sub-queries, HyDE, routing).
    sub_queries = [search_query]
    if len(actions) >= 2:
        for action in actions[:5]:
            action_text = action.get("action", "")
            if action_text and len(action_text) > 15:
                sub_q = f"{scenario_summary} {action_text}"
                if sub_q != search_query:
                    sub_queries.append(sub_q)

    # Relationship-aware retrieval (sync DB call — run off event loop)
    try:
        rel_queries = await asyncio.to_thread(
            get_relationship_queries, CURATED_DB_PATH, countries, 3
        )
        if rel_queries:
            sub_queries.extend(rel_queries)
            logger.info(f"  ├ Relationship queries: {len(rel_queries)} added")
    except Exception as e:
        logger.debug("Relationship query expansion failed (non-fatal): %s", e)

    async def get_curated(q: str, k: int, plan=None):
        return await asyncio.to_thread(
            curated_retrieve, CURATED_DB_PATH, q, k, countries, plan
        )

    main_k = SCENARIO_MAX_CHUNKS
    sub_k = max(6, SCENARIO_MAX_CHUNKS // 2)

    # Pre-build retrieval plans for ALL sub-queries in parallel.
    # Without this, each curated_retrieve() thread independently calls
    # _query_understanding() (an 8s LLM call), adding ~10-15s per sub-query
    # due to OpenAI rate limiting across concurrent threads.
    # With pre-building: one parallel batch of LLM calls (~12s total),
    # then all curated_retrieve() calls run BM25+FAISS only (~5s each).
    _plan_tasks = [
        asyncio.to_thread(
            build_retrieval_plan, sq, main_k if i == 0 else sub_k
        )
        for i, sq in enumerate(sub_queries)
    ]
    _plan_results = await asyncio.gather(*_plan_tasks, return_exceptions=True)
    _plans: dict[int, object] = {}
    for i, result in enumerate(_plan_results):
        if isinstance(result, Exception):
            logger.debug("Plan build failed for sub-query %d (non-fatal): %s", i, result)
        else:
            _plans[i] = result

    primary_plan = _plans.get(0)

    # ── Phase 1: Curated-first — run curated + objectives before web ──
    obj_task = asyncio.create_task(get_objectives())
    curated_tasks = [
        asyncio.create_task(get_curated(sub_queries[0], main_k, primary_plan))
    ]
    for i, sq in enumerate(sub_queries[1:], start=1):
        curated_tasks.append(
            asyncio.create_task(get_curated(sq, sub_k, _plans.get(i)))
        )

    try:
        objectives = await obj_task
    except Exception as e:
        logger.warning(f"  ├ Objectives retrieval failed: {e}")
        objectives = []

    curated_results = await asyncio.gather(*curated_tasks, return_exceptions=True)
    curated_pack = EvidencePack(sources=[], chunks=[], diagnostics={})
    for i, result in enumerate(curated_results):
        if isinstance(result, Exception):
            logger.warning(f"  ├ Curated sub-query {i} failed: {result}")
            continue
        curated_pack = merge_packs(curated_pack, result)

    if len(sub_queries) > 1:
        logger.info(
            f"  ├ Multi-query: {len(sub_queries)} sub-queries → {len(curated_pack.chunks)} merged chunks"
        )

    # ── Thin-result reformulation: if curated < 6 chunks, try broader query ──
    if len(curated_pack.chunks) < 6 and len(curated_pack.chunks) > 0:
        try:
            # Drop constraints and retry with a broader query
            _broad_query = scenario_summary[:200]
            if _broad_query != sub_queries[0]:
                _broad_pack = await asyncio.to_thread(
                    curated_retrieve, CURATED_DB_PATH, _broad_query, sub_k, countries
                )
                if _broad_pack.chunks:
                    _before = len(curated_pack.chunks)
                    curated_pack = merge_packs(curated_pack, _broad_pack)
                    logger.info(
                        "  ├ Thin-result reformulation: %d → %d chunks",
                        _before,
                        len(curated_pack.chunks),
                    )
        except Exception as e:
            logger.debug("Thin-result reformulation failed (non-fatal): %s", e)

    # ── Phase 2: Decide web budget based on curated sufficiency ──
    # Strong curated = skip web entirely (0 Exa calls).
    # Moderate = 1-2 calls.  Weak = full budget.
    _curated_density = _tier1_density(curated_pack)
    _curated_chunks = len(curated_pack.chunks)
    _curated_sources = len(curated_pack.sources)

    _WEB_SKIP_DENSITY = 0.5  # tier-1 density above which we skip web
    _WEB_SKIP_MIN_CHUNKS = 12  # minimum chunks for "strong curated"
    _WEB_SKIP_MIN_SOURCES = 4  # minimum unique sources for "strong curated"

    _web_gated_out = False
    _query_type = _infer_query_type(scenario_summary)
    _instrument = _infer_instrument(scenario_summary)
    if use_web:
        # Check if curated results have actual legal authority, not just volume
        _has_legal_authority = any(
            getattr(s, "authority_sub_tier", "") in ("1A", "1B")
            and getattr(s, "doc_type", "") in ("treaty_text", "statute_regulation")
            for s in curated_pack.sources
        )
        curated_strong = (
            _curated_density >= _WEB_SKIP_DENSITY
            and _curated_chunks >= _WEB_SKIP_MIN_CHUNKS
            and _curated_sources >= _WEB_SKIP_MIN_SOURCES
            and _has_legal_authority  # MUST have binding law, not just policy volume
        )
        # Note: removed the legal_provision soft gate that skipped web when
        # tier1>=3 and chunks>=30. It was too aggressive — gated out web even
        # when curated density was only 0.20, causing loss of primary government
        # sources that improve claim grounding and risk calibration. The standard
        # density >= 0.5 gate is sufficient; Exa budget of 12 handles the cost.

        # Per-country coverage check: override curated_strong if ANY
        # country in the scenario has zero curated evidence.  This
        # prevents a strong Norway corpus from gating out web search for
        # Spain (or any other actor with no curated coverage).
        #
        # Coverage is checked via publisher_country metadata AND chunk text
        # content — a RAND report (publisher=US) analyzing Russia's strategy
        # should count as Russia coverage.
        _zero_coverage_countries: list[str] = []
        if curated_strong and len(countries) > 1:
            _covered_countries: set[str] = set()
            for _src in curated_pack.sources:
                _pc = getattr(_src, "publisher_country", None) or ""
                if _pc:
                    _covered_countries.add(_pc)
            # Also check chunk-level country references via source metadata
            _source_countries = {
                getattr(s, "source_id", ""): getattr(s, "publisher_country", "") or ""
                for s in curated_pack.sources
            }
            for _ch in curated_pack.chunks:
                _sc = _source_countries.get(getattr(_ch, "source_id", ""), "")
                if _sc:
                    _covered_countries.add(_sc)

            # Content-based coverage: scan chunk text for country name mentions.
            # This catches cases where a US think-tank report discusses Russia's
            # Arctic policy — publisher_country is US but content covers Russia.
            _uncovered = [_c for _c in countries if _c not in _covered_countries]
            if _uncovered:
                from app.retrievers.country_normalization import CANONICAL_COUNTRIES

                # Build reverse map: canonical → set of aliases for uncovered countries
                _alias_map: dict[str, list[str]] = {}
                for alias, canonical in CANONICAL_COUNTRIES.items():
                    if canonical in _uncovered:
                        _alias_map.setdefault(canonical, []).append(alias)
                # Also add canonical name itself (lowercased)
                for _uc in _uncovered:
                    _alias_map.setdefault(_uc, []).append(_uc.lower())
                # Sample up to 30 chunks to avoid excessive scanning
                _sample_chunks = curated_pack.chunks[:30]
                _combined_text = " ".join(
                    getattr(_ch, "text", "").lower() for _ch in _sample_chunks
                )
                for _uc in list(_uncovered):
                    aliases = _alias_map.get(_uc, [_uc.lower()])
                    if any(a in _combined_text for a in aliases):
                        _covered_countries.add(_uc)

            for _c in countries:
                if _c not in _covered_countries:
                    _zero_coverage_countries.append(_c)
            if _zero_coverage_countries:
                curated_strong = False
                logger.info(
                    "  ├ Curated-first gate: OVERRIDE — zero curated coverage for %s",
                    _zero_coverage_countries,
                )

        if curated_strong:
            _web_gated_out = True
            logger.info(
                "  ├ Curated-first gate: SKIP web (density=%.2f, chunks=%d, sources=%d)",
                _curated_density,
                _curated_chunks,
                _curated_sources,
            )
        else:
            logger.info(
                "  ├ Curated-first gate: RUN web (density=%.2f, chunks=%d, sources=%d%s)",
                _curated_density,
                _curated_chunks,
                _curated_sources,
                f", zero_coverage={_zero_coverage_countries}"
                if _zero_coverage_countries
                else "",
            )

    pack = curated_pack
    web_pack = None
    _web_diag: dict = {
        "web_requested": use_web,
        "web_gated_out": _web_gated_out,
        "web_used": False,
        "web_source_count": 0,
        "web_chunk_count": 0,
        "quality_guard_suppressed": False,
        "quality_guard_reason": None,
        "curated_tier1_density": round(_curated_density, 3),
        "curated_chunks": _curated_chunks,
        "curated_sources": _curated_sources,
        "merged_tier1_density": None,
    }

    # ── Phase 3: Run web search only if curated was insufficient ──
    if use_web and not _web_gated_out:
        allowlist = load_allowlist_domains()
        try:
            web_pack = await asyncio.wait_for(
                multi_query_web_search(
                    scenario_summary,
                    actions,
                    countries,
                    allowlist,
                    get_web_api_key(),
                    country_filter=countries,
                    query_type=_query_type,
                    instrument_hint=_instrument,
                ),
                timeout=SCENARIO_TIMEOUT_S * 0.5,
            )
            pack = merge_packs(curated_pack, web_pack)
            _web_diag["web_used"] = True
            _web_diag["web_source_count"] = len(web_pack.sources)
            _web_diag["web_chunk_count"] = len(web_pack.chunks)
            logger.info(f"  ├ Web: {len(web_pack.chunks)} chunks merged")
        except Exception as e:
            logger.info(f"  ├ Web: failed ({type(e).__name__}: {e})")

    # ── Retrieval quality guard: suppress web if it dilutes tier-1 evidence ──
    if web_pack and web_pack.chunks and curated_pack.chunks:
        pack, _suppressed = _web_quality_guard(curated_pack, pack, web_pack)
        _web_diag["merged_tier1_density"] = round(_tier1_density(pack), 3)
        if _suppressed:
            _web_diag["quality_guard_suppressed"] = True
            _web_diag["quality_guard_reason"] = "tier1_dilution"
            _web_diag["web_used"] = False
            # Reset web_pack so objective-aware web search is also skipped
            web_pack = None

    # Objective-aware web search -- runs AFTER curated+web merge (needs both objectives and evidence)
    # but with a tighter timeout since it's supplemental
    # Skip if web was suppressed by quality guard (web_pack is None)
    if use_web and web_pack is not None and objectives and pack.chunks:
        try:
            obj_dicts = [
                {
                    "country": o.country,
                    "agency": o.agency,
                    "objective_text": o.objective_text,
                }
                for o in objectives
            ]
            _ev_persp_map = {s.source_id: s.source_perspective for s in pack.sources}
            ev_dicts = [
                {
                    "source_id": c.source_id,
                    "text": sanitize_chunk(c.text),
                    "source_perspective": _ev_persp_map.get(c.source_id, "unknown"),
                }
                for c in pack.chunks
            ]
            obj_web_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    obj_dicts,
                    ev_dicts,
                    load_allowlist_domains(),
                    get_web_api_key(),
                    max_queries=min(MAX_WEB_QUERIES, 6),
                ),
                timeout=SCENARIO_TIMEOUT_S * 0.25,
            )
            if obj_web_pack.chunks:
                pack = merge_packs(pack, obj_web_pack)
                logger.info(
                    f"  ├ Objective-aware web: {len(obj_web_pack.chunks)} extra chunks"
                )
        except Exception as e:
            logger.info(f"  ├ Objective-aware web: skipped ({type(e).__name__}: {e})")

    # ── Legal anchor corrective retrieval ──
    # Chat already checks for anchor-quality legal chunks; scenario retrieval should
    # do the same so legal-provision cases do not compose from policy commentary alone.
    if LEGAL_ANCHOR_GATE_ENABLED:
        _lag = check_legal_anchors(
            pack,
            query_type=_query_type,
            min_anchors=LEGAL_ANCHOR_GATE_MIN,
        )
        pack.diagnostics["legal_anchor_gate"] = _lag
        pack.diagnostics["legal_anchor_anchor_chunk_ids"] = _lag.get(
            "anchor_chunk_ids", []
        )
        if not _lag["sufficient"]:
            logger.info(
                "  ├ Legal anchor gate: insufficient anchors (%d) — corrective retrieval",
                _lag["anchor_count"],
            )
            # Domain-specific corrective queries — search for the RIGHT legal text
            _DOMAIN_CORRECTIVE_QUERIES = {
                "ICAO": "Chicago Convention ICAO airspace overflight rights Annex 2 rules of the air",
                "SAR Agreement": "Arctic SAR Agreement search rescue coordination area responsibility",
                "NATO SOFA": "NATO Status of Forces Agreement SOFA jurisdiction personnel exercises",
                "SDCA": "Supplementary Defense Cooperation Agreement Norway United States SDCA",
                "EAR": "Export Administration Regulations EAR dual-use technology controls",
                "ITAR": "International Traffic in Arms Regulations ITAR defense articles",
                "AECA": "Arms Export Control Act AECA 22 USC authorization",
                "IMO": "IMO MEPC MARPOL emissions regulation Arctic shipping",
            }
            corrective_query = _lag.get("corrective_hint") or _DOMAIN_CORRECTIVE_QUERIES.get(
                _instrument or "",
                f"{_instrument or 'treaty'} full text article provisions",
            )
            try:
                corrective_curated = await asyncio.wait_for(
                    get_curated(f"{scenario_summary} {corrective_query}", sub_k),
                    timeout=SCENARIO_TIMEOUT_S * 0.15,
                )
                if corrective_curated.chunks:
                    pack = merge_packs(pack, corrective_curated)
                    logger.info(
                        "  ├ Legal anchor corrective curated: %d chunks",
                        len(corrective_curated.chunks),
                    )
            except Exception as e:
                logger.info(
                    "  ├ Legal anchor corrective curated: skipped (%s: %s)",
                    type(e).__name__,
                    e,
                )

            _lag = check_legal_anchors(
                pack,
                query_type=_query_type,
                min_anchors=LEGAL_ANCHOR_GATE_MIN,
            )
            pack.diagnostics["legal_anchor_gate"] = _lag
            pack.diagnostics["legal_anchor_anchor_chunk_ids"] = _lag.get(
                "anchor_chunk_ids", []
            )

            if (
                use_web
                and not _lag["sufficient"]
                and not _web_gated_out
                and get_web_api_key()
            ):
                try:
                    allowlist = load_allowlist_domains()
                    # Build country-aware corrective query so bilateral
                    # scenarios pull legal authority for all involved parties
                    _corrective_summary = f"{scenario_summary} {corrective_query}"
                    corrective_web = await asyncio.wait_for(
                        multi_query_web_search(
                            _corrective_summary,
                            actions,
                            countries,
                            allowlist,
                            get_web_api_key(),
                            country_filter=countries,
                            query_type="legal_provision",
                            instrument_hint=_instrument,
                        ),
                        timeout=SCENARIO_TIMEOUT_S * 0.15,
                    )
                    if corrective_web.chunks:
                        pack = merge_packs(pack, corrective_web)
                        logger.info(
                            "  ├ Legal anchor corrective web: %d chunks",
                            len(corrective_web.chunks),
                        )
                except Exception as e:
                    logger.info(
                        "  ├ Legal anchor corrective web: skipped (%s: %s)",
                        type(e).__name__,
                        e,
                    )

                _lag = check_legal_anchors(
                    pack,
                    query_type=_query_type,
                    min_anchors=LEGAL_ANCHOR_GATE_MIN,
                )
                pack.diagnostics["legal_anchor_gate"] = _lag
                pack.diagnostics["legal_anchor_anchor_chunk_ids"] = _lag.get(
                    "anchor_chunk_ids", []
                )

    # ── Domain-aware content enrichment: fetch known high-value URLs ──
    # When the scenario involves thin-coverage domains (sanctions, economic)
    # and Exa budget remains, use get_contents() on curated reference URLs
    # to pull authoritative full text that search alone might miss.
    if use_web and not _web_gated_out and get_web_api_key():
        from app.retrievers.exa_web import exa_call_budget, exa_circuit_open
        from app.pipeline.content_enrichment import enrich_from_known_urls

        _budget_left = exa_call_budget.get()
        # Reserve 2 calls for re-search (runs after retrieval returns)
        _RESEARCH_RESERVE = 2
        _enrichment_budget = max(0, _budget_left - _RESEARCH_RESERVE)
        if _enrichment_budget >= 1 and not exa_circuit_open.get():
            try:
                enrichment_pack = await asyncio.wait_for(
                    enrich_from_known_urls(
                        scenario_summary,
                        countries,
                        get_web_api_key(),
                        existing_source_ids={s.source_id for s in pack.sources},
                        max_calls=min(_enrichment_budget, 2),
                    ),
                    timeout=15.0,
                )
                if enrichment_pack and enrichment_pack.chunks:
                    pack = merge_packs(pack, enrichment_pack)
                    logger.info(
                        f"  ├ Content enrichment: {len(enrichment_pack.chunks)} chunks from {len(enrichment_pack.sources)} known URLs"
                    )
            except Exception as e:
                logger.info(
                    f"  ├ Content enrichment: skipped ({type(e).__name__}: {e})"
                )

    # ── Attach web policy diagnostics + Exa spend telemetry to pack ──
    if use_web:
        from app.retrievers.exa_web import exa_call_budget, exa_circuit_open

        _budget_start = EXA_MAX_CALLS_PER_SCENARIO if use_web else 0
        _budget_remaining = exa_call_budget.get()
        _web_diag["exa_budget_start"] = _budget_start
        _web_diag["exa_budget_remaining"] = _budget_remaining
        _web_diag["exa_calls_used"] = _budget_start - _budget_remaining
        _web_diag["exa_circuit_open"] = exa_circuit_open.get()
    pack.diagnostics["web_policy"] = _web_diag

    # ── Retrieval quality metrics ──
    try:
        from app.analysis.retrieval_quality import compute_retrieval_quality

        pack.diagnostics["retrieval_quality"] = compute_retrieval_quality(
            pack.chunks,
            pack.sources,
            countries,
        )
    except Exception as e:
        logger.debug("Retrieval quality metrics failed (non-fatal): %s", e)

    return objectives, pack
