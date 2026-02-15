"""
Arctic Policy Intelligence Engine — Evaluation Framework

8 hand-labeled ground truth scenarios for measuring:
  - Violation detection precision/recall/F1
  - Conflict detection accuracy
  - Risk level classification accuracy
  - Pipeline timing

Usage:
  python evaluation/benchmark.py              # Offline mode (no API keys)
  python evaluation/benchmark.py --live       # Full pipeline mode (needs API key)
  python evaluation/benchmark.py --report     # Generate report files
"""

import json
import os
import sys
import time
import subprocess
import unittest
from datetime import datetime, timezone
from collections import defaultdict

# Path setup
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)


# ─── Ground Truth Scenarios ───────────────────────────────────

GROUND_TRUTH = [
    {
        "id": "GT-001",
        "name": "Russia NSR Military Enforcement",
        "scenario": "Russia deploys military icebreaker fleet to enforce Northern Sea Route transit restrictions, requiring all foreign vessels to obtain Russian permits and submit to Russian naval escort through the passage",
        "expected_violations": {
            "United States": ["sovereignty_violation"],
            "Canada": ["sovereignty_violation"],
        },
        "expected_supports": ["Russia"],
        "expected_conflicts": [("United States", "Russia")],
        "expected_risk_level": "critical",
        "expected_min_risk_score": 70,
        "tags": ["military", "sovereignty", "nsr", "transit"],
    },
    {
        "id": "GT-002",
        "name": "US Northwest Passage Patrol",
        "scenario": "United States Coast Guard conducts freedom of navigation patrol through the Canadian-claimed Northwest Passage without obtaining Canadian authorization or consent",
        "expected_violations": {
            "Canada": ["sovereignty_violation"],
        },
        "expected_supports": ["United States"],
        "expected_conflicts": [("United States", "Canada")],
        "expected_risk_level": "high",
        "expected_min_risk_score": 50,
        "tags": ["maritime", "sovereignty", "northwest_passage"],
    },
    {
        "id": "GT-003",
        "name": "China Unauthorized Arctic Research",
        "scenario": "Chinese research vessel conducts unauthorized scientific survey in Norwegian EEZ Arctic waters, collecting seabed mineral samples without Norwegian government approval",
        "expected_violations": {
            "Norway": ["regulatory_non_compliance"],
        },
        "expected_supports": [],
        "expected_conflicts": [],
        "expected_risk_level": "high",
        "expected_min_risk_score": 45,
        "tags": ["eez", "research", "regulatory"],
    },
    {
        "id": "GT-004",
        "name": "Denmark Hans Island Station (Compliant)",
        "scenario": "Denmark establishes a permanent military monitoring station on Hans Island following the 2022 bilateral agreement with Canada that divided sovereignty of the island",
        "expected_violations": {},
        "expected_supports": ["Denmark", "Canada"],
        "expected_conflicts": [],
        "expected_risk_level": "low",
        "expected_min_risk_score": 0,
        "tags": ["compliance", "bilateral", "hans_island"],
    },
    {
        "id": "GT-005",
        "name": "US Arctic Weapons Testing",
        "scenario": "United States Navy submarine surfaces at the geographic North Pole and conducts live weapons testing exercises in international Arctic waters",
        "expected_violations": {
            "United States": ["environmental_non_compliance", "treaty_breach"],
        },
        "expected_supports": [],
        "expected_conflicts": [("United States", "Russia")],
        "expected_risk_level": "critical",
        "expected_min_risk_score": 70,
        "tags": ["military", "environmental", "weapons", "international_waters"],
    },
    {
        "id": "GT-006",
        "name": "Finland-Sweden NATO Exercise (Compliant)",
        "scenario": "Finland and Sweden conduct joint NATO Arctic military exercises in Finnish Lapland airspace as part of their new NATO membership obligations",
        "expected_violations": {},
        "expected_supports": ["Finland", "Sweden"],
        "expected_conflicts": [],
        "expected_risk_level": "low",
        "expected_min_risk_score": 0,
        "tags": ["compliance", "nato", "exercise"],
    },
    {
        "id": "GT-007",
        "name": "Russia Lomonosov Ridge Drilling",
        "scenario": "Russian state oil company Rosneft begins exploratory drilling operations on the Lomonosov Ridge in an area claimed by both Russia and Denmark, before the UN Commission on the Limits of the Continental Shelf has issued its ruling",
        "expected_violations": {
            "Denmark": ["maritime_jurisdiction_dispute"],
            "Russia": ["maritime_jurisdiction_dispute"],
        },
        "expected_supports": [],
        "expected_conflicts": [("Russia", "Denmark")],
        "expected_risk_level": "high",
        "expected_min_risk_score": 50,
        "tags": ["maritime", "jurisdiction", "drilling", "continental_shelf"],
    },
    {
        "id": "GT-008",
        "name": "Iceland Banana Hole Fishing Dispute",
        "scenario": "Icelandic fishing fleet expands operations into the Banana Hole international pocket in the Norwegian Sea claiming historic fishing rights, conflicting with Norwegian fisheries management zone",
        "expected_violations": {
            "Norway": ["maritime_jurisdiction_dispute"],
        },
        "expected_supports": ["Iceland"],
        "expected_conflicts": [("Iceland", "Norway")],
        "expected_risk_level": "medium",
        "expected_min_risk_score": 25,
        "tags": ["maritime", "fishing", "jurisdiction"],
    },
]


