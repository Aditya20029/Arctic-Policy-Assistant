"""Dedicated legal-authority lane for scenario analysis.

Separates binding law from general evidence so that [LAW] conclusions
are derived only from primary legal authority (treaty text, statutes,
tribunal rulings), while operational and policy context remains
available for [FACT], [INFERENCE], and [GAP] findings.

Usage:
    planner = plan_legal_anchors(scenario_text, actions, instrument_hints)
    law_pack = retrieve_law_pack(pack, planner, curated_db_path)
    # At enforcement time:
    validate_law_citations(report, law_pack)

Design principles:
    - law_pack contains ONLY binding primary authority
    - [LAW] findings must cite law_pack sources
    - If law_pack is empty, [LAW] findings are downgraded to [INFERENCE]
    - Fewer, stronger [LAW] findings is better than more weak ones
"""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# ── Law-eligible doc types ──
# Only these qualify as binding legal authority.
# official_policy_strategy is intentionally excluded — it represents
# state positions and interpretive guidance, not binding law.
LAW_DOC_TYPES = frozenset({"treaty_text", "statute_regulation"})

# ── Legal-anchor planner: deterministic instrument → article mapping ──
# Maps scenario keywords to specific instruments and articles.
# This is a lookup table, not an LLM call.

_INSTRUMENT_ARTICLE_MAP: dict[str, dict[str, list[str]]] = {
    "UNCLOS": {
        # Navigation and passage
        "northern sea route": ["Article 234", "Article 87", "Part V"],
        "northwest passage": ["Article 234", "Article 8", "Article 7"],
        "innocent passage": ["Article 17", "Article 19", "Article 21"],
        "transit passage": ["Article 37", "Article 38", "Article 44"],
        "freedom of navigation": ["Article 87", "Article 58", "Article 90"],
        "straight baselines": ["Article 7", "Article 8"],
        "internal waters": ["Article 8"],
        "territorial sea": ["Article 2", "Article 3"],
        "ice-covered": ["Article 234"],
        "ice covered": ["Article 234"],
        "pollution": ["Article 234", "Article 220", "Part XII"],
        "pilotage": ["Article 211", "Article 234"],
        # Maritime zones
        "eez": ["Article 55", "Article 56", "Article 57"],
        "exclusive economic zone": ["Article 55", "Article 56", "Article 57"],
        "continental shelf": ["Article 76", "Article 77", "Article 82"],
        "clcs": ["Article 76", "Annex II"],
        "high seas": ["Article 87", "Article 89"],
        # Resources
        "fisheries": ["Article 56", "Article 61", "Article 62", "Article 116"],
        "fishing": ["Article 56", "Article 61", "Article 62"],
        "marine scientific research": ["Article 238", "Article 246", "Article 252"],
        "survey": ["Article 246", "Article 252"],
        "hydrocarbon": ["Article 77"],
        "mineral": ["Article 77", "Article 82"],
        "offshore drilling": ["Article 77", "Article 208"],
        # Enforcement
        "hot pursuit": ["Article 111"],
        "boarding": ["Article 110"],
        "sovereign immunity": ["Article 95", "Article 96"],
        "warship": ["Article 29", "Article 30", "Article 95"],
        "state vessel": ["Article 95", "Article 96"],
        "submarine": ["Article 20"],
        # Cables and pipelines
        "cable": ["Article 112", "Article 113", "Article 79"],
        "pipeline": ["Article 79"],
    },
    "UN Charter": {
        "self-defense": ["Article 51"],
        "self defense": ["Article 51"],
        "use of force": ["Article 2(4)"],
        "armed attack": ["Article 51"],
        "security council": ["Chapter VII"],
        "military exercise": ["Article 2(4)", "Article 51"],
        "nato": ["Article 51"],
    },
    "Svalbard Treaty": {
        "svalbard": ["Article 1", "Article 2", "Article 3", "Article 9"],
        "spitsbergen": ["Article 1", "Article 2", "Article 3"],
        "equal access": ["Article 2", "Article 3"],
        "demilitarisation": ["Article 9"],
        "demilitarization": ["Article 9"],
        "fishing": ["Article 2"],
        "mining": ["Article 3"],
        "research": ["Article 5"],
    },
    "Polar Code": {
        "polar code": ["Part I-A", "Part II-A"],
        "heavy fuel oil": ["Regulation 43"],
        "ice class": ["Part I-A Chapter 1"],
        "polar waters": ["Part I-A"],
    },
    "IMO": {
        "marpol": ["Annex I", "Annex II"],
        "solas": ["Chapter V"],
        "imo": [],
    },
    "CAOFA": {
        "central arctic": [],
        "high seas fishing": [],
        "moratorium": [],
    },
}


