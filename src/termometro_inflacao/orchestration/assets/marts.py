"""Dagster Software-Defined Assets and Asset Checks for analytical marts."""

from __future__ import annotations

import polars as pl
from dagster import AssetCheckResult, MaterializeResult, asset, asset_check

from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager
from termometro_inflacao.processing.lakehouse import DeltaLakeManager
from termometro_inflacao.processing.marts import (
    MART_TABLE_NAMES,
    build_dim_item,
    build_dim_region,
    build_fact_anp_weekly,
    build_fact_ibge_monthly,
    build_fact_macro_daily,
    build_mart_diffusion_index,
    build_mart_income_gap,
    build_mart_shock_decomposition,
    build_mart_structural_shocks,
    persist_mart_tables,
)


@asset(
    group_name="marts",
    deps=["stg_ibge_ipca", "stg_ibge_inpc", "stg_bcb_sgs", "stg_anp_fuels"],
    description="Build core dimension and fact tables in Delta Lake and DuckDB.",
)
def marts_core_dimensions_facts() -> MaterializeResult:
    settings = Settings()
    staging_lake = DeltaLakeManager(settings.staging_dir)

    stg_ipca = staging_lake.read_table("stg_ibge_ipca")
    stg_inpc = staging_lake.read_table("stg_ibge_inpc")
    stg_bcb_sgs = staging_lake.read_table("stg_bcb_sgs")
    stg_anp = staging_lake.read_table("stg_anp_fuels")

    core_tables = {
        "dim_region": build_dim_region(stg_ipca),
        "dim_item": build_dim_item(stg_ipca),
        "fact_ipca_monthly": build_fact_ibge_monthly(stg_ipca),
        "fact_inpc_monthly": build_fact_ibge_monthly(stg_inpc),
        "fact_macro_daily": build_fact_macro_daily(stg_bcb_sgs),
        "fact_anp_weekly": build_fact_anp_weekly(stg_anp),
    }
    outcomes = persist_mart_tables(settings, core_tables)
    return MaterializeResult(
        metadata={item.table_name: item.row_count for item in outcomes}
    )


@asset(
    group_name="marts",
    deps=[marts_core_dimensions_facts],
    description="Exact accounting p.p. shock decomposition mart.",
)
def mart_shock_decomposition() -> MaterializeResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    df = build_mart_shock_decomposition(
        marts_lake.read_table("fact_ipca_monthly"),
        marts_lake.read_table("dim_item"),
    )
    outcome = persist_mart_tables(settings, {"mart_shock_decomposition": df})[0]
    return MaterializeResult(
        metadata={"row_count": outcome.row_count, "delta_version": outcome.delta_version}
    )


@asset(
    group_name="marts",
    deps=[marts_core_dimensions_facts],
    description="IPCA level-4 subitem diffusion index mart.",
)
def mart_diffusion_index() -> MaterializeResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    df = build_mart_diffusion_index(
        marts_lake.read_table("fact_ipca_monthly"),
        marts_lake.read_table("dim_item"),
    )
    outcome = persist_mart_tables(settings, {"mart_diffusion_index": df})[0]
    return MaterializeResult(
        metadata={"row_count": outcome.row_count, "delta_version": outcome.delta_version}
    )


@asset(
    group_name="marts",
    deps=[marts_core_dimensions_facts],
    description="POF-reweighted income stratum inflation gap mart.",
)
def mart_income_gap() -> MaterializeResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    df = build_mart_income_gap(
        marts_lake.read_table("fact_ipca_monthly"),
        marts_lake.read_table("fact_inpc_monthly"),
    )
    outcome = persist_mart_tables(settings, {"mart_income_gap": df})[0]
    return MaterializeResult(
        metadata={"row_count": outcome.row_count, "delta_version": outcome.delta_version}
    )


@asset(
    group_name="marts",
    deps=[marts_core_dimensions_facts],
    description="OLS+HAC structural macro shock attribution mart.",
)
def mart_structural_shocks() -> MaterializeResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    df = build_mart_structural_shocks(
        marts_lake.read_table("fact_ipca_monthly"),
        marts_lake.read_table("fact_macro_daily"),
        marts_lake.read_table("fact_anp_weekly"),
    )
    outcome = persist_mart_tables(settings, {"mart_structural_shocks": df})[0]
    return MaterializeResult(
        metadata={"row_count": outcome.row_count, "delta_version": outcome.delta_version}
    )


