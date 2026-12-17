"""Vintage-hygienic feature store builders for inflation nowcasting."""

from __future__ import annotations

from termometro_inflacao.features.nowcast_vintage import (
    FEAT_NOWCAST_SCHEMA,
    build_feat_nowcast_vintage,
    ibc_release_date,
    ipca_release_date,
    materialize_feat_nowcast_vintage,
    month_end_date,
    next_ref_month,
    shift_ref_month,
)

__all__ = [
    "FEAT_NOWCAST_SCHEMA",
    "build_feat_nowcast_vintage",
    "ibc_release_date",
    "ipca_release_date",
    "materialize_feat_nowcast_vintage",
    "month_end_date",
    "next_ref_month",
    "shift_ref_month",
]
