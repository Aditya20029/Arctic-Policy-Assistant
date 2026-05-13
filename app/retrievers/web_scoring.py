"""
Deterministic web result scoring.

Shared scoring function that replaces partition-based ranking (allowlisted-first,
then general) in exa_web.py.

Scores each result by:
  - Provider rank position (normalized)
  - Domain tier weight (from tiered allowlist)
  - Country match bonus (if country_filter provided)
  - Recency (if publish_date available; weight is caller-configurable)

Then applies a soft max-per-domain diversity cap and returns top N.

Consumes ``web_enrichment`` for all domain metadata — does NOT duplicate
domain knowledge.
"""

import logging
from dataclasses import dataclass
from datetime import datetime

from app.retrievers.web_enrichment import normalize_domain, domain_country

log = logging.getLogger(__name__)


@dataclass
class ScoredResult:
    """A web search result annotated with scoring detail."""

    url: str
    domain: str  # normalized via normalize_domain()
    raw_domain: str  # original netloc (for logging)
    score: float  # composite score
    rank_score: float
    tier_score: float
    country_score: float
    recency_score: float
    tier_name: str  # official_primary | trusted_secondary | unknown
    filtered_reason: str  # "" if included, else reason filtered


# Default weights — recency raised from 0.15 to 0.20 so that
# recent web sources are more competitive against older high-tier
# curated sources.  Tier weight reduced 0.40→0.35 to compensate.
_W_RANK = 0.30
_W_TIER = 0.35
_W_COUNTRY = 0.15
_W_RECENCY = 0.20


def _normalize_rank(position: int, total: int) -> float:
    """Normalize rank position to 0-1 (higher = better). Position is 0-indexed."""
    if total <= 1:
        return 1.0
    return 1.0 - (position / (total - 1))


def _recency_score(publish_date: str | None) -> float:
    """Score based on recency. More recent = higher. Returns 0.5 for unknown dates."""
    if not publish_date:
        return 0.5
    try:
        for fmt in (
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d",
            "%Y-%m-%dT%H:%M:%S.%fZ",
            "%Y-%m-%dT%H:%M:%SZ",
        ):
            try:
                dt = datetime.strptime(
                    publish_date[: min(len(publish_date), 19)], fmt[: min(len(fmt), 19)]
                )
                break
            except ValueError:
                continue
        else:
            return 0.5
        days_old = max(0, (datetime.now() - dt).days)
        # Decay: 1.0 today, ~0.5 at 1 year, ~0.33 at 2 years, ~0.17 at 5 years
        return max(0.1, 1.0 / (1.0 + days_old / 365.0))
    except Exception:
        return 0.5


def _country_match_score(
    domain: str,
    title: str,
    country_filter: list[str] | None,
) -> float:
    """Score whether this result matches the requested country filter."""
    if not country_filter:
        return 0.0

    from app.retrievers.country_normalization import normalize_country, country_in_text

    # Normalize filter countries for consistent comparison
    filter_canonical = {normalize_country(c) or c for c in country_filter}

    # Check domain → country from the shared registry
    dc = domain_country(domain)
    if dc:
        dc_canon = normalize_country(dc) or dc
        if dc_canon in filter_canonical:
            return 1.0

    # Word-boundary title scan (safe: "us" won't match "trust")
    if title:
        for country in country_filter:
            if country_in_text(country, title):
                return 0.5

    return 0.0


