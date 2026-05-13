#!/usr/bin/env python3
"""
Demo Harness Runner — 20-case evaluation for capstone defense.

Reads prompts from JSONL, runs each through the scenario pipeline (HTTP or
direct Python import), extracts defensibility_scorecard + diagnostics signals,
and writes results.jsonl + results.csv + metrics.json.

Usage:
  HTTP mode (recommended):
    python tools/run_demo_harness.py \
      --mode http --base_url http://localhost:8000 \
      --prompts tools/prompts_20.jsonl --out_dir harness_out

  Import mode (no server, needs API keys in env):
    python tools/run_demo_harness.py \
      --mode import --prompts tools/prompts_20.jsonl --out_dir harness_out
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional, Tuple

# Add project root to path for import mode
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import requests  # optional, only needed for --mode http
except Exception:
    requests = None


# ----------------------------
# Input schema
# ----------------------------

@dataclass
class PromptCase:
    id: str
    text: str
    kind: str = "scenario"  # scenario | chat
    category: str = "misc"
    notes: str = ""
    expected: Optional[Dict[str, Any]] = None


def read_jsonl(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def load_cases(path: str) -> List[PromptCase]:
    raw = read_jsonl(path)
    cases: List[PromptCase] = []
    for i, r in enumerate(raw):
        if "id" not in r:
            raise ValueError(f"Missing 'id' in prompt JSONL row {i}: {r}")
        if "text" not in r:
            raise ValueError(f"Missing 'text' in prompt JSONL row {i}: {r}")
        cases.append(
            PromptCase(
                id=str(r["id"]),
                text=str(r["text"]),
                kind=str(r.get("kind", "scenario")),
                category=str(r.get("category", "misc")),
                notes=str(r.get("notes", "")),
                expected=r.get("expected"),
            )
        )
    return cases


# ----------------------------
# Execution: HTTP mode
# ----------------------------

def http_post_json(url: str, payload: Dict[str, Any], timeout_s: float) -> Dict[str, Any]:
    if requests is None:
        raise RuntimeError("requests not installed. Install requests or use --mode import.")
    resp = requests.post(url, json=payload, timeout=timeout_s)
    resp.raise_for_status()
    return resp.json()


def run_case_http(
    case: PromptCase,
    base_url: str,
    timeout_s: float,
    mode_endpoint: str,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Returns: (response_json, meta)."""
    t0 = time.time()

    if case.kind == "scenario":
        url = f"{base_url.rstrip('/')}{mode_endpoint}"
        payload = {"scenario_text": case.text}
    else:
        url = f"{base_url.rstrip('/')}/chat"
        payload = {"question": case.text}

    out = http_post_json(url, payload, timeout_s=timeout_s)
    t1 = time.time()

    meta = {
        "mode": "http",
        "url": url,
        "elapsed_s": round(t1 - t0, 4),
        "status_code": 200,
    }
    return out, meta


# ----------------------------
# Execution: import mode
# ----------------------------

