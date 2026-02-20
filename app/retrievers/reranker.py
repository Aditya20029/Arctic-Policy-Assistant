"""
LLM-based cross-encoder reranker for retrieved chunks.

After hybrid retrieval returns k candidates, this module scores each (query, chunk)
pair for relevance using gpt-5-nano with minimal reasoning, then reorders by score.
Only used when enough chunks are retrieved to justify the cost.
"""
import json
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

RERANK_PROMPT = """You are a relevance scorer for Arctic policy retrieval.
Given a query and a list of text chunks, score each chunk's relevance to the query.

Score 0.0-1.0:
- 1.0: Directly answers the query with specific policy details
- 0.7-0.9: Highly relevant, contains key information
- 0.4-0.6: Somewhat relevant, related topic
- 0.1-0.3: Tangentially related
- 0.0: Completely irrelevant

Return scores for ALL chunks. Be precise.""".strip()


async def rerank_chunks(
    openai_key: str,
    query: str,
    pack: EvidencePack,
    model: str = "gpt-5-nano",
    min_chunks_to_rerank: int = 4,
    top_k: int | None = None,
) -> EvidencePack:
    """
    Rerank evidence pack chunks by LLM-judged relevance to query.
    Returns a new EvidencePack with reordered chunks.
    Skips reranking if fewer than min_chunks_to_rerank chunks.
    """
    if len(pack.chunks) < min_chunks_to_rerank:
        return pack

    # Build compact chunk list for the LLM — sanitize before sending
    chunk_texts = []
    for i, c in enumerate(pack.chunks):
        clean = sanitize_chunk(c.text)
        if clean:
            chunk_texts.append(f"[{i}] {safe_truncate(clean, 1000)}")

    user_text = f"QUERY: {query}\n\nCHUNKS:\n" + "\n".join(chunk_texts)

    try:
        client = get_openai_client(openai_key)
        resp = await llm_call_with_retry(lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": RERANK_PROMPT},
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

        # Map index → relevance score
        score_map = {}
        for s in scores_list:
            idx = s.get("index", -1)
            rel = s.get("relevance", 0.0)
            if 0 <= idx < len(pack.chunks):
                score_map[idx] = max(0.0, min(1.0, float(rel)))

        # Sort chunks by reranker score (descending); unscored chunks go to bottom
        # Use (-score, original_index) for stable deterministic ordering
        indexed = [(i, c) for i, c in enumerate(pack.chunks)]
        indexed.sort(key=lambda x: (-score_map.get(x[0], 0.0), x[0]))

        reranked = [c for _, c in indexed]
        if top_k:
            reranked = reranked[:top_k]

        # Rebuild source list to match remaining chunks
        used_sids = {c.source_id for c in reranked}
        filtered_sources = [s for s in pack.sources if s.source_id in used_sids]

        top_score = max(score_map.values(), default=0)
        bottom_score = min(score_map.values(), default=0)
        log.info("reranker: %d chunks scored, top relevance=%.2f, bottom=%.2f",
                 len(score_map), top_score, bottom_score)

        # Build a compact score summary for debugging (top 5 + bottom 5)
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
                "reranker_reasoning": reasoning,
            },
        )

    except Exception as e:
        log.warning("reranker failed: %s — returning original order", e)
        return pack
