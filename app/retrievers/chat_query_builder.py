"""
Chat-specific query builder for the /chat endpoint.

Unlike the scenario pipeline's ``_generate_scenario_queries`` (tuned for
multi-actor geopolitical scenarios), this module generates lightweight
sub-queries optimised for single-question chat queries.

Purely rule-based — no LLM calls. Classifies the question into one of
four types and generates appropriate sub-queries:

- **precise_legal**: Treaty/article/legal questions → 1 query, ``recency_weight=0.0``
- **comparison**: Multi-country comparison → per-entity queries
- **factual**: Specific fact lookup → 1 query
- **broad_policy**: General policy → expand with country_filter if available
"""

import re
import logging
from enum import Enum

from app.text_utils import safe_truncate

log = logging.getLogger(__name__)


class ChatQueryType(str, Enum):
    PRECISE_LEGAL = "precise_legal"
    COMPARISON = "comparison"
    BROAD_POLICY = "broad_policy"
    FACTUAL = "factual"


# Recency weight per query type
RECENCY_WEIGHTS: dict[ChatQueryType, float] = {
    ChatQueryType.PRECISE_LEGAL: 0.0,  # older primary text is desired
    ChatQueryType.COMPARISON: 0.10,  # light recency
    ChatQueryType.FACTUAL: 0.15,  # default
    ChatQueryType.BROAD_POLICY: 0.15,  # default
}


# ── Detection patterns ──

_LEGAL_PATTERN = re.compile(
    r"\b("
    r"unclos|article\s+\d+|treaty|convention|jurisdiction|sovereignty|"
    r"law\s+of\s+the\s+sea|polar\s+code|ilo\s+169|svalbard\s+treaty|"
    r"legal\s+basis|legal\s+framework|legal\s+status|"
    r"exclusive\s+economic\s+zone|eez|continental\s+shelf|"
    r"territorial\s+waters|baselines|innocent\s+passage|"
    r"freedom\s+of\s+navigation|clcs|"
    r"admiralty|maritime\s+law|flag\s+state|port\s+state"
    r")\b",
    re.IGNORECASE,
)

_COMPARISON_PATTERN = re.compile(
    r"\b(compare|compar\w+|versus|vs\.?|contrast|differ\w*|distinction|"
    r"how\s+do\s+.+?\s+differ|similarities|differences)\b",
    re.IGNORECASE,
)

_FACTUAL_PATTERN = re.compile(
    r"\b(how\s+many|how\s+much|list\s+(?:all|the)|number\s+of|count\s+of|"
    r"what\s+is\s+the\s+(?:name|date|year|size|length|population)|"
    r"when\s+(?:did|was|were)|who\s+(?:is|was|are|were)|"
    r"what\s+(?:year|date|country|agency)|"
    r"how\s+(?:long|far|deep|old|large))\b",
    re.IGNORECASE,
)


def build_chat_queries(
    question: str,
    country_filter: list[str] | None = None,
) -> tuple[ChatQueryType, list[str], float]:
    """Generate sub-queries for a /chat question.

    Pure rule-based classification and expansion. No LLM calls.
    Always includes the original question.

    Args:
        question: The user's question.
        country_filter: Optional country filter from the request.

    Returns:
        Tuple of ``(query_type, sub_queries, recency_weight)``.
    """
    original = safe_truncate(question.strip(), 390)
    lower = question.lower()

    # ── 1. Precise legal ──
    if _LEGAL_PATTERN.search(lower):
        qtype = ChatQueryType.PRECISE_LEGAL
        queries = [original]
        log.info("chat_query_builder: type=%s queries=%d", qtype.value, len(queries))
        return qtype, queries, RECENCY_WEIGHTS[qtype]

    # ── 2. Comparison (needs ≥2 countries) ──
    if _COMPARISON_PATTERN.search(lower):
        countries = country_filter or _extract_countries_from_text(lower)
        if len(countries) >= 2:
            qtype = ChatQueryType.COMPARISON
            queries = [original]
            for country in countries[:3]:
                q = f"{country} Arctic policy {safe_truncate(question, 120)}"
                if q.lower() != original.lower():
                    queries.append(safe_truncate(q, 390))
            log.info(
                "chat_query_builder: type=%s queries=%d", qtype.value, len(queries)
            )
            return qtype, queries[:4], RECENCY_WEIGHTS[qtype]

    # ── 3. Factual ──
    if _FACTUAL_PATTERN.search(lower):
        qtype = ChatQueryType.FACTUAL
        queries = [original]
        log.info("chat_query_builder: type=%s queries=%d", qtype.value, len(queries))
        return qtype, queries, RECENCY_WEIGHTS[qtype]

    # ── 4. Broad policy (default) ──
    qtype = ChatQueryType.BROAD_POLICY
    queries = [original]
    if country_filter:
        for country in country_filter[:2]:
            q = f"{country} Arctic {safe_truncate(question, 120)}"
            if q.lower() != original.lower():
                queries.append(safe_truncate(q, 390))
    log.info("chat_query_builder: type=%s queries=%d", qtype.value, len(queries))
    return qtype, queries[:4], RECENCY_WEIGHTS[qtype]


