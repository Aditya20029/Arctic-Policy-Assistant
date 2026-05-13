"""
Phase 1.6: Policy Timeline & Supersession Tracking (Runtime Logic)

Detects when evidence sources are stale (superseded by newer policy),
builds a timeline of policy evolution per country/domain, and flags
temporal issues for the report composer.

Key capabilities:
  - detect_supersession: identify when newer sources replace older ones
  - build_policy_timeline: chronological ordering of policy sources per country
  - flag_stale_evidence: mark sources whose policy_state is 'historical' or superseded
  - compute_recency_penalty: reduce confidence for stale sources in ranking
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

log = logging.getLogger(__name__)


@dataclass
class PolicyTimelineEntry:
    """One entry in a country's policy timeline."""

    source_id: str
    title: str
    effective_date: str | None = None  # ISO date string
    published_year: int | None = None
    policy_state: str = "unclear"  # current | historical | transitional | unclear
    supersedes_source_id: str | None = None
    superseded_by: str | None = None  # filled during timeline build
    domain: str = ""  # e.g. "Arctic", "maritime", "defense"
    is_current: bool = True


@dataclass
class PolicyTimeline:
    """Complete policy timeline for one country."""

    country: str
    entries: list[PolicyTimelineEntry] = field(default_factory=list)
    current_policy_source_ids: list[str] = field(default_factory=list)
    historical_source_ids: list[str] = field(default_factory=list)
    has_supersession: bool = False
    staleness_warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "country": self.country,
            "entries": [
                {
                    "source_id": e.source_id,
                    "title": e.title,
                    "effective_date": e.effective_date,
                    "published_year": e.published_year,
                    "policy_state": e.policy_state,
                    "supersedes_source_id": e.supersedes_source_id,
                    "superseded_by": e.superseded_by,
                    "domain": e.domain,
                    "is_current": e.is_current,
                }
                for e in self.entries
            ],
            "current_policy_source_ids": self.current_policy_source_ids,
            "historical_source_ids": self.historical_source_ids,
            "has_supersession": self.has_supersession,
            "staleness_warnings": self.staleness_warnings,
        }


# ── Supersession detection ──

_STRATEGY_YEAR_RE = re.compile(
    r"(?:strategy|policy|doctrine|plan|framework|roadmap)\s+(\d{4})", re.I
)
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def _extract_policy_year(source) -> int | None:
    """Extract the policy year from a source's effective_date, title, or published_year."""
    # 1. Explicit effective_date
    eff = getattr(source, "effective_date", None)
    if eff:
        try:
            return int(eff[:4])
        except (ValueError, TypeError):
            pass

    # 2. Title-based year (e.g., "Arctic Strategy 2024")
    title = getattr(source, "title", "") or ""
    m = _STRATEGY_YEAR_RE.search(title)
    if m:
        return int(m.group(1))

    # 3. Published year
    py = getattr(source, "published_year", None)
    if py:
        return py

    return None


def _extract_domain_from_title(title: str) -> str:
    """Extract a rough domain label from a source title."""
    title_lower = title.lower()
    if any(k in title_lower for k in ("arctic", "polar", "northern", "ice")):
        return "arctic"
    if any(k in title_lower for k in ("maritime", "naval", "sea", "ocean", "unclos")):
        return "maritime"
    if any(
        k in title_lower for k in ("defense", "defence", "military", "security", "nato")
    ):
        return "defense"
    if any(k in title_lower for k in ("foreign", "diplomacy", "international")):
        return "foreign_policy"
    if any(k in title_lower for k in ("energy", "oil", "gas", "resource")):
        return "energy"
    return "general"


def detect_supersession(sources: list) -> dict[str, str]:
    """Detect which sources are superseded by newer ones.

    Logic: For sources from the same publisher_country and domain,
    if a newer source explicitly lists supersedes_source_id, or if
    two strategy documents with different years exist for the same
    country+domain, the older one is considered superseded.

    Returns: dict mapping superseded_source_id → superseding_source_id.
    """
    supersession_map: dict[str, str] = {}

    # 1. Explicit supersession links
    for s in sources:
        supersedes = getattr(s, "supersedes_source_id", None)
        if supersedes:
            supersession_map[supersedes] = s.source_id

    # 2. Implicit supersession: same country + domain, newer replaces older
    # Group by (publisher_country, domain)
    from collections import defaultdict

    groups: dict[tuple[str, str], list] = defaultdict(list)

    for s in sources:
        country = (
            (
                getattr(s, "publisher_country", None)
                or getattr(s, "source_country", None)
                or ""
            )
            .strip()
            .lower()
        )
        if not country:
            continue

        title = getattr(s, "title", "") or ""
        domain = _extract_domain_from_title(title)
        year = _extract_policy_year(s)

        if year and domain:
            groups[(country, domain)].append((year, s.source_id))

    for (country, domain), entries in groups.items():
        if len(entries) < 2:
            continue

        # Sort by year descending
        entries.sort(key=lambda x: x[0], reverse=True)
        newest_year, newest_sid = entries[0]

        for year, sid in entries[1:]:
            if sid not in supersession_map and year < newest_year:
                supersession_map[sid] = newest_sid

    return supersession_map


