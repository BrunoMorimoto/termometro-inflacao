# Arquitetura do Sistema — Termômetro Real da Inflação & Custo de Vida

Este documento define a arquitetura oficial, os contratos de dados, as decisões técnicas (ADRs) e o roadmap de entrega do projeto **`termometro-inflacao`**.

## 1. Tese Arquitetural

O projeto adota uma tese orientada a **rigor metodológico + engenharia moderna sem custo de infraestrutura**:

1. **Zero-Ops Local Lakehouse:** Armazenamento local em **Delta Lake (`deltalake`)** sobre **Polars** e **DuckDB**, oferecendo transações ACID, evolução de esquema e *Time Travel* nativo (essencial para auditoria de *vintages* e revisões históricas) sem depender de Spark, JVM ou servidores pagos.
2. **Orquestração Declarativa & Contratos de Dados:** Pipeline modelado em **Dagster** (*Software-Defined Assets*) com **15 Asset Checks** ligados a contratos formais em **Pandera** (backend Polars).
3. **Modelagem Avançada em Séries Temporais & Econometria:**
   - **Nowcasting multi-frequência (`U-MIDAS` *ragged-edge*)** combinando **IPCA-15 (`7062`)**, sinais semanais (**ANP**) e diários (**BCB PTAX**, **Focus**) conforme a disponibilidade real na data de corte (`as_of_date`).
   - **Reconciliação Hierárquica (`MinTrace`)** via ecossistema **Nixtla** (`hierarchicalforecast`) garantindo coerência matemática entre os 9 grupos e o IPCA cheio a partir de resíduos *out-of-fold*.
   - **Incerteza Calibrada (`Conformal Prediction`)** produzindo *fan charts* causais (80% e 95%) auditados fora da amostra com **Winkler Score** e teste **Diebold-Mariano (HLN)** contra a mediana/dispersão do Boletim Focus.
   - **Nowcasting Regional (16 Áreas IBGE):** modelo de *spread* ancorado no `MinTrace Brasil`, usando `IPCA-15` local (*ragged-edge*, 11 áreas) e combustíveis semanais ANP por UF (16 áreas), com intervalos conformes calibrados por praça (`mart_nowcast_regional`).
   - **Decomposição em 2 Níveis:** contábil exata em pontos percentuais (p.p.) + índice de difusão próprio + regressão em forma reduzida (`OLS + HAC`) para choques macroeconômicos.
   - **Inflação Personalizada & Desigualdade:** pesos mensais oficiais INPC/IPCA por cidade (`dim_regional_stratum_weights`), reponderação POF/IPCA por perfil (`profiles.json` como fonte única), cálculo do *gap* de renda (baixa vs. alta renda) e simulador contrafactual de 1ª ordem no orçamento.
4. **Multiagentes em Lote (`LangGraph`) + *Fact-Checker* Semântico + Assistente Híbrido + `FastMCP`:**
   - Em lote, um grafo **LangGraph** (`Analista Contábil → Economista de Nowcast → Redator → Fact-Checker`) gera boletins regionais e técnicos com **trilha auditada por nó** e verificação determinística numérica + validação de polaridade verbal (*upward/downward*).
   - Na web, o assistente **"Pergunte aos Dados"** executa roteamento determinístico com *tool calling* SQL real direto no **DuckDB-WASM** (grátis e sem API key), com opção **BYOK** (Gemini em memória de aba) para perguntas abertas, enquanto o servidor `FastMCP` (5 tools) e a `FastAPI` (11 endpoints) expõem os mesmos serviços de `analytics/`.
5. **In-Browser Analytics (`DuckDB-WASM` + Web Estática):** A interface editorial em 2 camadas — **Cidadão** em português simples com popovers `?` (`InfoTip`) e explorador enxuto em 3 abas, e **Técnico & Portfólio** com métricas econométricas, rastro LangGraph e vitrine de engenharia — roda 100% no navegador via **React 19 + Vite + Tailwind + Apache ECharts (`echarts/core` *tree-shaken*) + DuckDB-WASM** sobre um snapshot compacto (`12` tabelas Parquet ZSTD, `~1,70 MB`) em `data/published/`.

