"""Offline unit tests for published web Parquet + DuckDB snapshot exporter."""

from __future__ import annotations

import hashlib
from pathlib import Path

import polars as pl

from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES
from termometro_inflacao.config import Settings
from termometro_inflacao.processing import (
    DuckDBManager,
    compare_published_parquets,
    publish_web_snapshot,
)
from termometro_inflacao.processing.marts import persist_mart_tables


def _seed_primary_duckdb(settings: Settings) -> None:
    settings.ensure_directories()
    dim_region = pl.DataFrame(
        {
            "region_code": ["1"],
            "region_name": ["Brasil"],
            "region_level": ["N1"],
            "ibge_area_type": ["brazil_headline"],
            "uf_code": ["BR"],
            "is_headline_brazil": [True],
        }
    )
    dim_item = pl.DataFrame(
        {
            "item_code": ["7169"],
            "item_name": ["Índice geral"],
            "hierarchy_level": [0],
            "group_code": ["7169"],
            "group_name": ["Índice geral"],
            "parent_item_code": [None],
            "monitorado_flag": [False],
            "analytical_category": ["headline"],
        },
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
    )
    fact_rows = [
        {
            "ref_month": "2026-11",
            "region_code": "1",
            "item_code": "7169",
            "monthly_pct": 0.36,
            "weight_pct": 100.0,
            "ytd_pct": 4.2,
            "yoy_12m_pct": 4.8,
        },
        *[
            {
                "ref_month": "2026-11",
                "region_code": "1",
                "item_code": code,
                "monthly_pct": 0.36,
                "weight_pct": 100.0 / len(IPCA_GROUP_CODES),
                "ytd_pct": 4.2,
                "yoy_12m_pct": 4.8,
            }
            for code in IPCA_GROUP_CODES
        ],
        # Unused subitem should be filtered out of fact_ipca_groups.parquet
        {
            "ref_month": "2026-11",
            "region_code": "1",
            "item_code": "999999",
            "monthly_pct": 0.1,
            "weight_pct": 0.2,
            "ytd_pct": 1.0,
            "yoy_12m_pct": 1.2,
        },
    ]
    decomp_rows = [
        {
            "ref_month": m,
            "region_code": "1",
            "item_code": "7173" if lvl == 4 else "7170",
            "item_name": "Item",
            "hierarchy_level": lvl,
            "group_code": "7170",
            "group_name": "1.Alimentação e bebidas",
            "analytical_category": "food_at_home",
            "monitorado_flag": False,
            "weight_pct": 10.0,
            "monthly_pct": 0.4,
            "contribution_pp": 0.04,
            "headline_pct": 0.36,
            "level_sum_pp": 0.36,
            "residual_pp": 0.0,
        }
        for m in ("2026-08", "2026-09", "2026-10", "2026-11")
        for lvl in (1, 4)
    ]
    persist_mart_tables(
        settings,
        {
            "dim_region": dim_region,
            "dim_item": dim_item,
            "fact_ipca_monthly": pl.DataFrame(fact_rows),
            "mart_shock_decomposition": pl.DataFrame(decomp_rows),
            "mart_diffusion_index": pl.DataFrame(
                {"ref_month": ["2026-11"], "region_code": ["1"], "diffusion_pct": [58.0]}
            ),
            "mart_income_gap": pl.DataFrame(
                {
                    "ref_month": ["2026-11"],
                    "region_code": ["1"],
                    "low_income_pct": [0.5],
                    "high_income_pct": [0.2],
                }
            ),
            "mart_structural_shocks": pl.DataFrame(
                {"ref_month": ["2026-10"], "headline_pct": [0.14], "fitted_pct": [0.2]}
            ),
            "mart_nowcast_runs": pl.DataFrame(
                {
                    "run_id": ["r1"],
                    "target_ref_month": ["2026-12"],
                    "as_of_date": ["2026-12-16"],
                    "is_live": [True],
                    "model_name": ["hierarchical_mintrace"],
                    "point_forecast_pct": [0.78],
                }
            ),
            "mart_nowcast_group_forecasts": pl.DataFrame(
                {
                    "run_id": ["r1"],
                    "target_ref_month": ["2026-12"],
                    "group_code": ["7170"],
                    "reconciled_contrib_pp": [0.34],
                }
            ),
            "mart_nowcast_metrics": pl.DataFrame(
                {"run_id": ["r1"], "model_name": ["hierarchical_mintrace"], "rmse_pp": [0.118]}
            ),
            "mart_editorial_bulletins": pl.DataFrame(
                {"bulletin_id": ["b1"], "audience_layer": ["citizen"], "summary_md": ["ok"]}
            ),
        },
    )
    (settings.published_dir / "bulletins.json").write_text("[]", encoding="utf-8")


