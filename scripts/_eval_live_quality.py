"""
Live quality evaluation — runs 12 diverse queries against the running server
and captures detailed metrics for every response.
"""

import asyncio
import json
import time
import httpx

BASE = "http://127.0.0.1:8000"

# ── 8 Chat queries (diverse topics, complexity, specificity) ──────────────
CHAT_QUERIES = [
    {
        "id": "C1",
        "label": "Specific treaty article",
        "payload": {
            "question": "What does UNCLOS Article 76 say about continental shelf rights?",
            "use_web": True,
        },
    },
    {
        "id": "C2",
        "label": "Country-specific policy",
        "payload": {
            "question": "What is Russia's Northern Sea Route policy and legal basis for controlling transit?",
            "use_web": True,
        },
    },
    {
        "id": "C3",
        "label": "Multi-country comparison",
        "payload": {
            "question": "How do Norway and Russia differ in their Arctic maritime boundary claims?",
            "use_web": True,
        },
    },
    {
        "id": "C4",
        "label": "Military/operational",
        "payload": {
            "question": "What are the legal constraints on military exercises in the Arctic under international law?",
            "use_web": True,
        },
    },
    {
        "id": "C5",
        "label": "Environmental law",
        "payload": {
            "question": "What environmental protections apply to Arctic shipping under the Polar Code?",
            "use_web": True,
        },
    },
    {
        "id": "C6",
        "label": "Indigenous rights",
        "payload": {
            "question": "What rights do indigenous peoples have under international law regarding Arctic resource extraction?",
            "use_web": True,
        },
    },
    {
        "id": "C7",
        "label": "Narrow factual",
        "payload": {
            "question": "Which countries have ratified UNCLOS and which have not?",
            "use_web": True,
        },
    },
    {
        "id": "C8",
        "label": "Contemporary dispute",
        "payload": {
            "question": "What is the legal status of the Svalbard fisheries protection zone?",
            "use_web": True,
        },
    },
]

# ── 4 Scenario queries (different complexity and actors) ──────────────────
SCENARIO_QUERIES = [
    {
        "id": "S1",
        "label": "Bilateral naval confrontation",
        "payload": {
            "scenario_text": "A US Navy destroyer conducts a freedom of navigation operation through the Northern Sea Route without requesting Russian permission. Russia scrambles jets and orders the vessel to leave.",
            "use_web": True,
            "persona": "commander",
        },
    },
    {
        "id": "S2",
        "label": "Resource dispute",
        "payload": {
            "scenario_text": "Denmark submits a claim to the UN Commission on the Limits of the Continental Shelf asserting that the Lomonosov Ridge extends Danish sovereign rights to the North Pole. Russia and Canada file counter-claims over the same seabed area.",
            "use_web": True,
            "persona": "analyst",
        },
    },
    {
        "id": "S3",
        "label": "Environmental incident",
        "payload": {
            "scenario_text": "A Chinese research vessel conducting scientific surveys in Norway's exclusive economic zone near Svalbard refuses to share data with Norwegian authorities, citing freedom of scientific research under UNCLOS.",
            "use_web": True,
            "persona": "commander",
        },
    },
    {
        "id": "S4",
        "label": "Multi-actor treaty tension",
        "payload": {
            "scenario_text": "Finland and Sweden, as new NATO members, propose joint military exercises in the Arctic near the Russian border. Russia warns this violates the spirit of the Arctic Council cooperation framework.",
            "use_web": True,
            "persona": "planner",
        },
    },
]


def grade_chat(qid: str, label: str, data: dict) -> dict:
    """Extract quality metrics from a chat response."""
    status = data.get("status", "error")
    answer = data.get("answer", "")
    citations = data.get("citations", [])
    citation_details = data.get("citation_details", [])
    diag = data.get("diagnostics", {})
    verifier = diag.get("verifier", {})
    cost_info = diag.get("cost", {})
    reasoning = data.get("reasoning_trace", [])

    # Tier breakdown
    tiers = {}
    for cd in citation_details:
        t = cd.get("tier", "unknown")
        tiers[t] = tiers.get(t, 0) + 1

    # Answer quality heuristics
    answer_len = len(answer)
    has_legal_refs = any(
        kw in answer.lower()
        for kw in [
            "article",
            "unclos",
            "treaty",
            "convention",
            "protocol",
            "law of the sea",
            "jurisdiction",
            "sovereign",
            "exclusive economic zone",
            "eez",
        ]
    )
    has_specifics = any(
        kw in answer.lower()
        for kw in [
            "nautical miles",
            "200",
            "continental shelf",
            "clcs",
            "imo",
            "ratif",
            "signator",
            "polar code",
        ]
    )

    return {
        "id": qid,
        "label": label,
        "type": "chat",
        "status": status,
        "answer_length": answer_len,
        "citations_count": len(citations),
        "citation_tiers": tiers,
        "has_legal_refs": has_legal_refs,
        "has_specifics": has_specifics,
        "verified": verifier.get("ok"),
        "verifier_issues": verifier.get("issues", []),
        "total_ms": diag.get("total_ms"),
        "llm_calls": cost_info.get("llm_calls"),
        "cost_usd": cost_info.get("total_cost_usd"),
        "reranked": diag.get("reranked"),
        "reasoning_stages": len(reasoning),
        "web_chunks": diag.get("web_chunks"),
        "curated_error": diag.get("curated_error"),
        "answer_preview": answer[:250],
    }


