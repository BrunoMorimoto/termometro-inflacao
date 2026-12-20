"""Pluggable editorial writer supporting deterministic offline and LLM modes."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel

logger = logging.getLogger(__name__)

AudienceLayer = Literal["citizen", "technical"]
WriterMode = Literal["deterministic", "gemini", "openai"]

_MONTH_NAMES_PTBR: dict[str, str] = {
    "01": "janeiro",
    "02": "fevereiro",
    "03": "março",
    "04": "abril",
    "05": "maio",
    "06": "junho",
    "07": "julho",
    "08": "agosto",
    "09": "setembro",
    "10": "outubro",
    "11": "novembro",
    "12": "dezembro",
}

_MONTH_SHORT_PTBR: dict[str, str] = {
    "01": "Jan",
    "02": "Fev",
    "03": "Mar",
    "04": "Abr",
    "05": "Mai",
    "06": "Jun",
    "07": "Jul",
    "08": "Ago",
    "09": "Set",
    "10": "Out",
    "11": "Nov",
    "12": "Dez",
}


class EditorialDraft(BaseModel):
    """Structured editorial bulletin draft for a single audience layer."""

    title: str
    summary_md: str


WriterFn = Callable[
    [AudienceLayer, dict[str, Any], dict[str, Any], dict[str, float], list[str]],
    EditorialDraft,
]


def _fmt_ptbr(value: float, digits: int = 2, signed: bool = False) -> str:
    prefix = "+" if signed and value > 0 else ""
    return f"{prefix}{value:.{digits}f}".replace(".", ",")


def _format_month_long(ym: str) -> str:
    parts = ym.strip().split("-")
    if len(parts) == 2 and parts[1] in _MONTH_NAMES_PTBR:
        return f"{_MONTH_NAMES_PTBR[parts[1]]} de {parts[0]}"
    return ym


def _format_month_short(ym: str) -> str:
    parts = ym.strip().split("-")
    if len(parts) == 2 and parts[1] in _MONTH_SHORT_PTBR:
        return f"{_MONTH_SHORT_PTBR[parts[1]]}/{parts[0]}"
    return ym


def _format_date_ptbr(iso_date: str) -> str:
    parts = iso_date.strip().split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return iso_date


def _clean_ibge_label(raw: str) -> str:
    return re.sub(r"^\d+\.\s*", "", raw.strip()).strip()


def resolve_writer_mode(
    requested_mode: str,
    llm_provider: str,
    gemini_key: str | None = None,
    openai_key: str | None = None,
) -> WriterMode:
    """Resolve effective writer backend without leaking or requiring API keys offline."""
    resolved_gemini = (
        gemini_key.strip() if gemini_key is not None else os.getenv("GEMINI_API_KEY", "").strip()
    )
    resolved_openai = (
        openai_key.strip() if openai_key is not None else os.getenv("OPENAI_API_KEY", "").strip()
    )
    mode = requested_mode.lower().strip()
    if mode == "deterministic":
        return "deterministic"
    if mode in ("gemini", "openai"):
        if mode == "gemini" and not resolved_gemini:
            raise ValueError("Requested writer_mode='gemini' requires GEMINI_API_KEY to be set.")
        if mode == "openai" and not resolved_openai:
            raise ValueError("Requested writer_mode='openai' requires OPENAI_API_KEY to be set.")
        return mode  # type: ignore[return-value]
    if mode == "auto":
        provider = llm_provider.lower().strip()
        if provider == "gemini" and resolved_gemini:
            return "gemini"
        if provider == "openai" and resolved_openai:
            return "openai"
        return "deterministic"
    raise ValueError(
        f"Invalid writer_mode '{requested_mode}'. "
        "Expected 'auto', 'deterministic', 'gemini', or 'openai'."
    )


def generate_deterministic_draft(
    audience: AudienceLayer,
    accounting_facts: dict[str, Any],
    nowcast_facts: dict[str, Any],
    cited_metrics: dict[str, float],
    feedback_errors: list[str] | None = None,  # noqa: ARG001
) -> EditorialDraft:
    """Generate a fact-grounded pt-BR editorial bulletin strictly from verified metrics."""
    region_name = str(accounting_facts["region_name"])
    ref_month = str(accounting_facts["ref_month"])
    ref_long = _format_month_long(ref_month)
    ref_short = _format_month_short(ref_month)
    disclosure = str(accounting_facts["geographic_scope_disclosure"])
    citizen_scope_note = str(accounting_facts.get("citizen_scope_note", disclosure))
    top_up_name = _clean_ibge_label(str(accounting_facts["top_up_group_name"]))
    raw_down = accounting_facts.get("top_down_group_name")
    top_down_name = _clean_ibge_label(str(raw_down)) if raw_down else None

    target_m = str(nowcast_facts["target_ref_month"])
    target_long = _format_month_long(target_m)
    target_short = _format_month_short(target_m)
    as_of = _format_date_ptbr(str(nowcast_facts["as_of_date"]))
    top_nowcast_group = _clean_ibge_label(str(nowcast_facts["top_group_name"]))

    head_pct = cited_metrics["headline_pct"]
    top_up_pp = cited_metrics["top_up_group_pp"]
    top_up_m_pct = cited_metrics.get("top_up_group_monthly_pct")
    top_down_m_pct = cited_metrics.get("top_down_group_monthly_pct")
    diff_pct = cited_metrics["diffusion_pct"]
    gap_12m = cited_metrics.get("gap_12m_pp")
    low_12m = cited_metrics.get("low_income_12m_pct")
    high_12m = cited_metrics.get("high_income_12m_pct")

    nc_point = cited_metrics["nowcast_point_pct"]
    nc_l80 = cited_metrics.get("nowcast_lower_80_pct")
    nc_u80 = cited_metrics.get("nowcast_upper_80_pct")
    nc_l95 = cited_metrics.get("nowcast_lower_95_pct")
    nc_u95 = cited_metrics.get("nowcast_upper_95_pct")
    focus_med = cited_metrics.get("focus_median_pct")
    nc_top_pp = cited_metrics["nowcast_top_group_pp"]

    if audience == "citizen":
        title = f"O que pesou no bolso em {ref_long} e a prévia de {target_long} ({region_name})"
        up_detail = (
            f" (alta de **{_fmt_ptbr(top_up_m_pct, signed=True)}%** na categoria)"
            if top_up_m_pct is not None
            else f" (impacto de **{_fmt_ptbr(top_up_pp, signed=True)} p.p.** no índice)"
        )
        relief_line = ""
        if top_down_name and top_down_m_pct is not None and top_down_m_pct < 0:
            relief_line = (
                f" Na direção oposta, **{top_down_name}** ajudou a segurar o orçamento "
                f"(recuo de **{_fmt_ptbr(abs(top_down_m_pct))}%** no mês)."
            )
        elif top_down_name and "top_down_group_pp" in cited_metrics:
            relief_line = (
                f" Na direção oposta, **{top_down_name}** ajudou a aliviar o índice "
                f"(**{_fmt_ptbr(cited_metrics['top_down_group_pp'], signed=True)} p.p.**)"
            )

        gap_block = ""
        if low_12m is not None and high_12m is not None:
            more_less = "acima" if low_12m >= high_12m else "abaixo"
            gap_block = (
                f"- **Quem sentiu mais (12 meses):** A cesta típica das famílias de menor renda "
                f"acumulou **{_fmt_ptbr(low_12m)}%**, {more_less} dos **{_fmt_ptbr(high_12m)}%** "
                f"observados na alta renda.\n"
            )

        approx_ten = max(1, min(10, round(diff_pct / 10.0)))
        fan_txt = ""
        if nc_l80 is not None and nc_u80 is not None:
            fan_txt = (
                f" (faixa mais provável de 80%: entre **{_fmt_ptbr(nc_l80)}%** e "
                f"**{_fmt_ptbr(nc_u80)}%**)"
            )
        focus_txt = (
            f", frente à expectativa de **{_fmt_ptbr(focus_med)}%** do mercado (Boletim Focus)"
            if focus_med is not None
            else ""
        )

        summary_md = (
            f"### O que pesou no bolso em {ref_long}\n"
            f"A inflação oficial (IPCA) de **{region_name}** subiu **{_fmt_ptbr(head_pct)}%** "
            f"em {ref_long}. O grupo que mais pressionou os gastos foi **{top_up_name}**"
            f"{up_detail}.{relief_line}\n\n"
            f"{gap_block}"
            f"- **Aumento nas prateleiras:** **{_fmt_ptbr(diff_pct)}%** dos produtos e serviços "
            f"pesquisados pelo IBGE ficaram mais caros — cerca de {approx_ten} "
            f"em cada dez itens.\n\n"
            f"### O que esperar para {target_long} (prévia até {as_of})\n"
            f"Nossa prévia estatística estima alta de **{_fmt_ptbr(nc_point)}%** "
            f"para {target_long}{fan_txt}{focus_txt}. "
            f"A maior pressão esperada continua em **{top_nowcast_group}**.\n\n"
            f"> {citizen_scope_note}"
        )
        return EditorialDraft(title=title, summary_md=summary_md)

    # Technical layer
    title = (
        f"Nota Técnica: Decomposição {ref_short} e Nowcast MinTrace "
        f"{target_short} ({region_name})"
    )
    explained_pp = cited_metrics["explained_sum_pp"]
    residual_pp = cited_metrics["residual_pp"]
    free_pp = cited_metrics["free_pp"]
    adm_pp = cited_metrics["administered_pp"]
    diff_ma = cited_metrics["diffusion_3m_ma_pct"]
    struct_r2 = cited_metrics.get("structural_r2")
    mint_rmse = cited_metrics.get("mintrace_rmse_pp")
    mint_skill = cited_metrics.get("mintrace_skill_vs_focus_pct")

    struct_line = (
        f"- **Decomposição Estrutural (OLS+HAC Brasil):** "
        f"**R² = {_fmt_ptbr(struct_r2, digits=3)}** "
        f"explicando variação mensal via inércia, câmbio PTAX, combustíveis ANP, IBC-Br e Selic.\n"
        if struct_r2 is not None
        else ""
    )
    band_80 = (
        f"IC 80%: [{_fmt_ptbr(nc_l80)}% ; {_fmt_ptbr(nc_u80)}%]"
        if nc_l80 is not None and nc_u80 is not None
        else "IC 80%: indisponível"
    )
    band_95 = (
        f"IC 95%: [{_fmt_ptbr(nc_l95)}% ; {_fmt_ptbr(nc_u95)}%]"
        if nc_l95 is not None and nc_u95 is not None
        else "IC 95%: indisponível"
    )
    focus_comp = (
        f" vs. mediana Focus de **{_fmt_ptbr(focus_med)}%**"
        if focus_med is not None
        else ""
    )
    skill_line = (
        f"- **Desempenho Out-of-Time (MinTrace):** RMSE de "
        f"**{_fmt_ptbr(mint_rmse, digits=3)} p.p.** "
        f"(ganho de **{_fmt_ptbr(mint_skill, signed=True)}%** sobre o consenso Focus)\n"
        if mint_rmse is not None and mint_skill is not None
        else ""
    )
    gap_tech_line = (
        f"- **Diferencial por Renda (POF 12m):** Baixa renda **{_fmt_ptbr(low_12m)}%** vs. "
        f"alta renda **{_fmt_ptbr(high_12m)}%** (**{_fmt_ptbr(gap_12m, signed=True)} p.p.**)\n"
        if gap_12m is not None and low_12m is not None and high_12m is not None
        else ""
    )

    summary_md = (
        f"### 1. Conciliação Contábil e Difusão ({ref_short} — {region_name})\n"
        f"- **Identidade contábil:** Variação cheia de **{_fmt_ptbr(head_pct)}%**, soma dos grupos "
        f"de **{_fmt_ptbr(explained_pp, digits=3)} p.p.** e resíduo de arredondamento de "
        f"**{_fmt_ptbr(residual_pp, digits=3, signed=True)} p.p.**\n"
        f"- **Livres vs. Monitorados:** Livres contribuíram "
        f"**{_fmt_ptbr(free_pp, signed=True)} p.p.** e monitorados "
        f"**{_fmt_ptbr(adm_pp, signed=True)} p.p.**; maior vetor em **{top_up_name}** "
        f"(**{_fmt_ptbr(top_up_pp, signed=True)} p.p.**)\n"
        f"{gap_tech_line}"
        f"- **Difusão:** **{_fmt_ptbr(diff_pct)}%** dos subitens em alta "
        f"(MM3m: **{_fmt_ptbr(diff_ma)}%**).\n"
        f"{struct_line}\n"
        f"### 2. Nowcasting Hierárquico U-MIDAS + MinTrace ({target_short}, corte {as_of})\n"
        f"- **Projeção pontual e bandas conformes:** **{_fmt_ptbr(nc_point)}%**{focus_comp}; "
        f"{band_80} | {band_95}.\n"
        f"- **Principal contribuição reconciliada:** **{top_nowcast_group}** com "
        f"**{_fmt_ptbr(nc_top_pp, signed=True)} p.p.**\n"
        f"{skill_line}\n"
        f"> {disclosure}"
    )
    return EditorialDraft(title=title, summary_md=summary_md)


def generate_llm_draft(
    audience: AudienceLayer,
    accounting_facts: dict[str, Any],
    nowcast_facts: dict[str, Any],
    cited_metrics: dict[str, float],
    feedback_errors: list[str],
    provider: Literal["gemini", "openai"],
    model_name: str,
    timeout_seconds: float = 30.0,
    api_key: str | None = None,
) -> EditorialDraft:
    """Call Gemini or OpenAI REST API to draft a bulletin grounded strictly in `cited_metrics`."""
    feedback_clause = (
        f"\nERROS DA REVISÃO ANTERIOR (CORRIJA OBRIGATORIAMENTE): {feedback_errors}"
        if feedback_errors
        else ""
    )
    citizen_reqs = (
        "Escreva em estilo jornalístico claro e direto para o cidadão brasileiro em até 3 "
        "parágrafos curtos, proibindo jargões técnicos ('p.p.', 'MinTrace', 'U-MIDAS', 'IC 80%', "
        "'HAC', 'R²', 'difusão', 'N1', 'N6', 'N7'). "
        "Arredonde TODOS os percentuais para 2 casas decimais com vírgula, como 0,78% ou 58,36% — "
        "nunca escreva 3 ou 4 casas decimais como 0,7818%. "
        "Em quedas, escreva 'queda de 0,37%' ou 'recuo de 0,37%' — nunca 'recuo de -0,37%'. "
        "Parágrafo 1: informe a inflação mensal oficial (`headline_pct` em %), o principal "
        "grupo de pressão usando sua variação mensal em % (`top_up_group_monthly_pct`, nunca "
        "em p.p.) e, se `top_down_group_monthly_pct` for negativo, o grupo que ajudou a aliviar "
        "os preços (ex.: 'recuo de 0,37%'). "
        "Parágrafo 2: informe o espalhamento dizendo que X% dos produtos pesquisados ficaram "
        "mais caros (`diffusion_pct` %), sem usar o jargão 'difusão', e compare o impacto no bolso "
        "usando 'baixa renda' (`low_income_12m_pct` ou `low_income_monthly_pct` %) vs. "
        "'alta renda' (`high_income_12m_pct` ou `high_income_monthly_pct` %), escolhendo apenas "
        "chaves presentes em `cited_metrics` (não invente razões como '6 em cada 10'). "
        "Parágrafo 3: antecipe a prévia do próximo mês (`nowcast_point_pct` %) usando redação "
        "natural como 'a faixa mais provável (80% de confiança) vai de X% a Y%' "
        "(`nowcast_lower_80_pct` a `nowcast_upper_80_pct`); jamais escreva construções "
        "artificiais como 'para o período de 80% de confiança'."
        if audience == "citizen"
        else "Citar obrigatoriamente `headline_pct` (%), `residual_pp` (p.p.), `diffusion_pct` (%) "
        "e `nowcast_point_pct` (%), usando 'R² =' em vez de LaTeX '$R^2$'."
    )
    scope_rule = (
        "(5) inclua o `citizen_scope_note` ao final como citação `> ...` "
        "(sem códigos como '(N1)', '(N6)' ou '(N7)'); "
        if audience == "citizen"
        else "(5) inclua o `geographic_scope_disclosure` ao final como citação `> ...`; "
    )
    system_prompt = (
        "Você é redator econômico sênior do Termômetro Real da Inflação (pt-BR). "
        "Regras estritas: (1) TODO número acompanhado de '%', 'p.p.', 'R$' ou 'R² =' no texto "
        "precisa corresponder exatamente a uma chave existente no JSON `cited_metrics` "
        "(permitido arredondar com vírgula decimal; nunca escreva números como '3 itens' ou '10%' "
        "com '%', 'p.p.' ou 'R$' se não estiverem em `cited_metrics`; apenas '80%' e '95%' de "
        "nível de confiança são constantes permitidas); "
        "(2) verbos direcionais ('subiu'/'alta', 'caiu'/'recuou') devem respeitar o sinal "
        "matemático da métrica correspondente; "
        "(3) remova prefixos numéricos de grupos IBGE (use 'Alimentação e bebidas', nunca "
        "'1.Alimentação e bebidas') e escreva meses em português ('novembro de 2026' ou "
        "'Nov/2026'); "
        f"(4) {citizen_reqs} "
        f"{scope_rule}"
        'responda estritamente em JSON com chaves `"title"` e `"summary_md"`.'
    )
    user_payload = json.dumps(
        {
            "audience": audience,
            "accounting_facts": accounting_facts,
            "nowcast_facts": nowcast_facts,
            "cited_metrics": cited_metrics,
        },
        ensure_ascii=False,
    )
    user_prompt = f"Dados verificados:\n{user_payload}{feedback_clause}"

    resolved_key = (
        api_key.strip()
        if api_key
        else os.environ["GEMINI_API_KEY" if provider == "gemini" else "OPENAI_API_KEY"].strip()
    )

    with httpx.Client(timeout=timeout_seconds) as client:
        for attempt in range(3):
            if provider == "gemini":
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_name}:generateContent"
                )
                resp = client.post(
                    url,
                    headers={"x-goog-api-key": resolved_key},
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                        "generationConfig": {
                            "temperature": 0.1,
                            "responseMimeType": "application/json",
                        },
                    },
                )
            else:
                resp = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {resolved_key}"},
                    json={
                        "model": model_name,
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )

            if resp.status_code in (429, 503) and attempt < 2:
                retry_hdr = resp.headers.get("Retry-After")
                delay = (
                    min(20.0, float(retry_hdr))
                    if retry_hdr and retry_hdr.replace(".", "", 1).isdigit()
                    else 5.0 * (attempt + 1)
                )
                logger.warning(
                    "LLM provider '%s' returned HTTP %d; retrying in %.1fs.",
                    provider,
                    resp.status_code,
                    delay,
                )
                time.sleep(delay)
                continue

            resp.raise_for_status()
            if provider == "gemini":
                raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            else:
                raw_text = resp.json()["choices"][0]["message"]["content"]
            return EditorialDraft.model_validate_json(raw_text)

    raise RuntimeError(f"Exhausted retries calling LLM provider '{provider}'.")