def score_web_results(
    results: list[dict],
    tiered_allowlist,
    country_filter: list[str] | None = None,
    top_n: int = 8,
    max_per_domain: int = 2,
    recency_weight: float = _W_RECENCY,
    scoring_diagnostics: dict | None = None,
) -> list[dict]:
    """Score, deduplicate, and rank web search results.

    Args:
        results: Each dict must have ``url``, ``title``, and optionally
                 ``published_date``. A ``_raw`` key carries the original
                 provider result object through unchanged.
        tiered_allowlist: ``TieredAllowlist`` from ``app.config``.
        country_filter: Country names to boost matching results.
        top_n: Maximum results to return.
        max_per_domain: Diversity cap per *normalized* domain.
            The top-scored ``official_primary`` result per domain is
            exempt from this cap (score-based, not rank-based).
        recency_weight: Weight for recency signal. Pass 0.0 for
            legal/treaty lookups where older primary text is desired.

    Returns:
        List of result dicts, sorted by score descending, capped at top_n.
        Each dict gains ``_web_score`` and ``_web_score_detail`` keys.
    """
    if not results:
        return []

    total = len(results)

    # Re-balance weights when recency_weight differs from default
    effective_rank_w = _W_RANK
    effective_tier_w = _W_TIER
    effective_country_w = _W_COUNTRY
    effective_recency_w = recency_weight

    # Normalize weights so they sum to 1.0
    w_sum = (
        effective_rank_w + effective_tier_w + effective_country_w + effective_recency_w
    )
    if w_sum > 0:
        effective_rank_w /= w_sum
        effective_tier_w /= w_sum
        effective_country_w /= w_sum
        effective_recency_w /= w_sum

    scored: list[ScoredResult] = []
    disallowed_count = 0

    for idx, r in enumerate(results):
        url = r.get("url", "")
        title = r.get("title", "")
        pub_date = r.get("published_date")

        try:
            from urllib.parse import urlparse

            raw_netloc = urlparse(url).netloc.lower()
        except Exception:
            raw_netloc = ""
        norm_domain = normalize_domain(raw_netloc)

        # Filter disallowed
        if tiered_allowlist.is_disallowed(raw_netloc) or tiered_allowlist.is_disallowed(
            norm_domain
        ):
            disallowed_count += 1
            continue

        rank_s = _normalize_rank(idx, total)
        tier_s = tiered_allowlist.weight_for_domain(norm_domain)
        tier_name = tiered_allowlist.tier_for_domain(norm_domain)
        country_s = _country_match_score(norm_domain, title, country_filter)
        recency_s = _recency_score(pub_date)

        composite = (
            effective_rank_w * rank_s
            + effective_tier_w * tier_s
            + effective_country_w * country_s
            + effective_recency_w * recency_s
        )

        scored.append(
            ScoredResult(
                url=url,
                domain=norm_domain,
                raw_domain=raw_netloc,
                score=composite,
                rank_score=rank_s,
                tier_score=tier_s,
                country_score=country_s,
                recency_score=recency_s,
                tier_name=tier_name,
                filtered_reason="",
            )
        )

    # Sort by composite score descending
    scored.sort(key=lambda x: -x.score)

    # Find top-scored official_primary result per domain (exempt from cap)
    best_official_per_domain: dict[str, float] = {}
    for sr in scored:
        if (
            sr.tier_name == "official_primary"
            and sr.domain not in best_official_per_domain
        ):
            best_official_per_domain[sr.domain] = sr.score

    # Build URL→result index for O(1) lookup (avoids O(n²) scan)
    url_to_result: dict[str, dict] = {
        r.get("url", ""): r for r in results if r.get("url")
    }

    # Apply soft max-per-domain diversity cap
    domain_counts: dict[str, int] = {}
    exempted_domains: set[str] = set()
    final: list[dict] = []
    capped_count = 0

    for sr in scored:
        count = domain_counts.get(sr.domain, 0)

        # The top-scored official_primary result per domain is "free" —
        # it doesn't consume a diversity slot, giving official domains
        # effectively max_per_domain + 1 results.
        # Only the first qualifying result per domain gets the exemption
        # (handles ties: scored is sorted descending, so first == best).
        is_top_official = (
            sr.tier_name == "official_primary"
            and sr.domain in best_official_per_domain
            and sr.score >= best_official_per_domain[sr.domain]
            and sr.domain not in exempted_domains
        )
        if is_top_official:
            exempted_domains.add(sr.domain)

        if count >= max_per_domain and not is_top_official:
            sr.filtered_reason = "diversity_capped"
            capped_count += 1
            continue

        if not is_top_official:
            domain_counts[sr.domain] = count + 1

        # Annotate original result dict with scoring details
        r = url_to_result.get(sr.url, {})
        r["_web_score"] = sr.score
        r["_web_score_detail"] = {
            "rank": round(sr.rank_score, 3),
            "tier": round(sr.tier_score, 3),
            "tier_name": sr.tier_name,
            "country": round(sr.country_score, 3),
            "recency": round(sr.recency_score, 3),
            "composite": round(sr.score, 4),
        }
        final.append(r)

        if len(final) >= top_n:
            break

    log.info(
        "web_scoring: %d candidates → %d scored → %d final (disallowed=%d, capped=%d)",
        total,
        len(scored),
        len(final),
        disallowed_count,
        capped_count,
    )

    if scoring_diagnostics is not None:
        capped_domains = {}
        for sr in scored:
            if sr.filtered_reason == "diversity_capped":
                capped_domains[sr.domain] = capped_domains.get(sr.domain, 0) + 1
        scoring_diagnostics.update(
            {
                "candidates": total,
                "disallowed": disallowed_count,
                "capped": capped_count,
                "capped_domains": capped_domains,
                "kept": len(final),
            }
        )

    return final
