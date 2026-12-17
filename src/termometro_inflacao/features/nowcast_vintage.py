"""Vintage-hygienic multi-frequency feature store for IPCA nowcasting."""

from __future__ import annotations

import calendar
import logging
import math
from datetime import date, timedelta
from typing import Any

import polars as pl

from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.lakehouse import DeltaLakeManager

logger = logging.getLogger(__name__)

FEAT_NOWCAST_SCHEMA: dict[str, pl.DataType] = {
    "target_ref_month": pl.Utf8(),
    "as_of_date": pl.Utf8(),
    "item_code": pl.Utf8(),
    "hierarchy_level": pl.Int32(),
    "is_live": pl.Boolean(),
    "max_source_date_used": pl.Utf8(),
    "prior_weight_pct": pl.Float64(),
    "lag1_value": pl.Float64(),
    "lag2_value": pl.Float64(),
    "lag3_mean_value": pl.Float64(),
    "lag12_value": pl.Float64(),
    "lag1_headline_pct": pl.Float64(),
    "focus_median_30d": pl.Float64(),
    "focus_median_4d": pl.Float64(),
    "focus_std_30d": pl.Float64(),
    "focus_rev_7d": pl.Float64(),
    "anp_weeks_observed": pl.Int32(),
    "anp_gas_w1_pct": pl.Float64(),
    "anp_gas_w2_pct": pl.Float64(),
    "anp_gas_w3_pct": pl.Float64(),
    "anp_gas_w4_pct": pl.Float64(),
    "anp_gas_mtd_pct": pl.Float64(),
    "anp_ethanol_mtd_pct": pl.Float64(),
    "anp_diesel_mtd_pct": pl.Float64(),
    "anp_glp_mtd_pct": pl.Float64(),
    "ptax_mtd_pct": pl.Float64(),
    "ptax_lag1_mom_pct": pl.Float64(),
    "selic_level": pl.Float64(),
    "ibc_br_lag2_mom_pct": pl.Float64(),
    "ipca15_curr_value": pl.Float64(),
    "ipca15_lag1_value": pl.Float64(),
    "ipca15_curr_headline_pct": pl.Float64(),
    "month_sin": pl.Float64(),
    "month_cos": pl.Float64(),
    "is_feb_education": pl.Float64(),
    "is_year_end_dec": pl.Float64(),
    "target_value": pl.Float64(),
}


def shift_ref_month(ref_month: str, delta_months: int) -> str:
    """Shift a YYYY-MM string by `delta_months` calendar months."""
    year, month = (int(part) for part in ref_month.split("-"))
    total_months = year * 12 + (month - 1) + delta_months
    new_year, new_month_zero = divmod(total_months, 12)
    return f"{new_year:04d}-{new_month_zero + 1:02d}"


def next_ref_month(ref_month: str) -> str:
    """Return the immediate next YYYY-MM calendar month."""
    return shift_ref_month(ref_month, 1)


def month_end_date(ref_month: str) -> str:
    """Return the ISO YYYY-MM-DD calendar end date for `ref_month`."""
    year, month = (int(part) for part in ref_month.split("-"))
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-{last_day:02d}"


def ipca_release_date(ref_month: str) -> str:
    """Return conservative IBGE official release date (12th of following month)."""
    next_m = next_ref_month(ref_month)
    return f"{next_m}-12"


def ibc_release_date(ref_month: str) -> str:
    """Return conservative BCB IBC-Br publication date (15th of t+2 months)."""
    rel_m = shift_ref_month(ref_month, 2)
    return f"{rel_m}-15"


def ipca15_release_date(ref_month: str) -> str:
    """Return conservative IBGE IPCA-15 release date (27th of the same reference month)."""
    return f"{ref_month}-27"


def _build_ipca15_lookup(
    stg_ipca15: pl.DataFrame | None,
) -> dict[tuple[str, str], tuple[float, float | None, str]]:
    """Map (ref_month, item_code) -> (monthly_pct, weight_pct, release_date) for Brazil."""
    if stg_ipca15 is None or stg_ipca15.height == 0:
        return {}
    target_items = ["7169", *IPCA_GROUP_CODES]
    br_df = stg_ipca15.filter(
        (pl.col("region_code") == "1")
        & pl.col("item_code").is_in(target_items)
        & pl.col("monthly_pct").is_not_null()
    ).sort(["ref_month", "item_code"])

    lookup: dict[tuple[str, str], tuple[float, float | None, str]] = {}
    for rec in br_df.iter_rows(named=True):
        ref_m = str(rec["ref_month"])
        code = str(rec["item_code"])
        m_pct = float(rec["monthly_pct"])
        w_pct = float(rec["weight_pct"]) if rec["weight_pct"] is not None else None
        lookup[(ref_m, code)] = (m_pct, w_pct, ipca15_release_date(ref_m))
    return lookup


