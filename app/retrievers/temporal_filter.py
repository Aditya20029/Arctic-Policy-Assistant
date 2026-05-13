"""
Timeframe-aware retrieval weighting.

Parses timeframe constraints (e.g., "post-2022", "1996-present") into year
ranges and resolves matching source_ids from the database. Used by curated
retrieval to soft-penalize out-of-range sources without hard-excluding them.
"""

from __future__ import annotations

import re
from datetime import datetime

# ── Timeframe parsing ────────────────────────────────────────────────

_TIMEFRAME_RE = re.compile(
    r"(?:(?P<prefix>post|since|after|pre|before)-?\s*(?P<single_year>\d{4}))"
    r"|(?:(?P<range_start>\d{4})\s*[-–]\s*(?P<range_end>\d{4}|present))"
    r"|(?:^(?P<bare_year>\d{4})$)",
    re.IGNORECASE,
)


def parse_timeframe(timeframe: str) -> tuple[int, int] | None:
    """Parse a timeframe constraint string into (min_year, max_year).

    Supported formats:
    - "post-2022" / "since-2022" / "after-2022" → (2022, current_year)
    - "pre-2020" / "before-2020" → (1950, 2020)
    - "2014-2022" → (2014, 2022)
    - "1996-present" → (1996, current_year)
    - "2024" → (2024, 2024)
    - Unparseable / empty → None
    """
    if not timeframe or not timeframe.strip():
        return None

    timeframe = timeframe.strip()
    current_year = datetime.now().year

    m = _TIMEFRAME_RE.match(timeframe)
    if not m:
        return None

    prefix = m.group("prefix")
    single_year = m.group("single_year")
    range_start = m.group("range_start")
    range_end = m.group("range_end")
    bare_year = m.group("bare_year")

    if prefix and single_year:
        year = int(single_year)
        if not (1900 <= year <= 2099):
            return None
        p = prefix.lower()
        if p in ("post", "since", "after"):
            return (year, current_year)
        if p in ("pre", "before"):
            return (1950, year)

    if range_start and range_end:
        start = int(range_start)
        if not (1900 <= start <= 2099):
            return None
        if range_end.lower() == "present":
            return (start, current_year)
        end = int(range_end)
        if not (1900 <= end <= 2099):
            return None
        return (min(start, end), max(start, end))

    if bare_year:
        year = int(bare_year)
        if 1900 <= year <= 2099:
            return (year, year)

    return None


# ── Source resolution ────────────────────────────────────────────────


def resolve_timeframe_source_ids(con, min_year: int, max_year: int) -> set[str]:
    """Return source_ids with published_year in [min_year, max_year].

    Includes sources with NULL published_year so that unknowns are not
    penalized (they won't be in the returned set, but callers should
    only penalize sources explicitly outside the range, not unknowns).
    """
    rows = con.execute(
        "SELECT source_id FROM sources WHERE published_year BETWEEN ? AND ?",
        (min_year, max_year),
    ).fetchall()
    return {r["source_id"] if hasattr(r, "keys") else r[0] for r in rows}
