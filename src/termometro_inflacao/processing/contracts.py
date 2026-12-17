"""Pandera Polars data contracts and domain invariant checks for staging Delta tables."""

from __future__ import annotations

from typing import Any

import pandera.errors as pa_errors
import pandera.polars as pa
import polars as pl
from pydantic import BaseModel

_ISO_MONTH_RE = r"^\d{4}-(0[1-9]|1[0-2])$"
_ISO_DATE_RE = r"^\d{4}-\d{2}-\d{2}$"


class ContractValidationResult(BaseModel):
    """Structured outcome of a Pandera schema + domain invariant check."""

    table_name: str
    passed: bool
    row_count: int
    details: dict[str, Any]
    errors: list[str]


STG_IBGE_SCHEMA = pa.DataFrameSchema(
    columns={
        "ref_month": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_MONTH_RE)),
        "region_code": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "region_name": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "region_level": pa.Column(pl.Utf8, checks=pa.Check.isin(["N1", "N6", "N7"])),
        "item_code": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "item_name": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "hierarchy_level": pa.Column(pl.Int32, checks=pa.Check.in_range(0, 4)),
        "parent_item_code": pa.Column(pl.Utf8, nullable=True),
        "monthly_pct": pa.Column(pl.Float64, nullable=True),
        "ytd_pct": pa.Column(pl.Float64, nullable=True),
        "yoy_12m_pct": pa.Column(pl.Float64, nullable=True),
        "weight_pct": pa.Column(
            pl.Float64,
            nullable=True,
            checks=pa.Check.in_range(0.0, 100.0001),
        ),
        "vintage_date": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
    },
    strict=True,
)

STG_BCB_SGS_SCHEMA = pa.DataFrameSchema(
    columns={
        "series_id": pa.Column(pl.Int64, checks=pa.Check.gt(0)),
        "series_name": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "ref_date": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
        "value": pa.Column(pl.Float64),
        "frequency": pa.Column(pl.Utf8, checks=pa.Check.isin(["D", "M"])),
        "vintage_date": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
    },
    strict=True,
)

STG_BCB_FOCUS_SCHEMA = pa.DataFrameSchema(
    columns={
        "indicator": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "ref_month": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_MONTH_RE)),
        "report_date": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
        "calc_base": pa.Column(pl.Int32, checks=pa.Check.isin([0, 1])),
        "median": pa.Column(pl.Float64, nullable=True),
        "mean": pa.Column(pl.Float64, nullable=True),
        "std_dev": pa.Column(pl.Float64, nullable=True, checks=pa.Check.ge(0.0)),
        "min_val": pa.Column(pl.Float64, nullable=True),
        "max_val": pa.Column(pl.Float64, nullable=True),
        "respondents": pa.Column(pl.Int64, nullable=True, checks=pa.Check.ge(0)),
        "vintage_date": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
    },
    strict=True,
)

STG_ANP_FUELS_SCHEMA = pa.DataFrameSchema(
    columns={
        "week_start": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
        "week_end": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
        "scope_level": pa.Column(pl.Utf8, checks=pa.Check.isin(["BR", "UF"])),
        "region_code": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "state_uf": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=2, max_value=2)),
        "product": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "unit": pa.Column(pl.Utf8, checks=pa.Check.str_length(min_value=1)),
        "avg_price_brl": pa.Column(pl.Float64, checks=pa.Check.gt(0.0)),
        "std_price_brl": pa.Column(pl.Float64, nullable=True, checks=pa.Check.ge(0.0)),
        "min_price_brl": pa.Column(pl.Float64, nullable=True, checks=pa.Check.gt(0.0)),
        "max_price_brl": pa.Column(pl.Float64, nullable=True, checks=pa.Check.gt(0.0)),
        "sample_count": pa.Column(pl.Int64, nullable=True, checks=pa.Check.ge(0)),
        "vintage_date": pa.Column(pl.Utf8, checks=pa.Check.str_matches(_ISO_DATE_RE)),
    },
    strict=True,
)


def _validate_schema(
    df: pl.DataFrame,
    schema: pa.DataFrameSchema,
    errors: list[str],
) -> None:
    if df.height == 0:
        errors.append("Dataset must contain at least 1 row.")
        return
    try:
        schema.validate(df, lazy=True)
    except (pa_errors.SchemaError, pa_errors.SchemaErrors) as exc:
        errors.append(f"Pandera schema validation failed: {exc}")


def _check_unique_keys(
    df: pl.DataFrame,
    key_cols: list[str],
    errors: list[str],
) -> int:
    if df.height == 0:
        return 0
    dup_count = df.height - df.unique(subset=key_cols).height
    if dup_count > 0:
        errors.append(f"Found {dup_count} duplicate rows for key {key_cols}.")
    return dup_count


