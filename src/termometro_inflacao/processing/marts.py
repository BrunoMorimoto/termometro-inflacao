"""Analytical Medallion marts builder writing Delta Lake tables and DuckDB marts."""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

import numpy as np
import polars as pl
import statsmodels.api as sm
from pydantic import BaseModel

from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES, POF_STRATUM_WEIGHTS
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager
from termometro_inflacao.processing.lakehouse import DeltaLakeManager

logger = logging.getLogger(__name__)

MART_TABLE_NAMES: tuple[str, ...] = (
    "dim_region",
    "dim_item",
    "dim_regional_stratum_weights",
    "fact_ipca_monthly",
    "fact_inpc_monthly",
    "fact_macro_daily",
    "fact_anp_weekly",
    "mart_shock_decomposition",
    "mart_diffusion_index",
    "mart_income_gap",
    "mart_structural_shocks",
)

_VALID_SQL_TABLE_RE = re.compile(r"^[a-z][a-z0-9_]*$")

_ENERGY_FUEL_ANCESTORS = frozenset({"7480", "7484", "7656"})
_ADMINISTERED_OTHER_ANCESTORS = frozenset({"7627", "7695", "7662"})
_FOOD_AT_HOME_ANCESTORS = frozenset({"7171"})
_INDUSTRIAL_GOODS_ANCESTORS = frozenset({"7486", "7558", "7640", "7697", "109464"})

_ANP_FUEL_BASKET = frozenset({"GASOLINA COMUM", "OLEO DIESEL S10", "OLEO DIESEL", "GLP"})


class MartBuildOutcome(BaseModel):
    """Summary metadata for a materialized mart table in Delta Lake and DuckDB."""

    table_name: str
    row_count: int
    delta_version: int


def _extract_uf_code(region_name: str, region_level: str) -> str:
    if region_level == "N1":
        return "BR"
    if " - " in region_name:
        return region_name.rsplit(" - ", 1)[-1].strip().upper()
    return "BR"


def build_dim_region(stg_ipca: pl.DataFrame) -> pl.DataFrame:
    """Build canonical geographic dimension covering Brazil + 16 IBGE areas."""
    area_type_map = {
        "N1": "brazil_headline",
        "N7": "metropolitan_area",
        "N6": "capital_municipality",
    }
    distinct_regions = (
        stg_ipca.select(["region_code", "region_name", "region_level"])
        .unique()
        .sort(["region_level", "region_code"])
    )
    rows: list[dict[str, Any]] = []
    for rec in distinct_regions.iter_rows(named=True):
        level = str(rec["region_level"])
        name = str(rec["region_name"])
        rows.append(
            {
                "region_code": str(rec["region_code"]),
                "region_name": name,
                "region_level": level,
                "ibge_area_type": area_type_map.get(level, "other"),
                "uf_code": _extract_uf_code(name, level),
                "is_headline_brazil": level == "N1",
            }
        )
    return pl.DataFrame(rows).sort(["region_level", "region_code"])


def _classify_item(ancestors: list[str], level: int, item_code: str) -> tuple[bool, str]:
    if level == 0:
        return False, "headline"
    ancestor_set = set(ancestors)
    if ancestor_set & _ENERGY_FUEL_ANCESTORS:
        return True, "energy_and_fuels"
    if ancestor_set & _ADMINISTERED_OTHER_ANCESTORS:
        return True, "administered_other"
    if ancestor_set & _FOOD_AT_HOME_ANCESTORS or item_code == "7170":
        return False, "food_at_home"
    if ancestor_set & _INDUSTRIAL_GOODS_ANCESTORS:
        return False, "industrial_goods"
    return False, "services"