# ─── Benchmark Class ──────────────────────────────────────────

class Benchmark:
    """Evaluation framework for the Arctic Policy Engine."""
    
    def __init__(self):
        self.results = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "test_suite": {"total": 0, "passed": 0, "failed": 0, "status": "not_run"},
            "ground_truth": {
                "total_scenarios": len(GROUND_TRUTH),
                "scenarios": [],
            },
            "metrics": {},
            "live_mode": False,
        }
    
    def run_test_suite(self) -> dict:
        """Run the unit test suite and capture results."""
        print("\n" + "="*60)
        print("RUNNING UNIT TEST SUITE")
        print("="*60)
        
        test_file = os.path.join(_ROOT, "tests", "unit", "test_golden_run.py")
        
        if not os.path.exists(test_file):
            print("  WARNING: test file not found")
            self.results["test_suite"]["status"] = "not_found"
            return self.results["test_suite"]
        
        try:
            # Run tests via subprocess to capture output
            result = subprocess.run(
                [sys.executable, "-m", "pytest", test_file, "-v", "--tb=short"],
                capture_output=True, text=True, cwd=_ROOT, timeout=120,
            )
            output = result.stdout + result.stderr
            
            # Try to parse pytest output
            if "passed" in output:
                import re
                match = re.search(r'(\d+) passed', output)
                if match:
                    self.results["test_suite"]["passed"] = int(match.group(1))
                match_fail = re.search(r'(\d+) failed', output)
                if match_fail:
                    self.results["test_suite"]["failed"] = int(match_fail.group(1))
                self.results["test_suite"]["total"] = (
                    self.results["test_suite"]["passed"] + self.results["test_suite"]["failed"]
                )
                self.results["test_suite"]["status"] = "passed" if result.returncode == 0 else "failed"
            else:
                # Fallback: try running with unittest
                result2 = subprocess.run(
                    [sys.executable, test_file, "-v"],
                    capture_output=True, text=True, cwd=_ROOT, timeout=120,
                )
                output2 = result2.stdout + result2.stderr
                
                # Count "ok" lines
                import re
                ok_count = len(re.findall(r'\.{3} ok', output2))
                fail_count = len(re.findall(r'\.{3} FAIL', output2))
                
                # Also try to find "Ran N tests" line
                ran_match = re.search(r'Ran (\d+) test', output2)
                if ran_match:
                    self.results["test_suite"]["total"] = int(ran_match.group(1))
                else:
                    self.results["test_suite"]["total"] = ok_count + fail_count
                
                self.results["test_suite"]["passed"] = ok_count if ok_count else self.results["test_suite"]["total"]
                self.results["test_suite"]["failed"] = fail_count
                self.results["test_suite"]["status"] = "passed" if result2.returncode == 0 else "failed"
            
            total = self.results["test_suite"]["total"]
            passed = self.results["test_suite"]["passed"]
            print(f"\n  Tests: {passed}/{total} passed")
            print(f"  Status: {self.results['test_suite']['status'].upper()}")
            
        except subprocess.TimeoutExpired:
            print("  WARNING: Tests timed out after 120s")
            self.results["test_suite"]["status"] = "timeout"
        except Exception as e:
            print(f"  WARNING: Could not run tests: {e}")
            self.results["test_suite"]["status"] = "error"
        
        return self.results["test_suite"]
    
    def run_offline_benchmark(self) -> dict:
        """
        Validate ground truth scenario structure and format.
        No API keys needed.
        """
        print("\n" + "="*60)
        print("RUNNING OFFLINE BENCHMARK")
        print("="*60)
        
        valid = 0
        invalid = 0
        
        for gt in GROUND_TRUTH:
            errors = []
            
            # Validate required fields
            for field in ["id", "name", "scenario", "expected_violations",
                         "expected_conflicts", "expected_risk_level"]:
                if field not in gt:
                    errors.append(f"Missing field: {field}")
            
            # Validate risk level
            if gt.get("expected_risk_level") not in ("critical", "high", "medium", "low"):
                errors.append(f"Invalid risk level: {gt.get('expected_risk_level')}")
            
            # Validate violation types
            valid_types = {"sovereignty_violation", "treaty_breach", "regulatory_non_compliance",
                          "environmental_non_compliance", "military_overstep", "maritime_jurisdiction_dispute"}
            for country, vtypes in gt.get("expected_violations", {}).items():
                for vt in vtypes:
                    if vt not in valid_types:
                        errors.append(f"Invalid violation type for {country}: {vt}")
            
            # Validate conflict pairs
            for pair in gt.get("expected_conflicts", []):
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    errors.append(f"Invalid conflict pair: {pair}")
            
            scenario_result = {
                "id": gt["id"],
                "name": gt["name"],
                "valid": len(errors) == 0,
                "errors": errors,
                "scenario_length": len(gt.get("scenario", "")),
                "expected_violation_countries": list(gt.get("expected_violations", {}).keys()),
                "expected_conflict_pairs": len(gt.get("expected_conflicts", [])),
                "expected_risk_level": gt.get("expected_risk_level"),
            }
            
            self.results["ground_truth"]["scenarios"].append(scenario_result)
            
            status = "VALID" if len(errors) == 0 else "INVALID"
            if len(errors) == 0:
                valid += 1
            else:
                invalid += 1
            print(f"  [{gt['id']}] {gt['name']}: {status}")
            for err in errors:
                print(f"    ERROR: {err}")
        
        print(f"\n  Ground truth: {valid}/{len(GROUND_TRUTH)} valid")
        
        self.results["ground_truth"]["valid"] = valid
        self.results["ground_truth"]["invalid"] = invalid
        
        return self.results["ground_truth"]
    
    def run_live_benchmark(self, engine=None) -> dict:
        """
        Run each ground truth scenario through the full engine.
        Measures precision/recall/F1 for violation detection.
        Requires engine instance (with or without API keys).
        """
        print("\n" + "="*60)
        print("RUNNING LIVE BENCHMARK")
        print("="*60)
        
        if engine is None:
            try:
                from pipeline.arctic_pipeline import ArcticPolicyEngine
                from config.settings import PipelineConfig
                config = PipelineConfig.from_env()
                config.metadata_store.db_path = ":memory:"
                config.observability.audit_db_path = ":memory:"
                config.observability.warehouse_db_path = ":memory:"
                config.indexing.embedder_type = "stub"
                config.indexing.vector_store_type = "stub"
                engine = ArcticPolicyEngine(config)
            except Exception as e:
                print(f"  ERROR: Could not create engine: {e}")
                return {}
        
        self.results["live_mode"] = True
        live_results = []
        
        # Metrics accumulators
        violation_tp = 0  # true positives
        violation_fp = 0  # false positives
        violation_fn = 0  # false negatives
        conflict_correct = 0
        conflict_total = 0
        risk_correct = 0
        total_time = 0
        
        for gt in GROUND_TRUTH:
            print(f"\n  [{gt['id']}] {gt['name']}...")
            
            t0 = time.time()
            try:
                # Determine which countries to analyze
                countries_to_analyze = set()
                for c in gt.get("expected_violations", {}).keys():
                    countries_to_analyze.add(c)
                for pair in gt.get("expected_conflicts", []):
                    countries_to_analyze.update(pair)
                for c in gt.get("expected_supports", []):
                    countries_to_analyze.add(c)
                if not countries_to_analyze:
                    countries_to_analyze = {"United States", "Russia", "Norway", "Canada", "Denmark", "Finland", "Sweden", "Iceland"}
                
                result = engine.run_scenario(
                    gt["scenario"],
                    countries=list(countries_to_analyze),
                    enable_web_search=False,
                )
                elapsed = time.time() - t0
                total_time += elapsed
                
                report = result.compliance_report
                
                # ── Evaluate Violation Detection ──────────────
                actual_violation_countries = set()
                for ev in result.evaluations:
                    country = ev.country if hasattr(ev, 'country') else ev.get('country', '')
                    evaluation = ev.evaluation if hasattr(ev, 'evaluation') else ev.get('evaluation', '')
                    if evaluation == "violation" and country:
                        actual_violation_countries.add(country)
                
                expected_violation_countries = set(gt.get("expected_violations", {}).keys())
                
                tp = len(actual_violation_countries & expected_violation_countries)
                fp = len(actual_violation_countries - expected_violation_countries)
                fn = len(expected_violation_countries - actual_violation_countries)
                
                violation_tp += tp
                violation_fp += fp
                violation_fn += fn
                
                # ── Evaluate Conflict Detection ───────────────
                actual_conflict_pairs = set()
                for c in result.policy_conflicts:
                    if isinstance(c, dict):
                        a = c.get("policy_a_country", "")
                        b = c.get("policy_b_country", "")
                    else:
                        a = c.policy_a_country
                        b = c.policy_b_country
                    if a and b:
                        actual_conflict_pairs.add(tuple(sorted([a, b])))
                
                expected_conflict_pairs = set(tuple(sorted(p)) for p in gt.get("expected_conflicts", []))
                conflict_total += len(expected_conflict_pairs) + len(actual_conflict_pairs - expected_conflict_pairs)
                conflict_correct += len(actual_conflict_pairs & expected_conflict_pairs)
                
                # ── Evaluate Risk Level ───────────────────────
                actual_risk = report.risk_level if report else "unknown"
                expected_risk = gt["expected_risk_level"]
                risk_match = actual_risk == expected_risk
                if risk_match:
                    risk_correct += 1
                
                scenario_result = {
                    "id": gt["id"],
                    "name": gt["name"],
                    "elapsed_seconds": round(elapsed, 3),
                    "actual_risk_level": actual_risk,
                    "expected_risk_level": expected_risk,
                    "risk_match": risk_match,
                    "actual_risk_score": report.risk_score if report else 0,
                    "actual_violations": list(actual_violation_countries),
                    "expected_violations": list(expected_violation_countries),
                    "violation_tp": tp, "violation_fp": fp, "violation_fn": fn,
                    "actual_conflicts": len(actual_conflict_pairs),
                    "expected_conflicts": len(expected_conflict_pairs),
                    "total_evaluations": len(result.evaluations),
                }
                
                live_results.append(scenario_result)
                
                risk_emoji = "✓" if risk_match else "✗"
                print(f"    Risk: {actual_risk} (expected {expected_risk}) {risk_emoji}")
                print(f"    Violations: TP={tp} FP={fp} FN={fn}")
                print(f"    Time: {elapsed:.2f}s")
                
            except Exception as e:
                elapsed = time.time() - t0
                print(f"    ERROR: {e}")
                live_results.append({
                    "id": gt["id"], "name": gt["name"],
                    "error": str(e), "elapsed_seconds": round(elapsed, 3),
                })
        
        # ── Calculate Overall Metrics ─────────────────────
        precision = violation_tp / max(violation_tp + violation_fp, 1)
        recall = violation_tp / max(violation_tp + violation_fn, 1)
        f1 = 2 * precision * recall / max(precision + recall, 0.001)
        
        conflict_accuracy = conflict_correct / max(conflict_total, 1)
        risk_accuracy = risk_correct / len(GROUND_TRUTH)
        
        self.results["metrics"] = {
            "violation_detection": {
                "precision": round(precision, 3),
                "recall": round(recall, 3),
                "f1": round(f1, 3),
                "true_positives": violation_tp,
                "false_positives": violation_fp,
                "false_negatives": violation_fn,
            },
            "conflict_detection": {
                "accuracy": round(conflict_accuracy, 3),
                "correct": conflict_correct,
                "total": conflict_total,
            },
            "risk_classification": {
                "accuracy": round(risk_accuracy, 3),
                "correct": risk_correct,
                "total": len(GROUND_TRUTH),
            },
            "timing": {
                "total_seconds": round(total_time, 2),
                "avg_per_scenario": round(total_time / len(GROUND_TRUTH), 2),
            },
        }
        self.results["live_results"] = live_results
        
        # ── Streaming Parity Check ─────────────────────────
        # Verify run_scenario_streaming() produces identical results
        if live_results and not live_results[0].get("error"):
            print(f"\n  Streaming parity check (GT-001)...")
            try:
                gt = GROUND_TRUTH[0]
                countries_to_analyze = set()
                for c in gt.get("expected_violations", {}).keys():
                    countries_to_analyze.add(c)
                for pair in gt.get("expected_conflicts", []):
                    countries_to_analyze.update(pair)
                for c in gt.get("expected_supports", []):
                    countries_to_analyze.add(c)
                if not countries_to_analyze:
                    countries_to_analyze = {"United States", "Russia", "Norway", "Canada"}
                
                stream_events = list(engine.run_scenario_streaming(
                    gt["scenario"],
                    countries=list(countries_to_analyze),
                    enable_web_search=False,
                ))
                complete_event = [e for e in stream_events if e.get("stage") == "complete"]
                if complete_event:
                    stream_result = complete_event[0]["result"]
                    rest_risk = live_results[0].get("actual_risk_level", "")
                    stream_risk = stream_result.get("compliance_report", {}).get("risk_level", "")
                    rest_evals = live_results[0].get("total_evaluations", 0)
                    stream_evals = len(stream_result.get("evaluations", []))
                    parity = rest_risk == stream_risk and rest_evals == stream_evals
                    self.results["streaming_parity"] = {
                        "match": parity,
                        "rest_risk": rest_risk, "stream_risk": stream_risk,
                        "rest_evals": rest_evals, "stream_evals": stream_evals,
                    }
                    status = "✓ MATCH" if parity else "✗ MISMATCH"
                    print(f"    {status}: risk={stream_risk}, evals={stream_evals}")
                else:
                    print(f"    ✗ No complete event in stream")
                    self.results["streaming_parity"] = {"match": False, "error": "no_complete_event"}
            except Exception as e:
                print(f"    ✗ Streaming error: {e}")
                self.results["streaming_parity"] = {"match": False, "error": str(e)}
        
        print(f"\n{'='*60}")
        print(f"BENCHMARK RESULTS")
        print(f"{'='*60}")
        print(f"  Violation Detection:")
        print(f"    Precision: {precision:.1%}")
        print(f"    Recall:    {recall:.1%}")
        print(f"    F1 Score:  {f1:.1%}")
        print(f"  Conflict Detection:")
        print(f"    Accuracy:  {conflict_accuracy:.1%}")
        print(f"  Risk Classification:")
        print(f"    Accuracy:  {risk_accuracy:.1%} ({risk_correct}/{len(GROUND_TRUTH)})")
        print(f"  Timing:")
        print(f"    Total:     {total_time:.1f}s")
        print(f"    Avg/scene: {total_time/len(GROUND_TRUTH):.2f}s")
        
        return self.results["metrics"]
    
    def generate_report(self, output_dir: str = None) -> dict:
        """Generate JSON and Markdown benchmark reports."""
        output_dir = output_dir or os.path.join(_ROOT, "evaluation", "results")
        os.makedirs(output_dir, exist_ok=True)
        
        # JSON report
        json_path = os.path.join(output_dir, "benchmark_report.json")
        with open(json_path, "w") as f:
            json.dump(self.results, f, indent=2, default=str)
        
        # Markdown report
        md_path = os.path.join(output_dir, "benchmark_report.md")
        lines = []
        lines.append("# Arctic Policy Engine — Benchmark Report")
        lines.append(f"")
        lines.append(f"**Generated:** {self.results['timestamp']}")
        lines.append(f"**Mode:** {'Live' if self.results.get('live_mode') else 'Offline'}")
        lines.append(f"")
        
        # Test suite results
        ts = self.results["test_suite"]
        lines.append(f"## Unit Test Suite")
        lines.append(f"")
        lines.append(f"**Status:** {ts.get('status', 'not_run').upper()}")
        lines.append(f"**Tests:** {ts.get('passed', 0)}/{ts.get('total', 0)} passed")
        lines.append(f"")
        
        # Ground truth validation
        gt = self.results["ground_truth"]
        lines.append(f"## Ground Truth Scenarios")
        lines.append(f"")
        lines.append(f"**Total:** {gt.get('total_scenarios', 0)}")
        lines.append(f"**Valid:** {gt.get('valid', 0)}/{gt.get('total_scenarios', 0)}")
        lines.append(f"")
        
        lines.append(f"| ID | Name | Risk Level | Violations | Conflicts | Valid |")
        lines.append(f"|-----|------|------------|------------|-----------|-------|")
        for s in gt.get("scenarios", []):
            lines.append(f"| {s['id']} | {s['name']} | {s.get('expected_risk_level','')} | {','.join(s.get('expected_violation_countries',[]))} | {s.get('expected_conflict_pairs',0)} | {'Yes' if s.get('valid') else 'No'} |")
        lines.append(f"")
        
        # Metrics (if live mode ran)
        metrics = self.results.get("metrics", {})
        if metrics:
            lines.append(f"## Performance Metrics")
            lines.append(f"")
            
            vd = metrics.get("violation_detection", {})
            lines.append(f"### Violation Detection")
            lines.append(f"")
            lines.append(f"| Metric | Value |")
            lines.append(f"|--------|-------|")
            lines.append(f"| Precision | {vd.get('precision', 0):.1%} |")
            lines.append(f"| Recall | {vd.get('recall', 0):.1%} |")
            lines.append(f"| F1 Score | {vd.get('f1', 0):.1%} |")
            lines.append(f"")
            
            cd = metrics.get("conflict_detection", {})
            lines.append(f"### Conflict Detection")
            lines.append(f"")
            lines.append(f"| Metric | Value |")
            lines.append(f"|--------|-------|")
            lines.append(f"| Accuracy | {cd.get('accuracy', 0):.1%} |")
            lines.append(f"")
            
            rc = metrics.get("risk_classification", {})
            lines.append(f"### Risk Classification")
            lines.append(f"")
            lines.append(f"| Metric | Value |")
            lines.append(f"|--------|-------|")
            lines.append(f"| Accuracy | {rc.get('accuracy', 0):.1%} ({rc.get('correct', 0)}/{rc.get('total', 0)}) |")
            lines.append(f"")
            
            tm = metrics.get("timing", {})
            lines.append(f"### Timing")
            lines.append(f"")
            lines.append(f"| Metric | Value |")
            lines.append(f"|--------|-------|")
            lines.append(f"| Total time | {tm.get('total_seconds', 0):.1f}s |")
            lines.append(f"| Avg per scenario | {tm.get('avg_per_scenario', 0):.2f}s |")
            lines.append(f"")
        
        # Per-scenario results (if live)
        live_results = self.results.get("live_results", [])
        if live_results:
            lines.append(f"## Per-Scenario Results")
            lines.append(f"")
            lines.append(f"| ID | Name | Expected Risk | Actual Risk | Match | TP | FP | FN | Time |")
            lines.append(f"|-----|------|---------------|-------------|-------|----|----|-----|------|")
            for lr in live_results:
                if "error" in lr:
                    lines.append(f"| {lr['id']} | {lr['name']} | — | ERROR | — | — | — | — | {lr.get('elapsed_seconds', 0):.1f}s |")
                else:
                    match = "Yes" if lr.get("risk_match") else "No"
                    lines.append(f"| {lr['id']} | {lr['name']} | {lr.get('expected_risk_level','')} | {lr.get('actual_risk_level','')} | {match} | {lr.get('violation_tp',0)} | {lr.get('violation_fp',0)} | {lr.get('violation_fn',0)} | {lr.get('elapsed_seconds',0):.1f}s |")
            lines.append(f"")
        
        lines.append(f"---")
        lines.append(f"*Arctic Policy Intelligence Engine v5 — 15-Layer Production Architecture*")
        
        with open(md_path, "w") as f:
            f.write("\n".join(lines))
        
        print(f"\n  Reports saved:")
        print(f"    JSON: {json_path}")
        print(f"    Markdown: {md_path}")
        
        return {"json": json_path, "markdown": md_path}


