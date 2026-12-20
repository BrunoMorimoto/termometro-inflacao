"""Offline unit tests for deterministic fact-checker and LangGraph editorial agents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import polars as pl

from termometro_inflacao.agents import (
    EditorialDraft,
    generate_deterministic_draft,
    generate_editorial_bulletins,
    verify_bulletin_numbers,
)
from termometro_inflacao.agents.writer import generate_llm_draft
from termometro_inflacao.analytics.profiles import IPCA_GROUP_CODES
from termometro_inflacao.config import Settings
from termometro_inflacao.processing.marts import persist_mart_tables


def _seed_editorial_marts(settings: Settings) -> None:
    """Create minimal self-contained DuckDB/Delta marts required by analyst & economist nodes."""
    settings.ensure_directories()
    dim_region = pl.DataFrame(
        {
            "region_code": ["1"],
            "region_name": ["Brasil"],
            "region_level": ["N1"],
            "ibge_area_type": ["brazil_headline"],
            "uf_code": ["BR"],
            "is_headline_brazil": [True],
        }
    )
    decomp_rows = [
        {
            "ref_month": "2026-11",
            "region_code": "1",
            "item_code": "7170",
            "item_name": "1.Alimentação e bebidas",
            "hierarchy_level": 1,
            "group_code": "7170",
            "group_name": "1.Alimentação e bebidas",
            "analytical_category": "food_at_home",
            "monitorado_flag": False,
            "weight_pct": 21.0,
            "monthly_pct": 1.60,
            "contribution_pp": 0.336,
            "headline_pct": 0.36,
            "level_sum_pp": 0.364,
            "residual_pp": -0.004,
        },
        {
            "ref_month": "2026-11",
            "region_code": "1",
            "item_code": "7625",
            "item_name": "5.Transportes",
            "hierarchy_level": 1,
            "group_code": "7625",
            "group_name": "5.Transportes",
            "analytical_category": "services",
            "monitorado_flag": False,
            "weight_pct": 20.0,
            "monthly_pct": 0.14,
            "contribution_pp": 0.028,
            "headline_pct": 0.36,
            "level_sum_pp": 0.364,
            "residual_pp": -0.004,
        },
        {
            "ref_month": "2026-11",
            "region_code": "1",
            "item_code": "7656",
            "item_name": "5104.Combustíveis (veículos)",
            "hierarchy_level": 3,
            "group_code": "7625",
            "group_name": "5.Transportes",
            "analytical_category": "energy_and_fuels",
            "monitorado_flag": True,
            "weight_pct": 6.5,
            "monthly_pct": 0.60,
            "contribution_pp": 0.039,
            "headline_pct": 0.36,
            "level_sum_pp": 0.36,
            "residual_pp": 0.0,
        },
        {
            "ref_month": "2026-11",
            "region_code": "1",
            "item_code": "7172",
            "item_name": "1101.Cereais",
            "hierarchy_level": 3,
            "group_code": "7170",
            "group_name": "1.Alimentação e bebidas",
            "analytical_category": "food_at_home",
            "monitorado_flag": False,
            "weight_pct": 2.0,
            "monthly_pct": 16.05,
            "contribution_pp": 0.321,
            "headline_pct": 0.36,
            "level_sum_pp": 0.36,
            "residual_pp": 0.0,
        },
    ]
    mart_diffusion = pl.DataFrame(
        {
            "ref_month": ["2026-11"],
            "region_code": ["1"],
            "total_subitems": [377],
            "positive_subitems": [220],
            "negative_subitems": [130],
            "zero_subitems": [27],
            "diffusion_pct": [58.36],
            "diffusion_3m_ma_pct": [58.18],
        }
    )
    mart_income_gap = pl.DataFrame(
        {
            "ref_month": ["2026-11"],
            "region_code": ["1"],
            "low_income_pct": [0.51],
            "middle_income_pct": [0.35],
            "high_income_pct": [0.22],
            "ipca_headline_pct": [0.36],
            "inpc_pct": [0.41],
            "gap_low_minus_high_pp": [0.29],
            "low_income_12m_pct": [5.02],
            "high_income_12m_pct": [4.61],
            "ipca_12m_pct": [4.82],
            "gap_12m_pp": [0.41],
        }
    )
    mart_structural = pl.DataFrame(
        {
            "ref_month": ["2026-10"],
            "headline_pct": [0.14],
            "baseline_pp": [0.27],
            "inertia_pp": [0.25],
            "fx_passthrough_pp": [0.01],
            "fuel_shock_pp": [0.17],
            "activity_pp": [0.04],
            "monetary_pp": [-0.01],
            "fitted_pct": [0.73],
            "idiosyncratic_pp": [-0.59],
            "r_squared": [0.5201],
            "adj_r_squared": [0.4863],
            "n_obs": [77],
        }
    )
    mart_nowcast_runs = pl.DataFrame(
        {
            "run_id": ["run_1"],
            "target_ref_month": ["2026-12"],
            "as_of_date": ["2026-12-16"],
            "is_live": [True],
            "model_name": ["hierarchical_mintrace"],
            "point_forecast_pct": [0.78],
            "lower_80_pct": [0.65],
            "upper_80_pct": [0.91],
            "lower_95_pct": [0.59],
            "upper_95_pct": [0.96],
            "focus_median_pct": [0.70],
            "focus_std_pct": [0.11],
            "realized_pct": [None],
            "abs_error_pp": [None],
        },
        schema={
            "run_id": pl.Utf8(),
            "target_ref_month": pl.Utf8(),
            "as_of_date": pl.Utf8(),
            "is_live": pl.Boolean(),
            "model_name": pl.Utf8(),
            "point_forecast_pct": pl.Float64(),
            "lower_80_pct": pl.Float64(),
            "upper_80_pct": pl.Float64(),
            "lower_95_pct": pl.Float64(),
            "upper_95_pct": pl.Float64(),
            "focus_median_pct": pl.Float64(),
            "focus_std_pct": pl.Float64(),
            "realized_pct": pl.Float64(),
            "abs_error_pp": pl.Float64(),
        },
    )
    mart_nowcast_groups = pl.DataFrame(
        [
            {
                "run_id": "run_1",
                "target_ref_month": "2026-12",
                "as_of_date": "2026-12-16",
                "is_live": True,
                "group_code": code,
                "group_name": f"Group {code}",
                "prior_weight_pct": 11.1,
                "base_contrib_pp": 0.34 if code == "7170" else 0.055,
                "reconciled_contrib_pp": 0.34 if code == "7170" else 0.055,
                "implied_monthly_pct": 1.56 if code == "7170" else 0.50,
                "realized_contrib_pp": None,
            }
            for code in IPCA_GROUP_CODES
        ],
        schema={
            "run_id": pl.Utf8(),
            "target_ref_month": pl.Utf8(),
            "as_of_date": pl.Utf8(),
            "is_live": pl.Boolean(),
            "group_code": pl.Utf8(),
            "group_name": pl.Utf8(),
            "prior_weight_pct": pl.Float64(),
            "base_contrib_pp": pl.Float64(),
            "reconciled_contrib_pp": pl.Float64(),
            "implied_monthly_pct": pl.Float64(),
            "realized_contrib_pp": pl.Float64(),
        },
    )
    mart_nowcast_metrics = pl.DataFrame(
        {
            "run_id": ["run_1"],
            "model_name": ["hierarchical_mintrace"],
            "n_eval_months": [58],
            "rmse_pp": [0.118],
            "mae_pp": [0.091],
            "directional_accuracy_pct": [94.83],
            "coverage_80_pct": [89.13],
            "coverage_95_pct": [97.83],
            "avg_width_80_pp": [0.354],
            "avg_width_95_pp": [0.577],
            "skill_vs_focus_pct": [4.24],
        }
    )

    persist_mart_tables(
        settings,
        {
            "dim_region": dim_region,
            "mart_shock_decomposition": pl.DataFrame(decomp_rows),
            "mart_diffusion_index": mart_diffusion,
            "mart_income_gap": mart_income_gap,
            "mart_structural_shocks": mart_structural,
            "mart_nowcast_runs": mart_nowcast_runs,
            "mart_nowcast_group_forecasts": mart_nowcast_groups,
            "mart_nowcast_metrics": mart_nowcast_metrics,
        },
    )


def test_fact_checker_passes_valid_and_catches_hallucinations() -> None:
    cited = {
        "headline_pct": 0.36,
        "residual_pp": -0.004,
        "diffusion_pct": 58.36,
        "nowcast_point_pct": 0.7789,
        "structural_r2": 0.5201,
    }
    good = (
        "O IPCA variou 0,36% (resíduo de -0,004 p.p.), com difusão de 58,36% e "
        "$R^2 = 0,520$. O nowcast aponta 0,78% (IC 80% e IC 95%)."
    )
    ok = verify_bulletin_numbers(
        good,
        cited_metrics=cited,
        required_keys=["headline_pct", "residual_pp", "diffusion_pct", "nowcast_point_pct"],
    )
    assert ok.passed is True
    assert ok.unmatched_numbers == []
    assert any(
        entry.matched_metric_key == "headline_pct" and entry.status == "verified"
        for entry in ok.audit_entries
    )
    assert any(
        entry.status == "allowed_constant" for entry in ok.audit_entries
    )

    # Verify same-sign metric + context tie-breaker + polarity check
    sign_cited = {
        "free_pp": 0.374887,
        "top_up_group_pp": 0.368929,
        "top_down_group_monthly_pct": -0.37,
        "top_up_group_monthly_pct": 1.70,
    }
    sign_report = verify_bulletin_numbers(
        "Livres contribuíram +0,37 p.p. e Alimentação subiu 1,70%.",
        cited_metrics=sign_cited,
        required_keys=["free_pp"],
    )
    assert sign_report.passed is True
    assert sign_report.audit_entries[0].matched_metric_key == "free_pp"

    bad_polarity = verify_bulletin_numbers(
        "Livres contribuíram +0,37 p.p., mas Alimentação caiu 1,70%.",
        cited_metrics=sign_cited,
        required_keys=["free_pp"],
    )
    assert bad_polarity.passed is False
    assert any(e.status == "polarity_mismatch" for e in bad_polarity.audit_entries)

    bad_hallucinated = good + " Outro item saltou 9,99%."
    fail_num = verify_bulletin_numbers(
        bad_hallucinated,
        cited_metrics=cited,
        required_keys=["headline_pct", "nowcast_point_pct"],
    )
    assert fail_num.passed is False
    assert 9.99 in fail_num.unmatched_numbers

    fail_missing = verify_bulletin_numbers(
        "O IPCA variou 0,36%.",
        cited_metrics=cited,
        required_keys=["headline_pct", "nowcast_point_pct"],
    )
    assert fail_missing.passed is False
    assert "nowcast_point_pct" in fail_missing.required_metrics_missing


def test_langgraph_reflection_loop_and_fallback_and_persistence(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_editorial_marts(settings)

    # 1. Reflection loop: attempt 1 hallucinates 9,99%, attempt 2 self-corrects
    calls: dict[str, int] = {"citizen": 0, "technical": 0}

    def self_correcting_writer(
        audience: Any,
        accounting_facts: dict[str, Any],
        nowcast_facts: dict[str, Any],
        cited_metrics: dict[str, float],
        feedback_errors: list[str],
    ) -> EditorialDraft:
        calls[audience] += 1
        if calls[audience] == 1:
            return EditorialDraft(
                title="Rascunho com alucinação",
                summary_md="O IPCA foi 0,36% e inventou 9,99% com nowcast 0,78%.",
            )
        assert feedback_errors, "Expected fact-checker feedback on revision attempt."
        return generate_deterministic_draft(
            audience, accounting_facts, nowcast_facts, cited_metrics, feedback_errors
        )

    outcome_loop = generate_editorial_bulletins(
        settings=settings,
        region_code="1",
        max_revisions=2,
        writer_fn=self_correcting_writer,
    )
    assert outcome_loop.all_fact_checks_passed is True
    assert outcome_loop.revision_count == 2
    assert outcome_loop.used_fallback is False

    # 2. Persistent hallucination triggers deterministic safety-net fallback
    def always_bad_writer(
        audience: Any,
        accounting_facts: dict[str, Any],  # noqa: ARG001
        nowcast_facts: dict[str, Any],  # noqa: ARG001
        cited_metrics: dict[str, float],  # noqa: ARG001
        feedback_errors: list[str],  # noqa: ARG001
    ) -> EditorialDraft:
        return EditorialDraft(
            title=f"Bad {audience}",
            summary_md="Número inventado 19,99% sem verificação.",
        )

    outcome_fb = generate_editorial_bulletins(
        settings=settings,
        region_code="1",
        max_revisions=1,
        writer_fn=always_bad_writer,
    )
    assert outcome_fb.all_fact_checks_passed is True
    assert outcome_fb.used_fallback is True
    assert len(outcome_fb.bulletins) == 2

    # 3. Verify published bulletins.json, agent_trace, fact_check_audit & clean editorial copy
    pub_file = Path(outcome_fb.published_json_path)
    assert pub_file.is_file()
    payload = json.loads(pub_file.read_text(encoding="utf-8"))
    assert len(payload) == 2
    assert {b["audience_layer"] for b in payload} == {"citizen", "technical"}

    citizen_b = next(b for b in payload if b["audience_layer"] == "citizen")
    tech_b = next(b for b in payload if b["audience_layer"] == "technical")

    assert [s["agent_id"] for s in citizen_b["agent_trace"]][:2] == [
        "accounting_analyst",
        "nowcast_economist",
    ]
    assert any(s["agent_id"] == "fact_checker" for s in citizen_b["agent_trace"])
    assert len(citizen_b["fact_check_audit"]) >= 4
    assert all(a["status"] != "unmatched" for a in citizen_b["fact_check_audit"])
    assert "1.Alimentação" not in citizen_b["summary_md"]
    assert "novembro de 2026" in citizen_b["summary_md"]
    assert "$R^2$" not in tech_b["summary_md"]
    assert "R² =" in tech_b["summary_md"]


def test_generate_llm_draft_prompts_for_citizen_and_technical(monkeypatch: Any) -> None:
    captured_prompts: list[str] = []

    class FakeResponse:
        status_code = 200
        headers: dict[str, str] = {}

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            draft = {
                "title": "Termômetro Real da Inflação: Novembro de 2026",
                "summary_md": (
                    "O IPCA fechou novembro de 2026 em 0,36%, com difusão de 58,36%.\n\n"
                    "Para dezembro de 2026, a prévia indica 0,78%, com faixa mais provável "
                    "(80% de confiança) de 0,67% a 0,89%."
                ),
            }
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(draft)}]}}]}

    class FakeClient:
        def __init__(self, timeout: float) -> None:  # noqa: ARG002
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def post(self, url: str, headers: dict[str, str], json: dict[str, Any]) -> FakeResponse:  # noqa: ARG002
            captured_prompts.append(json["systemInstruction"]["parts"][0]["text"])
            return FakeResponse()

    monkeypatch.setattr("termometro_inflacao.agents.writer.httpx.Client", FakeClient)

    cited = {
        "headline_pct": 0.36,
        "diffusion_pct": 58.36,
        "residual_pp": -0.004,
        "nowcast_point_pct": 0.78,
        "nowcast_lower_80_pct": 0.67,
        "nowcast_upper_80_pct": 0.89,
    }
    citizen_draft = generate_llm_draft(
        audience="citizen",
        accounting_facts={"region_name": "Brasil"},
        nowcast_facts={"target_ref_month": "2026-12"},
        cited_metrics=cited,
        feedback_errors=[],
        provider="gemini",
        model_name="gemini-3.5-flash-lite",
        api_key="dummy-key",
    )
    tech_draft = generate_llm_draft(
        audience="technical",
        accounting_facts={"region_name": "Brasil"},
        nowcast_facts={"target_ref_month": "2026-12"},
        cited_metrics=cited,
        feedback_errors=[],
        provider="gemini",
        model_name="gemini-3.5-flash-lite",
        api_key="dummy-key",
    )

    assert citizen_draft.title.startswith("Termômetro")
    assert tech_draft.title.startswith("Termômetro")
    assert len(captured_prompts) == 2
    assert "difusão" in captured_prompts[0]
    assert "baixa renda" in captured_prompts[0]
    assert "residual_pp" in captured_prompts[1]


def test_fact_checker_downward_idiom_and_unit_disambiguation() -> None:
    # 1. Goiânia (5208707) edge case: downward idiom "recuo de 0,71%" must match
    #    top_down_group_monthly_pct (-0.71) instead of gap_12m_pp (+0.6975) or focus (+0.6973)
    goiania_metrics = {
        "headline_pct": 0.97,
        "top_up_group_monthly_pct": 2.38,
        "top_down_group_monthly_pct": -0.71,
        "gap_12m_pp": 0.6975,
        "focus_median_pct": 0.6973,
        "nowcast_point_pct": 0.7812,
    }
    goiania_prose = (
        "O IPCA subiu 0,97% no mês, puxado pela alta de 2,38%, enquanto Habitação "
        "aliviou com recuo de 0,71%. A prévia aponta 0,78%."
    )
    rep_gyn = verify_bulletin_numbers(
        summary_md=goiania_prose,
        cited_metrics=goiania_metrics,
        required_keys=["headline_pct", "nowcast_point_pct"],
    )
    assert rep_gyn.passed is True
    assert any(
        a.extracted_value == 0.71 and a.matched_metric_key == "top_down_group_monthly_pct"
        for a in rep_gyn.audit_entries
    )

    # 2. Grande Vitória (3201) edge case: "queda de 0,36%" must match -0.36%, not +0.3649 p.p.
    vitoria_metrics = {
        "headline_pct": 0.34,
        "top_up_group_pp": 0.3649,
        "top_down_group_monthly_pct": -0.36,
        "nowcast_point_pct": 0.7812,
    }
    vitoria_prose = (
        "A inflação foi de 0,34%, mas Transportes ajudou com queda de 0,36%. "
        "Para o próximo mês, a projeção é de 0,78%."
    )
    rep_vit = verify_bulletin_numbers(
        summary_md=vitoria_prose,
        cited_metrics=vitoria_metrics,
        required_keys=["headline_pct", "nowcast_point_pct"],
    )
    assert rep_vit.passed is True
    assert any(
        a.extracted_value == 0.36 and a.matched_metric_key == "top_down_group_monthly_pct"
        for a in rep_vit.audit_entries
    )

    # 3. Genuine polarity error: downward verb paired with strictly positive metric (+0.97%)
    bad_prose = "O IPCA caiu 0,97% no mês, com projeção de 0,78%."
    rep_bad = verify_bulletin_numbers(
        summary_md=bad_prose,
        cited_metrics={"headline_pct": 0.97, "nowcast_point_pct": 0.7812},
        required_keys=["headline_pct", "nowcast_point_pct"],
    )
    assert rep_bad.passed is False
    assert any("polarity mismatch" in err.lower() for err in rep_bad.errors)


def test_regional_bulletin_uses_city_specific_nowcast(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", models_dir=tmp_path / "models")
    _seed_editorial_marts(settings)

    # Seed regional São Paulo (3501) rows in dim_region, marts, and mart_nowcast_regional
    from termometro_inflacao.processing.lakehouse import DeltaLakeManager

    marts_lake = DeltaLakeManager(settings.marts_dir)
    dim_region = pl.concat(
        [
            marts_lake.read_table("dim_region"),
            pl.DataFrame(
                {
                    "region_code": ["3501"],
                    "region_name": ["São Paulo - SP"],
                    "region_level": ["N7"],
                    "ibge_area_type": ["metropolitan_region"],
                    "uf_code": ["SP"],
                    "is_headline_brazil": [False],
                }
            ),
        ]
    )
    decomp_sp = marts_lake.read_table("mart_shock_decomposition").with_columns(
        pl.lit("3501").alias("region_code")
    )
    diff_sp = marts_lake.read_table("mart_diffusion_index").with_columns(
        pl.lit("3501").alias("region_code")
    )
    gap_sp = marts_lake.read_table("mart_income_gap").with_columns(
        pl.lit("3501").alias("region_code")
    )
    reg_nowcast = pl.DataFrame(
        {
            "run_id": ["test_run"],
            "target_ref_month": ["2026-12"],
            "as_of_date": ["2026-12-16"],
            "is_live": [True],
            "region_code": ["3501"],
            "region_name": ["São Paulo - SP"],
            "uf_code": ["SP"],
            "has_ipca15": [True],
            "methodology_tier": ["ipca15_umidas_spread"],
            "national_anchor_pct": [0.78],
            "predicted_spread_pp": [0.02],
            "point_forecast_pct": [0.80],
            "lower_80_pct": [0.62],
            "upper_80_pct": [0.98],
            "lower_95_pct": [0.51],
            "upper_95_pct": [1.09],
            "realized_pct": [None],
            "ipca15_reg_curr_pct": [0.79],
            "anp_uf_gas_mtd_pct": [0.4],
        }
    )
    persist_mart_tables(
        settings,
        {
            "dim_region": dim_region,
            "mart_shock_decomposition": pl.concat(
                [marts_lake.read_table("mart_shock_decomposition"), decomp_sp]
            ),
            "mart_diffusion_index": pl.concat(
                [marts_lake.read_table("mart_diffusion_index"), diff_sp]
            ),
            "mart_income_gap": pl.concat([marts_lake.read_table("mart_income_gap"), gap_sp]),
            "mart_nowcast_regional": reg_nowcast,
        },
        schema_mode="overwrite",
    )

    outcome = generate_editorial_bulletins(
        settings=settings,
        region_code="3501",
        writer_mode="deterministic",
    )
    assert outcome.all_fact_checks_passed is True
    citizen_b = outcome.bulletins[0]
    assert citizen_b.cited_metrics["nowcast_point_pct"] == 0.80
    assert citizen_b.cited_metrics["nowcast_lower_80_pct"] == 0.62
    assert citizen_b.cited_metrics["nowcast_upper_80_pct"] == 0.98
    assert "0,80%" in citizen_b.summary_md
    assert any(
        "mart_nowcast_regional" in s.tools_used
        for s in citizen_b.agent_trace
        if s.agent_id == "nowcast_economist"
    )
    assert "(N7)" not in citizen_b.summary_md


def test_fact_checker_accepts_plain_citizen_rounding_and_recuo_de() -> None:
    cited = {
        "headline_pct": 0.36,
        "top_up_group_monthly_pct": 1.70,
        "top_down_group_monthly_pct": -0.37,
        "diffusion_pct": 58.36,
        "nowcast_point_pct": 0.7818,
        "nowcast_lower_80_pct": 0.6692,
        "nowcast_upper_80_pct": 0.8944,
    }
    prose = (
        "A inflação oficial ficou em 0,36%. Alimentação subiu 1,70%, enquanto Transportes "
        "tiveram recuo de 0,37% no mês. Cerca de 58,36% dos produtos pesquisados ficaram mais "
        "caros. Para o próximo mês, a prévia aponta 0,78%, com faixa mais provável (80% de "
        "confiança) entre 0,67% e 0,89%."
    )
    report = verify_bulletin_numbers(
        prose,
        cited_metrics=cited,
        required_keys=["headline_pct", "diffusion_pct", "nowcast_point_pct"],
    )
    assert report.passed is True
    assert report.unmatched_numbers == []
    assert report.errors == []
    recuo_entry = next(e for e in report.audit_entries if abs(e.extracted_value - 0.37) < 1e-6)
    assert recuo_entry.matched_metric_key == "top_down_group_monthly_pct"
    assert recuo_entry.status == "verified"
    diff_entry = next(e for e in report.audit_entries if abs(e.extracted_value - 58.36) < 1e-6)
    assert diff_entry.matched_metric_key == "diffusion_pct"