def _subtract_days_iso(iso_date: str, days: int) -> str:
    return (date.fromisoformat(iso_date) - timedelta(days=days)).isoformat()


def _max_date(dates: list[str | None], fallback: str) -> str:
    valid = [d for d in dates if d is not None]
    return max(valid) if valid else fallback


def _build_ipca_lookup(
    fact_ipca: pl.DataFrame,
) -> tuple[
    list[str],
    dict[tuple[str, str], tuple[float, float | None, str]],
]:
    """Map (ref_month, item_code) -> (target_value, weight_pct, release_date) for Brazil."""
    target_items = ["7169", *IPCA_GROUP_CODES]
    br_df = fact_ipca.filter(
        (pl.col("region_code") == "1")
        & pl.col("item_code").is_in(target_items)
        & pl.col("monthly_pct").is_not_null()
    ).sort(["ref_month", "item_code"])

    lookup: dict[tuple[str, str], tuple[float, float | None, str]] = {}
    months_set: set[str] = set()
    for rec in br_df.iter_rows(named=True):
        ref_m = str(rec["ref_month"])
        code = str(rec["item_code"])
        m_pct = float(rec["monthly_pct"])
        w_pct = float(rec["weight_pct"]) if rec["weight_pct"] is not None else None
        # Top series is % variation; level-1 group target is additive p.p. contribution
        target_val = m_pct if code == "7169" else ((w_pct or 0.0) * m_pct / 100.0)
        lookup[(ref_m, code)] = (target_val, w_pct, ipca_release_date(ref_m))
        months_set.add(ref_m)

    return sorted(months_set), lookup


