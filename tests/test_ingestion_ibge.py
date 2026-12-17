"""Offline unit tests for IBGE/SIDRA connector and Pandera staging contracts."""

from __future__ import annotations

import polars as pl

from termometro_inflacao.ingestion.ibge import (
    IPCA_VARIABLE_MAP,
    build_item_hierarchy,
    parse_ibge_payload,
)
from termometro_inflacao.processing.contracts import validate_ibge_staging


def _sample_metadata() -> dict:
    return {
        "classificacoes": [
            {
                "id": 315,
                "categorias": [
                    {"id": 7169, "nome": "Índice geral", "nivel": 0},
                    {"id": 7170, "nome": "1.Alimentação e bebidas", "nivel": 1},
                    {"id": 7171, "nome": "11.Alimentação no domicílio", "nivel": 2},
                    {"id": 7172, "nome": "1101.Cereais, leguminosas e oleaginosas", "nivel": 3},
                    {"id": 7173, "nome": "1101002.Arroz", "nivel": 4},
                    {"id": 7445, "nome": "2.Habitação", "nivel": 1},
                    {"id": 7486, "nome": "3.Artigos de residência", "nivel": 1},
                    {"id": 7558, "nome": "4.Vestuário", "nivel": 1},
                    {"id": 7625, "nome": "5.Transportes", "nivel": 1},
                    {"id": 7660, "nome": "6.Saúde e cuidados pessoais", "nivel": 1},
                    {"id": 7712, "nome": "7.Despesas pessoais", "nivel": 1},
                    {"id": 7766, "nome": "8.Educação", "nivel": 1},
                    {"id": 7786, "nome": "9.Comunicação", "nivel": 1},
                ],
            }
        ]
    }


def test_build_item_hierarchy_links_levels_0_to_4() -> None:
    hierarchy = build_item_hierarchy(_sample_metadata())

    assert hierarchy["7169"]["hierarchy_level"] == 0
    assert hierarchy["7169"]["parent_item_code"] is None
    assert hierarchy["7170"]["parent_item_code"] == "7169"
    assert hierarchy["7171"]["parent_item_code"] == "7170"
    assert hierarchy["7172"]["parent_item_code"] == "7171"
    assert hierarchy["7173"]["parent_item_code"] == "7172"


def test_parse_ibge_payload_handles_sentinels_and_all_variables() -> None:
    hierarchy = build_item_hierarchy(_sample_metadata())
    payload = [
        {
            "id": "63",
            "resultados": [
                {
                    "classificacoes": [{"id": "315", "categoria": {"7169": "Índice geral"}}],
                    "series": [
                        {
                            "localidade": {
                                "id": "1",
                                "nivel": {"id": "N1"},
                                "nome": "Brasil",
                            },
                            "serie": {"202601": "0.42"},
                        }
                    ],
                },
                {
                    "classificacoes": [
                        {"id": "315", "categoria": {"7173": "1101002.Arroz"}}
                    ],
                    "series": [
                        {
                            "localidade": {
                                "id": "3501",
                                "nivel": {"id": "N7"},
                                "nome": "São Paulo - SP",
                            },
                            "serie": {"202601": "..."},
                        }
                    ],
                },
            ],
        },
        {
            "id": "66",
            "resultados": [
                {
                    "classificacoes": [{"id": "315", "categoria": {"7169": "Índice geral"}}],
                    "series": [
                        {
                            "localidade": {"id": "1", "nivel": {"id": "N1"}, "nome": "Brasil"},
                            "serie": {"202601": "100.0000"},
                        }
                    ],
                }
            ],
        },
    ]

    df = parse_ibge_payload(payload, hierarchy, IPCA_VARIABLE_MAP, vintage_date="2026-02-10")
    assert df.height == 2
    assert df["ref_month"].to_list() == ["2026-01", "2026-01"]

    br_row = df.filter(pl.col("region_code") == "1").to_dicts()[0]
    assert br_row["monthly_pct"] == 0.42
    assert br_row["weight_pct"] == 100.0
    assert br_row["ytd_pct"] is None

    arroz_row = df.filter(pl.col("item_code") == "7173").to_dicts()[0]
    assert arroz_row["monthly_pct"] is None
    assert arroz_row["hierarchy_level"] == 4
    assert arroz_row["parent_item_code"] == "7172"


def test_validate_ibge_staging_passes_and_catches_weight_or_duplicate_violations() -> None:
    group_codes = ["7170", "7445", "7486", "7558", "7625", "7660", "7712", "7766", "7786"]
    weights = [20.0, 15.0, 5.0, 5.0, 20.0, 12.0, 10.0, 8.0, 5.0]  # sums to 100.0

    rows = [
        {
            "ref_month": "2026-01",
            "region_code": "1",
            "region_name": "Brasil",
            "region_level": "N1",
            "item_code": "7169",
            "item_name": "Índice geral",
            "hierarchy_level": 0,
            "parent_item_code": None,
            "monthly_pct": 0.45,
            "ytd_pct": 0.45,
            "yoy_12m_pct": 4.5,
            "weight_pct": 100.0,
            "vintage_date": "2026-02-10",
        }
    ]
    for idx, (code, w) in enumerate(zip(group_codes, weights, strict=True), start=1):
        rows.append(
            {
                "ref_month": "2026-01",
                "region_code": "1",
                "region_name": "Brasil",
                "region_level": "N1",
                "item_code": code,
                "item_name": f"{idx}.Group {idx}",
                "hierarchy_level": 1,
                "parent_item_code": "7169",
                "monthly_pct": 0.45,
                "ytd_pct": 0.45,
                "yoy_12m_pct": 4.5,
                "weight_pct": w,
                "vintage_date": "2026-02-10",
            }
        )

    valid_df = pl.DataFrame(rows).with_columns(pl.col("hierarchy_level").cast(pl.Int32))
    ok = validate_ibge_staging(valid_df, "stg_ibge_ipca")
    assert ok.passed is True
    assert ok.details["max_weight_deviation_pp"] == 0.0

    # Break weight sum (sum = 95.0)
    bad_weight_df = valid_df.with_columns(
        pl.when(pl.col("item_code") == "7786")
        .then(0.0)
        .otherwise(pl.col("weight_pct"))
        .alias("weight_pct")
    )
    bad_w = validate_ibge_staging(bad_weight_df, "stg_ibge_ipca")
    assert bad_w.passed is False
    assert bad_w.details["bad_weight_groups"] == 1

    # Duplicate key violation
    dup_df = pl.concat([valid_df, valid_df.head(1)])
    bad_dup = validate_ibge_staging(dup_df, "stg_ibge_ipca")
    assert bad_dup.passed is False
    assert bad_dup.details["duplicate_keys"] == 1
