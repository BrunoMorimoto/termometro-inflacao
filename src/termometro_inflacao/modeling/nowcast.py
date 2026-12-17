"""Multi-frequency U-MIDAS + Nixtla MinTrace hierarchical nowcasting pipeline."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
import polars as pl
from hierarchicalforecast.core import HierarchicalReconciliation
from hierarchicalforecast.methods import BottomUp, MinTrace
from lightgbm import LGBMRegressor
from pydantic import BaseModel
from scipy import stats
from sklearn.impute import SimpleImputer
from sklearn.linear_model import RidgeCV
from sklearn.model_selection import KFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES, IPCA_GROUP_NAMES
from termometro_inflacao.config import Settings
from termometro_inflacao.modeling.conformal import compute_conformal_intervals
from termometro_inflacao.processing.lakehouse import DeltaLakeManager
from termometro_inflacao.processing.marts import persist_mart_tables

logger = logging.getLogger(__name__)

AR_SEASONAL_COLS: tuple[str, ...] = (
    "lag1_value",
    "lag2_value",
    "lag12_value",
    "month_sin",
    "month_cos",
    "is_feb_education",
    "is_year_end_dec",
)

UMIDAS_FEATURE_COLS: tuple[str, ...] = (
    "lag1_value",
    "lag2_value",
    "lag3_mean_value",
    "lag12_value",
    "lag1_headline_pct",
    "focus_median_30d",
    "focus_median_4d",
    "focus_std_30d",
    "focus_rev_7d",
    "anp_weeks_observed",
    "anp_gas_w1_pct",
    "anp_gas_w2_pct",
    "anp_gas_w3_pct",
    "anp_gas_w4_pct",
    "anp_gas_mtd_pct",
    "anp_ethanol_mtd_pct",
    "anp_diesel_mtd_pct",
    "anp_glp_mtd_pct",
    "ptax_mtd_pct",
    "ptax_lag1_mom_pct",
    "selic_level",
    "ibc_br_lag2_mom_pct",
    "ipca15_curr_value",
    "ipca15_lag1_value",
    "ipca15_curr_headline_pct",
    "month_sin",
    "month_cos",
    "is_feb_education",
    "is_year_end_dec",
)

SAME_MONTH_IPCA15_COLS: frozenset[str] = frozenset(
    {"ipca15_curr_value", "ipca15_curr_headline_pct"}
)


def _is_observed(val: Any) -> bool:
    if val is None:
        return False
    try:
        return math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


def _active_umidas_cols(
    train_df: pl.DataFrame,
    step_row: dict[str, Any],
) -> tuple[str, ...]:
    """Select vintage-available U-MIDAS features, dropping same-month IPCA-15 at ragged edges."""
    cols: list[str] = []
    for col in UMIDAS_FEATURE_COLS:
        if col not in train_df.columns:
            continue
        if col in SAME_MONTH_IPCA15_COLS and not _is_observed(step_row.get(col)):
            continue
        if train_df[col].drop_nulls().len() == 0:
            continue
        cols.append(col)
    return tuple(cols)

HIERARCHY_IDS: tuple[str, ...] = ("7169", *IPCA_GROUP_CODES)


class NowcastPipelineOutcome(BaseModel):
    """Summary returned after running expanding out-of-time nowcast & live forecast."""

    run_id: str
    eval_months: int
    live_target_month: str | None
    live_as_of_date: str | None
    live_mintrace_forecast_pct: float | None
    live_focus_median_pct: float | None
    leaderboard: list[dict[str, Any]]
    table_outcomes: list[dict[str, Any]]


def _make_ridge_pipeline() -> Pipeline:
    return Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scaler", StandardScaler()),
            ("ridge", RidgeCV(alphas=np.logspace(-2, 3, 25))),
        ]
    )


def _to_numpy(df: pl.DataFrame, cols: tuple[str, ...]) -> np.ndarray:
    return df.select(list(cols)).to_numpy().astype(float)


def _build_summing_matrix() -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    bottom = list(IPCA_GROUP_CODES)
    s_mat = np.vstack([np.ones((1, len(bottom))), np.eye(len(bottom))])
    s_df = pd.DataFrame(s_mat, columns=bottom)
    s_df.insert(0, "unique_id", list(HIERARCHY_IDS))
    tags = {
        "Total": np.array(["7169"]),
        "Groups": np.array(bottom),
    }
    return s_df, tags


def _focus_baseline_pred(row: dict[str, Any]) -> float:
    for key in ("focus_median_30d", "focus_median_4d", "lag1_headline_pct"):
        val = row.get(key)
        if val is not None and not math.isnan(float(val)):
            return float(val)
    return 0.0


def compute_winkler_score(
    y_true: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    alpha: float,
) -> float:
    """Compute mean Winkler interval score (lower is better; penalizes width and misses)."""
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be in (0, 1); got {alpha}.")
    if not y_true:
        raise ValueError("Cannot compute Winkler score on an empty sequence.")
    penalty = 2.0 / alpha
    scores: list[float] = []
    for y, lo, hi in zip(y_true, lower, upper, strict=True):
        width = float(hi) - float(lo)
        miss = 0.0
        if float(y) < float(lo):
            miss = penalty * (float(lo) - float(y))
        elif float(y) > float(hi):
            miss = penalty * (float(y) - float(hi))
        scores.append(width + miss)
    return float(np.mean(scores))


def compute_diebold_mariano(
    model_errors: Sequence[float],
    benchmark_errors: Sequence[float],
    h: int = 1,
) -> tuple[float | None, float | None]:
    """Compute two-sided HLN-adjusted Diebold-Mariano statistic and p-value vs. benchmark."""
    if h < 1:
        raise ValueError(f"Horizon h must be >= 1; got {h}.")
    e_m = np.asarray(model_errors, dtype=float)
    e_b = np.asarray(benchmark_errors, dtype=float)
    if e_m.shape != e_b.shape:
        raise ValueError("model_errors and benchmark_errors must have equal length.")
    n = int(e_m.shape[0])
    if n < 5:
        return None, None

    d = (e_m**2) - (e_b**2)
    d_bar = float(np.mean(d))
    d_centered = d - d_bar
    gamma_0 = float(np.dot(d_centered, d_centered) / n)
    var_sum = gamma_0
    for k in range(1, min(h, n)):
        gamma_k = float(np.dot(d_centered[k:], d_centered[:-k]) / n)
        weight = 1.0 - (k / h)
        var_sum += 2.0 * weight * gamma_k

    long_run_var = var_sum / n
    if long_run_var <= 1e-15:
        return None, None

    dm_raw = d_bar / math.sqrt(long_run_var)
    hln_factor = math.sqrt(max(1e-9, (n + 1.0 - 2.0 * h + (h * (h - 1.0)) / n) / n))
    dm_stat = dm_raw * hln_factor
    p_value = 2.0 * float(stats.t.sf(abs(dm_stat), df=n - 1))
    return float(dm_stat), float(p_value)


def run_nowcast_pipeline(
    settings: Settings,
    min_train_months: int = 24,
    conformal_window: int = 24,
    min_calibration_samples: int = 12,
) -> NowcastPipelineOutcome:
    """Run expanding out-of-time backtest + live hierarchical MinTrace nowcast."""
    features_lake = DeltaLakeManager(settings.features_dir)
    feat_df = features_lake.read_table("feat_nowcast_vintage").sort(
        ["target_ref_month", "hierarchy_level", "item_code"]
    )

    headline_all = feat_df.filter(pl.col("item_code") == "7169").sort("target_ref_month")
    realized_months = headline_all.filter(
        (~pl.col("is_live")) & pl.col("target_value").is_not_null()
    )["target_ref_month"].to_list()
    live_months = headline_all.filter(pl.col("is_live"))["target_ref_month"].to_list()

    if len(realized_months) <= min_train_months:
        raise ValueError(
            f"Need > {min_train_months} realized months in feat_nowcast_vintage; "
            f"got {len(realized_months)}."
        )

    eval_months = realized_months[min_train_months:] + live_months
    run_id = datetime.now(UTC).strftime("nowcast_%Y%m%dT%H%M%SZ")
    s_df, tags = _build_summing_matrix()
    reconciler = HierarchicalReconciliation(
        reconcilers=[BottomUp(), MinTrace(method="mint_shrink")]
    )

    model_names = (
        "focus_median",
        "ar1_seasonal",
        "umidas_ridge",
        "umidas_lgbm",
        "hierarchical_bottom_up",
        "hierarchical_mintrace",
    )
    preds_by_model: dict[str, list[dict[str, Any]]] = {name: [] for name in model_names}
    group_forecast_rows: list[dict[str, Any]] = []

    for eval_m in eval_months:
        train_slice = feat_df.filter(
            (pl.col("target_ref_month") < eval_m)
            & (~pl.col("is_live"))
            & pl.col("target_value").is_not_null()
        )
        step_slice = feat_df.filter(pl.col("target_ref_month") == eval_m)

        head_train = train_slice.filter(pl.col("item_code") == "7169").sort("target_ref_month")
        head_step = step_slice.filter(pl.col("item_code") == "7169")
        head_row = head_step.to_dicts()[0]
        as_of = str(head_row["as_of_date"])
        is_live = bool(head_row["is_live"])
        realized_head = (
            float(head_row["target_value"]) if head_row["target_value"] is not None else None
        )
        focus_med = (
            float(head_row["focus_median_30d"])
            if head_row["focus_median_30d"] is not None
            else None
        )
        focus_std = (
            float(head_row["focus_std_30d"]) if head_row["focus_std_30d"] is not None else None
        )
        lag1_head = (
            float(head_row["lag1_headline_pct"])
            if head_row["lag1_headline_pct"] is not None
            else None
        )

        # 1. Focus median baseline
        focus_pred = _focus_baseline_pred(head_row)

        # 2. AR + Seasonal Ridge baseline
        y_head_train = head_train["target_value"].to_numpy().astype(float)
        ar_pipe = _make_ridge_pipeline()
        ar_pipe.fit(_to_numpy(head_train, AR_SEASONAL_COLS), y_head_train)
        ar_pred = float(ar_pipe.predict(_to_numpy(head_step, AR_SEASONAL_COLS))[0])

        # 3. Direct U-MIDAS Ridge (headline) with ragged-edge availability conditioning
        head_active_cols = _active_umidas_cols(head_train, head_row)
        x_umidas_head_train = _to_numpy(head_train, head_active_cols)
        x_umidas_head_step = _to_numpy(head_step, head_active_cols)
        ridge_head = _make_ridge_pipeline()
        ridge_head.fit(x_umidas_head_train, y_head_train)
        ridge_pred = float(ridge_head.predict(x_umidas_head_step)[0])

        # 4. Direct U-MIDAS LightGBM (headline)
        lgbm_imputer = SimpleImputer(strategy="median", keep_empty_features=True)
        x_lgbm_train = lgbm_imputer.fit_transform(x_umidas_head_train)
        x_lgbm_step = lgbm_imputer.transform(x_umidas_head_step)
        lgbm_model = LGBMRegressor(
            n_estimators=80,
            max_depth=3,
            num_leaves=7,
            min_child_samples=min(8, max(2, len(y_head_train) // 4)),
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            random_state=settings.random_seed,
            verbosity=-1,
        )
        lgbm_model.fit(x_lgbm_train, y_head_train)
        lgbm_pred = float(lgbm_model.predict(x_lgbm_step)[0])

        # 5 & 6. Hierarchical U-MIDAS + BottomUp & MinTrace reconciliation
        # Use out-of-fold CV residuals strictly within train (< eval_m) so MinTrace
        # estimates genuine forecast error covariance without in-sample overfitting.
        y_df_records: list[dict[str, Any]] = []
        y_hat_records: list[dict[str, Any]] = []
        base_group_preds: dict[str, float] = {}
        step_group_meta: dict[str, dict[str, Any]] = {}

        step_ds = pd.Timestamp(f"{eval_m}-01")
        n_splits = min(5, max(2, len(y_head_train) // 4))
        cv = KFold(n_splits=n_splits, shuffle=False)
        head_oof_hat = cross_val_predict(
            _make_ridge_pipeline(), x_umidas_head_train, y_head_train, cv=cv
        )
        for uid in HIERARCHY_IDS:
            uid_train = train_slice.filter(pl.col("item_code") == uid).sort("target_ref_month")
            uid_step = step_slice.filter(pl.col("item_code") == uid)
            uid_step_dict = uid_step.to_dicts()[0]
            if uid != "7169":
                step_group_meta[uid] = uid_step_dict

            if uid == "7169":
                uid_train_hat = head_oof_hat
                uid_step_hat = ridge_pred
            else:
                uid_active_cols = _active_umidas_cols(uid_train, uid_step_dict)
                x_u_tr = _to_numpy(uid_train, uid_active_cols)
                y_u_tr = uid_train["target_value"].to_numpy().astype(float)
                uid_pipe = _make_ridge_pipeline()
                uid_pipe.fit(x_u_tr, y_u_tr)
                uid_train_hat = cross_val_predict(
                    _make_ridge_pipeline(), x_u_tr, y_u_tr, cv=cv
                )
                uid_step_hat = float(uid_pipe.predict(_to_numpy(uid_step, uid_active_cols))[0])
                base_group_preds[uid] = uid_step_hat

            train_months_u = uid_train["target_ref_month"].to_list()
            train_y_u = uid_train["target_value"].to_list()
            for m_str, y_val, y_hat_val in zip(
                train_months_u, train_y_u, uid_train_hat, strict=True
            ):
                y_df_records.append(
                    {
                        "unique_id": uid,
                        "ds": pd.Timestamp(f"{m_str}-01"),
                        "y": float(y_val),
                        "umidas_base": float(y_hat_val),
                    }
                )
            y_hat_records.append(
                {
                    "unique_id": uid,
                    "ds": step_ds,
                    "umidas_base": uid_step_hat,
                }
            )

        rec_df = reconciler.reconcile(
            Y_hat_df=pd.DataFrame(y_hat_records),
            Y_df=pd.DataFrame(y_df_records),
            S_df=s_df,
            tags=tags,
        )
        bu_col = "umidas_base/BottomUp"
        mint_col = "umidas_base/MinTrace_method-mint_shrink"

        bu_pred = float(rec_df.loc[rec_df["unique_id"] == "7169", bu_col].iloc[0])
        mint_pred = float(rec_df.loc[rec_df["unique_id"] == "7169", mint_col].iloc[0])

        for group_code in IPCA_GROUP_CODES:
            rec_contrib = float(rec_df.loc[rec_df["unique_id"] == group_code, mint_col].iloc[0])
            g_meta = step_group_meta[group_code]
            prior_w = g_meta.get("prior_weight_pct")
            prior_w_f = float(prior_w) if prior_w is not None else 0.0
            implied_pct = (rec_contrib / (prior_w_f / 100.0)) if prior_w_f > 0.0 else None
            realized_contrib = (
                float(g_meta["target_value"]) if g_meta.get("target_value") is not None else None
            )
            group_forecast_rows.append(
                {
                    "run_id": run_id,
                    "target_ref_month": eval_m,
                    "as_of_date": as_of,
                    "is_live": is_live,
                    "group_code": group_code,
                    "group_name": IPCA_GROUP_NAMES[group_code],
                    "prior_weight_pct": prior_w_f,
                    "base_contrib_pp": base_group_preds[group_code],
                    "reconciled_contrib_pp": rec_contrib,
                    "implied_monthly_pct": implied_pct,
                    "realized_contrib_pp": realized_contrib,
                }
            )

        step_preds = {
            "focus_median": focus_pred,
            "ar1_seasonal": ar_pred,
            "umidas_ridge": ridge_pred,
            "umidas_lgbm": lgbm_pred,
            "hierarchical_bottom_up": bu_pred,
            "hierarchical_mintrace": mint_pred,
        }
        for model_name, pred_val in step_preds.items():
            preds_by_model[model_name].append(
                {
                    "run_id": run_id,
                    "target_ref_month": eval_m,
                    "as_of_date": as_of,
                    "is_live": is_live,
                    "model_name": model_name,
                    "point_forecast_pct": pred_val,
                    "focus_median_pct": focus_med,
                    "focus_std_pct": focus_std,
                    "realized_pct": realized_head,
                    "lag1_headline_pct": lag1_head,
                    "abs_error_pp": (
                        abs(realized_head - pred_val) if realized_head is not None else None
                    ),
                }
            )

    # Apply strictly causal conformal prediction per model & compute leaderboard metrics
    run_rows: list[dict[str, Any]] = []
    metric_rows: list[dict[str, Any]] = []

    focus_eval_rows = [r for r in preds_by_model["focus_median"] if r["realized_pct"] is not None]
    focus_errs = [
        float(r["realized_pct"]) - float(r["point_forecast_pct"]) for r in focus_eval_rows
    ]
    focus_rmse = float(np.sqrt(np.mean(np.square(focus_errs))))

    for model_name in model_names:
        m_rows = preds_by_model[model_name]
        y_true_seq = [r["realized_pct"] for r in m_rows]
        y_pred_seq = [float(r["point_forecast_pct"]) for r in m_rows]
        intervals = compute_conformal_intervals(
            y_true=y_true_seq,
            y_pred=y_pred_seq,
            window=conformal_window,
            min_calibration_samples=min_calibration_samples,
        )

        for row, iv in zip(m_rows, intervals, strict=True):
            run_rows.append(
                {
                    "run_id": row["run_id"],
                    "target_ref_month": row["target_ref_month"],
                    "as_of_date": row["as_of_date"],
                    "is_live": row["is_live"],
                    "model_name": row["model_name"],
                    "point_forecast_pct": row["point_forecast_pct"],
                    "lower_80_pct": iv.lower_80,
                    "upper_80_pct": iv.upper_80,
                    "lower_95_pct": iv.lower_95,
                    "upper_95_pct": iv.upper_95,
                    "focus_median_pct": row["focus_median_pct"],
                    "focus_std_pct": row["focus_std_pct"],
                    "realized_pct": row["realized_pct"],
                    "abs_error_pp": row["abs_error_pp"],
                }
            )

        eval_pairs = [
            (r, iv)
            for r, iv in zip(m_rows, intervals, strict=True)
            if r["realized_pct"] is not None
        ]
        errs = [float(r["realized_pct"]) - float(r["point_forecast_pct"]) for r, _ in eval_pairs]
        rmse = float(np.sqrt(np.mean(np.square(errs))))
        mae = float(np.mean(np.abs(errs)))

        dir_hits = [
            (float(r["point_forecast_pct"]) >= float(r["lag1_headline_pct"]))
            == (float(r["realized_pct"]) >= float(r["lag1_headline_pct"]))
            for r, _ in eval_pairs
            if r["lag1_headline_pct"] is not None
        ]
        dir_acc = (sum(dir_hits) / len(dir_hits) * 100.0) if dir_hits else 0.0

        iv_eval = [(r, iv) for r, iv in eval_pairs if iv.lower_80 is not None]
        if iv_eval:
            cov_80 = (
                sum(
                    1
                    for r, iv in iv_eval
                    if iv.lower_80 <= float(r["realized_pct"]) <= iv.upper_80  # type: ignore[operator]
                )
                / len(iv_eval)
                * 100.0
            )
            cov_95 = (
                sum(
                    1
                    for r, iv in iv_eval
                    if iv.lower_95 <= float(r["realized_pct"]) <= iv.upper_95  # type: ignore[operator]
                )
                / len(iv_eval)
                * 100.0
            )
            w_80 = float(
                np.mean([float(iv.upper_80) - float(iv.lower_80) for _, iv in iv_eval])  # type: ignore[arg-type]
            )
            w_95 = float(
                np.mean([float(iv.upper_95) - float(iv.lower_95) for _, iv in iv_eval])  # type: ignore[arg-type]
            )
            y_iv = [float(r["realized_pct"]) for r, _ in iv_eval]
            winkler_80: float | None = compute_winkler_score(
                y_true=y_iv,
                lower=[float(iv.lower_80) for _, iv in iv_eval],  # type: ignore[arg-type]
                upper=[float(iv.upper_80) for _, iv in iv_eval],  # type: ignore[arg-type]
                alpha=0.20,
            )
            winkler_95: float | None = compute_winkler_score(
                y_true=y_iv,
                lower=[float(iv.lower_95) for _, iv in iv_eval],  # type: ignore[arg-type]
                upper=[float(iv.upper_95) for _, iv in iv_eval],  # type: ignore[arg-type]
                alpha=0.05,
            )
        else:
            cov_80, cov_95, w_80, w_95, winkler_80, winkler_95 = None, None, None, None, None, None

        if model_name == "focus_median":
            dm_stat, dm_pval = None, None
        else:
            dm_stat, dm_pval = compute_diebold_mariano(errs, focus_errs, h=1)

        skill = ((1.0 - rmse / focus_rmse) * 100.0) if focus_rmse > 0.0 else 0.0
        metric_rows.append(
            {
                "run_id": run_id,
                "model_name": model_name,
                "n_eval_months": len(eval_pairs),
                "rmse_pp": rmse,
                "mae_pp": mae,
                "directional_accuracy_pct": dir_acc,
                "coverage_80_pct": cov_80,
                "coverage_95_pct": cov_95,
                "avg_width_80_pp": w_80,
                "avg_width_95_pp": w_95,
                "winkler_80_pp": winkler_80,
                "winkler_95_pp": winkler_95,
                "dm_stat_vs_focus": dm_stat,
                "dm_pvalue_vs_focus": dm_pval,
                "skill_vs_focus_pct": skill,
            }
        )

    runs_df = pl.DataFrame(run_rows).sort(["target_ref_month", "model_name"])
    groups_df = pl.DataFrame(group_forecast_rows).sort(["target_ref_month", "group_code"])
    metrics_df = pl.DataFrame(
        metric_rows,
        schema={
            "run_id": pl.Utf8(),
            "model_name": pl.Utf8(),
            "n_eval_months": pl.Int32(),
            "rmse_pp": pl.Float64(),
            "mae_pp": pl.Float64(),
            "directional_accuracy_pct": pl.Float64(),
            "coverage_80_pct": pl.Float64(),
            "coverage_95_pct": pl.Float64(),
            "avg_width_80_pp": pl.Float64(),
            "avg_width_95_pp": pl.Float64(),
            "winkler_80_pp": pl.Float64(),
            "winkler_95_pp": pl.Float64(),
            "dm_stat_vs_focus": pl.Float64(),
            "dm_pvalue_vs_focus": pl.Float64(),
            "skill_vs_focus_pct": pl.Float64(),
        },
    ).sort("rmse_pp")

    outcomes = persist_mart_tables(
        settings,
        {
            "mart_nowcast_runs": runs_df,
            "mart_nowcast_group_forecasts": groups_df,
            "mart_nowcast_metrics": metrics_df,
        },
        schema_mode="overwrite",
    )

    live_mint = runs_df.filter(
        pl.col("is_live") & (pl.col("model_name") == "hierarchical_mintrace")
    )
    live_target_m = str(live_mint["target_ref_month"][0]) if live_mint.height > 0 else None
    live_as_of = str(live_mint["as_of_date"][0]) if live_mint.height > 0 else None
    live_pred = float(live_mint["point_forecast_pct"][0]) if live_mint.height > 0 else None
    live_focus = (
        float(live_mint["focus_median_pct"][0])
        if (live_mint.height > 0 and live_mint["focus_median_pct"][0] is not None)
        else None
    )

    return NowcastPipelineOutcome(
        run_id=run_id,
        eval_months=len(realized_months) - min_train_months,
        live_target_month=live_target_m,
        live_as_of_date=live_as_of,
        live_mintrace_forecast_pct=round(live_pred, 4) if live_pred is not None else None,
        live_focus_median_pct=round(live_focus, 4) if live_focus is not None else None,
        leaderboard=metrics_df.to_dicts(),
        table_outcomes=[o.model_dump() for o in outcomes],
    )
