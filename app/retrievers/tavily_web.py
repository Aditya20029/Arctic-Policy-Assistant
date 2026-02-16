import hashlib

from tavily import AsyncTavilyClient

from app.evidence import EvidencePack, Source, Chunk


def web_source_id(url: str) -> str:
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    return f"W{h}"


async def tavily_web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int = 12,
    fetch_top_n: int = 6,
    search_depth: str = "advanced",
    chunks_per_source: int = 4,
) -> EvidencePack:
    """
    Search the web for evidence using Tavily.
    Fetches top_n results, extracts content, and chunks long documents.
    Always-on for accuracy — provides fresh web context alongside curated sources.
    """
    client = AsyncTavilyClient(api_key)
    allowed_set = set(d.lower() for d in (allowed_domains or []))

    # Search OPEN web (no domain restriction) for maximum coverage
    # Advanced depth = better ranking, more relevant results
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
    # Allowlisted first, then general — but take from both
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
        extract_depth="advanced",
        format="markdown",
        timeout=25.0,
        include_usage=True,
    )

    sources, chunks = [], []
    for item in (extracted.get("results") or []):
        url = item.get("url") or ""
        title = item.get("title") or "Web source"
        content = (item.get("raw_content") or item.get("content") or "").strip()
        if not url or not content:
            continue

        sid = web_source_id(url)
        sources.append(Source(source_id=sid, title=title, canonical_url=url, tier="web"))

        # Chunk long web content instead of truncating at 6000 chars
        if len(content) > 4000:
            # Split into ~3500 char chunks at sentence boundaries
            parts = []
            current = ""
            for sentence in content.split(". "):
                if current and len(current) + len(sentence) > 3500:
                    parts.append(current.strip())
                    current = ""
                current = (current + ". " + sentence).strip() if current else sentence
            if current.strip():
                parts.append(current.strip())
            for idx, part in enumerate(parts[:chunks_per_source]):
                chunks.append(Chunk(
                    source_id=sid,
                    chunk_id=f"{sid}:C{idx + 1}",
                    text=part,
                    location={"type": "html"},
                ))
        else:
            chunks.append(Chunk(
                source_id=sid,
                chunk_id=f"{sid}:C1",
                text=content,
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
