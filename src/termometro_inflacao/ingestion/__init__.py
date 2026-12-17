"""Official open-data connectors for IBGE/SIDRA, BCB SGS/Focus, and ANP."""

from __future__ import annotations

from termometro_inflacao.ingestion.anp import ANPFuelConnector, parse_anp_xlsx
from termometro_inflacao.ingestion.base import RawArtifactMetadata, RawStore
from termometro_inflacao.ingestion.bcb import (
    BCB_SGS_SERIES,
    BCBFocusConnector,
    BCBSGSConnector,
    parse_bcb_focus_payload,
    parse_bcb_sgs_payload,
    split_date_windows,
)
from termometro_inflacao.ingestion.ibge import (
    INPC_TABLE_ID,
    IPCA15_TABLE_ID,
    IPCA_TABLE_ID,
    IBGESidraConnector,
    build_item_hierarchy,
    parse_ibge_payload,
)

__all__ = [
    "ANPFuelConnector",
    "BCB_SGS_SERIES",
    "BCBFocusConnector",
    "BCBSGSConnector",
    "IBGESidraConnector",
    "INPC_TABLE_ID",
    "IPCA15_TABLE_ID",
    "IPCA_TABLE_ID",
    "RawArtifactMetadata",
    "RawStore",
    "build_item_hierarchy",
    "parse_anp_xlsx",
    "parse_bcb_focus_payload",
    "parse_bcb_sgs_payload",
    "parse_ibge_payload",
    "split_date_windows",
]