def build_dim_item(stg_ipca: pl.DataFrame) -> pl.DataFrame:
    """Build canonical POF/IPCA item hierarchy dimension with administered/category flags."""
    unique_items = (
        stg_ipca.select(["item_code", "item_name", "hierarchy_level", "parent_item_code"])
        .unique(subset=["item_code"], keep="last")
        .sort(["hierarchy_level", "item_code"])
    )
    item_map: dict[str, dict[str, Any]] = {
        str(rec["item_code"]): rec for rec in unique_items.iter_rows(named=True)
    }

    rows: list[dict[str, Any]] = []
    for code, rec in item_map.items():
        level = int(rec["hierarchy_level"])
        ancestors: list[str] = [code]
        cursor = rec["parent_item_code"]
        seen = {code}
        while cursor is not None and str(cursor) not in seen:
            cursor_str = str(cursor)
            seen.add(cursor_str)
            ancestors.append(cursor_str)
            parent_rec = item_map.get(cursor_str)
            if parent_rec is None:
                break
            cursor = parent_rec["parent_item_code"]

        group_code = code
        group_name = str(rec["item_name"])
        for anc in ancestors:
            anc_rec = item_map.get(anc)
            if anc_rec is not None and int(anc_rec["hierarchy_level"]) == 1:
                group_code = anc
                group_name = str(anc_rec["item_name"])
                break

        monitorado_flag, analytical_category = _classify_item(ancestors, level, code)
        rows.append(
            {
                "item_code": code,
                "item_name": str(rec["item_name"]),
                "hierarchy_level": level,
                "group_code": group_code,
                "group_name": group_name,
                "parent_item_code": (
                    str(rec["parent_item_code"]) if rec["parent_item_code"] is not None else None
                ),
                "monitorado_flag": monitorado_flag,
                "analytical_category": analytical_category,
            }
        )

    return pl.DataFrame(
        rows,
        schema={
            "item_code": pl.Utf8(),
            "item_name": pl.Utf8(),
            "hierarchy_level": pl.Int32(),
            "group_code": pl.Utf8(),
            "group_name": pl.Utf8(),
            "parent_item_code": pl.Utf8(),
            "monitorado_flag": pl.Boolean(),
            "analytical_category": pl.Utf8(),
        },
    ).sort(["hierarchy_level", "item_code"])


def build_fact_ibge_monthly(stg_ibge: pl.DataFrame) -> pl.DataFrame:
    """Build monthly IPCA or INPC fact table."""
    return stg_ibge.select(
        [
            "ref_month",
            "region_code",
            "item_code",
            "monthly_pct",
            "weight_pct",
            "ytd_pct",
            "yoy_12m_pct",
        ]
    ).sort(["ref_month", "region_code", "item_code"])


def build_fact_macro_daily(stg_bcb_sgs: pl.DataFrame) -> pl.DataFrame:
    """Build daily/monthly macro series fact table from BCB SGS staging."""
    return stg_bcb_sgs.select(
        ["ref_date", "series_id", "series_name", "frequency", "value"]
    ).sort(["series_id", "ref_date"])


def build_fact_anp_weekly(stg_anp: pl.DataFrame) -> pl.DataFrame:
    """Build weekly ANP fuel fact table with WoW and non-leaking MTD vs. previous month."""
    cleaned = (
        stg_anp.with_columns(
            pl.col("unit")
            .str.replace("13Kg", "13kg")
            .str.replace("m³", "m3")
            .alias("unit"),
            pl.col("week_end").str.slice(0, 7).alias("ref_month"),
        )
        .sort(["scope_level", "state_uf", "product", "week_end"])
        .with_columns(
            (
                (
                    pl.col("avg_price_brl")
                    / pl.col("avg_price_brl")
                    .shift(1)
                    .over(["scope_level", "state_uf", "product"])
                    - 1.0
                )
                * 100.0
            ).alias("wow_pct"),
            (
                pl.col("avg_price_brl")
                .cum_sum()
                .over(["scope_level", "state_uf", "product", "ref_month"])
                / pl.col("avg_price_brl")
                .cum_count()
                .over(["scope_level", "state_uf", "product", "ref_month"])
            ).alias("_mtd_avg_price"),
        )
    )

    monthly_avg = (
        cleaned.group_by(["scope_level", "state_uf", "product", "ref_month"])
        .agg(pl.col("avg_price_brl").mean().alias("_month_avg_price"))
        .sort(["scope_level", "state_uf", "product", "ref_month"])
        .with_columns(
            pl.col("_month_avg_price")
            .shift(1)
            .over(["scope_level", "state_uf", "product"])
            .alias("_prev_month_avg_price")
        )
        .select(["scope_level", "state_uf", "product", "ref_month", "_prev_month_avg_price"])
    )

    return (
        cleaned.join(
            monthly_avg,
            on=["scope_level", "state_uf", "product", "ref_month"],
            how="left",
        )
        .with_columns(
            (
                (pl.col("_mtd_avg_price") / pl.col("_prev_month_avg_price") - 1.0) * 100.0
            ).alias("mtd_vs_prev_month_pct")
        )
        .select(
            [
                "week_start",
                "week_end",
                "scope_level",
                "region_code",
                "state_uf",
                "product",
                "unit",
                "avg_price_brl",
                "wow_pct",
                "mtd_vs_prev_month_pct",
            ]
        )
        .sort(["scope_level", "state_uf", "product", "week_end"])
    )


