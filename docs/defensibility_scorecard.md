# Defensibility Scorecard

The pipeline produces a `defensibility_scorecard` object and a human-readable
`defensibility_summary` string in every response. Together they quantify how
well the output is grounded in authoritative evidence.

> Last updated: 2026-03-16

## Metrics Reference

| Metric | Type | What it means | Good value |
|---|---|---|---|
| `primary_authority_present` | bool | At least one tier-1/2 source (treaty, statute, official policy) exists in the evidence pool | `true` |
| `authority_mix` | `{tier1, tier2, tier3}` | Count of unique sources at each authority tier | tier1+tier2 > 0 |
| `law_findings_before` | int | [LAW]-tagged findings before enforcement gates | — |
| `law_findings_after` | int | [LAW]-tagged findings after enforcement gates | Close to `before` |
| `law_tag_downgrades` | int | [LAW] findings downgraded to [INFERENCE] (missing verbatim quote or citation) | 0 |
| `law_tag_violations` | int | Number of [LAW] compliance violations detected | 0 |
| `snippet_provenance_failures` | int | [LAW] findings whose verbatim quotes could not be traced to cited chunks | 0 |
| `law_tier_downgrades` | int | [LAW] findings downgraded because all citations were tier-3 | 0 |
| `invalid_cites_dropped` | int | Citation references silently stripped (cite_id not in valid source list) | 0 |
| `bullets_dropped_no_cite` | int | Key findings dropped because all their citations were invalid | 0 |
| `coas_downgraded` | int | COAs downgraded to [Consideration] after losing all citations | 0 |
| `decision_rows_dropped` | int | Decision matrix rows dropped for having only invalid citations | 0 |
| `tier3_confidence_caps_applied` | int | Assessments whose confidence was capped at 0.59 (tier-3-only evidence) | 0 |
| `tier3_verdict_downgrades` | int | CONFLICT verdicts forced to INSUFFICIENT_EVIDENCE (tier-3 only, no primary authority) | 0 |
| `tier_enforcement_violations` | int | Findings + COAs labeled as secondary-only | 0 |
| `tier_enforcement_findings_labeled` | int | Key findings appended with `[secondary sources only]` | 0 |
| `tier_enforcement_coas_labeled` | int | COAs appended with `[secondary basis]` | 0 |
| `claim_audit_unsupported_bluf` | bool | Whether the BLUF contained unsupported claims (detected by claim audit) | `false` |
| `bluf_corrected` | bool | Whether the BLUF was rewritten to remove unsupported claims | `false` |
| `findings_corrected` | int | Key findings re-tagged to [GAP] by claim audit | 0 |
| `evidence_gaps_count` | int | [EVIDENCE GAP] caveats appended to the report | 0 |
| `no_primary_authority_policy_applied` | bool | Whether the "no primary authority" hard policy fired (all [LAW] disallowed) | `false` |

## Evidence-First Path Metrics

When the evidence-first (EF) composition path is active, additional metrics are available:

| Metric | Type | What it means | Good value |
|---|---|---|---|
| `composition_path` | str | `"evidence_first"` or `"classic"` | — |
| `ef_routing_reason` | str | Why EF was activated (e.g., `"tier1a_threshold"`) | — |
| `support_coverage_ratio` | float | Fraction of non-GAP findings with valid assertion support | >= 0.95 |
| `bluf_support_coverage_ratio` | float | Fraction of BLUF sentences with valid assertion support | >= 0.95 |
| `assertion_utilization` | float | Fraction of extracted assertions used in final report | — |
| `approved_quotes_used` | int | Number of pre-verified quotes used in composition | — |
| `approved_quotes_available` | int | Size of the approved quotes pool | — |
| `label_downgrades` | int | Finding labels downgraded by assertion reference validation | 0 |
| `authority_violations` | int | Findings where tag strength exceeds evidence support | 0 |

### Web Policy Diagnostics

Per-request web retrieval observability (in `diagnostics.web_policy`):

| Metric | Type | What it means |
|---|---|---|
| `web_requested` | bool | Whether the request asked for web search |
| `web_used` | bool | Whether web results were actually merged |
| `web_source_count` | int | Number of web sources retrieved |
| `web_chunk_count` | int | Number of web chunks merged |
| `quality_guard_suppressed` | bool | Whether the quality guard suppressed web results |
| `quality_guard_reason` | str | Reason for suppression (e.g., `"tier1_dilution"`) |
| `curated_tier1_density` | float | Tier-1 evidence density from curated sources only |
| `merged_tier1_density` | float | Tier-1 evidence density after web merge |

## Interpreting the Summary

The `defensibility_summary` field is a one-line string suitable for display:

```
Grounding: 0 invalid cites stripped; 2 findings capped (secondary-only evidence).
```

A "clean" run looks like:

```
Grounding: 0 invalid cites stripped.
```

Any non-zero value after "stripped" indicates the enforcement gates intervened to
prevent ungrounded claims from reaching the commander.

## Diagnostics (Extended)

The `diagnostics` block includes additional operational metrics:

| Metric | What it means |
|---|---|
| `objective_batches_created` | Number of evaluation batches created by token-budgeted splitting |
| `eval_token_budget` | Effective token budget per eval batch (default: 5950 = 7000 * 0.85) |
| `eval_timeouts` | Evaluation batches that timed out |

## CI Invariants

The test suite enforces these invariants:

1. **No web cites in conclusions** — key findings citing only web (tier-3) sources
   are labeled `[secondary sources only]` by `enforce_source_tier_policy`.
2. **Conflicts require primary authority** — CONFLICT verdicts backed only by
   tier-3 sources are forced to INSUFFICIENT_EVIDENCE by `cap_tier3_confidence`.
3. **No `[INVALID_CITE]` in output** — invalid citation references are silently
   stripped, never shown to users.
4. **All cites valid or dropped** — findings, COAs, and decision matrix rows that
   lose all citations are dropped or downgraded.
5. **BLUF discipline** — BLUF must not exceed 3 sentences (deterministic hard cap
   on the evidence-first path).
6. **Authority-first selection** — tier-1A sources must be used before lower tiers
   when available in EF synthesis.
7. **Quote provenance** — only approved quotes (pre-verified spans) may appear as
   verbatim text in EF reports; fabricated quotes are auto-downgraded.
8. **Web quality guard** — web results suppressed when tier-1 density dilution exceeds 20pp.
