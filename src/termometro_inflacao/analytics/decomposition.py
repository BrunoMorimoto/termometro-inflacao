"""Decoupled accounting shock decomposition, diffusion index, and structural shock services."""

from __future__ import annotations

from pydantic import BaseModel

from termometro_inflacao.analytics.personal_inflation import build_geographic_disclosure
from termometro_inflacao.processing.database import DuckDBManager


class ContributionEntry(BaseModel):
    """Single item/group accounting contribution in percentage points (p.p.)."""

    item_code: str
    item_name: str
    hierarchy_level: int
    group_code: str
    group_name: str
    analytical_category: str
    monitorado_flag: bool
    weight_pct: float
    monthly_pct: float
    contribution_pp: float


class CategoryContributionSummary(BaseModel):
    """Aggregated p.p. contribution grouped by analytical shock category."""

    analytical_category: str
    weight_pct: float
    contribution_pp: float


class FreeAdministeredSummary(BaseModel):
    """Split of accounted p.p. contributions into free vs. administered prices."""

    free_weight_pct: float
    free_pp: float
    administered_weight_pct: float
    administered_pp: float


class ShockDecompositionResult(BaseModel):
    """Exact accounting shock decomposition reconciled against headline IPCA."""

    ref_month: str
    region_code: str
    region_name: str
    region_level: str
    is_headline_brazil: bool
    geographic_scope_disclosure: str
    hierarchy_level: int
    headline_pct: float
    explained_sum_pp: float
    residual_pp: float
    free_vs_administered: FreeAdministeredSummary
    by_category: list[CategoryContributionSummary]
    top_upward_contributors: list[ContributionEntry]
    top_downward_contributors: list[ContributionEntry]
    items: list[ContributionEntry]


class DiffusionPoint(BaseModel):
    """Monthly IPCA subitem diffusion observation."""

    ref_month: str
    total_subitems: int
    positive_subitems: int
    negative_subitems: int
    zero_subitems: int
    diffusion_pct: float
    diffusion_3m_ma_pct: float


class DiffusionSeriesResult(BaseModel):
    """Time-series response for the IPCA subitem diffusion index."""

    region_code: str
    region_name: str
    geographic_scope_disclosure: str
    points: list[DiffusionPoint]


class StructuralShockPoint(BaseModel):
    """Monthly OLS+HAC structural shock attribution for Brazil headline IPCA."""

    ref_month: str
    headline_pct: float
    baseline_pp: float
    inertia_pp: float
    fx_passthrough_pp: float
    fuel_shock_pp: float
    activity_pp: float
    monetary_pp: float
    fitted_pct: float
    idiosyncratic_pp: float


class StructuralShocksResult(BaseModel):
    """Econometric structural shock decomposition series with model diagnostics."""

    region_code: str
    region_name: str
    r_squared: float
    adj_r_squared: float
    n_obs: int
    methodology_note: str
    points: list[StructuralShockPoint]


