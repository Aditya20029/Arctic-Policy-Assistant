#!/usr/bin/env python3
"""Comprehensive backend performance evaluation.

Tests 20 queries across multiple dimensions:
  - Factual recall (specific facts from known sources)
  - Multi-country comparison
  - Temporal / historical analysis
  - Legal reasoning (UNCLOS, treaties)
  - Emerging & niche topics (newly added sources)
  - Stakeholder / indigenous rights
  - Military & security
  - Edge cases & adversarial

Captures: response time, answer length, citation count, source diversity,
confidence indicators, and qualitative assessment.
"""

import json
import logging
import time
import sys
import statistics
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

try:
    import requests
except ImportError:
    print("Installing requests...")
    import subprocess

    subprocess.check_call([sys.executable, "-m", "pip", "install", "requests", "-q"])
    import requests

BASE_URL = "http://localhost:8000"

# ── 20 EVALUATION QUERIES ──────────────────────────────────────────────────────

QUERIES = [
    # ── DIMENSION 1: FACTUAL RECALL (specific facts) ──
    # NOTE: expected_keywords can be strings (exact match) or lists of strings
    # (synonym group — any one match counts as a hit).
    {
        "id": "Q01",
        "dim": "Factual Recall",
        "question": "What year was the Arctic Council established, and which declaration founded it?",
        "expected_keywords": ["1996", "Ottawa Declaration"],
    },
    {
        "id": "Q02",
        "dim": "Factual Recall",
        "question": "What is the IMO Polar Code and when did it enter into force?",
        "expected_keywords": [
            [
                "2017",
                "January 2017",
                "1 January",
                "entered into force",
                "entry into force",
            ],
            "Polar Code",
            ["SOLAS", "safety of life", "safety standards"],
            "safety",
        ],
    },
    # ── DIMENSION 2: MULTI-COUNTRY COMPARISON ──
    {
        "id": "Q03",
        "dim": "Comparison",
        "question": "Compare the Arctic strategies of Russia, Canada, and Norway. What are the key differences in their approaches to resource development?",
        "expected_keywords": [
            "Northern Sea Route",
            [
                "Northwest Passage",
                "NWP",
                "Canadian Arctic waters",
                "internal waters",
                "Canadian sovereignty",
            ],
            [
                "continental shelf",
                "shelf claim",
                "seabed",
                "offshore",
                "oil and gas",
                "hydrocarbon",
            ],
        ],
    },
    {
        "id": "Q04",
        "dim": "Comparison",
        "question": "How do the Arctic policies of China, Japan, and South Korea differ as observer states?",
        "expected_keywords": [
            ["Polar Silk Road", "Belt and Road", "Ice Silk Road"],
            "observer",
            ["research", "scientific"],
        ],
    },
    # ── DIMENSION 3: TEMPORAL / HISTORICAL ANALYSIS ──
    {
        "id": "Q05",
        "dim": "Temporal",
        "question": "How has Arctic governance evolved from the 1996 Ottawa Declaration to the present day, including the impact of Russia's invasion of Ukraine?",
        "expected_keywords": [
            "Ottawa",
            ["ministerial", "declaration", "summit"],
            ["pause", "suspend", "frozen"],
            "Ukraine",
            "2022",
        ],
    },
    {
        "id": "Q06",
        "dim": "Temporal",
        "question": "Trace the evolution of US Arctic policy from the Bush-era NSPD-66 through Obama, Trump, and Biden administrations.",
        "expected_keywords": [
            [
                "NSPD-66",
                "NSPD 66",
                "Presidential Directive",
                "Homeland Security Presidential Directive",
            ],
            ["executive order", "presidential", "national strategy"],
            "strategy",
        ],
    },
    # ── DIMENSION 4: LEGAL REASONING ──
    {
        "id": "Q07",
        "dim": "Legal",
        "question": "Explain the legal dispute over the Northwest Passage: Canada's internal waters claim vs the US position on international straits.",
        "expected_keywords": [
            "internal waters",
            "international strait",
            "UNCLOS",
            "transit passage",
        ],
    },
    {
        "id": "Q08",
        "dim": "Legal",
        "question": "What is the legal regime governing the continental shelf claims in the Arctic under UNCLOS, and which countries have overlapping claims?",
        "expected_keywords": [
            ["Article 76", "Art. 76", "article 76"],
            "CLCS",
            ["Lomonosov Ridge", "Lomonosov", "overlapping claim"],
            "continental shelf",
        ],
    },
    {
        "id": "Q09",
        "dim": "Legal",
        "question": "What is UNCLOS Article 234 and how does it apply to Arctic shipping regulation?",
        "expected_keywords": [
            ["ice-covered areas", "ice-covered", "ice covered", "ice-covered waters"],
            [
                "pollution",
                "environmental protection",
                "marine environment",
                "pollution prevention",
            ],
            "234",
            ["coastal state", "coastal State", "littoral", "coastal"],
        ],
    },
    # ── DIMENSION 5: EMERGING & NICHE TOPICS ──
    {
        "id": "Q10",
        "dim": "Emerging",
        "question": "What are the environmental and policy implications of deep-sea mining in Arctic waters?",
        "expected_keywords": [
            ["seabed", "sea-bed", "deep-sea", "deep sea"],
            [
                "ISA",
                "International Seabed Authority",
                "seabed authority",
                "UNCLOS Part XI",
            ],
            ["mineral", "mining", "extraction"],
            "environmental",
        ],
    },
    {
        "id": "Q11",
        "dim": "Emerging",
        "question": "What is the BBNJ Treaty and what are its implications for Arctic marine biodiversity?",
        "expected_keywords": [
            ["biodiversity beyond national jurisdiction", "BBNJ", "biodiversity"],
            ["high seas", "beyond national jurisdiction", "ABNJ"],
            ["marine genetic", "marine biological", "genetic resources"],
        ],
    },
    {
        "id": "Q12",
        "dim": "Emerging",
        "question": "Discuss the risks and policy responses to Arctic methane release and permafrost thaw as climate tipping points.",
        "expected_keywords": [
            "methane",
            "permafrost",
            [
                "tipping point",
                "tipping element",
                "threshold",
                "irreversible",
                "feedback loop",
                "cascading",
            ],
            ["greenhouse", "warming", "climate change"],
        ],
    },
    # ── DIMENSION 6: STAKEHOLDER & INDIGENOUS RIGHTS ──
    {
        "id": "Q13",
        "dim": "Indigenous",
        "question": "What role do indigenous peoples play in Arctic governance, and how is free, prior, and informed consent (FPIC) implemented?",
        "expected_keywords": [
            "Permanent Participants",
            ["Inuit", "Indigenous peoples", "Indigenous"],
            "FPIC",
            ["self-determination", "self-governance", "autonomy", "rights"],
        ],
    },
    {
        "id": "Q14",
        "dim": "Indigenous",
        "question": "How does the Circumpolar Inuit Declaration on Sovereignty relate to state sovereignty claims in the Arctic?",
        "expected_keywords": [
            "Inuit",
            "sovereignty",
            "Circumpolar",
            ["ICC", "Inuit Circumpolar Council", "Inuit Circumpolar"],
        ],
    },
    # ── DIMENSION 7: MILITARY & SECURITY ──
    {
        "id": "Q15",
        "dim": "Security",
        "question": "What is Russia's military buildup in the Arctic, and how have NATO allies responded?",
        "expected_keywords": [
            ["military", "militarized", "militarization"],
            ["base", "bases", "installation", "airfield"],
            "NATO",
            ["Northern Fleet", "naval fleet", "Kola", "submarine"],
        ],
    },
    {
        "id": "Q16",
        "dim": "Security",
        "question": "Compare the icebreaker fleets of Russia, the United States, and Canada. Why is icebreaker capacity strategically important?",
        "expected_keywords": [
            "icebreaker",
            ["Polar Security Cutter", "PSC", "heavy icebreaker", "new icebreaker"],
            ["nuclear", "nuclear-powered"],
            "fleet",
        ],
    },
    # ── DIMENSION 8: ENVIRONMENTAL ──
    {
        "id": "Q17",
        "dim": "Environmental",
        "question": "What are the main environmental threats from increased Arctic shipping, and how does the IMO's HFO ban address them?",
        "expected_keywords": [
            "heavy fuel oil",
            "HFO",
            "black carbon",
            ["oil spill", "spill", "pollution risk", "contamination"],
        ],
    },
    {
        "id": "Q18",
        "dim": "Environmental",
        "question": "What is the status of nuclear waste remediation in the Kola Peninsula and Kara Sea?",
        "expected_keywords": [
            "nuclear",
            "Kola",
            ["radioactive", "radiation", "contamination"],
            ["remediation", "cleanup", "decommission"],
        ],
    },
    # ── DIMENSION 9: REGIONAL GOVERNANCE ──
    {
        "id": "Q19",
        "dim": "Governance",
        "question": "What is the Svalbard Treaty and what are the current disputes over its interpretation regarding resource rights?",
        "expected_keywords": [
            ["Spitsbergen", "Svalbard Treaty", "1920 treaty"],
            "1920",
            ["equal rights", "non-discriminatory", "equal access"],
            [
                "fisheries protection zone",
                "fisheries",
                "fishing rights",
                "maritime zone",
            ],
        ],
    },
    # ── DIMENSION 10: CROSS-CUTTING / COMPLEX ──
    {
        "id": "Q20",
        "dim": "Complex",
        "question": "Analyze the geopolitical implications of Greenland's potential independence, considering US interest, Danish sovereignty, Chinese investment, and Arctic resource access.",
        "expected_keywords": [
            "Greenland",
            "independence",
            "Denmark",
            ["rare earth", "mineral", "resource"],
            "strategic",
        ],
    },
]


