"""Unit tests for RawStore SHA-256 manifests and Dagster asset/check orchestration."""

from __future__ import annotations

import hashlib
from pathlib import Path

import polars as pl
import pytest

from termometro_inflacao.config import Settings
from termometro_inflacao.ingestion.base import RawStore
from termometro_inflacao.orchestration.assets import (
    check_editorial_bulletins_fact_checked,
    check_feat_nowcast_vintage_no_leakage,
    check_mart_diffusion_bounds,
    check_mart_shock_decomposition_identity,
    check_mart_structural_reconciliation,
    check_marts_duckdb_tables,
    check_nowcast_conformal_bounds,
    check_nowcast_hierarchical_coherence,
    check_published_snapshot_integrity,
    check_stg_anp_fuels_contract,
    check_stg_bcb_focus_contract,
    check_stg_bcb_sgs_contract,
    check_stg_ibge_inpc_contract,
    check_stg_ibge_ipca15_contract,
    check_stg_ibge_ipca_contract,
)
from termometro_inflacao.orchestration.definitions import defs
from termometro_inflacao.processing import DeltaLakeManager, publish_web_snapshot
from termometro_inflacao.processing.marts import persist_mart_tables


def test_raw_store_sha256_roundtrip_and_safety(tmp_path: Path) -> None:
    store = RawStore(tmp_path / "raw")
    payload = b'{"ok": true}'
    expected_sha = hashlib.sha256(payload).hexdigest()

    assert store.has_artifact("ibge_ipca", "period_202601", "json") is False

    meta = store.save_bytes(
        source="ibge_ipca",
        dataset="table_7060",
        artifact_key="period_202601",
        ext="json",
        content=payload,
        url="https://servicodados.ibge.gov.br/api/v3/agregados/7060",
        http_status=200,
        vintage_date="2026-02-10",
    )
    assert meta.sha256 == expected_sha
    assert meta.content_bytes == len(payload)
    assert store.has_artifact("ibge_ipca", "period_202601", "json") is True
    assert store.read_bytes("ibge_ipca", "period_202601", "json") == payload
    assert store.read_metadata("ibge_ipca", "period_202601").sha256 == expected_sha

    with pytest.raises(ValueError):
        store.artifact_path("../escape", "key", "json")
    with pytest.raises(ValueError):
        store.artifact_path("ibge_ipca", "bad/key", "json")


def test_dagster_definitions_registers_all_staging_marts_and_nowcast_assets() -> None:
    asset_keys = {key.to_user_string() for key in defs.resolve_all_asset_keys()}
    assert asset_keys == {
        "stg_ibge_ipca",
        "stg_ibge_ipca15",
        "stg_ibge_inpc",
        "stg_bcb_sgs",
        "stg_bcb_focus",
        "stg_anp_fuels",
        "marts_core_dimensions_facts",
        "mart_shock_decomposition",
        "mart_diffusion_index",
        "mart_income_gap",
        "mart_structural_shocks",
        "feat_nowcast_vintage",
        "mart_nowcast_outputs",
        "mart_editorial_bulletins",
        "published_web_snapshot",
    }
    check_keys = {key.name for key in defs.resolve_asset_graph().asset_check_keys}
    assert check_keys == {
        "check_stg_ibge_ipca_contract",
        "check_stg_ibge_ipca15_contract",
        "check_stg_ibge_inpc_contract",
        "check_stg_bcb_sgs_contract",
        "check_stg_bcb_focus_contract",
        "check_stg_anp_fuels_contract",
        "check_mart_shock_decomposition_identity",
        "check_mart_diffusion_bounds",
        "check_mart_structural_reconciliation",
        "check_marts_duckdb_tables",
        "check_feat_nowcast_vintage_no_leakage",
        "check_nowcast_hierarchical_coherence",
        "check_nowcast_conformal_bounds",
        "check_editorial_bulletins_fact_checked",
        "check_published_snapshot_integrity",
    }


