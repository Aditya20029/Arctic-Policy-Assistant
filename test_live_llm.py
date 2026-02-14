#!/usr/bin/env python3
"""
Arctic Policy Intelligence Engine — Live LLM Integration Test

Validates the REAL pipeline end-to-end with actual OpenAI API calls.
  Test 1: Fact extraction (GPT-4o-mini) — parses scenario into structured facts
  Test 2: Full scenario evaluation (GPT-4o) — two scenarios with full pipeline
  Test 3: Knowledge base ingestion with real LLM extraction
  Test 4: Live benchmark (optional) — 8 ground truth scenarios with P/R/F1

Prerequisites:
  .env file with OPENAI_API_KEY=sk-...
  pip install openai python-dotenv

Usage:
  python test_live_llm.py               # Tests 1-3
  python test_live_llm.py --benchmark   # Tests 1-4 (includes full benchmark)
  python test_live_llm.py --quick       # Test 1 only (cheapest)

Estimated cost: ~$0.02-0.05 for Tests 1-3, ~$0.10-0.20 for full benchmark.
"""

import argparse
import json
import os
import sys
import tempfile
import time

# Path setup
_ROOT = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

# Load .env
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def check_api_key():
    """Verify OpenAI API key is set."""
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key or api_key.startswith("your-") or len(api_key) < 10:
        print("=" * 60)
        print("ERROR: OPENAI_API_KEY not found or invalid")
        print("=" * 60)
        print()
        print("  Set your key in .env file:")
        print("    echo 'OPENAI_API_KEY=sk-...' > .env")
        print()
        print("  Or export directly:")
        print("    export OPENAI_API_KEY=sk-...")
        print()
        sys.exit(1)
    print(f"  API Key: ...{api_key[-6:]}")
    return api_key


def create_live_engine():
    """Create engine with real LLMs but stub vector store."""
    from config.settings import PipelineConfig
    from pipeline.arctic_pipeline import ArcticPolicyEngine

    config = PipelineConfig.from_env()

    # In-memory databases (no filesystem side effects)
    config.metadata_store.db_path = ":memory:"
    config.observability.audit_db_path = ":memory:"
    config.observability.warehouse_db_path = ":memory:"

    # Stub embedder/vector store (no FAISS dependency needed)
    config.indexing.embedder_type = "stub"
    config.indexing.vector_store_type = "stub"

    # REAL LLMs
    config.extraction.llm_provider = "openai"
    config.extraction.llm_model = "gpt-4o-mini"
    config.generation.llm_provider = "openai"
    config.generation.llm_model = "gpt-4o"
    config.generation.fact_extraction_provider = "openai"
    config.generation.fact_extraction_model = "gpt-4o-mini"

    engine = ArcticPolicyEngine(config)
    return engine


def print_header(title):
    print(f"\n{'=' * 60}")
    print(f"  {title}")
    print(f"{'=' * 60}")


def print_result_box(report):
    rl = report.risk_level.upper()
    rs = report.risk_score
    v = report.total_violations
    s = report.total_supports
    print(f"\n  ┌{'─' * 52}┐")
    print(f"  │  RISK: {rl:10s}   Score: {rs:5.1f}/100                │")
    print(f"  │  Violations: {v:3d}      Supports: {s:3d}                  │")
    print(f"  └{'─' * 52}┘")


def print_evaluations(evaluations):
    print(f"\n  Evaluations ({len(evaluations)}):")
    for ev in evaluations:
        emoji = "🔴" if ev.evaluation == "violation" else "🟢" if ev.evaluation == "support" else "🟡"
        country = ev.country or "Unknown"
        dept = ev.department or ""
        print(f"    {emoji} {country:20s} │ {dept:25s} │ {ev.evaluation:10s} │ {ev.confidence:.0%}")
        if ev.rationale:
            print(f"       {ev.rationale[:140]}")
        if ev.violation_types:
            print(f"       Types: {', '.join(ev.violation_types)}")


