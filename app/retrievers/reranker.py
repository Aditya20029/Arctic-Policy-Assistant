"""
LLM-based cross-encoder reranker for retrieved chunks.

After hybrid retrieval returns k candidates, this module scores each (query, chunk)
pair for relevance using gpt-5-nano with minimal reasoning, then reorders by score.
Only used when enough chunks are retrieved to justify the cost.
"""
import json
import logging

from app.llm.client import get_openai_client
from app.evidence import EvidencePack, Chunk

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
    min_chunks_to_rerank: int = 6,
    top_k: int | None = None,
) -> EvidencePack:
    """
    Rerank evidence pack chunks by LLM-judged relevance to query.
    Returns a new EvidencePack with reordered chunks.
    Skips reranking if fewer than min_chunks_to_rerank chunks.
    """
    if len(pack.chunks) < min_chunks_to_rerank:
        return pack

    # Build compact chunk list for the LLM
    chunk_texts = []
    for i, c in enumerate(pack.chunks):
        chunk_texts.append(f"[{i}] {c.text[:500]}")

    user_text = f"QUERY: {query}\n\nCHUNKS:\n" + "\n".join(chunk_texts)

    try:
        client = get_openai_client(openai_key)
        resp = await client.responses.create(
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
        )

        raw = getattr(resp, "output_text", None)
        if raw is None:
            raw = resp.output[0].content[0].text

        parsed = json.loads(raw)
        scores_list = parsed.get("scores", [])

        # Map index → relevance score
        score_map = {}
        for s in scores_list:
            idx = s.get("index", -1)
            rel = s.get("relevance", 0.0)
            if 0 <= idx < len(pack.chunks):
                score_map[idx] = max(0.0, min(1.0, float(rel)))

        # Sort chunks by reranker score (descending), keeping original order for unscored
        indexed = [(i, c) for i, c in enumerate(pack.chunks)]
        indexed.sort(key=lambda x: score_map.get(x[0], 0.5), reverse=True)

        reranked = [c for _, c in indexed]
        if top_k:
            reranked = reranked[:top_k]

        # Rebuild source list to match remaining chunks
        used_sids = {c.source_id for c in reranked}
        filtered_sources = [s for s in pack.sources if s.source_id in used_sids]

        log.info("reranker: %d chunks scored, top relevance=%.2f, bottom=%.2f",
                 len(score_map), max(score_map.values(), default=0), min(score_map.values(), default=0))

        return EvidencePack(
            sources=filtered_sources,
            chunks=reranked,
            diagnostics={**pack.diagnostics, "reranked": True, "rerank_scores": len(score_map)},
        )

    except Exception as e:
        log.warning("reranker failed: %s — returning original order", e)
        return pack