def build_mart_shock_decomposition(
    fact_ipca: pl.DataFrame,
    dim_item: pl.DataFrame,
) -> pl.DataFrame:
    """Build exact accounting contribution decomposition with explicit reconciliation residual."""
    headline = fact_ipca.filter(pl.col("item_code") == "7169").select(
        ["ref_month", "region_code", pl.col("monthly_pct").alias("headline_pct")]
    )

    items = (
        fact_ipca.join(dim_item, on="item_code", how="inner")
        .filter(
            pl.col("hierarchy_level").is_in([1, 2, 3, 4])
            & pl.col("weight_pct").is_not_null()
            & pl.col("monthly_pct").is_not_null()
        )
        .with_columns(
            ((pl.col("weight_pct") * pl.col("monthly_pct")) / 100.0).alias("contribution_pp")
        )
        .join(headline, on=["ref_month", "region_code"], how="inner")
    )

    level_sums = items.group_by(["ref_month", "region_code", "hierarchy_level"]).agg(
        pl.col("contribution_pp").sum().alias("level_sum_pp")
    )

    return (
        items.join(level_sums, on=["ref_month", "region_code", "hierarchy_level"], how="left")
        .with_columns((pl.col("headline_pct") - pl.col("level_sum_pp")).alias("residual_pp"))
        .select(
            [
                "ref_month",
                "region_code",
                "item_code",
                "item_name",
                "hierarchy_level",
                "group_code",
                "group_name",
                "analytical_category",
                "monitorado_flag",
                "weight_pct",
                "monthly_pct",
                "contribution_pp",
                "headline_pct",
                "level_sum_pp",
                "residual_pp",
            ]
        )
        .sort(["ref_month", "region_code", "hierarchy_level", "item_code"])
    )


def build_mart_diffusion_index(
    fact_ipca: pl.DataFrame,
    dim_item: pl.DataFrame,
) -> pl.DataFrame:
    """Build IPCA subitem diffusion index (% of level-4 subitems with positive variation)."""
    subitems = fact_ipca.join(
        dim_item.select(["item_code", "hierarchy_level"]), on="item_code", how="inner"
    ).filter((pl.col("hierarchy_level") == 4) & pl.col("monthly_pct").is_not_null())

    grouped = (
        subitems.group_by(["ref_month", "region_code"])
        .agg(
            pl.len().cast(pl.Int32).alias("total_subitems"),
            (pl.col("monthly_pct") > 0.0).sum().cast(pl.Int32).alias("positive_subitems"),
            (pl.col("monthly_pct") < 0.0).sum().cast(pl.Int32).alias("negative_subitems"),
            (pl.col("monthly_pct") == 0.0).sum().cast(pl.Int32).alias("zero_subitems"),
        )
        .with_columns(
            ((pl.col("positive_subitems") / pl.col("total_subitems")) * 100.0).alias(
                "diffusion_pct"
            )
        )
        .sort(["region_code", "ref_month"])
        .with_columns(
            pl.col("diffusion_pct")
            .rolling_mean(window_size=3, min_samples=1)
            .over("region_code")
            .alias("diffusion_3m_ma_pct")
        )
        .sort(["ref_month", "region_code"])
    )
    return grouped