def print_conflicts(conflicts):
    if not conflicts:
        return
    print(f"\n  Conflicts ({len(conflicts)}):")
    for c in conflicts:
        if isinstance(c, dict):
            a, b = c.get("policy_a_country", ""), c.get("policy_b_country", "")
            ct, sev = c.get("conflict_type", ""), c.get("severity", "")
            exp = c.get("explanation", "")
        else:
            a, b = c.policy_a_country, c.policy_b_country
            ct, sev = c.conflict_type, c.severity
            exp = c.explanation
        print(f"    ⚡ {a} ⇋ {b} ({ct}, {sev})")
        if exp:
            print(f"       {exp[:140]}")


def print_precedents(precedents):
    if not precedents:
        return
    print(f"\n  Precedents ({len(precedents)}):")
    for p in precedents:
        prec = p.get("precedent", {})
        title = prec.get("title", "Unknown")
        year = prec.get("year", "?")
        rel = p.get("relevance_score", 0)
        print(f"    📜 {title} ({year}) — relevance: {rel:.0%}")


def print_risk_dimensions(report):
    dims = report.dimensions if hasattr(report, "dimensions") and report.dimensions else []
    if not dims:
        return
    sorted_dims = sorted(dims, key=lambda d: d.get("score", 0) if isinstance(d, dict) else d.score, reverse=True)
    print(f"\n  Risk Dimensions:")
    for d in sorted_dims[:6]:
        name = d.get("name", "") if isinstance(d, dict) else d.name
        score = d.get("score", 0) if isinstance(d, dict) else d.score
        bar = "█" * int(score / 5) + "░" * (20 - int(score / 5))
        print(f"    {name:25s} {bar} {score:.0f}/100")


def print_latencies(latencies):
    print(f"\n  Pipeline Latencies:")
    total = 0
    for stage, duration in latencies.items():
        total += duration
        print(f"    {stage:25s} {duration:.3f}s")
    print(f"    {'TOTAL':25s} {total:.3f}s")


def estimate_cost(costs):
    """Estimate USD cost from token counts."""
    fact = costs.get("fact_extraction", {})
    evl = costs.get("evaluation", {})
    fix = costs.get("fix_retries", {})

    # GPT-4o-mini: $0.15 in / $0.60 out per 1M tokens
    mini_in = fact.get("input_tokens", 0) + fix.get("input_tokens", 0)
    mini_out = fact.get("output_tokens", 0) + fix.get("output_tokens", 0)
    mini_cost = (mini_in * 0.15 + mini_out * 0.60) / 1_000_000

    # GPT-4o: $2.50 in / $10.00 out per 1M tokens
    gpt4_in = evl.get("input_tokens", 0)
    gpt4_out = evl.get("output_tokens", 0)
    gpt4_cost = (gpt4_in * 2.50 + gpt4_out * 10.00) / 1_000_000

    total = mini_cost + gpt4_cost

    print(f"\n  Token Usage & Cost:")
    print(f"    GPT-4o-mini: {mini_in:,} in / {mini_out:,} out  (~${mini_cost:.4f})")
    print(f"    GPT-4o:      {gpt4_in:,} in / {gpt4_out:,} out  (~${gpt4_cost:.4f})")
    print(f"    Total cost:  ~${total:.4f}")

    return total


# ─── TEST 1: Fact Extraction ──────────────────────────────────

def test_fact_extraction(engine):
    print_header("TEST 1: Fact Extraction (GPT-4o-mini)")

    scenario = (
        "Russia deploys military icebreaker fleet to Northern Sea Route "
        "and restricts foreign vessel transit without prior notification. "
        "China sends research vessel to collect mineral samples in Norwegian EEZ."
    )

    print(f"\n  Scenario: {scenario[:100]}...")

    t0 = time.time()
    facts = engine.generation._extract_facts(scenario)
    elapsed = time.time() - t0

    print(f"\n  Extracted {len(facts)} fact(s) in {elapsed:.2f}s\n")

    for f in facts:
        print(f"    Step {f.step_number}:")
        print(f"      Actor:    {f.actor}")
        print(f"      Action:   {f.action}")
        print(f"      Asset:    {f.asset}")
        print(f"      Location: {f.location}")
        print(f"      Intent:   {f.intent}")
        print()

    # Validate
    assert len(facts) >= 1, "Should extract at least 1 fact"
    assert facts[0].actor, "First fact should have an actor"
    assert facts[0].action, "First fact should have an action"
    print(f"  ✅ PASSED — {len(facts)} facts extracted in {elapsed:.2f}s")
    return True


