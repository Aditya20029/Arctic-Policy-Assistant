"""
Item 23: Calibration Evaluation (Expected Calibration Error)

Computes ECE and related metrics for confidence calibration assessment.
Given predicted confidences and actual outcomes, measures how well the
system's confidence scores match reality.

Supports:
  - Expected Calibration Error (ECE) with configurable bins
  - Maximum Calibration Error (MCE)
  - Per-bin accuracy and confidence summaries
  - Brier score for probabilistic calibration
  - Reliability diagram data for visualization
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class CalibrationBin:
    """A single calibration bin."""
    bin_start: float
    bin_end: float
    count: int = 0
    sum_confidence: float = 0.0
    sum_correct: float = 0.0

    @property
    def avg_confidence(self) -> float:
        return self.sum_confidence / max(1, self.count)

    @property
    def accuracy(self) -> float:
        return self.sum_correct / max(1, self.count)

    @property
    def gap(self) -> float:
        return abs(self.avg_confidence - self.accuracy)


@dataclass
class CalibrationReport:
    """Complete calibration evaluation results."""
    ece: float = 0.0          # Expected Calibration Error (lower = better)
    mce: float = 0.0          # Maximum Calibration Error
    brier_score: float = 0.0  # Brier score (lower = better)
    n_samples: int = 0
    n_bins: int = 10
    bins: list[CalibrationBin] = field(default_factory=list)
    overconfident_count: int = 0  # Bins where confidence > accuracy
    underconfident_count: int = 0  # Bins where confidence < accuracy

    def to_dict(self) -> dict:
        return {
            "ece": round(self.ece, 4),
            "mce": round(self.mce, 4),
            "brier_score": round(self.brier_score, 4),
            "n_samples": self.n_samples,
            "n_bins": self.n_bins,
            "overconfident_count": self.overconfident_count,
            "underconfident_count": self.underconfident_count,
            "bins": [
                {
                    "range": f"{b.bin_start:.1f}-{b.bin_end:.1f}",
                    "count": b.count,
                    "avg_confidence": round(b.avg_confidence, 3),
                    "accuracy": round(b.accuracy, 3),
                    "gap": round(b.gap, 3),
                }
                for b in self.bins if b.count > 0
            ],
        }


def compute_ece(
    confidences: list[float],
    outcomes: list[bool],
    n_bins: int = 10,
) -> CalibrationReport:
    """Compute Expected Calibration Error and related metrics.

    Args:
        confidences: Predicted confidence scores (0.0-1.0).
        outcomes: Actual outcomes (True = correct, False = incorrect).
        n_bins: Number of bins for the calibration histogram.

    Returns:
        CalibrationReport with ECE, MCE, Brier score, and per-bin data.
    """
    assert len(confidences) == len(outcomes), "Mismatched lengths"
    n = len(confidences)

    if n == 0:
        return CalibrationReport(n_bins=n_bins)

    # Create bins
    bin_width = 1.0 / n_bins
    bins = [
        CalibrationBin(bin_start=i * bin_width, bin_end=(i + 1) * bin_width)
        for i in range(n_bins)
    ]

    # Assign samples to bins
    for conf, outcome in zip(confidences, outcomes):
        bin_idx = min(int(conf / bin_width), n_bins - 1)
        bins[bin_idx].count += 1
        bins[bin_idx].sum_confidence += conf
        bins[bin_idx].sum_correct += float(outcome)

    # Compute ECE (weighted average of bin gaps)
    ece = sum(b.count * b.gap for b in bins) / max(1, n)

    # Compute MCE (maximum bin gap)
    mce = max((b.gap for b in bins if b.count > 0), default=0.0)

    # Compute Brier score
    brier = sum(
        (conf - float(outcome)) ** 2
        for conf, outcome in zip(confidences, outcomes)
    ) / max(1, n)

    # Count over/under-confident bins
    overconfident = sum(1 for b in bins if b.count > 0 and b.avg_confidence > b.accuracy)
    underconfident = sum(1 for b in bins if b.count > 0 and b.avg_confidence < b.accuracy)

    report = CalibrationReport(
        ece=ece,
        mce=mce,
        brier_score=brier,
        n_samples=n,
        n_bins=n_bins,
        bins=bins,
        overconfident_count=overconfident,
        underconfident_count=underconfident,
    )

    log.info(
        "calibration: ECE=%.4f MCE=%.4f Brier=%.4f n=%d overconf=%d underconf=%d",
        ece, mce, brier, n, overconfident, underconfident,
    )

    return report


def compute_calibration_from_assessments(
    assessments: list[dict],
    confidence_key: str = "confidence",
    verdict_key: str = "verdict",
    positive_verdicts: tuple = ("SATISFIED",),
    n_bins: int = 10,
) -> CalibrationReport:
    """Compute calibration from pipeline assessment results.

    Extracts confidence and outcome from assessment dicts.

    Args:
        assessments: List of assessment dicts.
        confidence_key: Key for confidence value.
        verdict_key: Key for verdict/outcome.
        positive_verdicts: Verdicts considered "correct" (positive outcome).
        n_bins: Number of calibration bins.
    """
    confidences = []
    outcomes = []

    for a in assessments:
        conf = a.get(confidence_key)
        verdict = a.get(verdict_key)
        if conf is not None and verdict is not None:
            confidences.append(float(conf))
            outcomes.append(verdict in positive_verdicts)

    return compute_ece(confidences, outcomes, n_bins=n_bins)
