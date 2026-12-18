import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Cpu,
  FileSearch,
  Newspaper,
  PenTool,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { AgentTraceStep, BulletinItem } from "../lib/duckdb";
import { formatDatePtBr, formatMonthMedium } from "../lib/format";
import { InfoTip } from "./InfoTip";

interface MultiAgentBulletinProps {
  bulletin: BulletinItem | undefined;
  accentLabel: string;
  subtitle?: string;
  defaultExpanded?: boolean;
  variant?: "citizen" | "technical";
  onNavigateToArchitecture?: () => void;
}

function renderInlineMarkdown(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={idx} className="font-semibold text-stone-900">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}

function MarkdownBlock({ markdown }: { markdown: string }) {
  const lines = markdown.split("\n");
  return (
    <div className="space-y-2.5 text-[15px] leading-relaxed text-stone-700">
      {lines.map((rawLine, idx) => {
        const line = rawLine.trim();
        if (!line) return null;
        if (line.startsWith("### ")) {
          return (
            <h4 key={idx} className="pt-1.5 font-editorial text-base font-semibold text-stone-900">
              {line.slice(4)}
            </h4>
          );
        }
        if (line.startsWith("- ")) {
          return (
            <div key={idx} className="flex gap-2.5 pl-1">
              <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0F5C58]" />
              <p>{renderInlineMarkdown(line.slice(2))}</p>
            </div>
          );
        }
        if (line.startsWith("> ")) {
          return (
            <blockquote
              key={idx}
              className="rounded-lg border-l-2 border-[#0F5C58]/60 bg-[#FAF8F5] px-3.5 py-2 text-xs text-stone-600"
            >
              {renderInlineMarkdown(line.slice(2))}
            </blockquote>
          );
        }
        return <p key={idx}>{renderInlineMarkdown(line)}</p>;
      })}
    </div>
  );
}

function agentIcon(agentId: string) {
  switch (agentId) {
    case "accounting_analyst":
      return FileSearch;
    case "nowcast_economist":
      return Cpu;
    case "editorial_writer":
      return PenTool;
    case "fact_checker":
      return ShieldCheck;
    default:
      return Bot;
  }
}

