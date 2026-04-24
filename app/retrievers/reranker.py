"""
Multi-provider reranker for retrieved chunks.

After hybrid retrieval returns k candidates, this module scores each (query, chunk)
pair for relevance, then reorders by score.

Providers:
  - "openai" (default): LLM-based cross-encoder using gpt-5-nano
  - "cohere": Cohere Rerank API (purpose-built, faster, cheaper)

Fallback chain: Cohere → LLM → preserve original order (no hard failure).

Enhancements:
- Query-type aware scoring rubrics (legal_provision, comparison, factual, analytical)
- Instrument/treaty context hints for domain-aware scoring
- Near-duplicate chunk detection (pre-LLM) to save tokens and reduce noise
- Provider-agnostic score normalization (0.0-1.0 with clamping)
"""

import asyncio
import json
import random
import re
import threading
from langfuse import observe
import logging

from app.llm.client import (
    get_openai_client,
    extract_response_text,
    extract_reasoning,
    record_usage,
    llm_call_with_retry,
)
from app.evidence import EvidencePack, Chunk
from app.metrics import observe_lane_async as _observe_lane_async
from app.text_utils import sanitize_chunk, safe_truncate, sanitize_evidence_text
from app.config import (
    DEDUP_SIMILARITY_THRESHOLD as _DEDUP_SIMILARITY_THRESHOLD,
    DEDUP_TEXT_CAP as _DEDUP_TEXT_CAP,
    RERANK_PROVIDER,
    COHERE_API_KEY,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Score normalization (provider-agnostic, single source of truth)
# ---------------------------------------------------------------------------


def _normalize_rerank_score(raw: float, provider: str) -> float:
    """Map any provider's rerank score to 0.0-1.0 with clamping.

    - Cohere Rerank v3.5: outputs are already 0.0-1.0 relevance scores.
    - OpenAI LLM reranker: prompted for 0.0-1.0 scores.
    - Future providers: add mapping here to maintain a consistent scale.
    """
    return max(0.0, min(1.0, float(raw)))


# ---------------------------------------------------------------------------
# Cohere Rerank provider
# ---------------------------------------------------------------------------

_cohere_client = None
_cohere_lock = threading.Lock()


def _get_cohere_client():
    """Lazy-init Cohere async client singleton (thread-safe)."""
    global _cohere_client
    if _cohere_client is not None:
        return _cohere_client
    with _cohere_lock:
        if _cohere_client is None:
            import cohere

            _cohere_client = cohere.AsyncClientV2(api_key=COHERE_API_KEY)
        return _cohere_client


async def _cohere_rerank(
    query: str,
    chunks: list[Chunk],
    top_n: int | None = None,
) -> dict[int, float]:
    """Score chunks using Cohere Rerank API.

    Returns {chunk_index: normalized_score} dict.
    Raises on failure (caller handles fallback).

    Cohere-specific retry: retry 429 with exponential backoff (max 2 retries).
    Do NOT retry other 4xx (those are client errors).
    """
    if not COHERE_API_KEY:
        raise ValueError("COHERE_API_KEY not configured")

    documents = [sanitize_chunk(c.text)[:4096] for c in chunks]
    client = _get_cohere_client()

    last_exc = None
    for attempt in range(3):  # max 2 retries = 3 total attempts
        try:
            resp = await asyncio.wait_for(
                client.rerank(
                    model="rerank-v3.5",
                    query=query,
                    documents=documents,
                    top_n=top_n or len(documents),
                ),
                timeout=30.0,
            )

            score_map: dict[int, float] = {}
            for result in resp.results:
                score_map[result.index] = _normalize_rerank_score(
                    result.relevance_score,
                    "cohere",
                )

            return score_map

        except Exception as exc:
            last_exc = exc
            # Only retry 429 (rate limit) — fail fast on other errors. Cohere
            # SDK shapes vary: status_code on the exc itself, on a nested
            # .response attribute, or under .status. Check all known paths
            # so a rate-limit doesn't quietly fall through to a hard failure.
            status = (
                getattr(exc, "status_code", None)
                or getattr(getattr(exc, "response", None), "status_code", None)
                or getattr(exc, "status", None)
            )
            if status == 429 and attempt < 2:
                delay = (2**attempt) + random.uniform(0, 0.5)
                log.warning(
                    "Cohere rerank rate-limited (attempt %d/3), retrying in %.1fs",
                    attempt + 1,
                    delay,
                )
                await asyncio.sleep(delay)
                continue
            raise

    raise last_exc  # type: ignore[misc]


RERANK_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "relevance": {
                        "type": "number",
                        "description": "0.0-1.0 relevance score",
                    },
                },
                "required": ["index", "relevance"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["scores"],
    "additionalProperties": False,
}

