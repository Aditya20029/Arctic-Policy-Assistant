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

import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field

from app.evidence import Chunk, Source, derive_authority_sub_tier
from app.pipeline.helpers import infer_legal_instrument_hint

logger = logging.getLogger(__name__)

# ── Law-eligible doc types ──
# Only these qualify as binding legal authority.
# official_policy_strategy is intentionally excluded — it represents
# state positions and interpretive guidance, not binding law.
LAW_DOC_TYPES = frozenset({"treaty_text", "statute_regulation", "legal_instrument"})

# ── Legal-anchor planner: deterministic instrument → article mapping ──
# Maps scenario keywords to specific instruments and articles.
# This is a lookup table, not an LLM call.

_INSTRUMENT_ARTICLE_MAP: dict[str, dict[str, list[str]]] = {
    "UNCLOS": {
        # Navigation and passage
        "northern sea route": ["Article 234", "Article 87", "Part V"],
        "nsr": ["Article 234", "Article 87", "Part V"],
        "northwest passage": ["Article 234", "Article 8", "Article 7"],
        "nwp": ["Article 234", "Article 8", "Article 7"],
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
        "delimitation": ["Article 74", "Article 83", "Article 15"],
        "maritime boundary": ["Article 74", "Article 83", "Article 15"],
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

_INSTRUMENT_ALIASES: dict[str, set[str]] = {
    "UNCLOS": {
        "unclos",
        "united nations convention on the law of the sea",
        "law of the sea",
    },
    "UN Charter": {
        "un charter",
        "united nations charter",
        "charter of the united nations",
    },
    "Svalbard Treaty": {
        "svalbard treaty",
        "spitsbergen treaty",
        "treaty concerning spitzbergen",
        "treaty concerning spitsbergen",
    },
    "Polar Code": {
        "polar code",
        "international code for ships operating in polar waters",
    },
    "IMO": {
        "imo",
        "international maritime organization",
        "marpol",
        "solas",
    },
    "CAOFA": {
        "caofa",
        "central arctic ocean fisheries agreement",
    },
}


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", str(text or "").lower()).strip()


def _reference_variants(reference: str) -> set[str]:
    ref = _norm(reference)
    variants = {ref}
    if ref.startswith("article "):
        suffix = ref[len("article ") :].strip()
        variants.update({f"art. {suffix}", f"art {suffix}"})
    elif ref.startswith("regulation "):
        suffix = ref[len("regulation ") :].strip()
        variants.update({f"reg. {suffix}", f"reg {suffix}"})
    return variants


def _match_count(text: str, candidates: list[str] | set[str]) -> int:
    haystack = _norm(text)
    if not haystack:
        return 0
    return sum(
        1 for candidate in candidates if candidate and _norm(candidate) in haystack
    )


def _instrument_variants(instrument: str) -> set[str]:
    variants = set(_INSTRUMENT_ALIASES.get(instrument, set()))
    variants.add(_norm(instrument))
    return {v for v in variants if v}


def _instrument_match_count(text: str, instruments: list[str]) -> int:
    haystack = _norm(text)
    if not haystack:
        return 0
    hits = 0
    for instrument in instruments:
        if any(variant in haystack for variant in _instrument_variants(instrument)):
            hits += 1
    return hits


def _reference_match_count(text: str, references: list[str]) -> int:
    haystack = _norm(text)
    if not haystack:
        return 0
    hits = 0
    for reference in references:
        if any(variant in haystack for variant in _reference_variants(reference)):
            hits += 1
    return hits


def _source_relevance(
    meta: dict, chunk_rows: list[dict], plan: "LegalAnchorPlan"
) -> tuple[int, int, int]:
    """Score whether a legal source is relevant to the legal-anchor plan."""
    source_blob = " ".join(
        [
            str(meta.get("title") or ""),
            str(meta.get("instrument") or ""),
            str(meta.get("canonical_url") or ""),
        ]
    )
    if not plan.has_targets():
        return (0, 0, 0)

    instrument_hits = _instrument_match_count(source_blob, plan.instruments)
    if not instrument_hits:
        inferred = infer_legal_instrument_hint(source_blob)
        if inferred and inferred in plan.instruments:
            instrument_hits = 1

    reference_hits = _reference_match_count(source_blob, plan.article_hints)
    query_hits = _match_count(source_blob, plan.law_query_terms)

    for row in chunk_rows:
        chunk_blob = " ".join(
            [
                str(row.get("text") or ""),
                str(row.get("section_path") or ""),
                str(row.get("heading") or ""),
            ]
        )
        instrument_hits = max(
            instrument_hits,
            _instrument_match_count(chunk_blob, plan.instruments),
        )
        reference_hits = max(
            reference_hits,
            _reference_match_count(chunk_blob, plan.article_hints),
        )
        query_hits = max(query_hits, _match_count(chunk_blob, plan.law_query_terms))

    return instrument_hits, reference_hits, query_hits


def _is_relevant_law_source(
    meta: dict, chunk_rows: list[dict], plan: "LegalAnchorPlan"
) -> bool:
    instrument_hits, reference_hits, query_hits = _source_relevance(
        meta,
        chunk_rows,
        plan,
    )
    if not plan.has_targets():
        return True
    if instrument_hits > 0:
        return True
    if reference_hits > 0:
        return True
    return not plan.article_hints and query_hits > 0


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

    chunks_by_source: dict[str, list[dict]] = {}
    for c in pack.chunks:
        chunks_by_source.setdefault(c.source_id, []).append(
            {
                "chunk_id": c.chunk_id,
                "text": c.text,
                "section_path": getattr(c, "section_path", None),
                "heading": getattr(c, "heading", None),
            }
        )

    # Identify law-eligible, plan-relevant sources
    for s in pack.sources:
        doc_type = None
        instrument = None
        title = getattr(s, "title", "")
        canonical_url = getattr(s, "canonical_url", "")

        if source_meta and s.source_id in source_meta:
            meta = dict(source_meta[s.source_id])
            doc_type = meta.get("doc_type")
            instrument = meta.get("instrument")
        else:
            meta = {}
            doc_type = getattr(s, "doc_type", None) or getattr(s, "tier", None)
            instrument = getattr(s, "instrument", None)
        meta.setdefault("title", title)
        meta.setdefault("canonical_url", canonical_url)
        meta.setdefault("instrument", instrument)

        if doc_type in LAW_DOC_TYPES and _is_relevant_law_source(
            meta,
            chunks_by_source.get(s.source_id, []),
            plan,
        ):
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
            SELECT c.chunk_id, c.source_id, c.text, c.location, c.section_path, c.heading,
                   s.title, s.canonical_url, s.doc_type, s.instrument, s.authority_tier,
                   s.source_perspective, s.country, s.policy_expression_type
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
        results = [
            r
            for r in results
            if _is_relevant_law_source(
                r,
                [r],
                plan,
            )
        ]
        results.sort(
            key=lambda r: (
                -_instrument_match_count(
                    " ".join(
                        [
                            str(r.get("title") or ""),
                            str(r.get("instrument") or ""),
                            str(r.get("text") or ""),
                            str(r.get("section_path") or ""),
                            str(r.get("heading") or ""),
                        ]
                    ),
                    plan.instruments,
                ),
                -_reference_match_count(
                    " ".join(
                        [
                            str(r.get("title") or ""),
                            str(r.get("text") or ""),
                            str(r.get("section_path") or ""),
                            str(r.get("heading") or ""),
                        ]
                    ),
                    plan.article_hints,
                ),
                -(r.get("authority_tier") == 1),
                r.get("authority_tier") or 3,
                str(r.get("title") or ""),
            )
        )
        results = results[:max_chunks]
    if results:
        logger.info(
            "  ├ Law retrieval: %d chunks from %d sources (query: %s)",
            len(results),
            len({r["source_id"] for r in results}),
            fts_query[:80],
        )

    return results


def augment_pack_with_law_retrieval(
    pack,
    plan: LegalAnchorPlan,
    source_meta: dict[str, dict],
    db_path: str,
    max_chunks: int = 20,
) -> dict:
    """Augment the evidence pack with dedicated law retrieval results."""
    rows = retrieve_law_chunks(db_path, plan, max_chunks=max_chunks)
    if not rows:
        return {"added_sources": 0, "added_chunks": 0}

    existing_source_ids = {s.source_id for s in pack.sources}
    existing_chunk_ids = {c.chunk_id for c in pack.chunks}
    added_sources = 0
    added_chunks = 0

    for row in rows:
        sid = str(row.get("source_id") or "")
        cid = str(row.get("chunk_id") or "")
        if not sid or not cid:
            continue

        source_meta.setdefault(
            sid,
            {
                "source_id": sid,
                "title": row.get("title") or "",
                "canonical_url": row.get("canonical_url") or "",
                "tier": "curated",
                "authority_tier": row.get("authority_tier"),
                "instrument": row.get("instrument"),
                "source_perspective": row.get("source_perspective")
                or "official_primary",
                "country": row.get("country"),
                "doc_type": row.get("doc_type"),
                "policy_expression_type": row.get("policy_expression_type"),
            },
        )

        if sid not in existing_source_ids:
            pack.sources.append(
                Source(
                    source_id=sid,
                    title=row.get("title") or "",
                    canonical_url=row.get("canonical_url") or "",
                    tier="curated",
                    source_perspective=row.get("source_perspective")
                    or "official_primary",
                    source_country=row.get("country"),
                    policy_expression_type=row.get("policy_expression_type"),
                    authority_sub_tier=derive_authority_sub_tier(
                        row.get("authority_tier"),
                        row.get("policy_expression_type"),
                    ),
                )
            )
            existing_source_ids.add(sid)
            added_sources += 1

        if cid in existing_chunk_ids:
            continue

        location = row.get("location")
        if isinstance(location, str):
            try:
                location = json.loads(location) if location else {"type": "html"}
            except (TypeError, ValueError, json.JSONDecodeError):
                location = {"type": "html"}
        elif not isinstance(location, dict):
            location = {"type": "html"}

        pack.chunks.append(
            Chunk(
                source_id=sid,
                chunk_id=cid,
                text=str(row.get("text") or ""),
                location=location,
                section_path=row.get("section_path"),
                heading=row.get("heading"),
            )
        )
        existing_chunk_ids.add(cid)
        added_chunks += 1

    if added_sources or added_chunks:
        pack.diagnostics["law_retrieval_added_sources"] = added_sources
        pack.diagnostics["law_retrieval_added_chunks"] = added_chunks

    return {"added_sources": added_sources, "added_chunks": added_chunks}


def validate_law_citations(
    report: dict,
    law_pack: LawPack,
    source_doc_types: dict[str, str] | None = None,
) -> dict:
    """Validate that [LAW] findings cite law_pack sources or legal instruments.

    Returns diagnostics dict with validation results.
    Does NOT modify the report — that's done by _downgrade_law_finding
    in report_gates.py.
    """
    _source_doc_types = source_doc_types or {}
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

        # Check if any cited source is in law_pack OR is a legal instrument by doc_type
        in_pack = any(sid in law_pack.source_ids for sid in cited_ids)
        # Secondary check: accept sources classified as legal instruments
        # even if the law pack didn't detect them by instrument name.
        # This handles treaty-specific analyses (e.g., Barents delimitation)
        # that ARE legal authority but aren't named "UNCLOS" etc.
        _LEGAL_DOC_TYPES = {"treaty_text", "legal_instrument", "statute_regulation"}
        is_legal_instrument = any(
            _source_doc_types.get(sid, "") in _LEGAL_DOC_TYPES for sid in cited_ids
        )
        if in_pack or is_legal_instrument:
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
