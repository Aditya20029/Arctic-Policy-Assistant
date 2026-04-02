"""
Scenario comparison — structured diff between two analysis results.

Compares risk dimensions, findings, assessments, and legal authorities
to highlight what changes between two scenarios (or two runs of the same
scenario with different parameters).
"""

import logging
from typing import Any

log = logging.getLogger(__name__)


def compare_scenarios(result_a: dict, result_b: dict) -> dict:
    """Generate a structured comparison between two scenario analysis results.

    Args:
        result_a: First scenario result (from /scenario/confirm or /scenario/analyze)
        result_b: Second scenario result

    Returns:
        Structured diff with risk deltas, finding differences, and key divergences.
    """
    diff: dict[str, Any] = {
        "summary_a": result_a.get("scenario_summary", "")[:200],
        "summary_b": result_b.get("scenario_summary", "")[:200],
    }

    # ── Risk comparison ──
    risk_a = result_a.get("risk", {})
    risk_b = result_b.get("risk", {})

    diff["risk"] = {
        "overall_a": risk_a.get("overall", "unknown"),
        "overall_b": risk_b.get("overall", "unknown"),
        "score_a": risk_a.get("overall_score", 0),
        "score_b": risk_b.get("overall_score", 0),
        "score_delta": round(
            (risk_b.get("overall_score", 0) or 0)
            - (risk_a.get("overall_score", 0) or 0),
            3,
        ),
        "risk_changed": risk_a.get("overall") != risk_b.get("overall"),
    }

    # Per-dimension risk deltas
    dims_a = {
        d.get("name", d.get("dimension", "")): d.get("score", 0)
        for d in risk_a.get("dimensions", [])
    }
    dims_b = {
        d.get("name", d.get("dimension", "")): d.get("score", 0)
        for d in risk_b.get("dimensions", [])
    }
    all_dims = sorted(set(dims_a.keys()) | set(dims_b.keys()))

    diff["risk"]["dimensions"] = [
        {
            "name": dim,
            "score_a": round(dims_a.get(dim, 0), 3),
            "score_b": round(dims_b.get(dim, 0), 3),
            "delta": round(dims_b.get(dim, 0) - dims_a.get(dim, 0), 3),
        }
        for dim in all_dims
    ]

    # ── Findings comparison ──
    findings_a = set(result_a.get("key_findings", []) or [])
    findings_b = set(result_b.get("key_findings", []) or [])

    diff["findings"] = {
        "only_in_a": sorted(findings_a - findings_b),
        "only_in_b": sorted(findings_b - findings_a),
        "common": sorted(findings_a & findings_b),
        "count_a": len(findings_a),
        "count_b": len(findings_b),
    }

    # ── Assessment verdict comparison ──
    def _verdict_counts(result: dict) -> dict[str, int]:
        counts: dict[str, int] = {}
        for a in result.get("assessments", []):
            v = a.get("verdict", "unknown")
            counts[v] = counts.get(v, 0) + 1
        return counts

    verdicts_a = _verdict_counts(result_a)
    verdicts_b = _verdict_counts(result_b)
    all_verdicts = sorted(set(verdicts_a.keys()) | set(verdicts_b.keys()))

    diff["verdicts"] = {
        v: {"count_a": verdicts_a.get(v, 0), "count_b": verdicts_b.get(v, 0)}
        for v in all_verdicts
    }

    # ── Country coverage comparison ──
    countries_a = set(result_a.get("diagnostics", {}).get("countries", []) or [])
    countries_b = set(result_b.get("diagnostics", {}).get("countries", []) or [])

    diff["countries"] = {
        "only_in_a": sorted(countries_a - countries_b),
        "only_in_b": sorted(countries_b - countries_a),
        "common": sorted(countries_a & countries_b),
    }

    # ── BLUF comparison ──
    diff["bluf"] = {
        "a": result_a.get("bluf", ""),
        "b": result_b.get("bluf", ""),
        "changed": result_a.get("bluf", "") != result_b.get("bluf", ""),
    }

    # ── Legal authorities comparison ──
    auths_a = {
        a.get("authority", ""): a
        for a in result_a.get("authorities_and_constraints", []) or []
    }
    auths_b = {
        a.get("authority", ""): a
        for a in result_b.get("authorities_and_constraints", []) or []
    }

    diff["authorities"] = {
        "only_in_a": sorted(set(auths_a.keys()) - set(auths_b.keys())),
        "only_in_b": sorted(set(auths_b.keys()) - set(auths_a.keys())),
        "common": sorted(set(auths_a.keys()) & set(auths_b.keys())),
    }

    # ── Key divergences (human-readable summary) ──
    divergences = []
    if diff["risk"]["risk_changed"]:
        divergences.append(
            f"Risk level changed: {diff['risk']['overall_a']} -> {diff['risk']['overall_b']} "
            f"(delta: {diff['risk']['score_delta']:+.1%})"
        )
    if diff["findings"]["only_in_b"]:
        divergences.append(
            f"{len(diff['findings']['only_in_b'])} new finding(s) in scenario B"
        )
    if diff["findings"]["only_in_a"]:
        divergences.append(
            f"{len(diff['findings']['only_in_a'])} finding(s) removed in scenario B"
        )
    if diff["countries"]["only_in_b"]:
        divergences.append(
            f"New countries in B: {', '.join(diff['countries']['only_in_b'])}"
        )
    if diff["authorities"]["only_in_b"]:
        divergences.append(
            f"New legal authorities in B: {len(diff['authorities']['only_in_b'])}"
        )

    diff["key_divergences"] = (
        divergences if divergences else ["No significant divergences detected."]
    )

    return diff
