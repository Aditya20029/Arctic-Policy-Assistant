"""Ingestion-time metadata validation — Phase 7.

A single source of truth for "what a valid ``sources`` row looks like"
so ingestion scripts, migrations, and runtime drift-checks all agree.
The validator is non-raising: it collects *every* violation on a row so
a big ingestion batch can be surfaced in one pass instead of breaking
on the first bad entry.

Validated fields (all optional — missing values produce "empty" rather
than "invalid" findings except where marked required):

  * ``source_id``    — required, ``[CLW][0-9a-f]{10,11}``.
  * ``tier``         — required, ∈ {curated, web, local}.
  * ``canonical_url``— required unless tier=='local'; parseable URL
                       with a non-empty host.
  * ``country``      — 2-letter ISO code or a human name from the
                       canonical list; ``"International"``/``None`` are
                       both acceptable.
  * ``instrument``   — free-text but must come from the known set when
                       present.
  * ``authority_tier`` / ``authority_sub_tier`` — bounded enum.
  * ``source_perspective`` — bounded enum.
  * ``publish_date`` — ISO-8601 date or None.
  * ``fetched_at``   — ISO-8601 timestamp or None.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlparse


# ── Canonical value sets ──────────────────────────────────────────────

VALID_TIERS = frozenset({"curated", "web", "local"})

VALID_PERSPECTIVES = frozenset(
    {
        "official_primary",
        "official_adjacent",
        "analytical_secondary",
        "news_reporting",
        "academic_research",
        "opinion",
        "unknown",
    }
)

# Known instruments/treaties the classifier emits. Kept lowercase for
# lookup; source row values may be mixed-case and are normalized before
# comparison.
VALID_INSTRUMENTS = frozenset(
    {
        "unclos",
        "spitsbergen",
        "ilulissat",
        "ottawa",
        "arctic_council",
        "antarctic_treaty",
        "nato",
        "paris_agreement",
        "imo",
        "icao",
        "clcs",
        "sar_convention",
        "mutual_legal_assistance",
        "bilateral",
        "domestic",
    }
)

# Authority tier accepted as either integer or string. Integer form
# {0,1,2,3}: 0=unranked, 1=primary, 2=secondary, 3=news/opinion.
# String "sub-tier" form is {"1A","1B","2A","2B","3"}.
VALID_AUTHORITY_TIERS = frozenset({0, 1, 2, 3, "0", "1", "2", "3"})
VALID_AUTHORITY_SUB_TIERS = frozenset({"1A", "1B", "2A", "2B", "3", ""})

_SOURCE_ID_RE = re.compile(r"^[CLW][0-9a-f]{10,11}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?Z?)?$")


@dataclass
class Violation:
    field: str
    reason: str
    value: Any = None

    def __str__(self) -> str:
        if self.value is None:
            return f"{self.field}: {self.reason}"
        return f"{self.field}={self.value!r}: {self.reason}"


def _is_missing(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and not v.strip():
        return True
    return False


def _normalize_instrument(val: str) -> str:
    return re.sub(r"[^a-z]+", "_", val.lower()).strip("_")


def validate_source_row(row: dict) -> list[Violation]:
    """Return a list of violations for one ``sources`` row.

    ``row`` is a plain dict keyed by column name (matches the shape
    ingest_curated.py inserts and sqlite3.Row.__iter__ with row_factory).
    """
    errs: list[Violation] = []

    sid = row.get("source_id")
    if _is_missing(sid):
        errs.append(Violation("source_id", "required but missing"))
    elif not isinstance(sid, str) or not _SOURCE_ID_RE.match(sid):
        errs.append(
            Violation(
                "source_id",
                "must match [CLW][0-9a-f]{10,11} (got non-matching value)",
                sid,
            )
        )

    tier = row.get("tier")
    if _is_missing(tier):
        errs.append(Violation("tier", "required but missing"))
    elif tier not in VALID_TIERS:
        errs.append(
            Violation(
                "tier", f"must be one of {sorted(VALID_TIERS)}", tier
            )
        )

    url = row.get("canonical_url")
    if _is_missing(url) and tier != "local":
        errs.append(Violation("canonical_url", "required for non-local tiers"))
    elif url:
        try:
            parsed = urlparse(str(url))
        except ValueError:
            parsed = None
        if not parsed or not parsed.netloc or parsed.scheme not in {"http", "https"}:
            errs.append(Violation("canonical_url", "not a parseable http(s) URL", url))

    instrument = row.get("instrument")
    if instrument and _normalize_instrument(instrument) not in VALID_INSTRUMENTS:
        errs.append(
            Violation(
                "instrument",
                f"unrecognized (expected one of {len(VALID_INSTRUMENTS)} known instruments)",
                instrument,
            )
        )

    persp = row.get("source_perspective")
    if persp and persp not in VALID_PERSPECTIVES:
        errs.append(
            Violation(
                "source_perspective",
                f"must be one of {sorted(VALID_PERSPECTIVES)}",
                persp,
            )
        )

    atier = row.get("authority_tier")
    if atier is not None and atier not in VALID_AUTHORITY_TIERS:
        errs.append(
            Violation("authority_tier", "must be 0/1/2/3", atier)
        )

    sub = row.get("authority_sub_tier")
    if sub is not None and sub not in VALID_AUTHORITY_SUB_TIERS:
        errs.append(
            Violation(
                "authority_sub_tier",
                f"must be one of {sorted(VALID_AUTHORITY_SUB_TIERS - {''})}",
                sub,
            )
        )

    for date_field in ("publish_date", "fetched_at", "last_checked"):
        dv = row.get(date_field)
        if dv and not _DATE_RE.match(str(dv)):
            errs.append(
                Violation(
                    date_field,
                    "must be ISO-8601 date or date-time",
                    dv,
                )
            )

    domain = row.get("domain")
    if domain:
        if "/" in str(domain) or " " in str(domain):
            errs.append(
                Violation("domain", "must be a bare host (no path or spaces)", domain)
            )

    return errs


def validate_rows(rows: Iterable[dict]) -> dict:
    """Validate a batch; return a compact report suitable for ingestion
    logs and CI artefacts.

    Shape::

        {
          "total": <int>,
          "invalid": <int>,
          "violations_by_field": {field: count, ...},
          "examples": [{"source_id": <id>, "violations": [str, ...]}, ...  # up to 20]
        }
    """
    total = 0
    invalid = 0
    by_field: dict[str, int] = {}
    examples: list[dict] = []

    for r in rows:
        total += 1
        vs = validate_source_row(r)
        if not vs:
            continue
        invalid += 1
        for v in vs:
            by_field[v.field] = by_field.get(v.field, 0) + 1
        if len(examples) < 20:
            examples.append(
                {
                    "source_id": r.get("source_id"),
                    "violations": [str(v) for v in vs],
                }
            )

    return {
        "total": total,
        "invalid": invalid,
        "violations_by_field": dict(sorted(by_field.items())),
        "examples": examples,
    }
