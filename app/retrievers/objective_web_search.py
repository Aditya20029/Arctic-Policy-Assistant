"""
Objective-aware web search: after objectives are retrieved, do targeted
web searches for objectives that lack curated evidence coverage.

This directly fills corpus gaps by searching for specific policy topics
rather than generic scenario text.
"""

import asyncio
import logging

from app.evidence import EvidencePack, merge_packs
from app.retrievers.web_search import web_evidence
from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)

_OBJECTIVE_STOP_WORDS = frozenset(
    {
        # Modal/auxiliary verbs — no content value in key term extraction
        "shall",
        "should",
        "would",
        "could",
        "might",
        # Prepositions / conjunctions
        "under",
        "within",
        "through",
        "between",
        "against",
        "during",
        "after",
        "before",
        "about",
        "across",
        "along",
        "toward",
        "without",
        "beyond",
        "despite",
        # Determiners / pronouns
        "their",
        "which",
        "where",
        "there",
        "these",
        "those",
        "other",
        "another",
        "every",
        "either",
        # Participle fillers
        "being",
        "having",
        "making",
        "taking",
        "including",
        "using",
        "based",
        "given",
        "ensure",
        "support",
    }
)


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
        obj.get("agency", "")
        obj.get("country", "")

        # Check how many evidence chunks mention key terms from this objective
        # Extract content words only — skip common stop words and short tokens
        words = [
            w for w in obj_text.split() if len(w) > 4 and w not in _OBJECTIVE_STOP_WORDS
        ]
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
            under_evidenced.append(
                {
                    "objective": obj,
                    "match_count": match_count,
                    "key_terms": key_terms,
                }
            )

    # Sort by match_count ascending (least evidence first)
    under_evidenced.sort(key=lambda x: x["match_count"])

    return under_evidenced[:max_queries]


def _build_objective_query(obj_info: dict) -> str:
    """Build a targeted web search query from an under-evidenced objective.

    Uses pre-extracted key_terms (content words) rather than raw objective_text,
    which may contain document fragments that produce nonsense search queries.
    """
    obj = obj_info["objective"]
    country = sanitize_text(obj.get("country", ""))
    agency = sanitize_text(obj.get("agency", ""))

    # Use pre-extracted key terms (already filtered for stop words and short tokens)
    # rather than raw objective_text which may be a document fragment
    key_terms = obj_info.get("key_terms", [])
    if key_terms:
        terms_str = " ".join(key_terms[:5])
    else:
        # Fallback: extract key terms from objective_text directly
        obj_text = sanitize_text(obj.get("objective_text", "")).lower()
        words = [
            w for w in obj_text.split()
            if len(w) > 4 and w not in _OBJECTIVE_STOP_WORDS
        ]
        terms_str = " ".join(words[:5])

    # Build a focused query: country + agency + key terms + domain qualifier
    query = f"{country} {agency} {terms_str} Arctic policy"
    return safe_truncate(query, 390)


async def objective_aware_web_search(
    objectives: list[dict],
    evidence_chunks: list[dict],
    allowed_domains: list[str],
    api_key: str,
    max_queries: int = 3,
    per_query_timeout: float = 12.0,
) -> EvidencePack:
    """
    Search the web for evidence specifically targeting under-evidenced objectives.
    Returns additional evidence to fill corpus gaps.

    Uses basic search + advanced extract for best quality on supplemental queries.
    Each query has its own 12s timeout so one slow extract can't kill the whole batch.
    """
    under_evidenced = _find_under_evidenced_objectives(
        objectives, evidence_chunks, max_queries=max_queries
    )

    if not under_evidenced:
        log.info("  ├ Objective-aware search: all objectives have sufficient evidence")
        return EvidencePack(
            sources=[], chunks=[], diagnostics={"obj_search": "not_needed"}
        )

    log.info(
        "  ├ Objective-aware search: %d under-evidenced objectives found",
        len(under_evidenced),
    )

    # Build targeted queries + extract country filters
    queries = [_build_objective_query(info) for info in under_evidenced]
    country_filters = [
        [sanitize_text(info["objective"].get("country", ""))]
        if info["objective"].get("country")
        else None
        for info in under_evidenced
    ]

    # Wrap each query in its own timeout so one slow extract doesn't kill the batch
    async def _search_with_timeout(
        query: str, idx: int, country_filter: list[str] | None
    ) -> EvidencePack | None:
        try:
            return await asyncio.wait_for(
                web_evidence(
                    query,
                    allowed_domains,
                    api_key,
                    max_results=5,
                    keep_top_n=2,  # fewer results = faster
                    search_depth="basic",  # fast search (supplemental); router maps to "keyword" for Exa
                    chunks_per_source=2,
                    country_filter=country_filter,
                    enable_highlights=True,
                ),
                timeout=per_query_timeout,
            )
        except Exception as e:
            log.info("  ├ Objective-search[%d] %s: %s", idx, type(e).__name__, e)
            return None

    # Execute searches in parallel — each with independent timeout
    results = await asyncio.gather(
        *[
            _search_with_timeout(q, i, cf)
            for i, (q, cf) in enumerate(zip(queries, country_filters))
        ]
    )

    packs = [r for r in results if r is not None and r.chunks]

    if not packs:
        return EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"obj_search": "all_failed", "obj_queries": len(queries)},
        )

    merged = packs[0]
    for pack in packs[1:]:
        merged = merge_packs(merged, pack)

    merged.diagnostics["obj_search_queries"] = len(queries)
    merged.diagnostics["obj_search_successful"] = len(packs)
    merged.diagnostics["under_evidenced_objectives"] = [
        f"{info['objective']['country']}/{info['objective']['agency']}"
        for info in under_evidenced
    ]

    log.info(
        "  ├ Objective-aware search: %d chunks from %d queries",
        len(merged.chunks),
        len(packs),
    )
    return merged
