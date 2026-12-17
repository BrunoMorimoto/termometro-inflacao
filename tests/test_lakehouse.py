"""Unit tests for DeltaLakeManager time travel and Dagster definitions smoke test."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from dagster import Definitions

from termometro_inflacao.orchestration.definitions import defs
from termometro_inflacao.processing import DeltaLakeManager


def test_delta_lake_write_read_and_time_travel(tmp_path: Path) -> None:
    lake = DeltaLakeManager(tmp_path / "staging")
    assert lake.table_exists("stg_ipca") is False
    assert lake.list_tables() == []

    df_v0 = pl.DataFrame(
        {
            "ref_month": ["2026-01", "2026-02"],
            "region_code": ["BR", "BR"],
            "monthly_pct": [0.42, 0.55],
        }
    )
    version_0 = lake.write_table("stg_ipca", df_v0, mode="overwrite")
    assert version_0 == 0
    assert lake.table_exists("stg_ipca") is True
    assert lake.current_version("stg_ipca") == 0
    assert lake.list_tables() == ["stg_ipca"]

    read_latest_v0 = lake.read_table("stg_ipca")
    assert read_latest_v0.to_dicts() == df_v0.to_dicts()

    # Overwrite simulates a historical revision in v1 while preserving v0 for vintage audits
    df_v1 = pl.DataFrame(
        {
            "ref_month": ["2026-01", "2026-02", "2026-03"],
            "region_code": ["BR", "BR", "BR"],
            "monthly_pct": [0.43, 0.55, 0.31],
        }
    )
    version_1 = lake.write_table("stg_ipca", df_v1, mode="overwrite")
    assert version_1 == 1
    assert lake.current_version("stg_ipca") == 1

    assert lake.read_table("stg_ipca", version=0).to_dicts() == df_v0.to_dicts()
    assert lake.read_table("stg_ipca").to_dicts() == df_v1.to_dicts()
    assert lake.read_table("stg_ipca", columns=["ref_month"]).columns == ["ref_month"]


def test_delta_lake_append_and_history(tmp_path: Path) -> None:
    lake = DeltaLakeManager(tmp_path / "marts")
    df_initial = pl.DataFrame({"series_id": [433], "value": [0.42]})
    df_append = pl.DataFrame({"series_id": [433], "value": [0.51]})

    assert lake.write_table("fact_series", df_initial, mode="overwrite") == 0
    assert lake.write_table("fact_series", df_append, mode="append") == 1

    combined = lake.read_table("fact_series")
    assert combined.height == 2
    assert len(lake.history("fact_series")) == 2


@pytest.mark.parametrize(
    "bad_name",
    ["", "../escape", "nested/table", "nested\\table", ".hidden", "bad name"],
)
def test_delta_lake_rejects_unsafe_table_names(tmp_path: Path, bad_name: str) -> None:
    lake = DeltaLakeManager(tmp_path / "staging")
    with pytest.raises(ValueError):
        lake.table_path(bad_name)


def test_delta_lake_missing_table_raises_file_not_found(tmp_path: Path) -> None:
    lake = DeltaLakeManager(tmp_path / "staging")
    with pytest.raises(FileNotFoundError):
        lake.read_table("nonexistent_table")
    with pytest.raises(FileNotFoundError):
        lake.current_version("nonexistent_table")
    with pytest.raises(FileNotFoundError):
        lake.history("nonexistent_table")


def test_dagster_definitions_smoke() -> None:
    assert isinstance(defs, Definitions)
