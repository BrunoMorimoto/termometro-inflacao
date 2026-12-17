"""IBGE / SIDRA Aggregates v3 connector for IPCA (7060) and INPC (7063)."""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from typing import Any

import polars as pl

from termometro_inflacao.config import Settings
from termometro_inflacao.ingestion.base import RawStore, build_http_client, fetch_with_retry

logger = logging.getLogger(__name__)

IBGE_API_BASE = "https://servicodados.ibge.gov.br/api/v3/agregados"
IPCA_TABLE_ID = "7060"
IPCA15_TABLE_ID = "7062"
INPC_TABLE_ID = "7063"

IPCA_VARIABLE_MAP: dict[str, str] = {
    "63": "monthly_pct",
    "69": "ytd_pct",
    "2265": "yoy_12m_pct",
    "66": "weight_pct",
}

IPCA15_VARIABLE_MAP: dict[str, str] = {
    "355": "monthly_pct",
    "356": "ytd_pct",
    "1120": "yoy_12m_pct",
    "357": "weight_pct",
}

INPC_VARIABLE_MAP: dict[str, str] = {
    "44": "monthly_pct",
    "68": "ytd_pct",
    "2292": "yoy_12m_pct",
    "45": "weight_pct",
}

TABLE_CONFIG: dict[str, tuple[str, dict[str, str]]] = {
    IPCA_TABLE_ID: ("ibge_ipca", IPCA_VARIABLE_MAP),
    IPCA15_TABLE_ID: ("ibge_ipca15", IPCA15_VARIABLE_MAP),
    INPC_TABLE_ID: ("ibge_inpc", INPC_VARIABLE_MAP),
}

_IBGE_NULL_SENTINELS = frozenset({"", "-", "..", "...", "X"})
_PREFIX_RE = re.compile(r"^(\d+)\.")

IBGE_STAGING_SCHEMA: dict[str, pl.DataType] = {
    "ref_month": pl.Utf8(),
    "region_code": pl.Utf8(),
    "region_name": pl.Utf8(),
    "region_level": pl.Utf8(),
    "item_code": pl.Utf8(),
    "item_name": pl.Utf8(),
    "hierarchy_level": pl.Int32(),
    "parent_item_code": pl.Utf8(),
    "monthly_pct": pl.Float64(),
    "ytd_pct": pl.Float64(),
    "yoy_12m_pct": pl.Float64(),
    "weight_pct": pl.Float64(),
    "vintage_date": pl.Utf8(),
}


def _parse_ibge_float(raw_value: Any) -> float | None:
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if text in _IBGE_NULL_SENTINELS:
        return None
    return float(text)


def _format_ref_month(period_id: str) -> str:
    clean = period_id.strip()
    if len(clean) != 6 or not clean.isdigit():
        raise ValueError(f"Invalid IBGE period identifier '{period_id}'; expected YYYYMM.")
    return f"{clean[:4]}-{clean[4:6]}"


