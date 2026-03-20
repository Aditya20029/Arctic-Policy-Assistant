#!/usr/bin/env python3
"""Populate demo cache by running real scenarios against the live backend.

Usage:
    # 1. Start the backend:  uvicorn app.main:app --port 8000
    # 2. Run this script:    python scripts/populate_demo_cache.py
    #
    # Optional flags:
    #   --endpoint http://localhost:8000   (default)
    #   --api-key  <key>                   (default: reads from .env / API_KEY)

The script runs 3 demo scenarios through the full parse→confirm pipeline,
captures the responses, and saves them as demo cache files in data/demo_runs/.
These files are served instantly when DEMO_MODE=true, avoiding LLM calls
during live demonstrations.
"""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv()

DEMO_SCENARIOS = [
    {
        "text": (
            "Russia sends military icebreakers through the Northern Sea Route "
            "near Norwegian waters, claiming sovereign transit rights under "
            "Russian domestic law."
        ),
        "label": "NSR Military Transit",
    },
    {
        "text": (
            "Norway detains a Spanish fishing vessel in the Svalbard fisheries "
            "protection zone for violating catch quotas."
        ),
        "label": "Svalbard Fishing Dispute",
    },
    {
        "text": (
            "China establishes a new polar research station in Svalbard and "
            "begins conducting dual-use oceanographic and seabed mapping surveys "
            "near Norway's continental shelf claim area."
        ),
        "label": "China Svalbard Research",
    },
]


def cache_key(scenario_text: str) -> str:
    """Match app.demo._cache_key exactly."""
    normalized = " ".join(scenario_text.lower().split())
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def run_scenario(
    client: httpx.Client, scenario: dict, headers: dict
) -> tuple[dict, dict] | None:
    """Run a scenario through parse → confirm and return (parse_result, confirm_result)."""
    label = scenario["label"]
    text = scenario["text"]
    key = cache_key(text)

    print(f"\n{'=' * 60}")
    print(f"  {label}")
    print(f"  Hash key: {key}")
    print(f"{'=' * 60}")

    # Phase 1: Parse
    print("  [1/2] Parsing scenario...")
    t0 = time.time()
    try:
        resp = client.post(
            "/scenario/parse",
            json={"scenario_text": text},
            headers=headers,
            timeout=30.0,
        )
        resp.raise_for_status()
    except Exception as e:
        print(f"  ✗ Parse failed: {e}")
        return None

    parse_result = resp.json()
    parse_ms = round((time.time() - t0) * 1000)
    countries = parse_result.get("countries", [])
    actions = parse_result.get("actions", [])
    session_id = parse_result.get("session_id")
    print(
        f"  ✓ Parsed in {parse_ms}ms: {len(countries)} countries, {len(actions)} actions"
    )

    # Cap countries to keep pipeline runtime manageable for demos
    MAX_COUNTRIES = 4
    if len(countries) > MAX_COUNTRIES:
        print(
            f"  ⚠ Capping countries from {len(countries)} to {MAX_COUNTRIES}: {countries[:MAX_COUNTRIES]}"
        )
        countries = countries[:MAX_COUNTRIES]

    if not session_id:
        print("  ✗ No session_id returned")
        return None

    # Phase 2: Confirm
    print("  [2/2] Running full pipeline...")
    t1 = time.time()
    try:
        resp = client.post(
            "/scenario/confirm",
            json={
                "session_id": session_id,
                "scenario_summary": parse_result.get("scenario_summary", ""),
                "countries": countries,
                "actions": actions,
                "use_web": False,
                "include_evidence": True,
                "risk_profile": "balanced",
            },
            headers=headers,
            timeout=300.0,  # pipeline can take 2-3 min with many countries
        )
        resp.raise_for_status()
    except Exception as e:
        print(f"  ✗ Confirm failed: {e}")
        return None

    confirm_result = resp.json()
    confirm_ms = round((time.time() - t1) * 1000)
    status = confirm_result.get("status", "unknown")
    n_assess = len(confirm_result.get("assessments", []))
    risk = confirm_result.get("risk", {}).get("overall", "?")
    print(
        f"  ✓ Pipeline complete in {confirm_ms}ms: status={status}, {n_assess} assessments, risk={risk}"
    )

    return parse_result, confirm_result


def save_cache(
    scenario_text: str, parse_result: dict, confirm_result: dict, output_dir: Path
) -> None:
    """Save parse + confirm results to demo cache files."""
    key = cache_key(scenario_text)
    output_dir.mkdir(parents=True, exist_ok=True)

    parse_path = output_dir / f"{key}_parse.json"
    confirm_path = output_dir / f"{key}_confirm.json"

    parse_path.write_text(json.dumps(parse_result, default=str, indent=2))
    confirm_path.write_text(json.dumps(confirm_result, default=str, indent=2))

    parse_kb = round(parse_path.stat().st_size / 1024, 1)
    confirm_kb = round(confirm_path.stat().st_size / 1024, 1)
    print(
        f"  → Saved: {parse_path.name} ({parse_kb}KB), {confirm_path.name} ({confirm_kb}KB)"
    )


def main():
    parser = argparse.ArgumentParser(
        description="Populate demo cache with real pipeline results"
    )
    parser.add_argument(
        "--endpoint", default="http://localhost:8000", help="Backend URL"
    )
    parser.add_argument("--api-key", default=None, help="API key (default: from .env)")
    parser.add_argument("--output", default="data/demo_runs", help="Output directory")
    args = parser.parse_args()

    api_key = args.api_key or os.getenv("API_KEY", "")
    headers = {"x-api-key": api_key} if api_key else {}

    output_dir = Path(args.output)

    print(f"Endpoint: {args.endpoint}")
    print(f"Output:   {output_dir}")
    print(f"API key:  {'configured' if api_key else 'not set (auth may fail)'}")
    print(f"Scenarios: {len(DEMO_SCENARIOS)}")

    # Health check
    try:
        with httpx.Client(base_url=args.endpoint) as client:
            health = client.get("/health").json()
            print(
                f"Backend:  {health.get('status', '?')} (model: {health.get('answer_model', '?')})"
            )

            succeeded = 0
            failed = 0
            for scenario in DEMO_SCENARIOS:
                result = run_scenario(client, scenario, headers)
                if result:
                    parse_result, confirm_result = result
                    save_cache(
                        scenario["text"], parse_result, confirm_result, output_dir
                    )
                    succeeded += 1
                else:
                    failed += 1

    except httpx.ConnectError:
        print(f"\n✗ Cannot connect to {args.endpoint}")
        print("  Start the backend first: uvicorn app.main:app --port 8000")
        sys.exit(1)

    print(f"\n{'=' * 60}")
    print(f"  Done: {succeeded} cached, {failed} failed")
    print(f"  Files in: {output_dir}/")
    print(f"{'=' * 60}")

    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
