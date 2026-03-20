"""Query understanding, classification, rewriting, pre-gate, and metadata filter logic.

This module contains:
- Legal/policy domain anchors and keyword rewriting
- Comparison entity extraction and topic parsing
- Query type classification (rule-based fallback)
- LLM-powered query understanding (HyDE + decomposition)
- HyDE drift detection and fallback templates
- Evidence pre-gate (3-signal)
- Gate quality assessment and type-aware acceptance bands
- Country/instrument/doc_type/authority filter resolution
- Conditional expansion heuristics
- Legal anchor detection and corrective query building
- Query-type routing profiles and dual-profile routing
- Freshness-aware scoring constants
- Corrective reformulation
- Row-to-chunk-data conversion and SQL column constants
"""

import json
import logging
import re
import threading
import time as _time_module

from app.retrievers.embedding import _get_sync_openai_client
from app.query_expansion import COUNTRY_ALIASES as _COUNTRY_ALIASES

log = logging.getLogger(__name__)


# ── Legal/policy domain anchors for query rewriting ──
_LEGAL_ANCHORS: list[tuple[re.Pattern, list[str]]] = [
    (
        re.compile(
            r"\b(sea|ocean|maritime|ship|passage|navigation|shipping|vessel)\b", re.I
        ),
        [
            "UNCLOS",
            "innocent passage",
            "EEZ",
            "territorial sea",
            "freedom of navigation",
        ],
    ),
    (
        re.compile(
            r"\b(zone|economic|continental|shelf|baseline|jurisdiction|boundary)\b",
            re.I,
        ),
        ["EEZ", "continental shelf", "UNCLOS", "maritime boundary", "baselines"],
    ),
    (
        re.compile(
            r"\b(route|nsr|northeast|northwest|passage|icebreaker|shipping lane)\b",
            re.I,
        ),
        ["Northern Sea Route", "NSR", "Arctic shipping", "UNCLOS Article 234"],
    ),
    (
        re.compile(
            r"\b(military|defense|nato|exercise|operation|fonop|navy|force)\b", re.I
        ),
        ["FONOP", "freedom of navigation", "collective defense", "rules of engagement"],
    ),
    (
        re.compile(
            r"\b(sanction|export|import|trade|economy|lng|oil|gas|energy|resource)\b",
            re.I,
        ),
        ["OFAC sanctions", "export control", "Arctic LNG", "energy security"],
    ),
    (
        re.compile(
            r"\b(indigenous|sami|inuit|people|rights|land|territory|native)\b", re.I
        ),
        ["indigenous rights", "ILO Convention 169", "UNDRIP", "self-determination"],
    ),
    (
        re.compile(
            r"\b(environment|climate|emission|pollution|protect|conservation|ecosystem)\b",
            re.I,
        ),
        ["MARPOL", "Arctic Council", "environmental protection", "Paris Agreement"],
    ),
]

_KW_STOP: set[str] = {
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "have",
    "has",
    "had",
    "do",
    "does",
    "did",
    "will",
    "would",
    "could",
    "should",
    "may",
    "might",
    "shall",
    "can",
    "in",
    "on",
    "at",
    "to",
    "for",
    "of",
    "and",
    "or",
    "but",
    "not",
    "with",
    "by",
    "from",
    "into",
    "about",
    "if",
    "as",
    "so",
    "than",
    "that",
    "this",
    "it",
    "its",
    "which",
    "who",
    "what",
    "how",
    "when",
    "where",
    "why",
    "us",
    "we",
    "they",
    "their",
    "our",
    "my",
    "there",
    "just",
    "also",
    "such",
    "any",
    "all",
    "both",
    "each",
    "some",
    "very",
    "too",
    "now",
    "up",
}


# ── Canonical country names for entity extraction ──
_CANONICAL_COUNTRIES: dict[str, str] = {
    "us": "United States",
    "u.s.": "United States",
    "united states": "United States",
    "america": "United States",
    "american": "United States",
    "russia": "Russia",
    "russian": "Russia",
    "russian federation": "Russia",
    "moscow": "Russia",
    "norway": "Norway",
    "norwegian": "Norway",
    "canada": "Canada",
    "canadian": "Canada",
    "denmark": "Denmark",
    "danish": "Denmark",
    "greenland": "Greenland",
    "greenlandic": "Greenland",
    "china": "China",
    "chinese": "China",
    "prc": "China",
    "beijing": "China",
    "sweden": "Sweden",
    "swedish": "Sweden",
    "finland": "Finland",
    "finnish": "Finland",
    "iceland": "Iceland",
    "icelandic": "Iceland",
    "uk": "United Kingdom",
    "united kingdom": "United Kingdom",
    "britain": "United Kingdom",
    "british": "United Kingdom",
    "japan": "Japan",
    "south korea": "South Korea",
    "india": "India",
    "germany": "Germany",
    "france": "France",
    "italy": "Italy",
    "poland": "Poland",
    "singapore": "Singapore",
}

# Comparison keyword pattern for stripping from topic extraction
_COMPARISON_WORDS = re.compile(
    r"\b(compare|comparing|comparison|differ|differences?|contrast|versus|vs\.?|"
    r"between|similarities|distinction|distinctions)\b",
    re.I,
)


def _extract_comparison_entities(query: str) -> list[str]:
    """Extract country/entity names from a comparison query.

    Returns de-duplicated list of canonical country names found in the query,
    matched longest-first to avoid partial matches (e.g., "United States" before "us").
    """
    lower = query.lower()
    found: list[str] = []
    seen_canonical: set[str] = set()
    # Sort by length descending so "united states" matches before "us"
    for alias in sorted(_CANONICAL_COUNTRIES, key=len, reverse=True):
        if re.search(r"\b" + re.escape(alias) + r"\b", lower):
            canonical = _CANONICAL_COUNTRIES[alias]
            if canonical not in seen_canonical:
                found.append(canonical)
                seen_canonical.add(canonical)
    return found


def _extract_comparison_topic(query: str, entities: list[str]) -> str:
    """Extract the topic portion of a comparison query by stripping entity names and comparison words."""
    result = query
    for entity in entities:
        # Remove all alias forms of this entity
        for alias, canon in _CANONICAL_COUNTRIES.items():
            if canon == entity:
                result = re.sub(
                    r"\b" + re.escape(alias) + r"\b", "", result, flags=re.I
                )
    # Remove comparison words
    result = _COMPARISON_WORDS.sub("", result)
    # Clean up whitespace and punctuation
    result = re.sub(r"[,;:\?\.]", " ", result)
    result = re.sub(r"\s{2,}", " ", result).strip()
    # If nothing left, use generic Arctic topic
    return result if len(result) > 5 else "Arctic policy strategy"


def _keyword_rewrite(query: str) -> str:
    """Strip stop words, keep entities and domain nouns for precise BM25."""
    tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9\-\']{1,}\b", query)
    keywords = [t for t in tokens if t.lower() not in _KW_STOP and len(t) > 2]
    return " ".join(keywords) if keywords else query


def _legal_anchor_rewrite(query: str) -> str:
    """Inject relevant legal/policy domain terms based on query content."""
    extras: list[str] = []
    for pat, terms in _LEGAL_ANCHORS:
        if pat.search(query):
            extras.extend(terms[:2])
    if not extras:
        return query
    unique = list(dict.fromkeys(extras))[:6]
    return query + " " + " ".join(unique)


def _rewrite_queries_fallback(query: str, query_type: str | None = None) -> list[str]:
    """
    Generate deterministic query variants for multi-query RRF.
    No LLM calls — all rewrites are rule-based.

    Base variants:
      1. Original (broad semantic + BM25 coverage)
      2. Keyword-only (entity extraction -> precise BM25)
      3. Legal-anchor (inject domain terms -> policy clause recall)

    Comparison enhancement:
      If comparison pattern detected, appends per-entity sub-queries
      to ensure all compared entities get dedicated retrieval passes.
    """
    q1 = query
    q2 = _keyword_rewrite(query)
    q3 = _legal_anchor_rewrite(query)
    seen = {q1}
    queries = [q1]
    if q2 and q2 not in seen and q2 != query:
        seen.add(q2)
        queries.append(q2)
    if q3 and q3 not in seen:
        queries.append(q3)
        seen.add(q3)

    # ── Comparison enhancement: per-entity sub-queries ──
    if _COMPARISON_PATTERN.search(query):
        entities = _extract_comparison_entities(query)
        if len(entities) >= 2:
            topic = _extract_comparison_topic(query, entities)
            for entity in entities:
                entity_q = f"{entity} Arctic {topic}"
                if entity_q not in seen:
                    seen.add(entity_q)
                    queries.append(entity_q)

    return queries


# ── Deterministic HyDE fallback (used when LLM returns empty/short HyDE) ──