def _make_valid_ibge_df() -> pl.DataFrame:
    group_codes = ["7170", "7445", "7486", "7558", "7625", "7660", "7712", "7766", "7786"]
    weights = [20.0, 15.0, 5.0, 5.0, 20.0, 12.0, 10.0, 8.0, 5.0]
    rows = [
        {
            "ref_month": "2026-01",
            "region_code": "1",
            "region_name": "Brasil",
            "region_level": "N1",
            "item_code": "7169",
            "item_name": "Índice geral",
            "hierarchy_level": 0,
            "parent_item_code": None,
            "monthly_pct": 0.42,
            "ytd_pct": 0.42,
            "yoy_12m_pct": 4.2,
            "weight_pct": 100.0,
            "vintage_date": "2026-02-10",
        }
    ]
    for idx, (code, w) in enumerate(zip(group_codes, weights, strict=True), start=1):
        rows.append(
            {
                "ref_month": "2026-01",
                "region_code": "1",
                "region_name": "Brasil",
                "region_level": "N1",
                "item_code": code,
                "item_name": f"{idx}.Group {idx}",
                "hierarchy_level": 1,
                "parent_item_code": "7169",
                "monthly_pct": 0.42,
                "ytd_pct": 0.42,
                "yoy_12m_pct": 4.2,
                "weight_pct": w,
                "vintage_date": "2026-02-10",
            }
        )
    return pl.DataFrame(rows).with_columns(pl.col("hierarchy_level").cast(pl.Int32))


def test_dagster_staging_asset_checks_pass_on_valid_delta_tables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    lake = DeltaLakeManager(data_dir / "staging")

    ibge_df = _make_valid_ibge_df()
    lake.write_table("stg_ibge_ipca", ibge_df)
    lake.write_table("stg_ibge_ipca15", ibge_df)
    lake.write_table("stg_ibge_inpc", ibge_df)
    lake.write_table(
        "stg_bcb_sgs",
        pl.DataFrame(
            {
                "series_id": [433],
                "series_name": ["ipca_monthly_pct"],
                "ref_date": ["2026-01-01"],
                "value": [0.42],
                "frequency": ["M"],
                "vintage_date": ["2026-02-10"],
            }
        ),
    )
    lake.write_table(
        "stg_bcb_focus",
        pl.DataFrame(
            {
                "indicator": ["IPCA"],
                "ref_month": ["2026-02"],
                "report_date": ["2026-02-06"],
                "calc_base": [0],
                "median": [0.51],
                "mean": [0.50],
                "std_dev": [0.09],
                "min_val": [0.30],
                "max_val": [0.75],
                "respondents": [105],
                "vintage_date": ["2026-02-10"],
            }
        ).with_columns(pl.col("calc_base").cast(pl.Int32)),
    )
    lake.write_table(
        "stg_anp_fuels",
        pl.DataFrame(
            {
                "week_start": ["2026-02-01"],
                "week_end": ["2026-02-07"],
                "scope_level": ["BR"],
                "region_code": ["1"],
                "state_uf": ["BR"],
                "product": ["GASOLINA COMUM"],
                "unit": ["R$/l"],
                "avg_price_brl": [6.15],
                "std_price_brl": [0.32],
                "min_price_brl": [5.29],
                "max_price_brl": [7.20],
                "sample_count": [4500],
                "vintage_date": ["2026-02-10"],
            }
        ),
    )

    assert check_stg_ibge_ipca_contract().passed is True
    assert check_stg_ibge_ipca15_contract().passed is True
    assert check_stg_ibge_inpc_contract().passed is True
    assert check_stg_bcb_sgs_contract().passed is True
    assert check_stg_bcb_focus_contract().passed is True
    assert check_stg_anp_fuels_contract().passed is True


