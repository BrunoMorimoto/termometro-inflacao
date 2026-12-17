"""Offline unit tests for vintage-hygienic nowcast feature store."""

from __future__ import annotations

from datetime import date, timedelta

import polars as pl

from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES
from termometro_inflacao.features import (
    build_feat_nowcast_vintage,
    ipca_release_date,
    month_end_date,
    next_ref_month,
)


def test_calendar_and_release_date_helpers() -> None:
    assert ipca_release_date("2025-11") == "2025-12-12"
    assert ipca_release_date("2025-12") == "2026-01-12"
    assert month_end_date("2024-02") == "2024-02-29"
    assert next_ref_month("2025-12") == "2026-01"


def test_build_feat_nowcast_vintage_blocks_future_leakage() -> None:
    months = ["2025-01", "2025-02", "2025-03", "2025-04"]
    group_w = 100.0 / len(IPCA_GROUP_CODES)

    ipca_rows = []
    for m in months:
        ipca_rows.append(
            {
                "ref_month": m,
                "region_code": "1",
                "item_code": "7169",
                "monthly_pct": 0.40,
                "weight_pct": 100.0,
                "ytd_pct": 0.40,
                "yoy_12m_pct": 4.5,
            }
        )
        for c in IPCA_GROUP_CODES:
            ipca_rows.append(
                {
                    "ref_month": m,
                    "region_code": "1",
                    "item_code": c,
                    "monthly_pct": 0.40,
                    "weight_pct": group_w,
                    "ytd_pct": 0.40,
                    "yoy_12m_pct": 4.5,
                }
            )
    fact_ipca = pl.DataFrame(ipca_rows)

    # Include deliberate post-cutoff records (sentinel 99.0 / 999.0) after as_of_date
    stg_focus = pl.DataFrame(
        [
            {
                "indicator": "IPCA",
                "ref_month": "2025-04",
                "report_date": "2025-04-20",
                "calc_base": 0,
                "median": 0.45,
                "mean": 0.45,
                "std_dev": 0.05,
                "min_val": 0.30,
                "max_val": 0.60,
                "respondents": 100,
                "vintage_date": "2025-05-20",
            },
            {
                "indicator": "IPCA",
                "ref_month": "2025-05",
                "report_date": "2025-05-09",
                "calc_base": 0,
                "median": 0.52,
                "mean": 0.51,
                "std_dev": 0.07,
                "min_val": 0.35,
                "max_val": 0.70,
                "respondents": 110,
                "vintage_date": "2025-05-20",
            },
            {
                "indicator": "IPCA",
                "ref_month": "2025-05",
                "report_date": "2025-05-18",
                "calc_base": 0,
                "median": 99.0,
                "mean": 99.0,
                "std_dev": 9.0,
                "min_val": 99.0,
                "max_val": 99.0,
                "respondents": 110,
                "vintage_date": "2025-05-20",
            },
        ]
    ).with_columns(pl.col("calc_base").cast(pl.Int32))

    macro_rows = []
    for m_idx, m in enumerate(["2025-01", "2025-02", "2025-03", "2025-04", "2025-05"]):
        d_str = f"{m}-05"
        macro_rows.append(
            {
                "ref_date": d_str,
                "series_id": 1,
                "series_name": "usd_brl_ptax_sell",
                "frequency": "D",
                "value": 5.0 + 0.05 * m_idx,
            }
        )
        macro_rows.append(
            {
                "ref_date": d_str,
                "series_id": 432,
                "series_name": "selic_target_pct_aa",
                "frequency": "D",
                "value": 12.25,
            }
        )
        macro_rows.append(
            {
                "ref_date": f"{m}-01",
                "series_id": 24363,
                "series_name": "ibc_br_sa_index",
                "frequency": "M",
                "value": 100.0 + m_idx,
            }
        )
    # Post-cutoff PTAX leak
    macro_rows.append(
        {
            "ref_date": "2025-05-20",
            "series_id": 1,
            "series_name": "usd_brl_ptax_sell",
            "frequency": "D",
            "value": 99.0,
        }
    )
    fact_macro_daily = pl.DataFrame(macro_rows)

    anp_rows = []
    for m in ["2025-03", "2025-04"]:
        d0 = date.fromisoformat(f"{m}-04")
        anp_rows.append(
            {
                "week_start": d0.isoformat(),
                "week_end": (d0 + timedelta(days=6)).isoformat(),
                "scope_level": "BR",
                "region_code": "1",
                "state_uf": "BR",
                "product": "GASOLINA COMUM",
                "unit": "R$/l",
                "avg_price_brl": 6.00,
                "wow_pct": 0.0,
                "mtd_vs_prev_month_pct": 0.0,
            }
        )
    # Valid May week <= 2025-05-12 and future leaked May week > 2025-05-12
    anp_rows.extend(
        [
            {
                "week_start": "2025-05-04",
                "week_end": "2025-05-10",
                "scope_level": "BR",
                "region_code": "1",
                "state_uf": "BR",
                "product": "GASOLINA COMUM",
                "unit": "R$/l",
                "avg_price_brl": 6.30,
                "wow_pct": 5.0,
                "mtd_vs_prev_month_pct": 5.0,
            },
            {
                "week_start": "2025-05-18",
                "week_end": "2025-05-24",
                "scope_level": "BR",
                "region_code": "1",
                "state_uf": "BR",
                "product": "GASOLINA COMUM",
                "unit": "R$/l",
                "avg_price_brl": 999.0,
                "wow_pct": 999.0,
                "mtd_vs_prev_month_pct": 999.0,
            },
        ]
    )
    fact_anp_weekly = pl.DataFrame(anp_rows)

    stg_ipca15 = pl.DataFrame(
        [
            {
                "ref_month": "2025-04",
                "region_code": "1",
                "item_code": "7169",
                "monthly_pct": 0.43,
                "weight_pct": 100.0,
            },
            {
                "ref_month": "2025-05",
                "region_code": "1",
                "item_code": "7169",
                "monthly_pct": 99.0,  # released May 27 > May 12 cutoff; must be blocked
                "weight_pct": 100.0,
            },
        ]
    )

    feat_df = build_feat_nowcast_vintage(
        fact_ipca=fact_ipca,
        stg_focus=stg_focus,
        fact_macro_daily=fact_macro_daily,
        fact_anp_weekly=fact_anp_weekly,
        live_as_of_date="2025-05-12",
        stg_ipca15=stg_ipca15,
    )

    assert feat_df.filter(pl.col("max_source_date_used") > pl.col("as_of_date")).height == 0

    live_head = feat_df.filter(
        (pl.col("target_ref_month") == "2025-05") & (pl.col("item_code") == "7169")
    ).to_dicts()[0]
    assert live_head["is_live"] is True
    assert live_head["target_value"] is None
    assert live_head["focus_median_30d"] == 0.52
    assert live_head["anp_weeks_observed"] == 1
    assert abs(live_head["anp_gas_mtd_pct"] - 5.0) < 1e-6
    assert abs(live_head["ptax_mtd_pct"] - ((5.20 / 5.15 - 1.0) * 100.0)) < 1e-6
    assert live_head["ipca15_curr_value"] is None
    assert live_head["ipca15_lag1_value"] == 0.43

    april_head = feat_df.filter(
        (pl.col("target_ref_month") == "2025-04") & (pl.col("item_code") == "7169")
    ).to_dicts()[0]
    assert april_head["ipca15_curr_value"] == 0.43
