"""Regional U-MIDAS + national-anchor spread nowcasting for all 16 IBGE areas."""

from __future__ import annotations

import logging
import math
from typing import Any

import numpy as np
import polars as pl
from pydantic import BaseModel
from sklearn.impute import SimpleImputer
from sklearn.linear_model import RidgeCV
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from termometro_inflacao.config import Settings
from termometro_inflacao.features.nowcast_vintage import (
    ipca15_release_date,
    ipca_release_date,
    shift_ref_month,
)
from termometro_inflacao.modeling.conformal import compute_conformal_intervals
from termometro_inflacao.modeling.nowcast import compute_winkler_score
from termometro_inflacao.processing.lakehouse import DeltaLakeManager
from termometro_inflacao.processing.marts import persist_mart_tables

logger = logging.getLogger(__name__)

BASE_SPREAD_COLS: tuple[str, ...] = (
    "reg_lag1_pct",
    "reg_lag2_pct",
    "reg_lag12_pct",
    "reg_spread_lag1_pct",
    "anp_uf_gas_mtd_pct",
    "anp_uf_ethanol_mtd_pct",
    "month_sin",
    "month_cos",
)

RAGGED_IPCA15_COLS: tuple[str, ...] = (
    "ipca15_reg_curr_pct",
    "ipca15_reg_spread_pct",
)


class RegionalNowcastOutcome(BaseModel):
    """Summary metrics returned after computing regional out-of-time and live nowcasts."""

    run_id: str
    regions_modeled: int
    ipca15_regions_count: int
    live_target_month: str | None
    mean_rmse_pp: float
    mean_skill_vs_national_pct: float
    ipca15_mean_skill_pct: float | None
    table_outcomes: list[dict[str, Any]]


def _make_spread_ridge() -> Pipeline:
    return Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scaler", StandardScaler()),
            ("ridge", RidgeCV(alphas=np.logspace(-1, 3, 20))),
        ]
    )


def _normalize_product_name(raw: str | None) -> str:
    if not raw:
        return ""
    lower = raw.lower()
    if "gasolina" in lower:
        return "gas"
    if "etanol" in lower or "álcool" in lower:
        return "ethanol"
    return ""


def _build_anp_weekly_index(
    stg_anp: pl.DataFrame | None,
) -> dict[tuple[str, str], list[tuple[str, str, float]]]:
    """Map (scope_key, fuel_key) -> sorted list of (week_end, month_str, avg_price_brl)."""
    if stg_anp is None or stg_anp.height == 0:
        return {}
    index: dict[tuple[str, str], list[tuple[str, str, float]]] = {}
    needed = ["week_end", "scope_level", "state_uf", "product", "avg_price_brl"]
    if any(col not in stg_anp.columns for col in needed):
        return {}

    for rec in stg_anp.select(needed).iter_rows(named=True):
        price = rec["avg_price_brl"]
        week_end = rec["week_end"]
        if price is None or week_end is None:
            continue
        fuel = _normalize_product_name(str(rec["product"]))
        if not fuel:
            continue
        scope = str(rec["scope_level"]).upper()
        if scope == "BR":
            scope_key = "BR"
        elif scope == "UF" and rec["state_uf"]:
            scope_key = str(rec["state_uf"]).upper()
        else:
            continue
        we_str = str(week_end)[:10]
        month_str = we_str[:7]
        index.setdefault((scope_key, fuel), []).append((we_str, month_str, float(price)))

    for key in index:
        index[key].sort(key=lambda item: item[0])
    return index


def _compute_anp_mtd_pct(
    anp_index: dict[tuple[str, str], list[tuple[str, str, float]]],
    uf_code: str,
    fuel_key: str,
    target_month: str,
    as_of_date: str,
) -> float | None:
    """Compute strictly causal MTD % fuel price variation vs. prior calendar month mean."""
    prev_month = shift_ref_month(target_month, -1)
    for scope_key in (uf_code.upper(), "BR"):
        series = anp_index.get((scope_key, fuel_key), [])
        if not series:
            continue
        curr_vals = [p for we, m, p in series if m == target_month and we <= as_of_date]
        prev_vals = [p for we, m, p in series if m == prev_month and we <= as_of_date]
        if curr_vals and prev_vals:
            prev_mean = float(np.mean(prev_vals))
            if prev_mean > 0.0:
                return ((float(np.mean(curr_vals)) / prev_mean) - 1.0) * 100.0
    return None


