# Evidence-First Pipeline — Evaluation Progression

## Summary Table (25-scenario benchmark, constant scenario set)

| Metric | Pre-B1 (baseline) | Post-B3 (Phase E pre-F) | Post-F (Phase E final) | Post-G (web-on) |
|---|---|---|---|---|
| **EF routing** | 0% (not implemented) | 44% (11/25) | 88% (22/25) | 88% (22/25) |
| **EF fallback rate** | n/a | >100% (12/11) | 9% (2/22) | 5% (1/22) |
| **Support coverage** | n/a | n/a | 0.98 | 1.00 |
| **BLUF support** | n/a | n/a | 0.98 | 1.00 |
| **LAW ok / bad** | 0/0 | 0/0 | 6/0 | 8/0 |
| **LAW finals** | 0 | 0 | 1 | 1 |
| **Authority violations** | n/a | 0 | 0 | 0 |
| **Quote failures** | n/a | n/a | 1 | 2 |
| **BLUF > 3 sentences** | n/a | 11/25 | 0/25 | 0/25 |
| **Label downgrades** | n/a | n/a | 1 | 1 |
| **Assertion utilization** | n/a | 31.5% | 54.4% | 67.2% |
| **Mean latency** | ~90s | ~110s | ~114s | ~118s |

## Phase Descriptions

### Pre-B1 (Baseline)
Classic composition only. No evidence-first path. LAW findings structurally impossible (no authority-tier data plumbing). Reports generated via unconstrained LLM composition.

### Post-B1/B2/B3 (Authority-First + Quote-Safe)
- **B1**: Fixed authority-tier data plumbing, enabling LAW pipeline
- **B2**: Authority-first assertion selection (tier 1A chunks prioritized in synthesis prompt)
- **B3**: Quote-safe provenance path (approved quotes pool, paraphrase fallback)
- Result: First surviving LAW findings, but high fallback rate and BLUF discipline issues

### Post-F (EF Reliability)
- Capped synthesis input to 50 chunks (preserving tier-1)
- Raised synthesis timeout from 30s to 45s
- Added deterministic BLUF hard cap (3 sentences)
- **Result: All 6/6 success criteria passed**

### Post-G (Web Default-On)
- Controlled A/B evaluation: web improves EF routing from 56% to 88%
- 12 scenarios helped, 0 web-caused regressions, 12 neutral
- Web sources predominantly tier 1B (67% of web sources)
- Adaptive suppression guard prevents tier-1 dilution
- **Result: Web enabled by default with guardrails**

## Key Findings

1. **Authority-first selection was the critical unlock** — without tier data plumbing (B1) and tier-sorted prompting (B2), the model defaulted to lower-tier sources regardless of availability.

2. **Quote provenance requires a two-track approach** — pre-verified approved quotes for verbatim use, paraphrase with citation as the safe fallback. Free-form quote generation fails provenance checks.

3. **Synthesis reliability is input-bound** — capping chunks to 50 (from 100+) and increasing timeout eliminated most fallbacks. The model handles structured input reliably within these bounds.

4. **Web retrieval is structurally beneficial** — it expands the system's ability to enter the evidence-first path, not just adds marginal evidence. The 56% → 88% EF routing improvement is the strongest signal.

5. **Adaptive suppression beats gated activation** — with only +3.7s latency and 0 confirmed web-caused regressions, the data argues for web-on-by-default with targeted suppression.

## Slide-Ready Summary

**Evidence-First Composition: From Concept to Production-Ready**

| | Before | After |
|---|---|---|
| Composition path | Unconstrained LLM | Evidence-grounded assertions |
| Legal findings | Structurally impossible | 8 validated LAW findings |
| Authority selection | Random/convenient | Tier 1A prioritized |
| Quote safety | Fabrication risk | Pre-verified pool |
| Web retrieval | Optional add-on | Default-on with guard |
| EF routing | 0% | 88% |
| Success criteria | n/a | 6/6 passed |

**One-paragraph interpretation:**
The evidence-first pipeline transforms Arctic policy analysis from unconstrained generation to structured, evidence-grounded reasoning. Over six tuning phases (B1-B3, F, G, H), the system achieved 88% evidence-first routing, zero authority violations, and validated legal findings — capabilities that were structurally impossible in the baseline architecture. A controlled A/B evaluation demonstrated that web retrieval is net positive, improving routing rates and enabling legal output with minimal latency cost. The system now operates with web retrieval enabled by default, adaptive suppression for edge cases, and full observability into retrieval policy decisions.
