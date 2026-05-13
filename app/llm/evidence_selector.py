"""Role-based evidence selection for report composition.

Replaces generic top-k capping with role-aware shortlisting.
Each evidence chunk is classified into a role and given a budget:

  - legal_authority: Treaty text, statutes, binding instruments (tier 1A/1B)
  - policy_position: Official national strategies, directives (tier 1B/2)
  - contradiction:   Sources showing conflicting positions between countries
  - operational_fact: Factual claims about actions, events, geography
  - gap_indicator:    Evidence that reveals what's missing or uncertain

The selector ensures the composer receives a balanced, role-diverse evidence
set instead of just the top-N by retrieval score.
"""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Role classification ──

_LEGAL_PERSPECTIVES = frozenset({"official_primary"})
_POLICY_PERSPECTIVES = frozenset({"official_primary", "official_adjacent"})
_LEGAL_PUB_TYPES = frozenset({"parliament", "international_org", "government_ministry"})

# Keywords suggesting operational/factual content
_OPERATIONAL_KEYWORDS = frozenset(
    {
        "deploy",
        "transit",
        "passage",
        "patrol",
        "exercise",
        "incident",
        "vessel",
        "aircraft",
        "intercept",
        "maritime",
        "navigation",
        "route",
        "icebreaker",
        "coast guard",
        "port",
        "base",
        "infrastructure",
    }
)

# Keywords suggesting evidence gaps or missing information
_GAP_KEYWORDS = frozenset(
    {
        "unclear",
        "unknown",
        "insufficient",
        "no data",
        "lack of",
        "unresolved",
        "ambiguous",
        "no evidence",
        "not established",
        "remains to be seen",
        "further research",
        "no consensus",
        "disputed",
        "uncertain",
        "inconclusive",
    }
)


def classify_evidence_role(
    chunk: dict[str, Any],
    authority_tiers: dict[str, int] | None = None,
    authority_sub_tiers: dict[str, str] | None = None,
    conflict_countries: set[str] | None = None,
) -> str:
    """Classify an evidence chunk into a role for budget allocation.

    Returns one of: legal_authority, policy_position, contradiction,
    operational_fact, gap_indicator.
    """
    tiers = authority_tiers or {}
    sub_tiers = authority_sub_tiers or {}
    sid = chunk.get("source_id", "")
    perspective = chunk.get("source_perspective", "unknown")
    pub_type = chunk.get("publisher_type", "")
    pub_country = (chunk.get("publisher_country") or "").lower()
    text_lower = chunk.get("text", "").lower()
    sub_tier = sub_tiers.get(sid, "")
    tier = tiers.get(sid, 3)

    # 1. Legal authority: binding instruments
    if sub_tier in ("1A", "1B") and tier <= 1:
        return "legal_authority"
    if (
        perspective in _LEGAL_PERSPECTIVES
        and pub_type in _LEGAL_PUB_TYPES
        and tier <= 2
    ):
        return "legal_authority"

    # 2. Contradiction: chunk from a country that's in conflict with another
    if conflict_countries and pub_country in conflict_countries:
        # Check if text mentions the opposing position or dispute
        if any(
            kw in text_lower
            for kw in (
                "dispute",
                "reject",
                "oppose",
                "protest",
                "violation",
                "illegal",
                "contest",
                "claim",
            )
        ):
            return "contradiction"

    # 3. Policy position: official national strategies/directives
    if perspective in _POLICY_PERSPECTIVES and tier <= 2:
        return "policy_position"

    # 4. Gap indicator: evidence that highlights missing info or uncertainty
    if any(kw in text_lower for kw in _GAP_KEYWORDS):
        return "gap_indicator"

    # 5. Operational fact: specific actions, events, geography
    if any(kw in text_lower for kw in _OPERATIONAL_KEYWORDS):
        return "operational_fact"

    # 6. Default: operational_fact (most evidence is factual)
    return "operational_fact"


# ── Role budgets ──

# Budget allocation as fractions of total evidence slots.
# Sum > 1.0 because roles may not fill their quota; overflow goes to others.
_DEFAULT_BUDGETS: dict[str, float] = {
    "legal_authority": 0.30,  # ~7-8 of 25 slots
    "policy_position": 0.24,  # ~6 slots
    "contradiction": 0.16,  # ~4 slots
    "operational_fact": 0.24,  # ~6 slots
    "gap_indicator": 0.06,  # ~1-2 slots
}