def run_case_import(case: PromptCase, timeout_s: float) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Calls pipeline directly via Python import.
    Runs parse_scenario first, then run_scenario_pipeline.
    """
    import asyncio
    import uuid

    if case.kind != "scenario":
        raise ValueError("Import mode currently supports kind='scenario' only.")

    t0 = time.time()

    from app.config import OPENAI_API_KEY, PARSER_MODEL, VALID_COUNTRIES
    from app.config import normalize_country
    from app.llm.scenario_parser import parse_scenario
    from app.scenario_pipeline import run_scenario_pipeline
    from app.text_utils import sanitize_text

    async def _call() -> Dict[str, Any]:
        scenario_text = sanitize_text(case.text)

        # Stage 1: Parse scenario
        parsed = await asyncio.wait_for(
            parse_scenario(OPENAI_API_KEY, PARSER_MODEL, scenario_text),
            timeout=timeout_s * 0.25,
        )
        scenario_summary = parsed.get("scenario_summary", scenario_text[:200])
        actions = parsed.get("actions", [])
        raw_countries = parsed.get("countries_involved", [])

        # Normalize countries
        countries = []
        for c in raw_countries:
            key = c.strip()
            if len(key) > 40:
                for vc in VALID_COUNTRIES:
                    if vc.lower() in key.lower() and vc not in countries:
                        countries.append(vc)
                continue
            norm = normalize_country(key)
            if norm and norm in VALID_COUNTRIES and norm not in countries:
                countries.append(norm)
        if not countries:
            countries = ["US", "Russia", "Norway"]

        run_id = uuid.uuid4().hex[:16]
        parser_reasoning = parsed.get("_reasoning", [])

        # Stage 2: Run full pipeline
        return await run_scenario_pipeline(
            scenario_text=scenario_text,
            scenario_summary=scenario_summary,
            actions=actions,
            countries=countries,
            use_web=False,
            include_evidence=False,
            run_id=run_id,
            parser_reasoning=parser_reasoning,
            parse_ms=0,
            endpoint_name="harness",
        )

    result = asyncio.run(_call())
    t1 = time.time()

    meta = {
        "mode": "import",
        "elapsed_s": round(t1 - t0, 4),
    }
    return result, meta


# ----------------------------
# Extraction utilities
# ----------------------------

def safe_get(d: Dict[str, Any], path: List[str], default=None):
    cur: Any = d
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def extract_scorecard(resp: Dict[str, Any]) -> Dict[str, Any]:
    sc = resp.get("defensibility_scorecard") or {}
    if not isinstance(sc, dict):
        return {}
    return sc


def extract_diagnostics(resp: Dict[str, Any]) -> Dict[str, Any]:
    diag = resp.get("diagnostics") or {}
    if not isinstance(diag, dict):
        return {}
    return diag


def count_law_findings(resp: Dict[str, Any]) -> int:
    kf = resp.get("key_findings") or []
    if not isinstance(kf, list):
        return 0
    return sum(1 for x in kf if isinstance(x, str) and x.strip().startswith("[LAW]"))


def compute_derived_flags(scorecard: Dict[str, Any]) -> Dict[str, Any]:
    """Derive a few extra booleans for easy charting."""
    paf = bool(scorecard.get("primary_authority_present", False))
    before = scorecard.get("law_findings_before")
    after = scorecard.get("law_findings_after")
    law_survival_rate = None
    try:
        if isinstance(before, int) and before > 0 and isinstance(after, int):
            law_survival_rate = round(after / before, 4)
    except Exception:
        law_survival_rate = None

    return {
        "primary_authority_present": paf,
        "law_survival_rate": law_survival_rate,
    }


# ----------------------------
# Expected-value validation (optional --validate_expected)
# ----------------------------

def validate_expected(flat: Dict[str, Any], expected: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Check expected fields against actual values. Returns pass/fail per check."""
    if not expected:
        return {"checks": 0, "passed": 0, "failed": 0, "details": []}

    checks = 0
    passed = 0
    failed = 0
    details = []

    for key, expected_val in expected.items():
        checks += 1
        actual = flat.get(key)
        ok = (actual == expected_val)
        if ok:
            passed += 1
        else:
            failed += 1
        details.append({
            "key": key,
            "expected": expected_val,
            "actual": actual,
            "pass": ok,
        })

    return {"checks": checks, "passed": passed, "failed": failed, "details": details}


# ----------------------------
# Aggregations
# ----------------------------

def agg_metrics(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)

    def _sum_int(key: str) -> int:
        s = 0
        for r in rows:
            v = r.get(key)
            if isinstance(v, (int, float)):
                s += int(v)
        return s

    total_law_before = _sum_int("law_findings_before")
    total_law_after = _sum_int("law_findings_after")

    # Primary authority absent -> LAW disallowed rate
    no_primary_cases = [r for r in rows if r.get("primary_authority_present") is False]
    no_primary_n = len(no_primary_cases)
    no_primary_disallowed = 0
    for r in no_primary_cases:
        b = r.get("law_findings_before")
        a = r.get("law_findings_after")
        policy_applied = bool(r.get("no_primary_authority_policy_applied", False))
        if (isinstance(a, int) and a == 0 and isinstance(b, int) and b >= 0) or policy_applied:
            no_primary_disallowed += 1

    # Corrections
    bluf_corrected = sum(1 for r in rows if bool(r.get("bluf_corrected", False)))
    findings_corrected = sum(1 for r in rows if (isinstance(r.get("findings_corrected"), int) and r.get("findings_corrected") > 0))

    # Downgrades
    total_downgrades = _sum_int("law_tag_downgrades") + _sum_int("law_tier_downgrades")
    provenance_failures = _sum_int("snippet_provenance_failures")

    # Error count
    error_cases = sum(1 for r in rows if "error" in r)

    # Evidence gaps aggregation
    total_evidence_gaps = _sum_int("evidence_gaps_total")
    agg_gaps_by_source: Dict[str, int] = {}
    agg_gaps_by_type: Dict[str, int] = {}
    for r in rows:
        raw_src = r.get("evidence_gaps_by_source", "{}")
        raw_typ = r.get("evidence_gaps_by_type", "{}")
        try:
            src_dict = json.loads(raw_src) if isinstance(raw_src, str) else (raw_src or {})
        except Exception:
            src_dict = {}
        try:
            typ_dict = json.loads(raw_typ) if isinstance(raw_typ, str) else (raw_typ or {})
        except Exception:
            typ_dict = {}
        for k, v in src_dict.items():
            agg_gaps_by_source[k] = agg_gaps_by_source.get(k, 0) + int(v)
        for k, v in typ_dict.items():
            agg_gaps_by_type[k] = agg_gaps_by_type.get(k, 0) + int(v)

    out = {
        "n_cases": n,
        "n_errors": error_cases,
        "total_law_findings_before": total_law_before,
        "total_law_findings_after": total_law_after,
        "law_survival_rate_overall": round(total_law_after / total_law_before, 4) if total_law_before > 0 else None,
        "no_primary_cases": no_primary_n,
        "no_primary_authority_law_disallowed_cases": no_primary_disallowed,
        "no_primary_disallowed_rate": round(no_primary_disallowed / no_primary_n, 4) if no_primary_n > 0 else None,
        "cases_with_bluf_corrected": bluf_corrected,
        "cases_with_findings_corrected": findings_corrected,
        "total_law_downgrades": total_downgrades,
        "total_snippet_provenance_failures": provenance_failures,
        "total_evidence_gaps": total_evidence_gaps,
        "evidence_gaps_by_source": agg_gaps_by_source,
        "evidence_gaps_by_type": agg_gaps_by_type,
    }
    return out


