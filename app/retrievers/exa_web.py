"""
Exa.ai web evidence retriever.

Uses the Exa Python SDK (exa-py) for single-call search with content extraction.
Returns an EvidencePack with sources and chunks.

Budget control: ``exa_call_budget`` context-var tracks remaining API calls per
scenario.  Every ``_search_exa_batches`` call decrements the counter.  When the
budget hits zero, subsequent calls return empty results instead of hitting the
API.  This prevents credit exhaustion during benchmark runs.
"""

import asyncio
import logging
from collections.abc import Sequence
from contextvars import ContextVar

from exa_py import Exa as AsyncExa
from exa_py.api import TextContentsOptions, HighlightsContentsOptions

from app.evidence import EvidencePack, Source, Chunk
from app.config import EXA_MAX_RESULTS, load_tiered_allowlist
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled
from app.retrievers.web_scoring import score_web_results
from app.retrievers.web_enrichment import enrich_web_source, normalize_domain

# Shared helpers for sentence splitting and source ID generation
from app.retrievers.web_helpers import web_source_id, split_sentences

_log = logging.getLogger(__name__)
_EXA_INCLUDE_DOMAIN_LIMIT = 100

# ── Per-request Exa call budget + circuit breaker ──
# Set at the start of each request by the retrieval pipeline or chat handler.
# Each Exa.search() call decrements by 1.  When <= 0, calls are skipped.
exa_call_budget: ContextVar[int] = ContextVar("exa_call_budget", default=999)
# Circuit breaker: set True after a 402 (no credits) or 2+ 429s (rate limit).
# Once tripped, all subsequent Exa calls in the same request are skipped.
exa_circuit_open: ContextVar[bool] = ContextVar("exa_circuit_open", default=False)
_consecutive_429s: ContextVar[int] = ContextVar("_consecutive_429s", default=0)


def _prepare_domain_batches(
    domains: Sequence[str] | None,
    batch_size: int = _EXA_INCLUDE_DOMAIN_LIMIT,
) -> list[list[str]]:
    """Normalize, dedupe, and batch include_domains for the provider."""
    if not domains:
        return []

    normalized: list[str] = []
    seen: set[str] = set()
    for domain in domains:
        if not isinstance(domain, str):
            continue
        cleaned = normalize_domain(domain.strip().lower())
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)

    if not normalized:
        return []

    return [
        normalized[i : i + batch_size] for i in range(0, len(normalized), batch_size)
    ]