def evaluate_query(q: dict, max_retries: int = 2) -> dict:
    """Send a query and capture performance metrics. Retries on timeout/error."""
    for attempt in range(max_retries + 1):
        result = _evaluate_query_once(q)
        if result["status"] == "OK":
            return result
        if attempt < max_retries:
            print(
                f"    ⟳ Retry {attempt + 1}/{max_retries} (got {result['status']})..."
            )
            time.sleep(3)
    return result  # return last attempt


def _evaluate_query_once(q: dict) -> dict:
    """Single attempt at evaluating a query."""
    start = time.time()
    try:
        resp = requests.post(
            f"{BASE_URL}/chat",
            json={"question": q["question"], "use_web": False},
            timeout=120,
        )
        elapsed = time.time() - start

        if resp.status_code != 200:
            return {
                **q,
                "status": "ERROR",
                "http_code": resp.status_code,
                "elapsed_s": round(elapsed, 1),
                "error": resp.text[:200],
            }

        data = resp.json()
        answer = data.get("answer", "")
        sources = data.get("citation_details", []) or data.get("sources", [])

        # Count keyword hits (supports synonym groups: list-of-strings where any match counts)
        answer_lower = answer.lower()

        def _kw_match(kw_entry, text: str) -> bool:
            """Check if a keyword entry matches the text.
            kw_entry can be a string or a list of synonym strings."""
            if isinstance(kw_entry, list):
                return any(syn.lower() in text for syn in kw_entry)
            return kw_entry.lower() in text

        def _kw_label(kw_entry) -> str:
            """Return a display label for a keyword entry."""
            if isinstance(kw_entry, list):
                return f"[{'|'.join(kw_entry)}]"
            return kw_entry

        keyword_hits = [
            kw for kw in q.get("expected_keywords", []) if _kw_match(kw, answer_lower)
        ]
        keyword_coverage = (
            len(keyword_hits) / len(q["expected_keywords"])
            if q["expected_keywords"]
            else 1.0
        )

        # Extract unique source domains
        source_domains = set()
        for s in sources:
            url = s.get("url", "") or s.get("canonical_url", "")
            if url:
                from urllib.parse import urlparse

                try:
                    source_domains.add(urlparse(url).netloc)
                except Exception as e:
                    log.warning("Failed to parse source URL %s: %s", url, e)

        # Extract diagnostics
        diag = data.get("diagnostics", {})
        cost_info = diag.get("cost", {})
        retrieval_mode = diag.get("retrieval_mode", "unknown")
        curated_final = diag.get("curated_final", 0)
        curated_sources_used = diag.get("curated_sources", 0)
        rerank_top = diag.get("rerank_top", 0)
        total_ms = diag.get("total_ms", 0)
        verifier_ok = diag.get("verifier", {}).get("ok", None)

        return {
            "id": q["id"],
            "dim": q["dim"],
            "status": "OK",
            "elapsed_s": round(elapsed, 1),
            "answer_len": len(answer),
            "answer_words": len(answer.split()),
            "source_count": len(sources),
            "unique_domains": len(source_domains),
            "keyword_hits": len(keyword_hits),
            "keyword_total": len(q["expected_keywords"]),
            "keyword_coverage": round(keyword_coverage * 100),
            "keywords_found": [_kw_label(kw) for kw in keyword_hits],
            "keywords_missed": [
                _kw_label(kw)
                for kw in q["expected_keywords"]
                if not _kw_match(kw, answer_lower)
            ],
            "answer_preview": answer[:300].replace("\n", " "),
            # Diagnostics
            "retrieval_mode": retrieval_mode,
            "curated_chunks_final": curated_final,
            "curated_sources_used": curated_sources_used,
            "rerank_top_score": rerank_top,
            "server_ms": total_ms,
            "cost_usd": cost_info.get("total_cost_usd", 0),
            "llm_calls": cost_info.get("llm_calls", 0),
            "verifier_ok": verifier_ok,
            "citations_count": len(data.get("citations", [])),
        }

    except requests.exceptions.Timeout:
        return {
            "id": q["id"],
            "dim": q["dim"],
            "status": "TIMEOUT",
            "elapsed_s": 120,
            "error": "Request timed out after 120s",
        }
    except Exception as e:
        return {
            "id": q["id"],
            "dim": q["dim"],
            "status": "EXCEPTION",
            "elapsed_s": round(time.time() - start, 1),
            "error": str(e)[:200],
        }


