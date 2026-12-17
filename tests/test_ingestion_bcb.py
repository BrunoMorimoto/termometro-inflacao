"""Offline unit tests for BCB SGS & Olinda Focus connectors and Pandera contracts."""

from __future__ import annotations

from datetime import date

import polars as pl

from termometro_inflacao.ingestion.bcb import (
    parse_bcb_focus_payload,
    parse_bcb_sgs_payload,
    split_date_windows,
)
from termometro_inflacao.processing.contracts import (
    validate_bcb_focus_staging,
    validate_bcb_sgs_staging,
)


def test_split_date_windows_respects_max_years_and_leap_days() -> None:
    windows = split_date_windows(date(2016, 2, 29), date(2026, 3, 15), max_years=5)
    assert len(windows) == 3
    assert windows[0][0] == date(2016, 2, 29)
    assert windows[-1][1] == date(2026, 3, 15)
    for idx in range(1, len(windows)):
        assert (windows[idx][0] - windows[idx - 1][1]).days == 1


def test_parse_and_validate_bcb_sgs_payload() -> None:
    records = [
        {"data": "01/01/2026", "valor": "0.16"},
        {"data": "01/02/2026", "valor": "1.31"},
        {"data": "01/03/2026", "valor": ""},
    ]
    df = parse_bcb_sgs_payload(
        records=records,
        series_id=433,
        series_name="ipca_monthly_pct",
        frequency="M",
        vintage_date="2026-04-01",
    )
    assert df.height == 2
    assert df["ref_date"].to_list() == ["2026-01-01", "2026-02-01"]

    ok = validate_bcb_sgs_staging(df)
    assert ok.passed is True

    # Future observation after vintage_date must fail vintage hygiene check
    leaked = df.with_columns(pl.lit("2026-01-15").alias("vintage_date"))
    fail = validate_bcb_sgs_staging(leaked)
    assert fail.passed is False
    assert fail.details["future_rows"] == 1


def test_parse_and_validate_bcb_focus_payload() -> None:
    records = [
        {
            "Indicador": "IPCA",
            "Data": "2026-03-06",
            "DataReferencia": "03/2026",
            "Media": 0.44,
            "Mediana": 0.45,
            "DesvioPadrao": 0.08,
            "Minimo": 0.25,
            "Maximo": 0.65,
            "numeroRespondentes": 110,
            "baseCalculo": 0,
        },
        {
            "Indicador": "IPCA",
            "Data": "2026-03-06",
            "DataReferencia": "03/2026",
            "Media": 0.46,
            "Mediana": 0.47,
            "DesvioPadrao": 0.06,
            "Minimo": 0.30,
            "Maximo": 0.61,
            "numeroRespondentes": 42,
            "baseCalculo": 1,
        },
        {
            "Indicador": "IPCA",
            "Data": "2026-03-06",
            "DataReferencia": "invalid",
            "baseCalculo": 0,
        },
    ]
    df = parse_bcb_focus_payload(records, vintage_date="2026-03-07")
    assert df.height == 2
    assert df["ref_month"].to_list() == ["2026-03", "2026-03"]
    assert df["calc_base"].to_list() == [0, 1]

    ok = validate_bcb_focus_staging(df)
    assert ok.passed is True

    leaked = df.with_columns(pl.lit("2026-03-01").alias("vintage_date"))
    fail = validate_bcb_focus_staging(leaked)
    assert fail.passed is False
    assert fail.details["future_rows"] == 2
