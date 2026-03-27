"""
Phase 2.2: Query Intent Classifier for Attribution-Sensitive Questions

Classifies whether a query requires attribution-sensitive handling —
i.e., whether the answer needs to carefully distinguish between what a
nation says (primary sources) vs what others say about that nation
(secondary analysis).

Intent classifications:
  - policy_position: "What is Russia's Arctic policy?" → needs nation-authored sources
  - policy_comparison: "Compare US and Russia Arctic strategies" → needs balanced attribution
  - legal_interpretation: "Does UNCLOS Article 234 apply?" → needs legal authority, less attribution-sensitive
  - factual_inquiry: "How many icebreakers does Russia have?" → moderate attribution sensitivity
  - operational_assessment: "What are the risks of transit through NSR?" → mixed
  - general_analysis: catch-all for less attribution-sensitive queries

Each intent has an `attribution_sensitivity` score (0.0-1.0) that controls:
  - How aggressively the policy attribution gate filters
  - Whether the composer uses hedged vs assertive language
  - Whether the defensibility scorecard requires nation-authored sources
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum

log = logging.getLogger(__name__)


class QueryIntent(str, Enum):
    """Primary intent classification for a scenario/query."""

    POLICY_POSITION = "policy_position"
    POLICY_COMPARISON = "policy_comparison"
    LEGAL_INTERPRETATION = "legal_interpretation"
    FACTUAL_INQUIRY = "factual_inquiry"
    OPERATIONAL_ASSESSMENT = "operational_assessment"
    GENERAL_ANALYSIS = "general_analysis"


# Attribution sensitivity by intent
_ATTRIBUTION_SENSITIVITY: dict[QueryIntent, float] = {
    QueryIntent.POLICY_POSITION: 1.0,  # Must have nation-authored sources
    QueryIntent.POLICY_COMPARISON: 0.9,  # Must have balanced attribution across countries
    QueryIntent.LEGAL_INTERPRETATION: 0.4,  # Legal authority matters more than attribution
    QueryIntent.FACTUAL_INQUIRY: 0.5,  # Moderate — facts should be sourced but attribution less critical
    QueryIntent.OPERATIONAL_ASSESSMENT: 0.6,  # Military/operational assessment needs good sourcing
    QueryIntent.GENERAL_ANALYSIS: 0.3,  # Catch-all, low sensitivity
}


@dataclass
class QueryIntentResult:
    """Result of query intent classification."""

    intent: QueryIntent
    attribution_sensitivity: float  # 0.0-1.0
    requires_nation_authored: bool  # True if answer MUST cite nation-authored sources
    requires_balanced_attribution: bool  # True for comparison queries
    detected_countries: list[str]  # Countries mentioned in the query
    confidence: float = 0.8  # Classification confidence

    def to_dict(self) -> dict:
        return {
            "intent": self.intent.value,
            "attribution_sensitivity": self.attribution_sensitivity,
            "requires_nation_authored": self.requires_nation_authored,
            "requires_balanced_attribution": self.requires_balanced_attribution,
            "detected_countries": self.detected_countries,
            "confidence": self.confidence,
        }


# ── Pattern-based intent classifiers ──

_POLICY_POSITION_PATTERNS = re.compile(
    r"\b(what\s+is|what\s+are|describe|explain|outline|detail|summarize)\b.*\b"
    r"(policy|position|stance|strategy|approach|doctrine|view|perspective|commitment)\b",
    re.I,
)

_POLICY_POSITION_DIRECT = re.compile(
    r"\b(country'?s?\s+(?:arctic|maritime|defense|foreign|energy|nuclear|military|national)\s+"
    r"(?:policy|strategy|doctrine|position|stance|approach))\b",
    re.I,
)

_COMPARISON_PATTERNS = re.compile(
    r"\b(compare|comparison|contrast|differ|difference|vs\.?|versus|"
    r"how\s+do(?:es)?\s+\w+\s+(?:and|vs|versus)\s+\w+|"
    r"relative\s+to|compared\s+(?:to|with))\b",
    re.I,
)

_LEGAL_PATTERNS = re.compile(
    r"\b(unclos|article\s+\d+|treaty|convention|legal\s+basis|"
    r"jurisdiction|sovereignty|law\s+of\s+the\s+sea|"
    r"international\s+law|customary\s+law|"
    r"legal\s+(?:framework|obligation|provision|authority|interpretation))\b",
    re.I,
)

_FACTUAL_PATTERNS = re.compile(
    r"\b(how\s+many|how\s+much|what\s+(?:is|are)\s+the\s+(?:number|count|total|"
    r"size|strength|capacity|range|speed|tonnage)|"
    r"list|enumerate|identify|name\s+(?:the|all))\b",
    re.I,
)

_OPERATIONAL_PATTERNS = re.compile(
    r"\b(risk|threat|operational|capability|readiness|deployment|"
    r"military|naval|force\s+(?:projection|posture)|"
    r"transit|passage|route|infrastructure|base)\b",
    re.I,
)

# Country detection
_COUNTRY_NAMES = re.compile(
    r"\b(Russia|Russian|China|Chinese|United\s+States|US|USA|American|"
    r"Canada|Canadian|Norway|Norwegian|Denmark|Danish|Greenland|"
    r"Sweden|Swedish|Finland|Finnish|Iceland|Icelandic|"
    r"Japan|Japanese|South\s+Korea|Korean|Spain|Spanish|"
    r"UK|United\s+Kingdom|British|France|French|Germany|German)\b",
    re.I,
)

# Normalize country names
_COUNTRY_NORMALIZATION = {
    "russian": "Russia",
    "china": "China",
    "chinese": "China",
    "united states": "US",
    "usa": "US",
    "american": "US",
    "canadian": "Canada",
    "norwegian": "Norway",
    "danish": "Denmark",
    "swedish": "Sweden",
    "finnish": "Finland",
    "icelandic": "Iceland",
    "japanese": "Japan",
    "south korea": "South Korea",
    "korean": "South Korea",
    "spain": "Spain",
    "spanish": "Spain",
    "uk": "UK",
    "united kingdom": "UK",
    "british": "UK",
    "french": "France",
    "german": "Germany",
}


def classify_query_intent(
    scenario_text: str,
    actions: list[dict] | None = None,
    existing_query_type: str | None = None,
) -> QueryIntentResult:
    """Classify the intent of a scenario/query for attribution sensitivity.

    Uses pattern matching on the scenario text, with optional fallback
    to the existing query_type from the retrieval stage.

    Args:
        scenario_text: The raw scenario or query text.
        actions: Parsed actions from the scenario parser (optional).
        existing_query_type: Query type from the retrieval stage (optional).

    Returns:
        QueryIntentResult with intent, sensitivity, and metadata.
    """
    text = scenario_text.strip()
    actions = actions or []

    # Detect countries
    country_matches = _COUNTRY_NAMES.findall(text)
    countries = list(
        dict.fromkeys(  # deduplicate while preserving order
            _COUNTRY_NORMALIZATION.get(c.lower(), c) for c in country_matches
        )
    )

    # Also check action actors/targets/locations so secondary states such as
    # detained flag states are not lost when the free-text summary is terse.
    for a in actions:
        for field in ("actor", "target", "location"):
            field_text = a.get(field, "")
            for c_match in _COUNTRY_NAMES.findall(field_text):
                normalized = _COUNTRY_NORMALIZATION.get(c_match.lower(), c_match)
                if normalized not in countries:
                    countries.append(normalized)

    # Score each intent
    scores: dict[QueryIntent, float] = {intent: 0.0 for intent in QueryIntent}

    # Pattern matching
    if _POLICY_POSITION_PATTERNS.search(text) or _POLICY_POSITION_DIRECT.search(text):
        scores[QueryIntent.POLICY_POSITION] += 2.0

    if _COMPARISON_PATTERNS.search(text):
        scores[QueryIntent.POLICY_COMPARISON] += 2.0
        if len(countries) >= 2:
            scores[QueryIntent.POLICY_COMPARISON] += 1.0  # Bonus for multi-country

    if _LEGAL_PATTERNS.search(text):
        scores[QueryIntent.LEGAL_INTERPRETATION] += 2.0

    if _FACTUAL_PATTERNS.search(text):
        scores[QueryIntent.FACTUAL_INQUIRY] += 2.0

    if _OPERATIONAL_PATTERNS.search(text):
        scores[QueryIntent.OPERATIONAL_ASSESSMENT] += 1.5

    # Incorporate existing query_type as a signal
    if existing_query_type:
        _type_map = {
            "legal_provision": QueryIntent.LEGAL_INTERPRETATION,
            "comparison": QueryIntent.POLICY_COMPARISON,
            "factual": QueryIntent.FACTUAL_INQUIRY,
            "analytical": QueryIntent.GENERAL_ANALYSIS,
        }
        mapped = _type_map.get(existing_query_type)
        if mapped:
            scores[mapped] += 1.0

    # Country count signals
    if len(countries) >= 2 and scores[QueryIntent.POLICY_COMPARISON] < 1.0:
        scores[QueryIntent.POLICY_COMPARISON] += 0.5

    # Default baseline for general analysis
    scores[QueryIntent.GENERAL_ANALYSIS] += 0.1

    # Select best intent
    best_intent = max(scores, key=lambda k: scores[k])
    scores[best_intent]

    # Confidence based on score gap
    sorted_scores = sorted(scores.values(), reverse=True)
    gap = (
        sorted_scores[0] - sorted_scores[1]
        if len(sorted_scores) > 1
        else sorted_scores[0]
    )
    confidence = min(1.0, max(0.3, gap / 3.0 + 0.5))

    # Attribution sensitivity
    sensitivity = _ATTRIBUTION_SENSITIVITY[best_intent]

    # Requires nation-authored sources?
    requires_nation_authored = sensitivity >= 0.8

    # Requires balanced attribution?
    requires_balanced = best_intent == QueryIntent.POLICY_COMPARISON

    result = QueryIntentResult(
        intent=best_intent,
        attribution_sensitivity=sensitivity,
        requires_nation_authored=requires_nation_authored,
        requires_balanced_attribution=requires_balanced,
        detected_countries=countries,
        confidence=confidence,
    )

    log.info(
        "query_intent: intent=%s sensitivity=%.1f countries=%s confidence=%.2f",
        best_intent.value,
        sensitivity,
        countries,
        confidence,
    )

    return result