def test_publish_web_snapshot_creates_parquets_manifest_and_duckdb(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_primary_duckdb(settings)
    web_public = tmp_path / "web_public"

    manifest = publish_web_snapshot(settings, web_public_data_dir=web_public)
    assert len(manifest.files) == 9
    assert manifest.latest_ipca_month == "2026-11"
    assert manifest.live_nowcast_month == "2026-12"
    assert manifest.as_of_date == "2026-12-16"

    # Verify SHA-256 and web_public copy
    for entry in manifest.files:
        pub_file = settings.published_dir / entry.filename
        sync_file = web_public / entry.filename
        assert pub_file.is_file()
        assert sync_file.is_file()
        assert hashlib.sha256(pub_file.read_bytes()).hexdigest() == entry.sha256

    assert (web_public / "manifest.json").is_file()
    assert (web_public / "bulletins.json").is_file()
    assert (web_public / "profiles.json").is_file()

    # Level-4 decomposition trimmed to latest 3 months (09, 10, 11) + all 4 months at level 1
    decomp_pub = pl.read_parquet(settings.published_dir / "mart_shock_decomposition.parquet")
    assert decomp_pub.filter(pl.col("hierarchy_level") == 4).height == 3
    assert decomp_pub.filter(pl.col("hierarchy_level") == 1).height == 4

    # Unused item 999999 excluded from fact_ipca_groups
    fact_pub = pl.read_parquet(settings.published_dir / "fact_ipca_groups.parquet")
    assert "999999" not in fact_pub["item_code"].to_list()

    # Published DuckDB fallback works when primary DuckDB is removed
    settings.primary_duckdb_path.unlink()
    assert settings.is_published_snapshot is True
    snap_db = DuckDBManager(settings.duckdb_path, read_only=True)
    assert "dim_region" in snap_db.list_tables()
    assert "mart_editorial_bulletins" in snap_db.list_tables()


def test_compare_published_parquets_ignores_volatile_metadata_and_detects_real_changes(
    tmp_path: Path,
) -> None:
    import io

    def _to_bytes(df: pl.DataFrame) -> bytes:
        buf = io.BytesIO()
        df.write_parquet(buf, compression="zstd")
        return buf.getvalue()

    base_runs = pl.DataFrame(
        {
            "run_id": ["run_old"],
            "target_ref_month": ["2026-12"],
            "as_of_date": ["2026-12-20"],
            "model_name": ["hierarchical_mintrace"],
            "point_forecast_pct": [0.7582],
        }
    )
    old_map = {"mart_nowcast_runs.parquet": _to_bytes(base_runs)}

    new_dir = tmp_path / "published"
    new_dir.mkdir(parents=True, exist_ok=True)

    # 1. Only volatile columns (run_id, as_of_date) and tiny 1e-12 float jitter changed
    volatile_only = pl.DataFrame(
        {
            "run_id": ["run_new"],
            "target_ref_month": ["2026-12"],
            "as_of_date": ["2026-12-21"],
            "model_name": ["hierarchical_mintrace"],
            "point_forecast_pct": [0.7582 + 1e-12],
        }
    )
    volatile_only.write_parquet(new_dir / "mart_nowcast_runs.parquet", compression="zstd")
    changed, files = compare_published_parquets(old_map, new_dir)
    assert changed is False
    assert files == []

    # 2. Real economic change triggers regeneration
    real_change = volatile_only.with_columns(pl.lit(0.7610).alias("point_forecast_pct"))
    real_change.write_parquet(new_dir / "mart_nowcast_runs.parquet", compression="zstd")
    changed, files = compare_published_parquets(old_map, new_dir)
    assert changed is True
    assert files == ["mart_nowcast_runs.parquet"]

    # 3. Added Parquet file triggers regeneration
    volatile_only.write_parquet(new_dir / "mart_nowcast_runs.parquet", compression="zstd")
    pl.DataFrame({"region_code": ["1"]}).write_parquet(new_dir / "extra.parquet")
    changed, files = compare_published_parquets(old_map, new_dir)
    assert changed is True
    assert files == ["extra.parquet"]

    # 4. Removed Parquet file triggers regeneration
    (new_dir / "extra.parquet").unlink()
    (new_dir / "mart_nowcast_runs.parquet").unlink()
    changed, files = compare_published_parquets(old_map, new_dir)
    assert changed is True
    assert files == ["mart_nowcast_runs.parquet"]
