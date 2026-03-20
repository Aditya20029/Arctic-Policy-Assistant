#!/usr/bin/env python3
"""Fire 6 queries at /scenario/analyze with different scopes and print results."""

import sys
import time
import httpx

BASE = "http://localhost:8000"

QUERIES = [
    {
        "label": "Q1  Narrow legal (single country, curated-only)",
        "payload": {
            "scenario_text": "A US Coast Guard cutter enforces fisheries regulations against a foreign vessel in the Bering Strait. What legal authorities govern this enforcement action under US domestic law and UNCLOS?",
            "use_web": False,
            "include_evidence": False,
            "persona": "commander",
        },
    },
    {
        "label": "Q2  Broad multi-country (3+ actors, web on)",
        "payload": {
            "scenario_text": "Russia announces new mandatory pilotage requirements for the Northern Sea Route. Norway, Denmark, and the US file diplomatic protests citing freedom of navigation. China supports Russia's position. Evaluate the legal positions of all parties.",
            "use_web": True,
            "include_evidence": False,
            "persona": "analyst",
        },
    },
    {
        "label": "Q3  Contested treaty interpretation",
        "payload": {
            "scenario_text": "Canada declares the Northwest Passage as internal waters and requires all transiting vessels to obtain Canadian permission. The US and EU challenge this classification under UNCLOS Article 38 transit passage rights. Assess the legal merits of each side.",
            "use_web": True,
            "include_evidence": False,
            "persona": "commander",
        },
    },
    {
        "label": "Q4  Niche / low-evidence (expect tier-3 caps)",
        "payload": {
            "scenario_text": "Finland and Sweden propose a joint Arctic railway connecting Rovaniemi to Kirkenes through Sami indigenous territories. What international legal obligations apply regarding indigenous rights under ILO Convention 169 and the UN Declaration on the Rights of Indigenous Peoples?",
            "use_web": True,
            "include_evidence": False,
            "persona": "analyst",
        },
    },
    {
        "label": "Q5  DAPSE mode (actor's own docs only)",
        "payload": {
            "scenario_text": "Russia deploys nuclear-powered icebreakers to escort commercial vessels through the Northern Sea Route and charges transit fees. Evaluate Russia's legal authority to regulate this waterway.",
            "use_web": False,
            "include_evidence": False,
            "dapse_mode": True,
            "persona": "planner",
        },
    },
    {
        "label": "Q6  Operational planning (military focus)",
        "payload": {
            "scenario_text": "NATO plans a large-scale military exercise in the Norwegian Sea near Russia's Northern Fleet bases at Murmansk. Russia objects and declares a naval exclusion zone. What are the legal constraints on both sides under international law?",
            "use_web": True,
            "include_evidence": False,
            "persona": "planner",
        },
    },
]


def fmt_scorecard(sc):
    lines = []
    keys = [
        ("primary_authority_present", "Primary authority"),
        ("invalid_cites_dropped", "Cites stripped"),
        ("bullets_dropped_no_cite", "Findings dropped"),
        ("coas_downgraded", "COAs downgraded"),
        ("decision_rows_dropped", "Matrix rows dropped"),
        ("tier3_confidence_caps_applied", "Tier-3 caps"),
        ("tier3_verdict_downgrades", "Verdict downgrades"),
        ("law_tag_violations", "LAW violations"),
        ("law_tag_downgrades", "LAW downgrades"),
        ("snippet_provenance_failures", "Provenance fails"),
        ("evidence_gaps_count", "Evidence gaps"),
        ("no_primary_authority_policy_applied", "No-authority policy"),
    ]
    for k, lbl in keys:
        v = sc.get(k)
        if v is not None:
            flag = (
                " ⚠"
                if (
                    isinstance(v, bool)
                    and v is True
                    and k
                    in (
                        "no_primary_authority_policy_applied",
                        "claim_audit_unsupported_bluf",
                    )
                )
                or (
                    isinstance(v, (int, float))
                    and v > 0
                    and k not in ("primary_authority_present",)
                )
                or (k == "primary_authority_present" and v is False)
                else ""
            )
            lines.append(f"    {lbl:<28} {v}{flag}")
    mix = sc.get("authority_mix", {})
    if mix:
        lines.append(
            f"    {'Authority mix':<28} T1={mix.get('tier1', 0)}  T2={mix.get('tier2', 0)}  T3={mix.get('tier3', 0)}"
        )
    return "\n".join(lines)


