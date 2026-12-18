import {
  Bot,
  ChevronDown,
  ChevronUp,
  Database,
  KeyRound,
  Send,
  Settings2,
  Sparkles,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  askGeminiByok,
  routeAndAnswerQuestion,
  type AgentContextSnapshot,
  type ExecutedToolCall,
} from "../lib/agentTools";
import { fmtBrl } from "../lib/format";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  contentMd: string;
  toolCalls?: ExecutedToolCall[];
  mode?: "duckdb_wasm_tools" | "gemini_byok";
}

interface AgentAssistantDrawerProps {
  open: boolean;
  onClose: () => void;
  context: AgentContextSnapshot;
  activeLayer?: "citizen" | "technical";
  initialPrompt?: string | null;
}

function renderInlineMarkdown(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={idx} className="font-semibold text-stone-900">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      return (
        <em key={idx} className="italic text-stone-700">
          {part.slice(1, -1)}
        </em>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}

function SimpleMessageMd({ markdown }: { markdown: string }) {
  return (
    <div className="space-y-1.5 text-[13px] leading-relaxed text-stone-700">
      {markdown.split("\n").map((raw, idx) => {
        const line = raw.trim();
        if (!line) return null;
        if (line.startsWith("- ")) {
          return (
            <div key={idx} className="flex gap-2">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0F5C58]" />
              <span>{renderInlineMarkdown(line.slice(2))}</span>
            </div>
          );
        }
        return <p key={idx}>{renderInlineMarkdown(line)}</p>;
      })}
    </div>
  );
}

