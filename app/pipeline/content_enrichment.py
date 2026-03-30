"""Domain-aware content enrichment via Exa get_contents().

When the scenario text matches a thin-coverage domain (sanctions, economic
instruments, environmental regulation), fetch full text from a curated set
of high-value reference URLs.  This uses the same Exa budget as search()
(1 call = 1 budget unit) but guarantees hits on authoritative sources that
keyword search may miss.

Each domain has a list of reference URLs — these are stable government or
institutional pages that are updated in-place (e.g., OFAC guidance pages,
EU sanctions regulation summaries).
"""

import asyncio
import logging
import re
from functools import lru_cache

from exa_py import Exa as AsyncExa
from exa_py.api import TextContentsOptions

from app.evidence import EvidencePack, Source, Chunk
from app.text_utils import sanitize_text, sanitize_chunk, is_garbled
from app.retrievers.web_helpers import web_source_id, split_sentences
from app.retrievers.web_enrichment import enrich_web_source
from app.retrievers.exa_web import exa_call_budget
from app.config import load_tiered_allowlist

_log = logging.getLogger(__name__)

# ── Domain detection keywords ──
# If any keyword appears in the scenario text, activate that domain's URLs.

_DOMAIN_KEYWORDS: dict[str, list[str]] = {
    "sanctions": [
        "sanctions", "embargo", "sanctioned", "OFAC", "export control",
        "trade restriction", "reflag", "flag of convenience", "evasion",
        "dual-use", "restricted entity", "blocked person", "SDN",
        "economic pressure", "trade war", "tariff",
    ],
    "environmental": [
        "oil spill", "pollution", "environmental damage", "cleanup",
        "MARPOL", "Polar Code", "heavy fuel", "ballast water",
        "protected area", "marine protected", "ecosystem",
        "endangered species", "contamination",
    ],
}

# ── Reference URLs per domain ──
# Stable, authoritative pages.  get_contents() fetches their full text.
# Keep lists short — each URL group = 1 Exa API call.

_DOMAIN_URLS: dict[str, list[str]] = {
    "sanctions": [
        # US OFAC — Russia sanctions guidance
        "https://ofac.treasury.gov/sanctions-programs-and-country-information/russian-harmful-foreign-activities-sanctions",
        # EU — Russia sanctions overview
        "https://www.consilium.europa.eu/en/policies/sanctions-against-russia/",
        # CSIS — Arctic sanctions analysis
        "https://www.csis.org/analysis/arctic-sanctions",
        # Atlantic Council — Russia sanctions tracker
        "https://www.atlanticcouncil.org/blogs/econographics/russia-sanctions-database/",
        # US State Dept — Russia sanctions
        "https://www.state.gov/sanctions-programs-and-country-information/",
    ],
    "environmental": [
        # IMO — Polar Code
        "https://www.imo.org/en/MediaCentre/HotTopics/Pages/Polar-default.aspx",
        # Arctic Council — EPPR (Emergency Prevention, Preparedness and Response)
        "https://www.arctic-council.org/about/working-groups/eppr/",
        # PAME — Arctic shipping
        "https://pame.is/arctic-shipping",
        # NOAA — Arctic environmental response
        "https://response.restoration.noaa.gov/arctic",
    ],
}


def _detect_domains(scenario_text: str) -> list[str]:
    """Return list of thin-coverage domains detected in the scenario text."""
    text_lower = scenario_text.lower()
    matched = []
    for domain, keywords in _DOMAIN_KEYWORDS.items():
        if any(kw.lower() in text_lower for kw in keywords):
            matched.append(domain)
    return matched


async def enrich_from_known_urls(
    scenario_summary: str,
    countries: list[str],
    api_key: str,
    existing_source_ids: set[str] | None = None,
    max_calls: int = 2,
) -> EvidencePack | None:
    """Fetch full text from known high-value URLs for detected domains.

    Returns an EvidencePack with sources and chunks, or None if no domains
    matched or no budget remained.  Each domain's URL batch = 1 API call.
    """
    domains = _detect_domains(scenario_summary)
    if not domains:
        return None

    existing_sids = existing_source_ids or set()
    loop = asyncio.get_event_loop()
    all_sources: list[Source] = []
    all_chunks: list[Chunk] = []
    calls_made = 0

    tiered = load_tiered_allowlist()

    for domain in domains:
        if calls_made >= max_calls:
            break
        urls = _DOMAIN_URLS.get(domain, [])
        if not urls:
            continue

        # Skip URLs we already have
        urls_to_fetch = [
            u for u in urls
            if web_source_id(u) not in existing_sids
        ]
        if not urls_to_fetch:
            _log.info("  ├ Content enrichment [%s]: all URLs already in pack", domain)
            continue

        # Check budget
        remaining = exa_call_budget.get()
        if remaining <= 0:
            break

        # Fetch via get_contents — 1 API call for the batch
        try:
            exa_call_budget.set(remaining - 1)
            calls_made += 1

            result = await loop.run_in_executor(
                None,
                lambda: AsyncExa(api_key=api_key).get_contents(
                    urls_to_fetch[:5],  # Cap at 5 URLs per call
                    text=TextContentsOptions(max_characters=8000),
                ),
            )

            for item in result.results:
                url = item.url if hasattr(item, "url") else ""
                title = sanitize_text(item.title if hasattr(item, "title") else "")
                content = sanitize_text(item.text if hasattr(item, "text") else "")
                if not url or not content or len(content) < 50 or is_garbled(content):
                    continue

                sid = web_source_id(url)
                if sid in existing_sids:
                    continue
                existing_sids.add(sid)

                source = Source(
                    source_id=sid,
                    title=title or f"Reference: {domain}",
                    canonical_url=url,
                    tier="web",
                )
                source = enrich_web_source(source, tiered)
                if getattr(item, "published_date", None):
                    source.publish_date = item.published_date
                all_sources.append(source)

                # Chunk the content
                if len(content) > 4000:
                    parts = []
                    current = ""
                    for sentence in split_sentences(content):
                        if current and len(current) + len(sentence) > 3500:
                            parts.append(sanitize_chunk(current))
                            current = ""
                        current = (current + ". " + sentence).strip() if current else sentence
                    if current.strip():
                        parts.append(sanitize_chunk(current))
                    parts = [p for p in parts if p and len(p) >= 30 and not is_garbled(p)]
                    for idx, part in enumerate(parts[:3]):  # Max 3 chunks per source
                        all_chunks.append(
                            Chunk(
                                source_id=sid,
                                chunk_id=f"{sid}:E{idx + 1}",
                                text=part,
                                location={"type": "html", "enrichment": True},
                            )
                        )
                else:
                    clean = sanitize_chunk(content)
                    if clean and len(clean) >= 30 and not is_garbled(clean):
                        all_chunks.append(
                            Chunk(
                                source_id=sid,
                                chunk_id=f"{sid}:E1",
                                text=clean,
                                location={"type": "html", "enrichment": True},
                            )
                        )

            _log.info(
                "  ├ Content enrichment [%s]: fetched %d URLs → %d chunks",
                domain, len(urls_to_fetch[:5]), len(all_chunks),
            )

        except Exception as e:
            _log.warning("  ├ Content enrichment [%s]: failed (%s: %s)", domain, type(e).__name__, e)

    if not all_chunks:
        return None

    return EvidencePack(
        sources=all_sources,
        chunks=all_chunks,
        diagnostics={
            "content_enrichment_domains": domains,
            "content_enrichment_calls": calls_made,
            "content_enrichment_sources": len(all_sources),
            "content_enrichment_chunks": len(all_chunks),
        },
    )