def get_shock_decomposition(
    db: DuckDBManager,
    ref_month: str | None = None,
    region_code: str = "1",
    hierarchy_level: int = 1,
    top_n: int = 10,
) -> ShockDecompositionResult:
    """Return exact p.p. accounting decomposition reconciled with headline IPCA."""
    if hierarchy_level not in (1, 2, 3, 4):
        raise ValueError(f"hierarchy_level must be 1, 2, 3, or 4; got {hierarchy_level}.")
    if top_n < 1:
        raise ValueError(f"top_n must be >= 1; got {top_n}.")

    region_rows = db.fetch_all(
        """
        SELECT region_name, region_level, is_headline_brazil
        FROM dim_region
        WHERE region_code = ?
        LIMIT 1
        """,
        [region_code],
    )
    if not region_rows:
        raise ValueError(f"Unknown region_code '{region_code}' in dim_region.")
    region_name, region_level, is_br = (
        str(region_rows[0][0]),
        str(region_rows[0][1]),
        bool(region_rows[0][2]),
    )
    disclosure = build_geographic_disclosure(region_name, region_level, is_br)

    resolved_month = ref_month
    if resolved_month is None:
        max_rows = db.fetch_all(
            """
            SELECT MAX(ref_month)
            FROM mart_shock_decomposition
            WHERE region_code = ? AND hierarchy_level = ?
            """,
            [region_code, hierarchy_level],
        )
        if not max_rows or max_rows[0][0] is None:
            raise ValueError(
                f"No shock decomposition data for region_code='{region_code}', "
                f"hierarchy_level={hierarchy_level}."
            )
        resolved_month = str(max_rows[0][0])

    rows = db.fetch_all(
        """
        SELECT
            item_code,
            item_name,
            hierarchy_level,
            group_code,
            group_name,
            analytical_category,
            monitorado_flag,
            weight_pct,
            monthly_pct,
            contribution_pp,
            headline_pct,
            level_sum_pp,
            residual_pp
        FROM mart_shock_decomposition
        WHERE ref_month = ?
          AND region_code = ?
          AND hierarchy_level = ?
        ORDER BY contribution_pp DESC, item_code ASC
        """,
        [resolved_month, region_code, hierarchy_level],
    )
    if not rows:
        raise ValueError(
            f"No shock decomposition rows for ref_month='{resolved_month}', "
            f"region_code='{region_code}', hierarchy_level={hierarchy_level}."
        )

    headline_pct = float(rows[0][10])
    explained_sum_pp = float(rows[0][11])
    residual_pp = float(rows[0][12])

    entries: list[ContributionEntry] = []
    cat_weights: dict[str, float] = {}
    cat_contribs: dict[str, float] = {}
    free_w = 0.0
    free_pp = 0.0
    adm_w = 0.0
    adm_pp = 0.0

    for rec in rows:
        category = str(rec[5])
        is_adm = bool(rec[6])
        w_pct = float(rec[7])
        m_pct = float(rec[8])
        c_pp = float(rec[9])

        entries.append(
            ContributionEntry(
                item_code=str(rec[0]),
                item_name=str(rec[1]),
                hierarchy_level=int(rec[2]),
                group_code=str(rec[3]),
                group_name=str(rec[4]),
                analytical_category=category,
                monitorado_flag=is_adm,
                weight_pct=round(w_pct, 4),
                monthly_pct=round(m_pct, 4),
                contribution_pp=round(c_pp, 6),
            )
        )
        cat_weights[category] = cat_weights.get(category, 0.0) + w_pct
        cat_contribs[category] = cat_contribs.get(category, 0.0) + c_pp
        if is_adm:
            adm_w += w_pct
            adm_pp += c_pp
        else:
            free_w += w_pct
            free_pp += c_pp

    by_category = [
        CategoryContributionSummary(
            analytical_category=cat,
            weight_pct=round(cat_weights[cat], 4),
            contribution_pp=round(cat_contribs[cat], 6),
        )
        for cat in sorted(cat_contribs, key=lambda c: abs(cat_contribs[c]), reverse=True)
    ]

    top_upward = [e for e in entries if e.contribution_pp > 0.0][:top_n]
    downward_sorted = sorted(entries, key=lambda e: (e.contribution_pp, e.item_code))
    top_downward = [e for e in downward_sorted if e.contribution_pp < 0.0][:top_n]

    return ShockDecompositionResult(
        ref_month=resolved_month,
        region_code=region_code,
        region_name=region_name,
        region_level=region_level,
        is_headline_brazil=is_br,
        geographic_scope_disclosure=disclosure,
        hierarchy_level=hierarchy_level,
        headline_pct=round(headline_pct, 4),
        explained_sum_pp=round(explained_sum_pp, 6),
        residual_pp=round(residual_pp, 6),
        free_vs_administered=FreeAdministeredSummary(
            free_weight_pct=round(free_w, 4),
            free_pp=round(free_pp, 6),
            administered_weight_pct=round(adm_w, 4),
            administered_pp=round(adm_pp, 6),
        ),
        by_category=by_category,
        top_upward_contributors=top_upward,
        top_downward_contributors=top_downward,
        items=entries,
    )


