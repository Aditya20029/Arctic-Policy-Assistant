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
        "sanctions", "embargo", "sanctioned", "OFAC", "trade restriction",
        "reflag", "flag of convenience", "evasion", "restricted entity",
        "blocked person", "SDN", "economic pressure", "trade war", "tariff",
        "asset freeze", "financial sanctions", "sectoral sanctions",
        "sanctions violation", "circumvention", "blacklist", "watchlist",
        "designation", "sanctions compliance", "economic coercion",
    ],
    "environmental": [
        "oil spill", "pollution", "environmental damage", "cleanup",
        "MARPOL", "Polar Code", "heavy fuel", "ballast water",
        "protected area", "marine protected", "ecosystem", "endangered species",
        "contamination", "black carbon", "soot", "greenhouse gas", "GHG",
        "emissions", "carbon", "climate change", "Arctic warming",
        "environmental assessment", "EIA", "vessel discharge", "sewage",
        "noise pollution", "underwater noise", "ice melt", "permafrost",
    ],
    "treaty_legal": [
        # Core UNCLOS
        "UNCLOS", "law of the sea", "continental shelf", "treaty",
        "convention", "exclusive economic zone", "EEZ", "territorial sea",
        "high seas", "transit passage", "innocent passage", "freedom of navigation",
        "marine scientific research", "baseline", "maritime boundary",
        "submarine cable", "undersea cable", "coastal state", "flag state",
        # Specific treaties
        "Svalbard Treaty", "Spitsbergen", "ILO 169", "Polar Code",
        "SAR agreement", "search and rescue agreement", "CAOFA",
        "fisheries agreement", "oil spill agreement",
        # Military / airspace
        "SOFA", "status of forces", "military exercise", "joint exercise",
        "overflight", "airspace", "ICAO", "Chicago Convention", "ADIZ",
        "air defense identification", "intercept", "NATO", "article 5",
        # Port / domestic
        "port state", "harbour act", "port access", "port restriction",
        # Export / data
        "export control", "EAR", "ITAR", "dual-use", "data sharing",
        # Emissions / IMO
        "IMO", "MEPC", "emissions control", "emission control area", "MARPOL",
        # Diplomatic
        "Vienna Convention", "diplomatic immunity", "non-interference",
        "sovereignty", "UN Charter",
        # General legal
        "jurisdiction", "customary international law", "international law",
        "maritime law", "admiralty",
    ],
    "port_state": [
        "port access", "port restriction", "port control", "harbour", "harbor",
        "berth", "dock", "vessel inspection", "flag state", "port state",
        "port ban", "deny entry", "Norwegian port", "port detention",
        "pilotage", "piloting", "harbor master", "maritime authority",
        "port security", "port facility", "bunkering", "icebreaker",
        "ice-breaking", "coastal state enforcement",
    ],
    "export_control": [
        "export control", "EAR", "ITAR", "dual-use", "technology transfer",
        "classified", "data sharing", "arms export", "Wassenaar",
        "munitions list", "commerce control list", "strategic goods", "end-use",
        "reexport", "deemed export", "technical data", "technical assistance",
        "license requirement", "commodity jurisdiction", "critical technology",
        "satellite data", "bathymetric data", "geospatial data", "mapping data",
        "encryption", "autonomous systems", "AI technology",
        "end-use certificate", "strategic technology",
    ],
    "fisheries": [
        "fisheries", "fishing", "fish stocks", "CAOFA", "NEAFC",
        "central arctic ocean fisheries", "moratorium", "IUU fishing",
        "fisheries management", "overfishing", "quota", "catch limits",
        "fishing vessel", "fishing fleet", "marine resources", "living resources",
        "illegal fishing", "unreported fishing", "subsistence fishing",
        "fisheries enforcement", "fisheries patrol",
    ],
    "indigenous": [
        "indigenous", "Inuit", "Sami", "Saami", "Sámi", "ILO 169",
        "self-determination", "FPIC", "free prior and informed consent",
        "Arctic peoples", "circumpolar", "Yupik", "Aleut", "First Nations",
        "traditional knowledge", "traditional practices", "land rights",
        "indigenous consultation", "community consultation", "tribal",
        "cultural heritage", "sacred site", "harvesting", "subsistence",
        "reindeer", "Sámediggi", "Permanent Participants",
    ],
    "military": [
        "military exercise", "joint exercise", "naval exercise",
        "military cooperation", "defense cooperation", "defense agreement",
        "Arctic deployment", "military presence", "NATO exercise",
        "bilateral military", "bilateral defense", "interoperability",
        "military basing", "base agreement", "forward deployment",
        "Arctic defense", "military readiness", "force posture",
        "Cold Response", "Trident Juncture", "Northern Fleet",
        "submarine", "ballistic missile", "SSBN", "early warning",
        "military aviation", "air patrol", "SOFA", "status of forces",
        "SDCA", "supplementary defense",
    ],
    "shipping": [
        "shipping", "vessel", "ship", "cargo", "maritime commerce",
        "Northern Sea Route", "NSR", "Northwest Passage", "NWP",
        "Arctic shipping", "polar shipping", "merchant vessel",
        "vessel traffic", "shipping route", "sea lane",
        "icebreaker", "ice-class", "ice-strengthened",
        "shipping season", "navigation season", "LNG", "tanker",
        "commercial shipping", "maritime traffic", "shipping insurance",
    ],
    "sovereignty": [
        "sovereignty", "sovereign", "territorial claim", "territorial dispute",
        "maritime boundary", "boundary delimitation", "continental shelf claim",
        "extended continental shelf", "CLCS", "overlapping claims",
        "sovereignty dispute", "border dispute", "jurisdiction",
        "freedom of navigation operation", "FONOP",
        "diplomatic protest", "formal complaint", "diplomatic note",
        "vessel boarding", "ship seizure", "detention at sea",
        "confrontation", "standoff", "airspace violation",
    ],
    "cyber": [
        "cyber", "cyberattack", "cyber warfare", "information warfare",
        "info ops", "information operations", "disinformation", "propaganda",
        "election interference", "electoral manipulation", "hacking",
        "malware", "ransomware", "espionage", "SIGINT", "ELINT",
        "cable cutting", "subsea cable", "fiber optic",
        "GPS jamming", "GPS spoofing", "GNSS interference",
        "communications infrastructure", "critical infrastructure",
    ],
    "energy": [
        "oil exploration", "oil drilling", "petroleum", "natural gas", "LNG",
        "mineral extraction", "mining", "rare earth", "critical minerals",
        "hydrocarbon", "Arctic resource", "Arctic energy",
        "renewable energy", "wind power", "resource development",
        "extraction license", "resource concession", "deepwater drilling",
        "pipeline", "energy corridor", "LNG terminal",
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
    "treaty_legal": [
        # UN — UNCLOS full text
        "https://www.un.org/depts/los/convention_agreements/texts/unclos/unclos_e.pdf",
        # UN Treaty Collection — UNCLOS status
        "https://treaties.un.org/Pages/ViewDetailsIII.aspx?src=TREATY&mtdsg_no=XXI-6&chapter=21&Temp=mtdsg3&clang=_en",
        # Arctic Council — key agreements and documents
        "https://www.arctic-council.org/about/documents/",
        # Arctic Council — SAR Agreement
        "https://oaarchive.arctic-council.org/items/ee4c9907-7270-41f6-b681-f797fc81659f",
        # Svalbard Treaty text
        "https://lovdata.no/dokument/NL/lov/1920-02-09",
        # IMO — Polar Code (MEPC resolution)
        "https://www.imo.org/en/MediaCentre/HotTopics/Pages/Polar-default.aspx",
        # ICAO — Chicago Convention / annexes (airspace rules)
        "https://www.icao.int/publications/pages/doc7300.aspx",
        # Vienna Convention on Diplomatic Relations
        "https://legal.un.org/ilc/texts/instruments/english/conventions/9_1_1961.pdf",
        # UN Charter full text
        "https://www.un.org/en/about-us/un-charter/full-text",
        # NATO SOFA text
        "https://www.nato.int/cps/en/natohq/official_texts_17265.htm",
        # US-Norway bilateral defense cooperation agreement (SDCA)
        "https://www.regjeringen.no/en/topics/defence/supplementary-defense-cooperation-agreement-sdca/id2811527/",
    ],
    "port_state": [
        # Norwegian Harbour and Fairway Act (Havne- og farvannsloven)
        "https://lovdata.no/dokument/NL/lov/2019-06-21-70",
        # Norwegian Maritime Code (Sjøloven)
        "https://lovdata.no/dokument/NL/lov/1994-06-24-39",
        # Norwegian Svalbard Act
        "https://lovdata.no/dokument/NL/lov/1925-07-17-11",
        # IMO — Port State Control
        "https://www.imo.org/en/OurWork/MSAS/Pages/PortStateControl.aspx",
        # Paris MoU on Port State Control
        "https://www.parismou.org/about-us/organisation",
    ],
    "export_control": [
        # US EAR — Export Administration Regulations (BIS)
        "https://www.bis.gov/regulations/export-administration-regulations-ear",
        # US ITAR — DDTC overview
        "https://www.pmddtc.state.gov/ddtc_public/ddtc_public?id=ddtc_public_portal_itar_landing",
        # US Arms Export Control Act
        "https://uscode.house.gov/view.xhtml?path=/prelim@title22/chapter39&edition=prelim",
        # Wassenaar Arrangement — dual-use export controls
        "https://www.wassenaar.org/control-lists/",
        # Norway — Strategic Goods Control (eksportkontroll)
        "https://www.regjeringen.no/en/topics/foreign-affairs/export-control/id2008482/",
    ],
    "fisheries": [
        # Central Arctic Ocean Fisheries Agreement
        "https://www.mofa.go.jp/files/000449233.pdf",
        # FAO — Arctic fisheries
        "https://www.fao.org/fishery/en/facp/search",
        # NEAFC
        "https://www.neafc.org/basictexts",
    ],
    "indigenous": [
        # ILO Convention 169
        "https://www.ilo.org/dyn/normlex/en/f?p=NORMLEXPUB:12100:0::NO::P12100_ILO_CODE:C169",
        # Inuit Circumpolar Council
        "https://www.inuitcircumpolar.com/icc-declarations/",
        # UN Declaration on Indigenous Peoples
        "https://www.un.org/development/desa/indigenouspeoples/declaration-on-the-rights-of-indigenous-peoples.html",
    ],
    "military": [
        # NATO — SOFA and key agreements
        "https://www.nato.int/cps/en/natohq/official_texts_17265.htm",
        # US DoD — Arctic Strategy
        "https://media.defense.gov/2024/Jul/22/2003507411/-1/-1/0/DOD-ARCTIC-STRATEGY.PDF",
        # Norwegian Defence — international cooperation
        "https://www.regjeringen.no/en/topics/defence/id215/",
    ],
    "shipping": [
        # IMO — SOLAS (Safety of Life at Sea)
        "https://www.imo.org/en/About/Conventions/Pages/International-Convention-for-the-Safety-of-Life-at-Sea-(SOLAS),-1974.aspx",
        # IMO — Polar Code
        "https://www.imo.org/en/MediaCentre/HotTopics/Pages/Polar-default.aspx",
        # Arctic Council PAME — shipping
        "https://pame.is/arctic-shipping",
    ],
    "sovereignty": [
        # UN CLCS — Continental Shelf submissions
        "https://www.un.org/Depts/los/clcs_new/commission_documents.htm",
        # UNCLOS dispute settlement
        "https://legal.un.org/avl/ha/unclos/unclos.html",
        # ITLOS — Law of the Sea Tribunal
        "https://www.itlos.org/en/main/cases/",
    ],
    "cyber": [
        # NATO — Cyber Defence
        "https://www.nato.int/cps/en/natohq/topics_78170.htm",
        # CISA — Cybersecurity guidance
        "https://www.cisa.gov/topics/cyber-threats-and-advisories",
    ],
    "energy": [
        # US DOE — Arctic energy
        "https://www.energy.gov/arctic",
        # Norwegian Petroleum Directorate
        "https://www.npd.no/en/",
        # Arctic Council SDWG — Sustainable Development
        "https://www.arctic-council.org/about/working-groups/sdwg/",
    ],
}


