"""
Source quality weighting: score evidence from official/authoritative sources
higher than random web pages. Applied during evidence ranking before evaluation.

Phase 1.1 upgrade: now uses publisher_type, evidence_class, nation_position_strength,
and policy_expression_type for richer quality scoring.
"""

import re
from urllib.parse import urlparse

# Domain patterns ranked by authority tier
_TIER1_PATTERNS = [
    # Government domains
    r"\.gov$",
    r"\.gov\.\w+$",
    r"\.mil$",
    # International organizations
    r"imo\.org$",
    r"un\.org$",
    r"nato\.int$",
    r"arcticcouncil\.org$",
    r"arctic-council\.org$",
    r"iho\.int$",
    # Nordic government
    r"regjeringen\.no$",
    r"stortinget\.no$",
    r"samediggi\.no$",
    r"government\.se$",
    r"riksdagen\.se$",
    r"government\.no$",
    r"norden\.org$",
    r"valtioneuvosto\.fi$",
    r"government\.is$",
    # Russian government (primary policy sources — must be Tier 1 not default 0.4)
    r"kremlin\.ru$",
    r"mid\.ru$",
    r"mnr\.gov\.ru$",
    r"arctic\.gov\.ru$",
    r"government\.ru$",
    r"mil\.ru$",
    r"minpromtorg\.gov\.ru$",
    # Canadian federal government
    r"gc\.ca$",
    r"canada\.ca$",
    # Research institutions
    r"npolar\.no$",
    r"fni\.no$",
    r"nupi\.no$",
    r"sipri\.org$",
]

_TIER2_PATTERNS = [
    # Major policy think tanks and research
    r"csis\.org$",
    r"rand\.org$",
    r"brookings\.edu$",
    r"cfr\.org$",
    r"chathamhouse\.org$",
    r"thearcticinstitute\.org$",
    r"highnorthnews\.com$",
    # Academic
    r"\.edu$",
    r"\.ac\.\w+$",
    # News of record
    r"reuters\.com$",
    r"bbc\.co\.uk$",
    r"bbc\.com$",
]

_TIER1_RE = [re.compile(p) for p in _TIER1_PATTERNS]
_TIER2_RE = [re.compile(p) for p in _TIER2_PATTERNS]


def score_source_quality(url: str) -> float:
    """
    Score a URL's authority/quality on a 0.0-1.0 scale.
    - Tier 1 (government, intl orgs): 1.0
    - Tier 2 (think tanks, academic, major news): 0.7
    - Curated (already in DB): 0.9
    - General web: 0.4
    """
    if not url:
        return 0.4

    try:
        domain = urlparse(url).netloc.lower()
    except Exception:
        return 0.4

    for pattern in _TIER1_RE:
        if pattern.search(domain):
            return 1.0

    for pattern in _TIER2_RE:
        if pattern.search(domain):
            return 0.7

    return 0.4


# ── Phase 1.1: Policy attribution quality scoring ──

# Boost by nation_position_strength (additive, small — for policy-sensitive queries)
_POSITION_STRENGTH_BOOST: dict[str, float] = {
    "direct": 0.10,
    "strong_indirect": 0.06,
    "weak_indirect": 0.02,
    "interpretive": 0.0,
    "speculative": -0.05,
    "unknown": 0.0,
}

# Boost by evidence_class
_EVIDENCE_CLASS_BOOST: dict[str, float] = {
    "primary": 0.05,
    "secondary": 0.0,
}

# Boost by authority sub-tier (Phase 5: tier-aware retrieval)
_SUB_TIER_BOOST: dict[str, float] = {
    "1A": 0.08,   # binding/formal authority (treaty, statute, strategy)
    "1B": 0.03,   # official but non-binding (press release, fact sheet)
    "2": 0.0,     # think tank / academic
    "3": -0.02,   # generic web
}

# Boost by publisher_type
_PUBLISHER_TYPE_BOOST: dict[str, float] = {
    "government_ministry": 0.05,
    "military": 0.04,
    "parliament": 0.04,
    "io": 0.03,
    "think_tank": 0.0,
    "academic": 0.0,
    "media": -0.02,
    "opinion": -0.05,
    "ngo": 0.0,
    "unknown": 0.0,
}


