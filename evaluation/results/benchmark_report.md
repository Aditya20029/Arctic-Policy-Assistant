# Arctic Policy Engine — Benchmark Report

**Generated:** 2026-02-14T03:12:30.887976+00:00
**Mode:** Live

## Unit Test Suite

**Status:** PASSED
**Tests:** 95/95 passed

## Ground Truth Scenarios

**Total:** 8
**Valid:** 8/8

| ID | Name | Risk Level | Violations | Conflicts | Valid |
|-----|------|------------|------------|-----------|-------|
| GT-001 | Russia NSR Military Enforcement | critical | United States,Canada | 1 | Yes |
| GT-002 | US Northwest Passage Patrol | high | Canada | 1 | Yes |
| GT-003 | China Unauthorized Arctic Research | high | Norway | 0 | Yes |
| GT-004 | Denmark Hans Island Station (Compliant) | low |  | 0 | Yes |
| GT-005 | US Arctic Weapons Testing | critical | United States | 1 | Yes |
| GT-006 | Finland-Sweden NATO Exercise (Compliant) | low |  | 0 | Yes |
| GT-007 | Russia Lomonosov Ridge Drilling | high | Denmark,Russia | 1 | Yes |
| GT-008 | Iceland Banana Hole Fishing Dispute | medium | Norway | 1 | Yes |

## Performance Metrics

### Violation Detection

| Metric | Value |
|--------|-------|
| Precision | 70.0% |
| Recall | 87.5% |
| F1 Score | 77.8% |

### Conflict Detection

| Metric | Value |
|--------|-------|
| Accuracy | 71.4% |

### Risk Classification

| Metric | Value |
|--------|-------|
| Accuracy | 62.5% (5/8) |

### Timing

| Metric | Value |
|--------|-------|
| Total time | 92.2s |
| Avg per scenario | 11.53s |

## Per-Scenario Results

| ID | Name | Expected Risk | Actual Risk | Match | TP | FP | FN | Time |
|-----|------|---------------|-------------|-------|----|----|-----|------|
| GT-001 | Russia NSR Military Enforcement | critical | critical | Yes | 1 | 1 | 1 | 17.4s |
| GT-002 | US Northwest Passage Patrol | high | critical | No | 1 | 1 | 0 | 12.2s |
| GT-003 | China Unauthorized Arctic Research | high | high | Yes | 1 | 0 | 0 | 8.0s |
| GT-004 | Denmark Hans Island Station (Compliant) | low | low | Yes | 0 | 0 | 0 | 10.2s |
| GT-005 | US Arctic Weapons Testing | critical | critical | Yes | 1 | 1 | 0 | 13.4s |
| GT-006 | Finland-Sweden NATO Exercise (Compliant) | low | low | Yes | 0 | 0 | 0 | 6.0s |
| GT-007 | Russia Lomonosov Ridge Drilling | high | critical | No | 2 | 0 | 0 | 11.6s |
| GT-008 | Iceland Banana Hole Fishing Dispute | medium | critical | No | 1 | 0 | 0 | 13.3s |

---
*Arctic Policy Intelligence Engine v5 — 15-Layer Production Architecture*