_HYDE_TEMPLATES: dict[str, str] = {
    "legal_provision": (
        "Under {instrument_phrase}, the legal framework governing {jurisdiction_phrase} "
        "establishes specific provisions regarding {topic}. {actor_phrase} "
        "The relevant articles set out obligations for state parties concerning "
        "{topic} in Arctic waters, including requirements for notification, "
        "authorization, and compliance with international maritime law standards."
    ),
    "comparison": (
        "A comparative analysis of {actor_list} approaches to {topic} in the Arctic "
        "reveals significant differences in policy orientation and legal interpretation. "
        "{actor_phrase} Each state's Arctic strategy reflects distinct priorities "
        "regarding sovereignty, resource development, environmental protection, "
        "and security considerations in the {jurisdiction_phrase} context."
    ),
    "factual": (
        "According to official records and authoritative reports, {topic} "
        "in the Arctic region involves {actor_phrase_lower} "
        "Key data points include operational capacity, geographic scope, "
        "and strategic positioning within {jurisdiction_phrase}. "
        "{instrument_phrase_sentence}"
    ),
    "analytical": (
        "Analysis of {topic} in the Arctic context reveals complex interactions "
        "between geopolitical, legal, and environmental factors. {actor_phrase} "
        "Strategic implications extend across {jurisdiction_phrase}, with "
        "considerations including sovereignty claims, resource competition, "
        "military posture, and multilateral governance frameworks. "
        "{instrument_phrase_sentence}"
    ),
}


def _build_fallback_hyde(
    query: str,
    query_type: str | None = None,
    constraints: dict | None = None,
) -> tuple[str, str]:
    """Build a deterministic HyDE document from query anchors when LLM fails.

    Returns (hyde_doc, fallback_reason).
    The fallback uses extracted entities, instruments, and legal anchors
    to produce a domain-grounded paragraph that can't return empty.
    """
    # Extract entities + instruments from query (rule-based)
    actors = list(constraints.get("actors", [])) if constraints else []
    if not actors:
        actors = _extract_comparison_entities(query)
    instrument = (constraints.get("instrument") if constraints else None) or ""

    # Detect instruments from legal anchors if not in constraints
    if not instrument:
        for pat, terms in _LEGAL_ANCHORS:
            if pat.search(query):
                instrument = terms[0]  # first anchor term (e.g. "UNCLOS")
                break

    # Determine query type if not provided
    if not query_type or query_type not in _HYDE_TEMPLATES:
        query_type = _classify_query_type_fallback(query)
        if query_type not in _HYDE_TEMPLATES:
            query_type = "analytical"

    # Extract topic from query (strip stop words for concise topic phrase)
    topic = _keyword_rewrite(query)
    if len(topic) < 10:
        topic = query[:120]

    # Build template substitution values
    jurisdiction_phrase = "the Arctic region"
    if constraints and constraints.get("jurisdiction"):
        jurisdiction_phrase = constraints["jurisdiction"]

    instrument_phrase = "international Arctic governance frameworks"
    instrument_phrase_sentence = ""
    if instrument:
        instrument_phrase = instrument
        instrument_phrase_sentence = (
            f"The provisions of {instrument} are particularly relevant "
            f"to this assessment."
        )

    actor_list = " and ".join(actors) if actors else "Arctic states"
    if actors:
        actor_phrase = (
            f"{actor_list} {'have' if len(actors) > 1 else 'has'} "
            f"articulated distinct positions on this matter. "
        )
        actor_phrase_lower = f"{actor_list.lower()} activities and policies. "
    else:
        actor_phrase = (
            "Arctic states have articulated distinct positions on this matter. "
        )
        actor_phrase_lower = "Arctic state activities and policies. "

    template = _HYDE_TEMPLATES[query_type]
    hyde_doc = template.format(
        topic=topic,
        actor_list=actor_list,
        actor_phrase=actor_phrase,
        actor_phrase_lower=actor_phrase_lower,
        instrument_phrase=instrument_phrase,
        instrument_phrase_sentence=instrument_phrase_sentence,
        jurisdiction_phrase=jurisdiction_phrase,
    )

    # Safety: ensure minimum length by appending query keywords
    if len(hyde_doc) < 80:
        hyde_doc += f" {query}"

    reason = (
        f"llm_hyde_empty|type={query_type}|actors={len(actors)}"
        f"|instrument={'yes' if instrument else 'no'}"
    )
    return hyde_doc.strip(), reason


# ── LLM-powered query understanding (HyDE + decomposition in one call) ──
_QUERY_UNDERSTANDING_PROMPT = """Given this Arctic policy question, provide:
1. A hypothetical policy document paragraph (150-200 words) that would appear in an official government policy document, treaty, or report answering this question. Use formal policy language, cite specific legal frameworks where relevant. Do NOT say "I" or address the reader.
   ANCHORING RULE: The hypothetical document MUST include ALL entity names (countries, organizations) and legal instruments explicitly mentioned in the question. It MUST NOT introduce new countries, organizations, or treaties that are not referenced or directly implied by the question.
2. 3-5 focused search sub-queries targeting different aspects (legal framework, country policy, specific treaty, enforcement mechanism, historical precedent, etc.). Each sub-query should be under 100 words. IMPORTANT: For comparison queries, ensure at least one sub-query targets EACH compared entity/country separately (e.g., "Russia Arctic strategy", "Canada Arctic policy").
3. Classify the query type:
   - "legal_provision": Asks about specific legal text, treaty articles, or statutory provisions. Also use this type for scenario descriptions that raise questions about legal rights, obligations, sovereignty, jurisdiction, passage rights, or treaty compliance under international law
   - "comparison": Compares policies, positions, or capabilities across countries
   - "factual": Asks for specific facts, numbers, dates, or status
   - "analytical": Asks for analysis, implications, risks, or geopolitical assessment
4. Your confidence in the type classification: "high" if clearly one type, "medium" if partially fits two, "low" if ambiguous.
5. Extract structured constraints:
   - instrument: specific legal instrument/treaty mentioned (e.g., "UNCLOS"), or null
   - actors: list of countries/organizations explicitly mentioned (e.g., ["Russia", "Norway"]), empty if none
   - timeframe: temporal scope if mentioned (e.g., "post-2022", "1996-present"), or null
   - jurisdiction: specific jurisdictional context (e.g., "Northern Sea Route", "continental shelf"), or null

Question: {query}

Return JSON matching the schema exactly."""

_QUERY_UNDERSTANDING_SCHEMA = {
    "type": "object",
    "properties": {
        "hypothetical_document": {"type": "string"},
        "sub_queries": {
            "type": "array",
            "items": {"type": "string"},
        },
        "query_type": {
            "type": "string",
            "enum": ["legal_provision", "comparison", "factual", "analytical"],
        },
        "type_confidence": {
            "type": "string",
            "enum": ["high", "medium", "low"],
        },
        "constraints": {
            "type": "object",
            "properties": {
                "instrument": {"type": ["string", "null"]},
                "actors": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "timeframe": {"type": ["string", "null"]},
                "jurisdiction": {"type": ["string", "null"]},
            },
            "required": ["instrument", "actors", "timeframe", "jurisdiction"],
            "additionalProperties": False,
        },
    },
    "required": [
        "hypothetical_document",
        "sub_queries",
        "query_type",
        "type_confidence",
        "constraints",
    ],
    "additionalProperties": False,
}

_VALID_QUERY_TYPES = {"legal_provision", "comparison", "factual", "analytical"}

# Cache for query understanding results (avoids redundant LLM calls)
_query_understanding_cache: dict[str, tuple[float, dict | None]] = {}
_query_understanding_cache_lock = threading.Lock()
_QU_CACHE_TTL = 3600.0  # 1 hour
_QU_CACHE_MAX = 128
_QU_TIMEOUT = 12.0  # seconds — timeout for LLM query understanding (expanded schema needs more time)


