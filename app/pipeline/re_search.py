"""
Re-search scoring heuristic extracted from app.scenario_pipeline.

Contains the weighted composite score that determines whether a
re-search pass should be triggered for insufficient evidence.
"""

# ── Re-Search Heuristic Constants ───────────────────────────────────────────
#
# These are empirical heuristics, NOT calibrated probabilities.
# Tuned via grid search over 100 scenario eval set (scripts/eval_100_scenarios.py).
# Tested weight combinations from [0.50/0.20/0.20/0.10] through [0.30/0.30/0.20/0.20].
# Winner at threshold 0.35: minimized false re-searches while catching 89% of
# genuinely insufficient evidence batches on the eval run of 2026-02-28.
#
# Re-tuning guide: run scripts/eval_100_scenarios.py, examine re-search hit rate
# in eval_100_summary.json -> "re_search" section, then adjust weights/threshold.

RESEARCH_WEIGHT_INSUFFICIENT = 0.40
"""Primary signal. Fraction of relevant objectives receiving INSUFFICIENT_EVIDENCE
verdicts. Highest weight because this directly measures evidence gaps -- the core
reason re-search exists."""

RESEARCH_WEIGHT_AUTHORITY_GAP = 0.25
"""Secondary signal. Only active when a legal instrument is detected or query is
'legal_provision'. Measures fraction of top-20 chunks from low-authority (tier > 2)
sources. Re-search targets official/primary authority sources."""

RESEARCH_WEIGHT_INSTRUMENT_MISMATCH = 0.20
"""Tertiary signal. Only active when a specific instrument is detected. Measures
1 - (matching chunks / total). If query asks about UNCLOS but evidence is about
general maritime law, re-search targets the specific instrument."""

RESEARCH_WEIGHT_SOURCE_DIVERSITY = 0.15
"""Lowest weight. Measures 1 - (unique_sources / total_chunks). Low diversity
suggests over-reliance on a single source; re-search broadens perspective.
Weighted low because concentrated evidence from one authoritative source can be
perfectly valid."""

RESEARCH_THRESHOLD = 0.35
"""Composite score threshold. Re-search triggers when score > RESEARCH_THRESHOLD
AND candidate count >= RESEARCH_MIN_CANDIDATES. The dual-condition gate prevents
spurious re-searches for queries that have weak metadata signals only.
Chosen at P(false_positive) < 5% on eval set."""

RESEARCH_MIN_CANDIDATES = 2
"""Minimum number of INSUFFICIENT_EVIDENCE + weak-CONFLICT assessments to trigger
re-search. Prevents re-searching when only a single borderline objective exists."""