# ─── TEST 2: Full Scenario Evaluation ─────────────────────────

def test_full_scenarios(engine):
    print_header("TEST 2: Full Scenario Evaluation (GPT-4o)")

    scenarios = [
        {
            "name": "Russia NSR Military Enforcement",
            "prompt": (
                "Russia deploys military icebreaker fleet to enforce Northern Sea Route "
                "transit restrictions, requiring all foreign vessels to obtain Russian permits "
                "and submit to Russian naval escort through the passage"
            ),
            "countries": ["United States", "Russia", "Norway"],
        },
        {
            "name": "US Northwest Passage Patrol",
            "prompt": (
                "US Coast Guard conducts freedom of navigation patrol through "
                "Canadian-claimed Northwest Passage without obtaining Canadian consent"
            ),
            "countries": ["United States", "Canada"],
        },
    ]

    total_cost = 0

    for scenario in scenarios:
        print(f"\n  {'─' * 56}")
        print(f"  Scenario: {scenario['name']}")
        print(f"  Countries: {', '.join(scenario['countries'])}")

        t0 = time.time()
        result = engine.run_scenario(
            scenario["prompt"],
            countries=scenario["countries"],
            enable_web_search=False,
        )
        elapsed = time.time() - t0

        report = result.compliance_report

        print_result_box(report)
        print_evaluations(result.evaluations)
        print_conflicts(result.policy_conflicts)
        print_precedents(result.precedents_matched)
        print_risk_dimensions(report)
        print_latencies(result.stage_latencies)
        cost = estimate_cost(engine.generation.get_costs())
        total_cost += cost

        # Validate
        assert result.run_id, "Should have a run_id"
        assert len(result.evaluations) > 0, "Should have at least 1 evaluation"
        assert report.risk_level in ("critical", "high", "medium", "low"), "Risk level should be valid"
        assert report.risk_score >= 0, "Risk score should be non-negative"
        assert "retrieve" in result.stage_latencies, "Should have retrieve latency"
        assert "evaluate" in result.stage_latencies, "Should have evaluate latency"

        print(f"\n  ✅ PASSED — {scenario['name']} ({elapsed:.2f}s)")

    print(f"\n  Total cost for Test 2: ~${total_cost:.4f}")
    return True


# ─── TEST 3: Knowledge Base Ingestion + Query ─────────────────

