"""Offline unit tests for ANP weekly XLSX parsing and Pandera staging contracts."""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

import polars as pl
import pytest

from termometro_inflacao.ingestion.anp import parse_anp_xlsx
from termometro_inflacao.processing.contracts import validate_anp_fuels_staging


def _col_letter(idx: int) -> str:
    result = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _build_minimal_xlsx(rows: list[list[str | int | float]]) -> bytes:
    """Create a valid minimal OOXML .xlsx workbook in memory for offline fastexcel tests."""
    sheet_rows_xml: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells_xml: list[str] = []
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)):
                cells_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                text = escape(str(val))
                cells_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        sheet_rows_xml.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData>'
        "</worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def test_parse_anp_xlsx_brasil_with_disclaimers_and_excel_serial_dates() -> None:
    disclaimers = [[f"Obs row {i}", ""] for i in range(16)]
    header = [
        "DATA INICIAL",
        "DATA FINAL",
        "PRODUTO",
        "NÚMERO DE POSTOS PESQUISADOS",
        "UNIDADE DE MEDIDA",
        "PREÇO MÉDIO REVENDA",
        "DESVIO PADRÃO REVENDA",
        "PREÇO MÍNIMO REVENDA",
        "PREÇO MÁXIMO REVENDA",
    ]
    # 45658 -> 2025-01-01, 45664 -> 2025-01-07; 41273 -> 2012-12-30 (filtered out by start_year)
    data_rows: list[list[str | int | float]] = [
        [41273, 41279, "GASOLINA COMUM", 8000, "R$/l", 2.75, 0.14, 2.26, 3.79],
        [45658, 45664, "GASOLINA COMUM", 4500, "R$/l", 6.12, 0.31, 5.29, 7.19],
        [45658, 45664, "ETANOL HIDRATADO", 4100, "R$/l", 4.05, "-", 3.49, 5.10],
    ]
    xlsx_bytes = _build_minimal_xlsx(disclaimers + [header] + data_rows)

    df = parse_anp_xlsx(xlsx_bytes, scope_level="BR", vintage_date="2025-01-10", start_year=2020)
    assert df.height == 2
    assert df["week_start"].unique().to_list() == ["2025-01-01"]
    assert df["week_end"].unique().to_list() == ["2025-01-07"]
    assert df["state_uf"].unique().to_list() == ["BR"]
    assert df["region_code"].unique().to_list() == ["1"]

    etanol = df.filter(pl.col("product") == "ETANOL HIDRATADO").to_dicts()[0]
    assert etanol["std_price_brl"] is None
    assert etanol["avg_price_brl"] == pytest.approx(4.05)

    ok = validate_anp_fuels_staging(df)
    assert ok.passed is True


def test_parse_anp_xlsx_estados_maps_ufs_and_validates_contract() -> None:
    disclaimers = [[f"Header note {i}"] for i in range(15)]
    header = [
        "DATA INICIAL",
        "DATA FINAL",
        "REGIÃO",
        "ESTADO",
        "PRODUTO",
        "NÚMERO DE POSTOS PESQUISADOS",
        "UNIDADE DE MEDIDA",
        "PREÇO MÉDIO REVENDA",
        "DESVIO PADRÃO REVENDA",
        "PREÇO MÍNIMO REVENDA",
        "PREÇO MÁXIMO REVENDA",
    ]
    data_rows: list[list[str | int | float]] = [
        [
            "2025-02-02",
            "2025-02-08",
            "SUDESTE",
            "SAO PAULO",
            "GASOLINA COMUM",
            1200,
            "R$/l",
            5.99,
            0.25,
            5.39,
            6.89,
        ],
        [
            "2025-02-02",
            "2025-02-08",
            "NORTE",
            "AMAPÁ",
            "GLP",
            80,
            "R$/13Kg",
            112.5,
            4.1,
            100.0,
            125.0,
        ],
    ]
    xlsx_bytes = _build_minimal_xlsx(disclaimers + [header] + data_rows)

    df = parse_anp_xlsx(xlsx_bytes, scope_level="UF", vintage_date="2025-02-10", start_year=2020)
    assert df.height == 2
    assert sorted(df["state_uf"].to_list()) == ["AP", "SP"]
    assert sorted(df["region_code"].to_list()) == ["16", "35"]

    ok = validate_anp_fuels_staging(df)
    assert ok.passed is True

    bad_dates = df.with_columns(pl.lit("2025-02-20").alias("week_start"))
    fail = validate_anp_fuels_staging(bad_dates)
    assert fail.passed is False
    assert fail.details["bad_week_order"] == 2
