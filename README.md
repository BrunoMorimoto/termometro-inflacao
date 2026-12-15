# Termômetro Real da Inflação & Custo de Vida

Plataforma analítica aberta para acompanhar a **inflação real sentida no bolso** no Brasil, combinando dados oficiais abertos, arquitetura **Medallion** em Parquet/DuckDB e uma experiência democratizada em **2 camadas**.

## Pilares do Projeto

1. **Inflação Personalizada por Perfil e Cidade**: Reponderação da cesta de consumo (POF/IPCA) segundo perfil domiciliar (renda, composição de gastos, moradia, transporte, alimentação) e recorte geográfico das regiões pesquisadas pelo IBGE (16 áreas metropolitanas/capitais + Brasil), comparando a inflação pessoal contra o IPCA oficial.
2. **Nowcasting do IPCA**: Estimativa antecipada da variação mensal corrente com base em séries de alta frequência e indicadores líderes oficiais (combustíveis ANP, câmbio, juros, expectativas Focus e séries do BCB SGS), respeitando estritamente a disponibilidade temporal (sem vazamento de dados futuros).
3. **Decomposição de Choques Inflacionários**: Decomposição contábil em pontos percentuais (p.p.) por grupos, subitens, administrados vs. livres e choques de oferta/câmbio/energia, conciliada com o índice cheio.

## Fontes Oficiais Abertas

- **IBGE / SIDRA**: IPCA, INPC, pesos e estruturas da POF por região pesquisada e grupo/subitem.
- **Banco Central do Brasil (BCB SGS)**: Séries temporais macroeconômicas, expectativas Focus, câmbio, juros e preços monitorados.
- **ANP**: Levantamento de Preços e de Margens de Comercialização de Combustíveis (gasolina, etanol, diesel, GLP).

## Arquitetura Medallion + Feature Store

- `data/raw/`: Arquivos originais imutáveis com metadados de coleta e checksums SHA-256.
- `data/staging/`: Arquivos Parquet limpos, tipados e padronizados (meses ISO, códigos IBGE e taxonomia canônica).
- `data/marts/`: Banco analítico DuckDB (`termometro_inflacao.duckdb`) e marts em Parquet.
- `data/features/`: Tabelas temporais reproduzíveis para nowcasting, reponderação de cestas e decomposição de choques.
- `data/published/`: Snapshot enxuto somente leitura para publicação web (`termometro_inflacao_web.duckdb`).

## UX Democratizada em 2 Camadas

- **Camada 1 — Cidadão (Calculadora Pessoal)**: Linguagem direta, simulação da inflação do próprio perfil/região e tradução do impacto em reais no orçamento mensal.
- **Camada 2 — Técnico (Nowcasting & Decomposição)**: Visão analítica com decomposição em p.p., séries históricas, acompanhamento de backtests out-of-time e consumo via serviços desacoplados (`analytics/` + API FastAPI opcional).

## Estrutura do Repositório

```text
termometro-inflacao/
├── .agents/AGENTS.md               # Regras metodológicas e convenções do projeto
├── .github/workflows/ci.yml        # Pipeline CI (ruff + pytest)
├── .streamlit/config.toml          # Configuração padrão do dashboard Streamlit
├── data/                           # Camadas Medallion (raw, staging, marts, features, published)
├── docs/                           # Documentação técnica e notas metodológicas
├── models/                         # Artefatos treinados (ignorados no Git)
├── notebooks/                      # Exploração e validação pontual
├── src/termometro_inflacao/
│   ├── ingestion/                  # Conectores IBGE/SIDRA, BCB SGS, ANP
│   ├── processing/                 # Staging Parquet, DuckDBManager e marts
│   ├── features/                   # Feature store temporal
│   ├── modeling/                   # Modelos de nowcasting e decomposição
│   ├── analytics/                  # Serviços de domínio desacoplados da UI
│   ├── api/                        # Camada FastAPI (opcional)
│   ├── dashboard/                  # Interface Streamlit + Plotly em 2 camadas
│   ├── cli.py                      # CLI principal (Typer)
│   ├── config.py                   # Configurações tipadas (Pydantic Settings)
│   └── logging_config.py           # Logging estruturado
└── tests/                          # Suíte de testes automatizados (pytest)
```

## Configuração Local

Pré-requisitos: Python `>=3.12` e [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Instalar dependências (núcleo + dev + modelagem)
uv sync --group dev --group modeling

# 2. Garantir diretórios Medallion locais
uv run termometro-inflacao init-dirs

# 3. Verificar status do ambiente
uv run termometro-inflacao status

# 4. Executar linter e testes
uv run ruff check
uv run pytest -v
```
