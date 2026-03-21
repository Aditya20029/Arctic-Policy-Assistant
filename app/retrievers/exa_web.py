"""
Exa.ai web evidence retriever.

Uses the Exa Python SDK (exa-py) for single-call search with content extraction.
Returns an EvidencePack with sources and chunks.
"""

import asyncio

from exa_py import Exa as AsyncExa
from exa_py.api import TextContentsOptions, HighlightsContentsOptions

from app.evidence import EvidencePack, Source, Chunk
from app.config import EXA_MAX_RESULTS, load_tiered_allowlist
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled
from app.retrievers.web_scoring import score_web_results
from app.retrievers.web_enrichment import enrich_web_source

# Shared helpers for sentence splitting and source ID generation
from app.retrievers.web_helpers import web_source_id, split_sentences


async def exa_web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int = EXA_MAX_RESULTS,
    keep_top_n: int = 8,
    search_type: str = "auto",
    chunks_per_source: int = 4,
    include_domains: list[str] | None = None,
    enable_highlights: bool = False,
    country_filter: list[str] | None = None,
    recency_weight: float = 0.15,
) -> EvidencePack:
    """
    Search the web for evidence using Exa.ai.

    Single-call flow: search (with contents) → score → chunk → enrich.
    Optionally restricts search to specific domains and extracts highlights.
    """
    client = AsyncExa(api_key=api_key)

    # ── Build search kwargs ──
    search_kwargs: dict = {
        "query": question,
        "num_results": max_results,
        "type": search_type,
    }

    if enable_highlights:
        search_kwargs["contents"] = {
            "text": TextContentsOptions(max_characters=10000),
            "highlights": HighlightsContentsOptions(
                num_sentences=3,
                query=question,
            ),
        }

    # Wire allowed_domains into the provider request when include_domains is not set.
    # Previously allowed_domains was accepted but silently ignored.
    effective_domains = include_domains or allowed_domains or None
    if effective_domains:
        search_kwargs["include_domains"] = effective_domains[:100]

    # ── Single API call: search + contents ──
    loop = asyncio.get_running_loop()
    search_response = await loop.run_in_executor(
        None,
        lambda: client.search(**search_kwargs),
    )

    # ── Score results using deterministic scorer ──
    all_results = search_response.results if hasattr(search_response, "results") else []
    normalized = []
    for r in all_results:
        normalized.append(
            {
                "url": r.url if hasattr(r, "url") else "",
                "title": r.title if hasattr(r, "title") else "",
                "published_date": getattr(r, "published_date", None),
                "_raw": r,
            }
        )

    tiered = load_tiered_allowlist()
    _scoring_diag: dict = {}
    ranked_dicts = score_web_results(
        normalized,
        tiered_allowlist=tiered,
        country_filter=country_filter,
        top_n=keep_top_n,
        max_per_domain=2,
        recency_weight=recency_weight,
        scoring_diagnostics=_scoring_diag,
    )
    ranked = [d["_raw"] for d in ranked_dicts]

    if not ranked:
        return EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"web": "no_results", "web_candidates": len(all_results)},
        )

    # ── Collect highlight chunks first (promoted ahead of full-text) ──
    highlight_chunks: list[Chunk] = []
    highlight_source_ids: set[str] = set()
    if enable_highlights:
        for item in ranked:
            url = item.url if hasattr(item, "url") else ""
            highlights = getattr(item, "highlights", None)
            if not url or not highlights:
                continue
            sid = web_source_id(url)
            for h_idx, highlight_text in enumerate(highlights):
                clean_hl = sanitize_chunk(highlight_text)
                if clean_hl and len(clean_hl) >= 30 and not is_garbled(clean_hl):
                    hl_chunk_id = f"{sid}:H{h_idx + 1}"
                    highlight_chunks.append(
                        Chunk(
                            source_id=sid,
                            chunk_id=hl_chunk_id,
                            text=clean_hl,
                            location={"type": "html", "highlight": True},
                        )
                    )
                    highlight_source_ids.add(sid)

    # ── Chunk full-text content ──
    sources: list[Source] = []
    content_chunks: list[Chunk] = []
    source_ids_seen: set[str] = set()

    for item in ranked:
        url = item.url if hasattr(item, "url") else ""
        title = sanitize_text(item.title if hasattr(item, "title") else "Web source")
        content = sanitize_text(item.text if hasattr(item, "text") else "")
        if not url or not content or is_garbled(content):
            continue

        sid = web_source_id(url)

        # Build enriched source
        source = Source(source_id=sid, title=title, canonical_url=url, tier="web")
        source = enrich_web_source(source, tiered)
        if getattr(item, "published_date", None):
            source.publish_date = item.published_date
        sources.append(source)
        source_ids_seen.add(sid)

        # Chunk long web content at sentence boundaries
        if len(content) > 4000:
            parts = []
            current = ""
            sentences = split_sentences(content)
            for sentence in sentences:
                if current and len(current) + len(sentence) > 3500:
                    parts.append(sanitize_chunk(current))
                    current = ""
                current = (current + ". " + sentence).strip() if current else sentence
            if current.strip():
                parts.append(sanitize_chunk(current))
            parts = [p for p in parts if p and len(p) >= 30 and not is_garbled(p)]
            for idx, part in enumerate(parts[:chunks_per_source]):
                content_chunks.append(
                    Chunk(
                        source_id=sid,
                        chunk_id=f"{sid}:C{idx + 1}",
                        text=part,
                        location={"type": "html"},
                    )
                )
        else:
            clean_content = sanitize_chunk(content)
            if (
                clean_content
                and len(clean_content) >= 30
                and not is_garbled(clean_content)
            ):
                content_chunks.append(
                    Chunk(
                        source_id=sid,
                        chunk_id=f"{sid}:C1",
                        text=clean_content,
                        location={"type": "html"},
                    )
                )

    # ── Final chunk list: highlights first, then full-text ──
    # Only include highlights whose source passed content filters
    valid_highlights = [h for h in highlight_chunks if h.source_id in source_ids_seen]
    # Dedup: drop highlight chunks that duplicate a content chunk
    content_chunk_ids = {c.chunk_id for c in content_chunks}
    valid_highlights = [
        h for h in valid_highlights if h.chunk_id not in content_chunk_ids
    ]

    chunks = valid_highlights + content_chunks

    # ── Scoring diagnostics ──
    score_details = [d.get("_web_score_detail", {}) for d in ranked_dicts]

    return EvidencePack(
        sources=sources,
        chunks=chunks,
        diagnostics={
            "web_candidates": len(all_results),
            "web_extracted": len(sources),
            "web_chunks": len(chunks),
            "web_highlight_chunks": len(valid_highlights),
            "web_mode": "single_call",
            "web_score_details": score_details,
            "web_scoring_filter": _scoring_diag,
        },
    )
