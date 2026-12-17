"""Decoupled personalized inflation, pocket shock simulator, and income gap services."""

from __future__ import annotations

from pydantic import BaseModel

from termometro_inflacao.analytics.profiles import (
    HOUSEHOLD_PROFILES,
    IPCA_GROUP_CODES,
    IPCA_GROUP_NAMES,
)
from termometro_inflacao.processing.database import DuckDBManager


class MonthlyPersonalPoint(BaseModel):
    """Single monthly observation comparing personal vs. official inflation."""

    ref_month: str
    personal_pct: float
    regional_official_pct: float
    brazil_official_pct: float
    personal_12m_pct: float | None = None
    regional_official_12m_pct: float | None = None


class GroupContributionItem(BaseModel):
    """Group-level weight and cumulative contribution summary over the selected horizon."""

    group_code: str
    group_name: str
    applied_weight_pct: float
    official_latest_weight_pct: float
    cumulative_group_pct: float
    contribution_pp: float


class PersonalInflationResult(BaseModel):
    """Result payload for personalized household inflation calculation."""

    region_code: str
    region_name: str
    region_level: str
    is_headline_brazil: bool
    geographic_scope_disclosure: str
    profile_id: str
    profile_label: str
    horizon_months: int
    start_month: str
    end_month: str
    cumulative_personal_pct: float
    cumulative_regional_official_pct: float
    cumulative_brazil_official_pct: float
    delta_vs_regional_official_pp: float
    delta_vs_brazil_official_pp: float
    monthly_budget_brl: float | None = None
    monthly_budget_impact_brl: float | None = None
    applied_weights_pct: dict[str, float]
    group_contributions: list[GroupContributionItem]
    monthly_series: list[MonthlyPersonalPoint]


class ShockChannelImpact(BaseModel):
    """Single-channel pocket impact breakdown for counterfactual shock simulation."""

    channel: str
    label: str
    shock_pct: float
    effective_weight_pct: float
    official_weight_pct: float
    impact_pp: float
    monthly_cost_brl: float
    annual_cost_brl: float


class ShockSimulationResult(BaseModel):
    """Counterfactual monthly and annual budget impact of targeted price shocks."""

    region_code: str
    region_name: str
    geographic_scope_disclosure: str
    profile_id: str
    reference_weights_month: str
    monthly_budget_brl: float
    total_impact_pp: float
    total_monthly_cost_brl: float
    total_annual_cost_brl: float
    channels: list[ShockChannelImpact]


class IncomeGapPoint(BaseModel):
    """Monthly POF income-stratum inflation and low-minus-high gap point."""

    ref_month: str
    low_income_pct: float
    middle_income_pct: float
    high_income_pct: float
    ipca_headline_pct: float
    inpc_pct: float | None = None
    gap_low_minus_high_pp: float
    low_income_12m_pct: float | None = None
    high_income_12m_pct: float | None = None
    ipca_12m_pct: float | None = None
    gap_12m_pp: float | None = None


class IncomeGapSeriesResult(BaseModel):
    """Time-series response for POF income inequality inflation gap."""

    region_code: str
    region_name: str
    geographic_scope_disclosure: str
    points: list[IncomeGapPoint]


def build_geographic_disclosure(
    region_name: str,
    region_level: str,
    is_headline_brazil: bool,
) -> str:
    """Return an explicit methodological disclosure on Brazil headline vs. 16 IBGE areas."""
    if is_headline_brazil:
        return (
            f"Escopo geográfico: {region_name} ({region_level}), índice cheio nacional "
            "agregado pelo IBGE a partir das 16 áreas pesquisadas."
        )
    return (
        f"Escopo geográfico: {region_name} ({region_level}), uma das 16 áreas metropolitanas/"
        "capitais pesquisadas pelo IBGE — reflete preços e pesos locais, não a média nacional."
    )


