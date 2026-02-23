"""
Exa.ai web evidence retriever.

Uses the Exa Python SDK (exa-py) for single-call search with content extraction.
Returns an EvidencePack with sources and chunks.
"""
import asyncio
from urllib.parse import urlparse

from exa_py import Exa as AsyncExa
from exa_py.api import TextContentsOptions, HighlightsContentsOptions

from app.evidence import EvidencePack, Source, Chunk
from app.config import EXA_MAX_RESULTS
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled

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
) -> EvidencePack:
    """
    Search the web for evidence using Exa.ai.

    Single-call flow: search (with contents) → rank by allowlist → chunk.
    Optionally restricts search to specific domains and extracts highlights.
    """
    client = AsyncExa(api_key=api_key)
    allowed_set = set(d.lower() for d in (allowed_domains or []))

    # ── Build search kwargs ──
    search_kwargs: dict = {
        "query": question,
        "num_results": max_results,
        "type": search_type,
        # Omit contents= entirely for default (text, 10K chars)
        # or pass ContentsOptions when highlights are requested
    }

    if enable_highlights:
        search_kwargs["contents"] = {
            "text": TextContentsOptions(max_characters=10000),
            "highlights": HighlightsContentsOptions(
                num_sentences=3, query=question,
            ),
        }

    if include_domains:
        search_kwargs["include_domains"] = include_domains[:100]

    # ── Single API call: search + contents ──
    loop = asyncio.get_running_loop()
    search_response = await loop.run_in_executor(
        None,
        lambda: client.search(**search_kwargs),
    )

    # ── Rank results: allowlisted domains first, then general web ──
    all_results = search_response.results if hasattr(search_response, 'results') else []
    allowlisted = []
    general = []
    for r in all_results:
        url = r.url if hasattr(r, 'url') else ""
        try:
            domain = urlparse(url).netloc.lower()
        except Exception:
            domain = ""
        if any(domain == d or domain.endswith("." + d) for d in allowed_set):
            allowlisted.append(r)
        else:
            general.append(r)

    ranked = (allowlisted + general)[:keep_top_n]

    if not ranked:
        return EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"web": "no_results", "web_candidates": len(all_results)},
        )

    # ── Chunk full-text content ──
    sources, chunks = [], []
    source_ids_seen: set[str] = set()

    for item in ranked:
        url = item.url if hasattr(item, 'url') else ""
        title = sanitize_text(item.title if hasattr(item, 'title') else "Web source")
        content = sanitize_text(item.text if hasattr(item, 'text') else "")
        if not url or not content or is_garbled(content):
            continue

        sid = web_source_id(url)
        sources.append(Source(source_id=sid, title=title, canonical_url=url, tier="web"))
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
            # Filter out garbled or tiny parts
            parts = [p for p in parts if p and len(p) >= 30 and not is_garbled(p)]
            for idx, part in enumerate(parts[:chunks_per_source]):
                chunks.append(Chunk(
                    source_id=sid,
                    chunk_id=f"{sid}:C{idx + 1}",
                    text=part,
                    location={"type": "html"},
                ))
        else:
            clean_content = sanitize_chunk(content)
            if clean_content and len(clean_content) >= 30 and not is_garbled(clean_content):
                chunks.append(Chunk(
                    source_id=sid,
                    chunk_id=f"{sid}:C1",
                    text=clean_content,
                    location={"type": "html"},
                ))

    # ── Add highlight chunks (query-relevant excerpts from Exa) ──
    if enable_highlights:
        for item in ranked:
            url = item.url if hasattr(item, 'url') else ""
            highlights = getattr(item, 'highlights', None)
            if not url or not highlights:
                continue
            sid = web_source_id(url)
            # Only add highlights for sources that passed content filters
            if sid not in source_ids_seen:
                continue
            for h_idx, highlight_text in enumerate(highlights):
                clean_hl = sanitize_chunk(highlight_text)
                if clean_hl and len(clean_hl) >= 30 and not is_garbled(clean_hl):
                    hl_chunk_id = f"{sid}:H{h_idx + 1}"
                    # Skip if this highlight chunk already exists
                    if not any(c.chunk_id == hl_chunk_id for c in chunks):
                        chunks.append(Chunk(
                            source_id=sid,
                            chunk_id=hl_chunk_id,
                            text=clean_hl,
                            location={"type": "html", "highlight": True},
                        ))

    highlight_count = sum(1 for c in chunks if ":H" in c.chunk_id)
    return EvidencePack(
        sources=sources,
        chunks=chunks,
        diagnostics={
            "web_candidates": len(all_results),
            "web_extracted": len(sources),
            "web_chunks": len(chunks),
            "web_highlight_chunks": highlight_count,
            "web_mode": "single_call",
        },
    )
