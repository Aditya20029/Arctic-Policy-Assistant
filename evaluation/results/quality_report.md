# Arctic Policy Engine — Quality Evaluation Report

**Generated:** 2026-02-14T21:50:20.082194+00:00
**Mode:** Stub

## 1. A/B Ablation (Web-On vs Web-Off)

| Scenario | Risk Delta | Violation Delta | Stance Changes | Web Data | Web Sources | Web Latency |
|----------|-----------|-----------------|----------------|----------|-------------|-------------|
| Russia NSR Military Enforcement | +0 | +0 | 0 | No | 0 | 3.3s |
| US Bering Strait Patrol | +0 | +0 | 0 | No | 0 | 3.0s |
| Denmark Hans Island Station | +0 | +0 | 0 | No | 0 | 3.0s |

## 2. Provenance Scoring

- **100.0%** of evaluations have KB citations
- **0.0%** of evaluations are uncited
- **0.0%** of web results have real URLs (vs synthetic summaries)

| Scenario | Evals | KB Cited | Web URL | Synthetic | Uncited |
|----------|-------|----------|---------|-----------|---------|
| Russia NSR Military Enforcement | 8 | 8 | 0 | 0 | 0 |
| US Bering Strait Patrol | 4 | 4 | 0 | 0 | 0 |
| Denmark Hans Island Station | 3 | 3 | 0 | 0 | 0 |

## 3. Stability Check

| Scenario | Runs | Mean Risk | Stdev | Range | Stable |
|----------|------|-----------|-------|-------|--------|
| Russia NSR Military Enforcement | 3 | 75.0 | 0.0 | 0 | Yes |
| US Bering Strait Patrol | 3 | 75.0 | 0.0 | 0 | Yes |
| Denmark Hans Island Station | 3 | 0.0 | 0.0 | 0 | Yes |

## Pass/Fail Thresholds

| Metric | Threshold | Description |
|--------|-----------|-------------|
| Risk stdev | < 10 | Low variance across repeated runs |
| Stance stability | 0 unstable countries | Same evaluation every run |
| KB citation rate | > 50% | Majority of evals have KB citations |
| Uncited rate | < 30% | Few evals lack any citation |
| Web influence | risk_delta != 0 OR stance_changes > 0 | Web context affects output |

---
*Arctic Policy Intelligence Engine v5 — Quality Evaluation Suite*