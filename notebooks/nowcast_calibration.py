"""Reactive Marimo notebook for IPCA nowcast calibration and MinTrace inspection."""

from __future__ import annotations

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import polars as pl

    from termometro_inflacao.analytics import get_nowcast_summary
    from termometro_inflacao.config import Settings
    from termometro_inflacao.processing import DuckDBManager

    settings = Settings()
    db = DuckDBManager(settings.duckdb_path, read_only=True)
    return db, get_nowcast_summary, mo, pl


@app.cell
def _(db, get_nowcast_summary, mo):
    summary = get_nowcast_summary(db, model_name="hierarchical_mintrace", last_n_backtest=36)
    mo.md(
        f"""
        # Termômetro da Inflação — Calibração de Nowcasting (U-MIDAS + MinTrace)

        - **Mês alvo:** `{summary.target_ref_month}` (as-of `{summary.as_of_date}`)
        - **Status:** live=`{summary.is_live}`
        - **Nowcast MinTrace:** `{summary.point_forecast_pct:.2f}%`
        - **IC 80% Conformal:** `[{summary.lower_80_pct}, {summary.upper_80_pct}]`
        - **IC 95% Conformal:** `[{summary.lower_95_pct}, {summary.upper_95_pct}]`
        - **Mediana Focus:** `{summary.focus_median_pct}%`
        """
    )
    return (summary,)


@app.cell
def _(mo, pl, summary):
    leaderboard_df = pl.DataFrame([row.model_dump() for row in summary.leaderboard])
    mo.ui.table(leaderboard_df, label="Leaderboard Out-of-Time (Expansivo)")
    return (leaderboard_df,)


@app.cell
def _(mo, pl, summary):
    groups_df = pl.DataFrame([row.model_dump() for row in summary.group_forecasts])
    mo.ui.table(groups_df, label="Contribuições Reconciliadas por Grupo (MinTrace)")
    return (groups_df,)


@app.cell
def _(mo, pl, summary):
    backtest_df = pl.DataFrame([row.model_dump() for row in summary.backtest_series])
    mo.ui.table(backtest_df, label="Série Out-of-Time + Bandas Conformes")
    return (backtest_df,)


if __name__ == "__main__":
    app.run()