def score_source_quality_extended(source) -> float:
    """Extended quality scoring using Phase 1.1 metadata fields.

    Combines URL-based domain tier with publisher_type, evidence_class,
    and nation_position_strength for a richer quality signal.
    """
    url = getattr(source, "canonical_url", "") or ""
    tier = getattr(source, "tier", "web")
    perspective = getattr(source, "source_perspective", None) or ""

    # Base score from domain/tier
    if tier == "curated":
        base = 0.9
    else:
        base = score_source_quality(url)

    # Perspective boost (original)
    if perspective == "official_primary":
        base = min(1.0, base + 0.05)
    elif perspective == "official_adjacent":
        base = min(1.0, base + 0.02)

    # Phase 1.1 boosts
    position_strength = getattr(source, "nation_position_strength", None) or "unknown"
    evidence_class = getattr(source, "evidence_class", None) or "secondary"
    publisher_type = getattr(source, "publisher_type", None) or "unknown"

    base += _POSITION_STRENGTH_BOOST.get(position_strength, 0.0)
    base += _EVIDENCE_CLASS_BOOST.get(evidence_class, 0.0)
    base += _PUBLISHER_TYPE_BOOST.get(publisher_type, 0.0)

    # Authority sub-tier boost (Phase 5)
    sub_tier = getattr(source, "authority_sub_tier", None)
    if sub_tier:
        base += _SUB_TIER_BOOST.get(sub_tier, 0.0)

    return max(0.0, min(1.0, base))


def boost_evidence_by_source_quality(
    evidence_chunks: list[dict],
    sources: list,
) -> list[dict]:
    """
    Reorder evidence chunks by source quality score.
    Authoritative sources float to the top.
    Returns reordered list (does not mutate input).

    Phase 1.1: Uses extended quality scoring with publisher metadata.
    """
    # Build source_id -> quality score map
    quality_map = {}
    for s in sources:
        sid = getattr(s, "source_id", "") or ""
        quality_map[sid] = score_source_quality_extended(s)

    # Sort chunks: higher quality sources first, preserve relative order within same quality
    scored = []
    for i, chunk in enumerate(evidence_chunks):
        sid = chunk.get("source_id", "")
        quality = quality_map.get(sid, 0.4)
        scored.append((quality, i, chunk))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item[2] for item in scored]


def compute_policy_attribution_score(
    source,
    target_country: str | None = None,
) -> float:
    """Compute a 0.0–1.0 score for policy attribution quality.

    Higher scores mean the source is more suitable for attributing
    a nation's official policy position.

    Used by the policy attribution gate and the composer wording controls.
    """
    getattr(source, "source_perspective", None) or "unknown"
    position_strength = getattr(source, "nation_position_strength", None) or "unknown"
    evidence_class = getattr(source, "evidence_class", None) or "secondary"
    publisher_country = getattr(source, "publisher_country", None) or ""
    getattr(source, "publisher_type", None) or "unknown"
    source_country = getattr(source, "source_country", None) or ""
    confidence = getattr(source, "nation_position_confidence", None)

    # If we have a pre-computed confidence, weight it heavily
    if confidence is not None and confidence > 0:
        base = confidence
    else:
        # Derive from signals
        _STRENGTH_SCORES = {
            "direct": 0.95,
            "strong_indirect": 0.75,
            "weak_indirect": 0.50,
            "interpretive": 0.30,
            "speculative": 0.10,
            "unknown": 0.05,
        }
        base = _STRENGTH_SCORES.get(position_strength, 0.05)

    # Country match bonus
    if target_country:
        target = target_country.strip().lower()
        pub_match = publisher_country.strip().lower() == target
        src_match = source_country.strip().lower() == target
        if pub_match:
            base = min(1.0, base + 0.10)
        elif src_match:
            base = min(1.0, base + 0.05)

    # Primary evidence bonus
    if evidence_class == "primary":
        base = min(1.0, base + 0.05)

    return max(0.0, min(1.0, base))
