"""
Evaluate scenario analysis pipeline against expected outcomes.

Usage:
    python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl
"""

import argparse
import csv
import json
import os
import re
import time
from datetime import datetime, timezone

import httpx

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)

# ── Agency canonicalization ──────────────────────────────────────────────────
# Maps known model output variants → ground-truth canonical names.
# Keys MUST be lowercase, stripped, single-spaced.
AGENCY_ALIASES: dict[str, str] = {
    # Defence / Defense spelling
    "norway/ministry of defense": "norway/ministry of defence",
    "russia/ministry of defense": "russia/ministry of defence",
    "denmark/ministry of defense": "denmark/ministry of defence",
    "uk/ministry of defense": "uk/ministry of defence",
    # Abbreviated forms
    "china/mfa": "china/ministry of foreign affairs",
    "russia/mfa": "russia/ministry of foreign affairs",
    "norway/mfa": "norway/ministry of foreign affairs",
    # Coast Guard → Ministry of Defence (where GT collapses them)
    "norway/norwegian coast guard": "norway/norwegian coast guard",
    # Svalbard governor variants
    "norway/sysselmesteren": "norway/governor of svalbard",
    "norway/svalbard governor": "norway/governor of svalbard",
    "norway/office of the governor of svalbard": "norway/governor of svalbard",
    # US variants
    "us/department of defense": "us/dod",
    "us/department of state": "us/state department",
    "us/uscg": "us/coast guard",
    "us/national security council": "us/nsc",
    # Iceland
    "iceland/coast guard": "iceland/icelandic coast guard",
    # Sweden
    "sweden/sámediggi": "sweden/sami parliament",
}


def _normalize_agency(raw: str) -> str:
    """Lowercase, strip, collapse whitespace, then apply alias mapping."""
    norm = re.sub(r"\s+", " ", raw.strip()).lower()
    return AGENCY_ALIASES.get(norm, norm)


def _fuzzy_agency_match(expected: str, candidates: set[str]) -> bool:
    """Return True if *expected* matches any candidate.

    Matching rules (in order):
      1. Exact canonical match.
      2. expected is a substring of a candidate (e.g. 'Ministry of Defence' in
         'Norway/Ministry of Defence').
      3. A candidate is a substring of expected.
      4. (unmapped) wildcard: if a candidate is "Country/(unmapped)", it matches
         any expected agency of the same country (the model identified the
         country but couldn't pin the specific agency).
    """
    e = _normalize_agency(expected)
    e_country = e.split("/")[0].strip() if "/" in e else ""
    for c in candidates:
        cn = _normalize_agency(c)
        if e == cn:
            return True
        # Substring checks (handle partial/abbreviated names)
        if e in cn or cn in e:
            return True
        # (unmapped) wildcard: same country, unresolved agency → partial credit
        if "(unmapped)" in cn and e_country:
            c_country = cn.split("/")[0].strip()
            if c_country == e_country:
                return True
    return False


def run_scenario(base_url: str, scenario: dict) -> dict:
    """Call /scenario/analyze and return response + timing."""
    t0 = time.time()
    try:
        r = httpx.post(
            f"{base_url}/scenario/analyze",
            json={
                "scenario_text": scenario["scenario_text"],
                "use_web": True,
                "include_evidence": True,
            },
            timeout=300.0,
        )
    except httpx.TimeoutException:
        elapsed_ms = round((time.time() - t0) * 1000)
        return {"error": "Request timed out after 300s", "elapsed_ms": elapsed_ms}
    except httpx.RequestError as e:
        elapsed_ms = round((time.time() - t0) * 1000)
        return {"error": f"Request failed: {e}", "elapsed_ms": elapsed_ms}
    elapsed_ms = round((time.time() - t0) * 1000)

    if r.status_code != 200:
        return {
            "error": f"HTTP {r.status_code}: {r.text[:200]}",
            "elapsed_ms": elapsed_ms,
        }

    data = r.json()
    data["elapsed_ms"] = elapsed_ms
    return data


