#!/usr/bin/env python3
"""
Arctic Policy Intelligence Engine — Example Usage

Demonstrates: engine creation, KB building, scenario evaluation, export.
Works without API keys (uses stub mode).
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from pipeline.arctic_pipeline import ArcticPolicyEngine
from config.settings import PipelineConfig


def main():
    # Create engine (uses stubs when no API key)
    config = PipelineConfig()
    config.metadata_store.db_path = ":memory:"
    config.observability.audit_db_path = ":memory:"
    config.observability.warehouse_db_path = ":memory:"
    config.indexing.embedder_type = "stub"
    config.indexing.vector_store_type = "stub"
    config.extraction.llm_provider = "none"
    config.generation.llm_provider = "none"
    config.generation.fact_extraction_provider = "none"
    
    engine = ArcticPolicyEngine(config)
    print(f"Engine status: {engine.status()['engine']}")
    print(f"  Extraction: {engine.status()['extraction_model']}")
    print(f"  Evaluation: {engine.status()['evaluation_model']}")
    print()
    
    # Run a scenario
    print("Running scenario...")
    result = engine.run_scenario(
        "Russia deploys military icebreaker fleet to Northern Sea Route "
        "and restricts foreign vessel transit without prior notification",
        countries=["United States", "Russia", "Norway"],
        enable_web_search=False,
    )
    
    # Print results
    report = result.compliance_report
    print(f"\n{'='*60}")
    print(f"RISK LEVEL: {report.risk_level.upper()} ({report.risk_score:.1f}/100)")
    print(f"Violations: {report.total_violations}")
    print(f"Supports:   {report.total_supports}")
    print(f"Conflicts:  {len(result.policy_conflicts)}")
    print(f"Precedents: {len(result.precedents_matched)}")
    print(f"{'='*60}\n")
    
    print("Executive Summary:")
    print(f"  {report.executive_summary}\n")
    
    if report.recommendations:
        print("Recommendations:")
        for rec in report.recommendations:
            print(f"  • {rec}")
        print()
    
    # Stage latencies
    print("Pipeline Latencies:")
    for stage, duration in result.stage_latencies.items():
        print(f"  {stage}: {duration:.3f}s")
    
    print(f"\nDone. Run ID: {result.run_id}")


if __name__ == "__main__":
    main()