def grade_scenario(qid: str, label: str, data: dict) -> dict:
    """Extract quality metrics from a scenario response."""
    status = data.get("status", "error")
    diag = data.get("diagnostics", {})
    cost_info = diag.get("cost", {})
    risk = data.get("risk", {})
    reasoning = data.get("reasoning_trace", [])

    citation_details = data.get("citation_details", [])
    tiers = {}
    for cd in citation_details:
        t = cd.get("tier", "unknown")
        tiers[t] = tiers.get(t, 0) + 1

    bluf = data.get("bluf", "")
    key_findings = data.get("key_findings", [])
    rec_actions = data.get("recommended_actions", [])
    legal_caveats = data.get("legal_caveats", [])
    evidence_gaps = data.get("evidence_gaps", [])
    assessments = data.get("assessments", [])
    conflicts = data.get("structured_conflicts", [])
    violations = data.get("violations_by_country", {})
    parsed_actions = data.get("parsed_actions", [])

    # Quality heuristics
    has_bluf = len(bluf) > 50
    has_actionable = len(rec_actions) > 0
    has_legal_caveats = len(legal_caveats) > 0
    len(evidence_gaps) > 0

    # Confidence distribution
    confidences = [
        a.get("confidence", 0)
        for a in assessments
        if isinstance(a.get("confidence"), (int, float))
    ]
    avg_confidence = sum(confidences) / len(confidences) if confidences else 0

    total_violations = sum(len(v) for v in violations.values())

    return {
        "id": qid,
        "label": label,
        "type": "scenario",
        "status": status,
        "parsed_actions": len(parsed_actions),
        "assessments": len(assessments),
        "avg_confidence": round(avg_confidence, 2),
        "violations": total_violations,
        "conflicts": len(conflicts),
        "risk_score": risk.get("risk_score"),
        "risk_level": risk.get("risk_level"),
        "bluf_length": len(bluf),
        "has_bluf": has_bluf,
        "key_findings": len(key_findings),
        "recommended_actions": len(rec_actions),
        "legal_caveats": len(legal_caveats),
        "evidence_gaps": len(evidence_gaps),
        "has_actionable": has_actionable,
        "has_legal_caveats": has_legal_caveats,
        "citations_count": len(data.get("citations", [])),
        "citation_tiers": tiers,
        "total_ms": diag.get("total_ms"),
        "llm_calls": cost_info.get("llm_calls"),
        "cost_usd": cost_info.get("total_cost_usd"),
        "reasoning_stages": len(reasoning),
        "analysis_mode": data.get("analysis_mode"),
        "bluf_preview": bluf[:250],
    }


async def run_chat_query(client: httpx.AsyncClient, q: dict) -> dict:
    qid, label, payload = q["id"], q["label"], q["payload"]
    print(f"  [{qid}] Sending: {label}...")
    try:
        t0 = time.time()
        resp = await client.post(f"{BASE}/chat", json=payload)
        wall = round((time.time() - t0) * 1000)
        if resp.status_code == 200:
            result = grade_chat(qid, label, resp.json())
            result["wall_ms"] = wall
            result["http_status"] = 200
            print(
                f"  [{qid}] Done: status={result['status']}, citations={result['citations_count']}, {wall}ms"
            )
            return result
        else:
            print(f"  [{qid}] HTTP {resp.status_code}: {resp.text[:100]}")
            return {
                "id": qid,
                "label": label,
                "type": "chat",
                "http_status": resp.status_code,
                "error": resp.text[:200],
            }
    except Exception as e:
        print(f"  [{qid}] EXCEPTION: {e}")
        return {
            "id": qid,
            "label": label,
            "type": "chat",
            "http_status": 0,
            "error": str(e),
        }


