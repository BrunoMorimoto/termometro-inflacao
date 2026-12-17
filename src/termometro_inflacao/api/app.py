"""FastAPI REST layer exposing decoupled inflation analytics and verified bulletins."""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from termometro_inflacao import __version__
from termometro_inflacao.agents.editorial_graph import BulletinRecord
from termometro_inflacao.analytics import (
    HOUSEHOLD_PROFILES,
    DiffusionSeriesResult,
    HouseholdProfile,
    IncomeGapSeriesResult,
    NowcastSummaryResult,
    PersonalInflationResult,
    ProjectStatus,
    ShockDecompositionResult,
    ShockSimulationResult,
    StructuralShocksResult,
    calculate_personal_inflation,
    get_diffusion_series,
    get_income_gap_series,
    get_nowcast_summary,
    get_project_status,
    get_shock_decomposition,
    get_structural_shocks,
    simulate_pocket_shock,
)
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager


class PersonalInflationRequest(BaseModel):
    """Validated request body for personalized household inflation calculation."""

    region_code: str = Field(default="1", min_length=1)
    profile_id: str | None = None
    custom_weights: dict[str, float] | None = None
    horizon_months: int = Field(default=12, ge=1, le=84)
    monthly_budget_brl: float | None = Field(default=None, gt=0.0)


class ShockSimulationRequest(BaseModel):
    """Validated request body for counterfactual household budget shock simulation."""

    region_code: str = Field(default="1", min_length=1)
    profile_id: str | None = None
    custom_weights: dict[str, float] | None = None
    monthly_budget_brl: float = Field(default=5000.0, gt=0.0)
    fuel_shock_pct: float = 0.0
    energy_shock_pct: float = 0.0
    food_shock_pct: float = 0.0
    rent_shock_pct: float = 0.0


