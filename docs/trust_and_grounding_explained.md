# How Trust and Legal Grounding Are Calculated

## Overview

When the system produces a legal brief or scenario analysis, it doesn't just generate an answer — it also evaluates **how trustworthy** that answer is. This is done through multiple layers of trust and grounding checks that run automatically after the report is composed.

The key question these systems answer is: **"Can a JAG officer rely on this analysis to make a decision?"**

There are four main trust and grounding mechanisms:

1. **Trust Summary** — An overall badge (Strong / Mixed / Weak) based on source quality signals
2. **Legal Grounding Gates** — Three sequential checks that validate [LAW]-tagged findings
3. **Legal Defensibility Scorecard** — A detailed audit trail of what passed and what was downgraded
4. **Quality Indicators** — Quick-glance metrics shown in the frontend sidebar

---

## 1. Trust Summary

The Trust Summary is the banner displayed at the top of every report. It aggregates four signals from the individual assessments into a single trust rating.

### The Four Signals

#### Signal 1: Authority (%)

**What it measures:** What percentage of the assessments cite primary authority sources — meaning tier 1 or tier 2 sources like treaties, statutes, government policy documents, or official military directives.

**How it's calculated:**
- For each assessment, the system checks whether any of its cited sources have an authority tier of 1 or 2
- The authority percentage is: `assessments citing tier 1-2 sources / total assessments`

**Example:** If 8 out of 12 assessments cite at least one official government document, the authority percentage is 67%.

**Why it matters:** An analysis grounded in official treaty text is more reliable than one based entirely on news articles or academic commentary.

#### Signal 2: Corroboration (High / Medium / Low)

**What it measures:** Whether each assessment's conclusion is backed by multiple independent sources, not just one.

**How it's calculated for each assessment:**
- **High corroboration:** 2+ unique sources cited AND at least one is tier 1-2 authority
- **Medium corroboration:** 2+ unique sources cited OR a single authoritative source
- **Low corroboration:** Only one non-authoritative source, or no sources at all

**Important:** Corroboration counts *unique sources*, not citation references. If the same document is cited twice, that's still only one source — it does not count as corroboration.

**Example:** An assessment citing both a US State Department policy document and an Arctic Council declaration has High corroboration (2 unique sources, including authority). An assessment citing only a single news article has Low corroboration.

#### Signal 3: Freshness (Fresh / Aging / Stale)

**What it measures:** How recent the cited sources are.

**How it's calculated:**
- **Fresh:** Source was published within the last 1 year
- **Aging:** Source is 1 to 3 years old
- **Stale:** Source is older than 3 years

For each assessment, the system takes the **best freshness** across all its cited sources. If an assessment cites one stale source and one fresh source, it's classified as Fresh — because the analyst benefits from knowing recent material was consulted.

**Why it matters:** Arctic policy evolves quickly. A 2019 policy document may have been superseded by newer directives.

#### Signal 4: Coverage (%)

**What it measures:** What percentage of assessments actually include an evidence quote — a specific passage from a source that backs up the conclusion.

**How it's calculated:**
- `assessments with a non-empty evidence quote / total assessments`

**Example:** If 10 out of 12 assessments include a quote from their source material, coverage is 83%.

**Why it matters:** An assessment that says "Russia opposes this" is less trustworthy without an actual quoted passage showing where Russia stated that position.

### How the Trust Level Is Determined

The four signals are combined into a single trust level using these rules:

| Trust Level | Rule |
|-------------|------|
| **Strong** | Authority >= 40% AND (High + Medium) corroboration >= 60% AND (Fresh + Aging) sources >= 60% AND Coverage >= 50% |
| **Weak** | Authority < 20% OR Low corroboration > 50% OR Coverage < 30% |
| **Mixed** | Everything that doesn't qualify as Strong or Weak |

**All four conditions must be met for Strong.** If even one signal fails, it drops to Mixed.
**Any single bad signal triggers Weak.** One failure is enough.

### Worked Example

Suppose a scenario analysis produces 10 assessments:

| Signal | Value | Detail |
|--------|-------|--------|
| Authority | 50% (5/10) | 5 assessments cite official government documents |
| Corroboration | High: 3, Medium: 4, Low: 3 | Good rate = 7/10 = 70% |
| Freshness | Fresh: 4, Aging: 4, Stale: 2 | Good rate = 8/10 = 80% |
| Coverage | 60% (6/10) | 6 assessments include evidence quotes |

