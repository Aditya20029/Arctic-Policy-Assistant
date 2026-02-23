"""
LLM-based cross-encoder reranker for retrieved chunks.

After hybrid retrieval returns k candidates, this module scores each (query, chunk)
pair for relevance using gpt-5-nano with minimal reasoning, then reorders by score.
Only used when enough chunks are retrieved to justify the cost.

Enhancements:
- Query-type aware scoring rubrics (legal_provision, comparison, factual, analytical)
- Instrument/treaty context hints for domain-aware scoring
- Near-duplicate chunk detection (pre-LLM) to save tokens and reduce noise
"""
import json
from langfuse import observe
import logging

from app.llm.client import get_openai_client, extract_response_text, extract_reasoning, record_usage, llm_call_with_retry
from app.evidence import EvidencePack, Chunk
from app.text_utils import sanitize_chunk, safe_truncate

log = logging.getLogger(__name__)

RERANK_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "relevance": {"type": "number", "description": "0.0-1.0 relevance score"},
                },
                "required": ["index", "relevance"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["scores"],
    "additionalProperties": False,
}

_RERANK_PROMPT_BASE = """You are a relevance scorer for Arctic policy retrieval.
Given a query and a list of text chunks, score each chunk's relevance to the query.

Score 0.0-1.0:
- 1.0: Directly answers the query with specific policy details
- 0.7-0.9: Highly relevant, contains key information about the specific actors or jurisdictions in the query
- 0.4-0.6: Somewhat relevant, related topic but generic or not actor-specific
- 0.1-0.3: Tangentially related
- 0.0: Completely irrelevant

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
        "\nA chunk about one of the compared countries should still score well (0.6-0.8)."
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
    return prompt


# ── Near-duplicate detection ──

def _char_ngram_set(text: str, n: int = 4) -> set[str]:
    """Extract character n-gram set for Jaccard similarity. Fast and dependency-free."""
    text = text.lower().strip()
    if len(text) < n:
        return {text} if text else set()
    return {text[i:i + n] for i in range(len(text) - n + 1)}


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    """Jaccard similarity between two sets."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


_DEDUP_SIMILARITY_THRESHOLD = 0.70  # 70% character n-gram overlap → near-duplicate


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
    ngram_sets = [_char_ngram_set(c.text[:500]) for c in chunks]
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
    dedup_index_map: dict[int, int] = {}  # deduped_index → original_index (representative)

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


