"""Offline unit tests for personalized inflation, pocket shock simulator, and decomposition."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from termometro_inflacao.analytics import (
    HOUSEHOLD_PROFILES,
    IPCA_GROUP_CODES,
    calculate_personal_inflation,
    get_diffusion_series,
    get_income_gap_series,
    get_shock_decomposition,
    get_structural_shocks,
    simulate_pocket_shock,
)
from termometro_inflacao.config import Settings
from termometro_inflacao.processing import DeltaLakeManager, DuckDBManager, build_all_marts


def _seed_analytics_staging(settings: Settings, n_months: int = 16) -> None:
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
    items_l2 = [
        ("7171", "11.Alimentação no domicílio", "7170", 13.0),
        ("7446", "21.Encargos e manutenção", "7445", 10.0),
        ("7479", "22.Combustíveis e energia", "7445", 5.0),
        ("7626", "51.Transportes", "7625", 20.0),
    ]
    items_l3 = [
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

    ipca_rows, inpc_rows, sgs_rows, anp_rows = [], [], [], []
    for m_idx in range(n_months):
        year, month = 2024 + (m_idx // 12), (m_idx % 12) + 1
        ref_month = f"{year:04d}-{month:02d}"
        m_date = date(year, month, 1)
        sgs_rows.extend(
            [
                {
                    "series_id": 1,
                    "series_name": "usd_brl_ptax_sell",
                    "ref_date": m_date.isoformat(),
                    "value": 5.0 + 0.04 * m_idx + (0.07 if m_idx % 3 == 0 else -0.02),
                    "frequency": "D",
                    "vintage_date": "2026-12-15",
                },
                {
                    "series_id": 432,
                    "series_name": "selic_target_pct_aa",
                    "ref_date": m_date.isoformat(),
                    "value": 10.5 + 0.25 * (m_idx // 3),
                    "frequency": "D",
                    "vintage_date": "2026-12-15",
                },
                {
                    "series_id": 24363,
                    "series_name": "ibc_br_sa_index",
                    "ref_date": m_date.isoformat(),
                    "value": 100.0 + 0.35 * m_idx + (0.4 if m_idx % 2 == 0 else -0.15),
                    "frequency": "M",
                    "vintage_date": "2026-12-15",
                },
            ]
        )
        anp_rows.append(
            {
                "week_start": m_date.isoformat(),
                "week_end": (m_date + timedelta(days=6)).isoformat(),
                "scope_level": "BR",
                "region_code": "1",
                "state_uf": "BR",
                "product": "GASOLINA COMUM",
                "unit": "R$/l",
                "avg_price_brl": 5.6 + 0.05 * m_idx + (0.1 if m_idx % 4 == 1 else -0.03),
                "std_price_brl": 0.2,
                "min_price_brl": 5.0,
                "max_price_brl": 6.8,
                "sample_count": 4000,
                "vintage_date": "2026-12-15",
            }
        )
        for r_code, r_name, r_level in [("1", "Brasil", "N1"), ("3501", "São Paulo - SP", "N7")]:
            shift = 0.05 if r_code == "3501" else 0.0
            month_wave = 0.06 * (m_idx % 5) - 0.02 * (m_idx % 3)
            rates = {c: 0.3 + 0.02 * i + month_wave + shift for i, c in enumerate(IPCA_GROUP_CODES)}
            rates["7170"] = 0.90 + month_wave + shift
            rates["7766"] = 0.10 + shift
            headline = round(sum(group_weights[c] * rates[c] / 100.0 for c in IPCA_GROUP_CODES), 2)
            base = {
                "ref_month": ref_month,
                "region_code": r_code,
                "region_name": r_name,
                "region_level": r_level,
                "ytd_pct": headline,
                "yoy_12m_pct": headline * 12,
                "vintage_date": "2026-12-15",
            }
            head_row = {
                **base,
                "item_code": "7169",
                "item_name": "Índice geral",
                "hierarchy_level": 0,
                "parent_item_code": None,
                "monthly_pct": headline,
                "weight_pct": 100.0,
            }
            ipca_rows.append(head_row)
            inpc_rows.append(head_row)
            for idx, c in enumerate(IPCA_GROUP_CODES, start=1):
                row = {
                    **base,
                    "item_code": c,
                    "item_name": f"{idx}.Group {c}",
                    "hierarchy_level": 1,
                    "parent_item_code": "7169",
                    "monthly_pct": rates[c],
                    "weight_pct": group_weights[c],
                }
                ipca_rows.append(row)
                inpc_rows.append(row)
            for code, name, parent, w in items_l2:
                ipca_rows.append(
                    {
                        **base,
                        "item_code": code,
                        "item_name": name,
                        "hierarchy_level": 2,
                        "parent_item_code": parent,
                        "monthly_pct": 0.4,
                        "weight_pct": w,
                    }
                )
            for code, name, parent, w in items_l3:
                ipca_rows.append(
                    {
                        **base,
                        "item_code": code,
                        "item_name": name,
                        "hierarchy_level": 3,
                        "parent_item_code": parent,
                        "monthly_pct": 0.45,
                        "weight_pct": w,
                    }
                )
            for idx, (code, name, parent, w) in enumerate(subitems):
                ipca_rows.append(
                    {
                        **base,
                        "item_code": code,
                        "item_name": name,
                        "hierarchy_level": 4,
                        "parent_item_code": parent,
                        "monthly_pct": -0.25 if idx == 3 else 0.55,
                        "weight_pct": w,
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


def test_household_profiles_weights_sum_to_100() -> None:
    for profile_id, profile in HOUSEHOLD_PROFILES.items():
        if profile.group_weights is None:
            assert profile_id == "official_ipca"
            continue
        assert set(profile.group_weights.keys()) == set(IPCA_GROUP_CODES)
        assert sum(profile.group_weights.values()) == pytest.approx(100.0, abs=1e-6)


def test_personal_inflation_and_pocket_shock_simulator(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_analytics_staging(settings, n_months=16)
    build_all_marts(settings)
    db = DuckDBManager(settings.primary_duckdb_path, read_only=True)

    res = calculate_personal_inflation(
        db=db,
        region_code="3501",
        profile_id="low_income_pof",
        horizon_months=12,
        monthly_budget_brl=4000.0,
    )
    assert res.region_code == "3501"
    assert res.is_headline_brazil is False
    assert "16 áreas metropolitanas" in res.geographic_scope_disclosure
    assert res.horizon_months == 12
    assert res.cumulative_personal_pct > res.cumulative_regional_official_pct
    assert res.monthly_budget_impact_brl == pytest.approx(
        4000.0 * res.cumulative_personal_pct / 100.0, abs=0.05
    )

    custom_res = calculate_personal_inflation(
        db=db,
        region_code="1",
        custom_weights={"7170": 1.0, "7445": 1.0},
        horizon_months=6,
    )
    assert custom_res.is_headline_brazil is True
    assert custom_res.applied_weights_pct["7170"] == pytest.approx(50.0)
    assert custom_res.applied_weights_pct["7445"] == pytest.approx(50.0)
    assert custom_res.applied_weights_pct["7625"] == pytest.approx(0.0)

    sim = simulate_pocket_shock(
        db=db,
        region_code="1",
        profile_id="official_ipca",
        monthly_budget_brl=5000.0,
        fuel_shock_pct=10.0,
        energy_shock_pct=5.0,
    )
    fuel_ch = next(c for c in sim.channels if c.channel == "fuels")
    assert fuel_ch.impact_pp == pytest.approx(0.77, abs=1e-4)
    assert fuel_ch.monthly_cost_brl == pytest.approx(38.50, abs=0.02)
    assert sim.total_annual_cost_brl == pytest.approx(sim.total_monthly_cost_brl * 12.0, abs=0.2)

    with pytest.raises(ValueError):
        calculate_personal_inflation(db=db, region_code="999999")
    with pytest.raises(ValueError):
        calculate_personal_inflation(db=db, custom_weights={"7170": -5.0})
    with pytest.raises(ValueError):
        simulate_pocket_shock(db=db, monthly_budget_brl=0.0)


def test_decomposition_diffusion_income_gap_and_structural_services(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_analytics_staging(settings, n_months=16)
    build_all_marts(settings)
    db = DuckDBManager(settings.primary_duckdb_path, read_only=True)

    decomp = get_shock_decomposition(db=db, region_code="1", hierarchy_level=1, top_n=5)
    assert len(decomp.items) == 9
    assert decomp.explained_sum_pp + decomp.residual_pp == pytest.approx(
        decomp.headline_pct, abs=1e-5
    )
    assert len(decomp.top_upward_contributors) == 5

    decomp_l3 = get_shock_decomposition(db=db, region_code="1", hierarchy_level=3, top_n=5)
    assert decomp_l3.free_vs_administered.administered_pp > 0.0

    diffusion = get_diffusion_series(db=db, region_code="1", last_n_months=12)
    assert len(diffusion.points) == 12
    assert diffusion.points[-1].diffusion_pct == pytest.approx(75.0)

    gap = get_income_gap_series(db=db, region_code="1", last_n_months=12)
    assert len(gap.points) == 12
    assert gap.points[-1].gap_12m_pp is not None

    struct = get_structural_shocks(db=db, last_n_months=10)
    assert len(struct.points) == 10
    assert struct.n_obs >= 10
    for pt in struct.points:
        assert pt.fitted_pct + pt.idiosyncratic_pp == pytest.approx(pt.headline_pct, abs=1e-3)