def _query_understanding(query: str) -> dict | None:
    """Use gpt-5-nano to generate a HyDE document + decomposed sub-queries in one call.

    Returns dict with keys: hypothetical_document (str), sub_queries (list[str])
    Returns None on failure (caller falls back to rule-based rewriting).
    """
    normalized = query.strip().lower()[:500]
    now = _time_module.time()

    # Check cache
    with _query_understanding_cache_lock:
        if normalized in _query_understanding_cache:
            ts, result = _query_understanding_cache[normalized]
            if now - ts < _QU_CACHE_TTL:
                log.debug("Query understanding cache hit: %s...", query[:40])
                return result
            else:
                del _query_understanding_cache[normalized]

    try:
        from app.config import VERIFY_MODEL

        client = _get_sync_openai_client()
        prompt = _QUERY_UNDERSTANDING_PROMPT.format(query=query[:500])

        resp = client.responses.create(
            model=VERIFY_MODEL,
            input=[
                {"role": "user", "content": prompt},
            ],
            reasoning={"effort": "minimal"},
            max_output_tokens=1200,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "query_understanding",
                    "strict": True,
                    "schema": _QUERY_UNDERSTANDING_SCHEMA,
                }
            },
            timeout=_QU_TIMEOUT,
        )

        raw = getattr(resp, "output_text", None)
        if not raw:
            output = getattr(resp, "output", None) or []
            if output:
                content = getattr(output[0], "content", None) or []
                if content:
                    raw = getattr(content[0], "text", None)

        if not raw:
            log.warning("Query understanding returned no text")
            result = None
        else:
            parsed = json.loads(raw)
            hyde_doc = parsed.get("hypothetical_document", "")
            parsed.get("sub_queries", [])

            # ── Extract structured fields first (needed for fallback) ──
            query_type = parsed.get("query_type", "analytical")
            if query_type not in _VALID_QUERY_TYPES:
                query_type = "analytical"

            type_confidence = parsed.get("type_confidence", "medium")
            if type_confidence not in ("high", "medium", "low"):
                type_confidence = "medium"

            raw_constraints = parsed.get("constraints", {})
            constraints = {
                "instrument": raw_constraints.get("instrument") or None,
                "actors": [
                    a.strip()
                    for a in (raw_constraints.get("actors") or [])
                    if a and a.strip()
                ],
                "timeframe": raw_constraints.get("timeframe") or None,
                "jurisdiction": raw_constraints.get("jurisdiction") or None,
            }

            # ── HyDE: always use deterministic fallback for embedding ──
            # LLM HyDE produces richer text but drifts from corpus terminology,
            # hurting nDCG even with quality gating (tested: token-overlap gate
            # at 0.35 threshold still yielded -6pp nDCG).  Deterministic HyDE
            # is tightly aligned with the corpus while LLM still provides
            # superior query_type + constraints for routing.
            hyde_fallback_used = True
            llm_hyde_len = len(hyde_doc) if hyde_doc else 0
            hyde_doc, hyde_fallback_reason = _build_fallback_hyde(
                query, query_type, constraints
            )
            if llm_hyde_len == 0:
                hyde_fallback_reason = (hyde_fallback_reason or "") + "|llm_empty"

            # ── Sub-queries: always use rule-based for retrieval stability ──
            # LLM sub-queries are diverse but introduce vocabulary mismatch
            # with the corpus.  Rule-based rewrites are tightly corpus-aligned
            # and produce higher nDCG.  LLM query_type + constraints still
            # improve routing.
            sub_queries_fallback_used = True
            valid_sub_queries = _rewrite_queries_fallback(query, query_type)

            result = {
                "hypothetical_document": hyde_doc,
                "sub_queries": valid_sub_queries,
                "query_type": query_type,
                "type_confidence": type_confidence,
                "constraints": constraints,
                "hyde_fallback_used": hyde_fallback_used,
                "hyde_fallback_reason": (
                    (hyde_fallback_reason or "")
                    + ("|sub_queries=rule_based" if sub_queries_fallback_used else "")
                ).lstrip("|")
                or None,
                "hyde_llm_len": llm_hyde_len,
                "sub_queries_fallback_used": sub_queries_fallback_used,
            }
            log.info(
                "Query understanding: HyDE=%d chars%s, %d sub-queries%s, "
                "type=%s (confidence=%s), actors=%s, instrument=%s",
                len(hyde_doc),
                " [FALLBACK]" if hyde_fallback_used else "",
                len(valid_sub_queries),
                " [RULE-BASED]" if sub_queries_fallback_used else "",
                query_type,
                type_confidence,
                constraints.get("actors", []),
                constraints.get("instrument"),
            )

    except Exception as e:
        log.info(
            "Query understanding failed (%s: %s) — falling back to rule-based",
            type(e).__name__,
            e,
        )
        result = None

    # Cache result (even None to avoid repeated failures)
    with _query_understanding_cache_lock:
        if len(_query_understanding_cache) >= _QU_CACHE_MAX:
            oldest_key = min(
                _query_understanding_cache,
                key=lambda k: _query_understanding_cache[k][0],
            )
            del _query_understanding_cache[oldest_key]
        _query_understanding_cache[normalized] = (now, result)

    return result


