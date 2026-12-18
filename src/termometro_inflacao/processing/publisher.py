"""Published read-only Parquet + DuckDB snapshot exporter for DuckDB-WASM web deployment."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
from pydantic import BaseModel

from termometro_inflacao.analytics.profiles import export_profiles_catalog
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager

logger = logging.getLogger(__name__)

_VALID_TABLE_RE = re.compile(r"^[a-z][a-z0-9_]*$")

_WEB_FACT_ITEM_CODES = (
    "7169",
    "7170",
    "7445",
    "7486",
    "7558",
    "7625",
    "7660",
    "7712",
    "7766",
    "7786",
    "7171",
    "7447",
    "7480",
    "7484",
    "7656",
)


class PublishedFileEntry(BaseModel):
    """Metadata and SHA-256 digest for one published Parquet artifact."""

    filename: str
    row_count: int
    size_bytes: int
    sha256: str


class PublishedManifest(BaseModel):
    """Published snapshot manifest consumed by integrity checks and the web UI."""

    published_at_utc: str
    latest_ipca_month: str | None
    live_nowcast_month: str | None
    as_of_date: str | None
    total_size_mb: float
    files: list[PublishedFileEntry]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _query_polars(db: DuckDBManager, sql: str) -> pl.DataFrame:
    with db.connect() as conn:
        return conn.sql(sql).pl()


def publish_web_snapshot(
    settings: Settings,
    web_public_data_dir: Path | None = None,
) -> PublishedManifest:
    """Export compact ZSTD Parquet tables, trimmed DuckDB snapshot, and manifest.json."""
    settings.ensure_directories()
    if not settings.primary_duckdb_path.exists():
        raise FileNotFoundError(
            f"Primary DuckDB not found at '{settings.primary_duckdb_path}'. "
            "Run build-marts, run-nowcast, and generate-bulletins first."
        )

    src_db = DuckDBManager(settings.primary_duckdb_path, read_only=True)
    item_codes_sql = ", ".join(f"'{code}'" for code in _WEB_FACT_ITEM_CODES)

    export_queries: dict[str, str] = {
        "dim_region": "SELECT * FROM dim_region ORDER BY is_headline_brazil DESC, region_name ASC",
        "fact_ipca_groups": (
            f"SELECT * FROM fact_ipca_monthly WHERE item_code IN ({item_codes_sql}) "
            "ORDER BY ref_month ASC, region_code ASC, item_code ASC"
        ),
        "mart_shock_decomposition": (
            "WITH latest_months AS ("
            "  SELECT DISTINCT ref_month FROM mart_shock_decomposition "
            "  ORDER BY ref_month DESC LIMIT 3"
            ") "
            "SELECT * FROM mart_shock_decomposition "
            "WHERE hierarchy_level IN (1, 3) "
            "   OR (hierarchy_level = 4 AND ref_month IN (SELECT ref_month FROM latest_months)) "
            "ORDER BY ref_month ASC, region_code ASC, hierarchy_level ASC, item_code ASC"
        ),
        "mart_diffusion_index": (
            "SELECT * FROM mart_diffusion_index ORDER BY ref_month ASC, region_code ASC"
        ),
        "mart_income_gap": (
            "SELECT * FROM mart_income_gap ORDER BY ref_month ASC, region_code ASC"
        ),
        "mart_structural_shocks": (
            "SELECT * FROM mart_structural_shocks ORDER BY ref_month ASC"
        ),
        "mart_nowcast_runs": (
            "SELECT * FROM mart_nowcast_runs ORDER BY target_ref_month ASC, model_name ASC"
        ),
        "mart_nowcast_group_forecasts": (
            "SELECT * FROM mart_nowcast_group_forecasts "
            "ORDER BY target_ref_month ASC, group_code ASC"
        ),
        "mart_nowcast_metrics": "SELECT * FROM mart_nowcast_metrics ORDER BY rmse_pp ASC",
    }

    optional_queries: dict[str, str] = {
        "dim_regional_stratum_weights": (
            "SELECT * FROM dim_regional_stratum_weights ORDER BY region_code ASC, item_code ASC"
        ),
        "mart_nowcast_regional": (
            "SELECT * FROM mart_nowcast_regional ORDER BY region_code ASC, target_ref_month ASC"
        ),
        "mart_nowcast_regional_metrics": (
            "SELECT * FROM mart_nowcast_regional_metrics "
            "ORDER BY has_ipca15 DESC, rmse_pp ASC"
        ),
    }
    for opt_name, opt_sql in optional_queries.items():
        if src_db.table_exists(opt_name):
            export_queries[opt_name] = opt_sql

    exported_frames: dict[str, pl.DataFrame] = {}
    file_entries: list[PublishedFileEntry] = []
    total_bytes = 0

    for name, sql in export_queries.items():
        if not _VALID_TABLE_RE.fullmatch(name):
            raise ValueError(f"Unsafe published table name '{name}'.")
        df = _query_polars(src_db, sql)
        exported_frames[name] = df
        out_path = settings.published_dir / f"{name}.parquet"
        df.write_parquet(out_path, compression="zstd")
        size_bytes = out_path.stat().st_size
        total_bytes += size_bytes
        file_entries.append(
            PublishedFileEntry(
                filename=out_path.name,
                row_count=df.height,
                size_bytes=size_bytes,
                sha256=_sha256_file(out_path),
            )
        )
        logger.info(
            "Published '%s' (%d rows, %.1f KB)",
            out_path.name,
            df.height,
            size_bytes / 1024,
        )

    # Also build trimmed read-only DuckDB snapshot compatible with Settings.is_published_snapshot
    duckdb_tables: dict[str, pl.DataFrame] = dict(exported_frames)
    duckdb_tables["fact_ipca_monthly"] = exported_frames["fact_ipca_groups"]
    for extra_table in ("dim_item", "mart_editorial_bulletins"):
        if src_db.table_exists(extra_table):
            duckdb_tables[extra_table] = _query_polars(src_db, f"SELECT * FROM {extra_table}")

    if settings.published_duckdb_path.exists():
        settings.published_duckdb_path.unlink()
    wal_path = Path(f"{settings.published_duckdb_path}.wal")
    if wal_path.exists():
        wal_path.unlink()

    web_db = DuckDBManager(settings.published_duckdb_path)
    with web_db.connect() as conn:
        for t_name, t_df in duckdb_tables.items():
            if not _VALID_TABLE_RE.fullmatch(t_name):
                raise ValueError(f"Unsafe DuckDB snapshot table '{t_name}'.")
            conn.register("_tmp_pub_arrow", t_df.to_arrow())
            try:
                conn.execute(f"CREATE OR REPLACE TABLE {t_name} AS SELECT * FROM _tmp_pub_arrow")
            finally:
                conn.unregister("_tmp_pub_arrow")

    fact_df = exported_frames["fact_ipca_groups"]
    runs_df = exported_frames["mart_nowcast_runs"]
    latest_ipca = str(fact_df["ref_month"].max()) if fact_df.height > 0 else None
    live_rows = runs_df.filter(pl.col("is_live")) if runs_df.height > 0 else pl.DataFrame()
    if live_rows.height > 0:
        live_month = str(live_rows["target_ref_month"].max())
        as_of = str(live_rows["as_of_date"].max())
    elif runs_df.height > 0:
        live_month = str(runs_df["target_ref_month"].max())
        as_of = str(runs_df["as_of_date"].max())
    else:
        live_month = None
        as_of = None

    manifest = PublishedManifest(
        published_at_utc=datetime.now(UTC).isoformat(),
        latest_ipca_month=latest_ipca,
        live_nowcast_month=live_month,
        as_of_date=as_of,
        total_size_mb=round(total_bytes / (1024 * 1024), 4),
        files=file_entries,
    )
    manifest_path = settings.published_dir / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    profiles_path = settings.published_dir / "profiles.json"
    profiles_path.write_text(
        json.dumps(export_profiles_catalog(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    if web_public_data_dir is not None:
        web_public_data_dir.mkdir(parents=True, exist_ok=True)
        for entry in file_entries:
            shutil.copy2(
                settings.published_dir / entry.filename,
                web_public_data_dir / entry.filename,
            )
        shutil.copy2(manifest_path, web_public_data_dir / "manifest.json")
        shutil.copy2(profiles_path, web_public_data_dir / "profiles.json")
        bulletins_src = settings.published_dir / "bulletins.json"
        if bulletins_src.is_file():
            shutil.copy2(bulletins_src, web_public_data_dir / "bulletins.json")
        logger.info("Synced published web assets to '%s'", web_public_data_dir)

    return manifest
