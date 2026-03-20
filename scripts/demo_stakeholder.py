#!/usr/bin/env python3
"""
Stakeholder demo: run three representative scenarios through /scenario/analyze
and print the defensibility scorecard for each.

Usage:
    python scripts/demo_stakeholder.py [--base-url http://localhost:8000]

Scenarios:
    1. Normal — US FONOP in Arctic, well-sourced in curated DB (expect clean scorecard)
    2. Tier-3 only — niche topic forcing web-only evidence (expect confidence caps)
    3. Contested regime — conflicting treaty interpretations (expect tier enforcement labels)
"""

import argparse
import sys
import time

try:
    import httpx
except ImportError:
    print("ERROR: httpx not installed. Run: pip install httpx")
    sys.exit(1)

SCENARIOS = [
    {
        "label": "1. Normal — US FONOP in the Arctic",
        "payload": {
            "scenario_text": (
                "A US Navy destroyer conducts a freedom of navigation operation "
                "through the Northern Sea Route without requesting permission from "
                "Russia. How does this affect US legal obligations under UNCLOS?"
            ),
            "use_web": False,
            "include_evidence": False,
            "persona": "commander",
        },
    },
    {
        "label": "2. Tier-3 stress — Chinese research vessel near Svalbard",
        "payload": {
            "scenario_text": (
                "A Chinese polar research vessel conducts unannounced oceanographic "
                "surveys within Norway's exclusive economic zone near Svalbard. "
                "What are Norway's enforcement options under the Svalbard Treaty "
                "and UNCLOS?"
            ),
            "use_web": True,
            "include_evidence": False,
            "persona": "commander",
        },
    },
    {
        "label": "3. Contested regime — overlapping Arctic continental shelf claims",
        "payload": {
            "scenario_text": (
                "Russia and Denmark submit overlapping continental shelf claims "
                "to the Commission on the Limits of the Continental Shelf covering "
                "the Lomonosov Ridge. Canada objects to both submissions. "
                "Evaluate the legal positions and potential for conflict."
            ),
            "use_web": True,
            "include_evidence": False,
            "persona": "analyst",
        },
    },
]

DIVIDER = "=" * 72


def run_demo(base_url: str, api_key: str | None = None):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    print(DIVIDER)
    print("  JAG Arctic Legal Intelligence — Stakeholder Demo")
    print(DIVIDER)
    print()

    for scenario in SCENARIOS:
        label = scenario["label"]
        payload = scenario["payload"]

        print(f"▶ {label}")
        print(f"  Scenario: {payload['scenario_text'][:80]}...")
        print(f"  Web search: {'ON' if payload.get('use_web') else 'OFF'}")
        print()

        t0 = time.time()
        try:
            with httpx.Client(timeout=300) as client:
                resp = client.post(
                    f"{base_url}/scenario/analyze",
                    json=payload,
                    headers=headers,
                )
            elapsed = time.time() - t0

            if resp.status_code != 200:
                print(f"  ERROR: HTTP {resp.status_code}")
                print(f"  {resp.text[:200]}")
                print()
                continue

            data = resp.json()
        except Exception as e:
            elapsed = time.time() - t0
            print(f"  ERROR: {e}")
            print()
            continue

        # Print key results
        verdict = data.get("verdict", "—")
        confidence = data.get("confidence", "—")
        print(f"  Verdict:    {verdict}")
        print(f"  Confidence: {confidence}")
        print(f"  Latency:    {elapsed:.1f}s")
        print()

        # Defensibility scorecard
        scorecard = data.get("defensibility_scorecard", {})
        summary = data.get("defensibility_summary", "")

        if summary:
            print(f"  Summary:    {summary}")
        print()

        if scorecard:
            print("  Defensibility Scorecard:")
            # Key metrics to highlight
            highlight_keys = [
                ("primary_authority_present", "Primary authority present"),
                ("invalid_cites_dropped", "Invalid cites stripped"),
                ("bullets_dropped_no_cite", "Findings dropped (no cite)"),
                ("coas_downgraded", "COAs downgraded"),
                ("tier3_confidence_caps_applied", "Tier-3 confidence caps"),
                ("tier3_verdict_downgrades", "Tier-3 verdict downgrades"),
                ("law_tag_violations", "LAW tag violations"),
                ("snippet_provenance_failures", "Snippet provenance failures"),
                ("evidence_gaps_count", "Evidence gaps"),
                ("claim_audit_unsupported_bluf", "Unsupported BLUF"),
            ]
            for key, label in highlight_keys:
                val = scorecard.get(key)
                if val is not None:
                    flag = ""
                    if key == "primary_authority_present" and val is False:
                        flag = "  ⚠"
                    elif (
                        isinstance(val, (int, float))
                        and val > 0
                        and key != "primary_authority_present"
                    ):
                        flag = "  ⚠"
                    print(f"    {label:<35} {val}{flag}")

            # Authority mix
            mix = scorecard.get("authority_mix", {})
            if mix:
                print(
                    f"    {'Authority mix':<35} T1={mix.get('tier1', 0)} T2={mix.get('tier2', 0)} T3={mix.get('tier3', 0)}"
                )
        else:
            print("  (no scorecard in response)")

        print()
        print(DIVIDER)
        print()

    print("Demo complete.")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--base-url", default="http://localhost:8000", help="API base URL"
    )
    parser.add_argument("--api-key", default=None, help="API key (X-API-Key header)")
    args = parser.parse_args()
    run_demo(args.base_url, args.api_key)


if __name__ == "__main__":
    main()
