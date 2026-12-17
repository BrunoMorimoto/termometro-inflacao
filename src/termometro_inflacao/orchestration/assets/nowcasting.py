"""Dagster Software-Defined Assets and Asset Checks for nowcasting features and models."""

from __future__ import annotations

import polars as pl
from dagster import AssetCheckResult, MaterializeResult, asset, asset_check

from termometro_inflacao.config import Settings
from termometro_inflacao.features import materialize_feat_nowcast_vintage
from termometro_inflacao.modeling import run_nowcast_pipeline
from termometro_inflacao.processing.lakehouse import DeltaLakeManager


@asset(
    group_name="features",
    deps=["marts_core_dimensions_facts", "stg_bcb_focus", "stg_ibge_ipca15"],
    description="Build strictly vintage-hygienic Delta feature table `feat_nowcast_vintage`.",
)
def feat_nowcast_vintage() -> MaterializeResult:
    df, version = materialize_feat_nowcast_vintage(Settings())
    return MaterializeResult(
        metadata={
            "row_count": df.height,
            "delta_version": version,
            "min_month": str(df["target_ref_month"].min()),
            "max_month": str(df["target_ref_month"].max()),
        }
    )


@asset(
    group_name="modeling",
    deps=[feat_nowcast_vintage],
    description="Run expanding out-of-time U-MIDAS + MinTrace + Conformal nowcasting.",
)
def mart_nowcast_outputs() -> MaterializeResult:
    outcome = run_nowcast_pipeline(Settings())
    return MaterializeResult(
        metadata={
            "run_id": outcome.run_id,
            "eval_months": outcome.eval_months,
            "live_target_month": outcome.live_target_month or "",
            "live_mintrace_forecast_pct": outcome.live_mintrace_forecast_pct or 0.0,
        }
    )


@asset_check(
    asset=feat_nowcast_vintage,
    description="Verify zero future leakage (max_source_date_used <= as_of_date).",
)
def check_feat_nowcast_vintage_no_leakage() -> AssetCheckResult:
    settings = Settings()
    lake = DeltaLakeManager(settings.features_dir)
    if not lake.table_exists("feat_nowcast_vintage"):
        return AssetCheckResult(passed=False, metadata={"error": "Missing feat_nowcast_vintage"})

    df = lake.read_table("feat_nowcast_vintage")
    leaked = df.filter(pl.col("max_source_date_used") > pl.col("as_of_date")).height
    return AssetCheckResult(
        passed=df.height > 0 and leaked == 0,
        metadata={"rows": df.height, "leaked_rows": leaked},
    )


@asset_check(
    asset=mart_nowcast_outputs,
    description="Verify MinTrace group contributions sum exactly to headline forecast.",
)
def check_nowcast_hierarchical_coherence() -> AssetCheckResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    if not (
        marts_lake.table_exists("mart_nowcast_runs")
        and marts_lake.table_exists("mart_nowcast_group_forecasts")
    ):
        return AssetCheckResult(passed=False, metadata={"error": "Missing nowcast mart tables"})

    runs = marts_lake.read_table("mart_nowcast_runs").filter(
        pl.col("model_name") == "hierarchical_mintrace"
    )
    groups = (
        marts_lake.read_table("mart_nowcast_group_forecasts")
        .group_by("target_ref_month")
        .agg(pl.col("reconciled_contrib_pp").sum().alias("group_sum"))
    )
    joined = runs.join(groups, on="target_ref_month", how="inner").with_columns(
        (pl.col("point_forecast_pct") - pl.col("group_sum")).abs().alias("coherence_err")
    )
    max_err = float(joined["coherence_err"].max() or 0.0)
    return AssetCheckResult(
        passed=joined.height > 0 and max_err < 1e-6,
        metadata={"evaluated_months": joined.height, "max_coherence_error": max_err},
    )


@asset_check(
    asset=mart_nowcast_outputs,
    description=(
        "Verify conformal prediction bounds satisfy "
        "lower_95 <= lower_80 <= point <= upper_80 <= upper_95."
    ),
)
def check_nowcast_conformal_bounds() -> AssetCheckResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    if not marts_lake.table_exists("mart_nowcast_runs"):
        return AssetCheckResult(passed=False, metadata={"error": "Missing mart_nowcast_runs"})

    df = marts_lake.read_table("mart_nowcast_runs").filter(pl.col("lower_80_pct").is_not_null())
    bad_rows = df.filter(
        (pl.col("lower_95_pct") > pl.col("lower_80_pct"))
        | (pl.col("lower_80_pct") > pl.col("point_forecast_pct"))
        | (pl.col("point_forecast_pct") > pl.col("upper_80_pct"))
        | (pl.col("upper_80_pct") > pl.col("upper_95_pct"))
    ).height
    return AssetCheckResult(
        passed=df.height > 0 and bad_rows == 0,
        metadata={"interval_rows": df.height, "invalid_order_rows": bad_rows},
    )


NOWCASTING_ASSETS = [
    feat_nowcast_vintage,
    mart_nowcast_outputs,
]

NOWCASTING_ASSET_CHECKS = [
    check_feat_nowcast_vintage_no_leakage,
    check_nowcast_hierarchical_coherence,
    check_nowcast_conformal_bounds,
]
