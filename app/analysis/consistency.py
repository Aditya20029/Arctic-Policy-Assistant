"""Answer consistency tracking via response fingerprinting.

Produces a deterministic fingerprint of key verdict signals so that
re-runs of the same scenario can be compared for drift. High variance
across runs indicates model instability or retrieval non-determinism.
"""

import hashlib
import json
import logging

log = logging.getLogger(__name__)


def fingerprint_response(response: dict) -> dict:
    """Produce a deterministic fingerprint of a scenario analysis response.

    Captures the structural signals that should be stable across re-runs:
    - Countries involved
    - Verdict distribution (country × verdict)
    - Risk level and top drivers
    - Top source IDs used

    Returns:
        {
            "hash": str (SHA-256 hex, first 16 chars),
            "countries": list[str],
            "verdict_counts": {"CONFLICT": N, "SATISFIED": N, ...},
            "verdict_pairs": list[str] (["Russia:CONFLICT", "Norway:SATISFIED"]),
            "risk_level": str,
            "risk_band": str,
            "top_sources": list[str] (top 5 source IDs by citation frequency),
            "decision": str,
        }
    """
    assessments = response.get("assessments", [])
    risk = response.get("risk", {})

    # Countries
    countries = sorted(set(
        a.get("country", "") for a in assessments if a.get("country")
    ))

    # Verdict distribution
    verdict_counts: dict[str, int] = {}
    verdict_pairs: list[str] = []
    for a in assessments:
        v = a.get("verdict", "UNKNOWN")
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        country = a.get("country", "?")
        verdict_pairs.append(f"{country}:{v}")
    verdict_pairs.sort()

    # Top sources by citation frequency
    cite_freq: dict[str, int] = {}
    for a in assessments:
        for cid in a.get("citations", []):
            base = cid.split(":")[0] if ":" in cid else cid
            cite_freq[base] = cite_freq.get(base, 0) + 1
    top_sources = sorted(cite_freq.keys(), key=lambda k: -cite_freq[k])[:5]

    # Risk
    risk_level = risk.get("overall", "unknown")
    decision = risk.get("decision", "unknown")

    # Top drivers
    top_drivers = [
        d.get("name", "") for d in risk.get("top_drivers", [])
    ]

    # Build fingerprint dict (deterministic)
    fp_data = {
        "countries": countries,
        "verdict_pairs": verdict_pairs,
        "risk_level": risk_level,
        "decision": decision,
        "top_drivers": top_drivers,
        "top_sources": top_sources,
    }

    # Hash for quick comparison
    fp_json = json.dumps(fp_data, sort_keys=True)
    fp_hash = hashlib.sha256(fp_json.encode()).hexdigest()[:16]

    return {
        "hash": fp_hash,
        "countries": countries,
        "verdict_counts": verdict_counts,
        "verdict_pairs": verdict_pairs,
        "risk_level": risk_level,
        "risk_band": risk.get("overall", "unknown"),
        "top_sources": top_sources,
        "decision": decision,
    }
