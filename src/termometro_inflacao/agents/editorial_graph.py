"""LangGraph batch multi-agent editorial workflow with deterministic fact-checking."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any, Literal, TypedDict

import polars as pl
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from termometro_inflacao.agents.fact_checker import (
    FactCheckAuditEntry,
    FactCheckReport,
    verify_bulletin_numbers,
)
from termometro_inflacao.agents.writer import (
    EditorialDraft,
    WriterFn,
    _clean_ibge_label,
    _fmt_ptbr,
    generate_deterministic_draft,
    generate_llm_draft,
    resolve_writer_mode,
)
from termometro_inflacao.analytics import (
    get_diffusion_series,
    get_income_gap_series,
    get_nowcast_summary,
    get_shock_decomposition,
    get_structural_shocks,
)
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.database import DuckDBManager
from termometro_inflacao.processing.marts import persist_mart_tables

logger = logging.getLogger(__name__)

CITIZEN_REQUIRED_METRICS = ["headline_pct", "nowcast_point_pct"]
TECHNICAL_REQUIRED_METRICS = [
    "headline_pct",
    "residual_pp",
    "diffusion_pct",
    "nowcast_point_pct",
]


class EditorialState(TypedDict):
    """Shared graph state across Analyst, Economist, Writer, and Fact-Checker nodes."""

    region_code: str
    include_technical: bool
    ref_month: str
    target_nowcast_month: str
    as_of_date: str
    writer_mode: str
    accounting_facts: dict[str, Any]
    nowcast_facts: dict[str, Any]
    cited_metrics: dict[str, float]
    citizen_draft: dict[str, str]
    technical_draft: dict[str, str]
    citizen_fact_check: dict[str, Any]
    technical_fact_check: dict[str, Any]
    agent_trace: list[dict[str, Any]]
    revision_count: int
    max_revisions: int
    used_fallback: bool


class AgentTraceStep(BaseModel):
    """Execution and provenance record for a single LangGraph agent node."""

    step_order: int
    agent_id: str
    agent_label: str
    status: Literal["completed", "revised", "fallback"]
    summary: str
    tools_used: list[str] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)


class BulletinRecord(BaseModel):
    """Verified editorial bulletin persisted to Delta, DuckDB, and published JSON."""

    bulletin_id: str
    ref_month: str
    target_nowcast_month: str
    as_of_date: str
    region_code: str
    audience_layer: Literal["citizen", "technical"]
    title: str
    summary_md: str
    cited_metrics: dict[str, float]
    fact_check_passed: bool
    revision_count: int
    used_fallback: bool
    writer_mode: str
    created_at_utc: str
    agent_trace: list[AgentTraceStep] = Field(default_factory=list)
    fact_check_audit: list[FactCheckAuditEntry] = Field(default_factory=list)


class EditorialRunOutcome(BaseModel):
    """Execution summary for batch multi-agent editorial bulletin generation."""

    ref_month: str
    target_nowcast_month: str
    as_of_date: str
    writer_mode: str
    revision_count: int
    used_fallback: bool
    all_fact_checks_passed: bool
    bulletins: list[BulletinRecord]
    published_json_path: str


def build_editorial_graph(
    db: DuckDBManager,
    settings: Settings | None = None,
    writer_fn: WriterFn | None = None,
):
    """Compile the LangGraph multi-agent workflow with deterministic verification loop."""
    resolved_settings = settings or Settings()

    def accounting_analyst(state: EditorialState) -> dict[str, Any]:
        region_code = state["region_code"]
        decomp_l1 = get_shock_decomposition(db, region_code=region_code, hierarchy_level=1, top_n=3)
        decomp_l3 = get_shock_decomposition(db, region_code=region_code, hierarchy_level=3, top_n=5)
        diffusion = get_diffusion_series(db, region_code=region_code, last_n_months=6)
        income_gap = get_income_gap_series(db, region_code=region_code, last_n_months=6)

        latest_diff = diffusion.points[-1]
        latest_gap = income_gap.points[-1]
        top_up = (
            decomp_l1.top_upward_contributors[0]
            if decomp_l1.top_upward_contributors
            else decomp_l1.items[0]
        )
        top_down = (
            decomp_l1.top_downward_contributors[0]
            if decomp_l1.top_downward_contributors
            else None
        )

        metrics: dict[str, float] = {
            "headline_pct": float(decomp_l1.headline_pct),
            "explained_sum_pp": float(decomp_l1.explained_sum_pp),
            "residual_pp": float(decomp_l1.residual_pp),
            "top_up_group_pp": float(top_up.contribution_pp),
            "top_up_group_monthly_pct": float(top_up.monthly_pct),
            "free_pp": float(decomp_l3.free_vs_administered.free_pp),
            "administered_pp": float(decomp_l3.free_vs_administered.administered_pp),
            "diffusion_pct": float(latest_diff.diffusion_pct),
            "diffusion_3m_ma_pct": float(latest_diff.diffusion_3m_ma_pct),
            "low_income_monthly_pct": float(latest_gap.low_income_pct),
            "high_income_monthly_pct": float(latest_gap.high_income_pct),
            "gap_low_minus_high_pp": float(latest_gap.gap_low_minus_high_pp),
        }
        if top_down is not None:
            metrics["top_down_group_pp"] = float(top_down.contribution_pp)
            metrics["top_down_group_monthly_pct"] = float(top_down.monthly_pct)
        if latest_gap.low_income_12m_pct is not None:
            metrics["low_income_12m_pct"] = float(latest_gap.low_income_12m_pct)
        if latest_gap.high_income_12m_pct is not None:
            metrics["high_income_12m_pct"] = float(latest_gap.high_income_12m_pct)
        if latest_gap.gap_12m_pp is not None:
            metrics["gap_12m_pp"] = float(latest_gap.gap_12m_pp)

        if db.table_exists("mart_structural_shocks"):
            struct = get_structural_shocks(db, last_n_months=3)
            metrics["structural_r2"] = float(struct.r_squared)

        citizen_scope_note = (
            "Dados oficiais do IBGE para o Brasil (média das 16 regiões pesquisadas)."
            if decomp_l1.region_code == "1"
            else (
                f"Dados oficiais do IBGE específicos de {decomp_l1.region_name} "
                "(distintos da média nacional)."
            )
        )
        accounting_facts = {
            "ref_month": decomp_l1.ref_month,
            "region_code": decomp_l1.region_code,
            "region_name": decomp_l1.region_name,
            "geographic_scope_disclosure": decomp_l1.geographic_scope_disclosure,
            "citizen_scope_note": citizen_scope_note,
            "top_up_group_name": top_up.item_name,
            "top_down_group_name": top_down.item_name if top_down is not None else None,
        }
        top_up_clean = _clean_ibge_label(top_up.item_name)
        trace = list(state.get("agent_trace", []))
        trace.append(
            AgentTraceStep(
                step_order=len(trace) + 1,
                agent_id="accounting_analyst",
                agent_label="Agente Analista Contábil",
                status="completed",
                summary=(
                    f"Conciliou a identidade contábil do IPCA de {decomp_l1.region_name} "
                    f"({decomp_l1.ref_month}), extraiu difusão de subitens e diferencial por renda."
                ),
                tools_used=[
                    "get_shock_decomposition (N1 e N3)",
                    "get_diffusion_series",
                    "get_income_gap_series",
                    "get_structural_shocks",
                ],
                highlights=[
                    f"IPCA cheio: {_fmt_ptbr(decomp_l1.headline_pct)}% "
                    f"(resíduo {_fmt_ptbr(decomp_l1.residual_pp, digits=3, signed=True)} p.p.)",
                    f"Maior pressão: {top_up_clean} "
                    f"({_fmt_ptbr(top_up.contribution_pp, signed=True)} p.p.)",
                    f"Difusão: {_fmt_ptbr(latest_diff.diffusion_pct)}% dos subitens em alta",
                ],
            ).model_dump()
        )
        return {
            "ref_month": decomp_l1.ref_month,
            "accounting_facts": accounting_facts,
            "cited_metrics": metrics,
            "agent_trace": trace,
        }

    def nowcast_economist(state: EditorialState) -> dict[str, Any]:
        summary = get_nowcast_summary(db, model_name="hierarchical_mintrace", last_n_backtest=12)
        top_group = summary.group_forecasts[0]

        metrics = dict(state["cited_metrics"])
        metrics["nowcast_point_pct"] = float(summary.point_forecast_pct)
        metrics["nowcast_top_group_pp"] = float(top_group.reconciled_contrib_pp)
        if summary.lower_80_pct is not None:
            metrics["nowcast_lower_80_pct"] = float(summary.lower_80_pct)
        if summary.upper_80_pct is not None:
            metrics["nowcast_upper_80_pct"] = float(summary.upper_80_pct)
        if summary.lower_95_pct is not None:
            metrics["nowcast_lower_95_pct"] = float(summary.lower_95_pct)
        if summary.upper_95_pct is not None:
            metrics["nowcast_upper_95_pct"] = float(summary.upper_95_pct)
        if summary.focus_median_pct is not None:
            metrics["focus_median_pct"] = float(summary.focus_median_pct)

        mint_row = next(
            (row for row in summary.leaderboard if row.model_name == "hierarchical_mintrace"),
            None,
        )
        if mint_row is not None:
            metrics["mintrace_rmse_pp"] = float(mint_row.rmse_pp)
            metrics["mintrace_skill_vs_focus_pct"] = float(mint_row.skill_vs_focus_pct)

        nowcast_facts: dict[str, Any] = {
            "target_ref_month": summary.target_ref_month,
            "as_of_date": summary.as_of_date,
            "is_live": summary.is_live,
            "top_group_name": top_group.group_name,
            "national_nowcast_pct": float(summary.point_forecast_pct),
        }
        trace_tools = [
            "get_nowcast_summary (hierarchical_mintrace)",
            "mart_nowcast_runs",
            "mart_nowcast_group_forecasts",
            "mart_nowcast_metrics",
        ]
        nowcast_label_note = "U-MIDAS + MinTrace Brasil"
        active_point = float(summary.point_forecast_pct)

        if state["region_code"] != "1" and db.table_exists("mart_nowcast_regional"):
            reg_rows = db.fetch_all(
                """
                SELECT point_forecast_pct, lower_80_pct, upper_80_pct,
                       lower_95_pct, upper_95_pct, has_ipca15, methodology_tier, uf_code
                FROM mart_nowcast_regional
                WHERE region_code = ? AND is_live = true
                ORDER BY target_ref_month DESC
                LIMIT 1
                """,
                [state["region_code"]],
            )
            reg_row = reg_rows[0] if reg_rows else None
            if reg_row is not None and reg_row[0] is not None:
                active_point = float(reg_row[0])
                metrics["nowcast_point_pct"] = active_point
                if reg_row[1] is not None:
                    metrics["nowcast_lower_80_pct"] = float(reg_row[1])
                if reg_row[2] is not None:
                    metrics["nowcast_upper_80_pct"] = float(reg_row[2])
                if reg_row[3] is not None:
                    metrics["nowcast_lower_95_pct"] = float(reg_row[3])
                if reg_row[4] is not None:
                    metrics["nowcast_upper_95_pct"] = float(reg_row[4])
                has_i15 = bool(reg_row[5])
                uf_code = str(reg_row[7] or "BR")
                nowcast_label_note = (
                    f"Nowcast regional (IPCA-15 local + ANP {uf_code})"
                    if has_i15
                    else f"Nowcast regional (âncora Brasil + ANP {uf_code})"
                )
                nowcast_facts["regional_methodology"] = str(reg_row[6])
                nowcast_facts["regional_has_ipca15"] = has_i15
                nowcast_facts["uf_code"] = uf_code
                trace_tools.append("mart_nowcast_regional")

        top_group_clean = _clean_ibge_label(top_group.group_name)
        trace = list(state.get("agent_trace", []))
        focus_note = (
            f" vs. Focus BR {_fmt_ptbr(summary.focus_median_pct)}%"
            if summary.focus_median_pct is not None
            else ""
        )
        skill_note = (
            f"RMSE out-of-time BR {_fmt_ptbr(mint_row.rmse_pp, digits=3)} p.p. "
            f"(skill {_fmt_ptbr(mint_row.skill_vs_focus_pct, signed=True)}%)"
            if mint_row is not None
            else "Avaliação out-of-time registrada"
        )
        trace.append(
            AgentTraceStep(
                step_order=len(trace) + 1,
                agent_id="nowcast_economist",
                agent_label="Agente Economista de Nowcast",
                status="completed",
                summary=(
                    f"Analisou {nowcast_label_note} para {summary.target_ref_month} "
                    f"(corte {summary.as_of_date}) com bandas conformes e comparação Focus."
                ),
                tools_used=trace_tools,
                highlights=[
                    f"Nowcast {summary.target_ref_month}: "
                    f"{_fmt_ptbr(active_point)}%{focus_note}",
                    f"Principal contribuição BR: {top_group_clean} "
                    f"({_fmt_ptbr(top_group.reconciled_contrib_pp, signed=True)} p.p.)",
                    skill_note,
                ],
            ).model_dump()
        )
        return {
            "target_nowcast_month": summary.target_ref_month,
            "as_of_date": summary.as_of_date,
            "nowcast_facts": nowcast_facts,
            "cited_metrics": metrics,
            "agent_trace": trace,
        }

    def editorial_writer(state: EditorialState) -> dict[str, Any]:
        accounting_facts = state["accounting_facts"]
        nowcast_facts = state["nowcast_facts"]
        cited_metrics = state["cited_metrics"]
        citizen_fb = list(state.get("citizen_fact_check", {}).get("errors", []))
        tech_fb = list(state.get("technical_fact_check", {}).get("errors", []))

        def _invoke_writer(
            audience: Literal["citizen", "technical"],
            feedback: list[str],
        ) -> EditorialDraft:
            if writer_fn is not None:
                return writer_fn(audience, accounting_facts, nowcast_facts, cited_metrics, feedback)
            mode = state["writer_mode"]
            if mode in ("gemini", "openai"):
                try:
                    return generate_llm_draft(
                        audience=audience,
                        accounting_facts=accounting_facts,
                        nowcast_facts=nowcast_facts,
                        cited_metrics=cited_metrics,
                        feedback_errors=feedback,
                        provider=mode,
                        model_name=resolved_settings.llm_model,
                        timeout_seconds=resolved_settings.http_timeout_seconds,
                        api_key=resolved_settings.get_llm_api_key(mode),
                    )
                except Exception as exc:
                    logger.warning(
                        "LLM generation error (%s, audience=%s): %s",
                        mode,
                        audience,
                        exc,
                    )
                    return EditorialDraft(title="Rascunho pendente", summary_md="")
            return generate_deterministic_draft(
                audience=audience,
                accounting_facts=accounting_facts,
                nowcast_facts=nowcast_facts,
                cited_metrics=cited_metrics,
                feedback_errors=feedback,
            )

        include_technical = bool(state.get("include_technical", True))
        citizen_passed = bool(state.get("citizen_fact_check", {}).get("passed", False))
        tech_passed = (
            True
            if not include_technical
            else bool(state.get("technical_fact_check", {}).get("passed", False))
        )

        citizen_draft = (
            state["citizen_draft"]
            if (citizen_passed and state.get("citizen_draft"))
            else _invoke_writer("citizen", citizen_fb).model_dump()
        )
        technical_draft = (
            state.get("technical_draft", {"title": "", "summary_md": ""})
            if (not include_technical or (tech_passed and state.get("technical_draft")))
            else _invoke_writer("technical", tech_fb).model_dump()
        )
        next_rev = int(state.get("revision_count", 0)) + 1
        is_revision = next_rev > 1
        trace = list(state.get("agent_trace", []))
        trace.append(
            AgentTraceStep(
                step_order=len(trace) + 1,
                agent_id="editorial_writer",
                agent_label="Agente Redator Editorial",
                status="revised" if is_revision else "completed",
                summary=(
                    (
                        "Revisou rascunho após feedback do Fact-Checker "
                        if is_revision
                        else "Redigiu boletins Cidadão e Técnico "
                    )
                    + f"em modo '{state['writer_mode']}'."
                ),
                tools_used=[f"writer_mode:{state['writer_mode']}"],
                highlights=[
                    "Camada Cidadão: tradução sem jargões técnicos ou códigos crus",
                    "Camada Técnica: conciliação contábil, R² estrutural e bandas conformes",
                    f"Iteração de redação #{next_rev}",
                ],
            ).model_dump()
        )
        return {
            "citizen_draft": citizen_draft,
            "technical_draft": technical_draft,
            "revision_count": next_rev,
            "agent_trace": trace,
        }

    def fact_checker(state: EditorialState) -> dict[str, Any]:
        cited = state["cited_metrics"]
        include_technical = bool(state.get("include_technical", True))
        c_report: FactCheckReport = verify_bulletin_numbers(
            summary_md=state["citizen_draft"]["summary_md"],
            cited_metrics=cited,
            required_keys=CITIZEN_REQUIRED_METRICS,
        )
        if include_technical:
            t_report: FactCheckReport = verify_bulletin_numbers(
                summary_md=state["technical_draft"]["summary_md"],
                cited_metrics=cited,
                required_keys=TECHNICAL_REQUIRED_METRICS,
            )
            t_dump = t_report.model_dump()
        else:
            t_report = FactCheckReport(
                passed=True,
                checked_numbers=[],
                unmatched_numbers=[],
                required_metrics_missing=[],
                errors=[],
                audit_entries=[],
            )
            t_dump = t_report.model_dump()
        both_ok = c_report.passed and t_report.passed
        trace = list(state.get("agent_trace", []))
        highlights = [
            f"Cidadão: {'APROVADO' if c_report.passed else 'REPROVADO'} "
            f"({len(c_report.checked_numbers)} números auditados, "
            f"{len(c_report.unmatched_numbers)} sem lastro)"
        ]
        if include_technical:
            highlights.append(
                f"Técnico: {'APROVADO' if t_report.passed else 'REPROVADO'} "
                f"({len(t_report.checked_numbers)} números auditados, "
                f"{len(t_report.unmatched_numbers)} sem lastro)"
            )
        trace.append(
            AgentTraceStep(
                step_order=len(trace) + 1,
                agent_id="fact_checker",
                agent_label="Agente Fact-Checker Determinístico",
                status="completed" if both_ok else "revised",
                summary=(
                    f"Auditou {len(c_report.checked_numbers)} números na versão Cidadão"
                    + (
                        f" e {len(t_report.checked_numbers)} na versão Técnica"
                        if include_technical
                        else ""
                    )
                    + " contra cited_metrics."
                ),
                tools_used=["verify_bulletin_numbers (regex + numeric tolerance)"],
                highlights=highlights,
            ).model_dump()
        )
        return {
            "citizen_fact_check": c_report.model_dump(),
            "technical_fact_check": t_dump,
            "agent_trace": trace,
        }

    def deterministic_fallback_writer(state: EditorialState) -> dict[str, Any]:
        accounting_facts = state["accounting_facts"]
        nowcast_facts = state["nowcast_facts"]
        cited_metrics = state["cited_metrics"]
        include_technical = bool(state.get("include_technical", True))

        citizen_draft = state["citizen_draft"]
        if not state.get("citizen_fact_check", {}).get("passed", False):
            citizen_draft = generate_deterministic_draft(
                "citizen", accounting_facts, nowcast_facts, cited_metrics, []
            ).model_dump()

        technical_draft = state.get("technical_draft", {"title": "", "summary_md": ""})
        if include_technical and not state.get("technical_fact_check", {}).get("passed", False):
            technical_draft = generate_deterministic_draft(
                "technical", accounting_facts, nowcast_facts, cited_metrics, []
            ).model_dump()

        logger.warning(
            "Activated deterministic fallback writer after %d revisions.",
            state.get("revision_count", 0),
        )
        trace = list(state.get("agent_trace", []))
        trace.append(
            AgentTraceStep(
                step_order=len(trace) + 1,
                agent_id="deterministic_fallback_writer",
                agent_label="Fallback Determinístico de Segurança",
                status="fallback",
                summary=(
                    "Assumiu a redação após limite de revisões do Fact-Checker "
                    "para garantir zero alucinação."
                ),
                tools_used=["generate_deterministic_draft"],
                highlights=["Substituição segura de texto não verificado por template auditado"],
            ).model_dump()
        )
        return {
            "citizen_draft": citizen_draft,
            "technical_draft": technical_draft,
            "used_fallback": True,
            "agent_trace": trace,
        }

    def route_after_fact_check(
        state: EditorialState,
    ) -> Literal["editorial_writer", "deterministic_fallback_writer", "__end__"]:
        c_ok = bool(state.get("citizen_fact_check", {}).get("passed", False))
        t_ok = bool(state.get("technical_fact_check", {}).get("passed", False))
        if c_ok and t_ok:
            return "__end__"
        if not state.get("used_fallback", False):
            if int(state.get("revision_count", 0)) <= int(state.get("max_revisions", 2)):
                return "editorial_writer"
            return "deterministic_fallback_writer"
        return "__end__"

    graph = StateGraph(EditorialState)
    graph.add_node("accounting_analyst", accounting_analyst)
    graph.add_node("nowcast_economist", nowcast_economist)
    graph.add_node("editorial_writer", editorial_writer)
    graph.add_node("fact_checker", fact_checker)
    graph.add_node("deterministic_fallback_writer", deterministic_fallback_writer)

    graph.add_edge(START, "accounting_analyst")
    graph.add_edge("accounting_analyst", "nowcast_economist")
    graph.add_edge("nowcast_economist", "editorial_writer")
    graph.add_edge("editorial_writer", "fact_checker")
    graph.add_conditional_edges(
        "fact_checker",
        route_after_fact_check,
        {
            "editorial_writer": "editorial_writer",
            "deterministic_fallback_writer": "deterministic_fallback_writer",
            "__end__": END,
        },
    )
    graph.add_edge("deterministic_fallback_writer", "fact_checker")
    return graph.compile()


def generate_editorial_bulletins(
    settings: Settings,
    region_code: str = "1",
    writer_mode: str = "auto",
    max_revisions: int = 2,
    writer_fn: WriterFn | None = None,
    region_codes: list[str] | None = None,
) -> EditorialRunOutcome:
    """Run the LangGraph editorial pipeline and persist verified bulletins."""
    settings.ensure_directories()
    resolved_mode = (
        "custom"
        if writer_fn is not None
        else resolve_writer_mode(
            writer_mode,
            settings.llm_provider,
            gemini_key=settings.get_llm_api_key("gemini"),
            openai_key=settings.get_llm_api_key("openai"),
        )
    )
    db = DuckDBManager(settings.duckdb_path, read_only=True)
    app = build_editorial_graph(db=db, settings=settings, writer_fn=writer_fn)

    target_regions = (
        list(dict.fromkeys(region_codes))
        if region_codes
        else [region_code]
    )
    created_at = datetime.now(UTC).isoformat()

    bulletins: list[BulletinRecord] = []
    table_rows: list[dict[str, Any]] = []
    primary_ref_month = ""
    primary_nowcast_m = ""
    primary_as_of = ""
    total_revisions = 0
    any_fallback = False

    for reg_code in target_regions:
        include_tech = len(target_regions) == 1 or reg_code == target_regions[0]
        initial_state: EditorialState = {
            "region_code": reg_code,
            "include_technical": include_tech,
            "ref_month": "",
            "target_nowcast_month": "",
            "as_of_date": "",
            "writer_mode": resolved_mode,
            "accounting_facts": {},
            "nowcast_facts": {},
            "cited_metrics": {},
            "citizen_draft": {},
            "technical_draft": {},
            "citizen_fact_check": {},
            "technical_fact_check": {},
            "agent_trace": [],
            "revision_count": 0,
            "max_revisions": max_revisions,
            "used_fallback": False,
        }
        final_state = app.invoke(initial_state)

        c_passed = bool(final_state["citizen_fact_check"]["passed"])
        t_passed = bool(final_state["technical_fact_check"]["passed"])
        if not (c_passed and t_passed):
            raise RuntimeError(
                f"Editorial fact-checker failed for region '{reg_code}' even after fallback: "
                f"citizen={final_state['citizen_fact_check']}, "
                f"technical={final_state['technical_fact_check']}"
            )

        cited_metrics = {k: round(float(v), 6) for k, v in final_state["cited_metrics"].items()}
        cited_json = json.dumps(cited_metrics, ensure_ascii=False)
        trace_steps = [
            AgentTraceStep.model_validate(s) for s in final_state.get("agent_trace", [])
        ]
        trace_json = json.dumps([s.model_dump() for s in trace_steps], ensure_ascii=False)
        ref_month = str(final_state["ref_month"])
        target_nowcast_m = str(final_state["target_nowcast_month"])
        as_of_date = str(final_state["as_of_date"])
        rev_count = int(final_state["revision_count"])
        used_fb = bool(final_state["used_fallback"])

        if not primary_ref_month:
            primary_ref_month = ref_month
            primary_nowcast_m = target_nowcast_m
            primary_as_of = as_of_date
            total_revisions = rev_count
        any_fallback = any_fallback or used_fb

        # Generate technical bulletin once (for headline region / single-region run)
        layers_to_emit: tuple[tuple[Literal["citizen", "technical"], str, str], ...] = (
            (
                ("citizen", "citizen_draft", "citizen_fact_check"),
                ("technical", "technical_draft", "technical_fact_check"),
            )
            if (len(target_regions) == 1 or reg_code == target_regions[0])
            else (("citizen", "citizen_draft", "citizen_fact_check"),)
        )

        for layer, draft_key, fc_key in layers_to_emit:
            draft = final_state[draft_key]
            audit_raw = final_state[fc_key].get("audit_entries", [])
            audit_entries = [FactCheckAuditEntry.model_validate(a) for a in audit_raw]
            audit_json = json.dumps([a.model_dump() for a in audit_entries], ensure_ascii=False)
            b_id = f"bulletin_{ref_month}_{target_nowcast_m}_reg{reg_code}_{layer}"
            rec = BulletinRecord(
                bulletin_id=b_id,
                ref_month=ref_month,
                target_nowcast_month=target_nowcast_m,
                as_of_date=as_of_date,
                region_code=reg_code,
                audience_layer=layer,
                title=str(draft["title"]),
                summary_md=str(draft["summary_md"]),
                cited_metrics=cited_metrics,
                fact_check_passed=True,
                revision_count=rev_count,
                used_fallback=used_fb,
                writer_mode=resolved_mode,
                created_at_utc=created_at,
                agent_trace=trace_steps,
                fact_check_audit=audit_entries,
            )
            bulletins.append(rec)
            table_rows.append(
                {
                    "bulletin_id": rec.bulletin_id,
                    "ref_month": rec.ref_month,
                    "target_nowcast_month": rec.target_nowcast_month,
                    "as_of_date": rec.as_of_date,
                    "region_code": rec.region_code,
                    "audience_layer": rec.audience_layer,
                    "title": rec.title,
                    "summary_md": rec.summary_md,
                    "cited_metrics_json": cited_json,
                    "fact_check_passed": rec.fact_check_passed,
                    "revision_count": rec.revision_count,
                    "used_fallback": rec.used_fallback,
                    "writer_mode": rec.writer_mode,
                    "created_at_utc": rec.created_at_utc,
                    "agent_trace_json": trace_json,
                    "fact_check_audit_json": audit_json,
                }
            )

    mart_df = pl.DataFrame(table_rows)
    persist_mart_tables(
        settings,
        {"mart_editorial_bulletins": mart_df},
        schema_mode="overwrite",
    )

    published_path = settings.published_dir / "bulletins.json"
    published_path.write_text(
        json.dumps([b.model_dump() for b in bulletins], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return EditorialRunOutcome(
        ref_month=primary_ref_month,
        target_nowcast_month=primary_nowcast_m,
        as_of_date=primary_as_of,
        writer_mode=resolved_mode,
        revision_count=total_revisions,
        used_fallback=any_fallback,
        all_fact_checks_passed=True,
        bulletins=bulletins,
        published_json_path=str(published_path),
    )
