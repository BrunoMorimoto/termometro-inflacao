"""Command-line interface for termometro-inflacao."""

from __future__ import annotations

import logging

import typer

from termometro_inflacao.analytics.status import get_project_status
from termometro_inflacao.config import Settings
from termometro_inflacao.logging_config import configure_logging

app = typer.Typer(
    name="termometro-inflacao",
    help=(
        "CLI for personalized household inflation, IPCA nowcasting, "
        "and inflation shock decomposition."
    ),
    no_args_is_help=True,
)
logger = logging.getLogger(__name__)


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