def _compute_macro_and_hf_features(
    target_month: str,
    as_of_date: str,
    focus_df: pl.DataFrame,
    ptax_df: pl.DataFrame,
    selic_df: pl.DataFrame,
    ibc_df: pl.DataFrame,
    anp_br_df: pl.DataFrame,
) -> tuple[dict[str, Any], list[str]]:
    """Compute vintage-clean Focus, ANP weekly U-MIDAS, SGS, and calendar features."""
    dates_used: list[str] = []
    prev_m = shift_ref_month(target_month, -1)
    prev2_m = shift_ref_month(target_month, -2)

    # 1. BCB Focus expectations strictly <= as_of_date
    foc_slice = focus_df.filter(
        (pl.col("ref_month") == target_month) & (pl.col("report_date") <= as_of_date)
    ).sort("report_date")
    foc_30 = foc_slice.filter(pl.col("calc_base") == 0)
    foc_4 = foc_slice.filter(pl.col("calc_base") == 1)

    focus_median_30d: float | None = None
    focus_std_30d: float | None = None
    focus_rev_7d: float | None = None
    if foc_30.height > 0:
        latest_30 = foc_30.tail(1).to_dicts()[0]
        focus_median_30d = (
            float(latest_30["median"]) if latest_30["median"] is not None else None
        )
        focus_std_30d = (
            float(latest_30["std_dev"]) if latest_30["std_dev"] is not None else None
        )
        dates_used.append(str(latest_30["report_date"]))
        cutoff_7d = _subtract_days_iso(as_of_date, 7)
        foc_7d = foc_30.filter(pl.col("report_date") <= cutoff_7d)
        if foc_7d.height > 0 and focus_median_30d is not None:
            old_med = foc_7d.tail(1).to_dicts()[0]["median"]
            if old_med is not None:
                focus_rev_7d = focus_median_30d - float(old_med)

    focus_median_4d: float | None = None
    if foc_4.height > 0:
        latest_4 = foc_4.tail(1).to_dicts()[0]
        focus_median_4d = float(latest_4["median"]) if latest_4["median"] is not None else None
        dates_used.append(str(latest_4["report_date"]))

    # 2. ANP weekly fuel U-MIDAS features strictly <= as_of_date
    anp_avail = anp_br_df.filter(pl.col("week_end") <= as_of_date)

    def _fuel_mtd_pct(product_candidates: tuple[str, ...]) -> tuple[float, list[float], int]:
        for prod in product_candidates:
            sub = anp_avail.filter(pl.col("product") == prod).sort("week_end")
            if sub.height == 0:
                continue
            prev_rows = sub.filter(pl.col("ref_month") == prev_m)
            curr_rows = sub.filter(pl.col("ref_month") == target_month)
            if prev_rows.height == 0:
                continue
            prev_avg = float(prev_rows["avg_price_brl"].mean() or 0.0)
            if prev_avg <= 0.0:
                continue
            if curr_rows.height == 0:
                dates_used.append(str(prev_rows["week_end"].max()))
                return 0.0, [], 0
            curr_prices = [float(p) for p in curr_rows["avg_price_brl"].to_list()]
            dates_used.append(str(curr_rows["week_end"].max()))
            curr_mean = sum(curr_prices) / len(curr_prices)
            mtd_pct = (curr_mean / prev_avg - 1.0) * 100.0
            weekly_pcts = [((p / prev_avg) - 1.0) * 100.0 for p in curr_prices]
            return mtd_pct, weekly_pcts, len(curr_prices)
        return 0.0, [], 0

    gas_mtd, gas_weeks, n_gas_weeks = _fuel_mtd_pct(("GASOLINA COMUM",))
    eth_mtd, _, _ = _fuel_mtd_pct(("ETANOL HIDRATADO",))
    diesel_mtd, _, _ = _fuel_mtd_pct(("OLEO DIESEL S10", "OLEO DIESEL"))
    glp_mtd, _, _ = _fuel_mtd_pct(("GLP",))

    if gas_weeks:
        padded_weeks = [
            gas_weeks[i] if i < len(gas_weeks) else gas_weeks[-1] for i in range(4)
        ]
    else:
        padded_weeks = [0.0, 0.0, 0.0, 0.0]

    # 3. BCB SGS macro series strictly <= as_of_date
    ptax_avail = ptax_df.filter(pl.col("ref_date") <= as_of_date)
    ptax_curr = ptax_avail.filter(pl.col("ref_month") == target_month)
    ptax_prev = ptax_avail.filter(pl.col("ref_month") == prev_m)
    ptax_prev2 = ptax_avail.filter(pl.col("ref_month") == prev2_m)

    ptax_mtd_pct = 0.0
    if ptax_curr.height > 0 and ptax_prev.height > 0:
        c_avg = float(ptax_curr["value"].mean() or 0.0)
        p_avg = float(ptax_prev["value"].mean() or 0.0)
        if p_avg > 0.0:
            ptax_mtd_pct = (c_avg / p_avg - 1.0) * 100.0
        dates_used.append(str(ptax_curr["ref_date"].max()))

    ptax_lag1_mom_pct: float | None = None
    if ptax_prev.height > 0 and ptax_prev2.height > 0:
        p1_avg = float(ptax_prev["value"].mean() or 0.0)
        p2_avg = float(ptax_prev2["value"].mean() or 0.0)
        if p2_avg > 0.0:
            ptax_lag1_mom_pct = (p1_avg / p2_avg - 1.0) * 100.0
        dates_used.append(str(ptax_prev["ref_date"].max()))

    selic_avail = selic_df.filter(pl.col("ref_date") <= as_of_date).sort("ref_date")
    selic_level: float | None = None
    if selic_avail.height > 0:
        last_selic = selic_avail.tail(1).to_dicts()[0]
        selic_level = float(last_selic["value"])
        dates_used.append(str(last_selic["ref_date"]))

    # IBC-Br uses conservative release date <= as_of_date
    ibc_avail = ibc_df.filter(pl.col("release_date") <= as_of_date).sort("ref_month")
    ibc_lag2_mom: float | None = None
    ibc_l2 = ibc_avail.filter(pl.col("ref_month") == prev2_m)
    ibc_l3 = ibc_avail.filter(pl.col("ref_month") == shift_ref_month(target_month, -3))
    if ibc_l2.height > 0 and ibc_l3.height > 0:
        v2 = float(ibc_l2["value"].tail(1).item())
        v3 = float(ibc_l3["value"].tail(1).item())
        if v3 > 0.0:
            ibc_lag2_mom = (v2 / v3 - 1.0) * 100.0
        dates_used.append(str(ibc_l2["release_date"].tail(1).item()))

    month_num = int(target_month.split("-")[1])
    angle = 2.0 * math.pi * (month_num - 1) / 12.0

    feats = {
        "focus_median_30d": focus_median_30d,
        "focus_median_4d": focus_median_4d,
        "focus_std_30d": focus_std_30d,
        "focus_rev_7d": focus_rev_7d,
        "anp_weeks_observed": int(n_gas_weeks),
        "anp_gas_w1_pct": padded_weeks[0],
        "anp_gas_w2_pct": padded_weeks[1],
        "anp_gas_w3_pct": padded_weeks[2],
        "anp_gas_w4_pct": padded_weeks[3],
        "anp_gas_mtd_pct": gas_mtd,
        "anp_ethanol_mtd_pct": eth_mtd,
        "anp_diesel_mtd_pct": diesel_mtd,
        "anp_glp_mtd_pct": glp_mtd,
        "ptax_mtd_pct": ptax_mtd_pct,
        "ptax_lag1_mom_pct": ptax_lag1_mom_pct,
        "selic_level": selic_level,
        "ibc_br_lag2_mom_pct": ibc_lag2_mom,
        "month_sin": math.sin(angle),
        "month_cos": math.cos(angle),
        "is_feb_education": 1.0 if month_num == 2 else 0.0,
        "is_year_end_dec": 1.0 if month_num == 12 else 0.0,
    }
    return feats, dates_used