_RERANK_PROMPT_BASE = """You are a relevance scorer for Arctic legal and policy retrieval.
Given a query and a list of text chunks, score each chunk's relevance to the query.

Score 0.0-1.0:
- 1.0: Directly answers the query with binding legal authority (treaty text, statute, regulation) or specific policy details
- 0.8-0.9: Contains the exact legal instrument, article, or official policy that governs the question
- 0.7-0.8: Highly relevant, contains key information about the specific actors or jurisdictions in the query
- 0.4-0.6: Somewhat relevant, related topic but generic or not actor-specific
- 0.1-0.3: Tangentially related
- 0.0: Completely irrelevant

AUTHORITY PREFERENCE: Treaty text, statutes, and official government instruments should score HIGHER than secondary analysis, news commentary, or think-tank papers when both address the same topic. A chunk containing actual UNCLOS article text should outscore an analyst's description of that article.

Return scores for ALL chunks. Be precise.""".strip()

# ── Query-type specific scoring rubrics ──
_QUERY_TYPE_RUBRICS: dict[str, str] = {
    "legal_provision": (
        "\n\nQUERY TYPE: Legal Provision Lookup"
        "\nPrioritize chunks containing EXACT legal text, treaty articles, or statutory provisions."
        "\nChunks that merely discuss or summarize the provision should score lower (0.4-0.6)"
        " than those containing the actual text (0.8-1.0)."
        "\nGeneric policy discussion without specific legal language should score 0.1-0.3."
    ),
    "comparison": (
        "\n\nQUERY TYPE: Cross-Country Comparison"
        "\nPrioritize chunks containing country-SPECIFIC policies, positions, or actions."
        "\nScore chunks on how useful they are for drawing contrasts between countries."
        "\nGeneric international provisions without country-specific content should score 0.2-0.4."
        "\nA chunk about ONE of the compared countries should score 0.5-0.7."
        "\nA chunk that DIRECTLY compares or contrasts multiple countries should score 0.8-1.0."
    ),
    "factual": (
        "\n\nQUERY TYPE: Factual/Data Query"
        "\nPrioritize chunks containing specific facts, numbers, dates, or definitive statements."
        "\nChunks with concrete data (fleet sizes, dates, statistics) should score 0.8-1.0."
        "\nDiscursive or analytical text without concrete facts should score 0.2-0.4."
    ),
    "analytical": (
        "\n\nQUERY TYPE: Analytical/Assessment"
        "\nPrioritize chunks that provide strategic context, risk factors, implications, or expert analysis."
        "\nBoth primary sources (policy docs) and analytical pieces (reports, assessments) are valuable."
        "\nScore based on depth of analysis and relevance to the specific analytical question."
    ),
}


def _build_rerank_prompt(
    country_hint: str | None = None,
    query_type: str | None = None,
    instrument_hint: str | None = None,
    timeframe_hint: str | None = None,
    jurisdiction_hint: str | None = None,
    authority_hint: str | None = None,
) -> str:
    """Build the reranker system prompt with optional context hints."""
    prompt = _RERANK_PROMPT_BASE
    if country_hint:
        prompt += (
            f"\n\nCOUNTRY CONTEXT: Prefer chunks that specifically discuss "
            f"{country_hint} policies, obligations, or positions. "
            f"Generic international provisions should score lower than country-specific ones."
        )
    if query_type and query_type in _QUERY_TYPE_RUBRICS:
        prompt += _QUERY_TYPE_RUBRICS[query_type]
    if instrument_hint:
        prompt += (
            f"\n\nINSTRUMENT CONTEXT: This query relates to {instrument_hint}. "
            f"Chunks from or specifically about {instrument_hint} provisions "
            f"should receive a scoring boost over generic policy discussion."
        )
    if timeframe_hint:
        prompt += (
            f"\n\nTIMEFRAME CONTEXT: The query focuses on {timeframe_hint}. "
            f"Prefer chunks with dates, events, or policies from this period. "
            f"Older or undated content should score lower unless it describes foundational law."
        )
    if jurisdiction_hint:
        prompt += (
            f"\n\nJURISDICTION CONTEXT: The query concerns {jurisdiction_hint}. "
            f"Chunks discussing this specific jurisdiction (territorial waters, EEZ, continental shelf, "
            f"high seas, etc.) should score higher than generic references."
        )
    if authority_hint:
        prompt += (
            f"\n\nAUTHORITY CONTEXT: {authority_hint} "
            "Chunks from official government or treaty sources should score HIGHER "
            "than media commentary or opinion pieces. Primary legal text (treaty articles, statutes) "
            "should outscore secondary analysis that describes the same provision."
        )
    # Always add a mild recency tiebreaker (does not override relevance)
    prompt += (
        "\n\nRECENCY TIEBREAKER: When two chunks are equally relevant, prefer "
        "the more recent one. Treaty text and statute provisions are exempt — "
        "their age does not reduce their relevance. But for policy statements, "
        "news, and analytical pieces, newer is better when relevance is similar."
    )
    return prompt


