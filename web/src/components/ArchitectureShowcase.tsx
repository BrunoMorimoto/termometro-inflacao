import {
  ArrowRight,
  Bot,
  Check,
  Copy,
  Cpu,
  Database,
  FileCode2,
  GitBranch,
  Layers,
  ShieldCheck,
  Terminal,
  Wrench,
} from "lucide-react";
import { useState } from "react";
import type { BulletinItem, PublishedManifest } from "../lib/duckdb";
import { formatDatePtBr, formatMonthMedium } from "../lib/format";
import { MultiAgentBulletin } from "./MultiAgentBulletin";

interface ArchitectureShowcaseProps {
  manifest: PublishedManifest | null;
  technicalBulletin: BulletinItem | undefined;
}

const PIPELINE_STAGES = [
  {
    step: "01 · Raw Store",
    title: "Fontes Oficiais + SHA-256",
    desc: "Conectores resilientes para IBGE SIDRA (7060/7063), BCB SGS/Focus Olinda e pesquisas semanais ANP com manifesto imutável.",
    tech: ["IBGE SIDRA", "BCB Olinda", "ANP XLSX", "SHA-256"],
    icon: Database,
  },
  {
    step: "02 · Staging",
    title: "Delta Lake + Contratos Pandera",
    desc: "Tabelas Delta particionáveis com Time Travel nativo e validação estrita de schema (Polars + Pandera) antes da camada analítica.",
    tech: ["Delta Lake", "Polars", "Pandera"],
    icon: Layers,
  },
  {
    step: "03 · Orquestração",
    title: "15 Dagster Assets & Checks",
    desc: "Grafo de dependência completo (incluindo IPCA-15 7062) com 15 verificações automáticas de identidade contábil, zero leakage e consistência.",
    tech: ["Dagster", "15 Asset Checks"],
    icon: GitBranch,
  },
  {
    step: "04 · ML & Econometria",
    title: "Vintage Feature Store + MinTrace",
    desc: "Reconstrução estritamente as-of com IPCA-15 ragged-edge (zero leakage), U-MIDAS Ridge/LGBM, MinTrace e bandas conformes.",
    tech: ["U-MIDAS", "IPCA-15 Ragged-Edge", "MinTrace", "Conformal"],
    icon: Cpu,
  },
  {
    step: "05 · Multiagentes",
    title: "LangGraph + Fact-Checker",
    desc: "4 agentes encadeados com loop de reflexão: cada número gerado na prosa é auditado deterministicamente contra o DuckDB.",
    tech: ["LangGraph", "Fact-Checker", "FastMCP"],
    icon: Bot,
  },
  {
    step: "06 · Publicação Edge",
    title: "DuckDB-WASM Zero-Backend",
    desc: "Snapshot enxuto em Parquet ZSTD carregado direto no navegador para SQL analítico instantâneo em deploy estático.",
    tech: ["DuckDB-WASM", "Parquet ZSTD", "ECharts"],
    icon: FileCode2,
  },
] as const;

const MCP_TOOLS = [
  {
    name: "calculate_personal_inflation_tool",
    desc: "Repondera os 9 grupos do IPCA da área escolhida pelo perfil POF ou pesos customizados e calcula impacto em R$.",
  },
  {
    name: "simulate_pocket_shock_tool",
    desc: "Simula choques contrafactuais em combustíveis, energia elétrica, alimentação e aluguel sobre o orçamento.",
  },
  {
    name: "get_shock_decomposition_tool",
    desc: "Retorna a decomposição contábil exata em p.p. (grupos, itens ou subitens) conciliada com o índice cheio.",
  },
  {
    name: "get_nowcast_summary_tool",
    desc: "Entrega a previsão ao vivo U-MIDAS + MinTrace, bandas conformes 80%/95% e leaderboard out-of-time.",
  },
  {
    name: "get_latest_bulletins_tool",
    desc: "Consulta os boletins editoriais auditados com o trace LangGraph completo e verificação numérica.",
  },
] as const;

const MCP_CONFIG_SNIPPET = `{
  "mcpServers": {
    "termometro-inflacao": {
      "command": "uv",
      "args": ["run", "termometro-inflacao", "serve-mcp"]
    }
  }
}`;