async def _search_exa_batches(
    api_key: str,
    search_kwargs: dict,
    domain_batches: list[list[str]],
) -> tuple[list, dict]:
    """Execute one or more Exa searches and merge provider results.

    Respects the ``exa_call_budget`` context-var.  Each batch counts as 1 call.
    Batches beyond the budget are skipped and logged.
    """
    loop = asyncio.get_running_loop()
    batches_to_run = domain_batches or [None]

    # Circuit breaker check
    if exa_circuit_open.get():
        _log.info("  ├ Exa circuit OPEN — skipping %d batch(es)", len(batches_to_run))
        return [], {
            "web_api_calls": 0,
            "web_budget_skipped": len(batches_to_run),
            "web_circuit_breaker": True,
        }

    # Budget check: trim batches to remaining budget
    remaining = exa_call_budget.get()
    if remaining <= 0:
        _log.info(
            "  ├ Exa budget exhausted — skipping %d batch(es)", len(batches_to_run)
        )
        return [], {
            "web_api_calls": 0,
            "web_domain_batches": 0,
            "web_include_domains_requested": 0,
            "web_duplicate_urls_dropped": 0,
            "web_budget_skipped": len(batches_to_run),
        }
    if len(batches_to_run) > remaining:
        skipped = len(batches_to_run) - remaining
        _log.info(
            "  ├ Exa budget: trimming %d batch(es) to %d remaining", skipped, remaining
        )
        batches_to_run = batches_to_run[:remaining]

    # Decrement budget for the calls we're about to make
    exa_call_budget.set(remaining - len(batches_to_run))

    async def _search_one(batch: list[str] | None):
        kwargs = dict(search_kwargs)
        if batch:
            kwargs["include_domains"] = batch
        try:
            return await loop.run_in_executor(
                None,
                lambda: AsyncExa(api_key=api_key).search(**kwargs),
            )
        except Exception as e:
            err_str = str(e)
            status = getattr(e, "status_code", 0) or 0
            # Extract status from error message if not on the exception
            if not status:
                import re as _re

                m = _re.search(r"\b(402|429)\b", err_str)
                if m:
                    status = int(m.group(1))
            if status == 402:
                _log.warning("  ├ Exa 402 NO_MORE_CREDITS — circuit breaker OPEN")
                exa_circuit_open.set(True)
                return None
            if status == 429:
                prev = _consecutive_429s.get()
                _consecutive_429s.set(prev + 1)
                if prev + 1 >= 2:
                    _log.warning("  ├ Exa 2+ consecutive 429s — circuit breaker OPEN")
                    exa_circuit_open.set(True)
                else:
                    _log.info("  ├ Exa 429 rate limited (count=%d)", prev + 1)
                return None
            raise

    responses = await asyncio.gather(
        *[_search_one(batch) for batch in batches_to_run],
        return_exceptions=True,
    )

    merged_results: list = []
    seen_urls: set[str] = set()
    duplicate_urls = 0
    for response in responses:
        if response is None or isinstance(response, Exception):
            continue
        results = response.results if hasattr(response, "results") else []
        for result in results:
            url = getattr(result, "url", "") or ""
            key = url.strip().lower()
            if key and key in seen_urls:
                duplicate_urls += 1
                continue
            if key:
                seen_urls.add(key)
            merged_results.append(result)

    diagnostics = {
        "web_api_calls": len(batches_to_run),
        "web_domain_batches": sum(1 for b in batches_to_run if b),
        "web_include_domains_requested": sum(len(b) for b in batches_to_run if b),
        "web_duplicate_urls_dropped": duplicate_urls,
        "web_budget_remaining": exa_call_budget.get(),
    }
    return merged_results, diagnostics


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
    query_type: str | None = None,
) -> EvidencePack:
    """
    Search the web for evidence using Exa.ai.

    Single-call flow: search (with contents) → score → chunk → enrich.
    Optionally restricts search to specific domains and extracts highlights.
    """
    # ── Build search kwargs ──
    search_kwargs: dict = {
        "query": question,
        "num_results": max_results,
        "type": search_type,
    }

    if enable_highlights:
        # Legal queries need more text and more highlight sentences
        # to capture treaty provisions and operative clauses
        _is_legal = query_type in ("legal_provision",) if query_type else False
        _max_chars = 16000 if _is_legal else 10000
        _num_sentences = 6 if _is_legal else 3
        search_kwargs["contents"] = {
            "text": TextContentsOptions(max_characters=_max_chars),
            "highlights": HighlightsContentsOptions(
                num_sentences=_num_sentences,
                query=question,
            ),
        }

    # Wire allowed_domains into the provider request when include_domains is not set.
    # Previously allowed_domains was accepted but silently ignored.
    effective_domains = include_domains or allowed_domains or None
    domain_batches = _prepare_domain_batches(effective_domains)

    # ── One or more provider calls: search + contents ──
    all_results, provider_diag = await _search_exa_batches(
        api_key=api_key,
        search_kwargs=search_kwargs,
        domain_batches=domain_batches,
    )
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
            diagnostics={
                "web": "no_results",
                "web_candidates": len(all_results),
                **provider_diag,
            },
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

    pack = EvidencePack(
        sources=sources,
        chunks=chunks,
        diagnostics={
            "web_candidates": len(all_results),
            "web_extracted": len(sources),
            "web_chunks": len(chunks),
            "web_highlight_chunks": len(valid_highlights),
            "web_mode": (
                "batched_call"
                if provider_diag.get("web_api_calls", 1) > 1
                else "single_call"
            ),
            "web_include_domains_effective": sum(
                len(batch) for batch in domain_batches
            ),
            "web_score_details": score_details,
            "web_scoring_filter": _scoring_diag,
            **provider_diag,
        },
    )

    # Phase 5: persist a snapshot of every web chunk so a later audit can
    # replay what the LLM actually saw. Fire-and-forget style — the
    # persistence helper never raises and falls through to a no-op on any
    # DB error, so this cannot slow or break web retrieval.
    try:
        from app.config import OPS_DB_PATH
        from app.pipeline.web_snapshots import persist_snapshots_from_pack

        snapshot_ids = await persist_snapshots_from_pack(
            str(OPS_DB_PATH), pack, query=question, provider="exa"
        )
        if snapshot_ids:
            pack.diagnostics["web_snapshot_ids"] = snapshot_ids
    except (ImportError, RuntimeError) as _snap_exc:
        # Snapshotting is optional observability — never block retrieval.
        import logging as _logging

        _logging.getLogger(__name__).debug(
            "web snapshot skipped: %s", _snap_exc
        )

    return pack
