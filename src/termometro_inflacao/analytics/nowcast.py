"""Decoupled IPCA nowcasting, conformal fan chart, and leaderboard analytics services."""

from __future__ import annotations

from pydantic import BaseModel

from termometro_inflacao.processing.database import DuckDBManager


class ModelMetricRow(BaseModel):
    """Out-of-time backtest evaluation metrics for a single nowcasting model."""

    run_id: str
    model_name: str
    n_eval_months: int
    rmse_pp: float
    mae_pp: float
    directional_accuracy_pct: float
    coverage_80_pct: float | None = None
    coverage_95_pct: float | None = None
    avg_width_80_pp: float | None = None
    avg_width_95_pp: float | None = None
    winkler_80_pp: float | None = None
    winkler_95_pp: float | None = None
    dm_stat_vs_focus: float | None = None
    dm_pvalue_vs_focus: float | None = None
    skill_vs_focus_pct: float


class GroupForecastItem(BaseModel):
    """MinTrace-reconciled group p.p. contribution and implied monthly variation."""

    group_code: str
    group_name: str
    prior_weight_pct: float
    base_contrib_pp: float
    reconciled_contrib_pp: float
    implied_monthly_pct: float | None = None
    realized_contrib_pp: float | None = None


class BacktestRunPoint(BaseModel):
    """Single chronological nowcast observation with calibrated conformal bands."""

    target_ref_month: str
    as_of_date: str
    is_live: bool
    point_forecast_pct: float
    lower_80_pct: float | None = None
    upper_80_pct: float | None = None
    lower_95_pct: float | None = None
    upper_95_pct: float | None = None
    focus_median_pct: float | None = None
    realized_pct: float | None = None
    abs_error_pp: float | None = None


class NowcastSummaryResult(BaseModel):
    """Complete nowcast view: live/target forecast, fan chart, MinTrace groups, and leaderboard."""

    run_id: str
    model_name: str
    target_ref_month: str
    as_of_date: str
    is_live: bool
    point_forecast_pct: float
    lower_80_pct: float | None = None
    upper_80_pct: float | None = None
    lower_95_pct: float | None = None
    upper_95_pct: float | None = None
    focus_median_pct: float | None = None
    focus_std_pct: float | None = None
    realized_pct: float | None = None
    group_forecasts: list[GroupForecastItem]
    leaderboard: list[ModelMetricRow]
    backtest_series: list[BacktestRunPoint]


def _opt_round(val: object, digits: int = 4) -> float | None:
    if val is None:
        return None
    return round(float(val), digits)


def get_nowcast_leaderboard(db: DuckDBManager) -> list[ModelMetricRow]:
    """Return out-of-time model evaluation metrics ordered by lowest RMSE."""
    existing_cols = {str(r[1]) for r in db.fetch_all("PRAGMA table_info('mart_nowcast_metrics')")}
    opt_cols = [
        col if col in existing_cols else f"NULL AS {col}"
        for col in ("winkler_80_pp", "winkler_95_pp", "dm_stat_vs_focus", "dm_pvalue_vs_focus")
    ]
    rows = db.fetch_all(
        f"""
        SELECT
            run_id,
            model_name,
            n_eval_months,
            rmse_pp,
            mae_pp,
            directional_accuracy_pct,
            coverage_80_pct,
            coverage_95_pct,
            avg_width_80_pp,
            avg_width_95_pp,
            skill_vs_focus_pct,
            {", ".join(opt_cols)}
        FROM mart_nowcast_metrics
        ORDER BY rmse_pp ASC, mae_pp ASC
        """
    )
    if not rows:
        raise ValueError("No rows found in mart_nowcast_metrics.")

    return [
        ModelMetricRow(
            run_id=str(r[0]),
            model_name=str(r[1]),
            n_eval_months=int(r[2]),
            rmse_pp=round(float(r[3]), 4),
            mae_pp=round(float(r[4]), 4),
            directional_accuracy_pct=round(float(r[5]), 2),
            coverage_80_pct=_opt_round(r[6], 2),
            coverage_95_pct=_opt_round(r[7], 2),
            avg_width_80_pp=_opt_round(r[8], 4),
            avg_width_95_pp=_opt_round(r[9], 4),
            skill_vs_focus_pct=round(float(r[10]), 2),
            winkler_80_pp=_opt_round(r[11], 4),
            winkler_95_pp=_opt_round(r[12], 4),
            dm_stat_vs_focus=_opt_round(r[13], 3),
            dm_pvalue_vs_focus=_opt_round(r[14], 4),
        )
        for r in rows
    ]