def build_item_hierarchy(metadata: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build canonical item metadata and parent linkage from IBGE classification 315."""
    classifications = metadata.get("classificacoes", [])
    if not classifications:
        raise ValueError("IBGE table metadata missing 'classificacoes'.")

    categories = classifications[0].get("categorias", [])
    prefix_to_code: dict[str, str] = {}
    general_code: str | None = None

    for cat in categories:
        code = str(cat["id"])
        name = str(cat["nome"]).strip()
        level = int(cat["nivel"])
        if level == 0:
            general_code = code
        match = _PREFIX_RE.match(name)
        if match:
            prefix_to_code[match.group(1)] = code

    hierarchy: dict[str, dict[str, Any]] = {}
    for cat in categories:
        code = str(cat["id"])
        name = str(cat["nome"]).strip()
        level = int(cat["nivel"])
        parent_code: str | None = None

        if level == 1:
            parent_code = general_code
        elif level >= 2:
            match = _PREFIX_RE.match(name)
            if match:
                prefix = match.group(1)
                candidate_prefixes = {
                    2: (prefix[:1],),
                    3: (prefix[:2], prefix[:1]),
                    4: (prefix[:4], prefix[:2], prefix[:1]),
                }.get(level, (prefix[:2], prefix[:1]))
                for cand in candidate_prefixes:
                    if cand in prefix_to_code and prefix_to_code[cand] != code:
                        parent_code = prefix_to_code[cand]
                        break
            if parent_code is None:
                parent_code = general_code

        hierarchy[code] = {
            "item_name": name,
            "hierarchy_level": level,
            "parent_item_code": parent_code,
        }
    return hierarchy


def parse_ibge_payload(
    payload: list[dict[str, Any]],
    hierarchy: dict[str, dict[str, Any]],
    variable_map: dict[str, str],
    vintage_date: str,
) -> pl.DataFrame:
    """Parse an IBGE Aggregates v3 JSON response into canonical staging rows."""
    rows_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}

    for variable_block in payload:
        var_id = str(variable_block.get("id", ""))
        metric_col = variable_map.get(var_id)
        if metric_col is None:
            continue

        for result in variable_block.get("resultados", []):
            classifications = result.get("classificacoes", [])
            if not classifications:
                continue
            category_map = classifications[0].get("categoria", {})
            if not category_map:
                continue

            item_code, raw_item_name = next(iter(category_map.items()))
            item_code_str = str(item_code)
            item_meta = hierarchy.get(
                item_code_str,
                {
                    "item_name": str(raw_item_name).strip(),
                    "hierarchy_level": -1,
                    "parent_item_code": None,
                },
            )

            for series_entry in result.get("series", []):
                locality = series_entry.get("localidade", {})
                region_code = str(locality.get("id", "")).strip()
                region_name = str(locality.get("nome", "")).strip()
                region_level = str(locality.get("nivel", {}).get("id", "")).strip()

                for period_id, raw_val in series_entry.get("serie", {}).items():
                    ref_month = _format_ref_month(str(period_id))
                    key = (ref_month, region_code, item_code_str)
                    row = rows_by_key.get(key)
                    if row is None:
                        row = {
                            "ref_month": ref_month,
                            "region_code": region_code,
                            "region_name": region_name,
                            "region_level": region_level,
                            "item_code": item_code_str,
                            "item_name": item_meta["item_name"],
                            "hierarchy_level": int(item_meta["hierarchy_level"]),
                            "parent_item_code": item_meta["parent_item_code"],
                            "monthly_pct": None,
                            "ytd_pct": None,
                            "yoy_12m_pct": None,
                            "weight_pct": None,
                            "vintage_date": vintage_date,
                        }
                        rows_by_key[key] = row
                    row[metric_col] = _parse_ibge_float(raw_val)

    if not rows_by_key:
        return pl.DataFrame(schema=IBGE_STAGING_SCHEMA)

    return pl.DataFrame(list(rows_by_key.values()), schema=IBGE_STAGING_SCHEMA).sort(
        ["ref_month", "region_code", "hierarchy_level", "item_code"]
    )


class IBGESidraConnector:
    """Ingest IBGE IPCA (7060) and INPC (7063) datasets into raw cache and Polars DataFrames."""

    def __init__(self, settings: Settings, raw_store: RawStore) -> None:
        self.settings = settings
        self.raw_store = raw_store

    def _today_iso(self) -> str:
        return datetime.now(UTC).date().isoformat()

    def fetch_metadata(
        self,
        table_id: str,
        force_refresh: bool = False,
    ) -> tuple[dict[str, Any], list[str]]:
        """Fetch and cache IBGE table metadata and available period IDs."""
        if table_id not in TABLE_CONFIG:
            raise ValueError(f"Unsupported IBGE table_id '{table_id}'.")
        source_name, _ = TABLE_CONFIG[table_id]
        today_iso = self._today_iso()

        with build_http_client(self.settings.http_timeout_seconds) as client:
            if force_refresh or not self.raw_store.has_artifact(source_name, "metadata", "json"):
                meta_url = f"{IBGE_API_BASE}/{table_id}/metadados"
                resp = fetch_with_retry(client, meta_url)
                self.raw_store.save_bytes(
                    source=source_name,
                    dataset=f"table_{table_id}_metadata",
                    artifact_key="metadata",
                    ext="json",
                    content=resp.content,
                    url=str(resp.url),
                    http_status=resp.status_code,
                    vintage_date=today_iso,
                )
            metadata = json.loads(
                self.raw_store.read_bytes(source_name, "metadata", "json").decode("utf-8")
            )

            periods_cached_today = False
            if self.raw_store.has_artifact(source_name, "periods", "json"):
                periods_meta = self.raw_store.read_metadata(source_name, "periods")
                periods_cached_today = periods_meta.vintage_date == today_iso

            if force_refresh or not periods_cached_today:
                periods_url = f"{IBGE_API_BASE}/{table_id}/periodos"
                resp = fetch_with_retry(client, periods_url)
                self.raw_store.save_bytes(
                    source=source_name,
                    dataset=f"table_{table_id}_periods",
                    artifact_key="periods",
                    ext="json",
                    content=resp.content,
                    url=str(resp.url),
                    http_status=resp.status_code,
                    vintage_date=today_iso,
                )
            periods_payload = json.loads(
                self.raw_store.read_bytes(source_name, "periods", "json").decode("utf-8")
            )

        period_ids = [str(entry["id"]) for entry in periods_payload]
        return metadata, period_ids

    def _fetch_chunk(
        self,
        table_id: str,
        source_name: str,
        artifact_key: str,
        periods_expr: str,
        variables_expr: str,
        classification_expr: str,
        vintage_date: str,
        refresh: bool,
    ) -> tuple[list[dict[str, Any]], str]:
        if not refresh and self.raw_store.has_artifact(source_name, artifact_key, "json"):
            meta = self.raw_store.read_metadata(source_name, artifact_key)
            payload = json.loads(
                self.raw_store.read_bytes(source_name, artifact_key, "json").decode("utf-8")
            )
            return payload, meta.vintage_date

        url = f"{IBGE_API_BASE}/{table_id}/periodos/{periods_expr}/variaveis/{variables_expr}"
        params = {
            "localidades": "N1[all]|N6[all]|N7[all]",
            "classificacao": classification_expr,
        }
        with build_http_client(self.settings.http_timeout_seconds) as client:
            resp = fetch_with_retry(client, url, params=params)
        meta = self.raw_store.save_bytes(
            source=source_name,
            dataset=f"table_{table_id}",
            artifact_key=artifact_key,
            ext="json",
            content=resp.content,
            url=str(resp.url),
            http_status=resp.status_code,
            vintage_date=vintage_date,
        )
        return json.loads(resp.content.decode("utf-8")), meta.vintage_date

    def ingest_table(
        self,
        table_id: str,
        start_year: int = 2020,
        groups_only: bool = False,
        force_refresh: bool = False,
        max_workers: int = 3,
    ) -> pl.DataFrame:
        """Ingest IBGE table rows from `start_year` onward into a standardized Polars DataFrame."""
        if table_id not in TABLE_CONFIG:
            raise ValueError(f"Unsupported IBGE table_id '{table_id}'.")

        source_name, variable_map = TABLE_CONFIG[table_id]
        metadata, period_ids = self.fetch_metadata(table_id, force_refresh=force_refresh)
        hierarchy = build_item_hierarchy(metadata)

        min_period = f"{start_year}01"
        target_periods = [p for p in period_ids if p >= min_period]
        if not target_periods:
            return pl.DataFrame(schema=IBGE_STAGING_SCHEMA)

        variables_expr = "|".join(variable_map.keys())
        if groups_only:
            group_codes = [
                code for code, info in hierarchy.items() if info["hierarchy_level"] <= 1
            ]
            classification_expr = f"315[{','.join(group_codes)}]"
            chunks: list[tuple[str, str]] = []
            for idx in range(0, len(target_periods), 12):
                batch = target_periods[idx : idx + 12]
                key = f"groups_{batch[0]}_{batch[-1]}"
                chunks.append((key, "|".join(batch)))
        else:
            classification_expr = "315[all]"
            chunks = [(f"period_{p}", p) for p in target_periods]

        today_iso = self._today_iso()
        latest_chunk_key = chunks[-1][0]
        frames: list[pl.DataFrame] = []

        def _process_chunk(chunk: tuple[str, str]) -> pl.DataFrame:
            artifact_key, periods_expr = chunk
            refresh = force_refresh
            if not refresh and artifact_key == latest_chunk_key:
                if self.raw_store.has_artifact(source_name, artifact_key, "json"):
                    cached_meta = self.raw_store.read_metadata(source_name, artifact_key)
                    refresh = cached_meta.vintage_date != today_iso
                else:
                    refresh = True
            payload, chunk_vintage = self._fetch_chunk(
                table_id=table_id,
                source_name=source_name,
                artifact_key=artifact_key,
                periods_expr=periods_expr,
                variables_expr=variables_expr,
                classification_expr=classification_expr,
                vintage_date=today_iso,
                refresh=refresh,
            )
            return parse_ibge_payload(payload, hierarchy, variable_map, vintage_date=chunk_vintage)

        logger.info(
            "Ingesting IBGE table %s (%d chunks, groups_only=%s)",
            table_id,
            len(chunks),
            groups_only,
        )
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(_process_chunk, chunk): chunk[0] for chunk in chunks}
            for future in as_completed(futures):
                df_chunk = future.result()
                if df_chunk.height > 0:
                    frames.append(df_chunk)

        if not frames:
            return pl.DataFrame(schema=IBGE_STAGING_SCHEMA)

        combined = pl.concat(frames, how="vertical")
        return combined.unique(
            subset=["ref_month", "region_code", "item_code"],
            keep="last",
        ).sort(["ref_month", "region_code", "hierarchy_level", "item_code"])