# ── Near-duplicate detection ──


def _char_ngram_set(text: str, n: int = 4) -> set[str]:
    """Extract character n-gram set for Jaccard similarity. Fast and dependency-free."""
    text = text.lower().strip()
    if len(text) < n:
        return {text} if text else set()
    return {text[i : i + n] for i in range(len(text) - n + 1)}


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Jaccard similarity between two sets."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _deduplicate_chunks(
    chunks: list[Chunk],
    similarity_threshold: float = _DEDUP_SIMILARITY_THRESHOLD,
) -> tuple[list[Chunk], dict[int, list[int]]]:
    """Detect and merge near-duplicate chunks before reranking.

    Returns:
        - deduped: List of representative chunks (no near-duplicates)
        - merge_map: {representative_index_in_original: [all_original_indices_in_group]}
          Use this to propagate scores back to merged chunks after LLM scoring.
    """
    if len(chunks) <= 1:
        return list(chunks), {}

    # Extract n-gram sets (cap at 500 chars for speed)
    ngram_sets = [_char_ngram_set(c.text[:_DEDUP_TEXT_CAP]) for c in chunks]
    merged_into: dict[int, int] = {}  # original_index → representative_index
    merge_groups: dict[int, list[int]] = {}  # representative → [all indices]

    for i in range(len(chunks)):
        if i in merged_into:
            continue
        for j in range(i + 1, len(chunks)):
            if j in merged_into:
                continue
            sim = _jaccard_similarity(ngram_sets[i], ngram_sets[j])
            if sim >= similarity_threshold:
                merged_into[j] = i
                if i not in merge_groups:
                    merge_groups[i] = [i]
                merge_groups[i].append(j)

    # Build deduplicated list: keep representatives (longest text wins)
    deduped: list[Chunk] = []
    dedup_index_map: dict[
        int, int
    ] = {}  # deduped_index → original_index (representative)

    for i, c in enumerate(chunks):
        if i not in merged_into:
            if i in merge_groups:
                # Pick longest text as representative
                best_idx = max(merge_groups[i], key=lambda idx: len(chunks[idx].text))
                dedup_index_map[len(deduped)] = best_idx
                deduped.append(chunks[best_idx])
            else:
                dedup_index_map[len(deduped)] = i
                deduped.append(c)

    return deduped, merge_groups


# ── Comparison entity diversity enforcement ──


