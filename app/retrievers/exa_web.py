"""
Exa.ai web evidence retriever.

Uses the Exa Python SDK (exa-py) for two-step search + content extraction.
Returns an EvidencePack with sources and chunks.
"""
import asyncio
from urllib.parse import urlparse

from exa_py import Exa as AsyncExa

from app.evidence import EvidencePack, Source, Chunk
from app.config import EXA_MAX_RESULTS, EXA_CONTENTS_TIMEOUT_S
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled

# Shared helpers for sentence splitting and source ID generation
from app.retrievers.web_helpers import web_source_id, split_sentences


async def exa_web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int = EXA_MAX_RESULTS,
    fetch_top_n: int = 6,
    search_type: str = "auto",
    chunks_per_source: int = 4,
) -> EvidencePack:
    """
    Search the web for evidence using Exa.ai.
    Two-step flow: search → rank by allowlist → get_contents → chunk.
    """
    client = AsyncExa(api_key=api_key)
    allowed_set = set(d.lower() for d in (allowed_domains or []))

    # Step 1: Search (Exa client is synchronous — run in executor)
    loop = asyncio.get_running_loop()
    search_response = await loop.run_in_executor(
        None,
        lambda: client.search(
            query=question,
            num_results=max_results,
            type=search_type,
            contents=False,
        ),
    )

    # Rank results: allowlisted domains first, then general web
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

    ranked = (allowlisted + general)[:fetch_top_n]
    urls = [r.url for r in ranked if hasattr(r, 'url') and r.url]

    if not urls:
        return EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"web": "no_results", "web_candidates": len(all_results)},
        )

    # Step 2: Get contents with timeout (synchronous client — run in executor)
    contents_response = await asyncio.wait_for(
        loop.run_in_executor(None, lambda: client.get_contents(urls=urls, text=True)),
        timeout=EXA_CONTENTS_TIMEOUT_S,
    )

    content_items = contents_response.results if hasattr(contents_response, 'results') else []

    sources, chunks = [], []
    for item in content_items:
        url = item.url if hasattr(item, 'url') else ""
        title = sanitize_text(item.title if hasattr(item, 'title') else "Web source")
        content = sanitize_text(item.text if hasattr(item, 'text') else "")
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

    return EvidencePack(
        sources=sources,
        chunks=chunks,
        diagnostics={
            "web_candidates": len(all_results),
            "web_extracted": len(sources),
            "web_chunks": len(chunks),
        },
    )
