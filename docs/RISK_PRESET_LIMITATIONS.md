# Risk Preset System: Limitations & Edge-Case Failure Analysis

## Overview

The risk preset system (conservative / balanced / aggressive) controls three dimensions of analysis: banding thresholds, conflict amplification, and evidence dampening. This document catalogs known failure modes, edge cases, and design tradeoffs.

**Rating**: 8.7/10 (external review, March 2026)

---

## Known Failure Modes

### 1. Emerging-Crisis Underreaction
**Affected preset**: Aggressive
**Failure**: Scenarios with weak direct evidence but serious escalation patterns (coercive vessel shadowing, radar lock-ons, gray-zone interference) may be undercalled because aggressive mode dampens heavily on thin evidence.
**Limitation**: The aggressive preset may produce false negatives in early-stage or gray-zone scenarios where escalation signals appear before robust evidentiary confirmation is available.

### 2. Conservative Overreaction to Ambiguous Legal Disputes
**Affected preset**: Conservative
**Failure**: Routine detention, fisheries enforcement, or administrative restrictions in disputed legal space without military mobilization may be escalated to red-coded posture.
**Limitation**: The conservative preset may overweight unresolved legal conflict relative to actual operational escalation, increasing false positives in treaty-interpretation or regulatory-enforcement cases.

### 3. Threshold Discontinuity
**Affected preset**: All
**Failure**: A diplomatic score moving from 0.34 to 0.35 in Balanced suddenly changes band from green to amber.
**Limitation**: Preset banding introduces threshold effects, where modest score differences may result in categorical label changes that overstate underlying analytical change.

### 4. Same Scenario, Very Different Colors
**Affected preset**: All (especially in demos)
**Failure**: Same scenario produces red (conservative), amber (balanced), green (aggressive). Users may interpret this as model inconsistency.
**Limitation**: Preset-based outputs can appear inconsistent across modes unless users understand that each preset encodes a distinct decision philosophy rather than a different factual interpretation.

### 5. Evidence-Quality Asymmetry Across Dimensions
**Affected preset**: All
**Failure**: Legal/treaty dimensions are richly grounded while economic/environmental risk has sparse evidence, causing uneven scoring.
**Limitation**: Dimension scores may partly reflect evidence availability rather than real-world salience, especially when legal sources are abundant but environmental, economic, or operational evidence is sparse.

### 6. Source-Rich Legalism Bias
**Affected preset**: All (especially Balanced)
**Failure**: System overweights what is easiest to cite: treaties, white papers, regulations, and court rulings.
**Limitation**: The framework may exhibit legal-source bias, favoring dimensions that are well represented in formal authorities over more fluid diplomatic or operational indicators.

### 7. Scenario-Premise Laundering
**Affected preset**: All (pipeline issue)
**Failure**: "Norway detained a vessel" appears as a factual finding even though the detention is only part of the hypothetical scenario.
**Limitation**: The system may overstate factual grounding when scenario premises are not cleanly separated from independently retrieved evidence, creating a risk of scenario-fact laundering.
**Mitigation**: [PREMISE] tag added (March 2026) to distinguish scenario-supplied facts from evidence-backed facts.

### 8. Preset Misuse by End Users
**Affected preset**: All
**Failure**: Users choose the preset that gives the answer they want (e.g., aggressive to keep cases green).
**Limitation**: Preset selection introduces governance risk because users may choose a mode that aligns with their desired outcome rather than the operational context.

### 9. Conflicts Without Escalation Signals
**Affected preset**: Conservative most
**Failure**: Longstanding Norway-Russia Svalbard disagreements resurface in text without force movement or operational disruption.
**Limitation**: Conflict-sensitive presets may overestimate risk in scenarios involving chronic, normalized disputes that are politically significant but not actively escalating.

### 10. Sparse-Country Coverage
**Affected preset**: All
**Failure**: One country has rich direct policy evidence; the opposing actor has little or none.
**Limitation**: Outputs may become one-sided when one actor has dense policy coverage and the opposing actor has limited or generic evidence, reducing comparison fairness and bilateral interpretability.

### 11. Recency Masking
**Affected preset**: All
**Failure**: Recent but general Arctic policy statements are used to support specific fisheries-enforcement disputes.
**Limitation**: Recency signals can overstate relevance when current but high-level policy documents are used to support highly specific legal or operational disputes.

### 12. Green with Caveats Overload
**Affected preset**: Aggressive most
**Failure**: System returns green overall but with many caveats, contested issues, and evidence gaps. Users anchor on the color.
**Limitation**: Even with contested-issue indicators, users may overweight the headline risk color and underweight embedded caveats, especially in permissive presets.
**Mitigation**: Contested issue badge added (March 2026) — persists even when overall is green.

---

## Top 5 Limitations for Capstone Report

1. **Preset dependence** — outputs vary by design, not by fact
2. **Scenario-premise laundering risk** — hypothetical events may appear as grounded facts
3. **Threshold discontinuity** — small score changes can produce abrupt category shifts
4. **Evidence availability bias by dimension** — well-sourced dimensions dominate
5. **False negatives in aggressive / false positives in conservative** — inherent to posture-based analysis

---

## Summary Paragraph (for capstone report)

> The preset framework improves interpretability by making risk posture explicit, but it also introduces tradeoffs. Conservative mode may overstate risk in legally contested yet operationally contained scenarios, while Aggressive mode may understate risk in emerging crises where evidence is still incomplete. Because score banding relies on thresholds, small numerical changes can produce abrupt category shifts. In addition, some dimensions are easier to ground than others, which can bias outputs toward well-sourced legal and policy factors over less documented diplomatic, economic, or environmental dynamics. Finally, the system must carefully separate hypothetical scenario premises from independently retrieved evidence; otherwise, it risks presenting scenario facts as externally validated findings.

---

## Preset Behavior Summary

| Aspect | Conservative | Balanced | Aggressive |
|--------|-------------|----------|------------|
| **Philosophy** | Risk until proven safe | Balance signal & evidence | Only flag with proof |
| **False positive risk** | Higher | Moderate | Lower |
| **False negative risk** | Lower | Moderate | Higher |
| **Best for** | Crisis, high-stakes ops | Routine planning | Noise filtering |
| **Conflict weight** | 1.3x | 1.0x | 0.9x |
| **Weak evidence policy** | 20% reduction | 40% reduction | 55% reduction |
| **Banding (green→amber)** | 0.25 | 0.35 | 0.45 |
| **Banding (amber→red)** | 0.45 | 0.55 | 0.65 |