def _fetch_region_info(db: DuckDBManager, region_code: str) -> tuple[str, str, bool]:
    rows = db.fetch_all(
        """
        SELECT region_name, region_level, is_headline_brazil
        FROM dim_region
        WHERE region_code = ?
        LIMIT 1
        """,
        [region_code],
    )
    if not rows:
        raise ValueError(f"Unknown region_code '{region_code}' in dim_region.")
    name, level, is_br = rows[0]
    return str(name), str(level), bool(is_br)


def _resolve_weights(
    profile_id: str | None,
    custom_weights: dict[str, float] | None,
) -> tuple[str, str, dict[str, float] | None]:
    if custom_weights is not None:
        if not custom_weights:
            raise ValueError("custom_weights cannot be empty.")
        unknown_keys = set(custom_weights) - set(IPCA_GROUP_CODES)
        if unknown_keys:
            raise ValueError(f"Unknown IPCA group codes in custom_weights: {sorted(unknown_keys)}")
        for code, val in custom_weights.items():
            if val < 0.0:
                raise ValueError(f"Weight for group '{code}' must be non-negative; got {val}.")
        total = float(sum(custom_weights.values()))
        if total <= 0.0:
            raise ValueError("Sum of custom_weights must be strictly positive.")
        normalized = {
            code: (float(custom_weights.get(code, 0.0)) / total) * 100.0
            for code in IPCA_GROUP_CODES
        }
        return "custom", "Cesta Personalizada", normalized

    resolved_id = profile_id or "official_ipca"
    if resolved_id not in HOUSEHOLD_PROFILES:
        raise ValueError(
            f"Unknown profile_id '{resolved_id}'. Valid profiles: {sorted(HOUSEHOLD_PROFILES)}."
        )
    profile = HOUSEHOLD_PROFILES[resolved_id]
    if profile.group_weights is None:
        return profile.profile_id, profile.label, None
    return profile.profile_id, profile.label, dict(profile.group_weights)


def _compound(rates_pct: list[float]) -> float:
    factor = 1.0
    for rate in rates_pct:
        factor *= 1.0 + rate / 100.0
    return (factor - 1.0) * 100.0