def print_report(results: list):
    """Print a comprehensive evaluation report."""
    print("\n" + "=" * 90)
    print("  ARCTIC POLICY RAG SYSTEM — COMPREHENSIVE PERFORMANCE EVALUATION")
    print(f"  Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 90)

    # ── Per-query results ──
    print(
        f"\n{'ID':<5} {'Dim':<12} {'Status':<8} {'Time':>6} {'Words':>6} {'Cites':>5} {'Chunks':>6} {'KW%':>5}  Question"
    )
    print("-" * 100)
    for r in results:
        status = r.get("status", "?")
        time_s = f"{r.get('elapsed_s', 0):.0f}s"
        words = r.get("answer_words", 0)
        cites = r.get("citations_count", r.get("source_count", 0))
        chunks = r.get("curated_chunks_final", 0)
        kw_pct = f"{r.get('keyword_coverage', 0)}%"
        q_short = QUERIES[int(r["id"][1:]) - 1]["question"][:48]
        print(
            f"{r['id']:<5} {r['dim']:<12} {status:<8} {time_s:>6} {words:>6} {cites:>5} {chunks:>6} {kw_pct:>5}  {q_short}..."
        )

    # ── Aggregate metrics ──
    ok_results = [r for r in results if r["status"] == "OK"]

    if not ok_results:
        print("\n⚠️  No successful queries — cannot compute aggregate metrics.")
        return

    times = [r["elapsed_s"] for r in ok_results]
    words = [r["answer_words"] for r in ok_results]
    [r["source_count"] for r in ok_results]
    kw_covs = [r["keyword_coverage"] for r in ok_results]
    domains = [r["unique_domains"] for r in ok_results]

    print("\n" + "=" * 90)
    print("  AGGREGATE METRICS")
    print("=" * 90)

    print(
        f"\n  Success Rate:        {len(ok_results)}/{len(results)} ({100 * len(ok_results) // len(results)}%)"
    )
    print(
        f"  Timeouts:            {sum(1 for r in results if r['status'] == 'TIMEOUT')}"
    )
    print(
        f"  Errors:              {sum(1 for r in results if r['status'] in ('ERROR', 'EXCEPTION'))}"
    )

    print("\n  ── Response Time ──")
    print(f"  Mean:                {statistics.mean(times):.1f}s")
    print(f"  Median:              {statistics.median(times):.1f}s")
    print(f"  Min / Max:           {min(times):.1f}s / {max(times):.1f}s")
    if len(times) > 1:
        print(f"  Std Dev:             {statistics.stdev(times):.1f}s")
    print(f"  P90:                 {sorted(times)[int(len(times) * 0.9)]:.1f}s")

    print("\n  ── Answer Quality ──")
    print(f"  Mean word count:     {statistics.mean(words):.0f}")
    print(f"  Min / Max words:     {min(words)} / {max(words)}")
    print(f"  Mean keyword cov:    {statistics.mean(kw_covs):.0f}%")
    print(f"  Queries ≥75% KW:     {sum(1 for k in kw_covs if k >= 75)}/{len(kw_covs)}")
    print(
        f"  Queries 100% KW:     {sum(1 for k in kw_covs if k >= 100)}/{len(kw_covs)}"
    )

    cites = [r.get("citations_count", r.get("source_count", 0)) for r in ok_results]
    chunks_final = [r.get("curated_chunks_final", 0) for r in ok_results]
    costs = [r.get("cost_usd", 0) for r in ok_results]
    llm_calls_list = [r.get("llm_calls", 0) for r in ok_results]
    rerank_tops = [r.get("rerank_top_score", 0) for r in ok_results]
    verifier_oks = [r.get("verifier_ok", None) for r in ok_results]

    print("\n  ── Source Retrieval & Citations ──")
    print(f"  Mean citations/query:  {statistics.mean(cites):.1f}")
    print(f"  Min / Max citations:   {min(cites)} / {max(cites)}")
    print(f"  Mean chunks retrieved: {statistics.mean(chunks_final):.1f}")
    print(f"  Mean unique domains:   {statistics.mean(domains):.1f}")
    print(f"  Mean rerank top score: {statistics.mean(rerank_tops):.2f}")

    print("\n  ── Verification ──")
    ver_pass = sum(1 for v in verifier_oks if v is True)
    ver_fail = sum(1 for v in verifier_oks if v is False)
    print(f"  Verifier pass/fail:  {ver_pass}/{ver_fail}")

    print("\n  ── Cost ──")
    total_cost = sum(costs)
    print(f"  Total cost (20 queries): ${total_cost:.4f}")
    print(f"  Mean cost/query:         ${statistics.mean(costs):.4f}")
    print(f"  Mean LLM calls/query:    {statistics.mean(llm_calls_list):.1f}")

    # ── Per-dimension breakdown ──
    print("\n  ── Per-Dimension Breakdown ──")
    dims = {}
    for r in ok_results:
        dims.setdefault(r["dim"], []).append(r)

    print(
        f"  {'Dimension':<14} {'Avg Time':>9} {'Avg Words':>10} {'Avg KW%':>8} {'Avg Srcs':>9}"
    )
    print(f"  {'-' * 54}")
    for dim, rs in sorted(dims.items()):
        avg_t = statistics.mean([r["elapsed_s"] for r in rs])
        avg_w = statistics.mean([r["answer_words"] for r in rs])
        avg_k = statistics.mean([r["keyword_coverage"] for r in rs])
        avg_s = statistics.mean([r["source_count"] for r in rs])
        print(f"  {dim:<14} {avg_t:>8.1f}s {avg_w:>10.0f} {avg_k:>7.0f}% {avg_s:>9.1f}")

    # ── Missed keywords analysis ──
    print("\n  ── Keyword Misses ──")
    any_miss = False
    for r in ok_results:
        missed = r.get("keywords_missed", [])
        if missed:
            any_miss = True
            print(f"  {r['id']}: missed {missed}")
    if not any_miss:
        print("  None — all expected keywords found!")

    # ── Overall grade ──
    avg_kw = statistics.mean(kw_covs)
    avg_time = statistics.mean(times)
    success_rate = len(ok_results) / len(results) * 100

    if avg_kw >= 85 and success_rate >= 95 and avg_time <= 60:
        grade = "A"
    elif avg_kw >= 70 and success_rate >= 90 and avg_time <= 90:
        grade = "B"
    elif avg_kw >= 55 and success_rate >= 80:
        grade = "C"
    else:
        grade = "D"

    print(f"\n{'=' * 90}")
    print(f"  OVERALL GRADE: {grade}")
    print(
        f"  (Based on: {avg_kw:.0f}% keyword coverage, {success_rate:.0f}% success rate, {avg_time:.1f}s avg latency)"
    )
    print(f"{'=' * 90}\n")


def main():
    print(f"Starting evaluation of {len(QUERIES)} queries...")
    print(f"Server: {BASE_URL}")
    print(f"Timestamp: {datetime.now().isoformat()}")

    # Check health
    try:
        h = requests.get(f"{BASE_URL}/health", timeout=10).json()
        print(
            f"DB: {h.get('curated_sources', '?')} sources, {h.get('curated_chunks', '?')} chunks, {h.get('objectives', '?')} objectives"
        )
    except Exception as e:
        print(f"⚠️  Health check failed: {e}")
        sys.exit(1)

    results = []
    for i, q in enumerate(QUERIES):
        print(
            f"\n[{i + 1}/{len(QUERIES)}] {q['id']} ({q['dim']}): {q['question'][:60]}..."
        )
        result = evaluate_query(q)
        results.append(result)
        status_icon = "✓" if result["status"] == "OK" else "✗"
        print(
            f"  {status_icon} {result['status']} — {result.get('elapsed_s', '?')}s, "
            f"{result.get('answer_words', 0)} words, "
            f"{result.get('source_count', 0)} sources, "
            f"{result.get('keyword_coverage', 0)}% keyword match"
        )

    # Save raw results
    out_path = Path(__file__).resolve().parent.parent / "data" / "eval_results.json"
    with open(out_path, "w") as f:
        json.dump(
            {
                "timestamp": datetime.now().isoformat(),
                "query_count": len(QUERIES),
                "results": results,
            },
            f,
            indent=2,
        )
    print(f"\nRaw results saved to: {out_path}")

    # Print report
    print_report(results)


if __name__ == "__main__":
    main()