export function ArchitectureShowcase({
  manifest,
  technicalBulletin,
}: ArchitectureShowcaseProps) {
  const [copiedMcp, setCopiedMcp] = useState(false);
  const [showFiles, setShowFiles] = useState(false);

  const totalRows = manifest?.files.reduce((acc, f) => acc + f.row_count, 0) ?? 0;

  const handleCopyMcp = async () => {
    try {
      await navigator.clipboard.writeText(MCP_CONFIG_SNIPPET);
      setCopiedMcp(true);
      setTimeout(() => setCopiedMcp(false), 2000);
    } catch {
      window.prompt("Copie a configuração MCP:", MCP_CONFIG_SNIPPET);
    }
  };

  return (
    <div className="space-y-6">
      {/* Medallion Lakehouse Overview */}
      <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full bg-teal-50 px-2.5 py-0.5 text-[11px] font-bold tracking-wide text-[#0F5C58] uppercase">
              Arquitetura de Portfólio End-to-End
            </div>
            <h3 className="mt-2 font-editorial text-xl font-semibold text-stone-900">
              Do dado bruto oficial ao DuckDB-WASM no navegador
            </h3>
            <p className="mt-1 max-w-3xl text-xs leading-relaxed text-stone-600">
              Todo o domínio analítico (<code className="rounded bg-stone-100 px-1">analytics/</code>)
              é desacoplado e compartilhado exatamente igual entre a API FastAPI, o servidor FastMCP,
              os agentes LangGraph e o snapshot estático Parquet consumido nesta página.
            </p>
          </div>

          {manifest && (
            <div className="rounded-xl bg-[#FAF8F5] px-4 py-3 text-right ring-1 ring-stone-200">
              <div className="text-[11px] font-semibold text-stone-500 uppercase">
                Snapshot Ativo ({formatMonthMedium(manifest.latest_ipca_month)})
              </div>
              <div className="mt-0.5 font-mono text-base font-bold text-stone-900 tabular-nums">
                {manifest.total_size_mb.toFixed(2).replace(".", ",")} MB ·{" "}
                {totalRows.toLocaleString("pt-BR")} linhas
              </div>
              <div className="text-[11px] text-stone-500">
                Corte nowcast: {formatDatePtBr(manifest.as_of_date)}
              </div>
            </div>
          )}
        </div>

        {/* 6-Stage Flow Grid */}
        <div className="mt-6 grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-3">
          {PIPELINE_STAGES.map((stage, idx) => {
            const Icon = stage.icon;
            return (
              <div
                key={stage.step}
                className="flex flex-col justify-between rounded-xl border border-stone-200/90 bg-[#FAF8F5]/70 p-4"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-bold tracking-wider text-[#0F5C58] uppercase">
                      {stage.step}
                    </span>
                    <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-white text-[#0F5C58] ring-1 ring-stone-200">
                      <Icon className="h-3.5 w-3.5" />
                    </span>
                  </div>
                  <div className="mt-2 flex items-center gap-1.5 text-sm font-bold text-stone-900">
                    <span>{stage.title}</span>
                    {idx < PIPELINE_STAGES.length - 1 && (
                      <ArrowRight className="hidden h-3.5 w-3.5 text-stone-400 xl:inline" />
                    )}
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-stone-600">{stage.desc}</p>
                </div>

                <div className="mt-3 flex flex-wrap gap-1.5">
                  {stage.tech.map((t) => (
                    <span
                      key={t}
                      className="rounded-md bg-white px-2 py-0.5 text-[10px] font-semibold text-stone-700 ring-1 ring-stone-200"
                    >
                      {t}
                    </span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>

        {/* Parquet Manifest Integrity Inspector */}
        {manifest && (
          <div className="mt-5 border-t border-stone-100 pt-4">
            <button
              type="button"
              onClick={() => setShowFiles((s) => !s)}
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0F5C58] hover:underline"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              {showFiles
                ? "Ocultar tabela de checksums SHA-256 dos Parquets publicados"
                : `Inspecionar ${manifest.files.length} arquivos Parquet publicados e hashes SHA-256`}
            </button>

            {showFiles && (
              <div className="mt-3 overflow-x-auto rounded-xl border border-stone-200">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-stone-200 bg-stone-50 text-[11px] text-stone-500 uppercase">
                      <th className="px-3 py-2 font-semibold">Tabela Parquet (ZSTD)</th>
                      <th className="px-3 py-2 font-semibold">Linhas</th>
                      <th className="px-3 py-2 font-semibold">Tamanho</th>
                      <th className="px-3 py-2 font-semibold">SHA-256</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-stone-100 tabular-nums">
                    {manifest.files.map((f) => (
                      <tr key={f.filename}>
                        <td className="px-3 py-2 font-mono font-semibold text-stone-900">
                          {f.filename}
                        </td>
                        <td className="px-3 py-2 text-stone-700">
                          {f.row_count.toLocaleString("pt-BR")}
                        </td>
                        <td className="px-3 py-2 text-stone-700">
                          {(f.size_bytes / 1024).toFixed(1).replace(".", ",")} KB
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-stone-500">
                          {f.sha256.slice(0, 16)}…{f.sha256.slice(-8)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Live Multi-Agent Audit Inspector */}
      <MultiAgentBulletin
        bulletin={technicalBulletin}
        accentLabel="Orquestração Multiagente (LangGraph + Fact-Checker)"
        subtitle="Rastro real de execução dos 4 nós e conciliação determinística número a número."
        defaultExpanded={true}
      />

      {/* FastMCP & FastAPI Showcase */}
      <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <div className="flex items-center gap-2">
              <Wrench className="h-4 w-4 text-[#0F5C58]" />
              <h3 className="font-editorial text-lg font-semibold text-stone-900">
                Servidor FastMCP: 5 Tools prontas para Agentes Externos
              </h3>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-stone-600">
              Agentes externos (Claude Desktop, Cursor, Antigravity ou clientes MCP customizados)
              consomem os mesmos serviços analíticos validados via protocolo Model Context Protocol.
            </p>

            <div className="mt-4 space-y-2.5">
              {MCP_TOOLS.map((tool) => (
                <div
                  key={tool.name}
                  className="rounded-xl border border-stone-200/80 bg-[#FAF8F5]/80 p-3"
                >
                  <code className="text-xs font-bold text-[#0F5C58]">{tool.name}</code>
                  <p className="mt-0.5 text-xs text-stone-600">{tool.desc}</p>
                </div>
              ))}
            </div>
          </div>

          <div className="flex flex-col justify-between rounded-2xl bg-stone-900 p-5 text-white lg:col-span-5">
            <div>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-bold tracking-wider text-teal-300 uppercase">
                  <Terminal className="h-3.5 w-3.5" /> Conectar via MCP / CLI Local
                </div>
                <button
                  type="button"
                  onClick={handleCopyMcp}
                  className="inline-flex items-center gap-1 rounded-lg bg-white/10 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-white/20"
                >
                  {copiedMcp ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-300" /> Copiado
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" /> Copiar JSON
                    </>
                  )}
                </button>
              </div>

              <pre className="mt-3 overflow-x-auto rounded-xl bg-black/50 p-3.5 font-mono text-[11px] leading-relaxed text-teal-100">
                {MCP_CONFIG_SNIPPET}
              </pre>

              <div className="mt-4 space-y-2 text-xs text-stone-300">
                <div className="font-semibold text-white">Outros comandos do projeto:</div>
                <div className="rounded-lg bg-white/5 px-3 py-2 font-mono text-[11px] text-stone-200">
                  uv run termometro-inflacao serve-api
                </div>
                <div className="rounded-lg bg-white/5 px-3 py-2 font-mono text-[11px] text-stone-200">
                  uv run dagster dev -m termometro_inflacao.orchestration.definitions
                </div>
                <div className="rounded-lg bg-white/5 px-3 py-2 font-mono text-[11px] text-stone-200">
                  uv run marimo edit notebooks/nowcast_calibration.py
                </div>
              </div>
            </div>

            <div className="mt-4 border-t border-white/10 pt-3 text-[11px] text-stone-400">
              API REST FastAPI inclui 11 endpoints tipados com Pydantic + Swagger automático em{" "}
              <code className="text-stone-200">/docs</code>.
            </div>
          </div>
        </div>
      </section>

      {/* Honest Methodological Limitations */}
      <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
        <div className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-bold tracking-wide text-amber-900 uppercase">
          Rigor &amp; Transparência
        </div>
        <h3 className="mt-2 font-editorial text-lg font-semibold text-stone-900">
          Premissas e Limitações Metodológicas Conhecidas
        </h3>
        <div className="mt-3 grid grid-cols-1 gap-3 text-xs leading-relaxed text-stone-600 md:grid-cols-2">
          <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200/80">
            <strong className="text-stone-900">1. Estratos regionais INPC/IPCA:</strong> Baixa
            Renda (1–5 SM) e Média Oficial (1–40 SM) usam pesos reais mensais do IBGE por área; o
            estrato Alta Renda (&gt;5 SM) é derivado algebricamente via participação θ = 0,42 na
            POF, e os perfis de estilo de vida permanecem estilizados.
          </div>
          <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200/80">
            <strong className="text-stone-900">2. Choques diretos de 1ª ordem:</strong> o simulador
            contrafactual calcula o impacto contábil direto dos pesos, sem modelar repasses de 2ª
            ordem (ex.: diesel encarecendo fretes de alimentos).
          </div>
          <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-202/80">
            <strong className="text-stone-900">3. Forma reduzida vs. SVAR:</strong> a regressão
            OLS+HAC captura associações empíricas em forma reduzida entre IPCA, câmbio, combustíveis,
            IBC-Br e Selic — não identificação causal estrutural.
          </div>
          <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200/80">
            <strong className="text-stone-900">4. Séries revisáveis (IBC-Br):</strong> embora as
            datas de corte respeitem o calendário de divulgação e o IPCA-15 use condicionamento
            ragged-edge, a API do SGS fornece o histórico já revisado do IBC-Br.
          </div>
        </div>
      </section>
    </div>
  );
}