@asset_check(
    asset=mart_shock_decomposition,
    description="Verify level-1 accounting identity residuals stay within <= 0.05 p.p.",
)
def check_mart_shock_decomposition_identity() -> AssetCheckResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    if not marts_lake.table_exists("mart_shock_decomposition"):
        return AssetCheckResult(
            passed=False,
            metadata={"error": "Missing mart_shock_decomposition"},
        )

    df = marts_lake.read_table("mart_shock_decomposition").filter(pl.col("hierarchy_level") == 1)
    if df.height == 0:
        return AssetCheckResult(passed=False, metadata={"error": "No level-1 rows found."})

    max_abs_res = float(df["residual_pp"].abs().max() or 0.0)
    passed = max_abs_res <= 0.05
    return AssetCheckResult(
        passed=passed,
        metadata={"level1_rows": df.height, "max_abs_residual_pp": round(max_abs_res, 6)},
    )


@asset_check(
    asset=mart_diffusion_index,
    description="Verify diffusion percentage lies in [0, 100] with positive subitem counts.",
)
def check_mart_diffusion_bounds() -> AssetCheckResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    if not marts_lake.table_exists("mart_diffusion_index"):
        return AssetCheckResult(passed=False, metadata={"error": "Missing mart_diffusion_index"})

    df = marts_lake.read_table("mart_diffusion_index")
    bad_rows = df.filter(
        (pl.col("diffusion_pct") < 0.0)
        | (pl.col("diffusion_pct") > 100.0)
        | (pl.col("total_subitems") <= 0)
    ).height
    return AssetCheckResult(
        passed=df.height > 0 and bad_rows == 0,
        metadata={"rows": df.height, "out_of_bounds_rows": bad_rows},
    )


@asset_check(
    asset=mart_structural_shocks,
    description="Verify structural OLS decomposition reconciles exactly with headline_pct.",
)
def check_mart_structural_reconciliation() -> AssetCheckResult:
    settings = Settings()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    if not marts_lake.table_exists("mart_structural_shocks"):
        return AssetCheckResult(passed=False, metadata={"error": "Missing mart_structural_shocks"})

    df = marts_lake.read_table("mart_structural_shocks").with_columns(
        (pl.col("fitted_pct") + pl.col("idiosyncratic_pp") - pl.col("headline_pct"))
        .abs()
        .alias("reconcile_err")
    )
    max_err = float(df["reconcile_err"].max() or 0.0)
    return AssetCheckResult(
        passed=df.height > 0 and max_err < 1e-6,
        metadata={"rows": df.height, "max_reconcile_error": max_err},
    )


@asset_check(
    asset=marts_core_dimensions_facts,
    description="Verify all 10 analytical mart tables exist and are non-empty in DuckDB.",
)
def check_marts_duckdb_tables() -> AssetCheckResult:
    settings = Settings()
    if not settings.primary_duckdb_path.exists():
        return AssetCheckResult(passed=False, metadata={"error": "Primary DuckDB does not exist."})

    db = DuckDBManager(settings.primary_duckdb_path, read_only=True)
    existing = set(db.list_tables())
    missing = [name for name in MART_TABLE_NAMES if name not in existing]
    empty_tables: list[str] = []
    if not missing:
        for name in MART_TABLE_NAMES:
            count_rows = db.fetch_all(f"SELECT COUNT(*) FROM {name}")  # noqa: S608
            if not count_rows or int(count_rows[0][0]) <= 0:
                empty_tables.append(name)

    return AssetCheckResult(
        passed=not missing and not empty_tables,
        metadata={
            "expected_tables": len(MART_TABLE_NAMES),
            "missing_tables": ", ".join(missing),
            "empty_tables": ", ".join(empty_tables),
        },
    )


MARTS_ASSETS = [
    marts_core_dimensions_facts,
    mart_shock_decomposition,
    mart_diffusion_index,
    mart_income_gap,
    mart_structural_shocks,
]

MARTS_ASSET_CHECKS = [
    check_mart_shock_decomposition_identity,
    check_mart_diffusion_bounds,
    check_mart_structural_reconciliation,
    check_marts_duckdb_tables,
]