def _enforce_entity_diversity(
    ranked_chunks: list[Chunk],
    entities: list[str],
    score_map: dict[int, float],
    original_chunks: list[Chunk],
    min_per_entity: int = 2,
) -> list[Chunk]:
    """Ensure minimum chunk representation per compared entity.

    For comparison queries, the top-k might be dominated by one entity.
    This function promotes under-represented entities' best chunks to ensure
    balanced coverage.

    Args:
        ranked_chunks: Already score-sorted chunks (best first).
        entities: List of canonical entity names to balance.
        score_map: {original_index: rerank_score} for all chunks.
        original_chunks: Full original chunk list (pre-sort).
        min_per_entity: Minimum chunks required per entity.

    Returns:
        Rebalanced chunk list (may be larger than input; caller applies top_k).
    """
    from app.query_expansion import COUNTRY_ALIASES

    # Build alias sets for each entity (lowercased for matching)
    entity_aliases: dict[str, set[str]] = {}
    for entity in entities:
        aliases = {entity.lower()}
        el = entity.lower()
        if el in COUNTRY_ALIASES:
            for v in COUNTRY_ALIASES[el]:
                aliases.add(v.lower())
        # Also add common adjective forms
        if el == "united states":
            aliases.update({"us", "u.s.", "american", "america"})
        entity_aliases[entity] = aliases

    def _chunk_covers(chunk_text: str, aliases: set[str]) -> bool:
        text_lower = chunk_text[:2000].lower()
        # Use word-boundary check for short aliases (≤3 chars) to prevent
        # "us" matching "pursue", "abuse", "versus" etc.
        for a in aliases:
            if len(a) <= 1:
                continue
            if len(a) <= 3:
                # Short alias: require word boundaries
                if re.search(r"\b" + re.escape(a) + r"\b", text_lower):
                    return True
            else:
                if a in text_lower:
                    return True
        return False

    # Precompute which entities each original chunk matches, so the two
    # downstream loops (count ranked coverage, find under-represented
    # candidates) each run in one pass instead of O(entities × chunks)
    # regex sweeps each. With 10 entities and 100 chunks this drops from
    # ~2000 regex calls to ~1000 — and we only lowercase each chunk once.
    orig_entities: list[set[str]] = []
    for chunk in original_chunks:
        matched = {
            entity
            for entity, aliases in entity_aliases.items()
            if _chunk_covers(chunk.text, aliases)
        }
        orig_entities.append(matched)
    orig_entity_by_id: dict[int, set[str]] = {
        id(original_chunks[i]): orig_entities[i]
        for i in range(len(original_chunks))
    }

    # Count coverage in current ranked list via the precomputed map
    ranked_set = set(id(c) for c in ranked_chunks)
    entity_in_ranked: dict[str, int] = {e: 0 for e in entities}
    for chunk in ranked_chunks:
        matched = orig_entity_by_id.get(id(chunk))
        if not matched:
            # Chunk wasn't in original_chunks (shouldn't happen) — fall back
            matched = {
                e for e, aliases in entity_aliases.items()
                if _chunk_covers(chunk.text, aliases)
            }
        for entity in matched:
            if entity in entity_in_ranked:
                entity_in_ranked[entity] += 1

    # Find under-represented entities — reuse the precomputed entity sets
    promotions: list[Chunk] = []
    for entity in entities:
        deficit = min_per_entity - entity_in_ranked[entity]
        if deficit <= 0:
            continue

        candidates = []
        for orig_i, chunk in enumerate(original_chunks):
            if id(chunk) in ranked_set:
                continue
            if entity in orig_entities[orig_i]:
                candidates.append((orig_i, chunk, score_map.get(orig_i, 0.0)))

        candidates.sort(key=lambda x: -x[2])
        for _, chunk, _ in candidates[:deficit]:
            promotions.append(chunk)
            ranked_set.add(id(chunk))

    if promotions:
        log.info(
            "reranker: entity diversity promoted %d chunks for under-represented entities",
            len(promotions),
        )
        return ranked_chunks + promotions

    return ranked_chunks


# ── Post-rerank per-source cap (MVP #3) ──────────────────────────────
# Applied after LLM scoring, semantic dedup, and entity diversity enforcement.
# Treaty sources get an elevated cap for legal_provision queries.

_TREATY_DOC_TYPES = frozenset(
    {"treaty_text", "statute_regulation", "convention", "treaty"}
)
_TREATY_EXCEPTION_CAP = 5
_TREATY_EXCEPTION_MIN_SCORE = 0.85


def _preserve_legal_anchor_chunks(
    reranked: list[Chunk],
    original_chunks: list[Chunk],
    anchor_chunk_ids: set[str],
    score_map: dict[int, float],
    *,
    source_authority_meta: dict[str, dict] | None = None,
    max_anchors: int = 3,
) -> tuple[list[Chunk], int]:
    """Ensure legal-anchor chunks survive reranking for legal_provision queries."""
    if not anchor_chunk_ids or not original_chunks:
        return reranked, 0

    source_authority_meta = source_authority_meta or {}

    def _is_authoritative_anchor(chunk: Chunk) -> bool:
        meta = source_authority_meta.get(chunk.source_id, {})
        doc_type = str(meta.get("doc_type") or "").lower()
        authority_tier = meta.get("authority_tier")
        return doc_type in _TREATY_DOC_TYPES or (
            authority_tier is not None and authority_tier <= 2
        )

    kept_anchor_ids = {c.chunk_id for c in reranked if c.chunk_id in anchor_chunk_ids}
    missing = [
        (score_map.get(i, 0.0), chunk)
        for i, chunk in enumerate(original_chunks)
        if (
            chunk.chunk_id in anchor_chunk_ids
            and chunk.chunk_id not in kept_anchor_ids
            and _is_authoritative_anchor(chunk)
        )
    ]
    if not missing:
        return reranked, 0

    missing.sort(key=lambda item: (-item[0], item[1].chunk_id))
    rescued = [chunk for _, chunk in missing[:max_anchors]]
    seen = {c.chunk_id for c in rescued}
    merged = rescued + [c for c in reranked if c.chunk_id not in seen]
    return merged, len(rescued)


