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
    bulletins_json_path = settings.published_dir / "bulletins.json"

    if lake.table_exists("mart_editorial_bulletins"):
        source = "delta"
        rows = lake.read_table("mart_editorial_bulletins").to_dicts()
    elif bulletins_json_path.is_file():
        source = "published_json"
        rows = json.loads(bulletins_json_path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            return AssetCheckResult(
                passed=False,
                metadata={
                    "source": source,
                    "error": "Published bulletins.json is not a JSON list.",
                },
            )
    else:
        return AssetCheckResult(
            passed=False,
            metadata={
                "error": (
                    "Missing mart_editorial_bulletins Delta table and published bulletins.json."
                )
            },
        )

    present_layers = {str(row.get("audience_layer", "")) for row in rows}
    if not {"citizen", "technical"}.issubset(present_layers):
        return AssetCheckResult(
            passed=False,
            metadata={
                "source": source,
                "error": f"Expected citizen & technical layers; got {sorted(present_layers)}",
            },
        )

    required_by_layer = {
        "citizen": CITIZEN_REQUIRED_METRICS,
        "technical": TECHNICAL_REQUIRED_METRICS,
    }
    errors: list[str] = []
    for row in rows:
        layer_name = str(row.get("audience_layer", ""))
        region_code = str(row.get("region_code", "?"))
        req_keys = required_by_layer.get(layer_name)
        if req_keys is None:
            continue
        if not bool(row.get("fact_check_passed")):
            errors.append(f"{layer_name} ({region_code}): fact_check_passed is False")
            continue
        raw_cited = row.get("cited_metrics")
        if raw_cited is None:
            raw_cited = json.loads(str(row["cited_metrics_json"]))
        report = verify_bulletin_numbers(
            summary_md=str(row["summary_md"]),
            cited_metrics={k: float(v) for k, v in raw_cited.items()},
            required_keys=req_keys,
        )
        if not report.passed:
            errors.extend(f"{layer_name} ({region_code}): {err}" for err in report.errors)

    return AssetCheckResult(
        passed=len(errors) == 0,
        metadata={
            "source": source,
            "bulletin_count": len(rows),
            "errors": " | ".join(errors),
        },
    )


EDITORIAL_ASSETS = [mart_editorial_bulletins]
EDITORIAL_ASSET_CHECKS = [check_editorial_bulletins_fact_checked]
