"""Bootstrap unit tests for configuration, DuckDB manager, analytics status, and CLI."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest
from typer.testing import CliRunner

from termometro_inflacao import __version__
from termometro_inflacao.analytics import get_project_status
from termometro_inflacao.cli import app
from termometro_inflacao.config import Settings
from termometro_inflacao.processing import DeltaLakeManager, DuckDBManager


def test_package_version() -> None:
    assert __version__ == "0.1.0"


def test_settings_defaults_and_ensure_directories(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    models_dir = tmp_path / "models"
    settings = Settings(data_dir=data_dir, models_dir=models_dir, _env_file=None)

    assert settings.random_seed == 42
    assert settings.dagster_home == Path(".dagster")
    assert settings.llm_provider == "gemini"
    assert settings.llm_model == "gemini-3.5-flash-lite"
    assert settings.duckdb_path == data_dir / "marts" / "termometro_inflacao.duckdb"
    assert settings.is_published_snapshot is False

    settings.ensure_directories()

    for expected_dir in (
        settings.raw_dir,
        settings.staging_dir,
        settings.marts_dir,
        settings.features_dir,
        settings.published_dir,
        settings.models_dir,
    ):
        assert expected_dir.is_dir()


def test_settings_published_snapshot_fallback(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    settings.ensure_directories()

    settings.published_duckdb_path.write_bytes(b"")
    assert settings.duckdb_path == settings.published_duckdb_path
    assert settings.is_published_snapshot is True

    settings.primary_duckdb_path.write_bytes(b"")
    assert settings.duckdb_path == settings.primary_duckdb_path
    assert settings.is_published_snapshot is False


def test_duckdb_manager_lifecycle_and_parameterized_queries(tmp_path: Path) -> None:
    db_path = tmp_path / "marts" / "test.duckdb"
    manager = DuckDBManager(db_path)

    assert manager.table_exists("ipca_series") is False

    manager.execute(
        """
        CREATE TABLE ipca_series (
            ref_month VARCHAR,
            region_code VARCHAR,
            monthly_pct DOUBLE
        )
        """
    )
    assert manager.table_exists("ipca_series") is True
    assert manager.list_tables() == ["ipca_series"]

    manager.execute(
        "INSERT INTO ipca_series (ref_month, region_code, monthly_pct) VALUES (?, ?, ?)",
        ["2026-01", "BR", 0.42],
    )
    rows = manager.fetch_all(
        "SELECT ref_month, monthly_pct FROM ipca_series WHERE region_code = ?",
        ["BR"],
    )
    assert rows == [("2026-01", pytest.approx(0.42))]


def test_get_project_status_counts_parquet_delta_and_tables(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    settings.ensure_directories()
    (settings.staging_dir / "sample.parquet").write_bytes(b"PAR1")

    DeltaLakeManager(settings.staging_dir).write_table(
        "stg_sample",
        pl.DataFrame({"ref_month": ["2026-01"], "value": [0.42]}),
    )

    DuckDBManager(settings.primary_duckdb_path).execute(
        "CREATE TABLE meta_runs (run_id INTEGER)"
    )

    project_status = get_project_status(settings)
    assert project_status.models_dir_exists is True
    assert project_status.duckdb_exists is True
    assert project_status.duckdb_tables == ["meta_runs"]
    staging_layer = next(layer for layer in project_status.layers if layer.name == "staging")
    assert staging_layer.delta_tables == 1
    # Count includes both sample.parquet and the Delta table's underlying parquet file
    assert staging_layer.parquet_files >= 2


def test_cli_init_dirs_and_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "cli_data"
    models_dir = tmp_path / "cli_models"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("MODELS_DIR", str(models_dir))

    runner = CliRunner()
    init_result = runner.invoke(app, ["init-dirs"])
    assert init_result.exit_code == 0
    assert (data_dir / "raw").is_dir()
    assert models_dir.is_dir()

    status_result = runner.invoke(app, ["status"])
    assert status_result.exit_code == 0
    payload = json.loads(status_result.stdout)
    assert payload["data_dir"] == str(data_dir)
    assert payload["models_dir_exists"] is True
    assert len(payload["layers"]) == 5
    assert all(layer["delta_tables"] == 0 for layer in payload["layers"])