export function MultiAgentBulletin({
  bulletin,
  accentLabel,
  subtitle,
  defaultExpanded = false,
  variant = "technical",
  onNavigateToArchitecture,
}: MultiAgentBulletinProps) {
  const [inspectorOpen, setInspectorOpen] = useState(defaultExpanded);
  const [selectedStepIdx, setSelectedStepIdx] = useState(0);
  const [activeAuditTab, setActiveAuditTab] = useState<"trace" | "numbers">("trace");
  const isCitizen = variant === "citizen";

  useEffect(() => {
    setSelectedStepIdx(0);
  }, [bulletin?.bulletin_id]);

  if (!bulletin) return null;

  const trace: AgentTraceStep[] = bulletin.agent_trace ?? [];
  const auditEntries = bulletin.fact_check_audit ?? [];
  const metricEntries = Object.entries(bulletin.cited_metrics);
  const activeStep = trace[selectedStepIdx] ?? trace[0] ?? null;

  return (
    <section className="rounded-2xl border border-stone-200/90 bg-white shadow-xs">
      {/* Editorial header */}
      <div className="rounded-t-2xl border-b border-stone-100 bg-[#FAF8F5]/80 px-6 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-[#0F5C58]/10 text-[#0F5C58]">
              {isCitizen ? <Newspaper className="h-4 w-4" /> : <Bot className="h-4 w-4" />}
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-bold tracking-wider text-[#0F5C58] uppercase">
                  {accentLabel}
                </span>
                {!isCitizen && (
                  <span className="rounded-full bg-stone-200/70 px-2 py-0.5 text-[10px] font-semibold text-stone-700">
                    LangGraph · {trace.length || 4} agentes
                  </span>
                )}
              </div>
              {!isCitizen && subtitle && <p className="text-xs text-stone-500">{subtitle}</p>}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {bulletin.fact_check_passed &&
              (isCitizen ? (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800 ring-1 ring-emerald-200">
                  <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                  <span>Números conferidos no IBGE</span>
                  <InfoTip title="Como conferimos os números?" align="right">
                    Cada percentual citado neste resumo é conferido automaticamente na base oficial
                    do IBGE e do Banco Central antes da publicação.
                  </InfoTip>
                </span>
              ) : (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800 ring-1 ring-emerald-200">
                  <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                  {auditEntries.length > 0
                    ? `${auditEntries.length} números auditados · Zero alucinação`
                    : `${metricEntries.length} métricas verificadas`}
                </span>
              ))}
          </div>
        </div>
      </div>

      {/* Bulletin body */}
      <div className="px-6 py-5">
        <h3 className="mb-3 font-editorial text-xl font-semibold tracking-tight text-stone-900">
          {bulletin.title}
        </h3>
        <MarkdownBlock markdown={bulletin.summary_md} />
      </div>

      {/* Footer verification strip */}
      <div className="rounded-b-2xl border-t border-stone-200/80 bg-stone-50/70 px-6 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            {isCitizen ? (
              <div className="text-xs text-stone-600">
                Referência: <strong>{formatMonthMedium(bulletin.ref_month)}</strong> · Prévia:{" "}
                <strong>{formatMonthMedium(bulletin.target_nowcast_month)}</strong>
              </div>
            ) : (
              <>
                <div className="text-xs font-semibold text-stone-800">
                  Como nossa equipe de agentes produziu e auditou esta análise
                </div>
                <div className="text-[11px] text-stone-500">
                  Corte {formatMonthMedium(bulletin.ref_month)} · Prévia{" "}
                  {formatMonthMedium(bulletin.target_nowcast_month)} (em{" "}
                  {formatDatePtBr(bulletin.as_of_date)}) · Modo: {bulletin.writer_mode} · Revisões:{" "}
                  {bulletin.revision_count}
                </div>
              </>
            )}
          </div>

          <div className="flex items-center gap-2">
            {!isCitizen && onNavigateToArchitecture && (
              <button
                type="button"
                onClick={onNavigateToArchitecture}
                className="rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs font-medium text-stone-700 transition hover:bg-stone-100"
              >
                Ver Arquitetura &amp; MCP
              </button>
            )}
            <button
              type="button"
              onClick={() => setInspectorOpen((prev) => !prev)}
              className={
                isCitizen
                  ? "inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 transition hover:bg-stone-100"
                  : "inline-flex items-center gap-1.5 rounded-lg bg-stone-900 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-stone-800"
              }
            >
              {isCitizen ? (
                inspectorOpen ? (
                  <>
                    Ocultar verificação <ChevronUp className="h-3.5 w-3.5" />
                  </>
                ) : (
                  <>
                    Como verificamos estes dados <ChevronDown className="h-3.5 w-3.5" />
                  </>
                )
              ) : inspectorOpen ? (
                <>
                  Ocultar auditoria <ChevronUp className="h-3.5 w-3.5" />
                </>
              ) : (
                <>
                  Inspecionar agentes ({trace.length}) <ChevronDown className="h-3.5 w-3.5" />
                </>
              )}
            </button>
          </div>
        </div>

        {/* Clickable Agent Pipeline Chips (always shown in Technical; only when expanded in Citizen) */}
        {(!isCitizen || inspectorOpen) && trace.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            {trace.map((step, idx) => {
              const Icon = agentIcon(step.agent_id);
              const isSelected = inspectorOpen && idx === selectedStepIdx;
              return (
                <div key={`${step.agent_id}-${step.step_order}`} className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedStepIdx(idx);
                      setActiveAuditTab("trace");
                      setInspectorOpen(true);
                    }}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                      isSelected
                        ? "border-[#0F5C58] bg-[#0F5C58] text-white shadow-xs"
                        : "border-stone-200 bg-white text-stone-700 hover:border-stone-300 hover:bg-stone-100"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>
                      {step.step_order}. {step.agent_label.replace("Agente ", "")}
                    </span>
                  </button>
                  {idx < trace.length - 1 && (
                    <ChevronRight className="h-3.5 w-3.5 text-stone-400" />
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* Expandable Agent Trace + 1-to-1 Numerical Audit */}
        {inspectorOpen && (
          <div className="mt-4 rounded-xl border border-stone-200 bg-white p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-stone-100 pb-2.5">
              <div className="inline-flex rounded-lg bg-stone-100 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setActiveAuditTab("trace")}
                  className={`rounded-md px-3 py-1 font-semibold transition ${
                    activeAuditTab === "trace"
                      ? "bg-white text-stone-900 shadow-xs"
                      : "text-stone-600 hover:text-stone-900"
                  }`}
                >
                  Rastro por Agente ({trace.length})
                </button>
                <button
                  type="button"
                  onClick={() => setActiveAuditTab("numbers")}
                  className={`rounded-md px-3 py-1 font-semibold transition ${
                    activeAuditTab === "numbers"
                      ? "bg-white text-stone-900 shadow-xs"
                      : "text-stone-600 hover:text-stone-900"
                  }`}
                >
                  Auditoria Numérica ({auditEntries.length || metricEntries.length})
                </button>
              </div>
              <span className="text-[11px] text-stone-500">
                Orquestração determinística em grafo com loop de reflexão
              </span>
            </div>

            {activeAuditTab === "trace" && activeStep && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-bold text-stone-900">
                        {activeStep.step_order}. {activeStep.agent_label}
                      </span>
                      <span className="rounded-full bg-teal-50 px-2 py-0.5 text-[10px] font-semibold text-[#0F5C58] ring-1 ring-teal-200">
                        {activeStep.status === "completed"
                          ? "Concluído"
                          : activeStep.status === "revised"
                            ? "Revisado"
                            : "Fallback seguro"}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-stone-600">
                      {activeStep.summary}
                    </p>
                  </div>
                </div>

                {activeStep.tools_used.length > 0 && (
                  <div>
                    <div className="mb-1.5 flex items-center gap-1 text-[11px] font-semibold text-stone-500 uppercase">
                      <Wrench className="h-3 w-3" /> Fontes / Tools consultadas
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {activeStep.tools_used.map((tool) => (
                        <code
                          key={tool}
                          className="rounded-md bg-stone-100 px-2 py-0.5 text-[11px] text-stone-700"
                        >
                          {tool}
                        </code>
                      ))}
                    </div>
                  </div>
                )}

                {activeStep.highlights.length > 0 && (
                  <div className="rounded-lg bg-[#FAF8F5] p-3">
                    <div className="mb-1.5 text-[11px] font-semibold text-stone-500 uppercase">
                      Entregas registradas neste nó
                    </div>
                    <ul className="space-y-1 text-xs text-stone-700">
                      {activeStep.highlights.map((h) => (
                        <li key={h} className="flex items-start gap-2">
                          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                          <span>{h}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}

            {activeAuditTab === "numbers" && (
              <div className="overflow-x-auto">
                {auditEntries.length > 0 ? (
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-stone-200 text-[11px] text-stone-500 uppercase">
                        <th className="py-2 pr-3 font-semibold">Valor citado no texto</th>
                        <th className="py-2 px-3 font-semibold">Métrica oficial (DuckDB)</th>
                        <th className="py-2 px-3 font-semibold">Valor na fonte</th>
                        <th className="py-2 px-3 font-semibold">Desvio</th>
                        <th className="py-2 pl-3 font-semibold">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-stone-100 tabular-nums">
                      {auditEntries.map((entry, idx) => (
                        <tr key={`${entry.matched_metric_key}-${idx}`}>
                          <td className="py-2 pr-3 font-mono font-semibold text-stone-900">
                            {entry.extracted_value.toFixed(3).replace(".", ",")}
                          </td>
                          <td className="py-2 px-3 font-mono text-stone-700">
                            {entry.matched_metric_key ?? "—"}
                          </td>
                          <td className="py-2 px-3 font-mono text-stone-600">
                            {entry.reference_value !== null
                              ? entry.reference_value.toFixed(4).replace(".", ",")
                              : "—"}
                          </td>
                          <td className="py-2 px-3 font-mono text-stone-600">
                            {entry.abs_diff !== null
                              ? entry.abs_diff.toFixed(4).replace(".", ",")
                              : "—"}
                          </td>
                          <td className="py-2 pl-3">
                            <span
                              className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                entry.status === "verified"
                                  ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                                  : entry.status === "allowed_constant"
                                    ? "bg-stone-100 text-stone-700"
                                    : "bg-rose-50 text-rose-700"
                              }`}
                            >
                              {entry.status === "verified"
                                ? "Verificado"
                                : entry.status === "allowed_constant"
                                  ? "Constante IC"
                                  : "Não conciliado"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    {metricEntries.map(([key, val]) => (
                      <div
                        key={key}
                        className="rounded-lg bg-stone-50 px-2.5 py-1.5 text-xs ring-1 ring-stone-200/70"
                      >
                        <div className="truncate text-[11px] text-stone-500">{key}</div>
                        <div className="font-mono font-semibold text-stone-800 tabular-nums">
                          {val.toFixed(4)}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {isCitizen && onNavigateToArchitecture && (
              <div className="mt-3 border-t border-stone-100 pt-2.5 text-right">
                <button
                  type="button"
                  onClick={onNavigateToArchitecture}
                  className="text-xs font-semibold text-[#0F5C58] hover:underline"
                >
                  Ver metodologia completa na aba Técnico · Portfólio →
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
