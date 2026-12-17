"""Banco Central do Brasil (BCB SGS & Olinda Focus) connectors."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import polars as pl

from termometro_inflacao.config import Settings
from termometro_inflacao.ingestion.base import RawStore, build_http_client, fetch_with_retry

logger = logging.getLogger(__name__)

BCB_SGS_URL_TEMPLATE = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_id}/dados"
BCB_FOCUS_URL = (
    "https://olinda.bcb.gov.br/olinda/servico/Expectativas/versao/v1/odata/"
    "ExpectativaMercadoMensais"
)

BCB_SGS_SERIES: dict[int, tuple[str, str]] = {
    433: ("ipca_monthly_pct", "M"),
    11428: ("ipca_free_prices_pct", "M"),
    4449: ("ipca_administered_prices_pct", "M"),
    11427: ("ipca_core_ex0_pct", "M"),
    16122: ("ipca_core_dp_pct", "M"),
    28751: ("ipca_core_ex_fe_pct", "M"),
    1: ("usd_brl_ptax_sell", "D"),
    432: ("selic_target_pct_aa", "D"),
    24363: ("ibc_br_sa_index", "M"),
}

BCB_SGS_SCHEMA: dict[str, pl.DataType] = {
    "series_id": pl.Int64(),
    "series_name": pl.Utf8(),
    "ref_date": pl.Utf8(),
    "value": pl.Float64(),
    "frequency": pl.Utf8(),
    "vintage_date": pl.Utf8(),
}

BCB_FOCUS_SCHEMA: dict[str, pl.DataType] = {
    "indicator": pl.Utf8(),
    "ref_month": pl.Utf8(),
    "report_date": pl.Utf8(),
    "calc_base": pl.Int32(),
    "median": pl.Float64(),
    "mean": pl.Float64(),
    "std_dev": pl.Float64(),
    "min_val": pl.Float64(),
    "max_val": pl.Float64(),
    "respondents": pl.Int64(),
    "vintage_date": pl.Utf8(),
}

_FOCUS_REF_MONTH_RE = re.compile(r"^(\d{2})/(\d{4})$")


def split_date_windows(
    start_date: date,
    end_date: date,
    max_years: int = 5,
) -> list[tuple[date, date]]:
    """Split a date range into inclusive chunks of at most `max_years` years."""
    if start_date > end_date:
        raise ValueError(f"start_date ({start_date}) must be <= end_date ({end_date}).")

    windows: list[tuple[date, date]] = []
    cursor = start_date
    while cursor <= end_date:
        try:
            candidate_end = date(cursor.year + max_years, cursor.month, cursor.day) - timedelta(
                days=1
            )
        except ValueError:
            # Handle Feb 29 leap day gracefully
            candidate_end = date(cursor.year + max_years, cursor.month, 28)
        win_end = min(candidate_end, end_date)
        windows.append((cursor, win_end))
        cursor = win_end + timedelta(days=1)
    return windows


def parse_bcb_sgs_payload(
    records: list[dict[str, Any]],
    series_id: int,
    series_name: str,
    frequency: str,
    vintage_date: str,
) -> pl.DataFrame:
    """Parse BCB SGS JSON records into canonical staging rows."""
    rows: list[dict[str, Any]] = []
    for rec in records:
        raw_date = str(rec.get("data", "")).strip()
        raw_val = rec.get("valor")
        if not raw_date or raw_val is None or str(raw_val).strip() == "":
            continue
        parsed_date = datetime.strptime(raw_date, "%d/%m/%Y").date().isoformat()
        rows.append(
            {
                "series_id": int(series_id),
                "series_name": series_name,
                "ref_date": parsed_date,
                "value": float(str(raw_val).replace(",", ".")),
                "frequency": frequency,
                "vintage_date": vintage_date,
            }
        )

    if not rows:
        return pl.DataFrame(schema=BCB_SGS_SCHEMA)
    return pl.DataFrame(rows, schema=BCB_SGS_SCHEMA)


def _to_optional_float(value: Any) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    return float(value)


def _to_optional_int(value: Any) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    return int(value)


def parse_bcb_focus_payload(
    records: list[dict[str, Any]],
    vintage_date: str,
) -> pl.DataFrame:
    """Parse BCB Olinda Focus `ExpectativaMercadoMensais` records into canonical rows."""
    rows: list[dict[str, Any]] = []
    for rec in records:
        raw_ref = str(rec.get("DataReferencia", "")).strip()
        match = _FOCUS_REF_MONTH_RE.fullmatch(raw_ref)
        if not match:
            continue
        ref_month = f"{match.group(2)}-{match.group(1)}"
        report_date = str(rec.get("Data", "")).strip()[:10]
        if len(report_date) != 10:
            continue

        rows.append(
            {
                "indicator": str(rec.get("Indicador", "")).strip(),
                "ref_month": ref_month,
                "report_date": report_date,
                "calc_base": int(rec["baseCalculo"]),
                "median": _to_optional_float(rec.get("Mediana")),
                "mean": _to_optional_float(rec.get("Media")),
                "std_dev": _to_optional_float(rec.get("DesvioPadrao")),
                "min_val": _to_optional_float(rec.get("Minimo")),
                "max_val": _to_optional_float(rec.get("Maximo")),
                "respondents": _to_optional_int(rec.get("numeroRespondentes")),
                "vintage_date": vintage_date,
            }
        )

    if not rows:
        return pl.DataFrame(schema=BCB_FOCUS_SCHEMA)
    return pl.DataFrame(rows, schema=BCB_FOCUS_SCHEMA)


class BCBSGSConnector:
    """Ingest BCB SGS macro series with automatic date window chunking."""

    SOURCE_NAME = "bcb_sgs"

    def __init__(self, settings: Settings, raw_store: RawStore) -> None:
        self.settings = settings
        self.raw_store = raw_store

    def ingest_all(
        self,
        start_year: int = 2015,
        force_refresh: bool = False,
        series_catalog: dict[int, tuple[str, str]] | None = None,
    ) -> pl.DataFrame:
        """Fetch all configured SGS series from `start_year-01-01` through today."""
        catalog = series_catalog or BCB_SGS_SERIES
        today = datetime.now(UTC).date()
        today_iso = today.isoformat()
        start_date = date(start_year, 1, 1)
        windows = split_date_windows(start_date, today, max_years=5)

        frames: list[pl.DataFrame] = []
        with build_http_client(self.settings.http_timeout_seconds) as client:
            for series_id, (series_name, frequency) in catalog.items():
                for win_start, win_end in windows:
                    artifact_key = (
                        f"sgs_{series_id}_{win_start.isoformat()}_{win_end.isoformat()}"
                    )
                    is_open_window = win_end >= today
                    should_refresh = force_refresh or not self.raw_store.has_artifact(
                        self.SOURCE_NAME, artifact_key, "json"
                    )
                    if not should_refresh and is_open_window:
                        meta = self.raw_store.read_metadata(self.SOURCE_NAME, artifact_key)
                        should_refresh = meta.vintage_date != today_iso

                    if should_refresh:
                        url = BCB_SGS_URL_TEMPLATE.format(series_id=series_id)
                        params = {
                            "formato": "json",
                            "dataInicial": win_start.strftime("%d/%m/%Y"),
                            "dataFinal": win_end.strftime("%d/%m/%Y"),
                        }
                        resp = fetch_with_retry(client, url, params=params)
                        meta = self.raw_store.save_bytes(
                            source=self.SOURCE_NAME,
                            dataset=f"sgs_{series_id}",
                            artifact_key=artifact_key,
                            ext="json",
                            content=resp.content,
                            url=str(resp.url),
                            http_status=resp.status_code,
                            vintage_date=today_iso,
                        )
                        records = json.loads(resp.content.decode("utf-8"))
                        chunk_vintage = meta.vintage_date
                    else:
                        meta = self.raw_store.read_metadata(self.SOURCE_NAME, artifact_key)
                        records = json.loads(
                            self.raw_store.read_bytes(
                                self.SOURCE_NAME, artifact_key, "json"
                            ).decode("utf-8")
                        )
                        chunk_vintage = meta.vintage_date

                    df_chunk = parse_bcb_sgs_payload(
                        records=records,
                        series_id=series_id,
                        series_name=series_name,
                        frequency=frequency,
                        vintage_date=chunk_vintage,
                    )
                    if df_chunk.height > 0:
                        frames.append(df_chunk)

        if not frames:
            return pl.DataFrame(schema=BCB_SGS_SCHEMA)

        return (
            pl.concat(frames, how="vertical")
            .unique(subset=["series_id", "ref_date"], keep="last")
            .sort(["series_id", "ref_date"])
        )


class BCBFocusConnector:
    """Ingest BCB Olinda Focus monthly IPCA expectations by report year."""

    SOURCE_NAME = "bcb_focus"
    PAGE_SIZE = 10_000

    def __init__(self, settings: Settings, raw_store: RawStore) -> None:
        self.settings = settings
        self.raw_store = raw_store

    def ingest_ipca_monthly(
        self,
        start_year: int = 2020,
        force_refresh: bool = False,
    ) -> pl.DataFrame:
        """Fetch daily IPCA Focus monthly expectations from `start_year` through current year."""
        today = datetime.now(UTC).date()
        today_iso = today.isoformat()
        current_year = today.year
        frames: list[pl.DataFrame] = []

        with build_http_client(self.settings.http_timeout_seconds) as client:
            for year in range(start_year, current_year + 1):
                artifact_key = f"focus_ipca_{year}"
                is_current_year = year >= current_year
                should_refresh = force_refresh or not self.raw_store.has_artifact(
                    self.SOURCE_NAME, artifact_key, "json"
                )
                if not should_refresh and is_current_year:
                    meta = self.raw_store.read_metadata(self.SOURCE_NAME, artifact_key)
                    should_refresh = meta.vintage_date != today_iso

                if should_refresh:
                    all_records: list[dict[str, Any]] = []
                    skip = 0
                    last_url = BCB_FOCUS_URL
                    last_status = 200
                    while True:
                        odata_filter = quote(
                            f"Indicador eq 'IPCA' and Data ge '{year}-01-01' "
                            f"and Data le '{year}-12-31'",
                            safe="'",
                        )
                        orderby = quote("Data asc,DataReferencia asc,baseCalculo asc", safe=",")
                        odata_url = (
                            f"{BCB_FOCUS_URL}?$filter={odata_filter}"
                            f"&$orderby={orderby}"
                            f"&$top={self.PAGE_SIZE}&$skip={skip}&$format=json"
                        )
                        resp = fetch_with_retry(client, odata_url)
                        last_url = str(resp.url)
                        last_status = resp.status_code
                        page_items = json.loads(resp.content.decode("utf-8")).get("value", [])
                        all_records.extend(page_items)
                        if len(page_items) < self.PAGE_SIZE:
                            break
                        skip += self.PAGE_SIZE

                    serialized = json.dumps({"value": all_records}, ensure_ascii=False).encode(
                        "utf-8"
                    )
                    meta = self.raw_store.save_bytes(
                        source=self.SOURCE_NAME,
                        dataset="focus_ipca_monthly",
                        artifact_key=artifact_key,
                        ext="json",
                        content=serialized,
                        url=last_url,
                        http_status=last_status,
                        vintage_date=today_iso,
                    )
                    chunk_vintage = meta.vintage_date
                    records = all_records
                else:
                    meta = self.raw_store.read_metadata(self.SOURCE_NAME, artifact_key)
                    records = json.loads(
                        self.raw_store.read_bytes(self.SOURCE_NAME, artifact_key, "json").decode(
                            "utf-8"
                        )
                    ).get("value", [])
                    chunk_vintage = meta.vintage_date

                df_year = parse_bcb_focus_payload(records, vintage_date=chunk_vintage)
                if df_year.height > 0:
                    frames.append(df_year)

        if not frames:
            return pl.DataFrame(schema=BCB_FOCUS_SCHEMA)

        return (
            pl.concat(frames, how="vertical")
            .unique(subset=["indicator", "ref_month", "report_date", "calc_base"], keep="last")
            .sort(["report_date", "ref_month", "calc_base"])
        )
