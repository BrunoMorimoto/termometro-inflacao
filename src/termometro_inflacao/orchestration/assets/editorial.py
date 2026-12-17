"""Dagster Software-Defined Asset and Fact-Check Asset Check for editorial bulletins."""

from __future__ import annotations

import json

from dagster import AssetCheckResult, MaterializeResult, asset, asset_check

from termometro_inflacao.agents import generate_editorial_bulletins, verify_bulletin_numbers
from termometro_inflacao.agents.editorial_graph import (
    CITIZEN_REQUIRED_METRICS,
    TECHNICAL_REQUIRED_METRICS,
)
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.lakehouse import DeltaLakeManager


@asset(
    group_name="agents",
    deps=[
        "mart_shock_decomposition",
        "mart_diffusion_index",
        "mart_income_gap",
        "mart_structural_shocks",
        "mart_nowcast_outputs",
    ],
    description="Generate fact-checked citizen and technical editorial bulletins via LangGraph.",
)
def mart_editorial_bulletins() -> MaterializeResult:
    outcome = generate_editorial_bulletins(Settings())
    return MaterializeResult(
        metadata={
            "ref_month": outcome.ref_month,
            "target_nowcast_month": outcome.target_nowcast_month,
            "writer_mode": outcome.writer_mode,
            "revision_count": outcome.revision_count,
            "all_fact_checks_passed": outcome.all_fact_checks_passed,
        }
    )


@asset_check(
    asset=mart_editorial_bulletins,
    description=(
        "Verify citizen and technical bulletins exist and pass deterministic fact-checking."
    ),
)
def check_editorial_bulletins_fact_checked() -> AssetCheckResult:
    settings = Settings()
    lake = DeltaLakeManager(settings.marts_dir)
    if not lake.table_exists("mart_editorial_bulletins"):
        return AssetCheckResult(
            passed=False,
            metadata={"error": "Missing mart_editorial_bulletins Delta table."},
        )

    df = lake.read_table("mart_editorial_bulletins")
    rows = df.to_dicts()
    layers = {str(row["audience_layer"]): row for row in rows}
    if not {"citizen", "technical"}.issubset(layers):
        return AssetCheckResult(
            passed=False,
            metadata={"error": f"Expected citizen & technical layers; got {sorted(layers)}"},
        )

    errors: list[str] = []
    for layer_name, req_keys in (
        ("citizen", CITIZEN_REQUIRED_METRICS),
        ("technical", TECHNICAL_REQUIRED_METRICS),
    ):
        row = layers[layer_name]
        if not bool(row.get("fact_check_passed")):
            errors.append(f"{layer_name}: fact_check_passed is False")
            continue
        cited = json.loads(str(row["cited_metrics_json"]))
        report = verify_bulletin_numbers(
            summary_md=str(row["summary_md"]),
            cited_metrics={k: float(v) for k, v in cited.items()},
            required_keys=req_keys,
        )
        if not report.passed:
            errors.extend(f"{layer_name}: {err}" for err in report.errors)

    return AssetCheckResult(
        passed=len(errors) == 0,
        metadata={
            "bulletin_count": len(rows),
            "errors": " | ".join(errors),
        },
    )


EDITORIAL_ASSETS = [mart_editorial_bulletins]
EDITORIAL_ASSET_CHECKS = [check_editorial_bulletins_fact_checked]