def validate_ibge_staging(
    df: pl.DataFrame,
    table_name: str,
    weight_tolerance_pp: float = 0.5,
) -> ContractValidationResult:
    """Validate IBGE IPCA/INPC staging DataFrame against Pandera schema and weight sum rule."""
    errors: list[str] = []
    _validate_schema(df, STG_IBGE_SCHEMA, errors)
    dup_count = _check_unique_keys(df, ["ref_month", "region_code", "item_code"], errors)

    bad_weight_groups = 0
    max_weight_deviation = 0.0
    if df.height > 0:
        group_weights = (
            df.filter((pl.col("hierarchy_level") == 1) & pl.col("weight_pct").is_not_null())
            .group_by(["ref_month", "region_code"])
            .agg(
                pl.col("weight_pct").sum().alias("weight_sum"),
                pl.len().alias("group_count"),
            )
        )
        if group_weights.height > 0:
            group_weights = group_weights.with_columns(
                (pl.col("weight_sum") - 100.0).abs().alias("abs_dev")
            )
            max_weight_deviation = float(group_weights["abs_dev"].max() or 0.0)
            invalid_weights = group_weights.filter(
                (pl.col("abs_dev") > weight_tolerance_pp) | (pl.col("group_count") < 9)
            )
            bad_weight_groups = invalid_weights.height
            if bad_weight_groups > 0:
                sample = invalid_weights.head(3).to_dicts()
                errors.append(
                    f"Found {bad_weight_groups} (ref_month, region_code) slices where "
                    f"level-1 group weights fail 100% +/- {weight_tolerance_pp} p.p. or <9 groups: "
                    f"{sample}"
                )

    return ContractValidationResult(
        table_name=table_name,
        passed=len(errors) == 0,
        row_count=df.height,
        details={
            "duplicate_keys": dup_count,
            "bad_weight_groups": bad_weight_groups,
            "max_weight_deviation_pp": round(max_weight_deviation, 4),
            "min_ref_month": str(df["ref_month"].min()) if df.height > 0 else None,
            "max_ref_month": str(df["ref_month"].max()) if df.height > 0 else None,
        },
        errors=errors,
    )


def validate_bcb_sgs_staging(df: pl.DataFrame) -> ContractValidationResult:
    """Validate BCB SGS staging DataFrame against Pandera schema and vintage hygiene."""
    errors: list[str] = []
    _validate_schema(df, STG_BCB_SGS_SCHEMA, errors)
    dup_count = _check_unique_keys(df, ["series_id", "ref_date"], errors)

    future_rows = 0
    if df.height > 0:
        future_rows = df.filter(pl.col("ref_date") > pl.col("vintage_date")).height
        if future_rows > 0:
            errors.append(f"Found {future_rows} BCB SGS rows with ref_date > vintage_date.")

    return ContractValidationResult(
        table_name="stg_bcb_sgs",
        passed=len(errors) == 0,
        row_count=df.height,
        details={
            "duplicate_keys": dup_count,
            "future_rows": future_rows,
            "distinct_series": df["series_id"].n_unique() if df.height > 0 else 0,
            "min_ref_date": str(df["ref_date"].min()) if df.height > 0 else None,
            "max_ref_date": str(df["ref_date"].max()) if df.height > 0 else None,
        },
        errors=errors,
    )


def validate_bcb_focus_staging(df: pl.DataFrame) -> ContractValidationResult:
    """Validate BCB Olinda Focus staging DataFrame against Pandera schema and vintage hygiene."""
    errors: list[str] = []
    _validate_schema(df, STG_BCB_FOCUS_SCHEMA, errors)
    dup_count = _check_unique_keys(
        df, ["indicator", "ref_month", "report_date", "calc_base"], errors
    )

    future_rows = 0
    if df.height > 0:
        future_rows = df.filter(pl.col("report_date") > pl.col("vintage_date")).height
        if future_rows > 0:
            errors.append(
                f"Found {future_rows} BCB Focus rows with report_date > vintage_date."
            )

    return ContractValidationResult(
        table_name="stg_bcb_focus",
        passed=len(errors) == 0,
        row_count=df.height,
        details={
            "duplicate_keys": dup_count,
            "future_rows": future_rows,
            "min_report_date": str(df["report_date"].min()) if df.height > 0 else None,
            "max_report_date": str(df["report_date"].max()) if df.height > 0 else None,
        },
        errors=errors,
    )


def validate_anp_fuels_staging(df: pl.DataFrame) -> ContractValidationResult:
    """Validate ANP weekly fuels staging DataFrame against Pandera schema and date ordering."""
    errors: list[str] = []
    _validate_schema(df, STG_ANP_FUELS_SCHEMA, errors)
    dup_count = _check_unique_keys(
        df, ["week_start", "week_end", "scope_level", "state_uf", "product"], errors
    )

    bad_week_order = 0
    if df.height > 0:
        bad_week_order = df.filter(pl.col("week_start") > pl.col("week_end")).height
        if bad_week_order > 0:
            errors.append(f"Found {bad_week_order} ANP rows with week_start > week_end.")

    return ContractValidationResult(
        table_name="stg_anp_fuels",
        passed=len(errors) == 0,
        row_count=df.height,
        details={
            "duplicate_keys": dup_count,
            "bad_week_order": bad_week_order,
            "distinct_products": df["product"].n_unique() if df.height > 0 else 0,
            "min_week_end": str(df["week_end"].min()) if df.height > 0 else None,
            "max_week_end": str(df["week_end"].max()) if df.height > 0 else None,
        },
        errors=errors,
    )