def get_diffusion_series(
    db: DuckDBManager,
    region_code: str = "1",
    last_n_months: int = 24,
) -> DiffusionSeriesResult:
    """Return IPCA subitem diffusion index (% of subitems with positive monthly change)."""
    if last_n_months < 1:
        raise ValueError(f"last_n_months must be >= 1; got {last_n_months}.")

    region_rows = db.fetch_all(
        """
        SELECT region_name, region_level, is_headline_brazil
        FROM dim_region
        WHERE region_code = ?
        LIMIT 1
        """,
        [region_code],
    )
    if not region_rows:
        raise ValueError(f"Unknown region_code '{region_code}' in dim_region.")
    region_name, region_level, is_br = (
        str(region_rows[0][0]),
        str(region_rows[0][1]),
        bool(region_rows[0][2]),
    )
    disclosure = build_geographic_disclosure(region_name, region_level, is_br)

    rows = db.fetch_all(
        """
        SELECT
            ref_month,
            total_subitems,
            positive_subitems,
            negative_subitems,
            zero_subitems,
            diffusion_pct,
            diffusion_3m_ma_pct
        FROM mart_diffusion_index
        WHERE region_code = ?
        ORDER BY ref_month DESC
        LIMIT ?
        """,
        [region_code, last_n_months],
    )
    if not rows:
        raise ValueError(f"No diffusion observations found for region_code '{region_code}'.")

    points = [
        DiffusionPoint(
            ref_month=str(r[0]),
            total_subitems=int(r[1]),
            positive_subitems=int(r[2]),
            negative_subitems=int(r[3]),
            zero_subitems=int(r[4]),
            diffusion_pct=round(float(r[5]), 2),
            diffusion_3m_ma_pct=round(float(r[6]), 2),
        )
        for r in reversed(rows)
    ]
    return DiffusionSeriesResult(
        region_code=region_code,
        region_name=region_name,
        geographic_scope_disclosure=disclosure,
        points=points,
    )


def get_structural_shocks(
    db: DuckDBManager,
    last_n_months: int = 24,
) -> StructuralShocksResult:
    """Return OLS+HAC structural shock attribution series for Brazil headline IPCA."""
    if last_n_months < 1:
        raise ValueError(f"last_n_months must be >= 1; got {last_n_months}.")

    rows = db.fetch_all(
        """
        SELECT
            ref_month,
            headline_pct,
            baseline_pp,
            inertia_pp,
            fx_passthrough_pp,
            fuel_shock_pp,
            activity_pp,
            monetary_pp,
            fitted_pct,
            idiosyncratic_pp,
            r_squared,
            adj_r_squared,
            n_obs
        FROM mart_structural_shocks
        ORDER BY ref_month DESC
        LIMIT ?
        """,
        [last_n_months],
    )
    if not rows:
        raise ValueError("No rows found in mart_structural_shocks.")

    r_sq = float(rows[0][10])
    adj_r_sq = float(rows[0][11])
    n_obs = int(rows[0][12])

    points = [
        StructuralShockPoint(
            ref_month=str(r[0]),
            headline_pct=round(float(r[1]), 4),
            baseline_pp=round(float(r[2]), 4),
            inertia_pp=round(float(r[3]), 4),
            fx_passthrough_pp=round(float(r[4]), 4),
            fuel_shock_pp=round(float(r[5]), 4),
            activity_pp=round(float(r[6]), 4),
            monetary_pp=round(float(r[7]), 4),
            fitted_pct=round(float(r[8]), 4),
            idiosyncratic_pp=round(float(r[9]), 4),
        )
        for r in reversed(rows)
    ]

    return StructuralShocksResult(
        region_code="1",
        region_name="Brasil",
        r_squared=round(r_sq, 4),
        adj_r_squared=round(adj_r_sq, 4),
        n_obs=n_obs,
        methodology_note=(
            "Atribuição econométrica estimada via OLS com erros-padrão HAC (Newey-West) sobre "
            "o IPCA Brasil cheio (inércia t-1, câmbio PTAX, combustíveis ANP, IBC-Br t-1 e "
            "Selic t-3). Distinta da decomposição contábil exata por pesos do IBGE; "
            "fitted_pct + idiosyncratic_pp reconcilia exatamente com headline_pct."
        ),
        points=points,
    )