def _active_spread_cols(
    train_rows: list[dict[str, Any]],
    step_row: dict[str, Any],
) -> list[str]:
    cols = list(BASE_SPREAD_COLS)
    for rcol in RAGGED_IPCA15_COLS:
        if step_row.get(rcol) is None:
            continue
        non_null_train = sum(1 for r in train_rows if r.get(rcol) is not None)
        if non_null_train >= 10:
            cols.append(rcol)
    return cols


def _rows_to_matrix(rows: list[dict[str, Any]], cols: list[str]) -> np.ndarray:
    mat = np.full((len(rows), len(cols)), np.nan, dtype=float)
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            val = r.get(c)
            if val is not None and not (isinstance(val, float) and math.isnan(val)):
                mat[i, j] = float(val)
    return mat


def run_regional_nowcast_pipeline(
    settings: Settings,
    min_train_months: int = 18,
    conformal_window: int = 24,
    min_calibration_samples: int = 12,
) -> RegionalNowcastOutcome:
    """Compute out-of-time and live regional nowcasts anchored on national MinTrace."""
    marts_lake = DeltaLakeManager(settings.marts_dir)
    staging_lake = DeltaLakeManager(settings.staging_dir)

    nat_runs = (
        marts_lake.read_table("mart_nowcast_runs")
        .filter(pl.col("model_name") == "hierarchical_mintrace")
        .sort("target_ref_month")
    )
    if nat_runs.height == 0:
        raise ValueError("mart_nowcast_runs missing 'hierarchical_mintrace' rows.")

    dim_region = marts_lake.read_table("dim_region").sort(
        ["is_headline_brazil", "region_name"], descending=[True, False]
    )
    stg_ipca = staging_lake.read_table("stg_ibge_ipca")
    stg_ipca15 = (
        staging_lake.read_table("stg_ibge_ipca15")
        if staging_lake.table_exists("stg_ibge_ipca15")
        else None
    )
    stg_anp = (
        staging_lake.read_table("stg_anp_fuels")
        if staging_lake.table_exists("stg_anp_fuels")
        else None
    )

    # Regional headline IPCA lookup: (ref_month, region_code) -> monthly_pct
    ipca_head_lookup: dict[tuple[str, str], float] = {}
    ipca_head_df = stg_ipca.filter(
        (pl.col("item_code") == "7169") & pl.col("monthly_pct").is_not_null()
    )
    for rec in ipca_head_df.select(["ref_month", "region_code", "monthly_pct"]).iter_rows(
        named=True
    ):
        ipca_head_lookup[(str(rec["ref_month"]), str(rec["region_code"]))] = float(
            rec["monthly_pct"]
        )

    # Regional IPCA-15 headline lookup: (ref_month, region_code) -> monthly_pct
    ipca15_lookup: dict[tuple[str, str], float] = {}
    ipca15_regions: set[str] = set()
    if stg_ipca15 is not None and stg_ipca15.height > 0:
        df15 = stg_ipca15.filter(
            (pl.col("item_code") == "7169") & pl.col("monthly_pct").is_not_null()
        )
        for rec in df15.select(["ref_month", "region_code", "monthly_pct"]).iter_rows(named=True):
            rc = str(rec["region_code"])
            ipca15_lookup[(str(rec["ref_month"]), rc)] = float(rec["monthly_pct"])
            ipca15_regions.add(rc)

    anp_index = _build_anp_weekly_index(stg_anp)
    nat_records = nat_runs.to_dicts()
    run_id = str(nat_records[-1]["run_id"])
    all_ipca_months = sorted({m for m, _ in ipca_head_lookup})

    regional_run_rows: list[dict[str, Any]] = []
    regional_metric_rows: list[dict[str, Any]] = []

    nat_anchor_by_month = {
        str(r["target_ref_month"]): float(r["point_forecast_pct"]) for r in nat_records
    }
    nat_by_month = {str(r["target_ref_month"]): r for r in nat_records}

    for reg in dim_region.iter_rows(named=True):
        reg_code = str(reg["region_code"])
        reg_name = str(reg["region_name"])
        uf_code = str(reg["uf_code"] or "BR")
        is_br = bool(reg["is_headline_brazil"])

        if is_br:
            eval_rows: list[dict[str, Any]] = []
            for nr in nat_records:
                m_str = str(nr["target_ref_month"])
                as_of = str(nr["as_of_date"])
                is_live = bool(nr["is_live"])
                point = float(nr["point_forecast_pct"])
                realized = (
                    float(nr["realized_pct"]) if nr.get("realized_pct") is not None else None
                )
                l80 = float(nr["lower_80_pct"]) if nr.get("lower_80_pct") is not None else None
                u80 = float(nr["upper_80_pct"]) if nr.get("upper_80_pct") is not None else None
                l95 = float(nr["lower_95_pct"]) if nr.get("lower_95_pct") is not None else None
                u95 = float(nr["upper_95_pct"]) if nr.get("upper_95_pct") is not None else None
                i15_val = (
                    ipca15_lookup.get((m_str, "1"))
                    if as_of >= ipca15_release_date(m_str)
                    else None
                )
                row_out = {
                    "run_id": run_id,
                    "target_ref_month": m_str,
                    "as_of_date": as_of,
                    "is_live": is_live,
                    "region_code": reg_code,
                    "region_name": reg_name,
                    "uf_code": uf_code,
                    "has_ipca15": True,
                    "methodology_tier": "national_mintrace",
                    "national_anchor_pct": point,
                    "predicted_spread_pp": 0.0,
                    "point_forecast_pct": point,
                    "lower_80_pct": l80,
                    "upper_80_pct": u80,
                    "lower_95_pct": l95,
                    "upper_95_pct": u95,
                    "realized_pct": realized,
                    "ipca15_reg_curr_pct": i15_val,
                    "anp_uf_gas_mtd_pct": _compute_anp_mtd_pct(
                        anp_index, "BR", "gas", m_str, as_of
                    ),
                }
                regional_run_rows.append(row_out)
                if realized is not None:
                    eval_rows.append(row_out)

            if eval_rows:
                errs = [
                    float(r["realized_pct"]) - float(r["point_forecast_pct"])
                    for r in eval_rows
                ]
                rmse = float(np.sqrt(np.mean(np.square(errs))))
                mae = float(np.mean(np.abs(errs)))
                dir_hits = []
                for r in eval_rows:
                    lag1 = ipca_head_lookup.get((shift_ref_month(r["target_ref_month"], -1), "1"))
                    if lag1 is not None:
                        dir_hits.append(
                            (float(r["point_forecast_pct"]) >= lag1)
                            == (float(r["realized_pct"]) >= lag1)
                        )
                dir_acc = (sum(dir_hits) / len(dir_hits) * 100.0) if dir_hits else 0.0
                iv_eval = [r for r in eval_rows if r["lower_80_pct"] is not None]
                cov_80 = (
                    sum(
                        1
                        for r in iv_eval
                        if float(r["lower_80_pct"])
                        <= float(r["realized_pct"])
                        <= float(r["upper_80_pct"])
                    )
                    / len(iv_eval)
                    * 100.0
                    if iv_eval
                    else None
                )
                cov_95 = (
                    sum(
                        1
                        for r in iv_eval
                        if float(r["lower_95_pct"])
                        <= float(r["realized_pct"])
                        <= float(r["upper_95_pct"])
                    )
                    / len(iv_eval)
                    * 100.0
                    if iv_eval
                    else None
                )
                w80 = (
                    compute_winkler_score(
                        [float(r["realized_pct"]) for r in iv_eval],
                        [float(r["lower_80_pct"]) for r in iv_eval],
                        [float(r["upper_80_pct"]) for r in iv_eval],
                        alpha=0.20,
                    )
                    if iv_eval
                    else None
                )
                regional_metric_rows.append(
                    {
                        "run_id": run_id,
                        "region_code": reg_code,
                        "region_name": reg_name,
                        "uf_code": uf_code,
                        "has_ipca15": True,
                        "methodology_tier": "national_mintrace",
                        "n_eval_months": len(eval_rows),
                        "rmse_pp": rmse,
                        "mae_pp": mae,
                        "directional_accuracy_pct": dir_acc,
                        "coverage_80_pct": cov_80,
                        "coverage_95_pct": cov_95,
                        "winkler_80_pp": w80,
                        "national_anchor_rmse_pp": rmse,
                        "skill_vs_national_pct": 0.0,
                    }
                )
            continue

        # Regional area modeling (16 capital/metropolitan areas)
        has_ipca15 = reg_code in ipca15_regions
        tier = "ipca15_umidas_spread" if has_ipca15 else "national_anchor_anp_spread"

        # Pre-build historical feature rows for realized months (used in expanding train sets)
        month_list = sorted(set(all_ipca_months) | set(nat_by_month.keys()))
        feature_by_month: dict[str, dict[str, Any]] = {}
        for m_str in month_list:
            nr = nat_by_month.get(m_str)
            as_of = str(nr["as_of_date"]) if nr is not None else f"{m_str}-28"
            m_num = int(m_str.split("-")[1])
            angle = 2.0 * math.pi * (m_num - 1) / 12.0

            lag1_m = shift_ref_month(m_str, -1)
            lag2_m = shift_ref_month(m_str, -2)
            lag12_m = shift_ref_month(m_str, -12)

            reg_lag1 = ipca_head_lookup.get((lag1_m, reg_code))
            br_lag1 = ipca_head_lookup.get((lag1_m, "1"))
            reg_realized = ipca_head_lookup.get((m_str, reg_code))
            br_realized = ipca_head_lookup.get((m_str, "1"))
            anchor_val = nat_anchor_by_month.get(m_str, br_realized)

            # Strictly ragged-edge IPCA-15 visibility
            i15_visible = as_of >= ipca15_release_date(m_str)
            i15_reg = ipca15_lookup.get((m_str, reg_code)) if (has_ipca15 and i15_visible) else None
            i15_br = ipca15_lookup.get((m_str, "1")) if i15_visible else None
            i15_spread = (
                (i15_reg - i15_br) if (i15_reg is not None and i15_br is not None) else None
            )

            spread_target = (
                (reg_realized - anchor_val)
                if (reg_realized is not None and anchor_val is not None)
                else None
            )

            feature_by_month[m_str] = {
                "target_ref_month": m_str,
                "as_of_date": as_of,
                "reg_lag1_pct": reg_lag1,
                "reg_lag2_pct": ipca_head_lookup.get((lag2_m, reg_code)),
                "reg_lag12_pct": ipca_head_lookup.get((lag12_m, reg_code)),
                "reg_spread_lag1_pct": (
                    (reg_lag1 - br_lag1)
                    if (reg_lag1 is not None and br_lag1 is not None)
                    else None
                ),
                "anp_uf_gas_mtd_pct": _compute_anp_mtd_pct(anp_index, uf_code, "gas", m_str, as_of),
                "anp_uf_ethanol_mtd_pct": _compute_anp_mtd_pct(
                    anp_index, uf_code, "ethanol", m_str, as_of
                ),
                "month_sin": math.sin(angle),
                "month_cos": math.cos(angle),
                "ipca15_reg_curr_pct": i15_reg,
                "ipca15_reg_spread_pct": i15_spread,
                "national_anchor_pct": anchor_val,
                "realized_pct": reg_realized,
                "spread_target": spread_target,
            }

        reg_preds_seq: list[dict[str, Any]] = []
        for nr in nat_records:
            eval_m = str(nr["target_ref_month"])
            as_of = str(nr["as_of_date"])
            is_live = bool(nr["is_live"])
            step_row = feature_by_month[eval_m]
            anchor = float(nr["point_forecast_pct"])

            # Strictly causal training rows: only months released on or before `as_of`
            train_rows = [
                fr
                for m_k, fr in sorted(feature_by_month.items())
                if m_k < eval_m
                and ipca_release_date(m_k) <= as_of
                and fr["spread_target"] is not None
            ]

            if len(train_rows) >= max(8, min_train_months // 2):
                active_cols = _active_spread_cols(train_rows, step_row)
                x_tr = _rows_to_matrix(train_rows, active_cols)
                y_tr = np.array([float(r["spread_target"]) for r in train_rows], dtype=float)
                x_step = _rows_to_matrix([step_row], active_cols)
                pipe = _make_spread_ridge()
                pipe.fit(x_tr, y_tr)
                pred_spread = float(pipe.predict(x_step)[0])
            else:
                pred_spread = (
                    float(step_row["ipca15_reg_spread_pct"])
                    if step_row.get("ipca15_reg_spread_pct") is not None
                    else float(np.mean([float(r["spread_target"]) for r in train_rows]))
                    if train_rows
                    else 0.0
                )

            pred_point = anchor + pred_spread
            reg_preds_seq.append(
                {
                    "run_id": run_id,
                    "target_ref_month": eval_m,
                    "as_of_date": as_of,
                    "is_live": is_live,
                    "region_code": reg_code,
                    "region_name": reg_name,
                    "uf_code": uf_code,
                    "has_ipca15": has_ipca15,
                    "methodology_tier": tier,
                    "national_anchor_pct": anchor,
                    "predicted_spread_pp": pred_spread,
                    "point_forecast_pct": pred_point,
                    "realized_pct": step_row["realized_pct"],
                    "ipca15_reg_curr_pct": step_row["ipca15_reg_curr_pct"],
                    "anp_uf_gas_mtd_pct": step_row["anp_uf_gas_mtd_pct"],
                }
            )

        y_true_seq = [r["realized_pct"] for r in reg_preds_seq]
        y_pred_seq = [float(r["point_forecast_pct"]) for r in reg_preds_seq]
        intervals = compute_conformal_intervals(
            y_true=y_true_seq,
            y_pred=y_pred_seq,
            window=conformal_window,
            min_calibration_samples=min_calibration_samples,
        )

        eval_pairs: list[tuple[dict[str, Any], Any]] = []
        for r, iv in zip(reg_preds_seq, intervals, strict=True):
            full_row = {
                **r,
                "lower_80_pct": iv.lower_80,
                "upper_80_pct": iv.upper_80,
                "lower_95_pct": iv.lower_95,
                "upper_95_pct": iv.upper_95,
            }
            regional_run_rows.append(full_row)
            if r["realized_pct"] is not None:
                eval_pairs.append((full_row, iv))

        if eval_pairs:
            errs = [
                float(r["realized_pct"]) - float(r["point_forecast_pct"])
                for r, _ in eval_pairs
            ]
            nat_errs = [
                float(r["realized_pct"]) - float(r["national_anchor_pct"]) for r, _ in eval_pairs
            ]
            rmse = float(np.sqrt(np.mean(np.square(errs))))
            nat_rmse = float(np.sqrt(np.mean(np.square(nat_errs))))
            mae = float(np.mean(np.abs(errs)))
            skill = ((1.0 - rmse / nat_rmse) * 100.0) if nat_rmse > 0.0 else 0.0

            dir_hits = []
            for r, _ in eval_pairs:
                lag1 = ipca_head_lookup.get((shift_ref_month(r["target_ref_month"], -1), reg_code))
                if lag1 is not None:
                    dir_hits.append(
                        (float(r["point_forecast_pct"]) >= lag1)
                        == (float(r["realized_pct"]) >= lag1)
                    )
            dir_acc = (sum(dir_hits) / len(dir_hits) * 100.0) if dir_hits else 0.0

            iv_eval = [(r, iv) for r, iv in eval_pairs if iv.lower_80 is not None]
            cov_80 = (
                sum(
                    1
                    for r, iv in iv_eval
                    if float(iv.lower_80) <= float(r["realized_pct"]) <= float(iv.upper_80)
                )
                / len(iv_eval)
                * 100.0
                if iv_eval
                else None
            )
            cov_95 = (
                sum(
                    1
                    for r, iv in iv_eval
                    if float(iv.lower_95) <= float(r["realized_pct"]) <= float(iv.upper_95)
                )
                / len(iv_eval)
                * 100.0
                if iv_eval
                else None
            )
            w80 = (
                compute_winkler_score(
                    [float(r["realized_pct"]) for r, _ in iv_eval],
                    [float(iv.lower_80) for _, iv in iv_eval],
                    [float(iv.upper_80) for _, iv in iv_eval],
                    alpha=0.20,
                )
                if iv_eval
                else None
            )
            regional_metric_rows.append(
                {
                    "run_id": run_id,
                    "region_code": reg_code,
                    "region_name": reg_name,
                    "uf_code": uf_code,
                    "has_ipca15": has_ipca15,
                    "methodology_tier": tier,
                    "n_eval_months": len(eval_pairs),
                    "rmse_pp": rmse,
                    "mae_pp": mae,
                    "directional_accuracy_pct": dir_acc,
                    "coverage_80_pct": cov_80,
                    "coverage_95_pct": cov_95,
                    "winkler_80_pp": w80,
                    "national_anchor_rmse_pp": nat_rmse,
                    "skill_vs_national_pct": skill,
                }
            )

    reg_runs_df = pl.DataFrame(regional_run_rows).sort(["region_code", "target_ref_month"])
    reg_metrics_df = pl.DataFrame(
        regional_metric_rows,
        schema={
            "run_id": pl.Utf8(),
            "region_code": pl.Utf8(),
            "region_name": pl.Utf8(),
            "uf_code": pl.Utf8(),
            "has_ipca15": pl.Boolean(),
            "methodology_tier": pl.Utf8(),
            "n_eval_months": pl.Int32(),
            "rmse_pp": pl.Float64(),
            "mae_pp": pl.Float64(),
            "directional_accuracy_pct": pl.Float64(),
            "coverage_80_pct": pl.Float64(),
            "coverage_95_pct": pl.Float64(),
            "winkler_80_pp": pl.Float64(),
            "national_anchor_rmse_pp": pl.Float64(),
            "skill_vs_national_pct": pl.Float64(),
        },
    ).sort(["has_ipca15", "rmse_pp"], descending=[True, False])

    outcomes = persist_mart_tables(
        settings,
        {
            "mart_nowcast_regional": reg_runs_df,
            "mart_nowcast_regional_metrics": reg_metrics_df,
        },
        schema_mode="overwrite",
    )

    non_br = reg_metrics_df.filter(pl.col("region_code") != "1")
    i15_only = non_br.filter(pl.col("has_ipca15"))
    live_rows = reg_runs_df.filter(pl.col("is_live"))
    live_m = str(live_rows["target_ref_month"].max()) if live_rows.height > 0 else None

    return RegionalNowcastOutcome(
        run_id=run_id,
        regions_modeled=int(non_br.height),
        ipca15_regions_count=int(i15_only.height),
        live_target_month=live_m,
        mean_rmse_pp=round(float(non_br["rmse_pp"].mean() or 0.0), 4),
        mean_skill_vs_national_pct=round(float(non_br["skill_vs_national_pct"].mean() or 0.0), 2),
        ipca15_mean_skill_pct=(
            round(float(i15_only["skill_vs_national_pct"].mean() or 0.0), 2)
            if i15_only.height > 0
            else None
        ),
        table_outcomes=[o.model_dump() for o in outcomes],
    )
