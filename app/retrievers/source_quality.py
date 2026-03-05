"""
Source quality weighting: score evidence from official/authoritative sources
higher than random web pages. Applied during evidence ranking before evaluation.
"""
import re
from urllib.parse import urlparse

# Domain patterns ranked by authority tier
_TIER1_PATTERNS = [
    # Government domains
    r"\.gov$", r"\.gov\.\w+$", r"\.mil$",
    # International organizations
    r"imo\.org$", r"un\.org$", r"nato\.int$", r"arcticcouncil\.org$",
    r"arctic-council\.org$", r"iho\.int$",
    # Nordic government
    r"regjeringen\.no$", r"stortinget\.no$", r"samediggi\.no$",
    r"government\.se$", r"riksdagen\.se$",
    r"government\.no$", r"norden\.org$",
    r"valtioneuvosto\.fi$", r"government\.is$",
    # Russian government (primary policy sources — must be Tier 1 not default 0.4)
    r"kremlin\.ru$", r"mid\.ru$", r"mnr\.gov\.ru$", r"arctic\.gov\.ru$",
    r"government\.ru$", r"mil\.ru$", r"minpromtorg\.gov\.ru$",
    # Canadian federal government
    r"gc\.ca$", r"canada\.ca$",
    # Research institutions
    r"npolar\.no$", r"fni\.no$", r"nupi\.no$", r"sipri\.org$",
]

_TIER2_PATTERNS = [
    # Major policy think tanks and research
    r"csis\.org$", r"rand\.org$", r"brookings\.edu$",
    r"cfr\.org$", r"chathamhouse\.org$",
    r"thearcticinstitute\.org$", r"highnorthnews\.com$",
    # Academic
    r"\.edu$", r"\.ac\.\w+$",
    # News of record
    r"reuters\.com$", r"bbc\.co\.uk$", r"bbc\.com$",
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


def boost_evidence_by_source_quality(
    evidence_chunks: list[dict],
    sources: list,
) -> list[dict]:
    """
    Reorder evidence chunks by source quality score.
    Authoritative sources float to the top.
    Returns reordered list (does not mutate input).
    """
    # Build source_id -> quality score map
    quality_map = {}
    for s in sources:
        url = getattr(s, "canonical_url", "") or ""
        sid = getattr(s, "source_id", "") or ""
        tier = getattr(s, "tier", "web")

        perspective = getattr(s, "source_perspective", None) or ""

        if tier == "curated":
            base = 0.9
        else:
            base = score_source_quality(url)

        # Perspective tie-breaker (additive, small — keeps diversity intact)
        if perspective == "official_primary":
            base = min(1.0, base + 0.05)
        elif perspective == "official_adjacent":
            base = min(1.0, base + 0.02)

        quality_map[sid] = base

    # Sort chunks: higher quality sources first, preserve relative order within same quality
    scored = []
    for i, chunk in enumerate(evidence_chunks):
        sid = chunk.get("source_id", "")
        quality = quality_map.get(sid, 0.4)
        scored.append((quality, i, chunk))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item[2] for item in scored]
