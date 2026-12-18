"""Offline unit tests for Delta Lake + DuckDB analytical marts builder."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES
from termometro_inflacao.config import Settings
from termometro_inflacao.processing import (
    MART_TABLE_NAMES,
    DeltaLakeManager,
    DuckDBManager,
    build_all_marts,
)


def _seed_synthetic_staging(settings: Settings, n_months: int = 16) -> None:
    """Create 16 months of synthetic staging Delta tables for offline marts testing."""
    settings.ensure_directories()
    lake = DeltaLakeManager(settings.staging_dir)

    group_weights = {
        "7170": 21.0,
        "7445": 15.0,
        "7486": 4.0,
        "7558": 5.0,
        "7625": 20.0,
        "7660": 13.0,
        "7712": 10.0,
        "7766": 6.0,
        "7786": 6.0,
    }
    regions = [
        ("1", "Brasil", "N1"),
        ("3501", "São Paulo - SP", "N7"),
    ]
    subgroups = [
        ("7171", "11.Alimentação no domicílio", "7170", 13.0),
        ("7446", "21.Encargos e manutenção", "7445", 10.0),
        ("7479", "22.Combustíveis e energia", "7445", 5.0),
        ("7626", "51.Transportes", "7625", 20.0),
    ]
    level3_items = [
        ("7447", "2101.Aluguel e taxas", "7446", 6.0),
        ("7480", "2201.Combustíveis (domésticos)", "7479", 1.2),
        ("7484", "2202.Energia elétrica residencial", "7479", 3.8),
        ("7656", "5104.Combustíveis (veículos)", "7626", 6.5),
        ("7627", "5101.Transporte público", "7626", 3.5),
    ]
    subitems = [
        ("7173", "1101002.Arroz", "7171", 1.5),
        ("7485", "2202003.Energia elétrica residencial", "7484", 3.8),
        ("7657", "5104001.Gasolina", "7656", 5.5),
        ("7448", "2101001.Aluguel residencial", "7447", 4.5),
    ]

    ipca_rows: list[dict] = []
    inpc_rows: list[dict] = []
    sgs_rows: list[dict] = []
    anp_rows: list[dict] = []

    for m_idx in range(n_months):
        year = 2024 + (m_idx // 12)
        month = (m_idx % 12) + 1
        ref_month = f"{year:04d}-{month:02d}"
        month_start = date(year, month, 1)

        # Deterministic macro signals with variation so OLS has full rank
        ptax_val = 5.0 + 0.05 * m_idx + (0.08 if m_idx % 3 == 0 else -0.03)
        selic_val = 10.5 + 0.25 * (m_idx // 3)
        ibc_val = 100.0 + 0.4 * m_idx + (0.5 if m_idx % 2 == 0 else -0.2)
        sgs_rows.extend(
            [
                {
                    "series_id": 1,
                    "series_name": "usd_brl_ptax_sell",
                    "ref_date": month_start.isoformat(),
                    "value": ptax_val,
                    "frequency": "D",
                    "vintage_date": "2026-12-15",
                },
                {
                    "series_id": 432,
                    "series_name": "selic_target_pct_aa",
                    "ref_date": month_start.isoformat(),
                    "value": selic_val,
                    "frequency": "D",
                    "vintage_date": "2026-12-15",
                },
                {
                    "series_id": 24363,
                    "series_name": "ibc_br_sa_index",
                    "ref_date": month_start.isoformat(),
                    "value": ibc_val,
                    "frequency": "M",
                    "vintage_date": "2026-12-15",
                },
            ]
        )

        gas_price = 5.60 + 0.06 * m_idx + (0.12 if m_idx % 4 == 1 else -0.04)
        glp_price = 102.0 + 0.5 * m_idx
        for w_idx in range(2):
            w_start = month_start + timedelta(days=7 * w_idx)
            w_end = w_start + timedelta(days=6)
            anp_rows.append(
                {
                    "week_start": w_start.isoformat(),
                    "week_end": w_end.isoformat(),
                    "scope_level": "BR",
                    "region_code": "1",
                    "state_uf": "BR",
                    "product": "GASOLINA COMUM",
                    "unit": "R$/l",
                    "avg_price_brl": gas_price + 0.02 * w_idx,
                    "std_price_brl": 0.2,
                    "min_price_brl": 5.0,
                    "max_price_brl": 6.8,
                    "sample_count": 4000,
                    "vintage_date": "2026-12-15",
                }
            )
            anp_rows.append(
                {
                    "week_start": w_start.isoformat(),
                    "week_end": w_end.isoformat(),
                    "scope_level": "BR",
                    "region_code": "1",
                    "state_uf": "BR",
                    "product": "GLP",
                    "unit": "R$/13Kg" if m_idx % 2 == 0 else "R$/13kg",
                    "avg_price_brl": glp_price + 0.1 * w_idx,
                    "std_price_brl": 4.0,
                    "min_price_brl": 85.0,
                    "max_price_brl": 125.0,
                    "sample_count": 3500,
                    "vintage_date": "2026-12-15",
                }
            )

        for r_code, r_name, r_level in regions:
            reg_shift = 0.05 if r_code == "3501" else 0.0
            group_rates = {
                code: round(0.25 + 0.04 * idx + 0.03 * (m_idx % 5) + reg_shift, 4)
                for idx, code in enumerate(IPCA_GROUP_CODES)
            }
            # Make food higher and education lower to create a positive low-minus-high income gap
            group_rates["7170"] = round(0.85 + 0.05 * (m_idx % 4) + reg_shift, 4)
            group_rates["7766"] = round(0.10 + reg_shift, 4)

            headline = round(
                sum(group_weights[c] * group_rates[c] / 100.0 for c in IPCA_GROUP_CODES),
                2,
            )
            base_common = {
                "ref_month": ref_month,
                "region_code": r_code,
                "region_name": r_name,
                "region_level": r_level,
                "ytd_pct": headline,
                "yoy_12m_pct": headline * 12,
                "vintage_date": "2026-12-15",
            }
            ipca_rows.append(
                {
                    **base_common,
                    "item_code": "7169",
                    "item_name": "Índice geral",
                    "hierarchy_level": 0,
                    "parent_item_code": None,
                    "monthly_pct": headline,
                    "weight_pct": 100.0,
                }
            )
            inpc_rows.append(
                {
                    **base_common,
                    "item_code": "7169",
                    "item_name": "Índice geral",
                    "hierarchy_level": 0,
                    "parent_item_code": None,
                    "monthly_pct": round(headline + 0.04, 2),
                    "weight_pct": 100.0,
                }
            )
            for idx, code in enumerate(IPCA_GROUP_CODES, start=1):
                g_row = {
                    **base_common,
                    "item_code": code,
                    "item_name": f"{idx}.Group {code}",
                    "hierarchy_level": 1,
                    "parent_item_code": "7169",
                    "monthly_pct": group_rates[code],
                    "weight_pct": group_weights[code],
                }
                ipca_rows.append(g_row)
                inpc_w = group_weights[code]
                if code == "7170":
                    inpc_w = group_weights[code] + 4.0
                elif code == "7766":
                    inpc_w = max(1.0, group_weights[code] - 4.0)
                inpc_rows.append({**g_row, "weight_pct": inpc_w})

            for s_code, s_name, p_code, s_w in subgroups:
                ipca_rows.append(
                    {
                        **base_common,
                        "item_code": s_code,
                        "item_name": s_name,
                        "hierarchy_level": 2,
                        "parent_item_code": p_code,
                        "monthly_pct": group_rates.get(p_code, 0.3),
                        "weight_pct": s_w,
                    }
                )
            for i_code, i_name, p_code, i_w in level3_items:
                ipca_rows.append(
                    {
                        **base_common,
                        "item_code": i_code,
                        "item_name": i_name,
                        "hierarchy_level": 3,
                        "parent_item_code": p_code,
                        "monthly_pct": 0.45,
                        "weight_pct": i_w,
                    }
                )
            # 4 subitems: 3 positive, 1 negative -> 75.0% diffusion
            for idx, (sub_code, sub_name, p_code, sub_w) in enumerate(subitems):
                ipca_rows.append(
                    {
                        **base_common,
                        "item_code": sub_code,
                        "item_name": sub_name,
                        "hierarchy_level": 4,
                        "parent_item_code": p_code,
                        "monthly_pct": -0.25 if idx == 3 else 0.55,
                        "weight_pct": sub_w,
                    }
                )

    lake.write_table(
        "stg_ibge_ipca",
        pl.DataFrame(ipca_rows).with_columns(pl.col("hierarchy_level").cast(pl.Int32)),
    )
    lake.write_table(
        "stg_ibge_inpc",
        pl.DataFrame(inpc_rows).with_columns(pl.col("hierarchy_level").cast(pl.Int32)),
    )
    lake.write_table("stg_bcb_sgs", pl.DataFrame(sgs_rows))
    lake.write_table("stg_anp_fuels", pl.DataFrame(anp_rows))


def test_build_all_marts_creates_delta_and_duckdb_tables_and_identities(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_synthetic_staging(settings, n_months=16)

    outcomes = build_all_marts(settings)
    assert {o.table_name for o in outcomes} == set(MART_TABLE_NAMES)
    assert all(o.row_count > 0 for o in outcomes)

    marts_lake = DeltaLakeManager(settings.marts_dir)
    assert set(marts_lake.list_tables()) == set(MART_TABLE_NAMES)

    db = DuckDBManager(settings.primary_duckdb_path, read_only=True)
    assert set(db.list_tables()) == set(MART_TABLE_NAMES)

    # 1. Verify accounting decomposition exact reconciliation
    decomp = marts_lake.read_table("mart_shock_decomposition").filter(
        pl.col("hierarchy_level") == 1
    )
    assert float(decomp["residual_pp"].abs().max() or 0.0) <= 0.01

    # 2. Verify diffusion index (3 positive out of 4 = 75.0%)
    diff = marts_lake.read_table("mart_diffusion_index")
    assert diff["diffusion_pct"].unique().to_list() == [pytest.approx(75.0)]
    assert diff["diffusion_3m_ma_pct"].unique().to_list() == [pytest.approx(75.0)]

    # 3. Verify income gap & 12m compounded rates
    gap = marts_lake.read_table("mart_income_gap").filter(pl.col("region_code") == "1").sort(
        "ref_month"
    )
    assert gap.height == 16
    assert gap["gap_low_minus_high_pp"].min() > 0.0  # type: ignore[operator]
    assert gap["low_income_12m_pct"].head(11).null_count() == 11
    assert gap["low_income_12m_pct"].tail(5).null_count() == 0

    # 4. Verify ANP standardized unit and non-leaking MTD
    anp_fact = marts_lake.read_table("fact_anp_weekly")
    assert "R$/13Kg" not in anp_fact["unit"].to_list()
    assert "R$/13kg" in anp_fact["unit"].to_list()

    # 5. Verify structural OLS reconciliation identity
    struct = marts_lake.read_table("mart_structural_shocks").with_columns(
        (pl.col("fitted_pct") + pl.col("idiosyncratic_pp") - pl.col("headline_pct"))
        .abs()
        .alias("err")
    )
    assert struct.height >= 10
    assert float(struct["err"].max() or 0.0) < 1e-9


def test_dim_regional_stratum_weights_uses_official_inpc_per_city() -> None:
    from termometro_inflacao.processing.marts import (
        build_dim_regional_stratum_weights,
        build_mart_income_gap,
    )

    codes = list(IPCA_GROUP_CODES)
    ipca_rows = []
    inpc_rows = []
    for r_code, food_ipca, food_inpc in (("1", 21.0, 25.0), ("3501", 19.0, 23.0)):
        rest_ipca = (100.0 - food_ipca) / (len(codes) - 1)
        rest_inpc = (100.0 - food_inpc) / (len(codes) - 1)
        for c in codes:
            w_ip = food_ipca if c == "7170" else rest_ipca
            w_in = food_inpc if c == "7170" else rest_inpc
            m_pct = 1.5 if c == "7170" else 0.2
            ipca_rows.append(
                {
                    "ref_month": "2026-11",
                    "region_code": r_code,
                    "item_code": c,
                    "monthly_pct": m_pct,
                    "weight_pct": w_ip,
                }
            )
            inpc_rows.append(
                {
                    "ref_month": "2026-11",
                    "region_code": r_code,
                    "item_code": c,
                    "monthly_pct": m_pct,
                    "weight_pct": w_in,
                }
            )
        ipca_rows.append(
            {
                "ref_month": "2026-11",
                "region_code": r_code,
                "item_code": "7169",
                "monthly_pct": 0.5,
                "weight_pct": 100.0,
            }
        )
        inpc_rows.append(
            {
                "ref_month": "2026-11",
                "region_code": r_code,
                "item_code": "7169",
                "monthly_pct": 0.6,
                "weight_pct": 100.0,
            }
        )

    fact_ipca = pl.DataFrame(ipca_rows)
    fact_inpc = pl.DataFrame(inpc_rows)
    dim_w = build_dim_regional_stratum_weights(fact_ipca, fact_inpc)
    assert dim_w.height == 18
    assert set(dim_w["weight_source"].to_list()) == {"ibge_inpc_ipca_official"}

    for r_code, expected_food_inpc in (("1", 25.0), ("3501", 23.0)):
        sub = dim_w.filter(pl.col("region_code") == r_code)
        assert float(sub["inpc_low_weight_pct"].sum()) == pytest.approx(100.0, abs=0.01)
        assert float(sub["ipca_official_weight_pct"].sum()) == pytest.approx(100.0, abs=0.01)
        assert float(sub["high_income_weight_pct"].sum()) == pytest.approx(100.0, abs=0.01)
        food_row = sub.filter(pl.col("item_code") == "7170")
        assert float(food_row["inpc_low_weight_pct"][0]) == pytest.approx(expected_food_inpc)
        assert float(food_row["high_income_weight_pct"][0]) < float(
            food_row["inpc_low_weight_pct"][0]
        )

    gap = build_mart_income_gap(fact_ipca, fact_inpc)
    assert gap.height == 2
    assert float(gap["gap_low_minus_high_pp"].min() or 0.0) > 0.0
