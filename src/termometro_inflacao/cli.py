"""Command-line interface for termometro-inflacao."""

from __future__ import annotations

import json
import logging
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from termometro_inflacao.agents import generate_editorial_bulletins
from termometro_inflacao.analytics.status import get_project_status
from termometro_inflacao.config import Settings
from termometro_inflacao.features import materialize_feat_nowcast_vintage
from termometro_inflacao.logging_config import configure_logging
from termometro_inflacao.mcp import run_mcp_server
from termometro_inflacao.modeling import run_nowcast_pipeline
from termometro_inflacao.orchestration.assets.ingestion import (
    IngestSource,
    StagingIngestOutcome,
    materialize_staging_source,
)
from termometro_inflacao.processing import (
    DeltaLakeManager,
    DuckDBManager,
    build_all_marts,
    publish_web_snapshot,
)

app = typer.Typer(
    name="termometro-inflacao",
    help=(
        "CLI for personalized household inflation, IPCA nowcasting, "
        "and inflation shock decomposition."
    ),
    no_args_is_help=True,
)
logger = logging.getLogger(__name__)


class SourceOption(StrEnum):
    """Supported ingestion source selectors for the CLI."""

    ALL = "all"
    IPCA = "ipca"
    IPCA15 = "ipca15"
    INPC = "inpc"
    BCB_SGS = "bcb-sgs"
    BCB_FOCUS = "bcb-focus"
    ANP = "anp"


_SOURCE_STAGING_TABLES: dict[str, str] = {
    "ipca": "stg_ibge_ipca",
    "ipca15": "stg_ibge_ipca15",
    "inpc": "stg_ibge_inpc",
    "bcb-sgs": "stg_bcb_sgs",
    "bcb-focus": "stg_bcb_focus",
    "anp": "stg_anp_fuels",
}


@app.command("init-dirs")
def init_dirs() -> None:
    """Initialize local Medallion data and model directories idempotently."""
    settings = Settings()
    configure_logging(settings.log_level)
    settings.ensure_directories()
    logger.info("Initialized Medallion directories under %s", settings.data_dir)
    typer.echo(f"Initialized directories under '{settings.data_dir}' and '{settings.models_dir}'.")


@app.command("status")
def status() -> None:
    """Print local Medallion environment and DuckDB status as JSON."""
    settings = Settings()
    configure_logging(settings.log_level)
    project_status = get_project_status(settings)
    typer.echo(project_status.model_dump_json(indent=2))


@app.command("ingest")
def ingest(
    source: Annotated[
        SourceOption,
        typer.Option(
            "--source",
            help="Official data source to ingest into raw + Delta staging.",
        ),
    ] = SourceOption.ALL,
    start_year: Annotated[
        int,
        typer.Option(
            "--start-year",
            min=2013,
            help="First calendar year to ingest.",
        ),
    ] = 2020,
    force_refresh: Annotated[
        bool,
        typer.Option(
            "--force-refresh",
            help="Bypass cached closed raw artifacts and re-download from official sources.",
        ),
    ] = False,
    continue_on_error: Annotated[
        bool,
        typer.Option(
            "--continue-on-error/--fail-fast",
            help="If an upstream source fails and a prior Delta staging table exists, reuse it.",
        ),
    ] = False,
) -> None:
    """Ingest official open data into `data/raw` and validated Delta `staging` tables."""
    settings = Settings()
    configure_logging(settings.log_level)

    targets: list[IngestSource] = (
        ["ipca", "ipca15", "inpc", "bcb-sgs", "bcb-focus", "anp"]
        if source == SourceOption.ALL
        else [source.value]  # type: ignore[list-item]
    )
    staging_lake = DeltaLakeManager(settings.staging_dir)
    outcomes: list[StagingIngestOutcome] = []
    for target in targets:
        logger.info(
            "Starting staging ingestion for source '%s' (start_year=%d)",
            target,
            start_year,
        )
        try:
            outcomes.append(
                materialize_staging_source(
                    source=target,
                    settings=settings,
                    start_year=start_year,
                    force_refresh=force_refresh,
                )
            )
        except Exception as exc:
            table_name = _SOURCE_STAGING_TABLES[target]
            if continue_on_error and staging_lake.table_exists(table_name):
                logger.warning(
                    "Ingestion failed for '%s' (%s); reusing existing Delta table '%s'.",
                    target,
                    exc,
                    table_name,
                )
                cached_df = staging_lake.read_table(table_name)
                outcomes.append(
                    StagingIngestOutcome(
                        source=target,
                        table_name=table_name,
                        row_count=cached_df.height,
                        delta_version=staging_lake.current_version(table_name),
                        validation_passed=True,
                        min_period=None,
                        max_period=None,
                        errors=[f"stale_fallback_used: {exc}"],
                    )
                )
            else:
                raise

    typer.echo(json.dumps([item.model_dump() for item in outcomes], indent=2))


