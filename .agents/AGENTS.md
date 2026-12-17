# Project Rules — `termometro-inflacao`

## Domain & Methodological Rigor
- This project analyzes Brazilian official inflation and cost-of-living data (IBGE/SIDRA IPCA, INPC, and POF; BCB SGS/Focus; ANP fuel price surveys) to deliver personalized household inflation, IPCA nowcasting, and shock decomposition.
- **Personalized basket & geographic scope transparency:** Personalized inflation reweights official POF/IPCA structures by household profile and geographic scope. Always disclose explicitly when metrics reflect the 16 IBGE IPCA metropolitan/capital areas vs. Brazil headline average.
- **Temporal & vintage hygiene in nowcasting:** Never leak future releases or post-cutoff data revisions into training or feature computation. Always evaluate nowcasting models using expanding or rolling out-of-time backtests, never random splits.
- **Accounting identity in shock decomposition:** Weighted item/group contributions in percentage points (p.p.) must reconcile with the headline index variation; report any rounding or aggregation residual explicitly.

## Data Architecture (Medallion Lakehouse + Feature Store)
- `data/raw/`: Immutable original downloads from official open sources (IBGE/SIDRA, BCB SGS/Focus, ANP) with collection metadata and SHA-256 checksums for auditability.
- `data/staging/`: Cleaned, typed, standardized **Delta Lake** tables (`deltalake`) validated by **Pandera** contracts (ISO reference months `YYYY-MM`, normalized IBGE geographic codes, canonical group/subitem hierarchies, numeric values) with native time travel.
- `data/marts/`: Analytical **Delta Lake** tables and **DuckDB** database (`termometro_inflacao.duckdb`) built via **Polars** and **Dagster** Software-Defined Assets & Asset Checks.
- `data/features/`: Reproducible vintage-hygienic **Delta Lake** feature tables (`feat_nowcast_vintage`) feeding U-MIDAS/MinTrace nowcasting, Conformal Prediction, personalized basket weighting, and shock decomposition modules.
- `data/published/`: Trimmed read-only snapshot (`termometro_inflacao_web.duckdb`, compact Parquet tables, and verified `bulletins.json`) for zero-backend in-browser (`DuckDB-WASM`) web deployment.

## Engineering Conventions
- Write all code, identifiers, schemas, docstrings, and Git commits in English.
- Keep `analytics/` decoupled from `api/` (FastAPI), `mcp/` (FastMCP), `agents/` (LangGraph batch editorial), and `web/` (React + DuckDB-WASM static frontend) so every consumer shares the exact same domain services.
- Validate data contracts explicitly with Pandera (Polars backend) and Dagster Asset Checks.
- Enforce deterministic numerical verification (Python fact-checker) on any LangGraph editorial output before publishing.
- Use Marimo (`.py`) instead of Jupyter `.ipynb` for exploratory research and model calibration notebooks.
- Never hardcode secrets or API keys; read runtime configuration via `termometro_inflacao.config.Settings`.
- Always use parameterized SQL queries in DuckDB.
- Run `uv run pytest` and `uv run ruff check` after every change.
