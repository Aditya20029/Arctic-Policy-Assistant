# Defensibility Scorecard

The pipeline produces a `defensibility_scorecard` object and a human-readable
`defensibility_summary` string in every response. Together they quantify how
well the output is grounded in authoritative evidence.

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