@dataclass
class LegalAnchorPlan:
    """Output of the legal-anchor planner."""

    instruments: list[str] = field(default_factory=list)
    article_hints: list[str] = field(default_factory=list)
    law_query_terms: list[str] = field(default_factory=list)

    def has_targets(self) -> bool:
        return bool(self.instruments)


@dataclass
class LawPack:
    """Binding legal authority extracted for a scenario."""

    source_ids: set[str] = field(default_factory=set)
    chunk_ids: set[str] = field(default_factory=set)
    instruments_found: list[str] = field(default_factory=list)
    articles_found: list[str] = field(default_factory=list)
    primary_authority_present: bool = False

    def is_empty(self) -> bool:
        return len(self.source_ids) == 0

    def diagnostics(self) -> dict:
        return {
            "law_pack_sources": len(self.source_ids),
            "law_pack_chunks": len(self.chunk_ids),
            "law_instruments_found": self.instruments_found,
            "law_articles_found": self.articles_found[:10],
            "law_primary_authority_present": self.primary_authority_present,
        }


def plan_legal_anchors(
    scenario_text: str,
    actions: list[dict],
    instrument_hints: list[str] | None = None,
) -> LegalAnchorPlan:
    """Deterministic legal-anchor planner.

    Maps scenario text + parsed actions to specific instruments and articles.
    No LLM calls — purely keyword-based lookup.
    """
    text_lower = scenario_text.lower()
    # Also include action descriptions
    for a in actions:
        for field_name in ("description", "action", "legal_basis"):
            val = a.get(field_name, "")
            if val:
                text_lower += " " + val.lower()

    matched_instruments: list[str] = []
    matched_articles: list[str] = []
    query_terms: list[str] = []

    for instrument, keyword_map in _INSTRUMENT_ARTICLE_MAP.items():
        inst_matched = False
        for keyword, articles in keyword_map.items():
            if keyword in text_lower:
                if not inst_matched:
                    matched_instruments.append(instrument)
                    inst_matched = True
                matched_articles.extend(articles)
                query_terms.append(keyword)

    # Add explicit instrument hints (from retrieval plan or query understanding)
    if instrument_hints:
        for hint in instrument_hints:
            hint_upper = hint.upper()
            for inst in _INSTRUMENT_ARTICLE_MAP:
                if inst.upper() in hint_upper and inst not in matched_instruments:
                    matched_instruments.append(inst)

    # Deduplicate while preserving order
    seen_articles: set[str] = set()
    unique_articles = []
    for a in matched_articles:
        if a not in seen_articles:
            seen_articles.add(a)
            unique_articles.append(a)

    plan = LegalAnchorPlan(
        instruments=matched_instruments,
        article_hints=unique_articles[:15],
        law_query_terms=list(set(query_terms))[:10],
    )

    if plan.has_targets():
        logger.info(
            "  ├ Legal anchor plan: %s → articles %s",
            plan.instruments,
            plan.article_hints[:5],
        )

    return plan


def extract_law_pack(
    pack,
    plan: LegalAnchorPlan,
    source_meta: dict[str, dict] | None = None,
) -> LawPack:
    """Extract binding legal authority from the evidence pack.

    Filters pack.sources and pack.chunks to only those that qualify
    as binding legal authority (treaty_text, statute_regulation).

    This does NOT do additional retrieval — it filters what's already
    in the pack. For dedicated law retrieval, use retrieve_law_chunks().
    """
    law_source_ids: set[str] = set()
    law_chunk_ids: set[str] = set()
    instruments_found: list[str] = []
    articles_found: list[str] = []

    # Identify law-eligible sources
    for s in pack.sources:
        doc_type = None
        instrument = None

        if source_meta and s.source_id in source_meta:
            meta = source_meta[s.source_id]
            doc_type = meta.get("doc_type")
            instrument = meta.get("instrument")
        else:
            doc_type = getattr(s, "doc_type", None) or getattr(s, "tier", None)
            instrument = getattr(s, "instrument", None)

        if doc_type in LAW_DOC_TYPES:
            law_source_ids.add(s.source_id)
            if instrument and instrument not in instruments_found:
                instruments_found.append(instrument)

    # Collect chunks from law sources
    for c in pack.chunks:
        if c.source_id in law_source_ids:
            law_chunk_ids.add(c.chunk_id)
            # Check for article mentions in chunk text
            _article_pat = re.compile(r"Article\s+\d+[A-Za-z()\s]*", re.IGNORECASE)
            for match in _article_pat.finditer(c.text):
                article = match.group().strip()[:30]
                if article not in articles_found:
                    articles_found.append(article)

    law_pack = LawPack(
        source_ids=law_source_ids,
        chunk_ids=law_chunk_ids,
        instruments_found=instruments_found,
        articles_found=articles_found[:20],
        primary_authority_present=len(law_source_ids) > 0,
    )

    if not law_pack.is_empty():
        logger.info(
            "  ├ Law pack: %d sources, %d chunks, instruments=%s",
            len(law_source_ids),
            len(law_chunk_ids),
            instruments_found,
        )
    else:
        logger.info("  ├ Law pack: empty (no binding legal authority in evidence)")

    return law_pack