def _detect_domains(scenario_text: str) -> list[str]:
    """Return list of thin-coverage domains detected in the scenario text."""
    text_lower = scenario_text.lower()
    # treaty_legal always included — legal authority is needed for every scenario
    matched = ["treaty_legal"]
    for domain, keywords in _DOMAIN_KEYWORDS.items():
        if domain == "treaty_legal":
            continue  # already included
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
    loop = asyncio.get_running_loop()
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
        urls_to_fetch = [u for u in urls if web_source_id(u) not in existing_sids]
        if not urls_to_fetch:
            _log.info("  ├ Content enrichment [%s]: all URLs already in pack", domain)
            continue

        # Check budget
        remaining = exa_call_budget.get()
        if remaining <= 0:
            break

        # Fetch via get_contents — 1 API call for the batch
        # Treaty/legal documents need more text than policy summaries
        # Legal domains get more text to capture full statute/treaty provisions
        _LEGAL_DOMAINS = {"treaty_legal", "port_state", "export_control", "sovereignty", "military"}
        _max_chars = 32000 if domain in _LEGAL_DOMAINS else 10000
        try:
            exa_call_budget.set(remaining - 1)
            calls_made += 1

            _urls_batch = urls_to_fetch[:5]
            result = await loop.run_in_executor(
                None,
                lambda: AsyncExa(api_key=api_key).get_contents(
                    _urls_batch,
                    text=TextContentsOptions(max_characters=_max_chars),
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
                        current = (
                            (current + ". " + sentence).strip() if current else sentence
                        )
                    if current.strip():
                        parts.append(sanitize_chunk(current))
                    parts = [
                        p for p in parts if p and len(p) >= 30 and not is_garbled(p)
                    ]
                    # Treaty/legal documents need more chunks to capture operative articles
                    _max_chunks_per_src = 6 if domain == "treaty_legal" else 3
                    for idx, part in enumerate(parts[:_max_chunks_per_src]):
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
                domain,
                len(urls_to_fetch[:5]),
                len(all_chunks),
            )

        except Exception as e:
            _log.warning(
                "  ├ Content enrichment [%s]: failed (%s: %s)",
                domain,
                type(e).__name__,
                e,
            )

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