_ROLE_PRIORITY = [
    "legal_authority",  # Most important: enables [LAW] findings
    "contradiction",  # Critical: prevents one-sided analysis
    "policy_position",  # Important: enables [POLICY] findings
    "operational_fact",  # Context: factual grounding
    "gap_indicator",  # Useful: explicit gap identification
]


def select_evidence(
    evidence_chunks: list[dict[str, Any]],
    max_evidence: int = 35,
    countries: list[str] | None = None,
    authority_tiers: dict[str, int] | None = None,
    authority_sub_tiers: dict[str, str] | None = None,
    conflict_countries: set[str] | None = None,
    budgets: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Select evidence chunks using role-based budgets with country balancing.

    Args:
        evidence_chunks: All available evidence chunks (pre-ranked by retrieval score).
        max_evidence: Maximum number of chunks to return.
        countries: Countries involved in the scenario (for balanced allocation).
        authority_tiers: source_id → authority_tier mapping.
        authority_sub_tiers: source_id → sub-tier mapping.
        conflict_countries: Set of countries with detected conflicts.
        budgets: Override role budget fractions.

    Returns:
        Selected evidence chunks, ordered by role priority then original rank.
    """
    # ── Score floor: exclude chunks with very weak retrieval scores ──
    # Tier 1A sources (treaty text) are exempt — they're authoritative regardless of score.
    _SCORE_FLOOR = 0.20
    _tiers = authority_sub_tiers or {}
    pre_floor = len(evidence_chunks)
    evidence_chunks = [
        c
        for c in evidence_chunks
        if c.get("hybrid_score", 1.0) >= _SCORE_FLOOR
        or _tiers.get(c.get("source_id", ""), "") in ("1A", "1B")
    ]
    if len(evidence_chunks) < pre_floor:
        logger.info(
            "evidence_selector: score floor %.2f removed %d weak chunks (tier 1A/1B exempt)",
            _SCORE_FLOOR,
            pre_floor - len(evidence_chunks),
        )

    if len(evidence_chunks) <= max_evidence:
        return evidence_chunks

    role_budgets = budgets or _DEFAULT_BUDGETS

    # Classify each chunk
    classified: dict[str, list[tuple[int, dict]]] = {
        role: [] for role in _ROLE_PRIORITY
    }
    for i, chunk in enumerate(evidence_chunks):
        role = classify_evidence_role(
            chunk,
            authority_tiers,
            authority_sub_tiers,
            conflict_countries,
        )
        if role in classified:
            classified[role].append((i, chunk))
        else:
            classified["operational_fact"].append((i, chunk))

    # Log role distribution
    role_counts = {role: len(items) for role, items in classified.items() if items}
    logger.info(
        "evidence_selector: role distribution=%s (total=%d, budget=%d)",
        role_counts,
        len(evidence_chunks),
        max_evidence,
    )

    # Allocate budget per role
    selected_indices: set[int] = set()
    selected: list[tuple[int, dict, str]] = []  # (original_idx, chunk, role)

    for role in _ROLE_PRIORITY:
        budget = max(1, int(max_evidence * role_budgets.get(role, 0.1)))
        candidates = classified[role]

        # Country-balanced selection within each role
        if countries and len(countries) >= 2:
            per_country = max(1, budget // len(countries))
            by_country: dict[str, list[tuple[int, dict]]] = {}
            unmatched: list[tuple[int, dict]] = []

            # Pre-compile word-boundary patterns for country matching in text
            _country_patterns = {
                c: re.compile(r"\b" + re.escape(c.lower()) + r"\b") for c in countries
            }

            for idx, chunk in candidates:
                if idx in selected_indices:
                    continue
                pc = (chunk.get("publisher_country") or "").lower()
                text_lower_val = chunk.get("text", "").lower()
                matched = False
                for c in countries:
                    if c.lower() == pc or _country_patterns[c].search(text_lower_val):
                        by_country.setdefault(c, []).append((idx, chunk))
                        matched = True
                        break
                if not matched:
                    unmatched.append((idx, chunk))

            # Take per_country from each country
            role_selected = 0
            for c in countries:
                for idx, chunk in by_country.get(c, [])[:per_country]:
                    if idx not in selected_indices and role_selected < budget:
                        selected.append((idx, chunk, role))
                        selected_indices.add(idx)
                        role_selected += 1

            # Fill remaining budget from unmatched
            for idx, chunk in unmatched:
                if idx not in selected_indices and role_selected < budget:
                    selected.append((idx, chunk, role))
                    selected_indices.add(idx)
                    role_selected += 1
        else:
            # No country balancing needed
            count = 0
            for idx, chunk in candidates:
                if idx not in selected_indices and count < budget:
                    selected.append((idx, chunk, role))
                    selected_indices.add(idx)
                    count += 1

    # Fill any remaining slots with top-ranked unused chunks (preserve retrieval order)
    for i, chunk in enumerate(evidence_chunks):
        if i not in selected_indices and len(selected) < max_evidence:
            role = classify_evidence_role(
                chunk,
                authority_tiers,
                authority_sub_tiers,
                conflict_countries,
            )
            selected.append((i, chunk, role))
            selected_indices.add(i)

    # Sort by role priority, then by original rank within each role
    role_order = {r: i for i, r in enumerate(_ROLE_PRIORITY)}
    selected.sort(key=lambda x: (role_order.get(x[2], 99), x[0]))

    result = [chunk for _, chunk, _ in selected[:max_evidence]]

    # Tag each chunk with its evidence role (used by composer for section grouping)
    for i, (_, chunk, role) in enumerate(selected[:max_evidence]):
        result[i]["evidence_role"] = role

    # ── Web source reservation ──
    # Guarantee at least _MIN_WEB_CHUNKS web sources reach the composer.
    # Web sources provide current policy, recent events, and fresh perspectives
    # that curated DB (which dominates by rerank score) may lack.
    _MIN_WEB_CHUNKS = 8
    _web_in_result = sum(1 for c in result if (c.get("source_id", "").startswith("W")))
    if _web_in_result < _MIN_WEB_CHUNKS:
        # Find web chunks not yet selected
        _web_candidates = [
            (i, c)
            for i, c in enumerate(evidence_chunks)
            if c.get("source_id", "").startswith("W") and i not in selected_indices
        ]
        _slots_needed = _MIN_WEB_CHUNKS - _web_in_result
        if _web_candidates and result:
            # Replace lowest-priority chunks (last items = overflow fill) with web chunks
            _replaced = 0
            for _wi, (_wc_idx, _wc) in enumerate(_web_candidates[:_slots_needed]):
                # Replace from the end of the list (lowest priority)
                _replace_pos = len(result) - 1 - _replaced
                if _replace_pos >= 0:
                    _wc["evidence_role"] = classify_evidence_role(
                        _wc,
                        authority_tiers,
                        authority_sub_tiers,
                        conflict_countries,
                    )
                    result[_replace_pos] = _wc
                    _replaced += 1
            if _replaced:
                logger.info(
                    "evidence_selector: reserved %d web source slot(s) (had %d, target %d)",
                    _replaced,
                    _web_in_result,
                    _MIN_WEB_CHUNKS,
                )

    # ── Hard legal authority floor ──
    # Guarantee at least 30% of selected chunks are legal_authority when available.
    # Prevents policy volume from drowning out treaty text.
    _MIN_LEGAL_RATIO = 0.30
    _legal_in_result = sum(1 for c in result if c.get("evidence_role") == "legal_authority")
    _min_legal = int(len(result) * _MIN_LEGAL_RATIO)
    if _legal_in_result < _min_legal:
        _legal_candidates = [
            (i, c)
            for i, c in enumerate(evidence_chunks)
            if i not in selected_indices
            and classify_evidence_role(c, authority_tiers, authority_sub_tiers, conflict_countries) == "legal_authority"
        ]
        _slots_needed = _min_legal - _legal_in_result
        _replaced = 0
        for _li, (_lc_idx, _lc) in enumerate(_legal_candidates[:_slots_needed]):
            # Replace lowest-priority non-legal chunks from the end
            for _rp in range(len(result) - 1, -1, -1):
                if result[_rp].get("evidence_role") not in ("legal_authority", "contradiction"):
                    _lc["evidence_role"] = "legal_authority"
                    result[_rp] = _lc
                    _replaced += 1
                    break
        if _replaced:
            logger.info(
                "evidence_selector: legal floor — replaced %d chunks to reach %d/%d legal authority minimum",
                _replaced,
                _legal_in_result + _replaced,
                len(result),
            )

    # Log final selection
    final_roles = {}
    _final_web = 0
    for c in result:
        r = c.get("evidence_role", "?")
        final_roles[r] = final_roles.get(r, 0) + 1
        if c.get("source_id", "").startswith("W"):
            _final_web += 1
    logger.info(
        "evidence_selector: selected=%s web=%d (total=%d)",
        final_roles,
        _final_web,
        len(result),
    )

    return result
