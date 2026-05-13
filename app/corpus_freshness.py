"""
Automated Corpus Freshness Monitor.

Scans the sources table for stale documents, computes freshness metrics,
and provides an API-ready report of which sources need updating.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime

from app.config import CURATED_DB_PATH

log = logging.getLogger(__name__)

# ── Freshness thresholds (days) ──────────────────────────────────────
# Defaults assume Arctic policy work where 1y is "current". Override per
# domain via env (e.g. fast-moving sanctions corpus might want 90/180/365).
import os as _os


def _tier_env(name: str, default: int) -> int:
    raw = _os.getenv(name)
    if raw is None:
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except ValueError:
        return default


FRESHNESS_TIERS = {
    "current": _tier_env("FRESHNESS_CURRENT_DAYS", 365),  # < 1 year
    "aging": _tier_env("FRESHNESS_AGING_DAYS", 365 * 3),  # 1-3 years
    "stale": _tier_env("FRESHNESS_STALE_DAYS", 365 * 7),  # 3-7 years
    "outdated": _tier_env("FRESHNESS_OUTDATED_DAYS", 365 * 100),  # > 7 years
}

# Check frequency: how often we should re-verify a source hasn't changed
CHECK_INTERVAL_DAYS = _tier_env("FRESHNESS_CHECK_INTERVAL_DAYS", 90)


@dataclass
class SourceFreshness:
    """Freshness status for a single source."""

    source_id: str
    title: str
    country: str
    tier: str
    doc_type: str | None
    instrument: str | None
    published_year: int | None
    fetched_at: str | None
    last_checked: str | None
    content_hash: str | None
    canonical_url: str | None
    days_since_publish: int | None
    days_since_check: int | None
    freshness: str  # current, aging, stale, outdated, unknown
    needs_recheck: bool  # True if last_checked > CHECK_INTERVAL_DAYS ago
    authority_tier: int

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "country": self.country,
            "tier": self.tier,
            "doc_type": self.doc_type,
            "instrument": self.instrument,
            "published_year": self.published_year,
            "fetched_at": self.fetched_at,
            "last_checked": self.last_checked,
            "canonical_url": self.canonical_url,
            "days_since_publish": self.days_since_publish,
            "days_since_check": self.days_since_check,
            "freshness": self.freshness,
            "needs_recheck": self.needs_recheck,
            "authority_tier": self.authority_tier,
        }


@dataclass
class FreshnessReport:
    """Aggregated corpus freshness report."""

    total_sources: int = 0
    by_freshness: dict = field(default_factory=dict)
    by_country: dict = field(default_factory=dict)
    by_tier: dict = field(default_factory=dict)
    needs_recheck: int = 0
    stale_sources: list[SourceFreshness] = field(default_factory=list)
    freshness_score: float = 1.0  # 0=all outdated, 1=all current
    checked_at: str = ""

    def to_dict(self) -> dict:
        return {
            "total_sources": self.total_sources,
            "by_freshness": self.by_freshness,
            "by_country": self.by_country,
            "by_tier": self.by_tier,
            "needs_recheck": self.needs_recheck,
            "stale_sources": [s.to_dict() for s in self.stale_sources],
            "freshness_score": round(self.freshness_score, 3),
            "checked_at": self.checked_at,
        }


# ── Core logic ───────────────────────────────────────────────────────


def _classify_freshness(days: int | None) -> str:
    """Classify a source by age in days."""
    if days is None:
        return "unknown"
    if days < FRESHNESS_TIERS["current"]:
        return "current"
    elif days < FRESHNESS_TIERS["aging"]:
        return "aging"
    elif days < FRESHNESS_TIERS["stale"]:
        return "stale"
    else:
        return "outdated"


def _parse_date(s: str | None) -> datetime | None:
    """Try multiple date formats."""
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y"):
        try:
            return datetime.strptime(str(s)[:19], fmt)
        except ValueError:
            continue
    return None


def scan_corpus_freshness(db_path: str | None = None) -> FreshnessReport:
    """Scan the corpus and compute freshness for every source.

    Returns a FreshnessReport with per-source details and aggregate metrics.
    """
    db_path = db_path or CURATED_DB_PATH
    report = FreshnessReport(checked_at=datetime.now().isoformat()[:19])

    if not os.path.exists(db_path):
        log.warning("corpus_freshness: DB not found at %s", db_path)
        return report

    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)
    except Exception as e:
        log.warning("corpus_freshness: DB connection failed: %s", e)
        return report

    now = datetime.now()

    try:
        rows = con.execute(
            """SELECT source_id, title, canonical_url, tier, fetched_at,
                      country, content_hash, last_checked, doc_type,
                      instrument, authority_tier, published_year
               FROM sources"""
        ).fetchall()
    except Exception as e:
        log.warning("corpus_freshness: query failed: %s", e)
        return report

    report.total_sources = len(rows)
    freshness_weights = {
        "current": 1.0,
        "aging": 0.7,
        "stale": 0.3,
        "outdated": 0.1,
        "unknown": 0.5,
    }
    weight_sum = 0.0
    weight_count = 0

    for row in rows:
        source_id = row["source_id"]
        published_year = row["published_year"]

        # Compute days since publication
        days_since_publish = None
        if published_year:
            try:
                published_year = int(published_year)
                pub_date = datetime(published_year, 7, 1)  # mid-year estimate
            except (ValueError, TypeError):
                published_year = None
                pub_date = None
            if pub_date:
                days_since_publish = (now - pub_date).days
        elif row["fetched_at"]:
            fetched = _parse_date(row["fetched_at"])
            if fetched:
                days_since_publish = (now - fetched).days

        # Compute days since last check
        days_since_check = None
        checked = _parse_date(row["last_checked"])
        if checked:
            days_since_check = (now - checked).days

        freshness = _classify_freshness(days_since_publish)
        needs_recheck = (
            days_since_check is None or days_since_check > CHECK_INTERVAL_DAYS
        )

        sf = SourceFreshness(
            source_id=source_id,
            title=row["title"] or "",
            country=row["country"] or "unknown",
            tier=row["tier"] or "unknown",
            doc_type=row["doc_type"],
            instrument=row["instrument"],
            published_year=published_year,
            fetched_at=row["fetched_at"],
            last_checked=row["last_checked"],
            content_hash=row["content_hash"],
            canonical_url=row["canonical_url"],
            days_since_publish=days_since_publish,
            days_since_check=days_since_check,
            freshness=freshness,
            needs_recheck=needs_recheck,
            authority_tier=row["authority_tier"]
            if row["authority_tier"] is not None
            else 3,
        )

        # Aggregate
        report.by_freshness[freshness] = report.by_freshness.get(freshness, 0) + 1

        country = sf.country
        if country not in report.by_country:
            report.by_country[country] = {
                "current": 0,
                "aging": 0,
                "stale": 0,
                "outdated": 0,
                "unknown": 0,
                "total": 0,
            }
        report.by_country[country][freshness] = (
            report.by_country[country].get(freshness, 0) + 1
        )
        report.by_country[country]["total"] += 1

        tier = sf.tier
        if tier not in report.by_tier:
            report.by_tier[tier] = {
                "current": 0,
                "aging": 0,
                "stale": 0,
                "outdated": 0,
                "unknown": 0,
                "total": 0,
            }
        report.by_tier[tier][freshness] = report.by_tier[tier].get(freshness, 0) + 1
        report.by_tier[tier]["total"] += 1

        if needs_recheck:
            report.needs_recheck += 1

        if freshness in ("stale", "outdated"):
            report.stale_sources.append(sf)

        weight_sum += freshness_weights.get(freshness, 0.5)
        weight_count += 1

    if weight_count > 0:
        report.freshness_score = weight_sum / weight_count

    # Sort stale sources by priority (authority_tier ASC = most important first, then oldest)
    report.stale_sources.sort(
        key=lambda s: (s.authority_tier, -(s.days_since_publish or 0))
    )

    log.info(
        "corpus_freshness: %d sources scanned, score=%.2f, stale=%d, recheck=%d",
        report.total_sources,
        report.freshness_score,
        len(report.stale_sources),
        report.needs_recheck,
    )

    return report


def mark_source_checked(source_id: str, db_path: str | None = None) -> bool:
    """Update last_checked timestamp for a source after re-verification."""
    db_path = db_path or CURATED_DB_PATH
    if not os.path.exists(db_path):
        return False
    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)
        now_str = datetime.now().isoformat()[:19]
        cur = con.execute(
            "UPDATE sources SET last_checked = ? WHERE source_id = ?",
            (now_str, source_id),
        )
        con.commit()
        return cur.rowcount > 0
    except Exception as e:
        log.warning("corpus_freshness: mark_checked failed for %s: %s", source_id, e)
        return False


def mark_source_updated(
    source_id: str, new_hash: str | None = None, db_path: str | None = None
) -> bool:
    """Update both last_checked and content_hash after re-ingestion."""
    db_path = db_path or CURATED_DB_PATH
    if not os.path.exists(db_path):
        return False
    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)
        now_str = datetime.now().isoformat()[:19]
        if new_hash:
            cur = con.execute(
                "UPDATE sources SET last_checked = ?, content_hash = ? WHERE source_id = ?",
                (now_str, new_hash, source_id),
            )
        else:
            cur = con.execute(
                "UPDATE sources SET last_checked = ? WHERE source_id = ?",
                (now_str, source_id),
            )
        con.commit()
        return cur.rowcount > 0
    except Exception as e:
        log.warning("corpus_freshness: mark_updated failed for %s: %s", source_id, e)
        return False
