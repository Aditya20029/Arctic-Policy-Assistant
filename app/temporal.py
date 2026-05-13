"""
Temporal Intelligence Layer.

Extracts date references from scenario text, computes evidence staleness,
and builds structured event timelines for temporal-aware analysis.
"""

from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

# ── Date extraction patterns ─────────────────────────────────────────

_MONTH_NAMES = (
    "january|february|march|april|may|june|july|august|september|"
    "october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec"
)

# "January 2024", "March 15, 2024", "2024-03-15", "15 March 2024"
_DATE_PATTERNS = [
    re.compile(
        rf"\b(\d{{1,2}})\s+({_MONTH_NAMES})\s+(\d{{4}})\b", re.I
    ),  # 15 March 2024
    re.compile(
        rf"\b({_MONTH_NAMES})\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.I
    ),  # March 15, 2024
    re.compile(rf"\b({_MONTH_NAMES})\s+(\d{{4}})\b", re.I),  # March 2024
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),  # 2024-03-15
    re.compile(
        r"(?<![$€£¥#§])(?<!\d)\b(\d{4})\b(?![.]\d)"
    ),  # bare year; exclude currency ($2024M), section refs
]

# Relative time references
_RELATIVE_PATTERNS = [
    (re.compile(r"\b(last|past)\s+(week|month|year|quarter)\b", re.I), "relative_past"),
    (
        re.compile(r"\b(next|upcoming|coming)\s+(week|month|year|quarter)\b", re.I),
        "relative_future",
    ),
    (re.compile(r"\b(recently|recent)\b", re.I), "relative_recent"),
    (re.compile(r"\b(currently|ongoing|now)\b", re.I), "relative_present"),
]

_MONTH_MAP = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


@dataclass
class DateReference:
    """A date extracted from text."""

    text: str  # original matched text
    date: datetime  # parsed datetime (day=1 if only month/year)
    precision: str  # "day", "month", "year"
    source: str  # "scenario", "evidence", "source_metadata"

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "date": self.date.isoformat()[:10],
            "precision": self.precision,
            "source": self.source,
        }


@dataclass
class TemporalContext:
    """Temporal analysis result for a scenario."""

    scenario_dates: list[DateReference] = field(default_factory=list)
    evidence_dates: list[DateReference] = field(default_factory=list)
    staleness_warnings: list[dict] = field(default_factory=list)
    timeline: list[dict] = field(default_factory=list)
    temporal_range: dict = field(default_factory=dict)
    recency_score: float = 1.0  # 0=all stale, 1=all fresh

    def to_dict(self) -> dict:
        return {
            "scenario_dates": [d.to_dict() for d in self.scenario_dates],
            "evidence_dates": [d.to_dict() for d in self.evidence_dates],
            "staleness_warnings": self.staleness_warnings,
            "timeline": self.timeline,
            "temporal_range": self.temporal_range,
            "recency_score": round(self.recency_score, 3),
        }


# ── Date extraction ──────────────────────────────────────────────────


def extract_dates(text: str, source: str = "scenario") -> list[DateReference]:
    """Extract date references from text. Returns deduplicated list sorted by date."""
    refs: list[DateReference] = []
    seen: set[str] = set()

    # Pattern 1: "15 March 2024"
    for m in _DATE_PATTERNS[0].finditer(text):
        day, month_str, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
        month = _MONTH_MAP.get(month_str[:3], 1)
        try:
            max_day = calendar.monthrange(year, month)[1]
            dt = datetime(year, month, min(day, max_day))
            key = dt.isoformat()[:10]
            if key not in seen:
                seen.add(key)
                refs.append(DateReference(m.group(0), dt, "day", source))
        except ValueError:
            pass

    # Pattern 2: "March 15, 2024"
    for m in _DATE_PATTERNS[1].finditer(text):
        month_str, day, year = m.group(1).lower(), int(m.group(2)), int(m.group(3))
        month = _MONTH_MAP.get(month_str[:3], 1)
        try:
            max_day = calendar.monthrange(year, month)[1]
            dt = datetime(year, month, min(day, max_day))
            key = dt.isoformat()[:10]
            if key not in seen:
                seen.add(key)
                refs.append(DateReference(m.group(0), dt, "day", source))
        except ValueError:
            pass

    # Pattern 3: "March 2024"
    for m in _DATE_PATTERNS[2].finditer(text):
        month_str, year = m.group(1).lower(), int(m.group(2))
        month = _MONTH_MAP.get(month_str[:3], 1)
        try:
            dt = datetime(year, month, 1)
            key = f"{year}-{month:02d}"
            if key not in seen:
                seen.add(key)
                refs.append(DateReference(m.group(0), dt, "month", source))
        except ValueError:
            pass

    # Pattern 4: "2024-03-15"
    for m in _DATE_PATTERNS[3].finditer(text):
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            key = dt.isoformat()[:10]
            if key not in seen:
                seen.add(key)
                refs.append(DateReference(m.group(0), dt, "day", source))
        except ValueError:
            pass

    # Pattern 5: bare year "2024" (only 1950-2099, avoid matching port numbers etc.)
    for m in _DATE_PATTERNS[4].finditer(text):
        year = int(m.group(1))
        if 1950 <= year <= 2099:
            key = str(year)
            if key not in seen:
                seen.add(key)
                refs.append(
                    DateReference(m.group(0), datetime(year, 1, 1), "year", source)
                )

    refs.sort(key=lambda r: r.date)
    return refs