def _enforce_post_rerank_source_cap(
    chunks: list[Chunk],
    max_per_src: int,
    query_type: str | None = None,
    source_authority_meta: dict[str, dict] | None = None,
    score_map: dict[int, float] | None = None,
    original_chunks: list[Chunk] | None = None,
) -> tuple[list[Chunk], list[dict]]:
    """Enforce per-source cap on reranked chunks.

    Args:
        chunks: Reranked chunks in score-descending order.
        max_per_src: Default cap per source.
        query_type: Query type (enables treaty exception for legal_provision).
        source_authority_meta: {source_id: {authority_tier, doc_type}} from retrieval.
        score_map: {original_index: rerank_score} for treaty exception threshold check.
        original_chunks: Full original chunk list (for index→score lookup).

    Returns:
        (capped_chunks, truncation_events)
    """
    source_authority_meta = source_authority_meta or {}

    # Build chunk→rerank_score lookup (from original index)
    chunk_rerank_scores: dict[str, float] = {}
    if score_map and original_chunks:
        for orig_i, score in score_map.items():
            if 0 <= orig_i < len(original_chunks):
                chunk_rerank_scores[original_chunks[orig_i].chunk_id] = score

    source_counts: dict[str, int] = {}
    kept: list[Chunk] = []
    dropped_by_source: dict[str, list[str]] = {}  # source_id → [chunk_ids dropped]
    # Track per-source best/worst rerank scores for diagnostics
    kept_scores_by_source: dict[str, list[float]] = {}
    dropped_scores_by_source: dict[str, list[float]] = {}

    for chunk in chunks:
        sid = chunk.source_id
        count = source_counts.get(sid, 0)
        score = chunk_rerank_scores.get(chunk.chunk_id, 0.0)

        # Determine effective cap for this source
        effective_cap = max_per_src
        if query_type == "legal_provision":
            meta = source_authority_meta.get(sid, {})
            tier = meta.get("authority_tier")
            doc_type = meta.get("doc_type", "")
            # Treaty exception: tier1/tier2 treaty sources can keep more chunks
            # if their rerank score is high enough
            if doc_type in _TREATY_DOC_TYPES and tier is not None and tier <= 2:
                if (
                    count < _TREATY_EXCEPTION_CAP
                    and score >= _TREATY_EXCEPTION_MIN_SCORE
                ):
                    effective_cap = _TREATY_EXCEPTION_CAP

        if count < effective_cap:
            kept.append(chunk)
            source_counts[sid] = count + 1
            kept_scores_by_source.setdefault(sid, []).append(score)
        else:
            dropped_by_source.setdefault(sid, []).append(chunk.chunk_id)
            dropped_scores_by_source.setdefault(sid, []).append(score)

    # Build truncation events for diagnostics
    truncation_events: list[dict] = []
    for sid, dropped_cids in dropped_by_source.items():
        meta = source_authority_meta.get(sid, {})
        _kept_s = kept_scores_by_source.get(sid, [])
        _dropped_s = dropped_scores_by_source.get(sid, [])
        truncation_events.append(
            {
                "source_id": sid,
                "kept": source_counts.get(sid, 0),
                "dropped": len(dropped_cids),
                "cap": max_per_src,
                "doc_type": meta.get("doc_type", "unknown"),
                "authority_tier": meta.get("authority_tier"),
                "worst_kept_score": round(min(_kept_s), 3) if _kept_s else None,
                "best_dropped_score": round(max(_dropped_s), 3) if _dropped_s else None,
            }
        )

    if truncation_events:
        total_dropped = sum(e["dropped"] for e in truncation_events)
        log.info(
            "reranker: post-rerank source cap dropped %d chunks from %d sources",
            total_dropped,
            len(truncation_events),
        )

    return kept, truncation_events