def _map_domain_error(exc: ValueError) -> HTTPException:
    msg = str(exc)
    if msg.startswith("Unknown region_code") or msg.startswith("No "):
        return HTTPException(status_code=404, detail=msg)
    return HTTPException(status_code=400, detail=msg)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    resolved_settings = settings or Settings()
    api = FastAPI(
        title="Termômetro Real da Inflação API",
        version=__version__,
        description=(
            "API analítica desacoplada para inflação personalizada (POF/IPCA), "
            "decomposição de choques, nowcasting U-MIDAS/MinTrace e boletins auditados."
        ),
    )

    api.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    def _get_db() -> DuckDBManager:
        if not resolved_settings.duckdb_path.exists():
            raise HTTPException(
                status_code=503,
                detail="DuckDB database unavailable. Run ingestion and mart builders first.",
            )
        return DuckDBManager(resolved_settings.duckdb_path, read_only=True)

    @api.get("/health", response_model=ProjectStatus)
    def health() -> ProjectStatus:
        return get_project_status(resolved_settings)

    @api.get("/api/v1/regions")
    def list_regions() -> list[dict[str, Any]]:
        db = _get_db()
        rows = db.fetch_all(
            """
            SELECT region_code, region_name, region_level, ibge_area_type, uf_code,
                   is_headline_brazil
            FROM dim_region
            ORDER BY is_headline_brazil DESC, region_name ASC
            """
        )
        return [
            {
                "region_code": str(r[0]),
                "region_name": str(r[1]),
                "region_level": str(r[2]),
                "ibge_area_type": str(r[3]),
                "uf_code": str(r[4]),
                "is_headline_brazil": bool(r[5]),
            }
            for r in rows
        ]

    @api.get("/api/v1/profiles", response_model=list[HouseholdProfile])
    def list_profiles() -> list[HouseholdProfile]:
        return list(HOUSEHOLD_PROFILES.values())

    @api.post("/api/v1/personal-inflation", response_model=PersonalInflationResult)
    def post_personal_inflation(payload: PersonalInflationRequest) -> PersonalInflationResult:
        db = _get_db()
        try:
            return calculate_personal_inflation(
                db=db,
                region_code=payload.region_code,
                profile_id=payload.profile_id,
                custom_weights=payload.custom_weights,
                horizon_months=payload.horizon_months,
                monthly_budget_brl=payload.monthly_budget_brl,
            )
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.post("/api/v1/simulate-shock", response_model=ShockSimulationResult)
    def post_simulate_shock(payload: ShockSimulationRequest) -> ShockSimulationResult:
        db = _get_db()
        try:
            return simulate_pocket_shock(
                db=db,
                region_code=payload.region_code,
                profile_id=payload.profile_id,
                custom_weights=payload.custom_weights,
                monthly_budget_brl=payload.monthly_budget_brl,
                fuel_shock_pct=payload.fuel_shock_pct,
                energy_shock_pct=payload.energy_shock_pct,
                food_shock_pct=payload.food_shock_pct,
                rent_shock_pct=payload.rent_shock_pct,
            )
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.get("/api/v1/income-gap", response_model=IncomeGapSeriesResult)
    def get_income_gap(
        region_code: str = "1",
        last_n_months: int = Query(default=24, ge=1, le=120),
    ) -> IncomeGapSeriesResult:
        db = _get_db()
        try:
            return get_income_gap_series(
                db=db, region_code=region_code, last_n_months=last_n_months
            )
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.get("/api/v1/decomposition", response_model=ShockDecompositionResult)
    def get_decomposition(
        ref_month: str | None = None,
        region_code: str = "1",
        hierarchy_level: int = Query(default=1, ge=1, le=4),
        top_n: int = Query(default=10, ge=1, le=50),
    ) -> ShockDecompositionResult:
        db = _get_db()
        try:
            return get_shock_decomposition(
                db=db,
                ref_month=ref_month,
                region_code=region_code,
                hierarchy_level=hierarchy_level,
                top_n=top_n,
            )
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.get("/api/v1/diffusion", response_model=DiffusionSeriesResult)
    def get_diffusion(
        region_code: str = "1",
        last_n_months: int = Query(default=24, ge=1, le=120),
    ) -> DiffusionSeriesResult:
        db = _get_db()
        try:
            return get_diffusion_series(db=db, region_code=region_code, last_n_months=last_n_months)
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.get("/api/v1/structural-shocks", response_model=StructuralShocksResult)
    def get_structural(
        last_n_months: int = Query(default=24, ge=1, le=120),
    ) -> StructuralShocksResult:
        db = _get_db()
        try:
            return get_structural_shocks(db=db, last_n_months=last_n_months)
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.get("/api/v1/nowcast", response_model=NowcastSummaryResult)
    def get_nowcast(
        target_ref_month: str | None = None,
        model_name: str = "hierarchical_mintrace",
        last_n_backtest: int = Query(default=24, ge=1, le=120),
    ) -> NowcastSummaryResult:
        db = _get_db()
        try:
            return get_nowcast_summary(
                db=db,
                target_ref_month=target_ref_month,
                model_name=model_name,
                last_n_backtest=last_n_backtest,
            )
        except ValueError as exc:
            raise _map_domain_error(exc) from exc

    @api.get("/api/v1/bulletins", response_model=list[BulletinRecord])
    def list_bulletins(audience_layer: str | None = None) -> list[BulletinRecord]:
        db = _get_db()
        if not db.table_exists("mart_editorial_bulletins"):
            return []
        if audience_layer is not None:
            if audience_layer not in ("citizen", "technical"):
                raise HTTPException(
                    status_code=400,
                    detail="audience_layer must be 'citizen' or 'technical'.",
                )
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
            BulletinRecord(
                bulletin_id=str(r[0]),
                ref_month=str(r[1]),
                target_nowcast_month=str(r[2]),
                as_of_date=str(r[3]),
                region_code=str(r[4]),
                audience_layer=str(r[5]),  # type: ignore[arg-type]
                title=str(r[6]),
                summary_md=str(r[7]),
                cited_metrics=json.loads(str(r[8])),
                fact_check_passed=bool(r[9]),
                revision_count=int(r[10]),
                used_fallback=bool(r[11]),
                writer_mode=str(r[12]),
                created_at_utc=str(r[13]),
                agent_trace=json.loads(str(r[14])) if r[14] else [],
                fact_check_audit=json.loads(str(r[15])) if r[15] else [],
            )
            for r in rows
        ]

    return api


app = create_app()