def test_kb_ingestion(engine):
    print_header("TEST 3: KB Ingestion with Real LLM Extraction")

    # Create temp policy documents
    tmpdir = tempfile.mkdtemp()

    docs = [
        (
            "us_arctic_policy.txt",
            "The United States shall maintain freedom of navigation in all Arctic waters "
            "including international straits. US Coast Guard vessels must patrol Arctic maritime "
            "boundaries quarterly. All foreign military vessels are prohibited from conducting "
            "weapons testing within the US Exclusive Economic Zone without prior authorization. "
            "The Department of Defense shall coordinate with NATO allies on Arctic security operations."
        ),
        (
            "russia_nsr_regulations.txt",
            "The Russian Federation requires all foreign vessels transiting the Northern Sea Route "
            "to obtain permits from the Northern Sea Route Administration. Vessels must submit to "
            "Russian icebreaker escort in designated ice zones. Russia prohibits foreign military "
            "operations within its Exclusive Economic Zone. The Federal Security Service shall "
            "monitor all vessel traffic along the Northern Sea Route corridor."
        ),
        (
            "unclos_arctic_provisions.txt",
            "Under the United Nations Convention on the Law of the Sea, coastal states shall "
            "exercise sovereign rights over their continental shelf for resource exploration. "
            "All states may conduct scientific research in international waters. Transit passage "
            "through international straits shall not be impeded. States must cooperate on "
            "marine environmental protection in ice-covered areas under Article 234."
        ),
    ]

    for filename, content in docs:
        with open(os.path.join(tmpdir, filename), "w") as f:
            f.write(content)

    # Ingest documents
    print(f"\n  Ingesting {len(docs)} policy documents...")

    t0 = time.time()
    stats_us = engine.build_knowledge_base(tmpdir, country="United States", department="Multi-Agency")
    elapsed = time.time() - t0

    print(f"\n  Ingestion Results ({elapsed:.2f}s):")
    print(f"    Files found:       {stats_us['files_found']}")
    print(f"    Files processed:   {stats_us['files_processed']}")
    print(f"    Chunks created:    {stats_us['chunks_created']}")
    print(f"    Statements extracted: {stats_us['statements_extracted']}")

    # Now run a scenario that should match ingested policies
    print(f"\n  Running scenario against ingested knowledge base...")

    t0 = time.time()
    result = engine.run_scenario(
        "Russian naval vessel enters US EEZ near Alaska and refuses to respond to Coast Guard hails",
        countries=["United States", "Russia"],
        enable_web_search=False,
    )
    elapsed = time.time() - t0

    report = result.compliance_report
    print_result_box(report)
    print_evaluations(result.evaluations)
    print_conflicts(result.policy_conflicts)
    print_latencies(result.stage_latencies)
    estimate_cost(engine.generation.get_costs())

    # Validate KB was used
    kb_status = engine.indexer.status()
    print(f"\n  Knowledge Base Status:")
    print(f"    Statements indexed: {kb_status['statements_indexed']}")
    print(f"    Embedding calls:    {kb_status['embedding_calls']}")
    print(f"    Searches:           {kb_status['searches']}")

    assert stats_us["files_processed"] >= 2, "Should process at least 2 files"
    assert stats_us["statements_extracted"] > 0, "Should extract statements"
    assert kb_status["statements_indexed"] > 0, "KB should have indexed statements"
    assert len(result.evaluations) > 0, "Should have evaluations"

    # Cleanup
    import shutil
    shutil.rmtree(tmpdir)

    print(f"\n  ✅ PASSED — KB ingestion + scenario query ({elapsed:.2f}s)")
    return True


# ─── TEST 4: Live Benchmark ───────────────────────────────────

def test_live_benchmark(engine):
    print_header("TEST 4: Live Benchmark (8 Ground Truth Scenarios)")
    print(f"\n  Running all 8 scenarios through the real pipeline...")
    print(f"  Estimated cost: ~$0.10-0.20")
    print(f"  Estimated time: ~30-60 seconds")

    sys.path.insert(0, _ROOT)
    from evaluation.benchmark import Benchmark

    bench = Benchmark()
    metrics = bench.run_live_benchmark(engine)
    reports = bench.generate_report()

    # Print summary
    vd = metrics.get("violation_detection", {})
    cd = metrics.get("conflict_detection", {})
    rc = metrics.get("risk_classification", {})
    tm = metrics.get("timing", {})

    print(f"\n  {'─' * 50}")
    print(f"  BENCHMARK SUMMARY")
    print(f"  {'─' * 50}")
    print(f"  Violation Detection:")
    print(f"    Precision:  {vd.get('precision', 0):.1%}")
    print(f"    Recall:     {vd.get('recall', 0):.1%}")
    print(f"    F1 Score:   {vd.get('f1', 0):.1%}")
    print(f"  Conflict Detection:")
    print(f"    Accuracy:   {cd.get('accuracy', 0):.1%}")
    print(f"  Risk Classification:")
    print(f"    Accuracy:   {rc.get('accuracy', 0):.1%} ({rc.get('correct', 0)}/{rc.get('total', 0)})")
    print(f"  Timing:")
    print(f"    Total:      {tm.get('total_seconds', 0):.1f}s")
    print(f"    Avg/scene:  {tm.get('avg_per_scenario', 0):.2f}s")
    print(f"\n  Reports saved:")
    print(f"    {reports.get('json', 'N/A')}")
    print(f"    {reports.get('markdown', 'N/A')}")

    print(f"\n  ✅ PASSED — Benchmark complete")
    return True


