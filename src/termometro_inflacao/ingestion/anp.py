"""ANP weekly fuel price survey (SHLP) connector for Brazil and Brazilian states."""

from __future__ import annotations

import logging
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import fastexcel
import polars as pl

from termometro_inflacao.config import Settings
from termometro_inflacao.ingestion.base import RawStore, build_http_client, fetch_with_retry

logger = logging.getLogger(__name__)

ANP_BRASIL_WEEKLY_URL = (
    "https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/precos/"
    "precos-revenda-e-de-distribuicao-combustiveis/shlp/semanal/semanal-brasil-desde-2013.xlsx"
)
ANP_ESTADOS_WEEKLY_URL = (
    "https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/precos/"
    "precos-revenda-e-de-distribuicao-combustiveis/shlp/semanal/semanal-estados-desde-2013.xlsx"
)

STATE_NAME_TO_UF_REGION: dict[str, tuple[str, str]] = {
    "ACRE": ("AC", "12"),
    "ALAGOAS": ("AL", "27"),
    "AMAPA": ("AP", "16"),
    "AMAZONAS": ("AM", "13"),
    "BAHIA": ("BA", "29"),
    "CEARA": ("CE", "23"),
    "DISTRITO FEDERAL": ("DF", "53"),
    "ESPIRITO SANTO": ("ES", "32"),
    "GOIAS": ("GO", "52"),
    "MARANHAO": ("MA", "21"),
    "MATO GROSSO": ("MT", "51"),
    "MATO GROSSO DO SUL": ("MS", "50"),
    "MINAS GERAIS": ("MG", "31"),
    "PARA": ("PA", "15"),
    "PARAIBA": ("PB", "25"),
    "PARANA": ("PR", "41"),
    "PERNAMBUCO": ("PE", "26"),
    "PIAUI": ("PI", "22"),
    "RIO DE JANEIRO": ("RJ", "33"),
    "RIO GRANDE DO NORTE": ("RN", "24"),
    "RIO GRANDE DO SUL": ("RS", "43"),
    "RONDONIA": ("RO", "11"),
    "RORAIMA": ("RR", "14"),
    "SANTA CATARINA": ("SC", "42"),
    "SAO PAULO": ("SP", "35"),
    "SERGIPE": ("SE", "28"),
    "TOCANTINS": ("TO", "17"),
}

ANP_FUELS_SCHEMA: dict[str, pl.DataType] = {
    "week_start": pl.Utf8(),
    "week_end": pl.Utf8(),
    "scope_level": pl.Utf8(),
    "region_code": pl.Utf8(),
    "state_uf": pl.Utf8(),
    "product": pl.Utf8(),
    "unit": pl.Utf8(),
    "avg_price_brl": pl.Float64(),
    "std_price_brl": pl.Float64(),
    "min_price_brl": pl.Float64(),
    "max_price_brl": pl.Float64(),
    "sample_count": pl.Int64(),
    "vintage_date": pl.Utf8(),
}

_EXCEL_EPOCH = date(1899, 12, 30)


def _normalize_ascii_upper(value: Any) -> str:
    text = str(value or "").strip()
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(ascii_only.upper().split())


def _parse_anp_date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return (_EXCEL_EPOCH + timedelta(days=int(round(float(value))))).isoformat()

    text = str(value).strip()
    if not text or text in {"-", "None"}:
        return None

    # Handle stringified Excel serial numbers (e.g. "41273" or "41273.0")
    try:
        numeric = float(text)
        if 20_000 <= numeric <= 90_000:
            return (_EXCEL_EPOCH + timedelta(days=int(round(numeric)))).isoformat()
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text[:10], fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized ANP date value: '{value}'.")


def _parse_optional_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    if not text or text in {"-", "nan", "None"}:
        return None
    return float(text)


def _parse_optional_int(value: Any) -> int | None:
    parsed = _parse_optional_float(value)
    if parsed is None:
        return None
    return int(round(parsed))


def _find_header_row_index(reader: fastexcel.ExcelReader) -> int:
    probe_df = reader.load_sheet(0, header_row=None, n_rows=35, dtypes="string").to_polars()
    for row_idx, row_values in enumerate(probe_df.iter_rows()):
        normalized_cells = [_normalize_ascii_upper(cell) for cell in row_values[:6]]
        if any("DATA INICIAL" in cell for cell in normalized_cells) and any(
            "DATA FINAL" in cell for cell in normalized_cells
        ):
            return row_idx
    raise ValueError("Could not locate 'DATA INICIAL' / 'DATA FINAL' header row in ANP workbook.")


