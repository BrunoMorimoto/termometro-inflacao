"""Causal finite-sample conformal prediction intervals for time-series nowcasting."""

from __future__ import annotations

import math

import numpy as np
from pydantic import BaseModel


class ConformalInterval(BaseModel):
    """Calibrated 80% and 95% prediction intervals for a single forecast step."""

    lower_80: float | None = None
    upper_80: float | None = None
    lower_95: float | None = None
    upper_95: float | None = None
    n_cal_scores: int = 0


def _finite_sample_quantile(scores: list[float], alpha: float) -> float:
    n = len(scores)
    q = min(1.0, math.ceil((1.0 - alpha) * (n + 1)) / n)
    return float(np.quantile(np.asarray(scores, dtype=float), q, method="higher"))


def compute_conformal_intervals(
    y_true: list[float | None],
    y_pred: list[float],
    window: int = 24,
    min_calibration_samples: int = 12,
) -> list[ConformalInterval]:
    """Compute strictly causal rolling split-conformal intervals over chronological forecasts."""
    if len(y_true) != len(y_pred):
        raise ValueError(
            f"y_true ({len(y_true)}) and y_pred ({len(y_pred)}) must have identical length."
        )
    if window < 1:
        raise ValueError(f"window must be >= 1; got {window}.")
    if min_calibration_samples < 1:
        raise ValueError(
            f"min_calibration_samples must be >= 1; got {min_calibration_samples}."
        )

    past_abs_residuals: list[float] = []
    intervals: list[ConformalInterval] = []

    for actual, pred in zip(y_true, y_pred, strict=True):
        cal_window = past_abs_residuals[-window:]
        if len(cal_window) >= min_calibration_samples:
            radius_80 = _finite_sample_quantile(cal_window, alpha=0.20)
            radius_95 = _finite_sample_quantile(cal_window, alpha=0.05)
            intervals.append(
                ConformalInterval(
                    lower_80=pred - radius_80,
                    upper_80=pred + radius_80,
                    lower_95=pred - radius_95,
                    upper_95=pred + radius_95,
                    n_cal_scores=len(cal_window),
                )
            )
        else:
            intervals.append(ConformalInterval(n_cal_scores=len(cal_window)))

        # Update calibration buffer strictly after emitting the step forecast
        if actual is not None:
            past_abs_residuals.append(abs(float(actual) - float(pred)))

    return intervals