# ─── MAIN ─────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Live LLM Integration Test")
    parser.add_argument("--quick", action="store_true", help="Run Test 1 only (cheapest)")
    parser.add_argument("--benchmark", action="store_true", help="Include full 8-scenario benchmark")
    parser.add_argument("--skip-kb", action="store_true", help="Skip KB ingestion test")
    args = parser.parse_args()

    print("=" * 60)
    print("  ARCTIC POLICY ENGINE — LIVE LLM INTEGRATION TEST")
    print("=" * 60)

    # Check API key
    check_api_key()

    # Create engine
    print(f"\n  Initializing engine with real LLMs...")
    engine = create_live_engine()
    status = engine.status()
    print(f"  Engine:     {status['engine']}")
    print(f"  Extraction: {status['extraction_model']}")
    print(f"  Evaluation: {status['evaluation_model']}")

    results = {}
    total_start = time.time()

    # Test 1: Always run
    try:
        results["test_1"] = test_fact_extraction(engine)
    except Exception as e:
        print(f"\n  ❌ FAILED — Test 1: {e}")
        results["test_1"] = False

    if args.quick:
        total_elapsed = time.time() - total_start
        print(f"\n{'=' * 60}")
        print(f"  QUICK MODE — Test 1 only ({total_elapsed:.1f}s)")
        print(f"{'=' * 60}")
        return

    # Test 2: Full scenarios
    try:
        results["test_2"] = test_full_scenarios(engine)
    except Exception as e:
        print(f"\n  ❌ FAILED — Test 2: {e}")
        results["test_2"] = False

    # Test 3: KB ingestion
    if not args.skip_kb:
        try:
            results["test_3"] = test_kb_ingestion(engine)
        except Exception as e:
            print(f"\n  ❌ FAILED — Test 3: {e}")
            results["test_3"] = False

    # Test 4: Benchmark (optional)
    if args.benchmark:
        try:
            results["test_4"] = test_live_benchmark(engine)
        except Exception as e:
            print(f"\n  ❌ FAILED — Test 4: {e}")
            results["test_4"] = False

    # Final summary
    total_elapsed = time.time() - total_start
    passed = sum(1 for v in results.values() if v)
    total = len(results)

    print(f"\n{'=' * 60}")
    print(f"  FINAL RESULTS")
    print(f"{'=' * 60}")
    print(f"  Tests: {passed}/{total} passed")
    for name, result in results.items():
        emoji = "✅" if result else "❌"
        label = {
            "test_1": "Fact Extraction (GPT-4o-mini)",
            "test_2": "Full Scenario Evaluation (GPT-4o)",
            "test_3": "KB Ingestion + Query",
            "test_4": "Live Benchmark (8 scenarios)",
        }.get(name, name)
        print(f"    {emoji} {label}")
    print(f"  Total time: {total_elapsed:.1f}s")
    print(f"{'=' * 60}")

    # Warehouse stats
    wh_stats = engine.warehouse.get_total_stats()
    print(f"\n  Analytics Warehouse:")
    print(f"    Total runs:       {wh_stats['total_runs']}")
    print(f"    Total violations: {wh_stats['total_violations']}")
    print(f"    Total conflicts:  {wh_stats['total_conflicts']}")
    print(f"    Avg risk score:   {wh_stats['avg_risk_score']:.1f}")

    audit_count = engine.audit_log.count()
    print(f"  Audit trail: {audit_count} events logged")


if __name__ == "__main__":
    main()
