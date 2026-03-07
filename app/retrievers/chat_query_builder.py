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
            log.info("chat_query_builder: type=%s queries=%d", qtype.value, len(queries))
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