def calculate_personal_inflation(
    db: DuckDBManager,
    region_code: str = "1",
    profile_id: str | None = None,
    custom_weights: dict[str, float] | None = None,
    horizon_months: int = 12,
    monthly_budget_brl: float | None = None,
) -> PersonalInflationResult:
    """Compute personalized household inflation vs. regional and Brazil official IPCA."""
    if horizon_months < 1:
        raise ValueError(f"horizon_months must be >= 1; got {horizon_months}.")
    if monthly_budget_brl is not None and monthly_budget_brl <= 0.0:
        raise ValueError(f"monthly_budget_brl must be > 0; got {monthly_budget_brl}.")

    region_name, region_level, is_br = _fetch_region_info(db, region_code)
    resolved_profile_id, profile_label, fixed_weights = _resolve_weights(profile_id, custom_weights)
    disclosure = build_geographic_disclosure(region_name, region_level, is_br)

    headline_rows = db.fetch_all(
        """
        SELECT
            reg.ref_month,
            reg.monthly_pct AS regional_official_pct,
            br.monthly_pct AS brazil_official_pct
        FROM fact_ipca_monthly reg
        INNER JOIN fact_ipca_monthly br
            ON reg.ref_month = br.ref_month
            AND br.region_code = '1'
            AND br.item_code = '7169'
        WHERE reg.region_code = ?
          AND reg.item_code = '7169'
          AND reg.monthly_pct IS NOT NULL
        ORDER BY reg.ref_month ASC
        """,
        [region_code],
    )
    if not headline_rows:
        raise ValueError(f"No IPCA headline observations found for region_code '{region_code}'.")

    # Fetch extra months before the horizon window when available to compute trailing 12m series
    window_rows = headline_rows[-horizon_months:]
    start_month = str(window_rows[0][0])
    end_month = str(window_rows[-1][0])

    group_rows = db.fetch_all(
        """
        SELECT ref_month, item_code, monthly_pct, weight_pct
        FROM fact_ipca_monthly
        WHERE region_code = ?
          AND item_code IN (?, ?, ?, ?, ?, ?, ?, ?, ?)
          AND ref_month >= ?
          AND ref_month <= ?
          AND monthly_pct IS NOT NULL
        ORDER BY ref_month ASC, item_code ASC
        """,
        [region_code, *IPCA_GROUP_CODES, str(headline_rows[0][0]), end_month],
    )

    by_month_groups: dict[str, dict[str, tuple[float, float | None]]] = {}
    for ref_m, item_c, m_pct, w_pct in group_rows:
        month_str = str(ref_m)
        by_month_groups.setdefault(month_str, {})[str(item_c)] = (
            float(m_pct),
            float(w_pct) if w_pct is not None else None,
        )

    all_months_points: list[MonthlyPersonalPoint] = []
    for ref_m, reg_off, br_off in headline_rows:
        month_str = str(ref_m)
        reg_val = float(reg_off)
        br_val = float(br_off)
        groups_map = by_month_groups.get(month_str, {})

        if fixed_weights is None:
            personal_val = reg_val
        else:
            num = 0.0
            den = 0.0
            for g_code, g_weight in fixed_weights.items():
                if g_code in groups_map:
                    num += groups_map[g_code][0] * g_weight
                    den += g_weight
            personal_val = num / den if den > 0.0 else reg_val

        all_months_points.append(
            MonthlyPersonalPoint(
                ref_month=month_str,
                personal_pct=round(personal_val, 6),
                regional_official_pct=round(reg_val, 6),
                brazil_official_pct=round(br_val, 6),
            )
        )

    for idx in range(len(all_months_points)):
        if idx >= 11:
            p_12 = _compound([pt.personal_pct for pt in all_months_points[idx - 11 : idx + 1]])
            r_12 = _compound(
                [pt.regional_official_pct for pt in all_months_points[idx - 11 : idx + 1]]
            )
            all_months_points[idx].personal_12m_pct = round(p_12, 4)
            all_months_points[idx].regional_official_12m_pct = round(r_12, 4)

    horizon_points = all_months_points[-horizon_months:]
    cum_personal = _compound([pt.personal_pct for pt in horizon_points])
    cum_regional = _compound([pt.regional_official_pct for pt in horizon_points])
    cum_brazil = _compound([pt.brazil_official_pct for pt in horizon_points])

    latest_groups = by_month_groups.get(end_month, {})
    official_latest_weights = {
        code: (
            float(latest_groups[code][1])
            if (code in latest_groups and latest_groups[code][1] is not None)
            else 0.0
        )
        for code in IPCA_GROUP_CODES
    }
    applied_weights = (
        dict(fixed_weights) if fixed_weights is not None else dict(official_latest_weights)
    )

    horizon_month_strs = [pt.ref_month for pt in horizon_points]
    group_contributions: list[GroupContributionItem] = []
    for code in IPCA_GROUP_CODES:
        monthly_rates = [
            by_month_groups[m][code][0]
            for m in horizon_month_strs
            if m in by_month_groups and code in by_month_groups[m]
        ]
        cum_group = _compound(monthly_rates) if monthly_rates else 0.0
        if fixed_weights is not None:
            contrib_pp = sum(
                (fixed_weights[code] * by_month_groups[m][code][0]) / 100.0
                for m in horizon_month_strs
                if m in by_month_groups and code in by_month_groups[m]
            )
        else:
            contrib_pp = sum(
                ((by_month_groups[m][code][1] or 0.0) * by_month_groups[m][code][0]) / 100.0
                for m in horizon_month_strs
                if m in by_month_groups and code in by_month_groups[m]
            )
        group_contributions.append(
            GroupContributionItem(
                group_code=code,
                group_name=IPCA_GROUP_NAMES[code],
                applied_weight_pct=round(applied_weights[code], 4),
                official_latest_weight_pct=round(official_latest_weights[code], 4),
                cumulative_group_pct=round(cum_group, 4),
                contribution_pp=round(contrib_pp, 4),
            )
        )
    group_contributions.sort(key=lambda item: abs(item.contribution_pp), reverse=True)

    budget_impact = (
        round(monthly_budget_brl * cum_personal / 100.0, 2)
        if monthly_budget_brl is not None
        else None
    )

    return PersonalInflationResult(
        region_code=region_code,
        region_name=region_name,
        region_level=region_level,
        is_headline_brazil=is_br,
        geographic_scope_disclosure=disclosure,
        profile_id=resolved_profile_id,
        profile_label=profile_label,
        horizon_months=len(horizon_points),
        start_month=start_month,
        end_month=end_month,
        cumulative_personal_pct=round(cum_personal, 4),
        cumulative_regional_official_pct=round(cum_regional, 4),
        cumulative_brazil_official_pct=round(cum_brazil, 4),
        delta_vs_regional_official_pp=round(cum_personal - cum_regional, 4),
        delta_vs_brazil_official_pp=round(cum_personal - cum_brazil, 4),
        monthly_budget_brl=monthly_budget_brl,
        monthly_budget_impact_brl=budget_impact,
        applied_weights_pct={k: round(v, 4) for k, v in applied_weights.items()},
        group_contributions=group_contributions,
        monthly_series=horizon_points,
    )


