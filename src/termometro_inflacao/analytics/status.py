"""Decoupled environment and Medallion layer status inspection service."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager


class LayerStatus(BaseModel):
    """Status summary for a single Medallion directory."""

    name: str
    path: str
    exists: bool
    parquet_files: int
    delta_tables: int


class ProjectStatus(BaseModel):
    """Structured status snapshot of the local Medallion environment."""

    data_dir: str
    models_dir: str
    models_dir_exists: bool
    duckdb_path: str
    duckdb_exists: bool
    is_published_snapshot: bool
    duckdb_tables: list[str]
    layers: list[LayerStatus]


def _count_parquet_files(directory: Path) -> int:
    if not directory.exists():
        return 0
    return sum(1 for _ in directory.rglob("*.parquet"))


def _count_delta_tables(directory: Path) -> int:
    if not directory.exists():
        return 0
    return sum(
        1
        for entry in directory.iterdir()
        if entry.is_dir() and (entry / "_delta_log").is_dir()
    )


def get_project_status(settings: Settings) -> ProjectStatus:
    """Inspect local Medallion layers, Delta tables, Parquet artifacts, and DuckDB tables."""
    layer_mapping = (
        ("raw", settings.raw_dir),
        ("staging", settings.staging_dir),
        ("marts", settings.marts_dir),
        ("features", settings.features_dir),
        ("published", settings.published_dir),
    )
    layers = [
        LayerStatus(
            name=name,
            path=str(path),
            exists=path.exists(),
            parquet_files=_count_parquet_files(path),
            delta_tables=_count_delta_tables(path),
        )
        for name, path in layer_mapping
    ]

    active_db = settings.duckdb_path
    duckdb_exists = active_db.exists()
    duckdb_tables = (
        DuckDBManager(active_db, read_only=True).list_tables() if duckdb_exists else []
    )

    return ProjectStatus(
        data_dir=str(settings.data_dir),
        models_dir=str(settings.models_dir),
        models_dir_exists=settings.models_dir.exists(),
        duckdb_path=str(active_db),
        duckdb_exists=duckdb_exists,
        is_published_snapshot=settings.is_published_snapshot,
        duckdb_tables=duckdb_tables,
        layers=layers,
    )
