"""Top-level Dagster definitions registry for termometro-inflacao."""

from __future__ import annotations

from dagster import Definitions

from termometro_inflacao.orchestration.assets import (
    EDITORIAL_ASSET_CHECKS,
    EDITORIAL_ASSETS,
    INGESTION_ASSET_CHECKS,
    INGESTION_ASSETS,
    MARTS_ASSET_CHECKS,
    MARTS_ASSETS,
    NOWCASTING_ASSET_CHECKS,
    NOWCASTING_ASSETS,
    PUBLISH_ASSET_CHECKS,
    PUBLISH_ASSETS,
)

defs = Definitions(
    assets=[
        *INGESTION_ASSETS,
        *MARTS_ASSETS,
        *NOWCASTING_ASSETS,
        *EDITORIAL_ASSETS,
        *PUBLISH_ASSETS,
    ],
    asset_checks=[
        *INGESTION_ASSET_CHECKS,
        *MARTS_ASSET_CHECKS,
        *NOWCASTING_ASSET_CHECKS,
        *EDITORIAL_ASSET_CHECKS,
        *PUBLISH_ASSET_CHECKS,
    ],
)