def simulate_pocket_shock(
    db: DuckDBManager,
    region_code: str = "1",
    profile_id: str | None = None,
    custom_weights: dict[str, float] | None = None,
    monthly_budget_brl: float = 5000.0,
    fuel_shock_pct: float = 0.0,
    energy_shock_pct: float = 0.0,
    food_shock_pct: float = 0.0,
    rent_shock_pct: float = 0.0,
) -> ShockSimulationResult:
    """Simulate first-order monthly and annual budget impacts of targeted price shocks."""
    if monthly_budget_brl <= 0.0:
        raise ValueError(f"monthly_budget_brl must be > 0; got {monthly_budget_brl}.")

    region_name, region_level, is_br = _fetch_region_info(db, region_code)
    resolved_profile_id, _, fixed_weights = _resolve_weights(profile_id, custom_weights)
    disclosure = build_geographic_disclosure(region_name, region_level, is_br)

    latest_rows = db.fetch_all(
        """
        SELECT MAX(ref_month)
        FROM fact_ipca_monthly
        WHERE region_code = ? AND weight_pct IS NOT NULL
        """,
        [region_code],
    )
    if not latest_rows or latest_rows[0][0] is None:
        raise ValueError(f"No weight observations found for region_code '{region_code}'.")
    ref_month = str(latest_rows[0][0])

    target_codes = ("7625", "7445", "7170", "7656", "7480", "7484", "7171", "7447")
    weight_rows = db.fetch_all(
        """
        SELECT item_code, weight_pct
        FROM fact_ipca_monthly
        WHERE region_code = ?
          AND ref_month = ?
          AND item_code IN (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [region_code, ref_month, *target_codes],
    )
    off_w = {str(code): float(w or 0.0) for code, w in weight_rows}

    def _scale(group_code: str) -> float:
        if fixed_weights is None:
            return 1.0
        official_group = off_w.get(group_code, 0.0)
        if official_group <= 0.0:
            return 0.0
        return fixed_weights[group_code] / official_group

    fuel_off = off_w.get("7656", 0.0) + off_w.get("7480", 0.0)
    fuel_eff = off_w.get("7656", 0.0) * _scale("7625") + off_w.get("7480", 0.0) * _scale("7445")

    energy_off = off_w.get("7484", 0.0)
    energy_eff = energy_off * _scale("7445")

    food_off = off_w.get("7171", 0.0)
    food_eff = food_off * _scale("7170")

    rent_off = off_w.get("7447", 0.0)
    rent_eff = rent_off * _scale("7445")

    channel_specs = (
        ("fuels", "Combustíveis (Veículos + GLP)", fuel_shock_pct, fuel_eff, fuel_off),
        ("energy", "Energia Elétrica Residencial", energy_shock_pct, energy_eff, energy_off),
        ("food_at_home", "Alimentação no Domicílio", food_shock_pct, food_eff, food_off),
        ("rent_and_fees", "Aluguel e Taxas Residenciais", rent_shock_pct, rent_eff, rent_off),
    )

    channels: list[ShockChannelImpact] = []
    total_pp = 0.0
    total_monthly = 0.0
    for key, label, shock_pct, eff_w, raw_off_w in channel_specs:
        impact_pp = (eff_w * shock_pct) / 100.0
        monthly_cost = (monthly_budget_brl * impact_pp) / 100.0
        annual_cost = monthly_cost * 12.0
        total_pp += impact_pp
        total_monthly += monthly_cost
        channels.append(
            ShockChannelImpact(
                channel=key,
                label=label,
                shock_pct=round(shock_pct, 4),
                effective_weight_pct=round(eff_w, 4),
                official_weight_pct=round(raw_off_w, 4),
                impact_pp=round(impact_pp, 4),
                monthly_cost_brl=round(monthly_cost, 2),
                annual_cost_brl=round(annual_cost, 2),
            )
        )

    return ShockSimulationResult(
        region_code=region_code,
        region_name=region_name,
        geographic_scope_disclosure=disclosure,
        profile_id=resolved_profile_id,
        reference_weights_month=ref_month,
        monthly_budget_brl=monthly_budget_brl,
        total_impact_pp=round(total_pp, 4),
        total_monthly_cost_brl=round(total_monthly, 2),
        total_annual_cost_brl=round(total_monthly * 12.0, 2),
        channels=channels,
    )


def get_income_gap_series(
    db: DuckDBManager,
    region_code: str = "1",
    last_n_months: int = 24,
) -> IncomeGapSeriesResult:
    """Return POF-reweighted income stratum inflation series and low-minus-high gap."""
    if last_n_months < 1:
        raise ValueError(f"last_n_months must be >= 1; got {last_n_months}.")

    region_name, region_level, is_br = _fetch_region_info(db, region_code)
    disclosure = build_geographic_disclosure(region_name, region_level, is_br)

    rows = db.fetch_all(
        """
        SELECT
            ref_month,
            low_income_pct,
            middle_income_pct,
            high_income_pct,
            ipca_headline_pct,
            inpc_pct,
            gap_low_minus_high_pp,
            low_income_12m_pct,
            high_income_12m_pct,
            ipca_12m_pct,
            gap_12m_pp
        FROM mart_income_gap
        WHERE region_code = ?
        ORDER BY ref_month DESC
        LIMIT ?
        """,
        [region_code, last_n_months],
    )
    if not rows:
        raise ValueError(f"No income gap observations found for region_code '{region_code}'.")

    points = [
        IncomeGapPoint(
            ref_month=str(r[0]),
            low_income_pct=round(float(r[1]), 4),
            middle_income_pct=round(float(r[2]), 4),
            high_income_pct=round(float(r[3]), 4),
            ipca_headline_pct=round(float(r[4]), 4),
            inpc_pct=round(float(r[5]), 4) if r[5] is not None else None,
            gap_low_minus_high_pp=round(float(r[6]), 4),
            low_income_12m_pct=round(float(r[7]), 4) if r[7] is not None else None,
            high_income_12m_pct=round(float(r[8]), 4) if r[8] is not None else None,
            ipca_12m_pct=round(float(r[9]), 4) if r[9] is not None else None,
            gap_12m_pp=round(float(r[10]), 4) if r[10] is not None else None,
        )
        for r in reversed(rows)
    ]
    return IncomeGapSeriesResult(
        region_code=region_code,
        region_name=region_name,
        geographic_scope_disclosure=disclosure,
        points=points,
    )