def extract_relative_time(text: str) -> list[dict]:
    """Extract relative time references like 'last month', 'recently'."""
    results = []
    for pattern, kind in _RELATIVE_PATTERNS:
        for m in pattern.finditer(text):
            results.append({"text": m.group(0), "type": kind})
    return results


# ── Evidence staleness ───────────────────────────────────────────────

_STALENESS_THRESHOLDS = {
    "fresh": 365,  # < 1 year
    "aging": 365 * 3,  # 1-3 years
    "stale": 365 * 7,  # 3-7 years
    "very_stale": 365 * 100,  # > 7 years
}


def _is_durable_legal_instrument(src: dict[str, Any]) -> bool:
    """Detect sources that are established legal instruments (treaties, conventions,
    regulations, executive orders) which remain authoritative regardless of age.

    JAG officers interpret these instruments based on their text, not their age.
    UNCLOS (1982), the Svalbard Treaty (1920), and similar instruments are *current
    binding law* — penalizing them for being "old" conflates publication date with
    legal validity.
    """
    # authority_tier 1 = primary legal authority (treaties, statutes, regulations)
    tier = src.get("authority_tier")
    if isinstance(tier, (int, float)) and tier <= 1:
        return True

    # Has a named instrument (e.g., "UNCLOS", "Svalbard Treaty")
    instrument = src.get("instrument")
    if instrument and str(instrument).strip():
        return True

    # policy_state explicitly marked as "current" in the corpus
    policy_state = src.get("policy_state", "")
    if policy_state == "current":
        return True

    # doc_type indicating formal legal instruments
    doc_type = (src.get("doc_type") or "").lower()
    _legal_doc_types = {
        "treaty",
        "convention",
        "regulation",
        "statute",
        "executive_order",
        "declaration",
        "agreement",
        "protocol",
        "resolution",
        "law",
    }
    if doc_type in _legal_doc_types:
        return True

    return False


def compute_staleness(
    sources: list[dict[str, Any]],
    reference_date: datetime | None = None,
) -> tuple[list[dict], float]:
    """Compute staleness for each source. Returns (warnings, recency_score).

    recency_score: weighted average where fresh=1.0, aging=0.7, stale=0.3, very_stale=0.1

    Legal instruments (treaties, conventions, statutes) receive a reduced staleness
    penalty because their authority derives from legal force, not recency. A JAG
    officer citing UNCLOS Article 234 doesn't need it to have been "recently published"
    — it's binding law until explicitly superseded.
    """
    if reference_date is None:
        reference_date = datetime.now()

    weights = {"fresh": 1.0, "aging": 0.7, "stale": 0.3, "very_stale": 0.1}
    # Durable legal instruments get a floor: even very old treaties score at least
    # "aging" level (0.7) because they remain authoritative until superseded.
    legal_weights = {"fresh": 1.0, "aging": 0.85, "stale": 0.7, "very_stale": 0.6}
    warnings: list[dict] = []
    scores: list[float] = []

    for src in sources:
        pub_date_str = src.get("publish_date") or src.get("fetched_at")
        if not pub_date_str:
            continue

        try:
            # Try common date formats
            pub_date = None
            for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y"):
                try:
                    pub_date = datetime.strptime(str(pub_date_str)[:19], fmt)
                    break
                except ValueError:
                    continue
            if not pub_date:
                continue

            days_old = (reference_date - pub_date).days
            if days_old < 0:
                days_old = 0

            # Classify
            if days_old < _STALENESS_THRESHOLDS["fresh"]:
                category = "fresh"
            elif days_old < _STALENESS_THRESHOLDS["aging"]:
                category = "aging"
            elif days_old < _STALENESS_THRESHOLDS["stale"]:
                category = "stale"
            else:
                category = "very_stale"

            is_legal = _is_durable_legal_instrument(src)
            score_map = legal_weights if is_legal else weights
            scores.append(score_map[category])

            # Only generate staleness warnings for non-legal sources.
            # Legal instruments (treaties, statutes, court decisions, current
            # policy) are authoritative regardless of age — warning about them
            # being "old" misleads JAG officers and triggers false abstentions.
            if category in ("stale", "very_stale") and not is_legal:
                warnings.append(
                    {
                        "source_id": src.get("source_id", "unknown"),
                        "title": src.get("title", ""),
                        "publish_date": pub_date.isoformat()[:10],
                        "days_old": days_old,
                        "years_old": round(days_old / 365.25, 1),
                        "category": category,
                        "is_legal_instrument": False,
                        "warning": (
                            f"Source is {round(days_old / 365.25, 1)} years old — "
                            "verify current applicability"
                        ),
                    }
                )

        except Exception as e:
            log.debug("Temporal evidence processing skipped for chunk: %s", e)
            continue

    recency = sum(scores) / len(scores) if scores else 1.0
    return warnings, round(recency, 3)


