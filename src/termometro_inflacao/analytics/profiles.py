"""Canonical IPCA group taxonomy and POF-inspired household weight profiles."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

IPCA_GROUP_CODES: tuple[str, ...] = (
    "7170",
    "7445",
    "7486",
    "7558",
    "7625",
    "7660",
    "7712",
    "7766",
    "7786",
)

IPCA_GROUP_NAMES: dict[str, str] = {
    "7170": "1.Alimentação e bebidas",
    "7445": "2.Habitação",
    "7486": "3.Artigos de residência",
    "7558": "4.Vestuário",
    "7625": "5.Transportes",
    "7660": "6.Saúde e cuidados pessoais",
    "7712": "7.Despesas pessoais",
    "7766": "8.Educação",
    "7786": "9.Comunicação",
}

IPCA_GROUP_SHORT_NAMES: dict[str, str] = {
    "7170": "Alimentação",
    "7445": "Habitação",
    "7486": "Art. Residência",
    "7558": "Vestuário",
    "7625": "Transportes",
    "7660": "Saúde",
    "7712": "Desp. Pessoais",
    "7766": "Educação",
    "7786": "Comunicação",
}

POF_STRATUM_WEIGHTS: dict[str, dict[str, float]] = {
    "low_income": {
        "7170": 29.0,
        "7445": 20.5,
        "7486": 4.5,
        "7558": 5.0,
        "7625": 14.5,
        "7660": 11.5,
        "7712": 7.5,
        "7766": 3.0,
        "7786": 4.5,
    },
    "middle_income": {
        "7170": 21.0,
        "7445": 15.5,
        "7486": 4.0,
        "7558": 4.5,
        "7625": 21.0,
        "7660": 13.5,
        "7712": 10.0,
        "7766": 5.5,
        "7786": 5.0,
    },
    "high_income": {
        "7170": 13.5,
        "7445": 13.0,
        "7486": 3.5,
        "7558": 4.5,
        "7625": 24.5,
        "7660": 14.0,
        "7712": 13.5,
        "7766": 9.0,
        "7786": 4.5,
    },
}


class HouseholdProfile(BaseModel):
    """Named household consumption profile for personalized basket reweighting."""

    profile_id: str
    label: str
    short_label: str
    tagline: str
    description: str
    icon_key: str
    top_categories: list[str]
    group_weights: dict[str, float] | None = Field(
        default=None,
        description="Optional fixed 9-group weights summing to 100.0; None uses official IPCA.",
    )


HOUSEHOLD_PROFILES: dict[str, HouseholdProfile] = {
    "low_income_pof": HouseholdProfile(
        profile_id="low_income_pof",
        label="Baixa Renda (POF até ~3 SM)",
        short_label="Baixa Renda",
        tagline="Foco no essencial",
        description="Quase metade do orçamento vai para comida em casa, aluguel e luz.",
        icon_key="wallet",
        top_categories=["Alimentação 29%", "Habitação 21%"],
        group_weights=POF_STRATUM_WEIGHTS["low_income"],
    ),
    "middle_income_pof": HouseholdProfile(
        profile_id="middle_income_pof",
        label="Renda Média Urbana",
        short_label="Renda Média",
        tagline="Consumo equilibrado",
        description="Peso balanceado entre transporte, alimentação, moradia e saúde.",
        icon_key="briefcase",
        top_categories=["Transportes 21%", "Alimentação 21%"],
        group_weights=POF_STRATUM_WEIGHTS["middle_income"],
    ),
    "urban_renter_commuter": HouseholdProfile(
        profile_id="urban_renter_commuter",
        label="Inquilino Urbano + Transporte",
        short_label="Aluguel + Carro/Bus",
        tagline="Moradia e deslocamento",
        description="Metade do gasto concentrado em aluguel, energia e combustível/passagem.",
        icon_key="building",
        top_categories=["Habitação 25%", "Transportes 25%"],
        group_weights={
            "7170": 18.0,
            "7445": 25.0,
            "7486": 3.5,
            "7558": 4.0,
            "7625": 25.0,
            "7660": 9.5,
            "7712": 7.5,
            "7766": 3.0,
            "7786": 4.5,
        },
    ),
    "family_with_kids": HouseholdProfile(
        profile_id="family_with_kids",
        label="Família com Filhos",
        short_label="Família + Escola",
        tagline="Mercado, saúde e escola",
        description="Pesos maiores em supermercado, mensalidade escolar, saúde e vestuário.",
        icon_key="users",
        top_categories=["Alimentação 25%", "Saúde 14%", "Educação 9%"],
        group_weights={
            "7170": 24.5,
            "7445": 16.0,
            "7486": 4.0,
            "7558": 5.5,
            "7625": 16.5,
            "7660": 14.0,
            "7712": 6.5,
            "7766": 9.0,
            "7786": 4.0,
        },
    ),
    "high_income_pof": HouseholdProfile(
        profile_id="high_income_pof",
        label="Alta Renda",
        short_label="Alta Renda",
        tagline="Serviços e educação",
        description=(
            "Menor peso em comida básica; maior exposição a serviços, viagens e saúde."
        ),
        icon_key="sparkles",
        top_categories=["Transportes 25%", "Saúde 14%", "Educação 9%"],
        group_weights=POF_STRATUM_WEIGHTS["high_income"],
    ),
    "official_ipca": HouseholdProfile(
        profile_id="official_ipca",
        label="IPCA Oficial (Média IBGE)",
        short_label="Média Oficial IBGE",
        tagline="Cesta padrão da cidade",
        description="Pesos oficiais publicados pelo IBGE para a área selecionada.",
        icon_key="scale",
        top_categories=["Pesos mensais oficiais IBGE"],
        group_weights=None,
    ),
}


def export_profiles_catalog() -> dict[str, Any]:
    """Export canonical group taxonomy and household profiles for frontend parity."""
    groups = [
        {
            "code": code,
            "label": re.sub(r"^\d+\.", "", IPCA_GROUP_NAMES[code]).strip(),
            "shortLabel": IPCA_GROUP_SHORT_NAMES[code],
        }
        for code in IPCA_GROUP_CODES
    ]
    profiles = [
        {
            "id": p.profile_id,
            "label": p.label,
            "shortLabel": p.short_label,
            "tagline": p.tagline,
            "description": p.description,
            "iconKey": p.icon_key,
            "topCategories": p.top_categories,
            "weights": p.group_weights,
        }
        for p in HOUSEHOLD_PROFILES.values()
    ]
    return {
        "methodology_note": (
            "Pesos estilizados inspirados nos estratos da POF/IBGE (2017-2018), "
            "combinados aos índices regionais oficiais de cada grupo do IPCA."
        ),
        "groups": groups,
        "profiles": profiles,
    }