def build_feat_nowcast_vintage(
    fact_ipca: pl.DataFrame,
    stg_focus: pl.DataFrame,
    fact_macro_daily: pl.DataFrame,
    fact_anp_weekly: pl.DataFrame,
    live_as_of_date: str | None = None,
    stg_ipca15: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """Build strictly vintage-hygienic feature table for headline and 9 IPCA groups."""
    realized_months, ipca_lookup = _build_ipca_lookup(fact_ipca)
    if len(realized_months) < 2:
        raise ValueError("Need at least 2 realized IPCA months to build vintage features.")

    ipca15_lookup = _build_ipca15_lookup(stg_ipca15)
    focus_ipca = stg_focus.filter(pl.col("indicator") == "IPCA")
    ptax_df = fact_macro_daily.filter(pl.col("series_id") == 1).with_columns(
        pl.col("ref_date").str.slice(0, 7).alias("ref_month")
    )
    selic_df = fact_macro_daily.filter(pl.col("series_id") == 432)
    ibc_df = (
        fact_macro_daily.filter(pl.col("series_id") == 24363)
        .with_columns(pl.col("ref_date").str.slice(0, 7).alias("ref_month"))
        .with_columns(
            pl.col("ref_month").map_elements(ibc_release_date, return_dtype=pl.Utf8).alias(
                "release_date"
            )
        )
    )
    anp_br_df = fact_anp_weekly.filter(pl.col("scope_level") == "BR").with_columns(
        pl.col("week_end").str.slice(0, 7).alias("ref_month")
    )

    latest_realized = realized_months[-1]
    live_month = next_ref_month(latest_realized)

    if live_as_of_date is None:
        candidate_dates = [
            str(focus_ipca["report_date"].max()) if focus_ipca.height > 0 else None,
            str(anp_br_df["week_end"].max()) if anp_br_df.height > 0 else None,
            str(ptax_df["ref_date"].max()) if ptax_df.height > 0 else None,
            str(selic_df["ref_date"].max()) if selic_df.height > 0 else None,
        ]
        resolved_live_as_of = _max_date(candidate_dates, month_end_date(live_month))
    else:
        resolved_live_as_of = live_as_of_date

    cutoffs: list[tuple[str, str, bool]] = [
        (m, month_end_date(m), False) for m in realized_months[1:]
    ]
    cutoffs.append((live_month, resolved_live_as_of, True))

    target_series = [("7169", 0)] + [(code, 1) for code in IPCA_GROUP_CODES]
    rows: list[dict[str, Any]] = []

    for target_m, as_of, is_live in cutoffs:
        hf_feats, hf_dates = _compute_macro_and_hf_features(
            target_month=target_m,
            as_of_date=as_of,
            focus_df=focus_ipca,
            ptax_df=ptax_df,
            selic_df=selic_df,
            ibc_df=ibc_df,
            anp_br_df=anp_br_df,
        )

        # Latest realized headline available strictly <= as_of
        lag1_m = shift_ref_month(target_m, -1)
        lag2_m = shift_ref_month(target_m, -2)
        lag3_m = shift_ref_month(target_m, -3)
        lag12_m = shift_ref_month(target_m, -12)

        lag1_head_entry = ipca_lookup.get((lag1_m, "7169"))
        lag1_headline_pct: float | None = None
        if lag1_head_entry is not None and lag1_head_entry[2] <= as_of:
            lag1_headline_pct = lag1_head_entry[0]

        curr_15_head = ipca15_lookup.get((target_m, "7169"))
        ipca15_curr_headline_pct: float | None = None
        ipca15_head_date: str | None = None
        if curr_15_head is not None and curr_15_head[2] <= as_of:
            ipca15_curr_headline_pct = curr_15_head[0]
            ipca15_head_date = curr_15_head[2]

        for item_code, level in target_series:
            item_dates = list(hf_dates)
            if ipca15_head_date is not None:
                item_dates.append(ipca15_head_date)

            def _avail_val(
                month_key: str,
                _code: str = item_code,
                _as_of: str = as_of,
                _dates: list[str] = item_dates,
            ) -> tuple[float | None, float | None]:
                entry = ipca_lookup.get((month_key, _code))
                if entry is None or entry[2] > _as_of:
                    return None, None
                _dates.append(entry[2])
                return entry[0], entry[1]

            v1, w1 = _avail_val(lag1_m)
            v2, w2 = _avail_val(lag2_m)
            v3, _ = _avail_val(lag3_m)
            v12, _ = _avail_val(lag12_m)

            lag3_vals = [v for v in (v1, v2, v3) if v is not None]
            lag3_mean = sum(lag3_vals) / len(lag3_vals) if lag3_vals else None
            prior_weight = 100.0 if item_code == "7169" else (w1 if w1 is not None else w2)

            def _avail_ipca15(
                month_key: str,
                _code: str = item_code,
                _as_of: str = as_of,
                _dates: list[str] = item_dates,
                _pw: float | None = prior_weight,
            ) -> float | None:
                entry = ipca15_lookup.get((month_key, _code))
                if entry is None or entry[2] > _as_of:
                    return None
                _dates.append(entry[2])
                m_pct, w15, _ = entry
                if _code == "7169":
                    return m_pct
                eff_w = _pw if _pw is not None else w15
                return (eff_w * m_pct / 100.0) if eff_w is not None else None

            ipca15_curr_val = _avail_ipca15(target_m)
            ipca15_lag1_val = _avail_ipca15(lag1_m)

            realized_entry = None if is_live else ipca_lookup.get((target_m, item_code))
            target_val = realized_entry[0] if realized_entry is not None else None
            max_used = _max_date(item_dates, fallback=as_of)

            rows.append(
                {
                    "target_ref_month": target_m,
                    "as_of_date": as_of,
                    "item_code": item_code,
                    "hierarchy_level": level,
                    "is_live": is_live,
                    "max_source_date_used": max_used,
                    "prior_weight_pct": prior_weight,
                    "lag1_value": v1,
                    "lag2_value": v2,
                    "lag3_mean_value": lag3_mean,
                    "lag12_value": v12,
                    "lag1_headline_pct": lag1_headline_pct,
                    **hf_feats,
                    "ipca15_curr_value": ipca15_curr_val,
                    "ipca15_lag1_value": ipca15_lag1_val,
                    "ipca15_curr_headline_pct": ipca15_curr_headline_pct,
                    "target_value": target_val,
                }
            )

    return pl.DataFrame(rows, schema=FEAT_NOWCAST_SCHEMA).sort(
        ["target_ref_month", "hierarchy_level", "item_code"]
    )


def materialize_feat_nowcast_vintage(settings: Settings) -> tuple[pl.DataFrame, int]:
    """Read marts/staging Delta tables, compute `feat_nowcast_vintage`, and persist to Delta."""
    settings.ensure_directories()
    marts_lake = DeltaLakeManager(settings.marts_dir)
    staging_lake = DeltaLakeManager(settings.staging_dir)
    features_lake = DeltaLakeManager(settings.features_dir)

    fact_ipca = marts_lake.read_table("fact_ipca_monthly")
    fact_macro_daily = marts_lake.read_table("fact_macro_daily")
    fact_anp_weekly = marts_lake.read_table("fact_anp_weekly")
    stg_focus = staging_lake.read_table("stg_bcb_focus")
    stg_ipca15 = (
        staging_lake.read_table("stg_ibge_ipca15")
        if staging_lake.table_exists("stg_ibge_ipca15")
        else None
    )

    feat_df = build_feat_nowcast_vintage(
        fact_ipca=fact_ipca,
        stg_focus=stg_focus,
        fact_macro_daily=fact_macro_daily,
        fact_anp_weekly=fact_anp_weekly,
        stg_ipca15=stg_ipca15,
    )
    version = features_lake.write_table(
        "feat_nowcast_vintage",
        feat_df,
        mode="overwrite",
        schema_mode="overwrite",
    )
    logger.info(
        "Materialized 'feat_nowcast_vintage' (%d rows, Delta v%d)",
        feat_df.height,
        version,
    )
    return feat_df, version
