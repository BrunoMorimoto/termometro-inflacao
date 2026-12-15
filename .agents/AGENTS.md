# Project Rules — `termometro-inflacao`

## Domain & Methodological Rigor
- This project analyzes Brazilian official inflation and cost-of-living data (IBGE/SIDRA IPCA, INPC, and POF; BCB SGS; ANP fuel price surveys) to deliver personalized household inflation, IPCA nowcasting, and shock decomposition.
- **Personalized basket & geographic scope transparency:** Personalized inflation reweights official POF/IPCA structures by household profile and geographic scope. Always disclose explicitly when metrics reflect the 16 IBGE IPCA metropolitan/capital areas vs. Brazil headline average.
- **Temporal & vintage hygiene in nowcasting:** Never leak future releases or post-cutoff data revisions into training or feature computation. Always evaluate nowcasting models using expanding or rolling out-of-time backtests, never random splits.
- **Accounting identity in shock decomposition:** Weighted item/group contributions in percentage points (p.p.) must reconcile with the headline index variation; report any rounding or aggregation residual explicitly.

## Data Architecture (Medallion + Feature Store)
- `data/raw/`: Immutable original downloads from official open sources (IBGE/SIDRA, BCB SGS, ANP) with collection metadata and SHA-256 checksums for auditability.
- `data/staging/`: Cleaned, typed, standardized Parquet files (ISO reference months `YYYY-MM`, normalized IBGE geographic codes, canonical group/subitem hierarchies, numeric values).
- `data/marts/`: Analytical DuckDB database (`termometro_inflacao.duckdb`) and Parquet marts.
- `data/features/`: Reproducible temporal feature tables feeding nowcasting, personalized basket weighting, and shock decomposition modules.
- `data/published/`: Trimmed read-only snapshot (`termometro_inflacao_web.duckdb`) for lightweight web deployment.

## Engineering Conventions
- Write all code, identifiers, schemas, docstrings, and Git commits in English.
- Keep `analytics/` decoupled from `dashboard/` so `api/` (FastAPI) and `dashboard/` (Streamlit) consume the exact same domain services.
- Never hardcode secrets or API keys; read runtime configuration via `termometro_inflacao.config.Settings`.
- Always use parameterized SQL queries in DuckDB.
- Run `uv run pytest` and `uv run ruff check` after every change.