@observe(name="rerank-chunks")
@_observe_lane_async("rerank")
async def rerank_chunks(
    openai_key: str,
    query: str,
    pack: EvidencePack,
    model: str = "gpt-5-nano",
    min_chunks_to_rerank: int = 4,
    top_k: int | None = None,
    score_threshold: float = 0.25,
    country_hint: str | None = None,
    query_type: str | None = None,
    instrument_hint: str | None = None,
    timeframe_hint: str | None = None,
    jurisdiction_hint: str | None = None,
    post_rerank_max_per_src: int | None = None,
    authority_hint: str | None = None,
) -> EvidencePack:
    """
    Rerank evidence pack chunks by LLM-judged relevance to query.
    Returns a new EvidencePack with reordered chunks.
    Skips reranking if fewer than min_chunks_to_rerank chunks.
    Prunes chunks below score_threshold (keeping at least min_chunks_to_rerank).

    Enhancements:
    - query_type: adjusts scoring rubric for legal, comparison, factual, or analytical queries
    - instrument_hint: biases scoring toward chunks about a specific legal instrument
    - timeframe_hint: biases scoring toward chunks from a specific time period
    - jurisdiction_hint: biases scoring toward chunks about a specific jurisdiction
    - Near-duplicate detection: deduplicates before LLM to save tokens
    """
    import time as _time

    _rerank_t0 = _time.time()

    if len(pack.chunks) < min_chunks_to_rerank:
        return pack

    # ── Near-duplicate detection (saves LLM tokens, reduces noise) ──
    original_chunks = pack.chunks
    deduped_chunks, merge_groups = _deduplicate_chunks(pack.chunks)
    dedup_count = len(original_chunks) - len(deduped_chunks)
    if dedup_count > 0:
        log.info(
            "reranker: deduplicated %d near-duplicate chunks (%d → %d)",
            dedup_count,
            len(original_chunks),
            len(deduped_chunks),
        )

    # ── Provider dispatch: Cohere → LLM → original order ──
    dedup_score_map: dict[int, float] = {}
    reasoning: list[str] = []
    rerank_provider_used = "none"

    # Try Cohere first if configured
    if RERANK_PROVIDER == "cohere" and COHERE_API_KEY:
        try:
            dedup_score_map = await _cohere_rerank(
                query, deduped_chunks, top_n=len(deduped_chunks)
            )
            rerank_provider_used = "cohere"
            log.info("reranker: Cohere scored %d chunks", len(dedup_score_map))
        except Exception as cohere_exc:
            log.warning(
                "reranker: Cohere failed (%s), falling back to LLM reranker", cohere_exc
            )
            # Fall through to LLM path

    # LLM path (default, or fallback from Cohere)
    if not dedup_score_map:
        # Build compact chunk list for the LLM — sanitize before sending
        chunk_texts = []
        for i, c in enumerate(deduped_chunks):
            clean = sanitize_chunk(c.text)
            clean = sanitize_evidence_text(clean)
            if clean:
                chunk_texts.append(f"[{i}] {safe_truncate(clean, 1000)}")

        user_text = f"QUERY: {query}\n\nCHUNKS:\n" + "\n".join(chunk_texts)

        try:
            client = get_openai_client(openai_key)
            resp = await llm_call_with_retry(
                lambda: client.responses.create(
                    model=model,
                    input=[
                        {
                            "role": "system",
                            "content": _build_rerank_prompt(
                                country_hint,
                                query_type,
                                instrument_hint,
                                timeframe_hint,
                                jurisdiction_hint,
                                authority_hint,
                            ),
                        },
                        {"role": "user", "content": user_text},
                    ],
                    reasoning={"effort": "minimal"},
                    max_output_tokens=800,
                    text={
                        "format": {
                            "type": "json_schema",
                            "name": "rerank_scores",
                            "strict": True,
                            "schema": RERANK_SCHEMA,
                        }
                    },
                )
            )

            record_usage(resp, model, stage="rerank")
            raw = extract_response_text(resp)
            reasoning = extract_reasoning(resp)
            rerank_provider_used = "openai"

            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                log.warning(
                    "Reranker: LLM returned malformed JSON, returning original order"
                )
                return pack
            scores_list = parsed.get("scores", [])

            for s in scores_list:
                idx = s.get("index", -1)
                rel = s.get("relevance", 0.0)
                if 0 <= idx < len(deduped_chunks):
                    dedup_score_map[idx] = _normalize_rerank_score(rel, "openai")
        except Exception as llm_exc:
            log.warning(
                "reranker: LLM fallback also failed (%s), preserving original order",
                llm_exc,
            )
            return pack

    try:
        # ── Propagate scores back to original chunk indices ──
        # Build chunk_id → score map from deduped results (avoids fragile
        # index-based mapping that can misalign when dedup reorders chunks).
        _dedup_cid_score: dict[str, float] = {}
        for di, score in dedup_score_map.items():
            if 0 <= di < len(deduped_chunks):
                _dedup_cid_score[deduped_chunks[di].chunk_id] = score

        # Build score_map for original indices using chunk_id lookup
        score_map: dict[int, float] = {}
        if not merge_groups:
            # No dedup happened — direct mapping
            score_map = dedup_score_map
        else:
            # Precompute orig_index → representative so unscored-chunk lookup
            # is O(1) instead of scanning every merge group. With N=100+
            # chunks and M=100+ groups the old nested loop was O(N*M) per
            # rerank; this is O(N+M) total.
            orig_to_rep: dict[int, int] = {}
            for rep, group in merge_groups.items():
                for orig_i in group:
                    orig_to_rep[orig_i] = rep

            for orig_i, chunk in enumerate(original_chunks):
                cid = chunk.chunk_id
                if cid in _dedup_cid_score:
                    score_map[orig_i] = _dedup_cid_score[cid]
                    continue
                rep = orig_to_rep.get(orig_i)
                if rep is not None and rep != orig_i:
                    rep_cid = original_chunks[rep].chunk_id
                    score_map[orig_i] = _dedup_cid_score.get(rep_cid, 0.0)
                else:
                    log.debug(
                        "Reranker: no dedup match for chunk %s, assigning score 0.0",
                        cid,
                    )
                    score_map[orig_i] = 0.0

        # Sort chunks by reranker score (descending); unscored chunks go to bottom
        # Use (-score, original_index) for stable deterministic ordering
        indexed = [(i, c) for i, c in enumerate(original_chunks)]
        indexed.sort(key=lambda x: (-score_map.get(x[0], 0.0), x[0]))

        reranked = [c for _, c in indexed]

        # ── Entity diversity enforcement (all multi-country queries) ──
        from app.retrievers.query_pipeline import _extract_comparison_entities

        comp_entities = _extract_comparison_entities(query)
        if len(comp_entities) >= 2:
            target_k = top_k or len(reranked)
            # Comparison queries get stronger minimum; other types get softer minimum
            if query_type == "comparison":
                min_per = max(2, target_k // len(comp_entities))
            else:
                min_per = max(1, target_k // (len(comp_entities) * 2))
            reranked = _enforce_entity_diversity(
                reranked,
                comp_entities,
                score_map,
                original_chunks,
                min_per_entity=min_per,
            )

        if top_k:
            reranked = reranked[:top_k]

        # Prune chunks below score_threshold, keeping at least min_chunks_to_rerank
        # by score (never keep ALL weak chunks just because few pass threshold)
        if score_threshold > 0:
            threshold_kept = [
                (orig_i, c)
                for orig_i, c in indexed
                if score_map.get(orig_i, 0.0) >= score_threshold
            ]
            if len(threshold_kept) >= min_chunks_to_rerank:
                reranked = [c for _, c in threshold_kept]
                log.info(
                    "reranker: pruned %d chunks below threshold=%.2f",
                    len(indexed) - len(threshold_kept),
                    score_threshold,
                )
            else:
                # Not enough pass threshold — keep top N by score instead of all
                top_by_score = sorted(
                    indexed, key=lambda x: score_map.get(x[0], 0.0), reverse=True
                )
                reranked = [c for _, c in top_by_score[:min_chunks_to_rerank]]
                log.info(
                    "reranker: only %d/%d above threshold=%.2f, keeping top %d by score",
                    len(threshold_kept),
                    len(indexed),
                    score_threshold,
                    min_chunks_to_rerank,
                )

        # ── Semantic deduplication: remove near-duplicate chunks post-rerank ──
        _SEMANTIC_DEDUP_THRESHOLD = (
            0.92  # Jaccard similarity threshold (character 6-grams)
        )
        if len(reranked) > 3:
            _semantic_removed = 0
            _seen_texts = []
            _deduped_reranked = []
            for c in reranked:
                _c_ngrams = _char_ngram_set(c.text, 6)
                _is_dup = False
                for _st in _seen_texts:
                    _inter = len(_c_ngrams & _st)
                    _union = len(_c_ngrams | _st)
                    if _union > 0 and (_inter / _union) > _SEMANTIC_DEDUP_THRESHOLD:
                        _is_dup = True
                        break
                if not _is_dup:
                    _deduped_reranked.append(c)
                    _seen_texts.append(_c_ngrams)
                else:
                    _semantic_removed += 1
            if _semantic_removed:
                log.info(
                    "reranker: semantic dedup removed %d near-duplicate chunks",
                    _semantic_removed,
                )
                reranked = _deduped_reranked

        # ── Post-rerank per-source cap (MVP #3) ──
        truncation_events: list[dict] = []
        if post_rerank_max_per_src is not None and post_rerank_max_per_src > 0:
            source_authority_meta = pack.diagnostics.get("source_authority_meta", {})
            reranked, truncation_events = _enforce_post_rerank_source_cap(
                reranked,
                max_per_src=post_rerank_max_per_src,
                query_type=query_type,
                source_authority_meta=source_authority_meta,
                score_map=score_map,
                original_chunks=original_chunks,
            )

        rescued_anchor_chunks = 0
        if query_type == "legal_provision":
            anchor_cids = set(pack.diagnostics.get("legal_anchor_anchor_chunk_ids", []))
            reranked, rescued_anchor_chunks = _preserve_legal_anchor_chunks(
                reranked,
                original_chunks,
                anchor_cids,
                score_map,
                source_authority_meta=pack.diagnostics.get("source_authority_meta", {}),
            )
            if rescued_anchor_chunks:
                log.info(
                    "reranker: restored %d legal-anchor chunk(s) after rerank pruning",
                    rescued_anchor_chunks,
                )

        # Rebuild source list to match remaining chunks
        used_sids = {c.source_id for c in reranked}
        filtered_sources = [s for s in pack.sources if s.source_id in used_sids]
        source_map = {s.source_id: s for s in filtered_sources}

        top_score = max(score_map.values(), default=0)
        bottom_score = min(score_map.values(), default=0)
        log.info(
            "reranker: %d chunks scored, top relevance=%.2f, bottom=%.2f, deduped=%d",
            len(score_map),
            top_score,
            bottom_score,
            dedup_count,
        )

        # Build a compact score summary for debugging (top 5 + bottom 3)
        sorted_scores = sorted(score_map.items(), key=lambda x: -x[1])
        score_summary = [f"[{idx}] {score:.2f}" for idx, score in sorted_scores[:5]]
        if len(sorted_scores) > 5:
            score_summary.append("...")
            score_summary.extend(
                f"[{idx}] {score:.2f}" for idx, score in sorted_scores[-3:]
            )

        # ── Grounding contract: compute must_cite_source_ids + must_cite_chunk_ids ──
        must_cite_source_ids: list[str] = []
        must_cite_chunk_ids: list[
            str
        ] = []  # Internal: for linter/verifier quotation enforcement
        if query_type == "legal_provision":
            # For legal queries: must cite top curated (primary) sources
            # Prefer sources identified as legal anchors by retrieval
            anchor_cids = set(pack.diagnostics.get("legal_anchor_anchor_chunk_ids", []))
            if anchor_cids:
                # Map anchor chunk_ids → source_ids (preserving rank order)
                seen_sids: set[str] = set()
                for c in reranked:
                    if c.chunk_id in anchor_cids and c.source_id not in seen_sids:
                        must_cite_source_ids.append(c.source_id)
                        must_cite_chunk_ids.append(c.chunk_id)
                        seen_sids.add(c.source_id)
                        if len(must_cite_source_ids) >= 3:
                            break
            if not must_cite_source_ids:
                # Fallback: top curated sources from reranked list
                seen_sids = set()
                for c in reranked[:6]:
                    src = source_map.get(c.source_id)
                    if src and src.tier == "curated" and c.source_id not in seen_sids:
                        must_cite_source_ids.append(c.source_id)
                        must_cite_chunk_ids.append(c.chunk_id)
                        seen_sids.add(c.source_id)
                        if len(must_cite_source_ids) >= 2:
                            break

        return EvidencePack(
            sources=filtered_sources,
            chunks=reranked,
            diagnostics={
                **pack.diagnostics,
                "reranked": True,
                "rerank_scores": len(score_map),
                "rerank_top": round(top_score, 2),
                "rerank_bottom": round(bottom_score, 2),
                "rerank_score_summary": score_summary,
                "rerank_dedup_count": dedup_count,
                "rerank_query_type": query_type,
                "rerank_provider": rerank_provider_used,
                "reranker_reasoning": reasoning,
                "must_cite_source_ids": must_cite_source_ids,
                "must_cite_chunk_ids": must_cite_chunk_ids,
                "post_rerank_max_per_src": post_rerank_max_per_src,
                "post_rerank_truncation_events": truncation_events,
                "rerank_restored_anchor_chunks": rescued_anchor_chunks,
                "post_rerank_truncated_sources": len(truncation_events),
                "post_rerank_total_dropped": (
                    _trunc_dropped := sum(e["dropped"] for e in truncation_events)
                ),
                "post_rerank_truncation_pressure": (
                    round(_trunc_dropped / (len(reranked) + _trunc_dropped), 3)
                    if (len(reranked) + _trunc_dropped) > 0
                    else 0.0
                ),
            },
        )

    except Exception as e:
        log.warning("reranker failed: %s — returning original order", e)
        return pack
    finally:
        _rerank_ms = round((_time.time() - _rerank_t0) * 1000)
        _SLOW_RERANK_MS = 5000  # 5 seconds
        if _rerank_ms > _SLOW_RERANK_MS:
            log.warning(
                "SLOW RERANK: %dms (threshold %dms) chunks=%d provider=%s",
                _rerank_ms,
                _SLOW_RERANK_MS,
                len(pack.chunks),
                query_type or "unknown",
            )