# ── Helpers ──

_COUNTRY_NAMES = re.compile(
    r"\b(United States|US|USA|Russia|Russian|Norway|Norwegian|"
    r"Denmark|Danish|Greenland|Sweden|Swedish|Finland|Finnish|"
    r"Iceland|Icelandic|Canada|Canadian|China|Chinese|"
    r"UK|United Kingdom|British)\b",
    re.IGNORECASE,
)

_COUNTRY_NORM: dict[str, str] = {
    "united states": "US",
    "us": "US",
    "usa": "US",
    "russia": "Russia",
    "russian": "Russia",
    "norway": "Norway",
    "norwegian": "Norway",
    "denmark": "Denmark",
    "danish": "Denmark",
    "greenland": "Denmark",
    "sweden": "Sweden",
    "swedish": "Sweden",
    "finland": "Finland",
    "finnish": "Finland",
    "iceland": "Iceland",
    "icelandic": "Iceland",
    "canada": "Canada",
    "canadian": "Canada",
    "china": "China",
    "chinese": "China",
    "uk": "UK",
    "united kingdom": "UK",
    "british": "UK",
}


def _extract_countries_from_text(text: str) -> list[str]:
    """Extract unique country names from text."""
    matches = _COUNTRY_NAMES.findall(text)
    seen: set[str] = set()
    result: list[str] = []
    for m in matches:
        norm = _COUNTRY_NORM.get(m.lower())
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


# ── Multi-query merge ──


def _word_set(text: str) -> set[str]:
    """Lowercase word set for Jaccard similarity."""
    return {w for w in text.lower().split() if len(w) > 1}


def _jaccard(a: set[str], b: set[str]) -> float:
    """Jaccard similarity between two word sets."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def merge_chat_and_curated_queries(
    chat_queries: list[str],
    curated_sub_queries: list[str] | None,
    max_total: int = 3,
) -> list[str]:
    """Merge rule-based chat queries with curated query-understanding sub-queries.

    Merge priority:
      1. Raw query always first (chat_queries[0])
      2. Curated sub-queries that add entity/country coverage absent from raw query
      3. Curated sub-queries that add comparison/policy reformulations
      4. Remaining curated sub-queries by word-set Jaccard dissimilarity (< 0.6)
      5. Fall back to rule-based chat queries if curated adds nothing new
      6. Cap at ``max_total``

    Entity-aware selection: Prefer sub-queries containing relevant entities
    (countries, organizations, treaties) absent from the raw query. Phase 1
    implements this first for country names via ``_COUNTRY_NAMES``.

    Args:
        chat_queries: Rule-based queries from ``build_chat_queries()``.
        curated_sub_queries: Sub-queries from curated ``_query_understanding()``.
        max_total: Maximum number of queries to return.

    Returns:
        Merged list of queries, length <= max_total, raw query always at index 0.
    """
    if not chat_queries:
        return []

    raw = chat_queries[0]
    result = [raw]

    if len(result) >= max_total:
        return result[:max_total]

    if not curated_sub_queries:
        # No curated queries — use remaining chat queries
        for q in chat_queries[1:]:
            if len(result) >= max_total:
                break
            result.append(q)
        return result[:max_total]

    # Extract entities from raw query for entity-aware ranking
    raw_countries = set(_extract_countries_from_text(raw.lower()))
    raw_words = _word_set(raw)

    # Score each curated sub-query for merge priority
    scored_candidates: list[tuple[float, str]] = []
    for sq in curated_sub_queries:
        sq_stripped = sq.strip()
        if not sq_stripped:
            continue
        # Skip if too similar to raw query
        sq_words = _word_set(sq_stripped)
        sim = _jaccard(raw_words, sq_words)
        if sim >= 0.6:
            continue

        # Entity-aware boost: new countries not in raw query
        sq_countries = set(_extract_countries_from_text(sq_stripped.lower()))
        new_entities = sq_countries - raw_countries
        entity_bonus = min(len(new_entities) * 0.3, 0.6)  # up to 0.6 bonus

        # Dissimilarity score (higher = more different = more valuable)
        dissimilarity = 1.0 - sim
        priority = dissimilarity + entity_bonus

        scored_candidates.append((priority, sq_stripped))

    # Sort by priority descending (most valuable first)
    scored_candidates.sort(key=lambda x: x[0], reverse=True)

    for _priority, sq in scored_candidates:
        if len(result) >= max_total:
            break
        result.append(safe_truncate(sq, 390))

    # If still under max_total, fill with remaining chat queries
    if len(result) < max_total:
        existing_lower = {q.lower() for q in result}
        for q in chat_queries[1:]:
            if len(result) >= max_total:
                break
            if q.lower() not in existing_lower:
                result.append(q)
                existing_lower.add(q.lower())

    log.info(
        "merge_queries: %d chat + %d curated → %d merged (max=%d)",
        len(chat_queries),
        len(curated_sub_queries),
        len(result),
        max_total,
    )
    return result[:max_total]
