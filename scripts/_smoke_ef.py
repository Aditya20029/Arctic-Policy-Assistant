"""Smoke test: evidence-first claim composition on N scenarios."""

import json
import sys
import requests
import time

idx_start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
idx_end = int(sys.argv[2]) if len(sys.argv) > 2 else 5

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

results = []

for idx in range(idx_start, min(idx_end, len(scenarios))):
    scenario = scenarios[idx]["scenario"]
    print(f"\n{'=' * 100}")
    print(f"[{idx}] {scenario[:120]}...")
    print(f"{'=' * 100}")
    t0 = time.time()
    try:
        resp = requests.post(
            "http://127.0.0.1:8000/scenario/analyze",
            json={"scenario_text": scenario, "use_web": True, "include_evidence": True},
            timeout=300,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"  ERROR {resp.status_code}: {resp.text[:200]}")
            results.append({"idx": idx, "status": "error", "elapsed": elapsed})
            continue

        data = resp.json()

        # Evidence assertions
        ea_list = data.get("evidence_assertions", [])
        print(f"\n  EVIDENCE ASSERTIONS ({len(ea_list)}):")
        for ea in ea_list[:10]:
            labels = ", ".join(ea.get("eligible_labels", []))
            mode = ea.get("assertion_mode", "?")
            tier = ea.get("best_authority_sub_tier", "?")
            conf = ea.get("confidence", 0)
            raw_conf = ea.get("raw_confidence", 0)
            topic = ea.get("topic_cluster", "?")
            text = ea.get("assertion_text", "")[:100]
            n_spans = len(ea.get("evidence_spans", []))
            print(
                f"    [{ea['assertion_id']}] {mode} | {tier} | conf={conf:.2f}(raw={raw_conf:.2f}) | {labels}"
            )
            print(f"      topic={topic} | spans={n_spans}")
            print(f'      "{text}"')

        # Structured findings
        sf_list = data.get("structured_findings", [])
        print(f"\n  STRUCTURED FINDINGS ({len(sf_list)}):")
        for sf in sf_list[:10]:
            label = sf.get("draft_label", "?")
            ctype = sf.get("claim_type", "?")
            support = sf.get("support_type", "?")
            auth_req = sf.get("authority_requirement", "?")
            eids = sf.get("evidence_ids", [])
            text = sf.get("claim_text", "")[:120]
            reason = sf.get("reasoning_note", "")[:80]
            print(
                f"    [{sf['claim_id']}] [{label}] type={ctype} support={support} auth={auth_req}"
            )
            print(f"      evidence_ids={eids}")
            print(f'      "{text}"')
            if reason:
                print(f"      reason: {reason}")

        # Key findings (classic, for comparison)
        kf = data.get("key_findings", [])
        print(f"\n  KEY FINDINGS ({len(kf)}):")
        for f in kf[:5]:
            if isinstance(f, dict):
                print(f"    {f.get('tag', '?'):12s} | {f.get('finding', str(f))[:100]}")
            else:
                print(f"    {str(f)[:120]}")

        # BLUF
        bluf = data.get("bluf", "")
        print(f"\n  BLUF: {bluf[:200]}...")

        # Evidence synthesis diagnostics
        diag = data.get("diagnostics", {})
        es_diag = diag.get("evidence_synthesis", {})
        if es_diag:
            print("\n  SYNTHESIS DIAGNOSTICS:")
            print(
                f"    time={es_diag.get('synthesis_time_s', '?')}s | clusters={es_diag.get('total_clusters', '?')} | assertions={es_diag.get('total_assertions', '?')}"
            )
            print(f"    modes={es_diag.get('assertion_modes', {})}")
            print(f"    tiers={es_diag.get('assertion_tiers', {})}")
            corrections = es_diag.get("validator_corrections", [])
            if corrections:
                print(f"    corrections ({len(corrections)}):")
                for c in corrections[:5]:
                    print(f"      - {c}")

        # Shadow audit comparison
        shadow = diag.get("shadow_audit_comparison", {})
        if shadow:
            print("\n  SHADOW COMPARISON:")
            print(
                f"    shadow_unsupported={shadow.get('shadow_unsupported_claims', '?')}"
            )
            print(f"    ef_groundings={shadow.get('ef_grounding_count', '?')}")
            print(f"    shadow_groundings={shadow.get('shadow_grounding_count', '?')}")
            print(f"    overlap_jaccard={shadow.get('grounding_overlap_jaccard', '?')}")

        # Confidence decomposition
        cd = data.get("confidence_decomposition", {})
        print(
            f"\n  CONFIDENCE: composite={cd.get('composite', '?')} legal_anchor={cd.get('legal_anchor', '?')}"
        )

        # Validation: check label consistency
        print("\n  VALIDATION CHECKS:")
        # Check: [LAW] findings backed by LAW-eligible assertions
        law_findings = [sf for sf in sf_list if sf.get("draft_label") == "LAW"]
        law_ok = 0
        law_bad = 0
        ea_by_id = {ea["assertion_id"]: ea for ea in ea_list}
        for sf in law_findings:
            has_law_eligible = False
            for eid in sf.get("evidence_ids", []):
                ea = ea_by_id.get(eid, {})
                if "LAW" in ea.get("eligible_labels", []):
                    has_law_eligible = True
                    break
            if has_law_eligible:
                law_ok += 1
            else:
                law_bad += 1
                print(
                    f"    WARNING: [{sf['claim_id']}] [LAW] not backed by LAW-eligible assertion!"
                )
        if law_findings:
            print(
                f"    [LAW] validation: {law_ok} ok, {law_bad} bad out of {len(law_findings)}"
            )

        # Check: all evidence_ids reference real assertions
        valid_ea_ids = {ea["assertion_id"] for ea in ea_list}
        orphan_refs = 0
        for sf in sf_list:
            for eid in sf.get("evidence_ids", []):
                if eid not in valid_ea_ids:
                    orphan_refs += 1
        print(f"    Orphan assertion refs: {orphan_refs}")

        # Check: groundings populated
        groundings = data.get("claim_groundings", [])
        print(f"    Groundings: {len(groundings)}")

        row = {
            "idx": idx,
            "status": "ok",
            "elapsed": round(elapsed, 1),
            "assertions": len(ea_list),
            "structured_findings": len(sf_list),
            "key_findings": len(kf),
            "law_findings": len(law_findings),
            "law_ok": law_ok,
            "law_bad": law_bad,
            "orphan_refs": orphan_refs,
            "groundings": len(groundings),
            "synthesis_time": es_diag.get("synthesis_time_s", 0),
            "corrections": len(es_diag.get("validator_corrections", [])),
            "shadow": shadow,
        }
        results.append(row)
        print(
            f"\n  ELAPSED: {elapsed:.1f}s (synthesis={es_diag.get('synthesis_time_s', '?')}s)"
        )

    except Exception as e:
        elapsed = time.time() - t0
        print(f"  EXCEPTION: {e}")
        results.append(
            {"idx": idx, "status": "error", "elapsed": elapsed, "error": str(e)}
        )

