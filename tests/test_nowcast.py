"""Offline unit tests for conformal prediction, U-MIDAS/MinTrace nowcast, and analytics."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import polars as pl

from termometro_inflacao.analytics import (
    IPCA_GROUP_CODES,
    get_nowcast_leaderboard,
    get_nowcast_summary,
)
from termometro_inflacao.config import Settings
from termometro_inflacao.features.nowcast_vintage import (
    FEAT_NOWCAST_SCHEMA,
    month_end_date,
    next_ref_month,
    shift_ref_month,
)
from termometro_inflacao.modeling import (
    compute_conformal_intervals,
    compute_diebold_mariano,
    compute_winkler_score,
    run_nowcast_pipeline,
)
from termometro_inflacao.processing import DeltaLakeManager, DuckDBManager


def test_conformal_intervals_are_causal_and_nested() -> None:
    rng = np.random.default_rng(7)
    y_true: list[float | None] = [float(0.4 + rng.normal(0, 0.1)) for _ in range(30)] + [None]
    y_pred = [0.4 for _ in range(31)]

    iv_base = compute_conformal_intervals(y_true, y_pred, window=15, min_calibration_samples=10)
    assert len(iv_base) == 31
    assert all(iv.lower_80 is None for iv in iv_base[:10])
    for iv in iv_base[10:]:
        assert iv.lower_95 is not None and iv.lower_80 is not None
        assert iv.upper_80 is not None and iv.upper_95 is not None
        assert iv.lower_95 <= iv.lower_80 <= 0.4 <= iv.upper_80 <= iv.upper_95

    # Perturbing future actuals at index >= 20 must NOT alter intervals at indices < 20
    y_true_perturbed = list(y_true)
    for idx in range(20, 30):
        y_true_perturbed[idx] = 5.0
    iv_pert = compute_conformal_intervals(
        y_true_perturbed, y_pred, window=15, min_calibration_samples=10
    )
    assert iv_base[:20] == iv_pert[:20]
    assert iv_pert[25].upper_95 > iv_base[25].upper_95  # type: ignore[operator]


def _seed_synthetic_features(settings: Settings, n_realized: int = 36) -> None:
    settings.ensure_directories()
    lake = DeltaLakeManager(settings.features_dir)
    rng = np.random.default_rng(42)

    group_w = 100.0 / len(IPCA_GROUP_CODES)
    rows = []
    months = [shift_ref_month("2022-01", idx) for idx in range(n_realized)]
    live_m = next_ref_month(months[-1])

    all_months = [(m, False) for m in months] + [(live_m, True)]
    prev_head = 0.40
    for _idx, (m, is_live) in enumerate(all_months):
        month_num = int(m.split("-")[1])
        angle = 2.0 * math.pi * (month_num - 1) / 12.0
        gas_mtd = float(rng.normal(0.0, 2.0))
        ptax_mtd = float(rng.normal(0.0, 1.5))
        focus_med = 0.35 + 0.04 * gas_mtd + 0.2 * prev_head

        group_contribs = {
            c: float(0.04 + 0.005 * gas_mtd + rng.normal(0.0, 0.01))
            for c in IPCA_GROUP_CODES
        }
        headline = float(sum(group_contribs.values()))
        as_of = month_end_date(m) if not is_live else f"{m}-15"

        ipca15_head = headline * 0.9 + float(rng.normal(0.0, 0.08))
        shared = {
            "target_ref_month": m,
            "as_of_date": as_of,
            "is_live": is_live,
            "max_source_date_used": as_of,
            "lag1_headline_pct": prev_head,
            "focus_median_30d": focus_med,
            "focus_median_4d": focus_med + 0.01,
            "focus_std_30d": 0.08,
            "focus_rev_7d": 0.01,
            "anp_weeks_observed": 2 if is_live else 4,
            "anp_gas_w1_pct": gas_mtd * 0.8,
            "anp_gas_w2_pct": gas_mtd,
            "anp_gas_w3_pct": gas_mtd,
            "anp_gas_w4_pct": gas_mtd,
            "anp_gas_mtd_pct": gas_mtd,
            "anp_ethanol_mtd_pct": gas_mtd * 0.7,
            "anp_diesel_mtd_pct": gas_mtd * 0.5,
            "anp_glp_mtd_pct": 0.3,
            "ptax_mtd_pct": ptax_mtd,
            "ptax_lag1_mom_pct": ptax_mtd * 0.5,
            "selic_level": 11.75,
            "ibc_br_lag2_mom_pct": 0.2,
            "ipca15_curr_headline_pct": None if is_live else ipca15_head,
            "month_sin": math.sin(angle),
            "month_cos": math.cos(angle),
            "is_feb_education": 1.0 if month_num == 2 else 0.0,
            "is_year_end_dec": 1.0 if month_num == 12 else 0.0,
        }

        rows.append(
            {
                **shared,
                "item_code": "7169",
                "hierarchy_level": 0,
                "prior_weight_pct": 100.0,
                "lag1_value": prev_head,
                "lag2_value": 0.38,
                "lag3_mean_value": 0.39,
                "lag12_value": 0.42,
                "ipca15_curr_value": None if is_live else ipca15_head,
                "ipca15_lag1_value": prev_head * 0.9,
                "target_value": None if is_live else headline,
            }
        )
        for c in IPCA_GROUP_CODES:
            rows.append(
                {
                    **shared,
                    "item_code": c,
                    "hierarchy_level": 1,
                    "prior_weight_pct": group_w,
                    "lag1_value": group_contribs[c] * 0.9,
                    "lag2_value": 0.04,
                    "lag3_mean_value": 0.04,
                    "lag12_value": 0.045,
                    "ipca15_curr_value": (
                        None if is_live else group_contribs[c] * 0.9 + float(rng.normal(0.0, 0.015))
                    ),
                    "ipca15_lag1_value": group_contribs[c] * 0.85,
                    "target_value": None if is_live else group_contribs[c],
                }
            )
        prev_head = headline

    lake.write_table("feat_nowcast_vintage", pl.DataFrame(rows, schema=FEAT_NOWCAST_SCHEMA))


def test_run_nowcast_pipeline_and_analytics_end_to_end(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_synthetic_features(settings, n_realized=36)

    outcome = run_nowcast_pipeline(
        settings=settings,
        min_train_months=20,
        conformal_window=12,
        min_calibration_samples=6,
    )
    assert outcome.eval_months == 16
    assert outcome.live_target_month is not None
    assert outcome.live_mintrace_forecast_pct is not None
    assert len(outcome.leaderboard) == 6

    marts_lake = DeltaLakeManager(settings.marts_dir)
    runs = marts_lake.read_table("mart_nowcast_runs").filter(
        pl.col("model_name") == "hierarchical_mintrace"
    )
    groups = (
        marts_lake.read_table("mart_nowcast_group_forecasts")
        .group_by("target_ref_month")
        .agg(pl.col("reconciled_contrib_pp").sum().alias("group_sum"))
    )
    joined = runs.join(groups, on="target_ref_month", how="inner")
    max_coherence_err = float(
        (joined["point_forecast_pct"] - joined["group_sum"]).abs().max() or 0.0
    )
    assert max_coherence_err < 1e-6

    db = DuckDBManager(settings.primary_duckdb_path, read_only=True)
    leaderboard = get_nowcast_leaderboard(db)
    assert len(leaderboard) == 6

    summary = get_nowcast_summary(db, model_name="hierarchical_mintrace", last_n_backtest=12)
    assert summary.is_live is True
    assert len(summary.group_forecasts) == 9
    assert len(summary.backtest_series) == 12
    assert summary.lower_95_pct is not None and summary.upper_95_pct is not None
    assert summary.lower_95_pct <= summary.lower_80_pct <= summary.point_forecast_pct  # type: ignore[operator]
    assert summary.point_forecast_pct <= summary.upper_80_pct <= summary.upper_95_pct  # type: ignore[operator]

    for row in leaderboard:
        assert row.winkler_80_pp is not None and row.winkler_80_pp > 0.0
        assert row.winkler_95_pp is not None and row.winkler_95_pp > 0.0
        if row.model_name == "focus_median":
            assert row.dm_stat_vs_focus is None and row.dm_pvalue_vs_focus is None
        else:
            assert row.dm_stat_vs_focus is not None and row.dm_pvalue_vs_focus is not None


def test_winkler_score_and_diebold_mariano_statistics() -> None:
    # Covered observation scores width (0.4), out-of-band miss adds 2/0.2 * 0.1 = 1.0 -> 1.4
    score_cov = compute_winkler_score([0.5], [0.3], [0.7], alpha=0.20)
    assert math.isclose(score_cov, 0.4, rel_tol=1e-9)
    score_miss = compute_winkler_score([0.8], [0.3], [0.7], alpha=0.20)
    assert math.isclose(score_miss, 1.4, rel_tol=1e-9)

    # Identical errors yield (None, None) because differential variance is zero
    assert compute_diebold_mariano([0.1] * 12, [0.1] * 12, h=1) == (None, None)

    # Consistently lower errors yield negative DM stat and small p-value
    rng = np.random.default_rng(11)
    good_errs = rng.normal(0.0, 0.05, size=36)
    bad_errs = rng.normal(0.0, 0.20, size=36)
    dm_stat, p_val = compute_diebold_mariano(good_errs, bad_errs, h=1)
    assert dm_stat is not None and dm_stat < -2.0
    assert p_val is not None and p_val < 0.05


def test_run_regional_nowcast_pipeline_end_to_end(tmp_path: Path) -> None:
    from termometro_inflacao.modeling.regional_nowcast import run_regional_nowcast_pipeline
    from termometro_inflacao.processing.marts import persist_mart_tables

    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    settings.ensure_directories()

    rng = np.random.default_rng(101)
    months = [shift_ref_month("2021-01", i) for i in range(48)]
    live_m = next_ref_month(months[-1])
    regions = [
        ("1", "Brasil", "N1", "brazil_headline", "BR", True),
        ("3501", "São Paulo", "N7", "metropolitan_region", "SP", False),
        ("3201", "Grande Vitória", "N7", "metropolitan_region", "ES", False),
    ]

    dim_region = pl.DataFrame(
        {
            "region_code": [r[0] for r in regions],
            "region_name": [r[1] for r in regions],
            "region_level": [r[2] for r in regions],
            "ibge_area_type": [r[3] for r in regions],
            "uf_code": [r[4] for r in regions],
            "is_headline_brazil": [r[5] for r in regions],
        }
    )

    ipca_rows = []
    ipca15_rows = []
    nat_run_rows = []
    for idx, m in enumerate(months + [live_m]):
        is_live = m == live_m
        br_val = 0.40 + 0.15 * math.sin(idx / 3.0)
        as_of = f"{m}-28" if not is_live else f"{m}-16"
        nat_run_rows.append(
            {
                "run_id": "test_run",
                "target_ref_month": m,
                "as_of_date": as_of,
                "is_live": is_live,
                "model_name": "hierarchical_mintrace",
                "point_forecast_pct": br_val + float(rng.normal(0.0, 0.05)),
                "lower_80_pct": br_val - 0.15,
                "upper_80_pct": br_val + 0.15,
                "lower_95_pct": br_val - 0.25,
                "upper_95_pct": br_val + 0.25,
                "focus_median_pct": br_val,
                "focus_std_pct": 0.08,
                "realized_pct": None if is_live else br_val,
                "abs_error_pp": None if is_live else 0.05,
            }
        )
        if not is_live:
            for r_code, r_name, r_level, _, _, _ in regions:
                spread = 0.0 if r_code == "1" else (0.12 if r_code == "3501" else -0.08)
                val = br_val + spread + float(rng.normal(0.0, 0.04))
                ipca_rows.append(
                    {
                        "ref_month": m,
                        "region_code": r_code,
                        "region_name": r_name,
                        "region_level": r_level,
                        "item_code": "7169",
                        "item_name": "Índice geral",
                        "hierarchy_level": 0,
                        "parent_item_code": None,
                        "monthly_pct": val,
                        "ytd_pct": val,
                        "yoy_12m_pct": val * 12,
                        "weight_pct": 100.0,
                        "vintage_date": as_of,
                    }
                )
                if r_code in ("1", "3501"):
                    ipca15_rows.append(
                        {
                            "ref_month": m,
                            "region_code": r_code,
                            "region_name": r_name,
                            "region_level": r_level,
                            "item_code": "7169",
                            "item_name": "Índice geral",
                            "hierarchy_level": 0,
                            "parent_item_code": None,
                            "monthly_pct": val * 0.95,
                            "ytd_pct": val,
                            "yoy_12m_pct": val * 12,
                            "weight_pct": 100.0,
                            "vintage_date": as_of,
                        }
                    )

    staging_lake = DeltaLakeManager(settings.staging_dir)
    staging_lake.write_table("stg_ibge_ipca", pl.DataFrame(ipca_rows))
    staging_lake.write_table("stg_ibge_ipca15", pl.DataFrame(ipca15_rows))
    persist_mart_tables(
        settings,
        {
            "dim_region": dim_region,
            "mart_nowcast_runs": pl.DataFrame(nat_run_rows),
        },
        schema_mode="overwrite",
    )

    outcome = run_regional_nowcast_pipeline(
        settings=settings,
        min_train_months=12,
        conformal_window=18,
        min_calibration_samples=8,
    )
    assert outcome.regions_modeled == 2
    assert outcome.ipca15_regions_count == 1
    assert outcome.live_target_month == live_m

    marts_lake = DeltaLakeManager(settings.marts_dir)
    reg_runs = marts_lake.read_table("mart_nowcast_regional")
    reg_metrics = marts_lake.read_table("mart_nowcast_regional_metrics")
    assert set(reg_metrics["methodology_tier"].to_list()) == {
        "national_mintrace",
        "ipca15_umidas_spread",
        "national_anchor_anp_spread",
    }
    live_sp = reg_runs.filter((pl.col("region_code") == "3501") & pl.col("is_live"))
    assert live_sp.height == 1
    assert float(live_sp["lower_95_pct"][0]) <= float(live_sp["lower_80_pct"][0]) <= float(
        live_sp["point_forecast_pct"][0]
    )
    assert float(live_sp["point_forecast_pct"][0]) <= float(live_sp["upper_80_pct"][0]) <= float(
        live_sp["upper_95_pct"][0]
    )
