"""Dagster Software-Defined Assets and Pandera Asset Checks for staging ingestion."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

import polars as pl
from dagster import AssetCheckResult, MaterializeResult, asset, asset_check
from pydantic import BaseModel

from termometro_inflacao.config import Settings
from termometro_inflacao.ingestion import (
    INPC_TABLE_ID,
    IPCA15_TABLE_ID,
    IPCA_TABLE_ID,
    ANPFuelConnector,
    BCBFocusConnector,
    BCBSGSConnector,
    IBGESidraConnector,
    RawStore,
)
from termometro_inflacao.processing import (
    ContractValidationResult,
    DeltaLakeManager,
    validate_anp_fuels_staging,
    validate_bcb_focus_staging,
    validate_bcb_sgs_staging,
    validate_ibge_staging,
)

IngestSource = Literal["ipca", "ipca15", "inpc", "bcb-sgs", "bcb-focus", "anp"]


class StagingIngestOutcome(BaseModel):
    """Summary returned after ingesting, validating, and writing a Delta staging table."""

    source: str
    table_name: str
    row_count: int
    delta_version: int
    validation_passed: bool
    min_period: str | None
    max_period: str | None
    errors: list[str]


def _sanitize_metadata(raw_meta: dict[str, Any]) -> dict[str, int | float | str | bool]:
    clean: dict[str, int | float | str | bool] = {}
    for key, val in raw_meta.items():
        if isinstance(val, (bool, int, float, str)):
            clean[key] = val
        elif val is not None:
            clean[key] = str(val)
    return clean


def _period_bounds(df: pl.DataFrame, period_col: str) -> tuple[str | None, str | None]:
    if df.height == 0 or period_col not in df.columns:
        return None, None
    return str(df[period_col].min()), str(df[period_col].max())


def materialize_staging_source(
    source: IngestSource,
    settings: Settings,
    start_year: int = 2020,
    force_refresh: bool = False,
) -> StagingIngestOutcome:
    """Fetch official source data, validate its Pandera contract, and write Delta staging."""
    settings.ensure_directories()
    raw_store = RawStore(settings.raw_dir)
    lake = DeltaLakeManager(settings.staging_dir)

    if source == "ipca":
        table_name = "stg_ibge_ipca"
        df = IBGESidraConnector(settings, raw_store).ingest_table(
            IPCA_TABLE_ID, start_year=start_year, groups_only=False, force_refresh=force_refresh
        )
        validation = validate_ibge_staging(df, table_name=table_name)
        period_col = "ref_month"
    elif source == "ipca15":
        table_name = "stg_ibge_ipca15"
        df = IBGESidraConnector(settings, raw_store).ingest_table(
            IPCA15_TABLE_ID, start_year=start_year, groups_only=True, force_refresh=force_refresh
        )
        validation = validate_ibge_staging(df, table_name=table_name)
        period_col = "ref_month"
    elif source == "inpc":
        table_name = "stg_ibge_inpc"
        df = IBGESidraConnector(settings, raw_store).ingest_table(
            INPC_TABLE_ID, start_year=start_year, groups_only=True, force_refresh=force_refresh
        )
        validation = validate_ibge_staging(df, table_name=table_name)
        period_col = "ref_month"
    elif source == "bcb-sgs":
        table_name = "stg_bcb_sgs"
        df = BCBSGSConnector(settings, raw_store).ingest_all(
            start_year=start_year, force_refresh=force_refresh
        )
        validation = validate_bcb_sgs_staging(df)
        period_col = "ref_date"
    elif source == "bcb-focus":
        table_name = "stg_bcb_focus"
        df = BCBFocusConnector(settings, raw_store).ingest_ipca_monthly(
            start_year=start_year, force_refresh=force_refresh
        )
        validation = validate_bcb_focus_staging(df)
        period_col = "report_date"
    elif source == "anp":
        table_name = "stg_anp_fuels"
        df = ANPFuelConnector(settings, raw_store).ingest_weekly(
            start_year=start_year, force_refresh=force_refresh
        )
        validation = validate_anp_fuels_staging(df)
        period_col = "week_end"
    else:
        raise ValueError(f"Unknown ingestion source '{source}'.")

    if not validation.passed:
        raise ValueError(
            f"Staging contract check failed for '{table_name}': {'; '.join(validation.errors)}"
        )

    delta_version = lake.write_table(table_name, df, mode="overwrite")
    min_period, max_period = _period_bounds(df, period_col)
    return StagingIngestOutcome(
        source=source,
        table_name=table_name,
        row_count=df.height,
        delta_version=delta_version,
        validation_passed=validation.passed,
        min_period=min_period,
        max_period=max_period,
        errors=validation.errors,
    )


def _to_materialize_result(outcome: StagingIngestOutcome) -> MaterializeResult:
    return MaterializeResult(
        metadata=_sanitize_metadata(
            {
                "table_name": outcome.table_name,
                "row_count": outcome.row_count,
                "delta_version": outcome.delta_version,
                "validation_passed": outcome.validation_passed,
                "min_period": outcome.min_period,
                "max_period": outcome.max_period,
            }
        )
    )


def _run_delta_contract_check(
    table_name: str,
    validator: Callable[[pl.DataFrame], ContractValidationResult],
) -> AssetCheckResult:
    settings = Settings()
    lake = DeltaLakeManager(settings.staging_dir)
    if not lake.table_exists(table_name):
        return AssetCheckResult(
            passed=False,
            metadata={"error": f"Delta table '{table_name}' does not exist in staging."},
        )
    df = lake.read_table(table_name)
    result = validator(df)
    meta = _sanitize_metadata(
        {
            "row_count": result.row_count,
            **result.details,
            "errors": " | ".join(result.errors) if result.errors else "",
        }
    )
    return AssetCheckResult(passed=result.passed, metadata=meta)


@asset(group_name="staging", description="IBGE SIDRA 7060 IPCA monthly Delta staging table.")
def stg_ibge_ipca() -> MaterializeResult:
    return _to_materialize_result(materialize_staging_source("ipca", Settings()))


@asset(
    group_name="staging",
    description="IBGE SIDRA 7062 IPCA-15 mid-month Delta staging table.",
)
def stg_ibge_ipca15() -> MaterializeResult:
    return _to_materialize_result(materialize_staging_source("ipca15", Settings()))


@asset(group_name="staging", description="IBGE SIDRA 7063 INPC monthly Delta staging table.")
def stg_ibge_inpc() -> MaterializeResult:
    return _to_materialize_result(materialize_staging_source("inpc", Settings()))


@asset(group_name="staging", description="BCB SGS macro series Delta staging table.")
def stg_bcb_sgs() -> MaterializeResult:
    return _to_materialize_result(materialize_staging_source("bcb-sgs", Settings()))


@asset(group_name="staging", description="BCB Olinda Focus IPCA expectations Delta staging table.")
def stg_bcb_focus() -> MaterializeResult:
    return _to_materialize_result(materialize_staging_source("bcb-focus", Settings()))


@asset(group_name="staging", description="ANP weekly fuel prices Delta staging table.")
def stg_anp_fuels() -> MaterializeResult:
    return _to_materialize_result(materialize_staging_source("anp", Settings()))


@asset_check(asset=stg_ibge_ipca, description="Validate Pandera contract and 100% weight sum.")
def check_stg_ibge_ipca_contract() -> AssetCheckResult:
    return _run_delta_contract_check(
        "stg_ibge_ipca",
        lambda df: validate_ibge_staging(df, table_name="stg_ibge_ipca"),
    )


@asset_check(asset=stg_ibge_ipca15, description="Validate IPCA-15 Pandera contract and weight sum.")
def check_stg_ibge_ipca15_contract() -> AssetCheckResult:
    return _run_delta_contract_check(
        "stg_ibge_ipca15",
        lambda df: validate_ibge_staging(df, table_name="stg_ibge_ipca15"),
    )


@asset_check(asset=stg_ibge_inpc, description="Validate Pandera contract and 100% weight sum.")
def check_stg_ibge_inpc_contract() -> AssetCheckResult:
    return _run_delta_contract_check(
        "stg_ibge_inpc",
        lambda df: validate_ibge_staging(df, table_name="stg_ibge_inpc"),
    )


@asset_check(asset=stg_bcb_sgs, description="Validate BCB SGS schema and vintage hygiene.")
def check_stg_bcb_sgs_contract() -> AssetCheckResult:
    return _run_delta_contract_check("stg_bcb_sgs", validate_bcb_sgs_staging)


@asset_check(asset=stg_bcb_focus, description="Validate BCB Focus schema and vintage hygiene.")
def check_stg_bcb_focus_contract() -> AssetCheckResult:
    return _run_delta_contract_check("stg_bcb_focus", validate_bcb_focus_staging)


@asset_check(asset=stg_anp_fuels, description="Validate ANP weekly fuels schema and dates.")
def check_stg_anp_fuels_contract() -> AssetCheckResult:
    return _run_delta_contract_check("stg_anp_fuels", validate_anp_fuels_staging)


INGESTION_ASSETS = [
    stg_ibge_ipca,
    stg_ibge_ipca15,
    stg_ibge_inpc,
    stg_bcb_sgs,
    stg_bcb_focus,
    stg_anp_fuels,
]

INGESTION_ASSET_CHECKS = [
    check_stg_ibge_ipca_contract,
    check_stg_ibge_ipca15_contract,
    check_stg_ibge_inpc_contract,
    check_stg_bcb_sgs_contract,
    check_stg_bcb_focus_contract,
    check_stg_anp_fuels_contract,
]