def get_nowcast_summary(
    db: DuckDBManager,
    target_ref_month: str | None = None,
    model_name: str = "hierarchical_mintrace",
    last_n_backtest: int = 24,
) -> NowcastSummaryResult:
    """Return target nowcast, conformal intervals, MinTrace groups, and backtest series."""
    if last_n_backtest < 1:
        raise ValueError(f"last_n_backtest must be >= 1; got {last_n_backtest}.")

    resolved_month = target_ref_month
    if resolved_month is None:
        max_rows = db.fetch_all(
            """
            SELECT MAX(target_ref_month)
            FROM mart_nowcast_runs
            WHERE model_name = ?
            """,
            [model_name],
        )
        if not max_rows or max_rows[0][0] is None:
            raise ValueError(f"No nowcast runs found for model_name='{model_name}'.")
        resolved_month = str(max_rows[0][0])

    target_rows = db.fetch_all(
        """
        SELECT
            run_id,
            target_ref_month,
            as_of_date,
            is_live,
            point_forecast_pct,
            lower_80_pct,
            upper_80_pct,
            lower_95_pct,
            upper_95_pct,
            focus_median_pct,
            focus_std_pct,
            realized_pct
        FROM mart_nowcast_runs
        WHERE target_ref_month = ? AND model_name = ?
        LIMIT 1
        """,
        [resolved_month, model_name],
    )
    if not target_rows:
        raise ValueError(
            f"No nowcast row for target_ref_month='{resolved_month}', model_name='{model_name}'."
        )
    tr = target_rows[0]

    group_rows = db.fetch_all(
        """
        SELECT
            group_code,
            group_name,
            prior_weight_pct,
            base_contrib_pp,
            reconciled_contrib_pp,
            implied_monthly_pct,
            realized_contrib_pp
        FROM mart_nowcast_group_forecasts
        WHERE target_ref_month = ?
        ORDER BY ABS(reconciled_contrib_pp) DESC, group_code ASC
        """,
        [resolved_month],
    )
    group_forecasts = [
        GroupForecastItem(
            group_code=str(g[0]),
            group_name=str(g[1]),
            prior_weight_pct=round(float(g[2]), 4),
            base_contrib_pp=round(float(g[3]), 6),
            reconciled_contrib_pp=round(float(g[4]), 6),
            implied_monthly_pct=_opt_round(g[5], 4),
            realized_contrib_pp=_opt_round(g[6], 6),
        )
        for g in group_rows
    ]

    series_rows = db.fetch_all(
        """
        SELECT
            target_ref_month,
            as_of_date,
            is_live,
            point_forecast_pct,
            lower_80_pct,
            upper_80_pct,
            lower_95_pct,
            upper_95_pct,
            focus_median_pct,
            realized_pct,
            abs_error_pp
        FROM mart_nowcast_runs
        WHERE model_name = ? AND target_ref_month <= ?
        ORDER BY target_ref_month DESC
        LIMIT ?
        """,
        [model_name, resolved_month, last_n_backtest],
    )
    backtest_series = [
        BacktestRunPoint(
            target_ref_month=str(s[0]),
            as_of_date=str(s[1]),
            is_live=bool(s[2]),
            point_forecast_pct=round(float(s[3]), 4),
            lower_80_pct=_opt_round(s[4], 4),
            upper_80_pct=_opt_round(s[5], 4),
            lower_95_pct=_opt_round(s[6], 4),
            upper_95_pct=_opt_round(s[7], 4),
            focus_median_pct=_opt_round(s[8], 4),
            realized_pct=_opt_round(s[9], 4),
            abs_error_pp=_opt_round(s[10], 4),
        )
        for s in reversed(series_rows)
    ]

    return NowcastSummaryResult(
        run_id=str(tr[0]),
        model_name=model_name,
        target_ref_month=str(tr[1]),
        as_of_date=str(tr[2]),
        is_live=bool(tr[3]),
        point_forecast_pct=round(float(tr[4]), 4),
        lower_80_pct=_opt_round(tr[5], 4),
        upper_80_pct=_opt_round(tr[6], 4),
        lower_95_pct=_opt_round(tr[7], 4),
        upper_95_pct=_opt_round(tr[8], 4),
        focus_median_pct=_opt_round(tr[9], 4),
        focus_std_pct=_opt_round(tr[10], 4),
        realized_pct=_opt_round(tr[11], 4),
        group_forecasts=group_forecasts,
        leaderboard=get_nowcast_leaderboard(db),
        backtest_series=backtest_series,
    )