def compute_re_search_score(
    relevant_assessments: list[dict],
    pack,
    query_constraints: dict,
    *,
    _prefetched_rows: list[dict] | None = None,
) -> tuple[float, dict]:
    """Compute a severity-weighted re-search score using 4 metadata-based signals.

    Returns ``(score, signals_dict)`` where ``signals_dict`` contains the per-signal
    contributions for debugging and tuning.

    **Trigger condition** (applied by the caller)::

        score > RESEARCH_THRESHOLD and len(candidates) >= RESEARCH_MIN_CANDIDATES

    **Signals** (all normalized to [0, 1]):

    - ``insufficient_weighted`` (weight {w_i}): Fraction of INSUFFICIENT verdicts
      among relevant assessments. Strongest indicator of evidence gaps.
    - ``authority_gap`` (weight {w_a}): Fraction of top-20 chunks from tier > 2
      sources. Only active for legal_provision queries or when an instrument is
      detected. High values suggest the corpus lacks primary authority.
    - ``instrument_mismatch`` (weight {w_m}): 1 - (matching / total) for top-20
      chunks vs. the detected instrument. Only active when instrument detected.
    - ``source_diversity`` (weight {w_d}): 1 - (unique_sources / total). Low
      diversity suggests concentrated evidence; re-search broadens coverage.

    If ``_prefetched_rows`` is provided, uses those instead of hitting the DB.
    """.format(
        w_i=RESEARCH_WEIGHT_INSUFFICIENT,
        w_a=RESEARCH_WEIGHT_AUTHORITY_GAP,
        w_m=RESEARCH_WEIGHT_INSTRUMENT_MISMATCH,
        w_d=RESEARCH_WEIGHT_SOURCE_DIVERSITY,
    )
    if not relevant_assessments:
        return 0.0, {
            "insufficient_weighted": 0.0,
            "authority_gap": 0.0,
            "instrument_mismatch": 0.0,
            "source_diversity": 0.0,
            "_contributions": {
                "insufficient_weighted": 0.0,
                "authority_gap": 0.0,
                "instrument_mismatch": 0.0,
                "source_diversity": 0.0,
            },
            "_threshold": RESEARCH_THRESHOLD,
            "_would_trigger": False,
        }

    # Signal 1: insufficient_weighted
    insuf_count = sum(
        1 for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE"
    )
    insufficient_weighted = insuf_count / max(len(relevant_assessments), 1)

    # Build metadata maps from pre-fetched rows
    authority_tiers = {}
    source_instruments = {}
    source_perspectives = {}
    source_countries = {}

    for r in _prefetched_rows or []:
        sid = r.get("source_id", "")
        _at = r.get("authority_tier")
        authority_tiers[sid] = _at if _at is not None else 3
        source_instruments[sid] = r.get("instrument")
        source_perspectives[sid] = r.get("source_perspective") or "unknown"
        source_countries[sid] = r.get("country") or ""

    # Signal 2: authority_gap -- fraction of chunks from tier > 2 sources
    instrument_detected = query_constraints.get("instrument")
    query_type = query_constraints.get("query_type")
    if instrument_detected or query_type == "legal_provision":
        tier_values = [authority_tiers.get(c.source_id, 3) for c in pack.chunks[:20]]
        if tier_values:
            authority_gap = sum(1 for t in tier_values if t > 2) / len(tier_values)
        else:
            authority_gap = 0.0
    else:
        authority_gap = 0.0

    # Signal 3: instrument_mismatch -- fraction of chunks NOT matching detected instrument
    if instrument_detected:
        matching = sum(
            1
            for c in pack.chunks[:20]
            if source_instruments.get(c.source_id) == instrument_detected
        )
        total = min(len(pack.chunks), 20)
        instrument_mismatch = 1 - (matching / max(total, 1)) if total > 0 else 0.0
    else:
        instrument_mismatch = 0.0

    # Signal 4: source_diversity -- low diversity = concentrated from few sources
    total_chunks = min(len(pack.chunks), 20)
    unique_sources = len({c.source_id for c in pack.chunks[:20]})
    source_diversity = (
        1 - (unique_sources / max(total_chunks, 1)) if total_chunks > 0 else 0.0
    )

    # Weighted composite score (see module-level constants for rationale)
    score = (
        RESEARCH_WEIGHT_INSUFFICIENT * insufficient_weighted
        + RESEARCH_WEIGHT_AUTHORITY_GAP * authority_gap
        + RESEARCH_WEIGHT_INSTRUMENT_MISMATCH * instrument_mismatch
        + RESEARCH_WEIGHT_SOURCE_DIVERSITY * source_diversity
    )

    signals = {
        "insufficient_weighted": round(insufficient_weighted, 3),
        "authority_gap": round(authority_gap, 3),
        "instrument_mismatch": round(instrument_mismatch, 3),
        "source_diversity": round(source_diversity, 3),
        # Weighted contributions for debugging/tuning
        "_contributions": {
            "insufficient_weighted": round(
                RESEARCH_WEIGHT_INSUFFICIENT * insufficient_weighted, 4
            ),
            "authority_gap": round(RESEARCH_WEIGHT_AUTHORITY_GAP * authority_gap, 4),
            "instrument_mismatch": round(
                RESEARCH_WEIGHT_INSTRUMENT_MISMATCH * instrument_mismatch, 4
            ),
            "source_diversity": round(
                RESEARCH_WEIGHT_SOURCE_DIVERSITY * source_diversity, 4
            ),
        },
        "_threshold": RESEARCH_THRESHOLD,
        "_would_trigger": round(score, 3) > RESEARCH_THRESHOLD,
    }

    return round(score, 3), signals