export function AgentAssistantDrawer({
  open,
  onClose,
  context,
  activeLayer = "citizen",
}: AgentAssistantDrawerProps) {
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [busy, setBusy] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [geminiKey, setGeminiKey] = useState("");
  const [expandedToolsId, setExpandedToolsId] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const starterQuestions =
    activeLayer === "technical"
      ? [
          "Qual a previsão de inflação para o próximo mês?",
          `Quais produtos mais subiram em ${context.region.region_name}?`,
          "Compare São Paulo com Rio de Janeiro",
          "Por que educação sobe tanto em fevereiro?",
          `Por que minha inflação deu diferente do IPCA em ${context.region.region_name}?`,
          "E se a gasolina subir 15% e a luz subir 12%?",
        ]
      : [
          `Por que minha inflação deu diferente do IPCA em ${context.region.region_name}?`,
          `Quais produtos mais subiram em ${context.region.region_name}?`,
          "Compare São Paulo com Rio de Janeiro",
          "Por que educação sobe tanto em fevereiro?",
          "Qual a previsão de inflação para o próximo mês?",
          "E se a gasolina subir 15% e a luz subir 12%?",
        ];

  const handleSend = async (rawQuestion?: string) => {
    const text = (rawQuestion ?? input).trim();
    if (!text || busy) return;

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      contentMd: text,
    };
    setMessages((prev) => [...prev, userMsg]);
    if (!rawQuestion) setInput("");
    setBusy(true);

    try {
      const reply = geminiKey.trim()
        ? await askGeminiByok(text, geminiKey, context, activeLayer)
        : await routeAndAnswerQuestion(text, context, activeLayer);

      const assistantId = `a-${Date.now()}`;
      setMessages((prev) => [
        ...prev,
        {
          id: assistantId,
          role: "assistant",
          contentMd: reply.answerMd,
          toolCalls: reply.toolCalls,
          mode: reply.mode,
        },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: "assistant",
          contentMd: `Não foi possível concluir a consulta: ${
            err instanceof Error ? err.message : String(err)
          }. Você pode limpar a chave na engrenagem acima para continuar usando o assistente gratuito.`,
        },
      ]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 flex justify-end bg-stone-950/40 backdrop-blur-[1px]"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="flex h-full w-full max-w-lg flex-col bg-[#FAF8F5] shadow-2xl"
        role="dialog"
        aria-modal="true"
        aria-label="Assistente Pergunte aos Dados"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-stone-200 bg-[#0B3B3A] px-5 py-4 text-white">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-white/15">
              <Sparkles className="h-4 w-4 text-amber-300" />
            </span>
            <div>
              <h2 className="font-editorial text-base font-semibold leading-tight">
                Pergunte ao Termômetro
              </h2>
              <p className="text-[11px] text-teal-100/80">
                {activeLayer === "citizen"
                  ? geminiKey.trim()
                    ? "Conectado ao Gemini com dados oficiais"
                    : "Respostas diretas com dados oficiais do IBGE"
                  : geminiKey.trim()
                    ? "Modo Gemini BYOK + DuckDB-WASM"
                    : "Agente SQL local (DuckDB-WASM)"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            {messages.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  setMessages([]);
                  setExpandedToolsId(null);
                }}
                title="Limpar conversa"
                aria-label="Limpar conversa"
                className="rounded-lg p-2 text-teal-100 transition hover:bg-white/10 hover:text-white"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowSettings((s) => !s)}
              title="Usar minha chave do Gemini (opcional)"
              aria-label="Usar minha chave do Gemini (opcional)"
              className="rounded-lg p-2 text-teal-100 transition hover:bg-white/10 hover:text-white"
            >
              <Settings2 className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Fechar assistente"
              className="rounded-lg p-2 text-teal-100 transition hover:bg-white/10 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Context Bar */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-stone-200 bg-white px-5 py-2 text-[11px] text-stone-600">
          <div className="flex items-center gap-1.5">
            <Database className="h-3.5 w-3.5 text-[#0F5C58]" />
            <span>
              Perfil ativo: <strong>{context.region.region_name}</strong> ·{" "}
              <strong>{context.profileLabel}</strong> ({fmtBrl(context.budgetBrl, 0)}/mês ·{" "}
              {context.horizonMonths}m)
            </span>
          </div>
        </div>

        {/* Optional BYOK settings panel */}
        {showSettings && (
          <div className="border-b border-amber-200 bg-amber-50/90 px-5 py-3 text-xs">
            <div className="flex items-center gap-1.5 font-semibold text-amber-950">
              <KeyRound className="h-3.5 w-3.5" /> Usar minha chave do Gemini (opcional)
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-amber-900/90">
              Por padrão, o assistente já responde gratuitamente usando os dados oficiais carregados
              aqui. Se quiser fazer perguntas totalmente abertas via Gemini, cole sua chave abaixo
              (ela fica apenas nesta aba e some ao atualizar):
            </p>
            <div className="mt-2 flex gap-2">
              <input
                type="password"
                value={geminiKey}
                onChange={(e) => setGeminiKey(e.target.value)}
                placeholder="AIza... (opcional)"
                className="flex-1 rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-xs focus:border-[#0F5C58] focus:outline-none"
              />
              {geminiKey && (
                <button
                  type="button"
                  onClick={() => setGeminiKey("")}
                  className="rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100"
                >
                  Limpar
                </button>
              )}
            </div>
          </div>
        )}

        {/* Chat Stream */}
        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {messages.length === 0 ? (
            <div className="space-y-4">
              <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-xs">
                <div className="flex items-center gap-2 text-xs font-bold text-[#0F5C58]">
                  <Bot className="h-4 w-4" /> Como posso ajudar hoje?
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-stone-600">
                  Consulto os dados oficiais do IBGE, Banco Central e ANP para explicar a sua
                  inflação, comparar cidades e simular aumentos no seu orçamento.
                </p>
              </div>

              <div>
                <div className="mb-2 text-[11px] font-semibold tracking-wide text-stone-500 uppercase">
                  Perguntas sugeridas para o seu perfil
                </div>
                <div className="flex flex-col gap-2">
                  {starterQuestions.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => handleSend(q)}
                      className="rounded-xl border border-stone-200 bg-white px-3.5 py-2.5 text-left text-xs font-medium text-stone-800 transition hover:border-[#0F5C58] hover:bg-teal-50/40"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}
              >
                <div
                  className={`max-w-[92%] rounded-2xl px-4 py-3 ${
                    msg.role === "user"
                      ? "bg-[#0F5C58] text-xs font-medium text-white"
                      : "border border-stone-200 bg-white shadow-xs"
                  }`}
                >
                  {msg.role === "user" ? (
                    <span>{msg.contentMd}</span>
                  ) : (
                    <>
                      <SimpleMessageMd markdown={msg.contentMd} />
                      {msg.toolCalls && msg.toolCalls.length > 0 && (
                        <div className="mt-3 border-t border-stone-100 pt-2">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedToolsId((cur) => (cur === msg.id ? null : msg.id))
                            }
                            className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-[#0F5C58] hover:underline"
                          >
                            <Wrench className="h-3 w-3" />
                            {activeLayer === "citizen"
                              ? `Ver fontes consultadas (${msg.toolCalls.length})`
                              : `${msg.toolCalls.length} tool(s) executada(s) no DuckDB-WASM`}
                            {expandedToolsId === msg.id ? (
                              <ChevronUp className="h-3 w-3" />
                            ) : (
                              <ChevronDown className="h-3 w-3" />
                            )}
                          </button>
                          {expandedToolsId === msg.id && (
                            <div className="mt-2 space-y-2">
                              {msg.toolCalls.map((tc, i) => (
                                <div
                                  key={`${tc.toolName}-${i}`}
                                  className="rounded-lg bg-stone-50 p-2.5 text-[11px] ring-1 ring-stone-200/80"
                                >
                                  <div className="font-mono font-semibold text-stone-800">
                                    {tc.toolName}
                                  </div>
                                  <div className="mt-0.5 text-stone-500">{tc.summary}</div>
                                  <pre className="mt-1.5 overflow-x-auto rounded bg-stone-900 p-2 text-[10px] text-teal-100">
                                    {JSON.stringify(tc.dataPreview, null, 2)}
                                  </pre>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </>
                  )}
                </div>
              </div>
            ))
          )}
          {busy && (
            <div className="inline-flex items-center gap-2 rounded-xl border border-stone-200 bg-white px-3.5 py-2 text-xs text-stone-600">
              <span className="h-2 w-2 animate-pulse rounded-full bg-[#0F5C58]" />
              {activeLayer === "citizen"
                ? "Consultando dados oficiais..."
                : "Consultando DuckDB-WASM..."}
            </div>
          )}
        </div>

        {/* Input Form */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            handleSend();
          }}
          className="border-t border-stone-200 bg-white p-4"
        >
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ex.: O que mais subiu em São Paulo? Ou e se a luz subir 15%?"
              className="flex-1 rounded-xl border border-stone-300 bg-[#FAF8F5] px-3.5 py-2.5 text-xs text-stone-900 placeholder:text-stone-400 focus:border-[#0F5C58] focus:bg-white focus:outline-none"
            />
            <button
              type="submit"
              disabled={busy || !input.trim()}
              aria-label="Enviar pergunta"
              className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-[#0F5C58] text-white transition hover:bg-[#0B3B3A] disabled:opacity-40"
            >
              <Send className="h-4 w-4" />
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