---

## 2. Diagrama de Fluxo de Dados

```mermaid
flowchart TD
    SRC["Fontes Oficiais Abertas (IBGE 7060/7062/7063, BCB SGS/Focus, ANP)"]
    RAW["Camada Raw (data/raw + metadados + SHA-256)"]
    STG["Camada Staging Delta Lake (stg_ibge_ipca, stg_ibge_ipca15, stg_ibge_inpc, stg_bcb_*, stg_anp_fuels)"]
    CHK["Contratos Pandera + 15 Dagster Asset Checks"]
    MRT["Camada Marts Delta + DuckDB (dim_*, fact_*, mart_*)"]
    FTR["Feature Store Vintage + Ragged-Edge (feat_nowcast_vintage)"]
    MOD["Modelagem (U-MIDAS + MinTrace + Conformal Prediction)"]
    AGT["Multiagentes LangGraph Regionalizados (17 áreas IBGE)"]
    FCT["Fact-Checker Deterministico (Numerico + Polaridade Semantica)"]
    PUB["Snapshot Publicado (data/published/*.parquet + web.duckdb + profiles.json + bulletins.json)"]
    WEB["Frontend Editorial (React + DuckDB-WASM + ECharts + Assistente Tool-Calling)"]
    API["FastAPI (11 Endpoints REST)"]
    MCP["Servidor FastMCP (5 Tools para Agentes Externos)"]

    SRC --> RAW
    RAW --> STG
    STG --> CHK
    CHK --> MRT
    MRT --> FTR
    FTR --> MOD
    MOD --> MRT
    MRT --> AGT
    AGT --> FCT
    FCT --> MRT
    MRT --> PUB
    PUB --> WEB
    MRT --> API
    MRT --> MCP
```

---

## 3. Decisões Arquiteturais (ADRs)

| Decisão | Escolha Adotada | Alternativa Descartada | Prós | Contras / Trade-offs |
| :--- | :--- | :--- | :--- | :--- |
| **Lakehouse & Storage** | `Delta Lake (deltalake)` + `DuckDB` + `Polars` | Parquet solto; Spark/Iceberg com JVM; Postgres hospedado | *Time travel* nativo para *vintages*, ACID, zero infra/JVM, leitura direta por Polars e DuckDB | Pequeno overhead de metadados (`_delta_log`) para datasets pequenos |
| **Contratos de Dados** | `Pandera` (backend Polars) + 15 Asset Checks | Checagens ad-hoc com `assert` | Garante invariantes formais (pesos = 100%, sem vazamento futuro, conciliação em p.p.) | Exige manutenção explícita de schemas |
| **Orquestração** | `Dagster` (15 Assets & 15 Checks) | Scripts soltos via CLI; Apache Airflow | Grafo declarativo com linhagem, validação integrada e fallback `--continue-on-error` no CI | Mais estrutura inicial do que uma CLI simples |
| **Notebooks** | `Marimo` (`.py` reativo) | JupyterLab (`.ipynb` JSON) | Diff limpo no Git, execução determinística e reativa, exportável como app/script | Curva inicial curta por sintaxe própria de células |
| **Nowcasting** | `U-MIDAS` *ragged-edge* + `IPCA-15` + `MinTrace` + `Conformal` | ARIMA/LightGBM apenas no IPCA cheio | Captura IPCA-15 e sinais intra-mês sem vazamento, garante coerência e calibra *fan charts* | Exige disciplina rígida de `as_of_date` e condicionamento por disponibilidade |
| **Agentes & IA** | `LangGraph` batch regional + Fact-Checker semântico + Assistente DuckDB-WASM/BYOK + `FastMCP` | Chatbot com API key pública exposta no frontend | Custo zero em produção, rastro auditável, zero alucinação numérica, testado em `pytest` | No modo gratuito offline, o assistente atende domínios mapeados (perguntas livres requerem BYOK) |
| **Apresentação Web** | `React + Vite + Tailwind + ECharts (tree-shaken) + DuckDB-WASM` | `Streamlit`; backend pago | Experiência editorial de produto, sliders travados instantâneos e hospedagem gratuita no Pages | Introduz camada `web/` TypeScript com suíte própria (`Vitest`) |

