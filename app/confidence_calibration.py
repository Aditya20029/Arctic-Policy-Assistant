"""
Confidence Calibration Analysis.

Computes how well the system's confidence scores align with actual verdicts.
Produces calibration curves, reliability diagrams, and accuracy metrics
for the dashboard.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# Number of bins for calibration curve
N_BINS = 10


@dataclass
class CalibrationBin:
    """A single bin in a calibration diagram."""

    bin_start: float
    bin_end: float
    mean_confidence: float
    actual_positive_rate: float  # fraction of "correct" verdicts in this bin
    count: int

    def to_dict(self) -> dict:
        return {
            "bin_start": round(self.bin_start, 2),
            "bin_end": round(self.bin_end, 2),
            "mean_confidence": round(self.mean_confidence, 3),
            "actual_positive_rate": round(self.actual_positive_rate, 3),
            "count": self.count,
        }


@dataclass
class CalibrationReport:
    """Full calibration analysis for a set of assessments."""

    total_assessments: int = 0
    bins: list[CalibrationBin] = field(default_factory=list)
    expected_calibration_error: float = (
        0.0  # ECE: weighted avg |conf - acc| across bins
    )
    max_calibration_error: float = 0.0  # MCE: max |conf - acc| across bins
    overconfidence_ratio: float = 0.0  # fraction of bins where conf > acc
    underconfidence_ratio: float = 0.0  # fraction of bins where conf < acc
    brier_score: float = 0.0  # mean squared error of confidence
    by_verdict: dict = field(default_factory=dict)
    by_country: dict = field(default_factory=dict)
    confidence_stats: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "total_assessments": self.total_assessments,
            "bins": [b.to_dict() for b in self.bins],
            "expected_calibration_error": round(self.expected_calibration_error, 4),
            "max_calibration_error": round(self.max_calibration_error, 4),
            "overconfidence_ratio": round(self.overconfidence_ratio, 3),
            "underconfidence_ratio": round(self.underconfidence_ratio, 3),
            "brier_score": round(self.brier_score, 4),
            "by_verdict": self.by_verdict,
            "by_country": self.by_country,
            "confidence_stats": self.confidence_stats,
        }


def _is_positive_verdict(verdict: str) -> bool:
    """Define what counts as a 'positive' (confident-should-be-high) verdict."""
    return verdict in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT")


def compute_calibration(assessments: list[dict[str, Any]]) -> CalibrationReport:
    """Compute confidence calibration metrics from a list of assessments.

    A well-calibrated system should have: when it says 80% confidence,
    ~80% of those assessments should have definitive verdicts (SATISFIED/CONFLICT).
    """
    report = CalibrationReport()
    report.total_assessments = len(assessments)

    if not assessments:
        return report

    # Extract confidence + binary outcome pairs
    pairs: list[tuple[float, int]] = []  # (confidence, is_positive)
    confidences: list[float] = []
    by_verdict: dict[str, list[float]] = {}
    by_country: dict[str, list[float]] = {}

    for a in assessments:
        conf = a.get("confidence") or 0.0
        verdict = a.get("verdict", "")
        country = a.get("country", "unknown")
        is_pos = 1 if _is_positive_verdict(verdict) else 0

        pairs.append((conf, is_pos))
        confidences.append(conf)

        if verdict not in by_verdict:
            by_verdict[verdict] = []
        by_verdict[verdict].append(conf)

        if country not in by_country:
            by_country[country] = []
        by_country[country].append(conf)

    # Confidence statistics
    mean_conf = sum(confidences) / len(confidences) if confidences else 0
    sorted_conf = sorted(confidences)
    median_conf = sorted_conf[len(sorted_conf) // 2] if sorted_conf else 0
    std_conf = (
        math.sqrt(sum((c - mean_conf) ** 2 for c in confidences) / len(confidences))
        if confidences
        else 0
    )

    report.confidence_stats = {
        "mean": round(mean_conf, 3),
        "median": round(median_conf, 3),
        "std": round(std_conf, 3),
        "min": round(min(confidences), 3) if confidences else 0,
        "max": round(max(confidences), 3) if confidences else 0,
    }

    # Per-verdict stats
    for verdict, confs in by_verdict.items():
        v_mean = sum(confs) / len(confs) if confs else 0
        report.by_verdict[verdict] = {
            "count": len(confs),
            "mean_confidence": round(v_mean, 3),
            "min_confidence": round(min(confs), 3) if confs else 0,
            "max_confidence": round(max(confs), 3) if confs else 0,
        }

    # Per-country stats
    for country, confs in by_country.items():
        c_mean = sum(confs) / len(confs) if confs else 0
        report.by_country[country] = {
            "count": len(confs),
            "mean_confidence": round(c_mean, 3),
        }

    # Binned calibration curve
    bin_width = 1.0 / N_BINS
    n_total = len(pairs)
    ece_sum = 0.0
    mce = 0.0
    overconf_bins = 0
    underconf_bins = 0
    bins_with_data = 0

    for i in range(N_BINS):
        bin_start = i * bin_width
        bin_end = (i + 1) * bin_width

        # Collect assessments in this bin (last bin includes upper boundary c == bin_end)
        if i == N_BINS - 1:
            bin_pairs = [(c, p) for c, p in pairs if bin_start <= c <= bin_end]
        else:
            bin_pairs = [(c, p) for c, p in pairs if bin_start <= c < bin_end]

        if not bin_pairs:
            report.bins.append(
                CalibrationBin(
                    bin_start=bin_start,
                    bin_end=bin_end,
                    mean_confidence=bin_start + bin_width / 2,
                    actual_positive_rate=0.0,
                    count=0,
                )
            )
            continue

        mean_conf_bin = sum(c for c, _ in bin_pairs) / len(bin_pairs)
        actual_rate = sum(p for _, p in bin_pairs) / len(bin_pairs)
        gap = abs(mean_conf_bin - actual_rate)

        report.bins.append(
            CalibrationBin(
                bin_start=bin_start,
                bin_end=bin_end,
                mean_confidence=mean_conf_bin,
                actual_positive_rate=actual_rate,
                count=len(bin_pairs),
            )
        )

        # ECE contribution (weighted by bin size)
        ece_sum += (len(bin_pairs) / n_total) * gap
        mce = max(mce, gap)
        bins_with_data += 1

        if mean_conf_bin > actual_rate:
            overconf_bins += 1
        elif mean_conf_bin < actual_rate:
            underconf_bins += 1

    report.expected_calibration_error = ece_sum
    report.max_calibration_error = mce

    if bins_with_data > 0:
        report.overconfidence_ratio = overconf_bins / bins_with_data
        report.underconfidence_ratio = underconf_bins / bins_with_data

    # Brier score: mean squared error between confidence and outcome
    brier = sum((c - p) ** 2 for c, p in pairs) / len(pairs) if pairs else 0.0
    report.brier_score = brier

    log.info(
        "calibration: %d assessments, ECE=%.4f, MCE=%.4f, Brier=%.4f, overconf=%.0f%%, underconf=%.0f%%",
        len(assessments),
        report.expected_calibration_error,
        report.max_calibration_error,
        report.brier_score,
        report.overconfidence_ratio * 100,
        report.underconfidence_ratio * 100,
    )

    return report
