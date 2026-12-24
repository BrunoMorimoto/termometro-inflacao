"""Staging normalization, Delta Lake lakehouse, Pandera contracts, DuckDB, and marts."""

from __future__ import annotations

from termometro_inflacao.processing.contracts import (
    ContractValidationResult,
    validate_anp_fuels_staging,
    validate_bcb_focus_staging,
    validate_bcb_sgs_staging,
    validate_ibge_staging,
)
from termometro_inflacao.processing.database import DuckDBManager
from termometro_inflacao.processing.lakehouse import DeltaLakeManager
from termometro_inflacao.processing.marts import (
    MART_TABLE_NAMES,
    MartBuildOutcome,
    build_all_marts,
)
from termometro_inflacao.processing.publisher import (
    PublishedFileEntry,
    PublishedManifest,
    compare_published_parquets,
    detect_git_published_changes,
    publish_web_snapshot,
)

__all__ = [
    "ContractValidationResult",
    "DeltaLakeManager",
    "DuckDBManager",
    "MART_TABLE_NAMES",
    "MartBuildOutcome",
    "PublishedFileEntry",
    "PublishedManifest",
    "build_all_marts",
    "compare_published_parquets",
    "detect_git_published_changes",
    "publish_web_snapshot",
    "validate_anp_fuels_staging",
    "validate_bcb_focus_staging",
    "validate_bcb_sgs_staging",
    "validate_ibge_staging",
]
