# How Risk Scores Are Calculated

## Overview

When a user submits a scenario (e.g., "The US Navy announces a freedom-of-navigation operation near disputed Arctic waters"), the system evaluates the risk across **8 dimensions**:

| Dimension       | What It Measures |
|-----------------|-----------------|
| Sovereignty     | Threats to a nation's territorial control or jurisdiction |
| Treaty          | Risk of violating or straining international agreements |
| Military        | Potential for military escalation or confrontation |
| Maritime        | Disruptions to sea routes, navigation rights, or maritime zones |
| Environmental   | Risks to the Arctic environment (pollution, ecosystem damage) |
| Diplomatic      | Strain on diplomatic relationships between nations |
| Economic        | Impact on trade, resources, or economic interests |
| Cascade         | Likelihood that one event triggers a chain of further consequences |

Each dimension receives a score from **0% (no risk) to 100% (maximum risk)**. These are then combined into a single **overall risk score**.

---

## Step-by-Step Scoring Process

### Step 1: Gather the Evidence

Before scoring risk, the system has already evaluated each country's policy objectives against the scenario. Each objective receives a verdict:

- **SATISFIED** — the scenario aligns with this country's policy goals
- **CONFLICT** — the scenario contradicts this country's policy goals
- **UNCERTAIN / INSUFFICIENT EVIDENCE** — not enough information to decide

These verdicts, along with the reasoning and evidence behind them, form the input to the risk scorer.

### Step 2: Determine the Conflict Ratio

The system calculates how much disagreement exists in the evidence:

- If **most objectives are in conflict** (countries' policies are violated), risk scores are amplified
- If **most objectives are satisfied** (countries' policies are upheld), risk scores are reduced
- This acts as a global dial — more conflict across the board means higher risk everywhere

**Example:** If 8 out of 10 assessed objectives are in CONFLICT, the conflict ratio is high (0.86), meaning risk scores will be close to their full value. If only 2 out of 10 are in CONFLICT, the ratio is low (0.20), and scores are dampened significantly.

### Step 3: Score Each Dimension Using Keywords

For each of the 8 dimensions, the system scans the evidence text for **domain-specific keywords**. Each keyword has a weight reflecting how strongly it signals risk in that dimension:

**Diplomatic dimension example:**
- "sanction" (high signal, weight 2.0) — strongly indicates diplomatic risk
- "expulsion" (high signal, weight 2.0) — strongly indicates diplomatic risk
- "NATO" (moderate signal, weight 1.2)
- "cooperation" (weak signal, weight 0.6) — could appear in low-risk contexts

The more keywords found (and the higher their weights), the higher the dimension score. The scoring uses a **diminishing returns curve** — the first few keyword hits raise the score quickly, but additional hits contribute less and less. This prevents a single dimension from being inflated just because the same topic is mentioned repeatedly.

**Important:** Only text from CONFLICT and UNCERTAIN assessments is used for keyword scoring. SATISFIED assessments (which indicate alignment, not risk) are excluded. Additionally, high-confidence assessments contribute more to the score than low-confidence ones — if the system is very confident about a conflict, that conflict carries more weight.

### Step 4: Apply Additional Boosts

Beyond keywords, certain dimensions receive extra boosts based on structural signals:

**Diplomatic dimension** gets additional points when:
- Multiple countries have conflicting interests (each cross-country tension adds up to +10%, capped at +30%)
- The scenario involves actions targeting specific countries
- Contradictions between countries' policies are detected (e.g., "policy divergence" or "territorial claim" disputes)

**Cascade dimension** gets additional points when:
- Two or more countries are in conflict with each other (suggesting a chain reaction is more likely)

**All dimensions** can receive boosts from:
- **Structured action signals** — if the scenario parser identified specific legal instruments (e.g., UNCLOS), targets (e.g., Russia), or timeframes (e.g., "immediate"), the relevant dimensions get a small boost
- **Contradiction type signals** — if the conflict detector classified a dispute as "treaty interpretation" vs. "military posture," the corresponding dimensions are boosted accordingly

Each dimension's total score is capped at 100%.

### Step 5: Compute the Overall Risk Score

The 8 dimension scores are combined into a single overall score using a **weighted average**. The weights depend on the scenario's domain:

| Scenario Domain | Highest-Weighted Dimensions |
|----------------|---------------------------|
| Maritime/Naval  | Maritime (28%), then Sovereignty and Treaty |
| Military/Defense | Military (28%), then Sovereignty |
| Economic/Trade  | Economic (30-32%), then Diplomatic |
| Environmental   | Environmental (37%), then Treaty |
| Diplomatic      | Diplomatic (32%), then Cascade |
| Default         | Sovereignty (20%), then Treaty/Military/Diplomatic (15% each) |

This ensures the overall score reflects what matters most for the type of scenario being analyzed.

Two additional structural boosts are added to the overall score:
- **+4% per conflict** (scaled by the average confidence of those conflicts)
- **+5% per cross-country tension**

### Step 6: Classify the Risk Level

The overall score is translated into a risk level:

| Overall Score | Risk Level |
|--------------|------------|
| Below 30%    | **Low** |
| 30% - 54%    | **Medium** |
| 55% - 64%    | **High** |
| 65%+ with 2+ high dimensions | **Critical** |

### Step 7: Evidence Dampening (Quality Check)

To prevent inflated scores when evidence is weak, the system checks each dimension's **evidence quality**:

- **FULL evidence** — multiple high-confidence assessments with citations from authoritative sources. Score is unchanged.
- **QUALIFIED evidence** — some supporting evidence exists but it's not comprehensive. Score is reduced by 15%.
- **DECLINED evidence** — very little evidence supports this dimension's risk claim. Score is reduced by 40%.

This ensures the system follows the principle: **"Strong claims require strong evidence."** A dimension won't show as red/high-risk if the evidence behind it is thin.

### Step 8: Commander's Intent Thresholds

The final layer allows the user to choose a **risk tolerance preset** that changes how scores are interpreted:

| Preset | Green (Low) | Amber (Caution) | Red (High) |
|--------|------------|-----------------|-----------|
| Conservative | Below 25% | 25% - 44% | 45%+ |
| Balanced (default) | Below 35% | 35% - 54% | 55%+ |
| Aggressive | Below 45% | 45% - 64% | 65%+ |

Based on the bands across all dimensions, the system issues a **final decision**:

- **GO** — no dimension is red, minimal amber
- **CONDITIONAL GO** — would be GO, but some dimensions have insufficient evidence
- **CAUTION** — at least one red dimension or multiple amber dimensions
- **NO-GO** — two or more red dimensions or overall score exceeds the red threshold

---

## Worked Example

**Scenario:** *"Russia announces that all foreign vessels must pay mandatory pilotage fees and obtain prior authorization to transit the Northern Sea Route (NSR), effective immediately."*

### Step 1: Evidence Gathering

The system retrieves evidence and evaluates 12 policy objectives across the involved countries. The verdicts come back as:

| Verdict | Count | Examples |
|---------|-------|---------|
| CONFLICT | 7 | US freedom-of-navigation policy opposes mandatory authorization; Norway's Arctic shipping policy conflicts with unilateral fee requirements; Canada's NWP precedent creates tension |
| SATISFIED | 3 | Russia's own NSR control objectives are fulfilled; China's bilateral transit agreements remain intact |
| UNCERTAIN | 2 | Denmark's Greenland shipping position has insufficient evidence |

### Step 2: Conflict Ratio

```
conflict_ratio = 7 conflicts / (7 conflicts + 3 satisfied) = 0.70
conflict_dampener = 0.3 + (0.7 x 0.70) = 0.79
```

This means keyword scores will retain about 79% of their full value — reflecting that most (but not all) objectives are in conflict.

### Step 3: Keyword Scoring (Maritime Dimension Example)

The system scans the CONFLICT and UNCERTAIN assessment text for maritime keywords. Suppose the evidence text contains:

- "Northern Sea Route" -> matches "sea route" (weight 1.5)
- "transit" -> matches "passage" (weight 1.2)
- "navigation" (weight 1.2)
- "strait" (weight 2.0)
- "shipping" (weight 1.0)
- "vessel" (weight 1.0)

Total keyword weight = 1.5 + 1.2 + 1.2 + 2.0 + 1.0 + 1.0 = **7.9**

```
raw_keyword_score = 7.9 / (7.9 + 4.0) = 0.66
after conflict dampener = 0.66 x 0.79 = 0.52
```

The maritime dimension starts at **52%** from keywords alone.

### Step 4: Structural Boosts (Maritime Dimension)

The scenario parser identified:
- **Instrument:** "Northern Sea Route regulations" -> matches maritime instrument pattern -> **+6%**
- **Target:** "Russia" -> country target detected -> **+4% to diplomatic** (not maritime)
- **Timeframe:** "effective immediately" -> near-term urgency -> **+3%** to the domain's primary dimensions

Additionally, the conflict detector found 3 cross-country tensions (US-Russia, Norway-Russia, Canada-Russia):
- Contradiction type "navigation_rights" -> **+12% to maritime**, +6% to treaty

Maritime boost total: 6% + 3% + 12% = **+21%**

```
maritime_final = 52% + 21% = 73%
```

### Step 5: All Eight Dimensions

Repeating this process for all dimensions produces:

| Dimension | Keyword Score | After Dampener | Boosts | Final Score |
|-----------|--------------|----------------|--------|-------------|
| Sovereignty | 0.55 | 0.43 | +8% | **51%** |
| Treaty | 0.61 | 0.48 | +16% | **64%** |
| Military | 0.20 | 0.16 | +0% | **16%** |
| Maritime | 0.66 | 0.52 | +21% | **73%** |
| Environmental | 0.15 | 0.12 | +0% | **12%** |
| Diplomatic | 0.58 | 0.46 | +34% | **80%** |
| Economic | 0.40 | 0.32 | +6% | **38%** |
| Cascade | 0.30 | 0.24 | +18% | **42%** |

Note: Diplomatic risk is high because it receives +30% from the 3 cross-country tensions alone, plus keyword and contradiction boosts.

### Step 6: Weighted Overall Score

The scenario involves maritime/naval actions, so the system uses **maritime-weighted** dimension weights:

```
overall = (0.51 x 0.15) + (0.64 x 0.15) + (0.16 x 0.12) + (0.73 x 0.28)
        + (0.12 x 0.05) + (0.80 x 0.10) + (0.38 x 0.05) + (0.42 x 0.10)
        = 0.077 + 0.096 + 0.019 + 0.204 + 0.006 + 0.080 + 0.019 + 0.042
        = 0.543
```

Structural boosts:
- 7 conflicts x 4% x 0.75 avg confidence = **+21%**
- 3 cross-country tensions x 5% = **+15%**

```
overall = 0.543 + 0.21 + 0.15 = 0.903 -> capped at 1.0 if needed
overall = 90.3%
```

### Step 7: Evidence Dampening

The system checks evidence quality per dimension:
- Maritime: FULL evidence (3 tier-1 sources, high confidence) -> no dampening
- Diplomatic: FULL evidence -> no dampening
- Military: DECLINE (only 1 low-confidence assessment) -> score reduced by 40%: 16% -> **10%**
- Environmental: DECLINE -> 12% -> **7%**

After dampening, the overall score recalculates to approximately **87%**.

### Step 8: Final Classification

| Metric | Value |
|--------|-------|
| Overall score | **87%** |
| Risk level | **Critical** (above 65% with 2+ high dimensions: maritime at 73%, diplomatic at 80%) |
| Risk preset | Balanced |
| Decision | **NO-GO** (overall score 87% exceeds the red threshold of 55%; maritime and diplomatic are both red) |
| Top drivers | Diplomatic (80%), Maritime (73%) |

### What the Analyst Sees

The analyst receives a report showing:
- An overall risk gauge at **87% (Critical)**
- A bar chart with all 8 dimensions, where diplomatic and maritime are highlighted red
- A **NO-GO** recommendation under balanced risk tolerance
- A note that military and environmental dimensions were dampened due to weak evidence
- The top risk drivers identified as diplomatic tension and maritime navigation rights

This tells the analyst: *"This scenario carries very high diplomatic and maritime risk due to multiple countries' navigation policies being violated, but military escalation risk is low based on current evidence."*

---

## Why a Dimension Can Reach 100%

A dimension reaches 100% when multiple signals stack up:

1. Many relevant keywords appear in high-confidence CONFLICT assessments
2. Most assessed objectives are in conflict (high conflict ratio)
3. Multiple cross-country tensions exist (boosting diplomatic and cascade dimensions)
4. Structured signals from the scenario parser add further boosts (legal instruments, targets, timeframes)
5. Contradiction-type signals add targeted boosts

For **diplomatic risk specifically**, a score of 100% typically means: the evidence is full of diplomatic keywords (sanctions, tensions, NATO, alliances), most policy objectives are in conflict, and there are several countries with clashing interests — all reinforcing each other.

---

## Summary

The risk scoring system is designed to be **transparent and evidence-driven**:

- Scores come from what the evidence actually says, not from the scenario description itself
- High-confidence findings carry more weight than uncertain ones
- Dimensions with weak evidence are automatically dampened
- The system adapts its focus to the type of scenario being analyzed
- A commander's intent layer lets analysts adjust sensitivity to match their operational context