Checking the rules:
- Authority 50% >= 40%? **Yes**
- Corroboration good 70% >= 60%? **Yes**
- Freshness good 80% >= 60%? **Yes**
- Coverage 60% >= 50%? **Yes**

**Result: Strong**

Now imagine coverage drops to 25% (only 2.5 assessments have quotes):
- Coverage 25% < 30%? **Yes** — triggers the Weak rule

**Result: Weak** (one bad signal is enough to override everything else)

---

## 2. Legal Grounding Gates

The system tags its key findings with labels like [LAW], [POLICY], [FACT], [INFERENCE], and [GAP]. The [LAW] tag is the most important — it means the finding represents a binding legal position.

Because [LAW]-tagged findings carry the most weight in a legal brief, the system runs **three sequential validation gates** to make sure they're properly grounded. If a finding fails any gate, it gets **automatically downgraded** from [LAW] to [INFERENCE] — meaning "this is an analytical conclusion, not a verified legal position."

### Gate 1: Citation Compliance

**What it checks:** Does every [LAW] finding include a source citation?

**The rule:** A [LAW] finding must contain at least one `[source_id]` reference (e.g., `[Ca579f2]`). If it also includes a direct quote, that quote must be 30 words or fewer.

**What happens on failure:** The finding is downgraded from [LAW] to [INFERENCE], and a [GAP] note is appended to the report explaining that the legal conclusion lacked proper citation.

**Example:**
- PASSES: `[LAW] Article 234 of UNCLOS grants coastal states authority over ice-covered waters [Ca579f2]`
- FAILS: `[LAW] International law prohibits unilateral restrictions on transit passage` (no citation — downgraded to [INFERENCE])

### Gate 2: Snippet Provenance

**What it checks:** If a [LAW] finding includes a direct quote (text in double quotes), does that quote actually exist in the cited source material?

**How it works:**
1. Extract all double-quoted text from the finding
2. Extract the cited source IDs
3. Look up the actual text of each cited source chunk
4. Normalize both (lowercase, collapse whitespace) and check if the quote appears as a substring

**What happens on failure:** If the quoted text cannot be found in any cited source, the system first tries to **remove the quotes** and keep the finding as a paraphrase with citation (soft fix). If that's not possible, the finding is downgraded to [INFERENCE].

**Why this matters:** This catches **hallucinated quotes** — cases where the AI generated a plausible-sounding legal quote that doesn't actually exist in any source document.

**Example:**
- PASSES: `[LAW] UNCLOS provides that "the coastal State may adopt laws for the prevention of pollution" [Ca579f2]` — the system finds this exact text in chunk Ca579f2
- FAILS: `[LAW] The treaty states that "all Arctic waters are subject to free navigation" [Ca579f2]` — this text doesn't appear in the cited source. Downgraded to [INFERENCE].

### Gate 3: Authority Tier Validation

**What it checks:** Does the [LAW] finding cite a source that is actually a primary legal authority (not just a news article or commentary about the law)?

**How it works:**
1. Look up the authority tier of each cited source
2. Check if at least one source is tier 1 (binding legal instruments, official government policy) or tier 2 (official adjacent sources)
3. Additionally check sub-tiers: tier 1A is binding authority (treaty text, statutes), tier 1B is official but non-binding (government strategies, presidential directives)

**What happens on failure:**
- No tier 1 or 2 sources at all (only citing news articles) -> downgrade to [INFERENCE]
- Has tier 1B or 2 but no tier 1A -> finding is kept (Arctic policy documents are predominantly official strategies, not treaty text, so 1B is accepted)

**Example:**
- PASSES: `[LAW] ... [Ca579f2]` where Ca579f2 is from the "UNCLOS Convention Text" (tier 1A, binding treaty)
- PASSES: `[LAW] ... [Ld4cb1]` where Ld4cb1 is from "US Arctic Strategy 2024" (tier 1B, official government document)
- FAILS: `[LAW] ... [W940a3]` where W940a3 is from "Reuters article on Arctic policy" (tier 3, news). Downgraded to [INFERENCE].

### Gate Summary

All three gates run in sequence. A finding that survives all three is a verified legal conclusion:

```
[LAW] finding composed by AI
    │
    ├── Gate 1: Has citation? ──── No ──→ Downgrade to [INFERENCE]
    │                      │
    │                     Yes
    │                      │
    ├── Gate 2: Quote matches source? ── No ──→ Remove quote or downgrade
    │                      │
    │                     Yes (or no quote)
    │                      │
    ├── Gate 3: Cites primary authority? ── No ──→ Downgrade to [INFERENCE]
    │                      │
    │                     Yes
    │                      │
    └── VERIFIED [LAW] finding ✓
```

---

## 3. Legal Defensibility Scorecard

The scorecard is a detailed audit record attached to every report. It tracks exactly what happened during the grounding process. The key metrics are:

| Metric | What It Measures |
|--------|-----------------|
| `law_findings_before` | How many [LAW] findings the AI originally produced |
| `law_findings_after` | How many [LAW] findings survived all three gates |
| `law_tag_downgrades` | How many failed Gate 1 (citation compliance) |
| `snippet_provenance_failures` | How many failed Gate 2 (fabricated quotes) |
| `law_tier_downgrades` | How many failed Gate 3 (wrong authority tier) |
| `primary_authority_present` | Whether any tier 1-2 sources were available at all |
| `authority_mix` | Breakdown of sources by tier (tier 1 / tier 2 / tier 3) |
| `evidence_gaps_count` | How many [EVIDENCE GAP] caveats were added |
| `bluf_corrected` | Whether the executive summary (BLUF) had to be repaired |
| `policy_authorship_coverage` | % of policy assessments grounded in official sources from the relevant country |

### Policy Authorship Coverage

This metric specifically checks: **when the system makes a claim about a country's policy, is that claim grounded in an official document from that country?**

For example, if the system says "Russia's policy requires prior authorization for NSR transit," the coverage metric checks whether the evidence for that statement comes from an actual Russian government document — not from a US analysis *about* Russian policy.

**How it's calculated:**
1. Identify all assessments that contain policy-related language ("policy," "strategy," "obligation," "shall," etc.) and have a SATISFIED, CONFLICT, or CONSISTENT_WITH verdict
2. For each one, check if any cited source has the `official_primary` perspective AND matches the assessment's country
3. `coverage = policy assessments grounded in matching official sources / total policy assessments`

---

## 4. Quality Indicators

These are the quick-reference metrics shown in the frontend sidebar next to the report. They give the analyst an at-a-glance sense of the report's reliability.

| Indicator | Green | Yellow | Red |
|-----------|-------|--------|-----|
| Evidence Count | 15+ chunks | 5-14 chunks | < 5 chunks |
| Source Diversity | Mix of curated + web | Limited mix | Single source type |
| Verification | PASS | — | FLAGGED |
| Claim Audit | All claims verified | — | Unsupported claims found |
| Recency Score | High % of fresh sources | Mixed | Mostly stale sources |

---

## 5. Status Override (Automatic Safety Net)

The system can automatically override the report's status based on trust signals. This prevents a confident-sounding report from being delivered when the evidence is actually weak.

**Three modes:**

### Downgrade (OK -> Needs Clarification)

The AI said the report is good, but the trust checks disagree. This happens when:
- Trust level is **Weak**, OR
- Both coverage < 30% AND authority < 15% (very poor evidence), OR
- Trust is **Mixed** AND 40%+ of findings are [GAP] tags (answering despite major holes)

### Upgrade (Needs Clarification -> OK)

The AI was cautious but the evidence is actually strong. This happens when:
- At least 5 assessments are supported with evidence quotes or citations
- The supported ratio is >= 50%
- Trust is NOT Weak
- No critical failures (fabricated claims or citations)
- Not too many [GAP] findings

### Block