def _compound_12m_series(values: pl.Series) -> list[float | None]:
    arr = values.to_list()
    out: list[float | None] = []
    for idx in range(len(arr)):
        if idx < 11 or any(v is None for v in arr[idx - 11 : idx + 1]):
            out.append(None)
            continue
        factor = 1.0
        for v in arr[idx - 11 : idx + 1]:
            factor *= 1.0 + float(v) / 100.0
        out.append((factor - 1.0) * 100.0)
    return out


INPC_EXPENDITURE_SHARE_THETA = 0.42


def build_dim_regional_stratum_weights(
    fact_ipca: pl.DataFrame,
    fact_inpc: pl.DataFrame,
    theta: float = INPC_EXPENDITURE_SHARE_THETA,
) -> pl.DataFrame:
    """Build latest official city-specific IBGE/INPC (1-5 SM), IPCA, and implied >5 SM weights."""
    if not (0.0 < theta < 1.0):
        raise ValueError(f"theta must be in (0, 1); got {theta}.")

    group_codes = list(IPCA_GROUP_CODES)
    ipca_w = fact_ipca.filter(
        pl.col("item_code").is_in(group_codes) & pl.col("weight_pct").is_not_null()
    ).select(
        ["ref_month", "region_code", "item_code", pl.col("weight_pct").alias("w_ipca")]
    )
    inpc_w = fact_inpc.filter(
        pl.col("item_code").is_in(group_codes) & pl.col("weight_pct").is_not_null()
    ).select(
        ["ref_month", "region_code", "item_code", pl.col("weight_pct").alias("w_inpc")]
    )

    latest_per_region = (
        ipca_w.group_by(["region_code", "ref_month"])
        .agg(pl.len().alias("n_groups"))
        .filter(pl.col("n_groups") == len(group_codes))
        .group_by("region_code")
        .agg(pl.col("ref_month").max().alias("ref_month"))
    )

    latest_ipca = ipca_w.join(latest_per_region, on=["region_code", "ref_month"], how="inner")
    joined = latest_ipca.join(inpc_w, on=["ref_month", "region_code", "item_code"], how="left")

    fallback_rows = [
        {
            "item_code": code,
            "fb_low": float(POF_STRATUM_WEIGHTS["low_income"][code]),
            "fb_high": float(POF_STRATUM_WEIGHTS["high_income"][code]),
        }
        for code in group_codes
    ]
    joined = joined.join(pl.DataFrame(fallback_rows), on="item_code", how="left")

    region_frames: list[pl.DataFrame] = []
    for _, reg_df in joined.group_by("region_code", maintain_order=True):
        has_all_inpc = int(reg_df["w_inpc"].is_not_null().sum()) == len(group_codes)
        if has_all_inpc:
            raw_low = reg_df["w_inpc"].to_numpy().astype(float)
            raw_ipca = reg_df["w_ipca"].to_numpy().astype(float)
            low_norm = (raw_low / raw_low.sum()) * 100.0
            ipca_norm = (raw_ipca / raw_ipca.sum()) * 100.0
            raw_high = [
                max(0.5, (float(wi) - theta * float(wl)) / (1.0 - theta))
                for wi, wl in zip(ipca_norm, low_norm, strict=True)
            ]
            high_sum = sum(raw_high)
            high_norm = [(v / high_sum) * 100.0 for v in raw_high]
            source_label = "ibge_inpc_ipca_official"
        else:
            raw_low = reg_df["fb_low"].to_numpy().astype(float)
            raw_ipca = reg_df["w_ipca"].to_numpy().astype(float)
            raw_high_fb = reg_df["fb_high"].to_numpy().astype(float)
            low_norm = (raw_low / raw_low.sum()) * 100.0
            ipca_norm = (raw_ipca / raw_ipca.sum()) * 100.0
            high_norm = ((raw_high_fb / raw_high_fb.sum()) * 100.0).tolist()
            source_label = "pof_stylized_fallback"

        region_frames.append(
            reg_df.select(["ref_month", "region_code", "item_code"]).with_columns(
                pl.Series("inpc_low_weight_pct", [round(float(x), 4) for x in low_norm]),
                pl.Series("ipca_official_weight_pct", [round(float(x), 4) for x in ipca_norm]),
                pl.Series("high_income_weight_pct", [round(float(x), 4) for x in high_norm]),
                pl.lit(source_label).alias("weight_source"),
            )
        )

    if not region_frames:
        return pl.DataFrame(
            schema={
                "ref_month": pl.Utf8(),
                "region_code": pl.Utf8(),
                "item_code": pl.Utf8(),
                "inpc_low_weight_pct": pl.Float64(),
                "ipca_official_weight_pct": pl.Float64(),
                "high_income_weight_pct": pl.Float64(),
                "weight_source": pl.Utf8(),
            }
        )

    return pl.concat(region_frames, how="vertical").sort(["region_code", "item_code"])