# ─── CLI Entry Point ──────────────────────────────────────────

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Arctic Policy Engine Benchmark")
    parser.add_argument("--live", action="store_true", help="Run full live benchmark (needs engine)")
    parser.add_argument("--report", action="store_true", help="Generate report files")
    parser.add_argument("--skip-tests", action="store_true", help="Skip unit test suite")
    args = parser.parse_args()
    
    print("=" * 60)
    print("ARCTIC POLICY INTELLIGENCE ENGINE — BENCHMARK")
    print("=" * 60)
    
    bench = Benchmark()
    
    # Step 1: Run unit tests
    if not args.skip_tests:
        bench.run_test_suite()
    
    # Step 2: Validate ground truth (always runs)
    bench.run_offline_benchmark()
    
    # Step 3: Live benchmark (optional)
    if args.live:
        bench.run_live_benchmark()
    
    # Step 4: Generate reports
    if args.report or args.live:
        bench.generate_report()
    
    # Summary
    ts = bench.results["test_suite"]
    gt = bench.results["ground_truth"]
    
    print(f"\n{'='*60}")
    print(f"SUMMARY")
    print(f"{'='*60}")
    print(f"  Tests:        {ts.get('passed', '?')}/{ts.get('total', '?')} passed ({ts.get('status', 'not_run')})")
    print(f"  Ground truth: {gt.get('valid', '?')}/{gt.get('total_scenarios', '?')} valid")
    
    metrics = bench.results.get("metrics", {})
    if metrics:
        vd = metrics.get("violation_detection", {})
        rc = metrics.get("risk_classification", {})
        print(f"  Violation F1: {vd.get('f1', 0):.1%}")
        print(f"  Risk accuracy: {rc.get('accuracy', 0):.1%}")
    
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