### O que deixamos fora de propósito
- **Spark / Databricks / Airflow:** complexidade operacional desproporcional para séries macroeconômicas de dezenas de megabytes.
- **Banco relacional hospedado (Postgres/Timescale):** adicionaria custo ou dependência de servidor para um volume que roda inteiro via DuckDB-WASM no navegador.
- **Deep Learning pesado (Transformers/LSTM) no IPCA:** séries mensais macroeconômicas (~80 pontos desde 2020) são melhor atendidas por modelos lineares regularizados, `U-MIDAS`, *boosting* raso e reconciliação hierárquica.

---

## 4. Catálogo de Fontes Oficiais

1. **IBGE / SIDRA:**
   - **Tabela `7060` (IPCA — jan/2020 em diante):** Brasil + 16 regiões metropolitanas/capitais; índice geral, 9 grupos, subgrupos, itens e subitens; variação mensal (%) e peso mensal (%).
   - **Tabela `7062` (IPCA-15 — fev/2020 em diante):** Prévia intra-mês (divulgada ~dia 25) para índice geral e 9 grupos, usada com condicionamento *ragged-edge* no nowcasting.
   - **Tabela `7063` (INPC — jan/2020 em diante):** Recorte de menor renda (1 a 5 salários mínimos) para comparação e validação de sensibilidade por faixa de renda.
2. **Banco Central do Brasil (BCB SGS & Olinda Focus):**
   - Séries diárias e mensais via SGS: `PTAX venda (1)`, `Selic meta (432)`, `IBC-Br dessazonalizado (24363)`, livres vs. monitorados e núcleos oficiais.
   - API Olinda Focus: expectativas diárias (mediana, desvio-padrão e quartis) para IPCA em `t` e `t+1`.
3. **ANP (Levantamento de Preços de Combustíveis):**
   - Séries semanais de preços médios ao consumidor (gasolina comum, etanol hidratado, diesel S10 e GLP P13) por Brasil e UFs.

---

## 5. Esquemas Canônicos das Camadas Medallion

### 5.1 `data/raw/` (Imutável)
- Arquivos originais brutos (JSON/XLSX) particionados por fonte e data de coleta, acompanhados de manifesto JSON com `source`, `endpoint`, `collected_at_utc`, `sha256` e `http_status`.

### 5.2 `data/staging/` (Delta Lake)
- `stg_ibge_ipca`: `(ref_month, region_code, region_name, region_level, item_code, item_name, hierarchy_level, parent_item_code, monthly_pct, ytd_pct, yoy_12m_pct, weight_pct, vintage_date)`
- `stg_ibge_ipca15`: `(ref_month, region_code, region_name, region_level, item_code, item_name, hierarchy_level, parent_item_code, monthly_pct, ytd_pct, yoy_12m_pct, weight_pct, vintage_date)`
- `stg_ibge_inpc`: mesma estrutura canônica IBGE para índice geral e 9 grupos do INPC.
- `stg_bcb_sgs`: `(series_id, series_name, ref_date, value, frequency, vintage_date)`
- `stg_bcb_focus`: `(indicator, ref_month, report_date, calc_base, median, mean, std_dev, min_val, max_val, respondents, vintage_date)`
- `stg_anp_fuels`: `(week_start, week_end, scope_level, region_code, state_uf, product, unit, avg_price_brl, std_price_brl, min_price_brl, max_price_brl, sample_count, vintage_date)`

