# Termômetro Real da Inflação & Custo de Vida

[![CI](https://github.com/BrunoMorimoto/termometro-inflacao/actions/workflows/ci.yml/badge.svg)](https://github.com/BrunoMorimoto/termometro-inflacao/actions/workflows/ci.yml)
[![Deploy Static Web App to GitHub Pages](https://github.com/BrunoMorimoto/termometro-inflacao/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/BrunoMorimoto/termometro-inflacao/actions/workflows/deploy-pages.yml)
[![Update Data & Published Snapshot](https://github.com/BrunoMorimoto/termometro-inflacao/actions/workflows/update-data.yml/badge.svg)](https://github.com/BrunoMorimoto/termometro-inflacao/actions/workflows/update-data.yml)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![DuckDB-WASM](https://img.shields.io/badge/Analytics-DuckDB--WASM-FFF000?logo=duckdb&logoColor=black)

> **Aplicação interativa no ar (zero backend, 100% no navegador):**
> **[https://brunomorimoto.github.io/termometro-inflacao/](https://brunomorimoto.github.io/termometro-inflacao/)**

Plataforma analítica aberta para acompanhar a **inflação real sentida no bolso** no Brasil, combinando dados oficiais abertos, arquitetura **Lakehouse Medallion** (`Delta Lake` + `Polars` + `DuckDB`), orquestração declarativa (`Dagster` + `Pandera`), modelagem avançada de séries temporais (`U-MIDAS` *ragged-edge* + `MinTrace` + `Conformal Prediction`), boletins multiagentes auditados (`LangGraph` + *Fact-Checker* numérico e semântico), servidor `FastMCP` e interface estática **In-Browser Analytics** (`DuckDB-WASM` + `ECharts`).

Consulte a documentação completa de arquitetura, contratos de dados e decisões técnicas em [docs/architecture.md](docs/architecture.md).

## Visão Geral da Interface

| Camada Cidadão — Calculadora por Cidade, Perfil & R\$ | Camada Técnica — Nowcasting U-MIDAS + MinTrace & Backtest |
| :---: | :---: |
| ![Calculadora Cidadão](docs/assets/citizen-calculator.png) | ![Nowcasting e Backtest Técnico](docs/assets/technical-nowcast.png) |

| Assistente Interativo ("Pergunte aos Dados") |
| :---: |
| ![Assistente Interativo](docs/assets/agent-assistant.png) |

## Pilares do Projeto

1. **Inflação Personalizada por Perfil, Cidade e Desigualdade**: Reponderação da cesta de consumo (POF/IPCA e pesos mensais oficiais INPC/IPCA por cidade) segundo perfil domiciliar (`profiles.json` como fonte única) e recorte geográfico das 16 áreas metropolitanas/capitais IBGE + Brasil, traduzindo variações em **poder de compra**, **custo extra em R\$/mês**, **reposição salarial**, histórico de *gap* de renda (baixa vs. alta renda) e simulador contrafactual de choques no orçamento, com **UX separada por público** (Camada Cidadão em português simples com botões `?` `InfoTip`, explorador em 3 abas e respostas regionais do Assistente; Camada Técnico com métricas completas).
2. **Nowcasting Multi-Frequência & Hierárquico do IPCA**: Estimativa antecipada da variação mensal corrente com modelos `U-MIDAS` (integrando **IPCA-15 `7062`** com condicionamento *ragged-edge*, **ANP** semanal e **BCB Focus/PTAX** diários) + reconciliação hierárquica `MinTrace` (`Nixtla`) + intervalos calibrados por `Conformal Prediction` (*fan charts*), com *vintage hygiene* rigorosa e *backtest out-of-time*.
3. **Decomposição em 2 Níveis (Contábil + Difusão + Forma Reduzida)**: Decomposição contábil exata em pontos percentuais (p.p.) conciliada com o índice cheio, índice de difusão próprio (*"X em cada 10 produtos"*) e decomposição econométrica em forma reduzida (`OLS + Newey-West HAC`) separando inércia, câmbio, combustíveis, atividade e juros.

## Resultados Reais (*Out-of-Time* · 58 meses)

Avaliação estritamente expansiva fora da amostra (`2022-02` a `2026-11`) com higiene de *vintage* sobre o IPCA Brasil, usando foco *ragged-edge* para incorporar o IPCA-15 (`7062`) apenas quando já divulgado até a data de corte:

| Modelo | RMSE (p.p.) | MAE (p.p.) | Direção (%) | Cobertura 80% / 95% | Winkler 80% | DM p-valor vs. Focus | Skill vs. Focus |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **U-MIDAS Ridge (Direto)** | **0,1152** | 0,0893 | **96,6%** | 93,5% / 95,7% | 0,3984 | 0,739 | **+6,37%** |
| **U-MIDAS + MinTrace (Hierárquico)** | 0,1182 | **0,0880** | 94,8% | **95,7% / 97,8%** | **0,3899** | 0,835 | **+3,94%** |
| **BCB Focus (Mediana)** | 0,1231 | 0,0843 | 96,6% | 87,0% / 95,7% | 0,4342 | — (ref.) | 0,00% |

> **Leitura estatística:** Em 58 meses *out-of-time*, `U-MIDAS Ridge` e `U-MIDAS + MinTrace` atingem RMSE pontual menor que a mediana Focus (`+6,37%` e `+3,94%` de skill), com teste de **Diebold-Mariano ajustado por Harvey-Leybourne-Newbold** (`DM p > 0,70`) mostrando paridade estatística com o consenso de mercado, enquanto o **Winkler Score 80% (`0,3899` vs. `0,4342`)** e **95% (`0,5115` vs. `0,8391`)** evidenciam bandas conformes substancialmente mais eficientes e calibradas.

### Nowcasting Regional (16 Áreas IBGE · v2.0)

Usando modelo de *spread* sobre a âncora `MinTrace Brasil` com condicionamento *ragged-edge* de **IPCA-15 local (`7062`)** e preços semanais **ANP por UF**:

- **11 áreas com IPCA-15 local:** **`+17,41%` de skill médio** vs. usar apenas a âncora Brasil (11/11 superaram o benchmark nacional; destaques: **Salvador `+27,9%`**, **Fortaleza `+26,0%`**, **Brasília `+22,2%`**, **Porto Alegre `+20,5%`** e **Belo Horizonte `+19,4%`**).
- **5 áreas sem IPCA-15 (âncora Brasil + ANP UF):** **`-1,54%` de skill médio** (`Aracaju +7,4%`; demais próximas da âncora nacional, reportadas explicitamente na UI com badge metodológico).

## Fontes Oficiais Abertas

- **IBGE / SIDRA**: IPCA (tabela `7060`, todos os 457 itens e 17 áreas), **IPCA-15** (`7062`, prévia intra-mês para os 9 grupos e índice geral) e **INPC** (`7063`).
- **Banco Central do Brasil (BCB SGS & Olinda Focus)**: Séries diárias/mensais (`PTAX 1`, `Selic 432`, `IBC-Br 24363`, livres vs. monitorados, núcleos) e expectativas diárias Focus (`ExpectativaMercadoMensais`).
- **ANP**: Levantamento semanal de preços ao consumidor de combustíveis (gasolina comum, etanol hidratado, diesel S10 e GLP P13) por Brasil e UFs.

## Arquitetura Lakehouse Medallion + Multiagentes + Consumo

- `data/raw/`: Arquivos originais imutáveis com metadados de coleta e checksums SHA-256.
- `data/staging/`: Tabelas **Delta Lake** limpas, tipadas e validadas com **Pandera** (com *Time Travel* nativo).
- `data/marts/`: Tabelas **Delta Lake** e banco analítico **DuckDB** (`termometro_inflacao.duckdb`) orquestrados via **Dagster** (**15 assets e 15 asset checks**).
- `data/features/`: Feature store temporal em **Delta Lake** (`feat_nowcast_vintage`) com bloqueio estrito de vazamento futuro.
- `data/published/`: Snapshot compacto somente leitura (`*.parquet` ZSTD, `termometro_inflacao_web.duckdb`, `manifest.json`, `profiles.json` e `bulletins.json` com **18 boletins regionais auditados**) para o app web em **DuckDB-WASM**.
- **Multiagentes & Tool Calling:** Grafo batch em **LangGraph** (`Analista Contábil → Economista de Nowcast → Redator → Fact-Checker` numérico e semântico) gerando boletins para Brasil + todas as 16 regiões IBGE com rastreabilidade completa na UI; assistente interativo **"Pergunte aos Dados"** no navegador (ferramentas SQL determinísticas em DuckDB-WASM sem custo + modo opcional BYOK Gemini); API REST (`FastAPI`) e servidor `FastMCP` com 5 tools.

## Premissas e Limitações Metodológicas

- **Estratos regionais oficiais INPC/IPCA:** *Baixa Renda* (1–5 SM) e *Média Oficial* (1–40 SM) utilizam os pesos mensais reais publicados pelo IBGE para cada uma das 16 áreas + Brasil (`dim_regional_stratum_weights`); o estrato *Alta Renda* (`>5 SM`) é derivado algebricamente via participação `θ = 0,42` da POF 2017–2018, enquanto os 3 perfis de estilo de vida (*Renda Média*, *Aluguel + Carro/Bus*, *Família + Escola*) permanecem estilizados.
- **Choques contrafactuais de 1ª ordem:** O simulador mede o impacto contábil direto dos pesos, sem modelar repasses indiretos em frete ou cadeia produtiva.
- **Forma reduzida vs. causalidade estrutural:** A regressão `OLS + HAC` reflete associações empíricas em forma reduzida, não identificação estrutural SVAR.
- **Séries revisáveis:** O histórico do `IBC-Br` retornado pela API do SGS já contém revisões retroativas do BCB; todas as demais datas de corte respeitam estritamente `max_source_date_used <= as_of_date`.

## Estrutura do Repositório

```text
termometro-inflacao/
├── .agents/AGENTS.md               # Regras metodológicas e convenções do projeto
├── .github/workflows/              # CI (Python + Web), atualização automática e deploy Pages
├── data/                           # Camadas Medallion (raw, staging, marts, features, published)
├── docs/architecture.md            # Arquitetura, ADRs, contratos e roadmap
├── models/                         # Artefatos treinados (ignorados no Git)
├── notebooks/                      # Notebooks reativos Marimo (.py)
├── src/termometro_inflacao/
│   ├── ingestion/                  # Conectores IBGE/SIDRA (7060, 7062, 7063), BCB SGS/Focus, ANP
│   ├── processing/                 # DeltaLakeManager, DuckDBManager, contratos, marts e publisher
│   ├── orchestration/              # 15 Assets & 15 Asset Checks (Dagster)
│   ├── features/                   # Feature store com vintage hygiene + IPCA-15
│   ├── modeling/                   # U-MIDAS ragged-edge, Nixtla MinTrace e Conformal Prediction
│   ├── analytics/                  # Serviços de domínio desacoplados e catálogo de perfis
│   ├── agents/                     # Multiagentes LangGraph + Fact-Checker numérico/semântico
│   ├── mcp/                        # Servidor FastMCP para agentes externos (5 tools)
│   ├── api/                        # Camada FastAPI (11 endpoints REST)
│   ├── cli.py                      # CLI principal (Typer)
│   ├── config.py                   # Configurações tipadas (Pydantic Settings)
│   └── logging_config.py           # Logging estruturado
├── web/                            # App estático React + Vite + ECharts (tree-shaken) + DuckDB-WASM
└── tests/                          # Suíte de testes automatizados Python (pytest)
```

## Execução Local Ponta a Ponta

Pré-requisitos: Python `>=3.12`, [`uv`](https://docs.astral.sh/uv/) e Node.js `>=20` (para `web/`).

```bash
# 1. Instalar dependências Python
uv sync --all-groups

# 2. Inicializar diretórios e executar pipeline completo
uv run termometro-inflacao init-dirs
uv run termometro-inflacao ingest --source all --start-year 2020
uv run termometro-inflacao build-marts
uv run termometro-inflacao run-nowcast
uv run termometro-inflacao generate-bulletins --all-regions --writer-mode auto
uv run termometro-inflacao publish-snapshot

# 3. Verificar status, linter e testes Python
uv run termometro-inflacao status
uv run ruff check
uv run pytest -v

# 4. Serviços e UI opcionais
uv run dagster dev                     # UI do Dagster (linhagem + 15 asset checks)
uv run termometro-inflacao serve-api   # API REST FastAPI (http://127.0.0.1:8000/docs)
uv run termometro-inflacao serve-mcp   # Servidor FastMCP via stdio
uv run marimo edit notebooks/nowcast_calibration.py

# 5. Frontend estático In-Browser (React + DuckDB-WASM + ECharts)
cd web
npm install
npm run test     # Testes unitários (Vitest)
npm run dev      # Desenvolvimento local (http://localhost:5173)
npm run build    # Typecheck + build de produção em web/dist/
npm run test:e2e # Smoke test E2E no Chromium com DuckDB-WASM (Playwright)
```

## Automação no GitHub Actions

- [ci.yml](.github/workflows/ci.yml): executa `ruff check` + `pytest -v` (Python) e `npm run test` + `npm run build` + smoke test E2E no Chromium (`Playwright` validando inicialização do DuckDB-WASM, gráficos e tool calling) em cada push/PR.
- [update-data.yml](.github/workflows/update-data.yml): roda semanalmente (e sob demanda), atualiza ingestão (`--continue-on-error` preservando última Delta válida em falhas transitórias de fonte externa), marts e nowcast, valida os **15 Dagster asset checks**, compara semanticamente o conteúdo analítico dos Parquets publicados (ignorando `run_id` e `as_of_date`) e só regenera os 18 boletins Gemini e faz commit quando há dado econômico novo.
- [deploy-pages.yml](.github/workflows/deploy-pages.yml): empacota `web/dist/` com os Parquets e JSONs (`manifest.json`, `profiles.json`, `bulletins.json`) de `data/published/` e publica no GitHub Pages em pushes na `main` ou automaticamente via `workflow_run` após atualização semanal de dados.

## Licença

Distribuído sob a licença [MIT](LICENSE).