def _evidence_pre_gate(
    rrf_scores: dict[str, float],
    primary_bm25_ids: list[str],
    primary_vec_ids: list[str],
    sorted_merged: list[dict],
    top_rrf_threshold: float = 0.030,
    min_sources: int = 2,
    jaccard_threshold: float = 0.18,
    chunk_data: dict[str, dict] | None = None,
    source_metadata: dict[str, dict] | None = None,
) -> dict:
    """
    3-signal pre-gate: detect weak/narrow evidence before LLM evaluation.

    Signals:
      1. Score    — top RRF score below threshold (weak retrieval overall)
      2. Diversity — top-5 results from fewer than min_sources (narrow evidence)
      3. Agreement — Blended Jaccard (0.5*chunk + 0.5*source) below threshold
      4. Authority diversity — top-5 lacks government/igo/military publisher types

    Short-circuits to insufficient when: signal_1 AND (signal_2 OR signal_3)
    This avoids false positives when one strong single source dominates (e.g. a treaty article).
    """
    if not rrf_scores:
        return {"insufficient": True, "signals": {}, "reason": "no_results"}

    top_score = max(rrf_scores.values())
    score_weak = top_score < top_rrf_threshold

    top5_sources = (
        {r["source_id"] for r in sorted_merged[:5]} if sorted_merged else set()
    )
    diversity_weak = len(top5_sources) < min_sources

    bm25_set = set(primary_bm25_ids[:10])
    vec_set = set(primary_vec_ids[:10])

    # ── Blended agreement: chunk-level + source-level Jaccard (MVP #4) ──
    # Source-level agreement catches cases where both lanes hit the SAME source
    # but different child chunks (sibling expansion, dedup, parent-child splits).
    chunk_data = chunk_data or {}

    def _jaccard(a: set, b: set) -> float:
        u = len(a | b)
        return len(a & b) / u if u else 0.0

    j_chunk = _jaccard(bm25_set, vec_set)

    # Resolve chunk_ids -> source_ids for source-level agreement
    def _to_source_ids(chunk_ids: list[str], n: int = 10) -> set[str]:
        sids: set[str] = set()
        for cid in chunk_ids[:n]:
            cd = chunk_data.get(cid)
            if cd:
                sids.add(cd["source_id"])
        return sids

    bm25_src_set = _to_source_ids(primary_bm25_ids)
    vec_src_set = _to_source_ids(primary_vec_ids)
    j_source = _jaccard(bm25_src_set, vec_src_set)

    # Blended: equal weight chunk + source (source rescues sibling-expansion disagreement)
    _chunk_available = bool(vec_set)
    _source_available = bool(chunk_data) and (bool(bm25_src_set) or bool(vec_src_set))
    jaccard = 0.5 * j_chunk + 0.5 * j_source if _chunk_available else 0.0

    # When vector search returned nothing (no embeddings, no API key, etc.),
    # agreement is undefined — don't penalize.  This makes BM25-only mode viable.
    agreement_weak = jaccard < jaccard_threshold if _chunk_available else False

    # ── Signal 4: Authority diversity — top-5 publisher types ──
    _AUTHORITATIVE_PUBLISHER_TYPES = {
        "government_ministry",
        "igo",
        "military",
        "legislature",
        "judiciary",
    }
    top5_publisher_types: list[str] = []
    authority_diversity_weak = False
    if source_metadata and sorted_merged:
        for entry in sorted_merged[:5]:
            sid = entry.get("source_id", "")
            meta = source_metadata.get(sid, {})
            pt = meta.get("publisher_type", "unknown")
            top5_publisher_types.append(pt)
        has_authoritative = bool(
            set(top5_publisher_types) & _AUTHORITATIVE_PUBLISHER_TYPES
        )
        authority_diversity_weak = not has_authoritative

    insufficient = score_weak and (
        diversity_weak or agreement_weak or authority_diversity_weak
    )
    # Only report reasons when gate actually fires — prevents eval misreporting
    # gate failures when individual signals are weak but insufficient=False.
    if insufficient:
        reasons = (
            (["low_score"] if score_weak else [])
            + (["low_diversity"] if diversity_weak else [])
            + (["low_agreement"] if agreement_weak else [])
        )
    else:
        reasons = []

    # ── Gate calibration metrics: score distribution stats ──
    all_scores = sorted(rrf_scores.values(), reverse=True)
    n = len(all_scores)
    p25 = all_scores[n // 4] if n >= 4 else (all_scores[-1] if all_scores else 0)
    p50 = all_scores[n // 2] if n >= 2 else (all_scores[0] if all_scores else 0)
    p75 = all_scores[n * 3 // 4] if n >= 4 else (all_scores[0] if all_scores else 0)
    score_distribution = {
        "count": n,
        "max": round(all_scores[0], 4) if all_scores else 0,
        "p75": round(p75, 4),
        "p50_median": round(p50, 4),
        "p25": round(p25, 4),
        "min": round(all_scores[-1], 4) if all_scores else 0,
        "mean": round(sum(all_scores) / n, 4) if n else 0,
    }

    # ── Failure mode cataloging ──
    if insufficient:
        if score_weak and diversity_weak and agreement_weak:
            failure_mode = "NO_RELEVANT_CONTENT"
            remediation = (
                "Topic may not exist in corpus. Try web search or broader query terms."
            )
        elif score_weak and agreement_weak:
            failure_mode = "AMBIGUOUS_QUERY"
            remediation = "BM25 and vector retrievers disagree. Query may be too vague — try more specific legal terms."
        elif score_weak and diversity_weak:
            failure_mode = "NARROW_CORPUS"
            remediation = "Only one source matches weakly. Corpus may lack coverage for this topic."
        elif score_weak:
            failure_mode = "WEAK_MATCH"
            remediation = "Scores are below threshold. Try alternative search terms or check corpus coverage."
        else:
            failure_mode = "MIXED_SIGNALS"
            remediation = (
                "Multiple weak signals detected. Consider query reformulation."
            )
    else:
        failure_mode = None
        remediation = None

    return {
        "insufficient": insufficient,
        "reason": "+".join(reasons) if reasons else "ok",
        "failure_mode": failure_mode,
        "remediation": remediation,
        "signals": {
            "top_rrf_score": round(top_score, 4),
            "score_weak": score_weak,
            "top5_sources": len(top5_sources),
            "diversity_weak": diversity_weak,
            "bm25_vec_jaccard": round(jaccard, 3),
            "agreement_chunk": round(j_chunk, 3),
            "agreement_source": round(j_source, 3),
            "agreement_blended": round(jaccard, 3),
            "agreement_chunk_available": _chunk_available,
            "agreement_source_available": _source_available,
            "agreement_available": _chunk_available,  # legacy compat
            "agreement_weak": agreement_weak,
            "agreement_chunk_set_sizes": {"bm25": len(bm25_set), "vec": len(vec_set)},
            "agreement_source_set_sizes": {
                "bm25": len(bm25_src_set),
                "vec": len(vec_src_set),
            },
            "authority_diversity_weak": authority_diversity_weak,
            "top5_publisher_types": top5_publisher_types,
        },
        "score_distribution": score_distribution,
    }


# ── Type-aware acceptance bands (derived from observed distributions) ──
# These define what "healthy" retrieval looks like per query type.
# Used for diagnostics: is this retrieval within the expected range?
_TYPE_ACCEPTANCE_BANDS: dict[str, dict] = {
    "legal_provision": {
        "min_top_score": 0.03,  # Higher — anchors should be strong matches
        "min_jaccard": 0.20,  # BM25 and vector should agree on legal text
        "min_diversity": 2,  # At least 2 sources (treaty + commentary)
        "expected_median": 0.025,  # Median score typically around here
    },
    "comparison": {
        "min_top_score": 0.02,  # Lower — comparison is inherently scattered
        "min_jaccard": 0.10,  # Looser — different countries hit different chunks
        "min_diversity": 3,  # More sources needed for balanced coverage
        "expected_median": 0.020,
    },
    "factual": {
        "min_top_score": 0.04,  # Highest — factual needs confident top hits
        "min_jaccard": 0.15,
        "min_diversity": 2,
        "expected_median": 0.030,
    },
    "analytical": {
        "min_top_score": 0.03,  # Standard
        "min_jaccard": 0.12,
        "min_diversity": 2,
        "expected_median": 0.025,
    },
}


def _gate_quality_assessment(gate: dict, query_type: str | None) -> dict:
    """Compare gate signals against type-aware acceptance bands.

    Returns a quality assessment: within_band (bool), deviations list.
    """
    bands = _TYPE_ACCEPTANCE_BANDS.get(
        query_type or "analytical", _TYPE_ACCEPTANCE_BANDS["analytical"]
    )
    signals = gate.get("signals", {})
    dist = gate.get("score_distribution", {})

    deviations: list[str] = []
    top_score = signals.get("top_rrf_score", 0)
    jaccard = signals.get("bm25_vec_jaccard", 0)
    diversity = signals.get("top5_sources", 0)
    median = dist.get("p50_median", 0)

    if top_score < bands["min_top_score"]:
        deviations.append(
            f"top_score={top_score:.4f} < expected {bands['min_top_score']}"
        )
    if jaccard < bands["min_jaccard"]:
        deviations.append(f"jaccard={jaccard:.3f} < expected {bands['min_jaccard']}")
    if diversity < bands["min_diversity"]:
        deviations.append(f"diversity={diversity} < expected {bands['min_diversity']}")
    if median < bands["expected_median"] * 0.5:
        deviations.append(
            f"median={median:.4f} < expected_min {bands['expected_median'] * 0.5:.4f}"
        )

    return {
        "within_band": len(deviations) == 0,
        "query_type": query_type or "analytical",
        "deviations": deviations,
        "bands_used": bands,
    }


def _resolve_country_source_ids(con, country_filter: list[str]) -> set[str]:
    """Return source_ids whose sources.country column matches any of the requested countries.

    Builds a broad alias set (lower-cased) so 'US' matches 'united states', etc.
    Returns empty set if the sources table has no country data.
    """
    if not country_filter:
        return set()
    variants: set[str] = set()
    for c in country_filter:
        variants.add(c.lower())
        for alias, aliases in _COUNTRY_ALIASES.items():
            if alias == c.lower():
                variants.update(v.lower() for v in aliases)
    if not variants:
        return set()
    try:
        ph = ",".join("?" for _ in variants)
        rows = con.execute(
            f"SELECT source_id FROM sources WHERE LOWER(country) IN ({ph})",
            list(variants),
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception as exc:
        log.warning(
            "_resolve_country_source_ids failed (country_filter=%s): %s",
            country_filter,
            exc,
        )
        return set()


def _apply_country_filter(
    merged: dict[str, dict],
    country_source_ids: set[str],
    pass1_min_k: int = 5,
    fallback_penalty: float = 0.35,
) -> tuple[dict[str, dict], str]:
    """Hard country filter with automatic Pass-2 fallback.

    Pass 1 (strict): keep only chunks from country-tagged sources.
    Pass 2 (fallback): if Pass 1 has < pass1_min_k chunks, keep everything
    but apply a score penalty to non-country chunks so they rank lower.

    Returns (filtered_merged, pass_label) where pass_label is 'pass1' or 'pass2'.
    """
    if not country_source_ids:
        return merged, "no_filter"

    pass1 = {
        cid: e for cid, e in merged.items() if e["source_id"] in country_source_ids
    }
    if len(pass1) >= pass1_min_k:
        return pass1, "pass1"

    # Pass 2: penalise non-country chunks
    result: dict[str, dict] = {}
    for cid, e in merged.items():
        entry = {**e}
        if e["source_id"] not in country_source_ids:
            entry["hybrid_score"] = max(0.0, entry["hybrid_score"] - fallback_penalty)
        result[cid] = entry
    return result, "pass2"


# ── Instrument/treaty detection for metadata-first filtering ──
_QUERY_INSTRUMENT_PATTERNS: list[tuple[re.Pattern, str]] = [
    (
        re.compile(
            r"\bunclos\b|law\s+of\s+the\s+sea|montego\s+bay|article\s+\d+.*unclos"
            r"|article\s+234\b"
            r"|\b(?:internal\s+waters?|territorial\s+sea|innocent\s+passage|transit\s+passage"
            r"|freedom\s+of\s+navigation|right\s+of\s+passage|straight\s+baselines?"
            r"|ice[\s-]covered\s+(?:waters?|areas?)"
            r"|northern\s+sea\s+route|northwest\s+passage)\b",
            re.I,
        ),
        "UNCLOS",
    ),
    (re.compile(r"\bnato\b|north\s+atlantic|collective\s+defense", re.I), "NATO"),
    (
        re.compile(r"\barctic\s+council\b|caff|eppr|pame|sdwg|amap", re.I),
        "Arctic Council",
    ),
    (re.compile(r"\bimo\b|polar\s+code|marpol|solas", re.I), "IMO"),
    (
        re.compile(
            r"\bsvalbard\b|spitsbergen|svalbard\s+(?:zone|waters?|treaty)|equal\s+enjoyment",
            re.I,
        ),
        "Svalbard Treaty",
    ),
    (
        re.compile(r"\bilo\s*(convention)?\s*169\b|indigenous.*convention", re.I),
        "ILO 169",
    ),
    (re.compile(r"\bun\s+charter\b|united\s+nations\s+charter", re.I), "UN Charter"),
    (
        re.compile(r"\bparis\s+agreement\b|unfccc|climate\s+convention", re.I),
        "Paris Agreement",
    ),
    (re.compile(r"\bsar\s+agreement\b|search\s+and\s+rescue", re.I), "SAR Agreement"),
]

_INSTRUMENT_BOOST = 1.3  # 30% RRF score boost for chunks from matching instrument (legacy, now in profile)

# ── Conditional authority multipliers (MVP #2) ──────────────────────────
# Authority only amplifies chunks that are already minimally relevant
# (above the RRF floor).  This prevents weakly-related treaty paragraphs
# from floating above the best topical match.
_AUTHORITY_MULTIPLIER_TIER1 = 1.10  # top-tier official sources
_AUTHORITY_TIER1_OVERRIDE: dict[str, float] = {
    "legal_provision": 1.15,  # extra boost for legal/treaty queries
}
_AUTHORITY_MULTIPLIER_TIER2 = 1.05  # secondary official sources
_AUTHORITY_MULTIPLIER_TIER3 = 1.00  # no boost (baseline)
_AUTHORITY_MULTIPLIER_CURATED = 1.03  # small curated-corpus bonus
_DOC_TYPE_MULTIPLIER = 1.06  # preferred doc-type for query type
_DOC_TYPE_OVERRIDE: dict[str, float] = {
    "legal_provision": 1.25,  # strong boost: treaty text must outrank secondary analysis
}
_OFFICIAL_PRIMARY_MULTIPLIER = 1.04  # nation-authored official sources
_EXPRESSION_TYPE_MULTIPLIER = 1.05  # preferred expression type for query type
_EXPRESSION_TYPE_PREFERENCE: dict[str, list[str]] = {
    "legal_provision": ["legal_instrument"],
    "analytical": ["analysis"],
    "policy_comparison": ["policy_statement", "legal_instrument"],
}


def _resolve_expression_type_source_ids(con, preferred_types: list[str]) -> set[str]:
    """Return source IDs whose policy_expression_type matches any of the preferred types."""
    if not preferred_types:
        return set()
    placeholders = ",".join("?" for _ in preferred_types)
    rows = con.execute(
        f"SELECT source_id FROM sources WHERE policy_expression_type IN ({placeholders})",
        preferred_types,
    ).fetchall()
    return {r["source_id"] if hasattr(r, "keys") else r[0] for r in rows}


# Floor: chunks below this RRF score get NO authority/metadata boosts.
# Two-pronged: absolute minimum (never boost true junk) plus a query-type-
# relative floor (adapts to profile).  Authority gate = max of both.
_AUTHORITY_FLOOR_ABSOLUTE = 0.008  # hard minimum — below this is always junk
_AUTHORITY_FLOOR_FRACTION = 0.50  # relative floor = pre_gate_threshold * this


# ── Query-type classification (rule-based fallback) ──
_LEGAL_PROVISION_PATTERN = re.compile(
    r"\b(article\s+\d+|section\s+\d+|paragraph\s+\d+|provision|clause|"
    r"what\s+does\s+.*\s+say|text\s+of|exact\s+wording|stipulate[sd]?|prescribe[sd]?)\b",
    re.I,
)

# Broader pattern: scenario descriptions that implicitly raise legal questions
_LEGAL_SCENARIO_PATTERN = re.compile(
    r"\b("
    r"internal\s+waters?|territorial\s+(?:sea|waters?)|innocent\s+passage|"
    r"transit\s+passage|freedom\s+of\s+navigation|right\s+of\s+passage|"
    r"straight\s+baselines?|"
    r"sovereignty|jurisdiction|maritime\s+boundary|continental\s+shelf\s+claim|"
    r"exclusive\s+economic\s+zone|EEZ|law\s+of\s+the\s+sea|"
    r"under\s+UNCLOS|treaty\s+obligation|svalbard\s+treaty|polar\s+code|"
    r"without\s+(?:notif|permission|consent|authoriz)|"
    r"violation|breach\s+of|legal\s+(?:status|basis|regime|framework)|"
    r"northern\s+sea\s+route|northwest\s+passage"
    r")\b",
    re.I,
)

_COMPARISON_PATTERN = re.compile(
    r"\b(compar[ei]|differ|contrast|versus|vs\.?|between\s+\w+\s+and|"
    r"similarities|distinction|"
    r"(?:US|Russia|Norway|Canada|Denmark|China|Sweden|Finland|Iceland)"
    r"\s+(?:and|vs\.?)\s+"
    r"(?:US|Russia|Norway|Canada|Denmark|China|Sweden|Finland|Iceland))\b",
    re.I,
)

_FACTUAL_PATTERN = re.compile(
    r"\b(how\s+many|how\s+much|when\s+(?:did|was|is|were)|where\s+is|"
    r"what\s+(?:is|are|was|were)\s+the\s+(?:number|count|date|status|name|list|size|total)|"
    r"does\s+\w+\s+have|is\s+there\s+a|how\s+large)\b",
    re.I,
)


def _classify_query_type_fallback(query: str) -> str:
    """Rule-based query type classification when LLM is unavailable.

    Returns one of: 'legal_provision', 'comparison', 'factual', 'analytical'.
    Defaults to 'analytical' (broadest retrieval) when uncertain.
    """
    if _LEGAL_PROVISION_PATTERN.search(query):
        return "legal_provision"
    if _LEGAL_SCENARIO_PATTERN.search(query):
        return "legal_provision"
    if _COMPARISON_PATTERN.search(query):
        return "comparison"
    if _FACTUAL_PATTERN.search(query):
        return "factual"
    return "analytical"


# ── Rule-based constraint extraction fallback ──
_TIMEFRAME_PATTERN = re.compile(
    r"(?:(?:post|pre|since|before|after|from|until)[\s\-]*)(\d{4})"
    r"|(\d{4})\s*[-–]\s*(\d{4}|present|today|now)"
    r"|(\d{4})",
    re.I,
)
_JURISDICTION_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bnorthern\s+sea\s+route\b|\bnsr\b", re.I), "Northern Sea Route"),
    (re.compile(r"\bnorthwest\s+passage\b|\bnwp\b", re.I), "Northwest Passage"),
    (re.compile(r"\bcontinental\s+shelf\b", re.I), "continental shelf"),
    (re.compile(r"\beez\b|\bexclusive\s+economic\s+zone\b", re.I), "EEZ"),
    (re.compile(r"\bhigh\s+seas\b", re.I), "high seas"),
    (re.compile(r"\bsvalbard\b|\bspitsbergen\b", re.I), "Svalbard"),
    (re.compile(r"\bbarents\b", re.I), "Barents Sea"),
    (re.compile(r"\bbering\b", re.I), "Bering Strait"),
    (re.compile(r"\bbeaufort\b", re.I), "Beaufort Sea"),
    (re.compile(r"\blomonosov\b", re.I), "Lomonosov Ridge"),
    (re.compile(r"\bgiuk\b", re.I), "GIUK Gap"),
]


def _extract_constraints_fallback(query: str) -> dict:
    """Rule-based constraint extraction when LLM query understanding fails.

    Reuses existing helpers:
    - _QUERY_INSTRUMENT_PATTERNS for instrument detection
    - _extract_comparison_entities() for actors (canonical country names)
    - _TIMEFRAME_PATTERN for temporal scope
    - _JURISDICTION_PATTERNS for jurisdictional context

    Returns dict with keys: instrument, actors, timeframe, jurisdiction.
    """
    # Instrument: reuse existing 9-pattern detection
    instrument = None
    for pat, inst_name in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(query):
            instrument = inst_name
            break

    # Actors: reuse comparison entity extraction (handles all countries + aliases)
    actors = _extract_comparison_entities(query)

    # Timeframe: extract year ranges or relative temporal markers
    timeframe = None
    tf_match = _TIMEFRAME_PATTERN.search(query)
    if tf_match:
        if tf_match.group(2) and tf_match.group(3):
            # Range: "1996-present", "2014-2022"
            timeframe = f"{tf_match.group(2)}-{tf_match.group(3)}"
        elif tf_match.group(1):
            # Relative: "post-2022", "since 2014"
            prefix = (
                query[max(0, tf_match.start() - 10) : tf_match.start()]
                .strip()
                .split()[-1]
                if tf_match.start() > 0
                else ""
            )
            if prefix.lower() in ("post", "since", "after", "from"):
                timeframe = f"post-{tf_match.group(1)}"
            elif prefix.lower() in ("pre", "before", "until"):
                timeframe = f"pre-{tf_match.group(1)}"
            else:
                timeframe = tf_match.group(1)
        elif tf_match.group(4):
            timeframe = tf_match.group(4)

    # Jurisdiction: match known Arctic jurisdictional areas
    jurisdiction = None
    for pat, jur_name in _JURISDICTION_PATTERNS:
        if pat.search(query):
            jurisdiction = jur_name
            break

    return {
        "instrument": instrument,
        "actors": actors,
        "timeframe": timeframe,
        "jurisdiction": jurisdiction,
    }


# ── HyDE drift detection ──
def _check_hyde_drift(
    hyde_doc: str, query: str, query_constraints: dict
) -> tuple[bool, list[str]]:
    """Deterministic post-check for HyDE document drift.

    Compares entities/instruments in the HyDE document against those in the query
    and query_constraints. If HyDE introduces NEW countries, organizations, or
    treaties not present in the query, drift is detected.

    Returns:
        (drift_detected: bool, new_entities: list[str])
    """
    if not hyde_doc:
        return False, []

    # Extract entities from the query
    query_actors = set(a.lower() for a in _extract_comparison_entities(query))
    # Include LLM-extracted actors too (already normalized)
    constraint_actors = set(a.lower() for a in (query_constraints.get("actors") or []))
    all_query_actors = query_actors | constraint_actors

    # Extract instruments from the query
    query_instruments: set[str] = set()
    for pat, inst_name in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(query):
            query_instruments.add(inst_name.lower())

    # Also add LLM-extracted instrument
    qi = query_constraints.get("instrument")
    if qi:
        query_instruments.add(qi.lower())

    # Extract entities from the HyDE document
    hyde_actors = set(a.lower() for a in _extract_comparison_entities(hyde_doc))

    # Extract instruments from HyDE
    hyde_instruments: set[str] = set()
    for pat, inst_name in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(hyde_doc):
            hyde_instruments.add(inst_name.lower())

    # Check for NEW entities/instruments in HyDE not in query
    new_actors = hyde_actors - all_query_actors
    new_instruments = hyde_instruments - query_instruments

    # Filter out "Arctic Council" as it's a domain-generic term that often appears
    new_actors.discard("arctic council")

    new_entities = sorted(new_actors | new_instruments)

    if new_entities:
        return True, new_entities
    return False, []


# ── Query-type routing profiles ──
# Each profile adjusts retrieval behavior for optimal results per query type.
_QUERY_ROUTING_PROFILES: dict[str, dict] = {
    "legal_provision": {
        "k_multiplier": 0.75,  # fewer chunks (precise text)
        "fetch_k_multiplier": 2,  # but search deeper for exact match
        "instrument_boost": 1.5,  # 50% boost — instrument match critical
        "pre_gate_threshold": 0.025,  # slightly lower — legal text may be sparse
        "max_per_source": 4,  # legacy (unused after MVP #3, kept for compat)
        "pre_rerank_max_per_src": 10,  # broad pool — treaties have many relevant articles
        "post_rerank_max_per_src": 4,  # final diversity cap (treaty exception can raise to 5)
        "lane_weight_bm25": 1.4,  # favor lexical for exact article text
        "lane_weight_vec": 0.9,  # de-emphasize semantic drift on legal provisions
        "sub_q_weight": 0.25,  # sub-queries less useful for precise provisions
    },
    "comparison": {
        "k_multiplier": 1.5,  # need chunks from multiple countries
        "fetch_k_multiplier": 4,  # search broadly across sources
        "instrument_boost": 1.0,  # no instrument boost (cross-cutting)
        "pre_gate_threshold": 0.020,  # lower — comparison is inherently scattered
        "max_per_source": 3,  # legacy
        "pre_rerank_max_per_src": 10,  # broad for cross-country evidence
        "post_rerank_max_per_src": 3,  # tight — source diversity critical for comparisons
        "lane_weight_bm25": 0.9,  # slightly lower lexical; country names still need BM25
        "lane_weight_vec": 1.3,  # favor semantic for cross-country matching
        "sub_q_weight": 0.40,  # sub-queries help multi-country coverage
    },
    "factual": {
        "k_multiplier": 0.5,  # fewer chunks needed
        "fetch_k_multiplier": 2,
        "instrument_boost": 1.3,  # standard
        "pre_gate_threshold": 0.035,  # higher — factual needs confident retrieval
        "max_per_source": 4,  # legacy
        "pre_rerank_max_per_src": 8,  # moderate
        "post_rerank_max_per_src": 4,
        "lane_weight_bm25": 1.1,  # slightly favor lexical for named entities/dates
        "lane_weight_vec": 1.1,  # balanced semantic
        "sub_q_weight": 0.35,  # standard sub-query weight
    },
    "analytical": {
        "k_multiplier": 1.0,  # standard (default / current behavior)
        "fetch_k_multiplier": 3,
        "instrument_boost": 1.3,  # standard
        "pre_gate_threshold": 0.030,  # standard
        "max_per_source": 4,  # legacy
        "pre_rerank_max_per_src": 8,  # moderate
        "post_rerank_max_per_src": 4,
        "lane_weight_bm25": 1.0,  # matches current global default
        "lane_weight_vec": 1.2,  # matches current global default
        "sub_q_weight": 0.35,  # matches current global default
    },
}

# ── Dual-profile routing: secondary type for low-confidence classifications ──
_SECONDARY_TYPE: dict[str, str] = {
    "legal_provision": "analytical",
    "analytical": "factual",
    "comparison": "analytical",
    "factual": "analytical",
}
_SECONDARY_RRF_WEIGHT = 0.5  # secondary profile contributes at 50% weight


def _extract_query_constraints(query: str) -> dict:
    """Extract metadata constraints (instrument/treaty) from query text.

    Returns dict with optional 'instrument' key if a specific legal framework
    is detected in the query.
    """
    constraints = {}
    for pat, instrument in _QUERY_INSTRUMENT_PATTERNS:
        if pat.search(query):
            constraints["instrument"] = instrument
            break
    return constraints


def _resolve_instrument_source_ids(con, instrument: str) -> set[str]:
    """Return source_ids whose instrument column matches the target.

    Case-insensitive matching. Returns empty set if instrument column
    doesn't exist or has no matching data.
    """
    try:
        rows = con.execute(
            "SELECT source_id FROM sources WHERE LOWER(instrument) = LOWER(?)",
            (instrument,),
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception as e:
        log.warning("_resolve_instrument_source_ids failed for '%s': %s", instrument, e)
        return set()


def _resolve_doc_type_source_ids(con, doc_types: list[str]) -> set[str]:
    """Return source_ids whose doc_type matches any of the given canonical types."""
    if not doc_types:
        return set()
    try:
        ph = ",".join("?" for _ in doc_types)
        rows = con.execute(
            f"SELECT source_id FROM sources WHERE LOWER(doc_type) IN ({ph})",
            [dt.lower() for dt in doc_types],
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception as e:
        log.warning("_resolve_doc_type_source_ids failed for %s: %s", doc_types, e)
        return set()


def _resolve_authority_tier_source_ids(con, max_tier: int) -> set[str]:
    """Return source_ids with authority_tier <= max_tier (lower = more authoritative)."""
    try:
        rows = con.execute(
            "SELECT source_id FROM sources WHERE authority_tier IS NOT NULL AND authority_tier <= ?",
            (max_tier,),
        ).fetchall()
        return {r["source_id"] for r in rows}
    except Exception as e:
        log.warning(
            "_resolve_authority_tier_source_ids failed (max_tier=%d): %s", max_tier, e
        )
        return set()


# ── Doc_type preference per query type (uses canonical values from backfill) ──
_DOC_TYPE_PREFERENCE: dict[str, list[str]] = {
    "legal_provision": ["treaty_text", "statute_regulation"],
    "comparison": [],  # all doc_types equally relevant for cross-country comparison
    "factual": ["official_policy_strategy", "treaty_text", "statute_regulation"],
    "analytical": ["official_policy_strategy", "analysis_report"],
}

# RRF constant for floor calculations (must match curated_retrieve)
_RRF_K = 60
_OP_BOOST_QUERY_TYPES = frozenset({"legal_provision", "factual"})

# ── Freshness-aware scoring ──
# For recency-intent queries, stale sources are downweighted even if Tier-1,
# UNLESS they are foundational law (treaties/statutes which don't expire).
_FRESHNESS_WEIGHTS = {
    "current": 1.0,
    "aging": 0.85,
    "stale": 0.55,
    "outdated": 0.30,
    "unknown": 0.75,
}
_FRESHNESS_FOUNDATIONAL_TYPES = frozenset({"treaty_text", "statute_regulation"})
_FRESHNESS_FLOOR = 0.30  # never downweight below this (even outdated Tier-1)
_RECENCY_QUERY_SIGNALS = re.compile(
    r"\b(current|currently|latest|recent|recently|ongoing|as\s+of\s+now|"
    r"at\s+present|today|newest|modern|up\s+to\s+date|20(?:2[3-9]|3\d))\b",
    re.IGNORECASE,
)

# ── Cached official_primary source_ids ──
_official_primary_cache: set | None = None
_official_primary_cache_ts: float = 0.0
_PERSPECTIVE_CACHE_TTL = 300.0  # seconds


def _get_official_primary_ids(con) -> set:
    """Return cached set of source_ids with source_perspective='official_primary'."""
    global _official_primary_cache, _official_primary_cache_ts
    now = _time_module.monotonic()
    if (
        _official_primary_cache is not None
        and (now - _official_primary_cache_ts) < _PERSPECTIVE_CACHE_TTL
    ):
        return _official_primary_cache
    try:
        rows = con.execute(
            "SELECT source_id FROM sources WHERE source_perspective = 'official_primary'"
        ).fetchall()
        _official_primary_cache = {r["source_id"] for r in rows}
    except Exception as e:
        log.warning("_get_official_primary_ids query failed: %s", e)
        _official_primary_cache = set()
    _official_primary_cache_ts = now
    return _official_primary_cache


# ── Authority-first retrieval mode ──
# For legal_provision queries with explicit instrument mentions, require primary
# legal authority sources (tier <= 2 + primary doc_types) before falling back to
# commentary/analysis.  Phase-2 fallback restores the full merged set if the
# authority set yields fewer than _AUTHORITY_FIRST_MIN_K chunks.
_AUTHORITY_FIRST_MIN_K = 5
_AUTHORITY_FIRST_DOC_TYPES = frozenset(
    {
        "treaty_text",
        "statute_regulation",
        "doctrine_manual",
        "guidance_memo",
    }
)


# ── Conditional expansion heuristics ──
_EXPANSION_TRIGGERS = re.compile(
    r"\b(it|its|they|them|their|this|these|those|such|said|the\s+above|aforementioned"
    r"|herein|thereof|therein|pursuant|provided\s+that|subject\s+to|notwithstanding"
    r"|paragraph\s+\d+|article\s+\d+|section\s+\d+)\b",
    re.I,
)

_TRUNCATION_SIGNALS = re.compile(
    r"^[a-z]|^\d+\)|^\([a-z]\)|^and\b|^or\b|^but\b|^however\b|^provided\b|^unless\b",
)


def _needs_expansion(chunk_text: str) -> bool:
    """Check if a chunk has unresolved references or truncated boundaries
    that would benefit from sibling context.

    Returns True if expansion is recommended (default-safe: expands when in doubt).
    """
    if not chunk_text or len(chunk_text) < 50:
        return True  # Too short — needs context

    # Check for unresolved references (pronouns, legal cross-refs)
    if _EXPANSION_TRIGGERS.search(chunk_text):
        return True

    # Check if chunk starts mid-sentence (truncated at boundary)
    first_line = chunk_text.strip().split("\n")[0].strip()
    if _TRUNCATION_SIGNALS.match(first_line):
        return True

    return False


# ── Legal anchor detection for legal_provision queries ──
_LEGAL_REF_PATTERN = re.compile(
    r"\b(?:articles?|art\.?)\s+(\d+(?:\s*[\(\)a-z0-9,]+)*)"
    r"|\b(?:sections?|sec\.?)\s+(\d+(?:\.\d+)*(?:\s*[\(\)a-z0-9,]+)*)"
    r"|\b(?:paragraphs?|para\.?)\s+(\d+(?:\.\d+)*)",
    re.I,
)
_LEGAL_REF_MULTI = re.compile(
    r"\b(?:articles?|art\.?)\s+(\d+)\s+(?:and|,)\s+(\d+)",
    re.I,
)
# Flexible matching: "article 234" matches "Art. 234", "Article 234", etc.
_LEGAL_REF_FLEXIBLE = re.compile(
    r"(?:articles?|art\.?)\s*\.?\s*{ref}|(?:sections?|sec\.?)\s*\.?\s*{ref}|(?:paragraphs?|para\.?)\s*\.?\s*{ref}",
    re.I,
)


def _extract_legal_references(text: str) -> list[str]:
    """Extract legal article/section/paragraph references from text.

    Normalizes to base refs: "article 234(1)(a)" -> "article 234".
    Handles "Articles 56 and 58" -> ["article 56", "article 58"].
    Returns de-duplicated list of normalized reference strings.
    """
    refs: list[str] = []
    seen: set[str] = set()

    # Handle "Articles X and Y" patterns first
    for m in _LEGAL_REF_MULTI.finditer(text):
        for num in (m.group(1), m.group(2)):
            ref = f"article {num}"
            if ref not in seen:
                refs.append(ref)
                seen.add(ref)

    # Handle individual references
    for m in _LEGAL_REF_PATTERN.finditer(text):
        if m.group(1):
            # Article reference — extract base number
            base_num = re.match(r"(\d+)", m.group(1))
            if base_num:
                ref = f"article {base_num.group(1)}"
        elif m.group(2):
            base_num = re.match(r"(\d+(?:\.\d+)*)", m.group(2))
            if base_num:
                ref = f"section {base_num.group(1)}"
        elif m.group(3):
            base_num = re.match(r"(\d+(?:\.\d+)*)", m.group(3))
            if base_num:
                ref = f"paragraph {base_num.group(1)}"
        else:
            continue
        if ref not in seen:
            refs.append(ref)
            seen.add(ref)

    return refs


def _chunk_has_legal_ref(chunk_text: str, ref: str) -> bool:
    """Check if a chunk text contains a legal reference using flexible matching.

    "article 234" matches "Art. 234", "Article 234", "art 234", etc.
    """
    # Parse ref into type + number
    parts = ref.split(maxsplit=1)
    if len(parts) != 2:
        return False
    ref_num = re.escape(parts[1])
    # Build flexible pattern
    pat = re.compile(
        (
            rf"\b(?:articles?|art\.?)\s*\.?\s*{ref_num}\b"
            if parts[0].startswith("article")
            else (
                rf"\b(?:sections?|sec\.?)\s*\.?\s*{ref_num}\b"
                if parts[0].startswith("section")
                else rf"\b(?:paragraphs?|para\.?)\s*\.?\s*{ref_num}\b"
            )
        ),
        re.I,
    )
    return bool(pat.search(chunk_text))


_PRIMARY_SOURCE_DOC_TYPES = frozenset(
    {"treaty_text", "statute_regulation", "official_policy_strategy"}
)


def _has_legal_anchor(
    query: str,
    sorted_merged: list[dict],
    con,
    top_k: int = 10,
) -> dict:
    """Check if top-k retrieved chunks contain the actual legal text for referenced articles.

    Returns structured result:
        {
            "applicable": bool,       # False if no legal refs in query
            "refs_found": [...],       # refs with at least one primary-source hit
            "refs_missing": [...],     # refs without primary-source hit
            "anchor_found": bool,      # True if ALL refs have at least one hit
        }
    """
    legal_refs = _extract_legal_references(query)
    if not legal_refs:
        return {
            "applicable": False,
            "refs_found": [],
            "refs_missing": [],
            "anchor_found": True,  # Not applicable = pass
        }

    # Resolve primary source IDs (treaty_text, statute_regulation)
    primary_source_ids = _resolve_doc_type_source_ids(
        con, list(_PRIMARY_SOURCE_DOC_TYPES)
    )

    top_chunks = sorted_merged[:top_k]
    refs_found: list[str] = []
    refs_missing: list[str] = []
    anchor_chunk_ids: list[str] = []  # chunk_ids containing primary-source legal text

    for ref in legal_refs:
        found = False
        for chunk in top_chunks:
            if chunk.get("source_id") in primary_source_ids:
                if _chunk_has_legal_ref(chunk.get("text", ""), ref):
                    found = True
                    cid = chunk.get("chunk_id", "")
                    if cid and cid not in anchor_chunk_ids:
                        anchor_chunk_ids.append(cid)
                    break
        if found:
            refs_found.append(ref)
        else:
            refs_missing.append(ref)

    return {
        "applicable": True,
        "refs_found": refs_found,
        "refs_missing": refs_missing,
        "anchor_found": len(refs_missing) == 0,
        "anchor_chunk_ids": anchor_chunk_ids,
    }


def _build_anchor_corrective_query(
    instrument: str | None, missed_refs: list[str]
) -> str:
    """Build targeted BM25 query for missing legal references.

    Examples:
        ("UNCLOS", ["article 234", "article 76"]) -> "UNCLOS article 234 article 76 text"
        (None, ["article 234"]) -> "article 234 text"
    """
    parts: list[str] = []
    if instrument:
        parts.append(instrument)
    parts.extend(missed_refs)
    parts.append("text")
    return " ".join(parts)


_VEC_RRF_WEIGHT = (
    1.5  # Vector results weighted 1.5x in RRF fusion (Anthropic research validated)
)


def _corrective_reformulate(query: str, gate: dict) -> str | None:
    """Generate a broader/simpler query when retrieval fails the pre-gate.

    Uses gate signals to pick the reformulation strategy:
    - agreement_weak -> BM25 and vector disagree -> broaden with domain keywords
    - score_weak -> weak scores overall -> inject legal anchors for better recall
    - default -> append Arctic policy context

    No LLM call — pure rule-based broadening for zero latency.
    Returns None if no useful reformulation is possible.
    """
    signals = gate.get("signals", {})

    if signals.get("agreement_weak"):
        # BM25 and vector disagree — try broader keyword query with domain context
        broadened = _keyword_rewrite(query)
        if broadened and broadened != query:
            return broadened + " Arctic policy international"
        return query + " Arctic policy"

    if signals.get("score_weak"):
        # Weak scores overall — inject legal anchors for better recall
        anchored = _legal_anchor_rewrite(_keyword_rewrite(query))
        if anchored and anchored != query:
            return anchored
        return _keyword_rewrite(query) + " Arctic international law"

    # Default: broaden with domain context
    return query + " Arctic international law policy"


def _row_to_chunk_data(r, cid: str) -> dict:
    """Convert a DB row to the chunk_data dict, including Phase 1.1 fields."""
    d = {
        "source_id": r["source_id"],
        "title": r["title"],
        "canonical_url": r["canonical_url"],
        "chunk_id": cid,
        "text": r["text"],
        "location": r["location"],
        "parent_chunk_id": r["parent_chunk_id"],
        "published_year": r["published_year"],
        "fetched_at": r["fetched_at"],
        "source_perspective": r["source_perspective"],
        "country": r["country"],
    }
    # Phase 1.1 fields (gracefully handle missing columns in older DBs)
    for col in (
        "publisher_country",
        "publisher_entity",
        "publisher_type",
        "subject_countries",
        "authorship_role",
        "policy_expression_type",
        "nation_position_strength",
        "nation_position_confidence",
        "evidence_class",
        "is_policy_attributable",
        "effective_date",
        "supersedes_source_id",
        "policy_state",
        "authority_tier",
    ):
        try:
            d[col] = r[col]
        except (IndexError, KeyError):
            pass
    return d


_SOURCE_SELECT_COLS = (
    "s.source_id, s.title, s.canonical_url, c.chunk_id, c.text, c.location, "
    "c.parent_chunk_id, s.published_year, s.fetched_at, s.source_perspective, s.country, "
    "s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries, "
    "s.authorship_role, s.policy_expression_type, s.nation_position_strength, "
    "s.nation_position_confidence, s.evidence_class, s.is_policy_attributable, "
    "s.effective_date, s.supersedes_source_id, s.policy_state, s.authority_tier"
)

# ═══════════════════════════════════════════════════════════════════════
#  Retrieval plan builder — the public entry point for planning
# ═══════════════════════════════════════════════════════════════════════


def build_retrieval_plan(query: str, k: int = 20):  # -> RetrievalPlan (imported lazily)
    """Build an immutable retrieval plan from query understanding + routing.

    This is the planner half of the planner/executor split. The plan is
    consumed by curated_sqlite.curated_retrieve() which executes it.
    """
    from app.retrievers.retrieval_plan import RetrievalPlan
    from app._ablations import (
        QUERY_UNDERSTANDING_ENABLED as _qu_on,
        QUERY_ROUTING_ENABLED as _routing_on,
        VECTOR_SEARCH_ENABLED as _vec_on,
        DUAL_PROFILE_ENABLED as _dual_on,
    )
    from app.retrievers.rrf_fusion import (
        _LANE_WEIGHT_BM25,
        _LANE_WEIGHT_VEC,
        _SUB_Q_WEIGHT,
        _env_float,
    )

    # ── Query understanding (LLM or rule-based fallback) ──
    qu_result = _query_understanding(query) if _qu_on else None
    hyde_doc = None
    type_confidence = "medium"
    qu_constraints = {
        "instrument": None,
        "actors": [],
        "timeframe": None,
        "jurisdiction": None,
    }
    hyde_fallback_used = False
    hyde_fallback_reason: str | None = None
    hyde_llm_len = 0
    sub_queries_fallback_used = False

    if qu_result:
        query_variants = qu_result["sub_queries"]
        hyde_doc = qu_result.get("hypothetical_document")
        query_type = qu_result.get("query_type", "analytical")
        type_confidence = qu_result.get("type_confidence", "medium")
        qu_constraints = qu_result.get("constraints", qu_constraints)
        hyde_fallback_used = qu_result.get("hyde_fallback_used", False)
        hyde_fallback_reason = qu_result.get("hyde_fallback_reason")
        hyde_llm_len = qu_result.get("hyde_llm_len", len(hyde_doc) if hyde_doc else 0)
        sub_queries_fallback_used = qu_result.get("sub_queries_fallback_used", False)
        if hyde_fallback_used and sub_queries_fallback_used:
            qu_mode = "llm_degraded"
        else:
            qu_mode = "llm"
    else:
        query_type = _classify_query_type_fallback(query)
        query_variants = _rewrite_queries_fallback(query, query_type)
        qu_mode = "rule_based"

    # ── Constraint extraction: union LLM + rule-based ──
    regex_constraints = _extract_constraints_fallback(query)
    full_constraints = {
        "instrument": qu_constraints.get("instrument")
        or regex_constraints.get("instrument"),
        "timeframe": qu_constraints.get("timeframe")
        or regex_constraints.get("timeframe"),
        "jurisdiction": qu_constraints.get("jurisdiction")
        or regex_constraints.get("jurisdiction"),
        "actors": sorted(
            set(
                a.strip()
                for a in (qu_constraints.get("actors") or [])
                if a and a.strip()
            )
            | set(regex_constraints.get("actors") or [])
        ),
    }

    # ── Legal scenario override ──
    if query_type != "legal_provision":
        _fallback_type = _classify_query_type_fallback(query)
        if _fallback_type == "legal_provision":
            log.info(
                "legal_override: LLM said %s but fallback says legal_provision — overriding",
                query_type,
            )
            query_type = "legal_provision"
            type_confidence = "high"

    if type_confidence == "low":
        log.info(
            "type_confidence=low for query_type=%s — query=%r", query_type, query[:60]
        )

    # ── Article-specific variant for legal queries ──
    # When the query mentions a specific article number (e.g. "Article 76"),
    # add a short targeted variant so BM25 can find primary treaty text.
    # Don't include instrument name in FTS (treaty text uses full names
    # like "Convention on the Law of the Sea", not abbreviations like "UNCLOS").
    # The instrument_hard_filter handles instrument-level filtering via SQL.
    if query_type == "legal_provision":
        _article_match = re.search(r"\bArticle\s+(\d+)", query, re.IGNORECASE)
        if _article_match:
            _art_num = _article_match.group(1)
            _art_variant = f'"Article {_art_num}"'
            if _art_variant not in query_variants:
                query_variants = list(query_variants) + [_art_variant]
                log.info(
                    "article_variant: added %r for targeted treaty text retrieval",
                    _art_variant,
                )

    # ── Routing profile ──
    if _routing_on:
        profile = _QUERY_ROUTING_PROFILES.get(
            query_type, _QUERY_ROUTING_PROFILES["analytical"]
        )
    else:
        profile = _QUERY_ROUTING_PROFILES["analytical"]

    effective_k = max(4, int(k * profile["k_multiplier"]))
    fetch_k = min(effective_k * profile["fetch_k_multiplier"], 80)

    # ── RRF lane weights (env override > profile > global) ──
    _bm25_env = _env_float("LANE_WEIGHT_BM25_OVERRIDE")
    _vec_env = _env_float("LANE_WEIGHT_VEC_OVERRIDE")
    _subq_env = _env_float("SUB_Q_WEIGHT_OVERRIDE")

    eff_lane_bm25 = (
        _bm25_env
        if _bm25_env is not None
        else profile.get("lane_weight_bm25", _LANE_WEIGHT_BM25)
    )
    eff_lane_vec = (
        _vec_env
        if _vec_env is not None
        else profile.get("lane_weight_vec", _LANE_WEIGHT_VEC)
    )
    eff_sub_q_weight = (
        _subq_env
        if _subq_env is not None
        else profile.get("sub_q_weight", _SUB_Q_WEIGHT)
    )

    eff_lane_bm25 = max(0.1, min(2.0, eff_lane_bm25))
    eff_lane_vec = max(0.1, min(2.0, eff_lane_vec))
    eff_sub_q_weight = max(0.1, min(0.6, eff_sub_q_weight))

    _used_env = (
        (_bm25_env is not None) or (_vec_env is not None) or (_subq_env is not None)
    )
    rrf_weights_origin = "env_override" if _used_env else "profile"

    log.debug(
        "plan: query_type=%s k=%d->%d fetch_k=%d lane_bm25=%.2f lane_vec=%.2f sub_q=%.2f origin=%s",
        query_type,
        k,
        effective_k,
        fetch_k,
        eff_lane_bm25,
        eff_lane_vec,
        eff_sub_q_weight,
        rrf_weights_origin,
    )

    return RetrievalPlan(
        query=query,
        query_type=query_type,
        type_confidence=type_confidence,
        qu_mode=qu_mode,
        query_variants=tuple(query_variants),
        hyde_doc=hyde_doc,
        constraints=full_constraints,
        profile=profile,
        effective_k=effective_k,
        fetch_k=fetch_k,
        lane_weight_bm25=eff_lane_bm25,
        lane_weight_vec=eff_lane_vec,
        sub_q_weight=eff_sub_q_weight,
        rrf_weights_origin=rrf_weights_origin,
        vector_search_enabled=_vec_on,
        dual_profile_enabled=_dual_on,
        hyde_fallback_used=hyde_fallback_used,
        hyde_fallback_reason=hyde_fallback_reason,
        hyde_llm_len=hyde_llm_len,
        sub_queries_fallback_used=sub_queries_fallback_used,
    )


_FTS_SOURCE_SELECT_COLS = (
    "s.source_id, s.title, s.canonical_url, "
    "c.chunk_id, c.text, c.location, c.parent_chunk_id, s.published_year, s.fetched_at, "
    "s.source_perspective, s.country, "
    "s.publisher_country, s.publisher_entity, s.publisher_type, s.subject_countries, "
    "s.authorship_role, s.policy_expression_type, s.nation_position_strength, "
    "s.nation_position_confidence, s.evidence_class, s.is_policy_attributable, "
    "s.effective_date, s.supersedes_source_id, s.policy_state, s.authority_tier"
)
