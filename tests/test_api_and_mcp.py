"""Offline integration tests for FastAPI REST endpoints and FastMCP tool server."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from pathlib import Path

import polars as pl
from fastapi.testclient import TestClient

from termometro_inflacao.agents import generate_editorial_bulletins
from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES
from termometro_inflacao.api import create_app
from termometro_inflacao.config import Settings
from termometro_inflacao.mcp import create_mcp_server
from termometro_inflacao.processing import DeltaLakeManager, build_all_marts
from termometro_inflacao.processing.marts import persist_mart_tables


def _seed_full_local_store(settings: Settings) -> None:
    """Seed staging + marts + nowcast marts + editorial bulletins in `tmp_path`."""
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
    ipca_rows, inpc_rows, sgs_rows, anp_rows = [], [], [], []
    for m_idx in range(16):
        year, month = 2025 + (m_idx // 12), (m_idx % 12) + 1
        ref_month = f"{year:04d}-{month:02d}"
        m_date = date(year, month, 1)
        sgs_rows.extend(
            [
                {
                    "series_id": 1,
                    "series_name": "usd_brl_ptax_sell",
                    "ref_date": m_date.isoformat(),
                    "value": 5.0 + 0.05 * m_idx + (0.08 if m_idx % 3 == 0 else -0.02),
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
                    "value": 100.0 + 0.35 * m_idx + (0.45 if m_idx % 2 == 0 else -0.15),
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
                "avg_price_brl": 5.8 + 0.04 * m_idx + (0.1 if m_idx % 4 == 1 else -0.02),
                "std_price_brl": 0.2,
                "min_price_brl": 5.0,
                "max_price_brl": 6.8,
                "sample_count": 4000,
                "vintage_date": "2026-12-15",
            }
        )
        wave = 0.05 * (m_idx % 5)
        rates = {c: 0.3 + 0.02 * i + wave for i, c in enumerate(IPCA_GROUP_CODES)}
        rates["7170"] = 0.85 + wave
        headline = round(sum(group_weights[c] * rates[c] / 100.0 for c in IPCA_GROUP_CODES), 2)
        base = {
            "ref_month": ref_month,
            "region_code": "1",
            "region_name": "Brasil",
            "region_level": "N1",
            "ytd_pct": headline,
            "yoy_12m_pct": headline * 12,
            "vintage_date": "2026-12-15",
        }
        head = {
            **base,
            "item_code": "7169",
            "item_name": "Índice geral",
            "hierarchy_level": 0,
            "parent_item_code": None,
            "monthly_pct": headline,
            "weight_pct": 100.0,
        }
        ipca_rows.append(head)
        inpc_rows.append(head)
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
        ipca_rows.extend(
            [
                {
                    **base,
                    "item_code": "7171",
                    "item_name": "11.Alimentação no domicílio",
                    "hierarchy_level": 2,
                    "parent_item_code": "7170",
                    "monthly_pct": rates["7170"],
                    "weight_pct": 14.0,
                },
                {
                    **base,
                    "item_code": "7447",
                    "item_name": "2101.Aluguel e taxas",
                    "hierarchy_level": 3,
                    "parent_item_code": "7445",
                    "monthly_pct": 0.4,
                    "weight_pct": 5.0,
                },
                {
                    **base,
                    "item_code": "7484",
                    "item_name": "2202.Energia elétrica residencial",
                    "hierarchy_level": 3,
                    "parent_item_code": "7445",
                    "monthly_pct": 0.3,
                    "weight_pct": 4.0,
                },
                {
                    **base,
                    "item_code": "7656",
                    "item_name": "5104.Combustíveis (veículos)",
                    "hierarchy_level": 3,
                    "parent_item_code": "7625",
                    "monthly_pct": 0.5,
                    "weight_pct": 6.0,
                },
                {
                    **base,
                    "item_code": "7173",
                    "item_name": "1101002.Arroz",
                    "hierarchy_level": 4,
                    "parent_item_code": "7171",
                    "monthly_pct": 0.6,
                    "weight_pct": 1.5,
                },
            ]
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
    build_all_marts(settings)

    persist_mart_tables(
        settings,
        {
            "mart_nowcast_runs": pl.DataFrame(
                {
                    "run_id": ["run_1"],
                    "target_ref_month": ["2026-05"],
                    "as_of_date": ["2026-05-15"],
                    "is_live": [True],
                    "model_name": ["hierarchical_mintrace"],
                    "point_forecast_pct": [0.55],
                    "lower_80_pct": [0.40],
                    "upper_80_pct": [0.70],
                    "lower_95_pct": [0.30],
                    "upper_95_pct": [0.80],
                    "focus_median_pct": [0.50],
                    "focus_std_pct": [0.08],
                    "realized_pct": [None],
                    "abs_error_pp": [None],
                },
                schema={
                    "run_id": pl.Utf8(),
                    "target_ref_month": pl.Utf8(),
                    "as_of_date": pl.Utf8(),
                    "is_live": pl.Boolean(),
                    "model_name": pl.Utf8(),
                    "point_forecast_pct": pl.Float64(),
                    "lower_80_pct": pl.Float64(),
                    "upper_80_pct": pl.Float64(),
                    "lower_95_pct": pl.Float64(),
                    "upper_95_pct": pl.Float64(),
                    "focus_median_pct": pl.Float64(),
                    "focus_std_pct": pl.Float64(),
                    "realized_pct": pl.Float64(),
                    "abs_error_pp": pl.Float64(),
                },
            ),
            "mart_nowcast_group_forecasts": pl.DataFrame(
                [
                    {
                        "run_id": "run_1",
                        "target_ref_month": "2026-05",
                        "as_of_date": "2026-05-15",
                        "is_live": True,
                        "group_code": c,
                        "group_name": f"Group {c}",
                        "prior_weight_pct": 11.1,
                        "base_contrib_pp": 0.06,
                        "reconciled_contrib_pp": 0.15 if c == "7170" else 0.05,
                        "implied_monthly_pct": 0.6,
                        "realized_contrib_pp": None,
                    }
                    for c in IPCA_GROUP_CODES
                ],
                schema={
                    "run_id": pl.Utf8(),
                    "target_ref_month": pl.Utf8(),
                    "as_of_date": pl.Utf8(),
                    "is_live": pl.Boolean(),
                    "group_code": pl.Utf8(),
                    "group_name": pl.Utf8(),
                    "prior_weight_pct": pl.Float64(),
                    "base_contrib_pp": pl.Float64(),
                    "reconciled_contrib_pp": pl.Float64(),
                    "implied_monthly_pct": pl.Float64(),
                    "realized_contrib_pp": pl.Float64(),
                },
            ),
            "mart_nowcast_metrics": pl.DataFrame(
                {
                    "run_id": ["run_1"],
                    "model_name": ["hierarchical_mintrace"],
                    "n_eval_months": [12],
                    "rmse_pp": [0.11],
                    "mae_pp": [0.08],
                    "directional_accuracy_pct": [91.7],
                    "coverage_80_pct": [83.3],
                    "coverage_95_pct": [95.0],
                    "avg_width_80_pp": [0.30],
                    "avg_width_95_pp": [0.50],
                    "skill_vs_focus_pct": [5.0],
                }
            ),
        },
    )
    generate_editorial_bulletins(settings, region_code="1", writer_mode="deterministic")


def test_fastapi_endpoints_and_validation_errors(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_full_local_store(settings)

    client = TestClient(create_app(settings))

    assert client.get("/health").status_code == 200
    assert len(client.get("/api/v1/regions").json()) == 1
    assert len(client.get("/api/v1/profiles").json()) == 6

    personal = client.post(
        "/api/v1/personal-inflation",
        json={"region_code": "1", "profile_id": "low_income_pof", "horizon_months": 12},
    )
    assert personal.status_code == 200
    assert personal.json()["region_code"] == "1"

    sim = client.post(
        "/api/v1/simulate-shock",
        json={"region_code": "1", "monthly_budget_brl": 5000.0, "fuel_shock_pct": 10.0},
    )
    assert sim.status_code == 200
    assert sim.json()["total_impact_pp"] > 0.0

    assert client.get("/api/v1/income-gap").status_code == 200
    assert client.get("/api/v1/decomposition").status_code == 200
    assert client.get("/api/v1/diffusion").status_code == 200
    assert client.get("/api/v1/structural-shocks").status_code == 200
    assert client.get("/api/v1/nowcast").status_code == 200

    bulletins = client.get("/api/v1/bulletins").json()
    assert len(bulletins) == 2

    # Error handling: 404 unknown region, 400 invalid layer, 422 pydantic validation
    assert (
        client.post("/api/v1/personal-inflation", json={"region_code": "99999"}).status_code == 404
    )
    assert client.get("/api/v1/bulletins?audience_layer=invalid").status_code == 400
    assert (
        client.post("/api/v1/simulate-shock", json={"monthly_budget_brl": -10}).status_code == 422
    )


def test_fastmcp_server_tools_register_and_execute(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_full_local_store(settings)

    server = create_mcp_server(settings)
    tools = asyncio.run(server.list_tools())
    tool_names = {t.name for t in tools}
    assert tool_names == {
        "calculate_personal_inflation_tool",
        "simulate_pocket_shock_tool",
        "get_shock_decomposition_tool",
        "get_nowcast_summary_tool",
        "get_latest_bulletins_tool",
    }

    p_res = asyncio.run(
        server.call_tool(
            "calculate_personal_inflation_tool",
            {"region_code": "1", "profile_id": "low_income_pof", "horizon_months": 6},
        )
    )
    assert p_res.structured_content["region_code"] == "1"

    s_res = asyncio.run(
        server.call_tool(
            "simulate_pocket_shock_tool",
            {"region_code": "1", "monthly_budget_brl": 4000.0, "fuel_shock_pct": 10.0},
        )
    )
    assert s_res.structured_content["total_monthly_cost_brl"] > 0.0

    d_res = asyncio.run(server.call_tool("get_shock_decomposition_tool", {"region_code": "1"}))
    assert d_res.structured_content["region_code"] == "1"

    n_res = asyncio.run(server.call_tool("get_nowcast_summary_tool", {}))
    assert n_res.structured_content["point_forecast_pct"] == 0.55

    b_res = asyncio.run(
        server.call_tool("get_latest_bulletins_tool", {"audience_layer": "citizen"})
    )
    assert b_res.structured_content["result"][0]["audience_layer"] == "citizen"