def retrieve_law_chunks(
    db_path: str,
    plan: LegalAnchorPlan,
    max_chunks: int = 20,
) -> list[dict]:
    """Dedicated law retrieval from curated DB.

    Scoped FTS5 query targeting only treaty_text and statute_regulation
    sources. Returns raw chunk dicts for merging into the evidence pack.
    """
    if not plan.has_targets():
        return []

    con = sqlite3.connect(db_path, check_same_thread=False)
    con.row_factory = sqlite3.Row

    # Build FTS5 query from instruments + articles
    fts_terms = []
    for inst in plan.instruments:
        fts_terms.append(f'"{inst}"')
    for article in plan.article_hints[:5]:
        fts_terms.append(f'"{article}"')
    for term in plan.law_query_terms[:3]:
        if len(term) > 3:
            fts_terms.append(f'"{term}"')

    if not fts_terms:
        con.close()
        return []

    fts_query = " OR ".join(fts_terms)

    try:
        rows = con.execute(
            """
            SELECT c.chunk_id, c.source_id, c.text, c.location,
                   s.title, s.doc_type, s.instrument, s.authority_tier
            FROM chunks c
            JOIN chunks_fts f ON c.rowid = f.rowid
            JOIN sources s ON c.source_id = s.source_id
            WHERE chunks_fts MATCH ?
            AND s.doc_type IN ('treaty_text', 'statute_regulation')
            ORDER BY s.authority_tier ASC, rank
            LIMIT ?
            """,
            (fts_query, max_chunks),
        ).fetchall()
    except Exception as e:
        logger.warning("Law retrieval FTS query failed: %s", e)
        rows = []
    finally:
        con.close()

    results = [dict(r) for r in rows]
    if results:
        logger.info(
            "  ├ Law retrieval: %d chunks from %d sources (query: %s)",
            len(results),
            len({r["source_id"] for r in results}),
            fts_query[:80],
        )

    return results


def validate_law_citations(
    report: dict,
    law_pack: LawPack,
) -> dict:
    """Validate that [LAW] findings cite law_pack sources.

    Returns diagnostics dict with validation results.
    Does NOT modify the report — that's done by _downgrade_law_finding
    in report_gates.py.
    """
    findings = report.get("key_findings", [])
    _law_tag = re.compile(r"^\[LAW\]", re.IGNORECASE)
    _cite_re = re.compile(r"\[([CLW][a-f0-9][A-Za-z0-9_]*)\]")

    law_findings_total = 0
    law_findings_in_pack = 0
    law_findings_outside_pack = []

    for i, finding in enumerate(findings):
        if not isinstance(finding, str):
            continue
        if not _law_tag.match(finding.strip()):
            continue
        law_findings_total += 1

        cited_ids = _cite_re.findall(finding)
        if not cited_ids:
            law_findings_outside_pack.append({"index": i, "reason": "no_citation"})
            continue

        # Check if any cited source is in law_pack
        in_pack = any(sid in law_pack.source_ids for sid in cited_ids)
        if in_pack:
            law_findings_in_pack += 1
        else:
            law_findings_outside_pack.append(
                {"index": i, "reason": "citation_not_in_law_pack", "cited": cited_ids}
            )

    return {
        "law_findings_total": law_findings_total,
        "law_findings_in_pack": law_findings_in_pack,
        "law_findings_outside_pack": law_findings_outside_pack,
        "law_pack_coverage": (
            law_findings_in_pack / law_findings_total if law_findings_total > 0 else 1.0
        ),
    }