def test_dagster_marts_and_nowcasting_asset_checks_pass(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    settings = Settings(data_dir=data_dir, models_dir=tmp_path / "models")

    tables = {
        "dim_region": pl.DataFrame(
            {
                "region_code": ["1"],
                "region_name": ["Brasil"],
                "region_level": ["N1"],
                "ibge_area_type": ["brazil_headline"],
                "uf_code": ["BR"],
                "is_headline_brazil": [True],
            }
        ),
        "dim_item": pl.DataFrame({"item_code": ["7169"]}),
        "dim_regional_stratum_weights": pl.DataFrame(
            {
                "ref_month": ["2026-11"],
                "region_code": ["1"],
                "item_code": ["7170"],
                "inpc_low_weight_pct": [24.7],
                "ipca_official_weight_pct": [21.7],
                "high_income_weight_pct": [19.5],
                "weight_source": ["ibge_inpc_ipca_official"],
            }
        ),
        "fact_ipca_monthly": pl.DataFrame(
            {
                "ref_month": ["2026-11"],
                "region_code": ["1"],
                "item_code": ["7169"],
                "monthly_pct": [0.36],
                "weight_pct": [100.0],
            }
        ),
        "fact_inpc_monthly": pl.DataFrame({"ref_month": ["2026-11"]}),
        "fact_macro_daily": pl.DataFrame({"ref_date": ["2026-11-01"]}),
        "fact_anp_weekly": pl.DataFrame({"week_end": ["2026-11-07"]}),
        "mart_shock_decomposition": pl.DataFrame(
            {
                "ref_month": ["2026-11"],
                "region_code": ["1"],
                "hierarchy_level": [1],
                "item_code": ["7170"],
                "residual_pp": [0.002],
            }
        ),
        "mart_diffusion_index": pl.DataFrame(
            {
                "ref_month": ["2026-11"],
                "region_code": ["1"],
                "total_subitems": [377],
                "diffusion_pct": [54.5],
            }
        ),
        "mart_income_gap": pl.DataFrame(
            {"ref_month": ["2026-11"], "region_code": ["1"], "low_income_pct": [0.5]}
        ),
        "mart_structural_shocks": pl.DataFrame(
            {
                "ref_month": ["2026-10"],
                "headline_pct": [0.42],
                "fitted_pct": [0.39],
                "idiosyncratic_pp": [0.03],
            }
        ),
        "mart_nowcast_runs": pl.DataFrame(
            {
                "target_ref_month": ["2026-12"],
                "as_of_date": ["2026-12-15"],
                "is_live": [True],
                "model_name": ["hierarchical_mintrace"],
                "point_forecast_pct": [0.55],
                "lower_80_pct": [0.40],
                "upper_80_pct": [0.70],
                "lower_95_pct": [0.30],
                "upper_95_pct": [0.80],
            }
        ),
        "mart_nowcast_group_forecasts": pl.DataFrame(
            {
                "target_ref_month": ["2026-12", "2026-12"],
                "group_code": ["7170", "7625"],
                "reconciled_contrib_pp": [0.30, 0.25],
            }
        ),
        "mart_nowcast_metrics": pl.DataFrame(
            {"model_name": ["hierarchical_mintrace"], "rmse_pp": [0.12]}
        ),
    }
    persist_mart_tables(settings, tables)

    DeltaLakeManager(settings.features_dir).write_table(
        "feat_nowcast_vintage",
        pl.DataFrame(
            {
                "target_ref_month": ["2026-12"],
                "as_of_date": ["2026-12-15"],
                "max_source_date_used": ["2026-12-12"],
            }
        ),
    )

    assert check_mart_shock_decomposition_identity().passed is True
    assert check_mart_diffusion_bounds().passed is True
    assert check_mart_structural_reconciliation().passed is True
    assert check_marts_duckdb_tables().passed is True
    assert check_feat_nowcast_vintage_no_leakage().passed is True
    assert check_nowcast_hierarchical_coherence().passed is True
    assert check_nowcast_conformal_bounds().passed is True

    editorial_df = pl.DataFrame(
        [
            {
                "bulletin_id": "b1",
                "ref_month": "2026-11",
                "target_nowcast_month": "2026-12",
                "as_of_date": "2026-12-15",
                "region_code": "1",
                "audience_layer": "citizen",
                "title": "Citizen",
                "summary_md": "IPCA 0,42% e previsão 0,55%.",
                "cited_metrics_json": '{"headline_pct": 0.42, "nowcast_point_pct": 0.55}',
                "fact_check_passed": True,
                "revision_count": 1,
                "used_fallback": False,
                "writer_mode": "deterministic",
                "created_at_utc": "2026-12-15T00:00:00Z",
            },
            {
                "bulletin_id": "b2",
                "ref_month": "2026-11",
                "target_nowcast_month": "2026-12",
                "as_of_date": "2026-12-15",
                "region_code": "1",
                "audience_layer": "technical",
                "title": "Tech",
                "summary_md": "IPCA 0,42%, resíduo 0,002 p.p., difusão 54,50%, nowcast 0,55%.",
                "cited_metrics_json": (
                    '{"headline_pct": 0.42, "residual_pp": 0.002, '
                    '"diffusion_pct": 54.5, "nowcast_point_pct": 0.55}'
                ),
                "fact_check_passed": True,
                "revision_count": 1,
                "used_fallback": False,
                "writer_mode": "deterministic",
                "created_at_utc": "2026-12-15T00:00:00Z",
            },
        ]
    )
    persist_mart_tables(settings, {"mart_editorial_bulletins": editorial_df})
    assert check_editorial_bulletins_fact_checked().passed is True

    (settings.published_dir / "bulletins.json").write_text("[]", encoding="utf-8")
    publish_web_snapshot(settings)
    assert check_published_snapshot_integrity().passed is True


def test_check_editorial_bulletins_falls_back_to_published_json_when_delta_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    data_dir = tmp_path / "data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    published_dir = data_dir / "published"
    published_dir.mkdir(parents=True, exist_ok=True)

    # 1. Neither Delta table nor published bulletins.json exists
    missing_res = check_editorial_bulletins_fact_checked()
    assert missing_res.passed is False

    # 2. Valid published bulletins.json with no Delta table (clean runner when data_changed=false)
    valid_bulletins = [
        {
            "bulletin_id": "b1",
            "region_code": "1",
            "audience_layer": "citizen",
            "summary_md": "IPCA 0,42% e previsão 0,55%.",
            "cited_metrics": {"headline_pct": 0.42, "nowcast_point_pct": 0.55},
            "fact_check_passed": True,
        },
        {
            "bulletin_id": "b2",
            "region_code": "1",
            "audience_layer": "technical",
            "summary_md": "IPCA 0,42%, resíduo 0,002 p.p., difusão 54,50%, nowcast 0,55%.",
            "cited_metrics": {
                "headline_pct": 0.42,
                "residual_pp": 0.002,
                "diffusion_pct": 54.5,
                "nowcast_point_pct": 0.55,
            },
            "fact_check_passed": True,
        },
    ]
    bulletins_path = published_dir / "bulletins.json"
    bulletins_path.write_text(json.dumps(valid_bulletins, ensure_ascii=False), encoding="utf-8")

    ok_res = check_editorial_bulletins_fact_checked()
    assert ok_res.passed is True
    assert ok_res.metadata["source"].value == "published_json"
    assert ok_res.metadata["bulletin_count"].value == 2

    # 3. Tampered published bulletins.json fails fact-check verification
    tampered = list(valid_bulletins)
    tampered[0] = {
        **valid_bulletins[0],
        "summary_md": "IPCA 0,42% e previsão 0,55%. Número inventado: 9,99%.",
    }
    bulletins_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")

    bad_res = check_editorial_bulletins_fact_checked()
    assert bad_res.passed is False
