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
from typing import Sequence

log = logging.getLogger(__name__)

# ── Post-hoc isotonic calibration remap ──────────────────────────────────
# Derived from the 100-scenario empirical data (March 2026 baseline).
# Piecewise-linear mapping from raw LLM confidence → calibrated confidence
# so the numeric value better matches the observed positive-verdict rate.
#
# Empirical bins:
#   raw 0.00 → accuracy 0.00  (INSUFF_EVIDENCE, well-calibrated)
#   raw 0.30 → accuracy 0.00  (rare, keep low)
#   raw 0.45 → accuracy 0.85  (capped quotes that are usually correct)
#   raw 0.53 → accuracy 0.57  (decent match)
#   raw 0.62 → accuracy 0.58  (slight over)
#   raw 0.76 → accuracy 0.54  (overconfident)
#   raw 0.82 → accuracy 0.54  (overconfident)
#   raw 0.92 → accuracy 0.88  (good)
#
# Knots: (raw_confidence, calibrated_value)
_CALIBRATION_KNOTS: list[tuple[float, float]] = [
    (0.00, 0.00),
    (0.20, 0.10),
    (0.35, 0.30),  # low confidence stays low
    (0.50, 0.50),  # mid-range: identity-ish
    (0.55, 0.55),  # mid-range is roughly correct
    (0.65, 0.58),  # slight overconfidence zone
    (0.75, 0.60),  # overconfident zone, pull down gently
    (0.85, 0.65),  # still slightly overconfident
    (0.92, 0.85),  # high-confidence matches well
    (1.00, 0.95),  # cap near 1.0
]


def calibrate_confidence(raw: float) -> float:
    """Map raw LLM confidence to calibrated confidence via piecewise-linear interpolation."""
    raw = max(0.0, min(1.0, raw))
    knots = _CALIBRATION_KNOTS

    # Below first knot
    if raw <= knots[0][0]:
        return knots[0][1]
    # Above last knot
    if raw >= knots[-1][0]:
        return knots[-1][1]

    # Find enclosing segment and interpolate
    for i in range(len(knots) - 1):
        x0, y0 = knots[i]
        x1, y1 = knots[i + 1]
        if x0 <= raw <= x1:
            t = (raw - x0) / (x1 - x0) if x1 > x0 else 0.0
            return y0 + t * (y1 - y0)

    return raw  # fallback


def calibrate_confidence_batch(raw_confs: Sequence[float]) -> list[float]:
    """Apply calibration remap to a batch of confidence values."""
    return [calibrate_confidence(c) for c in raw_confs]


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

    ece: float = 0.0  # Expected Calibration Error (lower = better)
    mce: float = 0.0  # Maximum Calibration Error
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
                for b in self.bins
                if b.count > 0
            ],
        }


def compute_ece(
    confidences: list[float],
    outcomes: list[bool],
    n_bins: int = 10,
    apply_calibration: bool = True,
) -> CalibrationReport:
    """Compute Expected Calibration Error and related metrics.

    Args:
        confidences: Predicted confidence scores (0.0-1.0).
        outcomes: Actual outcomes (True = correct, False = incorrect).
        n_bins: Number of bins for the calibration histogram.
        apply_calibration: If True, apply post-hoc calibration remap before binning.

    Returns:
        CalibrationReport with ECE, MCE, Brier score, and per-bin data.
    """
    assert len(confidences) == len(outcomes), "Mismatched lengths"
    n = len(confidences)

    if n == 0:
        return CalibrationReport(n_bins=n_bins)

    # Apply post-hoc calibration remap to improve numeric alignment
    if apply_calibration:
        confidences = calibrate_confidence_batch(confidences)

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
        (conf - float(outcome)) ** 2 for conf, outcome in zip(confidences, outcomes)
    ) / max(1, n)

    # Count over/under-confident bins
    overconfident = sum(
        1 for b in bins if b.count > 0 and b.avg_confidence > b.accuracy
    )
    underconfident = sum(
        1 for b in bins if b.count > 0 and b.avg_confidence < b.accuracy
    )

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
        ece,
        mce,
        brier,
        n,
        overconfident,
        underconfident,
    )

    return report


def compute_calibration_from_assessments(
    assessments: list[dict],
    confidence_key: str = "confidence",
    verdict_key: str = "verdict",
    positive_verdicts: tuple = ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"),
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


# ── Calibration Feedback Collection & Knot Refresh ──────────────────────

_KNOTS_UPDATED_AT = "2026-03-26"  # provenance: when the static knots were derived


def log_calibration_feedback(
    raw_confidence: float,
    calibrated_confidence: float,
    verdict_correct: bool,
) -> None:
    """Record a single calibration data point to ops.db for future knot refinement.

    Non-blocking, never raises. Called after each verification pass.
    """
    import os
    import time as _time

    from app.config import OPS_DB_PATH

    if not os.path.exists(OPS_DB_PATH):
        return
    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        con.execute(
            "CREATE TABLE IF NOT EXISTS calibration_feedback ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  raw_confidence REAL NOT NULL,"
            "  calibrated_confidence REAL,"
            "  verdict_correct INTEGER NOT NULL,"
            "  created_at TEXT NOT NULL"
            ")"
        )
        con.execute(
            "INSERT INTO calibration_feedback(raw_confidence, calibrated_confidence, verdict_correct, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                round(raw_confidence, 4),
                round(calibrated_confidence, 4),
                1 if verdict_correct else 0,
                _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
            ),
        )
        con.commit()
    except Exception as e:
        log.debug("calibration feedback log failed (non-fatal): %s", e)