@observe(name="rerank-chunks")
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
) -> EvidencePack:
    """
    Rerank evidence pack chunks by LLM-judged relevance to query.
    Returns a new EvidencePack with reordered chunks.
    Skips reranking if fewer than min_chunks_to_rerank chunks.
    Prunes chunks below score_threshold (keeping at least min_chunks_to_rerank).

    Enhancements:
    - query_type: adjusts scoring rubric for legal, comparison, factual, or analytical queries
    - instrument_hint: biases scoring toward chunks about a specific legal instrument
    - Near-duplicate detection: deduplicates before LLM to save tokens
    """
    if len(pack.chunks) < min_chunks_to_rerank:
        return pack

    # ── Near-duplicate detection (saves LLM tokens, reduces noise) ──
    original_chunks = pack.chunks
    deduped_chunks, merge_groups = _deduplicate_chunks(pack.chunks)
    dedup_count = len(original_chunks) - len(deduped_chunks)
    if dedup_count > 0:
        log.info("reranker: deduplicated %d near-duplicate chunks (%d → %d)",
                 dedup_count, len(original_chunks), len(deduped_chunks))

    # Build compact chunk list for the LLM — sanitize before sending
    chunk_texts = []
    for i, c in enumerate(deduped_chunks):
        clean = sanitize_chunk(c.text)
        if clean:
            chunk_texts.append(f"[{i}] {safe_truncate(clean, 1000)}")

    user_text = f"QUERY: {query}\n\nCHUNKS:\n" + "\n".join(chunk_texts)

    try:
        client = get_openai_client(openai_key)
        resp = await llm_call_with_retry(lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": _build_rerank_prompt(country_hint, query_type, instrument_hint)},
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
        ))

        record_usage(resp, model)
        raw = extract_response_text(resp)
        reasoning = extract_reasoning(resp)

        parsed = json.loads(raw)
        scores_list = parsed.get("scores", [])

        # Map deduped index → relevance score
        dedup_score_map: dict[int, float] = {}
        for s in scores_list:
            idx = s.get("index", -1)
            rel = s.get("relevance", 0.0)
            if 0 <= idx < len(deduped_chunks):
                dedup_score_map[idx] = max(0.0, min(1.0, float(rel)))

        # ── Propagate scores back to original chunk indices ──
        # Build a mapping from original index to score
        # First, create reverse map: original_index → deduped_index
        original_to_dedup: dict[int, int] = {}
        dedup_idx = 0
        for orig_i in range(len(original_chunks)):
            # Check if this chunk was merged into another
            merged_into_rep = None
            for rep, group in merge_groups.items():
                if orig_i in group and orig_i != rep:
                    merged_into_rep = rep
                    break

            if merged_into_rep is not None:
                # Find which dedup index the representative maps to
                for di in range(len(deduped_chunks)):
                    if deduped_chunks[di] is original_chunks[merged_into_rep] or \
                       (deduped_chunks[di].chunk_id == original_chunks[merged_into_rep].chunk_id):
                        original_to_dedup[orig_i] = di
                        break
                    # Also check if the best (longest) was picked
                    if merged_into_rep in merge_groups:
                        best = max(merge_groups[merged_into_rep], key=lambda idx: len(original_chunks[idx].text))
                        if deduped_chunks[di].chunk_id == original_chunks[best].chunk_id:
                            original_to_dedup[orig_i] = di
                            break

        # Build score_map for original indices
        score_map: dict[int, float] = {}
        if not merge_groups:
            # No dedup happened — direct mapping
            score_map = dedup_score_map
        else:
            # Map dedup scores to original indices
            dedup_idx = 0
            for orig_i in range(len(original_chunks)):
                if orig_i in original_to_dedup:
                    # Merged chunk — inherit representative's score
                    score_map[orig_i] = dedup_score_map.get(original_to_dedup[orig_i], 0.0)
                else:
                    # Not merged — find its dedup index
                    for di in range(len(deduped_chunks)):
                        if deduped_chunks[di].chunk_id == original_chunks[orig_i].chunk_id:
                            score_map[orig_i] = dedup_score_map.get(di, 0.0)
                            break
                    else:
                        score_map[orig_i] = 0.0

        # Sort chunks by reranker score (descending); unscored chunks go to bottom
        # Use (-score, original_index) for stable deterministic ordering
        indexed = [(i, c) for i, c in enumerate(original_chunks)]
        indexed.sort(key=lambda x: (-score_map.get(x[0], 0.0), x[0]))

        reranked = [c for _, c in indexed]
        if top_k:
            reranked = reranked[:top_k]

        # Prune chunks below score_threshold, but keep at least min_chunks_to_rerank
        if score_threshold > 0:
            threshold_kept = [
                (orig_i, c) for orig_i, c in indexed
                if score_map.get(orig_i, 0.0) >= score_threshold
            ]
            if len(threshold_kept) >= min_chunks_to_rerank:
                reranked = [c for _, c in threshold_kept]
                log.info("reranker: pruned %d chunks below threshold=%.2f",
                         len(indexed) - len(threshold_kept), score_threshold)

        # Rebuild source list to match remaining chunks
        used_sids = {c.source_id for c in reranked}
        filtered_sources = [s for s in pack.sources if s.source_id in used_sids]

        top_score = max(score_map.values(), default=0)
        bottom_score = min(score_map.values(), default=0)
        log.info("reranker: %d chunks scored, top relevance=%.2f, bottom=%.2f, deduped=%d",
                 len(score_map), top_score, bottom_score, dedup_count)

        # Build a compact score summary for debugging (top 5 + bottom 3)
        sorted_scores = sorted(score_map.items(), key=lambda x: -x[1])
        score_summary = [
            f"[{idx}] {score:.2f}" for idx, score in sorted_scores[:5]
        ]
        if len(sorted_scores) > 5:
            score_summary.append("...")
            score_summary.extend(
                f"[{idx}] {score:.2f}" for idx, score in sorted_scores[-3:]
            )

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
                "reranker_reasoning": reasoning,
            },
        )

    except Exception as e:
        log.warning("reranker failed: %s — returning original order", e)
        return pack