# Summary
print(f"\n\n{'=' * 100}")
print("EVIDENCE-FIRST SMOKE TEST SUMMARY")
print(f"{'=' * 100}")
ok = [r for r in results if r["status"] == "ok"]
print(f"  Total: {len(results)} | OK: {len(ok)} | Errors: {len(results) - len(ok)}")
if ok:
    print(f"  Avg assertions: {sum(r['assertions'] for r in ok) / len(ok):.1f}")
    print(
        f"  Avg structured findings: {sum(r['structured_findings'] for r in ok) / len(ok):.1f}"
    )
    print(
        f"  Avg synthesis time: {sum(r['synthesis_time'] for r in ok) / len(ok):.1f}s"
    )
    print(
        f"  Total [LAW] ok/bad: {sum(r['law_ok'] for r in ok)}/{sum(r['law_bad'] for r in ok)}"
    )
    print(f"  Total orphan refs: {sum(r['orphan_refs'] for r in ok)}")
    print(f"  Total corrections: {sum(r['corrections'] for r in ok)}")
    print(f"  Avg elapsed: {sum(r['elapsed'] for r in ok) / len(ok):.1f}s")

with open("data/eval/smoke_ef_results.json", "w") as f:
    json.dump(results, f, indent=2)
print("\nResults saved to data/eval/smoke_ef_results.json")