def parse_anp_xlsx(
    xlsx_bytes: bytes,
    scope_level: Literal["BR", "UF"],
    vintage_date: str,
    start_year: int = 2020,
) -> pl.DataFrame:
    """Parse an ANP SHLP consolidated XLSX workbook into canonical staging rows."""
    reader = fastexcel.read_excel(xlsx_bytes)
    header_idx = _find_header_row_index(reader)
    raw_df = reader.load_sheet(0, header_row=header_idx, schema_sample_rows=5000).to_polars()

    col_lookup = {_normalize_ascii_upper(col): col for col in raw_df.columns}

    def _require_col(*candidates: str) -> str:
        for cand in candidates:
            if cand in col_lookup:
                return col_lookup[cand]
        raise ValueError(f"Missing expected ANP column among {candidates}; got {raw_df.columns}.")

    col_start = _require_col("DATA INICIAL")
    col_end = _require_col("DATA FINAL")
    col_product = _require_col("PRODUTO")
    col_unit = _require_col("UNIDADE DE MEDIDA")
    col_avg = _require_col("PRECO MEDIO REVENDA")
    col_std = col_lookup.get("DESVIO PADRAO REVENDA")
    col_min = col_lookup.get("PRECO MINIMO REVENDA")
    col_max = col_lookup.get("PRECO MAXIMO REVENDA")
    col_samples = col_lookup.get("NUMERO DE POSTOS PESQUISADOS")
    col_state = _require_col("ESTADO") if scope_level == "UF" else None

    min_week_end = f"{start_year}-01-01"
    rows: list[dict[str, Any]] = []

    for rec in raw_df.iter_rows(named=True):
        week_start = _parse_anp_date(rec[col_start])
        week_end = _parse_anp_date(rec[col_end])
        if week_start is None or week_end is None or week_end < min_week_end:
            continue

        avg_price = _parse_optional_float(rec[col_avg])
        if avg_price is None or avg_price <= 0.0:
            continue

        product = _normalize_ascii_upper(rec[col_product])
        if not product:
            continue

        if scope_level == "BR":
            region_code = "1"
            state_uf = "BR"
        else:
            raw_state = _normalize_ascii_upper(rec[col_state])  # type: ignore[index]
            if raw_state not in STATE_NAME_TO_UF_REGION:
                raise ValueError(f"Unmapped Brazilian state in ANP dataset: '{raw_state}'.")
            state_uf, region_code = STATE_NAME_TO_UF_REGION[raw_state]

        rows.append(
            {
                "week_start": week_start,
                "week_end": week_end,
                "scope_level": scope_level,
                "region_code": region_code,
                "state_uf": state_uf,
                "product": product,
                "unit": str(rec[col_unit] or "").strip(),
                "avg_price_brl": avg_price,
                "std_price_brl": _parse_optional_float(rec[col_std]) if col_std else None,
                "min_price_brl": _parse_optional_float(rec[col_min]) if col_min else None,
                "max_price_brl": _parse_optional_float(rec[col_max]) if col_max else None,
                "sample_count": _parse_optional_int(rec[col_samples]) if col_samples else None,
                "vintage_date": vintage_date,
            }
        )

    if not rows:
        return pl.DataFrame(schema=ANP_FUELS_SCHEMA)

    return (
        pl.DataFrame(rows, schema=ANP_FUELS_SCHEMA)
        .unique(
            subset=["week_start", "week_end", "scope_level", "state_uf", "product"],
            keep="last",
        )
        .sort(["scope_level", "state_uf", "product", "week_end"])
    )


class ANPFuelConnector:
    """Ingest ANP weekly fuel price surveys for Brazil and states."""

    SOURCE_NAME = "anp_fuels"

    def __init__(self, settings: Settings, raw_store: RawStore) -> None:
        self.settings = settings
        self.raw_store = raw_store

    def _fetch_or_load(
        self,
        artifact_key: str,
        url: str,
        force_refresh: bool,
    ) -> tuple[bytes, str]:
        today_iso = datetime.now(UTC).date().isoformat()
        should_refresh = force_refresh or not self.raw_store.has_artifact(
            self.SOURCE_NAME, artifact_key, "xlsx"
        )
        if not should_refresh:
            meta = self.raw_store.read_metadata(self.SOURCE_NAME, artifact_key)
            should_refresh = meta.vintage_date != today_iso

        if should_refresh:
            with build_http_client(self.settings.http_timeout_seconds) as client:
                resp = fetch_with_retry(client, url)
            meta = self.raw_store.save_bytes(
                source=self.SOURCE_NAME,
                dataset=artifact_key,
                artifact_key=artifact_key,
                ext="xlsx",
                content=resp.content,
                url=str(resp.url),
                http_status=resp.status_code,
                vintage_date=today_iso,
            )
            return resp.content, meta.vintage_date

        meta = self.raw_store.read_metadata(self.SOURCE_NAME, artifact_key)
        return self.raw_store.read_bytes(self.SOURCE_NAME, artifact_key, "xlsx"), meta.vintage_date

    def ingest_weekly(
        self,
        start_year: int = 2020,
        force_refresh: bool = False,
    ) -> pl.DataFrame:
        """Download and normalize weekly ANP fuel surveys for Brazil (`BR`) and states (`UF`)."""
        br_bytes, br_vintage = self._fetch_or_load(
            artifact_key="semanal_brasil",
            url=ANP_BRASIL_WEEKLY_URL,
            force_refresh=force_refresh,
        )
        uf_bytes, uf_vintage = self._fetch_or_load(
            artifact_key="semanal_estados",
            url=ANP_ESTADOS_WEEKLY_URL,
            force_refresh=force_refresh,
        )

        df_br = parse_anp_xlsx(
            br_bytes, scope_level="BR", vintage_date=br_vintage, start_year=start_year
        )
        df_uf = parse_anp_xlsx(
            uf_bytes, scope_level="UF", vintage_date=uf_vintage, start_year=start_year
        )
        return (
            pl.concat([df_br, df_uf], how="vertical")
            .unique(
                subset=["week_start", "week_end", "scope_level", "state_uf", "product"],
                keep="last",
            )
            .sort(["scope_level", "state_uf", "product", "week_end"])
        )