def build_policy_timeline(
    country: str,
    sources: list,
    recency_threshold_years: int = 5,
) -> PolicyTimeline:
    """Build a chronological policy timeline for a single country.

    Filters sources relevant to this country and sorts by effective date/year.
    Marks sources as current/historical based on supersession and recency.
    """
    target = country.strip().lower()
    current_year = datetime.now().year
    relevant_sources = []

    for s in sources:
        # Check if source is about this country
        pub_country = (getattr(s, "publisher_country", None) or "").strip().lower()
        src_country = (getattr(s, "source_country", None) or "").strip().lower()
        subject_countries = getattr(s, "subject_countries", None) or ""
        subjects = {
            sc.strip().lower() for sc in subject_countries.split(",") if sc.strip()
        }

        is_relevant = (
            pub_country == target or src_country == target or target in subjects
        )
        if not is_relevant:
            continue

        # Only include primary evidence in timeline
        evidence_class = getattr(s, "evidence_class", None) or "secondary"
        if evidence_class != "primary":
            continue

        relevant_sources.append(s)

    # Detect supersession across all sources (not just country-filtered)
    supersession_map = detect_supersession(sources)

    # Build entries
    entries: list[PolicyTimelineEntry] = []
    for s in relevant_sources:
        year = _extract_policy_year(s)
        title = getattr(s, "title", "") or ""
        domain = _extract_domain_from_title(title)
        policy_state = getattr(s, "policy_state", None) or "unclear"
        effective_date = getattr(s, "effective_date", None)

        # Determine if current
        is_superseded = s.source_id in supersession_map
        is_stale = year and (current_year - year > recency_threshold_years)
        is_current = policy_state == "current" or (
            not is_superseded and not is_stale and policy_state != "historical"
        )

        if policy_state == "historical" or is_superseded:
            is_current = False

        entry = PolicyTimelineEntry(
            source_id=s.source_id,
            title=title,
            effective_date=effective_date,
            published_year=year,
            policy_state=policy_state
            if policy_state != "unclear"
            else ("historical" if not is_current else "current"),
            supersedes_source_id=getattr(s, "supersedes_source_id", None),
            superseded_by=supersession_map.get(s.source_id),
            domain=domain,
            is_current=is_current,
        )
        entries.append(entry)

    # Sort by year (oldest first)
    entries.sort(key=lambda e: e.published_year or 0)

    # Collect lists
    current_ids = [e.source_id for e in entries if e.is_current]
    historical_ids = [e.source_id for e in entries if not e.is_current]

    # Generate staleness warnings
    warnings = []
    if entries and not current_ids:
        newest_year = max((e.published_year or 0) for e in entries)
        if newest_year:
            warnings.append(
                f"All primary policy sources for {country} are from {newest_year} or earlier "
                f"({current_year - newest_year}+ years old). Current policy positions may have changed."
            )

    for e in entries:
        if e.superseded_by:
            warnings.append(
                f"Source '{e.title}' ({e.published_year}) has been superseded by a newer document."
            )

    timeline = PolicyTimeline(
        country=country,
        entries=entries,
        current_policy_source_ids=current_ids,
        historical_source_ids=historical_ids,
        has_supersession=bool(
            set(s.source_id for s in relevant_sources) & set(supersession_map.keys())
        ),
        staleness_warnings=warnings,
    )

    log.info(
        "policy_timeline: country=%s entries=%d current=%d historical=%d supersessions=%s",
        country,
        len(entries),
        len(current_ids),
        len(historical_ids),
        timeline.has_supersession,
    )

    return timeline


def build_policy_timelines_batch(
    countries: list[str],
    sources: list,
    recency_threshold_years: int = 5,
) -> dict[str, PolicyTimeline]:
    """Build policy timelines for multiple countries."""
    return {
        country: build_policy_timeline(country, sources, recency_threshold_years)
        for country in countries
    }


def compute_recency_penalty(source, recency_threshold_years: int = 5) -> float:
    """Compute a 0.0–1.0 penalty for stale sources.

    Returns 0.0 for current sources (no penalty) and up to 0.3 for very old sources.
    Used in ranking to downweight outdated policy documents.
    """
    year = _extract_policy_year(source)
    if not year:
        return 0.0  # No penalty if we can't determine age

    current_year = datetime.now().year
    age = current_year - year

    if age <= recency_threshold_years:
        return 0.0  # Within threshold

    # Linear penalty: 0.05 per year beyond threshold, capped at 0.3
    penalty = min(0.3, (age - recency_threshold_years) * 0.05)

    policy_state = getattr(source, "policy_state", None) or "unclear"
    if policy_state == "historical":
        penalty = min(0.3, penalty + 0.1)  # Extra penalty for explicitly historical

    return penalty


def enrich_evidence_with_timeline(
    evidence_chunks: list[dict],
    timelines: dict[str, PolicyTimeline],
) -> list[dict]:
    """Add timeline metadata to evidence chunks for the report composer.

    For each chunk, if its source_id appears in any timeline, adds:
    - _policy_state: current/historical
    - _is_superseded: bool
    - _superseded_by: source_id or None
    """
    # Build lookup
    state_map: dict[str, dict] = {}
    for country, tl in timelines.items():
        for entry in tl.entries:
            state_map[entry.source_id] = {
                "_policy_state": entry.policy_state,
                "_is_superseded": entry.superseded_by is not None,
                "_superseded_by": entry.superseded_by,
                "_timeline_country": country,
            }

    enriched = []
    for chunk in evidence_chunks:
        sid = chunk.get("source_id", "")
        if sid in state_map:
            chunk = {**chunk, **state_map[sid]}
        enriched.append(chunk)

    return enriched