# ── Timeline builder ─────────────────────────────────────────────────


def build_timeline(
    scenario_dates: list[DateReference],
    evidence_dates: list[DateReference],
    assessments: list[dict[str, Any]] | None = None,
    sources: list[dict[str, Any]] | None = None,
) -> list[dict]:
    """Build a chronological timeline of events from all temporal data."""
    events: list[dict] = []

    # Add scenario date events
    for d in scenario_dates:
        events.append(
            {
                "date": d.date.isoformat()[:10],
                "precision": d.precision,
                "type": "scenario_reference",
                "label": f"Scenario mentions: {d.text}",
                "source": "scenario",
            }
        )

    # Add source publication events
    for src in sources or []:
        pub = src.get("publish_date")
        if pub:
            try:
                dt = datetime.strptime(str(pub)[:10], "%Y-%m-%d")
                events.append(
                    {
                        "date": dt.isoformat()[:10],
                        "precision": "day",
                        "type": "source_published",
                        "label": f"Published: {src.get('title', src.get('source_id', 'Unknown'))}",
                        "source": src.get("source_id", ""),
                    }
                )
            except ValueError:
                pass

    # Add assessment events (treaty signing dates extracted from evidence)
    for d in evidence_dates:
        events.append(
            {
                "date": d.date.isoformat()[:10],
                "precision": d.precision,
                "type": "evidence_reference",
                "label": f"Evidence date: {d.text}",
                "source": d.source,
            }
        )

    # Sort chronologically
    events.sort(key=lambda e: e["date"])

    # Deduplicate by (date, label)
    seen: set[tuple[str, str]] = set()
    unique = []
    for e in events:
        key = (e["date"], e["label"])
        if key not in seen:
            seen.add(key)
            unique.append(e)

    return unique


# ── Main entry point ─────────────────────────────────────────────────


def analyze_temporal_context(
    scenario_text: str,
    sources: list[dict[str, Any]] | None = None,
    evidence_texts: list[str] | None = None,
    assessments: list[dict[str, Any]] | None = None,
) -> TemporalContext:
    """Run full temporal analysis on a scenario and its evidence.

    Returns TemporalContext with dates, staleness, timeline, and recency score.
    """
    ctx = TemporalContext()

    # 1. Extract dates from scenario
    ctx.scenario_dates = extract_dates(scenario_text, source="scenario")
    relative_refs = extract_relative_time(scenario_text)

    # 2. Extract dates from evidence text (sample for performance)
    if evidence_texts:
        for i, text in enumerate(evidence_texts[:20]):
            ctx.evidence_dates.extend(extract_dates(text[:500], source=f"evidence_{i}"))

    # 3. Compute staleness
    if sources:
        ctx.staleness_warnings, ctx.recency_score = compute_staleness(sources)

    # 4. Build timeline
    ctx.timeline = build_timeline(
        ctx.scenario_dates,
        ctx.evidence_dates,
        assessments=assessments,
        sources=sources,
    )

    # 5. Compute temporal range
    all_dates = [d.date for d in ctx.scenario_dates + ctx.evidence_dates]
    if all_dates:
        earliest = min(all_dates)
        latest = max(all_dates)
        ctx.temporal_range = {
            "earliest": earliest.isoformat()[:10],
            "latest": latest.isoformat()[:10],
            "span_days": (latest - earliest).days,
            "span_years": round((latest - earliest).days / 365.25, 1),
        }

    # Add relative refs to timeline
    if relative_refs:
        now = datetime.now()
        for ref in relative_refs:
            ctx.timeline.append(
                {
                    "date": now.isoformat()[:10],
                    "precision": "relative",
                    "type": "relative_reference",
                    "label": f'Scenario uses relative time: "{ref["text"]}"',
                    "source": "scenario",
                }
            )

    log.info(
        "temporal: %d scenario dates, %d evidence dates, %d stale warnings, recency=%.2f",
        len(ctx.scenario_dates),
        len(ctx.evidence_dates),
        len(ctx.staleness_warnings),
        ctx.recency_score,
    )

    return ctx