def main():
    results = []
    for i, q in enumerate(QUERIES):
        print(f"\n{'=' * 72}")
        print(f"  {q['label']}")
        print(f"{'=' * 72}")
        print(f"  Text: {q['payload']['scenario_text'][:100]}...")
        print(
            f"  Web: {q['payload'].get('use_web', True)}  DAPSE: {q['payload'].get('dapse_mode', False)}  Persona: {q['payload'].get('persona', 'commander')}"
        )
        sys.stdout.flush()

        t0 = time.time()
        try:
            resp = httpx.post(
                f"{BASE}/scenario/analyze", json=q["payload"], timeout=300
            )
            elapsed = time.time() - t0

            if resp.status_code != 200:
                print(f"  ✗ HTTP {resp.status_code}: {resp.text[:200]}")
                results.append(
                    {"label": q["label"], "status": "ERROR", "http": resp.status_code}
                )
                continue

            data = resp.json()
        except Exception as e:
            elapsed = time.time() - t0
            print(f"  ✗ Exception: {e}")
            results.append(
                {"label": q["label"], "status": "EXCEPTION", "error": str(e)}
            )
            continue

        verdict = data.get("verdict", "—")
        confidence = data.get("confidence", "—")
        summary = data.get("defensibility_summary", "")
        sc = data.get("defensibility_scorecard", {})
        diag = data.get("diagnostics", {})
        n_findings = len(data.get("key_findings", []))
        n_coas = len(data.get("recommended_actions", []))
        n_assess = len(data.get("assessments", []))
        countries = data.get("countries_evaluated", [])

        print(f"\n  ✓ {elapsed:.1f}s")
        print(f"  Verdict:     {verdict}")
        print(f"  Confidence:  {confidence}")
        print(f"  Countries:   {', '.join(countries) if countries else '—'}")
        print(f"  Findings:    {n_findings}   COAs: {n_coas}   Assessments: {n_assess}")
        print(f"  Summary:     {summary}")
        print()
        if sc:
            print("  Scorecard:")
            print(fmt_scorecard(sc))
        print()
        # Diagnostics highlights
        obj_batches = diag.get("objective_batches_created", "—")
        eval_budget = diag.get("eval_token_budget", "—")
        total_ms = diag.get("total_ms", "—")
        ret_ms = diag.get("retrieval_ms", "—")
        eval_ms = diag.get("eval_ms", "—")
        compose_ms = diag.get("compose_ms", "—")
        print(
            f"  Timing:      total={total_ms}ms  retrieval={ret_ms}ms  eval={eval_ms}ms  compose={compose_ms}ms"
        )
        print(f"  Eval:        batches={obj_batches}  token_budget={eval_budget}")

        results.append(
            {
                "label": q["label"],
                "status": "OK",
                "elapsed": round(elapsed, 1),
                "verdict": verdict,
                "confidence": confidence,
                "findings": n_findings,
                "coas": n_coas,
                "scorecard_clean": sc.get("invalid_cites_dropped", 0) == 0
                and sc.get("bullets_dropped_no_cite", 0) == 0,
                "primary_authority": sc.get("primary_authority_present"),
                "tier3_caps": sc.get("tier3_confidence_caps_applied", 0),
            }
        )

    # Summary table
    print(f"\n\n{'=' * 72}")
    print("  SUMMARY")
    print(f"{'=' * 72}")
    print(
        f"  {'Query':<50} {'Status':<8} {'Time':>6} {'Verd':>6} {'Conf':>6} {'PriAuth':>8} {'T3Cap':>6} {'Clean':>6}"
    )
    print(
        f"  {'-' * 50} {'-' * 8} {'-' * 6} {'-' * 6} {'-' * 6} {'-' * 8} {'-' * 6} {'-' * 6}"
    )
    for r in results:
        if r["status"] != "OK":
            print(f"  {r['label']:<50} {r['status']:<8}")
            continue
        print(
            f"  {r['label']:<50} {'OK':<8} {r['elapsed']:>5.1f}s {str(r['verdict'])[:6]:>6} {str(r['confidence'])[:6]:>6} {str(r.get('primary_authority', '—')):>8} {r.get('tier3_caps', 0):>6} {'✓' if r.get('scorecard_clean') else '⚠':>6}"
        )
    print()


if __name__ == "__main__":
    main()