def build_mart_income_gap(
    fact_ipca: pl.DataFrame,
    fact_inpc: pl.DataFrame,
    theta: float = INPC_EXPENDITURE_SHARE_THETA,
) -> pl.DataFrame:
    """Build city-specific official INPC/IPCA (and implied >5 SM) income stratum inflation."""
    group_codes = list(IPCA_GROUP_CODES)
    fallback_rows = [
        {
            "item_code": code,
            "fb_low": float(POF_STRATUM_WEIGHTS["low_income"][code]),
            "fb_mid": float(POF_STRATUM_WEIGHTS["middle_income"][code]),
            "fb_high": float(POF_STRATUM_WEIGHTS["high_income"][code]),
        }
        for code in group_codes
    ]
    weights_df = pl.DataFrame(fallback_rows)

    inpc_group_w = fact_inpc.filter(
        pl.col("item_code").is_in(group_codes) & pl.col("weight_pct").is_not_null()
    ).select(["ref_month", "region_code", "item_code", pl.col("weight_pct").alias("w_inpc_raw")])

    ipca_groups = (
        fact_ipca.filter(
            pl.col("item_code").is_in(group_codes) & pl.col("monthly_pct").is_not_null()
        )
        .join(inpc_group_w, on=["ref_month", "region_code", "item_code"], how="left")
        .join(weights_df, on="item_code", how="inner")
    )

    inpc_coverage = ipca_groups.group_by(["ref_month", "region_code"]).agg(
        (
            (pl.col("w_inpc_raw").is_not_null().sum() == len(group_codes))
            & (pl.col("weight_pct").is_not_null().sum() == len(group_codes))
        ).alias("use_official_weights")
    )

    weighted = (
        ipca_groups.join(inpc_coverage, on=["ref_month", "region_code"], how="inner")
        .with_columns(
            pl.when(pl.col("use_official_weights"))
            .then(pl.col("w_inpc_raw"))
            .otherwise(pl.col("fb_low"))
            .alias("w_low"),
            pl.when(pl.col("use_official_weights"))
            .then(pl.col("weight_pct"))
            .otherwise(pl.col("fb_mid"))
            .alias("w_mid"),
            pl.when(pl.col("use_official_weights"))
            .then(
                pl.max_horizontal(
                    pl.lit(0.5),
                    (pl.col("weight_pct") - theta * pl.col("w_inpc_raw")) / (1.0 - theta),
                )
            )
            .otherwise(pl.col("fb_high"))
            .alias("w_high"),
        )
    )

    group_returns = weighted.group_by(["ref_month", "region_code"]).agg(
        ((pl.col("monthly_pct") * pl.col("w_low")).sum() / pl.col("w_low").sum()).alias(
            "low_income_pct"
        ),
        ((pl.col("monthly_pct") * pl.col("w_mid")).sum() / pl.col("w_mid").sum()).alias(
            "middle_income_pct"
        ),
        ((pl.col("monthly_pct") * pl.col("w_high")).sum() / pl.col("w_high").sum()).alias(
            "high_income_pct"
        ),
    )

    ipca_headline = fact_ipca.filter(pl.col("item_code") == "7169").select(
        ["ref_month", "region_code", pl.col("monthly_pct").alias("ipca_headline_pct")]
    )
    inpc_headline = fact_inpc.filter(pl.col("item_code") == "7169").select(
        ["ref_month", "region_code", pl.col("monthly_pct").alias("inpc_pct")]
    )

    base = (
        group_returns.join(ipca_headline, on=["ref_month", "region_code"], how="inner")
        .join(inpc_headline, on=["ref_month", "region_code"], how="left")
        .with_columns(
            (pl.col("low_income_pct") - pl.col("high_income_pct")).alias("gap_low_minus_high_pp")
        )
        .sort(["region_code", "ref_month"])
    )

    region_frames: list[pl.DataFrame] = []
    for _, region_df in base.group_by("region_code", maintain_order=True):
        region_sorted = region_df.sort("ref_month")
        low_12m = _compound_12m_series(region_sorted["low_income_pct"])
        high_12m = _compound_12m_series(region_sorted["high_income_pct"])
        ipca_12m = _compound_12m_series(region_sorted["ipca_headline_pct"])
        gap_12m = [
            (lo - hi) if (lo is not None and hi is not None) else None
            for lo, hi in zip(low_12m, high_12m, strict=True)
        ]
        region_frames.append(
            region_sorted.with_columns(
                pl.Series("low_income_12m_pct", low_12m, dtype=pl.Float64),
                pl.Series("high_income_12m_pct", high_12m, dtype=pl.Float64),
                pl.Series("ipca_12m_pct", ipca_12m, dtype=pl.Float64),
                pl.Series("gap_12m_pp", gap_12m, dtype=pl.Float64),
            )
        )

    return pl.concat(region_frames, how="vertical").sort(["ref_month", "region_code"])