### 5.3 `data/marts/` (Delta Lake + DuckDB `termometro_inflacao.duckdb`)
- `dim_region`, `dim_item`, `fact_ipca_monthly`, `fact_inpc_monthly`, `fact_macro_daily`, `fact_anp_weekly`
- `mart_shock_decomposition`: conciliação exata em p.p. por hierarquia, livres vs. monitorados e categorias analíticas.
- `mart_diffusion_index`: percentual de subitens (nível 4) com variação positiva e média móvel 3m.
- `mart_income_gap`: variação mensal e acumulada 12m por estrato POF (baixa, média, alta renda) vs. IPCA e INPC.
- `mart_structural_shocks`: regressão em forma reduzida (`OLS + Newey-West HAC`) explicando IPCA Brasil via inércia, combustíveis, câmbio, atividade e juros.
- `mart_nowcast_runs`, `mart_nowcast_group_forecasts`, `mart_nowcast_metrics`, `mart_nowcast_regional`: histórico out-of-time nacional e regional (16 áreas IBGE), contribuições reconciliadas `MinTrace`, bandas conformes, `Winkler 80%/95%` e `DM-HLN`.
- `dim_regional_stratum_weights`: pesos mensais oficiais INPC (`1–5 SM`), IPCA (`1–40 SM`) e estrato derivado `>5 SM` por região.
- `mart_editorial_bulletins`: boletins verificados com `agent_trace_json` e `fact_check_audit_json`.

### 5.4 `data/features/` (Delta Lake — *Vintage Hygiene*)
- `feat_nowcast_vintage`: chave `(target_ref_month, as_of_date, item_code)` incluindo sinais `Focus`, `ANP`, `PTAX`, `Selic`, `IBC-Br` e `IPCA-15` (`ipca15_curr_value`, `ipca15_lag1_value`, `ipca15_curr_headline_pct`).
  - Regra inviolável: `max_source_date_used <= as_of_date`.

### 5.5 `data/published/` (Snapshot Público Enxuto)
- Exportação compacta em Parquet ZSTD (`12` tabelas, `~1,70 MB`), `termometro_inflacao_web.duckdb` somente leitura, `manifest.json`, `profiles.json` e `bulletins.json` (`18` boletins regionais auditados) com trilha multiagente e auditoria numérica 1-para-1.

---

## 6. Roadmap Executado (Fases 0 a 5 + Hardening)

Todas as 6 fases previstas foram implementadas, verificadas e endurecidas:

- **Fase 0 — Arquitetura & Base:** Concluída (`DeltaLakeManager` com *Time Travel*, `Dagster`, governança).
- **Fase 1 — Ingestão, Lakehouse & Contratos:** Concluída (`IBGE 7060/7062/7063`, `BCB SGS/Focus`, `ANP`, contratos Pandera e 6 staging checks).
- **Fase 2 — Analytics Core (Pilares 1 e 3):** Concluída (cesta personalizada com `profiles.json`, *gap* de renda, simulador de choques, decomposição contábil exata, difusão e regressão OLS+HAC).
- **Fase 3 — Nowcasting & Incerteza (Pilar 2):** Concluída (`feat_nowcast_vintage` + `IPCA-15` *ragged-edge* + `U-MIDAS` + `MinTrace` + `Conformal Prediction` + notebook Marimo).
- **Fase 4 — Agentes Multiagentes, FastMCP & FastAPI:** Concluída (`LangGraph` multi-região + *Fact-Checker* numérico/semântico + `FastMCP` 5 tools + `FastAPI` 11 endpoints).
- **Fase 5 — Produto Web Editorial & Automação:** Concluída (`React + ECharts tree-shaken + DuckDB-WASM`, assistente *Pergunte aos Dados*, vitrine *Arquitetura, Agentes & MCP*, `Vitest`, `Playwright` e workflows GitHub Actions).
- **v2.0–v2.3 — Rigor Regional, UX Cidadã & Release Final:** Pesos mensais oficiais INPC/IPCA por cidade, nowcasting regional das 16 áreas IBGE, métricas `Winkler` e `DM-HLN`, separação de linguagem Cidadão vs. Técnico com popovers `?` (`InfoTip` responsivos no mobile), explorador em 3 abas, assistente regional sem jargões e boletins cidadãos polidos.
