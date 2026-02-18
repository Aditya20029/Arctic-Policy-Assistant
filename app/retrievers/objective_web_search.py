"""
Objective-aware web search: after objectives are retrieved, do targeted
web searches for objectives that lack curated evidence coverage.

This directly fills corpus gaps by searching for specific policy topics
rather than generic scenario text.
"""
import asyncio
import logging
from collections import defaultdict

from app.evidence import EvidencePack, Source, Chunk, merge_packs
from app.retrievers.tavily_web import tavily_web_evidence, web_source_id
from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)


def _find_under_evidenced_objectives(
    objectives: list[dict],
    evidence_chunks: list[dict],
    max_queries: int = 4,
) -> list[dict]:
    """
    Identify objectives that have little or no matching evidence in the curated chunks.
    Returns a list of objective dicts that need web evidence.
    """
    # Build a set of keywords per objective
    under_evidenced = []

    for obj in objectives:
        obj_text = obj.get("objective_text", "").lower()
        agency = obj.get("agency", "")
        country = obj.get("country", "")

        # Check how many evidence chunks mention key terms from this objective
        # Extract 3-4 key terms from the objective text
        words = [w for w in obj_text.split() if len(w) > 4]
        key_terms = words[:5]

        if not key_terms:
            continue

        # Count how many chunks contain at least 2 key terms
        match_count = 0
        for chunk in evidence_chunks:
            chunk_lower = chunk.get("text", "").lower()
            matches = sum(1 for t in key_terms if t in chunk_lower)
            if matches >= 2:
                match_count += 1

        # If fewer than 2 chunks match, this objective is under-evidenced
        if match_count < 2:
            under_evidenced.append({
                "objective": obj,
                "match_count": match_count,
                "key_terms": key_terms,
            })

    # Sort by match_count ascending (least evidence first)
    under_evidenced.sort(key=lambda x: x["match_count"])

    return under_evidenced[:max_queries]


def _build_objective_query(obj_info: dict) -> str:
    """Build a targeted web search query from an under-evidenced objective."""
    obj = obj_info["objective"]
    country = sanitize_text(obj.get("country", ""))
    agency = sanitize_text(obj.get("agency", ""))
    obj_text = sanitize_text(obj.get("objective_text", ""))

    # Build a focused query: country + agency + key objective terms
    # Truncate to 390 chars for Tavily limit
    query = f"{country} {agency} {safe_truncate(obj_text, 200)} Arctic policy"
    return safe_truncate(query, 390)


async def objective_aware_web_search(
    objectives: list[dict],
    evidence_chunks: list[dict],
    allowed_domains: list[str],
    api_key: str,
    max_queries: int = 3,
) -> EvidencePack:
    """
    Search the web for evidence specifically targeting under-evidenced objectives.
    Returns additional evidence to fill corpus gaps.
    """
    under_evidenced = _find_under_evidenced_objectives(
        objectives, evidence_chunks, max_queries=max_queries
    )

    if not under_evidenced:
        log.info("  ├ Objective-aware search: all objectives have sufficient evidence")
        return EvidencePack(sources=[], chunks=[], diagnostics={"obj_search": "not_needed"})

    log.info("  ├ Objective-aware search: %d under-evidenced objectives found", len(under_evidenced))

    # Build targeted queries
    queries = [_build_objective_query(info) for info in under_evidenced]

    # Execute searches in parallel — use basic depth for speed since these are supplemental
    coros = [
        tavily_web_evidence(
            query,
            allowed_domains,
            api_key,
            max_results=5,
            fetch_top_n=3,
            search_depth="basic",
            chunks_per_source=2,
        )
        for query in queries
    ]

    results = await asyncio.gather(*coros, return_exceptions=True)

    packs = []
    for i, res in enumerate(results):
        if isinstance(res, Exception):
            log.info("  ├ Objective-search[%d] failed: %s", i, res)
        else:
            packs.append(res)

    if not packs:
        return EvidencePack(
            sources=[], chunks=[],
            diagnostics={"obj_search": "all_failed", "obj_queries": len(queries)},
        )

    merged = packs[0]
    for pack in packs[1:]:
        merged = merge_packs(merged, pack)

    merged.diagnostics["obj_search_queries"] = len(queries)
    merged.diagnostics["obj_search_successful"] = len(packs)
    merged.diagnostics["under_evidenced_objectives"] = [
        f"{info['objective']['country']}/{info['objective']['agency']}" for info in under_evidenced
    ]

    log.info("  ├ Objective-aware search: %d chunks from %d queries", len(merged.chunks), len(packs))
    return merged