def build_mart_structural_shocks(
    fact_ipca: pl.DataFrame,
    fact_macro_daily: pl.DataFrame,
    fact_anp_weekly: pl.DataFrame,
) -> pl.DataFrame:
    """Estimate OLS + Newey-West HAC structural shock attribution for Brazil headline IPCA."""
    ipca_br = (
        fact_ipca.filter(
            (pl.col("region_code") == "1")
            & (pl.col("item_code") == "7169")
            & pl.col("monthly_pct").is_not_null()
        )
        .select(["ref_month", pl.col("monthly_pct").alias("headline_pct")])
        .sort("ref_month")
        .with_columns(pl.col("headline_pct").shift(1).alias("lag1_headline_pct"))
    )

    ptax_monthly = (
        fact_macro_daily.filter(pl.col("series_id") == 1)
        .with_columns(pl.col("ref_date").str.slice(0, 7).alias("ref_month"))
        .group_by("ref_month")
        .agg(pl.col("value").mean().alias("ptax_avg"))
        .sort("ref_month")
        .with_columns(
            ((pl.col("ptax_avg") / pl.col("ptax_avg").shift(1) - 1.0) * 100.0).alias(
                "ptax_mom_pct"
            )
        )
        .select(["ref_month", "ptax_mom_pct"])
    )

    ibc_monthly = (
        fact_macro_daily.filter(pl.col("series_id") == 24363)
        .with_columns(pl.col("ref_date").str.slice(0, 7).alias("ref_month"))
        .group_by("ref_month")
        .agg(pl.col("value").mean().alias("ibc_val"))
        .sort("ref_month")
        .with_columns(
            ((pl.col("ibc_val") / pl.col("ibc_val").shift(1) - 1.0) * 100.0)
            .shift(1)
            .alias("ibc_br_lag1_mom_pct")
        )
        .select(["ref_month", "ibc_br_lag1_mom_pct"])
    )

    selic_monthly = (
        fact_macro_daily.filter(pl.col("series_id") == 432)
        .with_columns(pl.col("ref_date").str.slice(0, 7).alias("ref_month"))
        .group_by("ref_month")
        .agg(pl.col("value").mean().alias("selic_avg"))
        .sort("ref_month")
        .with_columns(
            (pl.col("selic_avg") - pl.col("selic_avg").shift(1))
            .shift(3)
            .alias("selic_lag3_diff_pp")
        )
        .select(["ref_month", "selic_lag3_diff_pp"])
    )

    anp_monthly = (
        fact_anp_weekly.filter(
            (pl.col("scope_level") == "BR") & pl.col("product").is_in(list(_ANP_FUEL_BASKET))
        )
        .with_columns(pl.col("week_end").str.slice(0, 7).alias("ref_month"))
        .group_by(["product", "ref_month"])
        .agg(pl.col("avg_price_brl").mean().alias("fuel_avg"))
        .sort(["product", "ref_month"])
        .with_columns(
            ((pl.col("fuel_avg") / pl.col("fuel_avg").shift(1) - 1.0) * 100.0)
            .over("product")
            .alias("fuel_mom_pct")
        )
        .group_by("ref_month")
        .agg(pl.col("fuel_mom_pct").mean().alias("anp_fuel_mom_pct"))
        .sort("ref_month")
    )

    design = (
        ipca_br.join(ptax_monthly, on="ref_month", how="left")
        .join(anp_monthly, on="ref_month", how="left")
        .join(ibc_monthly, on="ref_month", how="left")
        .join(selic_monthly, on="ref_month", how="left")
        .drop_nulls(
            subset=[
                "headline_pct",
                "lag1_headline_pct",
                "ptax_mom_pct",
                "anp_fuel_mom_pct",
                "ibc_br_lag1_mom_pct",
                "selic_lag3_diff_pp",
            ]
        )
        .sort("ref_month")
    )

    if design.height < 10:
        raise ValueError(
            "Need at least 10 complete monthly observations for structural OLS; "
            f"got {design.height}."
        )

    feature_cols = [
        "lag1_headline_pct",
        "ptax_mom_pct",
        "anp_fuel_mom_pct",
        "ibc_br_lag1_mom_pct",
        "selic_lag3_diff_pp",
    ]
    y = design["headline_pct"].to_numpy()
    x_raw = design.select(feature_cols).to_numpy()
    x_mat = np.column_stack([np.ones(len(y)), x_raw])

    maxlags = min(3, max(1, len(y) // 4))
    model = sm.OLS(y, x_mat).fit(cov_type="HAC", cov_kwds={"maxlags": maxlags})
    params = model.params

    b0, b_inertia, b_fx, b_fuel, b_act, b_mon = [float(p) for p in params]
    baseline = np.full(len(y), b0)
    inertia = b_inertia * x_raw[:, 0]
    fx_pass = b_fx * x_raw[:, 1]
    fuel = b_fuel * x_raw[:, 2]
    activity = b_act * x_raw[:, 3]
    monetary = b_mon * x_raw[:, 4]
    fitted = baseline + inertia + fx_pass + fuel + activity + monetary
    idiosyncratic = y - fitted

    return pl.DataFrame(
        {
            "ref_month": design["ref_month"],
            "headline_pct": design["headline_pct"],
            "baseline_pp": pl.Series(baseline, dtype=pl.Float64),
            "inertia_pp": pl.Series(inertia, dtype=pl.Float64),
            "fx_passthrough_pp": pl.Series(fx_pass, dtype=pl.Float64),
            "fuel_shock_pp": pl.Series(fuel, dtype=pl.Float64),
            "activity_pp": pl.Series(activity, dtype=pl.Float64),
            "monetary_pp": pl.Series(monetary, dtype=pl.Float64),
            "idiosyncratic_pp": pl.Series(idiosyncratic, dtype=pl.Float64),
            "fitted_pct": pl.Series(fitted, dtype=pl.Float64),
            "r_squared": pl.Series(np.full(len(y), float(model.rsquared)), dtype=pl.Float64),
            "adj_r_squared": pl.Series(
                np.full(len(y), float(model.rsquared_adj)), dtype=pl.Float64
            ),
            "n_obs": pl.Series(np.full(len(y), len(y)), dtype=pl.Int32),
        }
    ).sort("ref_month")


def _write_duckdb_tables(db_manager: DuckDBManager, tables: dict[str, pl.DataFrame]) -> None:
    with db_manager.connect() as conn:
        for table_name, df in tables.items():
            if not _VALID_SQL_TABLE_RE.fullmatch(table_name):
                raise ValueError(f"Unsafe DuckDB table name '{table_name}'.")
            conn.register("_tmp_mart_arrow", df.to_arrow())
            try:
                conn.execute(
                    f"CREATE OR REPLACE TABLE {table_name} AS SELECT * FROM _tmp_mart_arrow"
                )
            finally:
                conn.unregister("_tmp_mart_arrow")


def persist_mart_tables(
    settings: Settings,
    tables: dict[str, pl.DataFrame],
    schema_mode: Literal["merge", "overwrite"] | None = None,
) -> list[MartBuildOutcome]:
    """Write a dictionary of mart DataFrames to Delta Lake (`marts/`) and DuckDB."""
    settings.ensure_directories()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    db_manager = DuckDBManager(settings.primary_duckdb_path)

    outcomes: list[MartBuildOutcome] = []
    for table_name, df in tables.items():
        version = marts_lake.write_table(
            table_name, df, mode="overwrite", schema_mode=schema_mode
        )
        outcomes.append(
            MartBuildOutcome(
                table_name=table_name,
                row_count=df.height,
                delta_version=version,
            )
        )
        logger.info("Wrote mart '%s' (%d rows, Delta v%d)", table_name, df.height, version)

    _write_duckdb_tables(db_manager, tables)
    logger.info("Synchronized %d marts into DuckDB '%s'", len(tables), settings.primary_duckdb_path)
    return outcomes


def build_all_marts(settings: Settings) -> list[MartBuildOutcome]:
    """Read staging Delta tables, build all analytical marts, and persist to Delta + DuckDB."""
    settings.ensure_directories()
    staging_lake = DeltaLakeManager(settings.staging_dir)

    stg_ipca = staging_lake.read_table("stg_ibge_ipca")
    stg_inpc = staging_lake.read_table("stg_ibge_inpc")
    stg_bcb_sgs = staging_lake.read_table("stg_bcb_sgs")
    stg_anp = staging_lake.read_table("stg_anp_fuels")

    dim_region = build_dim_region(stg_ipca)
    dim_item = build_dim_item(stg_ipca)
    fact_ipca_monthly = build_fact_ibge_monthly(stg_ipca)
    fact_inpc_monthly = build_fact_ibge_monthly(stg_inpc)
    dim_regional_stratum_weights = build_dim_regional_stratum_weights(
        fact_ipca_monthly, fact_inpc_monthly
    )
    fact_macro_daily = build_fact_macro_daily(stg_bcb_sgs)
    fact_anp_weekly = build_fact_anp_weekly(stg_anp)

    mart_shock_decomposition = build_mart_shock_decomposition(fact_ipca_monthly, dim_item)
    mart_diffusion_index = build_mart_diffusion_index(fact_ipca_monthly, dim_item)
    mart_income_gap = build_mart_income_gap(fact_ipca_monthly, fact_inpc_monthly)
    mart_structural_shocks = build_mart_structural_shocks(
        fact_ipca_monthly, fact_macro_daily, fact_anp_weekly
    )

    tables: dict[str, pl.DataFrame] = {
        "dim_region": dim_region,
        "dim_item": dim_item,
        "dim_regional_stratum_weights": dim_regional_stratum_weights,
        "fact_ipca_monthly": fact_ipca_monthly,
        "fact_inpc_monthly": fact_inpc_monthly,
        "fact_macro_daily": fact_macro_daily,
        "fact_anp_weekly": fact_anp_weekly,
        "mart_shock_decomposition": mart_shock_decomposition,
        "mart_diffusion_index": mart_diffusion_index,
        "mart_income_gap": mart_income_gap,
        "mart_structural_shocks": mart_structural_shocks,
    }
    return persist_mart_tables(settings, tables, schema_mode="overwrite")