def refresh_knots_from_feedback(min_samples: int = 50) -> dict:
    """Attempt to recompute calibration knots from collected feedback data.

    If sufficient feedback exists (>= min_samples), computes new piecewise-linear
    knots using binned accuracy and updates the module-level _CALIBRATION_KNOTS.

    Returns a status dict with:
      - "status": "updated" | "insufficient_data" | "error"
      - "sample_count": number of feedback rows
      - "knots_updated_at": ISO timestamp if updated
      - "ece_before": ECE with old knots
      - "ece_after": ECE with new knots (only if updated)
    """
    import os
    import time as _time

    global _CALIBRATION_KNOTS, _KNOTS_UPDATED_AT
    from app.config import OPS_DB_PATH

    if not os.path.exists(OPS_DB_PATH):
        return {"status": "error", "reason": "ops.db not found"}

    try:
        from app.db_pool import get_connection

        con = get_connection(OPS_DB_PATH)
        rows = con.execute(
            "SELECT raw_confidence, verdict_correct FROM calibration_feedback"
        ).fetchall()
    except Exception as e:
        return {"status": "error", "reason": str(e)}

    if len(rows) < min_samples:
        return {
            "status": "insufficient_data",
            "sample_count": len(rows),
            "min_required": min_samples,
        }

    # Compute binned accuracy from feedback (10 bins)
    n_bins = 10
    bin_width = 1.0 / n_bins
    bin_counts = [0] * n_bins
    bin_correct = [0] * n_bins

    raw_confs = []
    outcomes = []
    for raw_conf, correct in rows:
        raw_confs.append(raw_conf)
        outcomes.append(bool(correct))
        idx = min(int(raw_conf / bin_width), n_bins - 1)
        bin_counts[idx] += 1
        bin_correct[idx] += correct

    # Compute ECE with current knots (before refresh)
    # Pass raw confs directly — compute_ece applies calibration internally
    ece_before = compute_ece(raw_confs, outcomes).ece

    # Build new knots from binned accuracy
    new_knots: list[tuple[float, float]] = [(0.0, 0.0)]
    for i in range(n_bins):
        if bin_counts[i] >= 3:  # need at least 3 samples per bin
            bin_center = (i + 0.5) * bin_width
            bin_accuracy = bin_correct[i] / bin_counts[i]
            new_knots.append((round(bin_center, 2), round(bin_accuracy, 3)))
    new_knots.append(
        (1.0, min(0.99, new_knots[-1][1] + 0.05 if len(new_knots) > 1 else 0.95))
    )

    # Only update if we have enough resolution (at least 5 knots)
    if len(new_knots) < 5:
        return {
            "status": "insufficient_data",
            "sample_count": len(rows),
            "reason": "too few populated bins for reliable knot estimation",
        }

    # Update global knots
    _CALIBRATION_KNOTS = new_knots
    _KNOTS_UPDATED_AT = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())

    # Compute ECE with new knots (raw confs — calibration applied internally)
    ece_after = compute_ece(raw_confs, outcomes).ece

    log.info(
        "Calibration knots refreshed: %d samples, ECE %.4f → %.4f, %d knots",
        len(rows),
        ece_before,
        ece_after,
        len(new_knots),
    )

    return {
        "status": "updated",
        "sample_count": len(rows),
        "knots_count": len(new_knots),
        "knots_updated_at": _KNOTS_UPDATED_AT,
        "ece_before": round(ece_before, 4),
        "ece_after": round(ece_after, 4),
    }


def get_calibration_status() -> dict:
    """Return current calibration system status for the /calibration/report endpoint."""
    import os

    from app.config import OPS_DB_PATH

    status = {
        "knots_count": len(_CALIBRATION_KNOTS),
        "knots_updated_at": _KNOTS_UPDATED_AT,
        "knots": [(round(x, 2), round(y, 3)) for x, y in _CALIBRATION_KNOTS],
    }

    if os.path.exists(OPS_DB_PATH):
        try:
            from app.db_pool import get_connection

            con = get_connection(OPS_DB_PATH)
            row = con.execute("SELECT COUNT(*) FROM calibration_feedback").fetchone()
            status["feedback_count"] = row[0] if row else 0
        except Exception:
            status["feedback_count"] = 0
    else:
        status["feedback_count"] = 0

    return status