An upgrade is blocked if:
- Trust is Weak (the safety net won't let a weak brief through)
- There's a hard abstention decision (the system decided it genuinely cannot answer)
- Critical gaps exist (fabricated claims detected)

---

## Worked Example: Full Trust Pipeline

**Scenario:** *"Norway announces expanded monitoring of Russian submarine activity near Svalbard"*

### Step 1: Assessments Generated

The system evaluates 10 policy objectives and produces assessments. Here's a sample:

| Assessment | Verdict | Confidence | Citations | Has Quote? |
|-----------|---------|------------|-----------|-----------|
| Norway surveillance objective | SATISFIED | 0.85 | [Ca12f, Lb34a] | Yes |
| Russia sovereignty concern | CONFLICT | 0.78 | [Ca56b] | Yes |
| US FONOP support objective | SATISFIED | 0.72 | [Cd89e, W11f] | Yes |
| Norway-Russia diplomatic balance | CONFLICT | 0.65 | [W22g] | No |
| Russia military readiness | CONFLICT | 0.60 | [Lb45c] | Yes |
| Svalbard Treaty compliance | CONFLICT | 0.82 | [Ca78d, La90e] | Yes |
| ... (4 more assessments) | Mixed | 0.55-0.70 | Various | 3 yes, 1 no |

### Step 2: Per-Assessment Confidence Drivers

For "Svalbard Treaty compliance" (CONFLICT, confidence 0.82):
- **Label:** High (0.82 >= 0.80)
- **Authority:** Yes (Ca78d is a tier 1 treaty text)
- **Agreement:** High (2 unique sources, one is tier 1)
- **Freshness:** Fresh (La90e published 2025)
- **Coverage:** Yes (has evidence quote)

For "Norway-Russia diplomatic balance" (CONFLICT, confidence 0.65):
- **Label:** Medium (0.65 >= 0.55)
- **Authority:** No (W22g is a tier 3 news article)
- **Agreement:** Low (single non-authoritative source)
- **Freshness:** Fresh (recent news article)
- **Coverage:** No (no evidence quote)

### Step 3: Trust Summary Aggregation

Across all 10 assessments:
- **Authority:** 6/10 = 60% cite tier 1-2 sources
- **Corroboration:** High: 3, Medium: 4, Low: 3 -> good rate = 70%
- **Freshness:** Fresh: 6, Aging: 3, Stale: 1 -> good rate = 90%
- **Coverage:** 7/10 = 70% have evidence quotes

Checking rules:
- Authority 60% >= 40%? Yes
- Corroboration 70% >= 60%? Yes
- Freshness 90% >= 60%? Yes
- Coverage 70% >= 50%? Yes

**Trust Level: Strong**

### Step 4: Legal Grounding Gates

The report contains 5 key findings:

| Finding | Gate 1 (Citation) | Gate 2 (Provenance) | Gate 3 (Authority) | Result |
|---------|-------------------|--------------------|--------------------|--------|
| [LAW] Svalbard Treaty Article 9 limits military activity [Ca78d] | Pass (has citation) | Pass (quote found in source) | Pass (Ca78d is tier 1A treaty) | **[LAW] Verified** |
| [LAW] UNCLOS gives Norway surveillance rights [Ca12f] | Pass | Pass | Pass (tier 1A) | **[LAW] Verified** |
| [LAW] Russia has right to protest under diplomatic norms [W22g] | Pass | N/A (no quote) | **Fail** (W22g is tier 3 news) | **Downgraded to [INFERENCE]** |
| [POLICY] Norway's Arctic Strategy prioritizes security | Pass | — | — | [POLICY] (not checked by LAW gates) |
| [FACT] Russian submarine patrols increased 40% since 2023 | — | — | — | [FACT] (not checked) |

**Scorecard result:** 3 [LAW] findings entered, 2 survived, 1 downgraded at Gate 3

### Step 5: Final Report Status

- Raw status from AI: "ok"
- Trust level: Strong
- No abstention decisions
- No critical gaps

**Final status: "ok"** (no override needed — Strong trust, verified legal findings)

The analyst sees:
- **Trust Banner:** Strong (shield icon, green) with expandable details showing 60% authority, 70% corroboration, 70% coverage
- **2 verified [LAW] findings** with citations to actual treaty text
- **1 [INFERENCE] finding** (downgraded because it cited a news article, not the actual diplomatic norm)
- **1 [GAP] note** explaining the downgrade
- **Quality indicators:** 15+ evidence chunks (green), mixed sources (curated + web), verification PASS

---

## Summary

The trust and grounding system works as a **multi-layered safety net**:

| Layer | What It Does | Analogy |
|-------|-------------|---------|
| Trust Summary | Checks if the evidence base is solid overall | "Are we building on rock or sand?" |
| Gate 1 (Citation) | Ensures every legal claim points to a source | "Show your work" |
| Gate 2 (Provenance) | Catches AI-fabricated quotes | "Did the source actually say that?" |
| Gate 3 (Authority) | Ensures legal claims cite actual legal authorities | "Is that a law, or someone's opinion about the law?" |
| Status Override | Prevents delivery of weak reports | "Final safety check before the analyst sees it" |
| Scorecard | Creates an audit trail of everything that happened | "Here's exactly what we checked and what we found" |

The principle throughout is: **the system would rather downgrade a finding and be transparent about uncertainty than present an unverified claim as established law.**