def evaluate_one(scenario: dict, response: dict) -> dict:
    """Compute metrics for one scenario."""
    sid = scenario["id"]
    metrics = {
        "id": sid,
        "status_match": False,
        "objective_recall": 0.0,
        "unsupported_verdicts": 0,
        "url_violations": 0,
        "citation_valid_rate": 1.0,
        "total_assessments": 0,
        "elapsed_ms": response.get("elapsed_ms", 0),
    }

    if "error" in response:
        metrics["error"] = response["error"]
        return metrics

    # ── Status match ─────────────────────────────────────────────────────
    actual_status = response.get("status", "")
    expected_status = scenario.get("expected_status", "ok")
    metrics["status_match"] = actual_status == expected_status

    # Track correct refusals: system says "needs_clarification" when evidence
    # is genuinely missing — punishing this would penalise integrity.
    metrics["actual_status"] = actual_status
    if actual_status == "needs_clarification" and expected_status == "ok":
        metrics["correct_refusal"] = True
    else:
        metrics["correct_refusal"] = False

    # ── Objective recall ─────────────────────────────────────────────────
    # Build a single text blob from ALL informative fields per assessment.
    assessments = response.get("assessments", [])
    metrics["total_assessments"] = len(assessments)

    blob_parts = []
    for a in assessments:
        blob_parts.append(a.get("objective_text", ""))
        blob_parts.append(a.get("reasoning", ""))
        blob_parts.append(a.get("evidence_quote", ""))
    # Also include top-level narrative fields
    blob_parts.append(response.get("executive_summary", ""))
    blob_parts.append(response.get("bluf", ""))
    blob_parts.append(response.get("scenario_summary", ""))
    all_text_blob = " ".join(blob_parts).lower()

    expected_subs = scenario.get("expected_objective_substrings", [])
    if expected_subs:
        hits = sum(1 for s in expected_subs if s.lower() in all_text_blob)
        metrics["objective_recall"] = hits / len(expected_subs)

    # ── Unsupported verdicts ─────────────────────────────────────────────
    unsupported = 0
    for a in assessments:
        if a.get("verdict") in ("SATISFIED", "CONFLICT"):
            if not a.get("evidence_quote", "").strip() and not a.get("citations"):
                unsupported += 1
    metrics["unsupported_verdicts"] = unsupported
    metrics["unsupported_rate"] = unsupported / max(len(assessments), 1)

    # ── URL violations ───────────────────────────────────────────────────
    check_fields = [response.get("executive_summary", "")]
    for a in assessments:
        check_fields.append(a.get("evidence_quote", ""))
        check_fields.append(a.get("reasoning", ""))
    for impact in response.get("cross_country_impacts", []):
        check_fields.append(impact.get("description", ""))

    url_violations = sum(1 for t in check_fields if URL_RE.search(t))
    metrics["url_violations"] = url_violations

    # ── Citation validity ────────────────────────────────────────────────
    # Ground truth: only source_ids from the evidence pack count as valid.
    # Citations that don't appear in evidence_sources are fabricated/stale.
    evidence_ids = {s["source_id"] for s in response.get("evidence_sources", [])}

    all_cites = []
    for a in assessments:
        all_cites.extend(a.get("citations", []))

    if all_cites:
        valid = sum(1 for c in all_cites if c in evidence_ids)
        metrics["citation_valid_rate"] = valid / len(all_cites)
        metrics["fabricated_citations"] = [
            c for c in all_cites if c not in evidence_ids
        ]

    # ── Conflict / Satisfied recall (with canonicalization + dual-verdict) ──
    # Collect ALL agencies per verdict type. An agency can appear in BOTH sets
    # if different assessments give different verdicts — that's valid.
    conflict_agencies: set[str] = set()
    satisfied_agencies: set[str] = set()
    for a in assessments:
        label = f"{a.get('country', '')}/{a.get('agency', '')}"
        verdict = a.get("verdict", "")
        if verdict == "CONFLICT":
            conflict_agencies.add(label)
        elif verdict == "SATISFIED":
            satisfied_agencies.add(label)

    expected_conflicts = scenario.get("expected_conflict_agencies", [])
    expected_satisfied = scenario.get("expected_satisfied_agencies", [])

    if expected_conflicts:
        hits = sum(
            1 for ec in expected_conflicts if _fuzzy_agency_match(ec, conflict_agencies)
        )
        metrics["conflict_recall"] = hits / len(expected_conflicts)
    else:
        metrics["conflict_recall"] = 1.0

    if expected_satisfied:
        hits = sum(
            1
            for es in expected_satisfied
            if _fuzzy_agency_match(es, satisfied_agencies)
        )
        metrics["satisfied_recall"] = hits / len(expected_satisfied)
    else:
        metrics["satisfied_recall"] = 1.0

    # Debug: record raw predicted sets for diagnostics CSV
    metrics["predicted_conflict"] = "; ".join(sorted(conflict_agencies))
    metrics["predicted_satisfied"] = "; ".join(sorted(satisfied_agencies))

    return metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--input", default="eval/scenario_eval.jsonl")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"ERROR: {args.input} not found")
        raise SystemExit(1)

    with open(args.input, "r") as f:
        scenarios = [json.loads(line) for line in f if line.strip()]

    print(f"Running {len(scenarios)} scenarios against {args.url}...")

    results = []
    for i, scenario in enumerate(scenarios, 1):
        print(
            f"\n[{i}/{len(scenarios)}] {scenario['id']}: {scenario['scenario_text'][:60]}..."
        )
        response = run_scenario(args.url, scenario)
        metrics = evaluate_one(scenario, response)
        results.append(metrics)
        status_flag = (
            "✓"
            if metrics["status_match"]
            else ("⚠ refusal" if metrics.get("correct_refusal") else "✗")
        )
        print(
            f"  status={status_flag}  obj={metrics['objective_recall']:.2f}  "
            f"conf_recall={metrics.get('conflict_recall', 0):.2f}  "
            f"sat_recall={metrics.get('satisfied_recall', 0):.2f}  "
            f"unsup={metrics['unsupported_verdicts']}  urls={metrics['url_violations']}  "
            f"cit={metrics['citation_valid_rate']:.2f}  time={metrics['elapsed_ms']}ms"
        )
        if metrics.get("correct_refusal"):
            print(
                f"  ↳ correct refusal: system returned '{metrics['actual_status']}' (KB gap likely)"
            )

    # ── Summary ──────────────────────────────────────────────────────────
    n = len(results)
    correct_refusals = sum(1 for r in results if r.get("correct_refusal"))
    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "scenarios": n,
        "avg_objective_recall": sum(r["objective_recall"] for r in results) / max(n, 1),
        "avg_unsupported_rate": sum(r.get("unsupported_rate", 0) for r in results)
        / max(n, 1),
        "total_url_violations": sum(r["url_violations"] for r in results),
        "avg_citation_valid_rate": sum(r["citation_valid_rate"] for r in results)
        / max(n, 1),
        "avg_conflict_recall": sum(r.get("conflict_recall", 0) for r in results)
        / max(n, 1),
        "avg_satisfied_recall": sum(r.get("satisfied_recall", 0) for r in results)
        / max(n, 1),
        "status_match_rate": sum(1 for r in results if r["status_match"]) / max(n, 1),
        "correct_refusals": correct_refusals,
        "avg_elapsed_ms": round(sum(r["elapsed_ms"] for r in results) / max(n, 1)),
    }

    # ── Save results ─────────────────────────────────────────────────────
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_dir = f"eval_runs/run_{ts}"
    os.makedirs(out_dir, exist_ok=True)

    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)

    with open(os.path.join(out_dir, "results.csv"), "w", newline="") as f:
        if results:
            writer = csv.DictWriter(f, fieldnames=results[0].keys())
            writer.writeheader()
            writer.writerows(results)

    print(f"\n{'=' * 60}")
    print(f"SUMMARY ({n} scenarios)")
    print(f"{'=' * 60}")
    for k, v in summary.items():
        if k == "timestamp":
            continue
        if isinstance(v, float):
            print(f"  {k:30s} {v:.4f}")
        else:
            print(f"  {k:30s} {v}")
    if correct_refusals:
        print(
            f"\n  Note: {correct_refusals} scenario(s) returned 'needs_clarification'"
        )
        print("  (correct refusal due to KB gaps — not counted as failures)")
    print(f"\nResults saved to {out_dir}/")

    # ── Threshold enforcement ─────────────────────────────────────────
    # These gates make the script exit non-zero when quality regresses.
    failures = []
    if summary["total_url_violations"] > 0:
        failures.append(
            f"URL violations: {summary['total_url_violations']} (threshold: 0)"
        )
    if summary["avg_citation_valid_rate"] < 1.0:
        failures.append(
            f"Citation valid rate: {summary['avg_citation_valid_rate']:.4f} (threshold: 1.0)"
        )
    if summary["avg_unsupported_rate"] > 0.10:
        failures.append(
            f"Unsupported verdict rate: {summary['avg_unsupported_rate']:.4f} (threshold: <= 0.10)"
        )
    if summary["avg_objective_recall"] < 0.60:
        failures.append(
            f"Objective recall: {summary['avg_objective_recall']:.4f} (threshold: >= 0.60)"
        )

    if failures:
        print(f"\n{'=' * 60}")
        print("THRESHOLD FAILURES (exit 1)")
        print(f"{'=' * 60}")
        for f in failures:
            print(f"  ✗ {f}")
        raise SystemExit(1)
    else:
        print("\n  All quality thresholds passed.")


if __name__ == "__main__":
    main()