# ----------------------------
# Main
# ----------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="Demo Harness: 20-case evaluation for capstone defense")
    ap.add_argument("--prompts", required=True, help="Path to prompts JSONL (20 cases).")
    ap.add_argument("--out_dir", default="harness_out", help="Output directory.")
    ap.add_argument("--mode", choices=["http", "import"], default="http")
    ap.add_argument("--base_url", default="http://localhost:8000", help="Base URL for HTTP mode.")
    ap.add_argument("--scenario_endpoint", default="/scenario/analyze", help="Scenario analyze endpoint path.")
    ap.add_argument("--timeout_s", type=float, default=60.0)
    ap.add_argument("--validate_expected", action="store_true", help="Check expected fields in JSONL.")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    cases = load_cases(args.prompts)

    results_jsonl_path = os.path.join(args.out_dir, "results.jsonl")
    results_csv_path = os.path.join(args.out_dir, "results.csv")
    metrics_path = os.path.join(args.out_dir, "metrics.json")

    flat_rows: List[Dict[str, Any]] = []
    raw_rows: List[Dict[str, Any]] = []
    validation_results: List[Dict[str, Any]] = []

    print(f"Running {len(cases)} cases via mode={args.mode} ...")
    print()

    for idx, case in enumerate(cases, start=1):
        label = f"[{idx:02d}/{len(cases):02d}] {case.id}  ({case.category})"
        print(f"{label}")

        try:
            if args.mode == "http":
                resp, meta = run_case_http(case, args.base_url, args.timeout_s, args.scenario_endpoint)
            else:
                resp, meta = run_case_import(case, args.timeout_s)
        except Exception as e:
            print(f"  ERROR: {type(e).__name__}: {e}")
            err_row = {
                "id": case.id,
                "category": case.category,
                "kind": case.kind,
                "error": f"{type(e).__name__}: {e}",
            }
            flat_rows.append(err_row)
            raw_rows.append({"case": asdict(case), "error": str(e)})
            continue

        scorecard = extract_scorecard(resp)
        diagnostics = extract_diagnostics(resp)
        derived = compute_derived_flags(scorecard)

        flat = {
            "id": case.id,
            "category": case.category,
            "kind": case.kind,
            "elapsed_s": meta.get("elapsed_s"),
            # Scorecard core fields
            "primary_authority_present": scorecard.get("primary_authority_present"),
            "authority_tier1": safe_get(scorecard, ["authority_mix", "tier1"]),
            "authority_tier2": safe_get(scorecard, ["authority_mix", "tier2"]),
            "authority_tier3": safe_get(scorecard, ["authority_mix", "tier3"]),
            "law_findings_before": scorecard.get("law_findings_before"),
            "law_findings_after": scorecard.get("law_findings_after"),
            "law_tag_downgrades": scorecard.get("law_tag_downgrades", 0),
            "law_tier_downgrades": scorecard.get("law_tier_downgrades", 0),
            "snippet_provenance_failures": scorecard.get("snippet_provenance_failures", 0),
            "claim_audit_unsupported_bluf": scorecard.get("claim_audit_unsupported_bluf"),
            "bluf_corrected": scorecard.get("bluf_corrected"),
            "findings_corrected": scorecard.get("findings_corrected", 0),
            "evidence_gaps_count": scorecard.get("evidence_gaps_count", 0),
            "instrument_detected": scorecard.get("instrument_detected"),
            "instrument_hard_filter": scorecard.get("instrument_hard_filter"),
            "authority_first_pass": scorecard.get("authority_first_pass"),
            "no_primary_authority_policy_applied": scorecard.get("no_primary_authority_policy_applied"),
            "no_primary_authority_law_downgrades": scorecard.get("no_primary_authority_law_downgrades", 0),
            # Verify via response key_findings directly
            "final_law_count_from_response": count_law_findings(resp),
            # Derived
            "law_survival_rate": derived.get("law_survival_rate"),
            # Diagnostics summary string
            "scorecard_summary": diagnostics.get("defensibility_scorecard_summary", ""),
            # Evidence gaps (structured)
            "evidence_gaps_total": diagnostics.get("evidence_gaps_total", 0),
            "evidence_gaps_by_source": json.dumps(diagnostics.get("evidence_gaps_by_source", {}), ensure_ascii=False),
            "evidence_gaps_by_type": json.dumps(diagnostics.get("evidence_gaps_by_type", {}), ensure_ascii=False),
            "evidence_gaps_summary": diagnostics.get("evidence_gaps_summary", ""),
        }

        # Print one-line scorecard
        sc_line = diagnostics.get("defensibility_scorecard_summary", "")
        if sc_line:
            print(f"  {sc_line}")
        print(f"  elapsed={meta.get('elapsed_s', '?')}s")

        # Optional expected-value validation
        if args.validate_expected and case.expected:
            vr = validate_expected(flat, case.expected)
            vr["id"] = case.id
            validation_results.append(vr)
            status = "PASS" if vr["failed"] == 0 else "FAIL"
            print(f"  expected: {status} ({vr['passed']}/{vr['checks']} checks)")

        flat_rows.append(flat)
        raw_rows.append(
            {
                "case": asdict(case),
                "meta": meta,
                "defensibility_scorecard": scorecard,
                "diagnostics": diagnostics,
                # Omit full response to keep JSONL manageable; include key_findings + bluf
                "key_findings": resp.get("key_findings", []),
                "bluf": resp.get("bluf", ""),
                "legal_caveats": resp.get("legal_caveats", []),
                "evidence_gaps": resp.get("evidence_gaps", []),
            }
        )

    # Write results.jsonl (audit trail)
    with open(results_jsonl_path, "w", encoding="utf-8") as f:
        for r in raw_rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")

    # Write results.csv (flat, for charts)
    headers: List[str] = []
    seen: set = set()
    for r in flat_rows:
        for k in r.keys():
            if k not in seen:
                headers.append(k)
                seen.add(k)

    with open(results_csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for r in flat_rows:
            w.writerow(r)

    # Compute and write metrics
    metrics = agg_metrics(flat_rows)
    with open(metrics_path, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)

    # Write validation results if requested
    if args.validate_expected and validation_results:
        val_path = os.path.join(args.out_dir, "validation.json")
        with open(val_path, "w", encoding="utf-8") as f:
            json.dump(validation_results, f, indent=2)
        total_checks = sum(v["checks"] for v in validation_results)
        total_passed = sum(v["passed"] for v in validation_results)
        total_failed = sum(v["failed"] for v in validation_results)
        print(f"\n=== Expected-Value Validation ===")
        print(f"  {total_passed}/{total_checks} checks passed, {total_failed} failed")
        print(f"  Wrote: {val_path}")

    # Print aggregate metrics
    print(f"\n{'='*60}")
    print(f"  AGGREGATE METRICS ({metrics['n_cases']} cases, {metrics['n_errors']} errors)")
    print(f"{'='*60}")
    print(f"  LAW findings before enforcement:  {metrics['total_law_findings_before']}")
    print(f"  LAW findings after enforcement:   {metrics['total_law_findings_after']}")
    print(f"  LAW survival rate:                {metrics['law_survival_rate_overall']}")
    print(f"  Total LAW downgrades:             {metrics['total_law_downgrades']}")
    print(f"  Snippet provenance failures:      {metrics['total_snippet_provenance_failures']}")
    print(f"  No-primary-authority cases:        {metrics['no_primary_cases']}")
    print(f"  → LAW disallowed by policy:       {metrics['no_primary_authority_law_disallowed_cases']}")
    print(f"  → Disallowed rate:                {metrics['no_primary_disallowed_rate']}")
    print(f"  Cases with BLUF corrected:        {metrics['cases_with_bluf_corrected']}")
    print(f"  Cases with findings corrected:    {metrics['cases_with_findings_corrected']}")
    print(f"  Total structured evidence gaps:   {metrics['total_evidence_gaps']}")
    if metrics.get("evidence_gaps_by_source"):
        for src, cnt in sorted(metrics["evidence_gaps_by_source"].items(), key=lambda x: -x[1]):
            print(f"    → {src}: {cnt}")
    print(f"{'='*60}")
    print(f"\nWrote:")
    print(f"  {results_jsonl_path}")
    print(f"  {results_csv_path}")
    print(f"  {metrics_path}")


if __name__ == "__main__":
    main()
