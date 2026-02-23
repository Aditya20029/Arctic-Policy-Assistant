"""
Tavily web search provider.

Searches the web via Tavily API, extracts content, and chunks long documents
into an EvidencePack. Uses shared helpers from web_helpers for sentence splitting
and source ID generation.
"""
from tavily import AsyncTavilyClient

from app.evidence import EvidencePack, Source, Chunk
from app.config import TAVILY_MAX_RESULTS, TAVILY_EXTRACT_TIMEOUT_S
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled
from app.retrievers.web_helpers import split_sentences, web_source_id


async def tavily_web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int = TAVILY_MAX_RESULTS,
    fetch_top_n: int = 6,
    search_depth: str = "advanced",
    chunks_per_source: int = 4,
    extract_depth: str = "advanced",
) -> EvidencePack:
    """
    Search the web for evidence using Tavily.
    Fetches top_n results, extracts content, and chunks long documents.
    """
    client = AsyncTavilyClient(api_key)
    allowed_set = set(d.lower() for d in (allowed_domains or []))

    search = await client.search(
        query=question,
        search_depth=search_depth,
        auto_parameters=False,
        max_results=max_results,
        include_answer=False,
        include_raw_content=False,
        include_usage=True,
    )

    # Rank results: allowlisted domains first, then general web
    all_results = search.get("results") or []
    allowlisted = []
    general = []
    for r in all_results:
        url = r.get("url", "")
        try:
            from urllib.parse import urlparse
            domain = urlparse(url).netloc.lower()
        except Exception:
            domain = ""
        if any(domain == d or domain.endswith("." + d) for d in allowed_set):
            allowlisted.append(r)
        else:
            general.append(r)
    ranked = (allowlisted + general)[:fetch_top_n]
    urls = [r.get("url") for r in ranked if r.get("url")]

    if not urls:
        return EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"web": "no_results", "search_usage": search.get("usage"), "web_candidates": 0},
        )

    extracted = await client.extract(
        urls=urls,
        query=question,
        chunks_per_source=chunks_per_source,
        extract_depth=extract_depth,
        format="markdown",
        timeout=TAVILY_EXTRACT_TIMEOUT_S,
        include_usage=True,
    )

    sources, chunks = [], []
    for item in (extracted.get("results") or []):
        url = item.get("url") or ""
        title = sanitize_text(item.get("title") or "Web source")
        content = sanitize_text(item.get("raw_content") or item.get("content") or "")
        if not url or not content or is_garbled(content):
            continue

        sid = web_source_id(url)
        sources.append(Source(source_id=sid, title=title, canonical_url=url, tier="web"))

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

    return EvidencePack(
        sources=sources,
        chunks=chunks,
        diagnostics={
            "web_candidates": len(search.get("results") or []),
            "web_extracted": len(sources),
            "web_chunks": len(chunks),
            "search_usage": search.get("usage"),
            "extract_usage": extracted.get("usage"),
        },
    )