@app.command("build-marts")
def build_marts() -> None:
    """Build all analytical Delta marts and synchronize DuckDB tables."""
    settings = Settings()
    configure_logging(settings.log_level)
    outcomes = build_all_marts(settings)
    typer.echo(json.dumps([item.model_dump() for item in outcomes], indent=2))


@app.command("run-nowcast")
def run_nowcast(
    min_train_months: Annotated[
        int,
        typer.Option(
            "--min-train-months",
            min=12,
            help="Initial expanding training window before first out-of-time step.",
        ),
    ] = 24,
    conformal_window: Annotated[
        int,
        typer.Option(
            "--conformal-window",
            min=10,
            help="Rolling residual window for conformal prediction intervals.",
        ),
    ] = 24,
) -> None:
    """Build `feat_nowcast_vintage` and run U-MIDAS + MinTrace + Conformal nowcasting."""
    settings = Settings()
    configure_logging(settings.log_level)
    materialize_feat_nowcast_vintage(settings)
    outcome = run_nowcast_pipeline(
        settings=settings,
        min_train_months=min_train_months,
        conformal_window=conformal_window,
    )
    from termometro_inflacao.modeling.regional_nowcast import run_regional_nowcast_pipeline

    reg_outcome = run_regional_nowcast_pipeline(
        settings=settings,
        min_train_months=min(18, min_train_months),
        conformal_window=conformal_window,
    )
    payload = outcome.model_dump()
    payload["regional"] = reg_outcome.model_dump()
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))


@app.command("generate-bulletins")
def generate_bulletins(
    region_code: Annotated[
        str,
        typer.Option("--region-code", help="IBGE region code for the editorial bulletin."),
    ] = "1",
    all_regions: Annotated[
        bool,
        typer.Option(
            "--all-regions/--single-region",
            help="Generate verified citizen bulletins for all IBGE regions in `dim_region`.",
        ),
    ] = False,
    writer_mode: Annotated[
        str,
        typer.Option(
            "--writer-mode",
            help="Writer backend: 'auto', 'deterministic', 'gemini', or 'openai'.",
        ),
    ] = "auto",
) -> None:
    """Run the LangGraph batch editorial workflow and publish verified bulletins."""
    settings = Settings()
    configure_logging(settings.log_level)
    region_codes: list[str] | None = None
    if all_regions:
        db = DuckDBManager(settings.duckdb_path, read_only=True)
        rows = db.fetch_all(
            "SELECT region_code FROM dim_region ORDER BY is_headline_brazil DESC, region_name ASC"
        )
        region_codes = [str(r[0]) for r in rows]
    outcome = generate_editorial_bulletins(
        settings=settings,
        region_code=region_code,
        writer_mode=writer_mode,
        region_codes=region_codes,
    )
    typer.echo(outcome.model_dump_json(indent=2))


@app.command("serve-api")
def serve_api(
    host: Annotated[
        str, typer.Option("--host", help="Bind host for FastAPI server.")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535, help="Port number.")] = 8000,
) -> None:
    """Serve the decoupled FastAPI REST API via Uvicorn."""
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run("termometro_inflacao.api.app:app", host=host, port=port, reload=False)


@app.command("serve-mcp")
def serve_mcp() -> None:
    """Start the FastMCP stdio server exposing verified inflation analytics tools."""
    settings = Settings()
    configure_logging(settings.log_level)
    run_mcp_server(settings)


@app.command("publish-snapshot")
def publish_snapshot(
    sync_web_public: Annotated[
        bool,
        typer.Option(
            "--sync-web-public/--no-sync-web-public",
            help="Copy exported Parquet, manifest, and bulletins into web/public/data.",
        ),
    ] = True,
) -> None:
    """Export trimmed Parquet tables and DuckDB snapshot for DuckDB-WASM web deployment."""
    settings = Settings()
    configure_logging(settings.log_level)
    web_dir = Path("web/public/data") if sync_web_public else None
    manifest = publish_web_snapshot(settings, web_public_data_dir=web_dir)
    typer.echo(manifest.model_dump_json(indent=2))
