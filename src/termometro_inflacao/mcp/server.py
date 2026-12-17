"""FastMCP server exposing verified inflation analytics tools to AI clients."""

from __future__ import annotations

import json
from typing import Any

from fastmcp import FastMCP

from termometro_inflacao.analytics import (
    calculate_personal_inflation,
    get_nowcast_summary,
    get_shock_decomposition,
    simulate_pocket_shock,
)
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager


def _resolve_db(settings: Settings | None) -> DuckDBManager:
    resolved = settings or Settings()
    if not resolved.duckdb_path.exists():
        raise FileNotFoundError(
            f"DuckDB database not found at '{resolved.duckdb_path}'. "
            "Run ingest and build-marts first."
        )
    return DuckDBManager(resolved.duckdb_path, read_only=True)


def create_mcp_server(settings: Settings | None = None) -> FastMCP:
    """Create a FastMCP server exposing deterministic inflation analytics tools."""
    resolved_settings = settings or Settings()
    server = FastMCP(
        name="termometro-inflacao",
        instructions=(
            "Official Brazilian inflation analytics, personalized household calculator, "
            "shock decomposition, and U-MIDAS/MinTrace IPCA nowcasting backed by IBGE, "
            "BCB, and ANP data."
        ),
    )

    @server.tool()
    def calculate_personal_inflation_tool(
        region_code: str = "1",
        profile_id: str | None = "official_ipca",
        custom_weights: dict[str, float] | None = None,
        horizon_months: int = 12,
        monthly_budget_brl: float | None = None,
    ) -> dict[str, Any]:
        """Calculate personalized household inflation vs. regional and Brazil official IPCA."""
        db = _resolve_db(resolved_settings)
        return calculate_personal_inflation(
            db=db,
            region_code=region_code,
            profile_id=profile_id,
            custom_weights=custom_weights,
            horizon_months=horizon_months,
            monthly_budget_brl=monthly_budget_brl,
        ).model_dump()

    @server.tool()
    def simulate_pocket_shock_tool(
        region_code: str = "1",
        profile_id: str | None = "official_ipca",
        custom_weights: dict[str, float] | None = None,
        monthly_budget_brl: float = 5000.0,
        fuel_shock_pct: float = 0.0,
        energy_shock_pct: float = 0.0,
        food_shock_pct: float = 0.0,
        rent_shock_pct: float = 0.0,
    ) -> dict[str, Any]:
        """Simulate monthly and annual BRL budget impact of price shocks by channel."""
        db = _resolve_db(resolved_settings)
        return simulate_pocket_shock(
            db=db,
            region_code=region_code,
            profile_id=profile_id,
            custom_weights=custom_weights,
            monthly_budget_brl=monthly_budget_brl,
            fuel_shock_pct=fuel_shock_pct,
            energy_shock_pct=energy_shock_pct,
            food_shock_pct=food_shock_pct,
            rent_shock_pct=rent_shock_pct,
        ).model_dump()

    @server.tool()
    def get_shock_decomposition_tool(
        ref_month: str | None = None,
        region_code: str = "1",
        hierarchy_level: int = 1,
        top_n: int = 10,
    ) -> dict[str, Any]:
        """Return exact p.p. accounting shock decomposition reconciled with headline IPCA."""
        db = _resolve_db(resolved_settings)
        return get_shock_decomposition(
            db=db,
            ref_month=ref_month,
            region_code=region_code,
            hierarchy_level=hierarchy_level,
            top_n=top_n,
        ).model_dump()

    @server.tool()
    def get_nowcast_summary_tool(
        target_ref_month: str | None = None,
        model_name: str = "hierarchical_mintrace",
        last_n_backtest: int = 24,
    ) -> dict[str, Any]:
        """Return U-MIDAS + MinTrace IPCA nowcast, conformal fan chart, and leaderboard."""
        db = _resolve_db(resolved_settings)
        return get_nowcast_summary(
            db=db,
            target_ref_month=target_ref_month,
            model_name=model_name,
            last_n_backtest=last_n_backtest,
        ).model_dump()

    @server.tool()
    def get_latest_bulletins_tool(
        audience_layer: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return fact-checked editorial inflation bulletins for citizen or technical layers."""
        db = _resolve_db(resolved_settings)
        if not db.table_exists("mart_editorial_bulletins"):
            return []
        if audience_layer is not None:
            rows = db.fetch_all(
                """
                SELECT
                    bulletin_id, ref_month, target_nowcast_month, as_of_date, region_code,
                    audience_layer, title, summary_md, cited_metrics_json,
                    fact_check_passed, revision_count, used_fallback, writer_mode, created_at_utc,
                    agent_trace_json, fact_check_audit_json
                FROM mart_editorial_bulletins
                WHERE audience_layer = ?
                ORDER BY created_at_utc DESC
                """,
                [audience_layer],
            )
        else:
            rows = db.fetch_all(
                """
                SELECT
                    bulletin_id, ref_month, target_nowcast_month, as_of_date, region_code,
                    audience_layer, title, summary_md, cited_metrics_json,
                    fact_check_passed, revision_count, used_fallback, writer_mode, created_at_utc,
                    agent_trace_json, fact_check_audit_json
                FROM mart_editorial_bulletins
                ORDER BY audience_layer ASC
                """
            )
        return [
            {
                "bulletin_id": str(r[0]),
                "ref_month": str(r[1]),
                "target_nowcast_month": str(r[2]),
                "as_of_date": str(r[3]),
                "region_code": str(r[4]),
                "audience_layer": str(r[5]),
                "title": str(r[6]),
                "summary_md": str(r[7]),
                "cited_metrics": json.loads(str(r[8])),
                "fact_check_passed": bool(r[9]),
                "revision_count": int(r[10]),
                "used_fallback": bool(r[11]),
                "writer_mode": str(r[12]),
                "created_at_utc": str(r[13]),
                "agent_trace": json.loads(str(r[14])) if r[14] else [],
                "fact_check_audit": json.loads(str(r[15])) if r[15] else [],
            }
            for r in rows
        ]

    return server


mcp = create_mcp_server()


def run_mcp_server(settings: Settings | None = None) -> None:
    """Start the FastMCP stdio server."""
    server = create_mcp_server(settings)
    server.run()