async def run_scenario_query(client: httpx.AsyncClient, q: dict) -> dict:
    qid, label, payload = q["id"], q["label"], q["payload"]
    print(f"  [{qid}] Sending: {label}...")
    try:
        t0 = time.time()
        resp = await client.post(f"{BASE}/scenario/analyze", json=payload)
        wall = round((time.time() - t0) * 1000)
        if resp.status_code == 200:
            result = grade_scenario(qid, label, resp.json())
            result["wall_ms"] = wall
            result["http_status"] = 200
            print(
                f"  [{qid}] Done: status={result['status']}, assessments={result['assessments']}, {wall}ms"
            )
            return result
        else:
            print(f"  [{qid}] HTTP {resp.status_code}: {resp.text[:100]}")
            return {
                "id": qid,
                "label": label,
                "type": "scenario",
                "http_status": resp.status_code,
                "error": resp.text[:200],
            }
    except Exception as e:
        print(f"  [{qid}] EXCEPTION: {e}")
        return {
            "id": qid,
            "label": label,
            "type": "scenario",
            "http_status": 0,
            "error": str(e),
        }


async def main():
    print("=" * 70)
    print("ARCTIC POLICY INTELLIGENCE — LIVE QUALITY EVALUATION")
    print("=" * 70)

    results = []

    async with httpx.AsyncClient(timeout=300.0) as client:
        # Run chat queries sequentially (to avoid rate limits and get clean metrics)
        print("\n--- CHAT QUERIES (8) ---")
        for q in CHAT_QUERIES:
            r = await run_chat_query(client, q)
            results.append(r)
            await asyncio.sleep(1)  # Small gap to avoid rate-limit edge

        print("\n--- SCENARIO QUERIES (4) ---")
        for q in SCENARIO_QUERIES:
            r = await run_scenario_query(client, q)
            results.append(r)
            await asyncio.sleep(1)

    # ── Summary Report ──
    print("\n" + "=" * 70)
    print("EVALUATION REPORT")
    print("=" * 70)

    chat_results = [r for r in results if r.get("type") == "chat"]
    scenario_results = [r for r in results if r.get("type") == "scenario"]

    # Overall reliability
    total = len(results)
    http_ok = sum(1 for r in results if r.get("http_status") == 200)
    http_fail = total - http_ok
    print("\n1. RELIABILITY")
    print(f"   Total queries: {total}")
    print(f"   HTTP 200: {http_ok}/{total} ({http_ok / total * 100:.0f}%)")
    print(f"   HTTP errors: {http_fail}")

    # Chat metrics
    print(f"\n2. CHAT QUALITY ({len(chat_results)} queries)")
    ok_chats = [r for r in chat_results if r.get("http_status") == 200]
    if ok_chats:
        statuses = {}
        for r in ok_chats:
            s = r.get("status", "unknown")
            statuses[s] = statuses.get(s, 0) + 1
        print(f"   Status distribution: {statuses}")

        answered = [r for r in ok_chats if r.get("status") == "ok"]
        print(f"   Fully answered: {len(answered)}/{len(ok_chats)}")

        if answered:
            avg_citations = sum(r["citations_count"] for r in answered) / len(answered)
            avg_len = sum(r["answer_length"] for r in answered) / len(answered)
            verified_count = sum(1 for r in answered if r.get("verified"))
            legal_refs = sum(1 for r in answered if r.get("has_legal_refs"))
            specifics = sum(1 for r in answered if r.get("has_specifics"))
            avg_ms = sum(r.get("total_ms", 0) or 0 for r in answered) / len(answered)
            avg_cost = sum(r.get("cost_usd", 0) or 0 for r in answered) / len(answered)

            print(f"   Avg citations: {avg_citations:.1f}")
            print(f"   Avg answer length: {avg_len:.0f} chars")
            print(f"   Verified by LLM: {verified_count}/{len(answered)}")
            print(f"   Contains legal references: {legal_refs}/{len(answered)}")
            print(f"   Contains specific details: {specifics}/{len(answered)}")
            print(f"   Avg latency: {avg_ms:.0f}ms")
            print(f"   Avg cost: ${avg_cost:.4f}")

        # Citation tier breakdown across all answered
        all_tiers = {}
        for r in ok_chats:
            for tier, count in r.get("citation_tiers", {}).items():
                all_tiers[tier] = all_tiers.get(tier, 0) + count
        print(f"   Citation tier totals: {all_tiers}")

    # Scenario metrics
    print(f"\n3. SCENARIO QUALITY ({len(scenario_results)} queries)")
    ok_scenarios = [r for r in scenario_results if r.get("http_status") == 200]
    if ok_scenarios:
        statuses = {}
        for r in ok_scenarios:
            s = r.get("status", "unknown")
            statuses[s] = statuses.get(s, 0) + 1
        print(f"   Status distribution: {statuses}")

        has_bluf = sum(1 for r in ok_scenarios if r.get("has_bluf"))
        has_act = sum(1 for r in ok_scenarios if r.get("has_actionable"))
        has_cav = sum(1 for r in ok_scenarios if r.get("has_legal_caveats"))
        avg_assess = sum(r.get("assessments", 0) for r in ok_scenarios) / len(
            ok_scenarios
        )
        avg_conf = sum(r.get("avg_confidence", 0) for r in ok_scenarios) / len(
            ok_scenarios
        )
        avg_findings = sum(r.get("key_findings", 0) for r in ok_scenarios) / len(
            ok_scenarios
        )
        avg_citations = sum(r.get("citations_count", 0) for r in ok_scenarios) / len(
            ok_scenarios
        )
        total_violations = sum(r.get("violations", 0) for r in ok_scenarios)
        total_conflicts = sum(r.get("conflicts", 0) for r in ok_scenarios)
        avg_ms = sum(r.get("total_ms", 0) or 0 for r in ok_scenarios) / len(
            ok_scenarios
        )
        avg_cost = sum(r.get("cost_usd", 0) or 0 for r in ok_scenarios) / len(
            ok_scenarios
        )

        print(f"   Has BLUF: {has_bluf}/{len(ok_scenarios)}")
        print(f"   Has recommended actions: {has_act}/{len(ok_scenarios)}")
        print(f"   Has legal caveats: {has_cav}/{len(ok_scenarios)}")
        print(f"   Avg assessments: {avg_assess:.1f}")
        print(f"   Avg confidence: {avg_conf:.0%}")
        print(f"   Avg key findings: {avg_findings:.1f}")
        print(f"   Avg citations: {avg_citations:.1f}")
        print(f"   Total violations found: {total_violations}")
        print(f"   Total conflicts found: {total_conflicts}")
        print(f"   Avg latency: {avg_ms:.0f}ms")
        print(f"   Avg cost: ${avg_cost:.4f}")

        all_tiers = {}
        for r in ok_scenarios:
            for tier, count in r.get("citation_tiers", {}).items():
                all_tiers[tier] = all_tiers.get(tier, 0) + count
        print(f"   Citation tier totals: {all_tiers}")

    # Per-query detail table
    print("\n4. PER-QUERY DETAIL")
    print(
        f"   {'ID':<4} {'Type':<9} {'Status':<22} {'Cite':<5} {'Verified':<9} {'ms':<8} {'Cost':<8} Label"
    )
    print(
        f"   {'─' * 4} {'─' * 9} {'─' * 22} {'─' * 5} {'─' * 9} {'─' * 8} {'─' * 8} {'─' * 30}"
    )
    for r in results:
        qid = r.get("id", "?")
        qtype = r.get("type", "?")
        status = r.get("status", r.get("error", "http_err"))[:21]
        cites = r.get("citations_count", "-")
        verified = r.get("verified", "-")
        ms = r.get("total_ms") or r.get("wall_ms", "-")
        cost = r.get("cost_usd")
        cost_s = f"${cost:.4f}" if cost else "-"
        label = r.get("label", "")[:30]
        print(
            f"   {qid:<4} {qtype:<9} {status:<22} {str(cites):<5} {str(verified):<9} {str(ms):<8} {cost_s:<8} {label}"
        )

    # Previews
    print("\n5. ANSWER/BLUF PREVIEWS")
    for r in results:
        qid = r.get("id", "?")
        label = r.get("label", "")
        preview = r.get("answer_preview") or r.get("bluf_preview") or "(no output)"
        print(f"\n   [{qid}] {label}")
        # Wrap at 90 chars
        line = preview[:400]
        while len(line) > 90:
            cut = line[:90].rfind(" ")
            if cut < 40:
                cut = 90
            print(f"   {line[:cut]}")
            line = line[cut:].lstrip()
        if line:
            print(f"   {line}")

    # Save raw results
    with open("scripts/_eval_results.json", "w") as f:
        json.dump(results, f, indent=2, default=str)
    print("\n   Raw results saved to scripts/_eval_results.json")


asyncio.run(main())
