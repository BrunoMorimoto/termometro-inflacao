"""Dagster Software-Defined Asset and Integrity Check for published web snapshot."""

from __future__ import annotations

import hashlib
from pathlib import Path

from dagster import AssetCheckResult, MaterializeResult, asset, asset_check

from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager
from termometro_inflacao.processing.publisher import PublishedManifest, publish_web_snapshot


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


@asset(
    group_name="published",
    deps=[
        "mart_shock_decomposition",
        "mart_diffusion_index",
        "mart_income_gap",
        "mart_structural_shocks",
        "mart_nowcast_outputs",
        "mart_editorial_bulletins",
    ],
    description="Export trimmed ZSTD Parquet files, DuckDB web snapshot, and manifest.",
)
def published_web_snapshot() -> MaterializeResult:
    settings = Settings()
    manifest = publish_web_snapshot(settings, web_public_data_dir=Path("web/public/data"))
    return MaterializeResult(
        metadata={
            "file_count": len(manifest.files),
            "total_size_mb": manifest.total_size_mb,
            "latest_ipca_month": manifest.latest_ipca_month or "",
            "live_nowcast_month": manifest.live_nowcast_month or "",
        }
    )


@asset_check(
    asset=published_web_snapshot,
    description="Verify published manifest SHA-256 checksums, DuckDB snapshot, and payload size.",
)
def check_published_snapshot_integrity() -> AssetCheckResult:
    settings = Settings()
    manifest_path = settings.published_dir / "manifest.json"
    bulletins_path = settings.published_dir / "bulletins.json"
    if not manifest_path.is_file():
        return AssetCheckResult(passed=False, metadata={"error": "Missing manifest.json"})

    manifest = PublishedManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    errors: list[str] = []

    if manifest.total_size_mb > 15.0:
        errors.append(f"Snapshot total_size_mb={manifest.total_size_mb} exceeds 15.0 MB budget.")
    if not bulletins_path.is_file():
        errors.append("Missing data/published/bulletins.json.")
    if not settings.published_duckdb_path.is_file():
        errors.append("Missing termometro_inflacao_web.duckdb.")
    else:
        tables = DuckDBManager(settings.published_duckdb_path, read_only=True).list_tables()
        if "dim_region" not in tables or "mart_nowcast_runs" not in tables:
            errors.append(f"Snapshot DuckDB missing core tables; found {tables}.")

    for entry in manifest.files:
        f_path = settings.published_dir / entry.filename
        if not f_path.is_file():
            errors.append(f"Missing published file '{entry.filename}'.")
            continue
        if _file_sha256(f_path) != entry.sha256:
            errors.append(f"SHA-256 mismatch for '{entry.filename}'.")

    return AssetCheckResult(
        passed=len(errors) == 0,
        metadata={
            "file_count": len(manifest.files),
            "total_size_mb": manifest.total_size_mb,
            "errors": " | ".join(errors),
        },
    )


PUBLISH_ASSETS = [published_web_snapshot]
PUBLISH_ASSET_CHECKS = [check_published_snapshot_integrity]
