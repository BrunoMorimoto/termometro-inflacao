import { AlertCircle, Bot, Loader2, ShieldCheck, Sparkles } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { CitizenLayer, type CitizenComputedState } from "./components/CitizenLayer";
import type { TechnicalSubTab } from "./components/TechnicalLayer";

const TechnicalLayer = lazy(() =>
  import("./components/TechnicalLayer").then((m) => ({ default: m.TechnicalLayer }))
);
const AgentAssistantDrawer = lazy(() =>
  import("./components/AgentAssistantDrawer").then((m) => ({ default: m.AgentAssistantDrawer }))
);
import type { AgentContextSnapshot } from "./lib/agentTools";
import {
  initDuckDB,
  loadBulletins,
  loadManifest,
  loadProfilesCatalog,
  queryRows,
  type BulletinItem,
  type PublishedManifest,
  type RegionRow,
} from "./lib/duckdb";
import { formatDatePtBr, formatMonthMedium } from "./lib/format";
import {
  HOUSEHOLD_PROFILES,
  IPCA_GROUPS,
  parseUrlState,
  serializeUrlState,
  type GroupMeta,
  type HouseholdProfilePreset,
  type LayerMode,
  type UrlAppState,
} from "./lib/profiles";

export default function App() {
  const [urlState, setUrlState] = useState<UrlAppState>(() => parseUrlState());
  const [ready, setReady] = useState(false);
  const [bootError, setBootError] = useState<string | null>(null);
  const [regions, setRegions] = useState<RegionRow[]>([]);
  const [manifest, setManifest] = useState<PublishedManifest | null>(null);
  const [bulletins, setBulletins] = useState<BulletinItem[]>([]);
  const [profilesCatalog, setProfilesCatalog] = useState<HouseholdProfilePreset[]>(HOUSEHOLD_PROFILES);
  const [groupsCatalog, setGroupsCatalog] = useState<GroupMeta[]>(IPCA_GROUPS);
  const [copiedLink, setCopiedLink] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [hasOpenedAssistant, setHasOpenedAssistant] = useState(false);
  const [techSubTab, setTechSubTab] = useState<TechnicalSubTab>("nowcast");
  const openAssistant = useCallback(() => {
    setHasOpenedAssistant(true);
    setAssistantOpen(true);
  }, []);

  const [citizenComputed, setCitizenComputed] = useState<CitizenComputedState>({
    profileLabel:
      HOUSEHOLD_PROFILES.find((p) => p.id === urlState.profileId)?.label ?? "Baixa Renda",
    activeWeights: urlState.customWeights ?? HOUSEHOLD_PROFILES[0].weights!,
    personalStats: null,
    latestOfficialWeights: {},
    latestShockItemWeights: {},
  });

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        await initDuckDB();
        const [regRows, man, bulls, profCat] = await Promise.all([
          queryRows<RegionRow>(
            `SELECT region_code, region_name, region_level, ibge_area_type, uf_code, is_headline_brazil
             FROM dim_region
             ORDER BY is_headline_brazil DESC, region_name ASC`
          ),
          loadManifest(),
          loadBulletins(),
          loadProfilesCatalog(),
        ]);
        if (!active) return;
        setRegions(regRows);
        setManifest(man);
        setBulletins(bulls);
        if (profCat?.profiles?.length) {
          setProfilesCatalog(profCat.profiles);
        }
        if (profCat?.groups?.length) {
          setGroupsCatalog(profCat.groups);
        }
        setReady(true);
      } catch (err) {
        if (!active) return;
        setBootError(err instanceof Error ? err.message : String(err));
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const nextUrl = serializeUrlState(urlState);
    window.history.replaceState(null, "", nextUrl);
  }, [urlState]);

  const activeRegion = useMemo(() => {
    return (
      regions.find((r) => r.region_code === urlState.regionCode) ??
      regions[0] ?? {
        region_code: "1",
        region_name: "Brasil",
        region_level: "N1",
        ibge_area_type: "brazil_headline",
        uf_code: "BR",
        is_headline_brazil: true,
      }
    );
  }, [regions, urlState.regionCode]);

  const citizenBulletin = useMemo(
    () =>
      bulletins.find(
        (b) => b.audience_layer === "citizen" && b.region_code === activeRegion.region_code
      ) ?? bulletins.find((b) => b.audience_layer === "citizen"),
    [bulletins, activeRegion.region_code]
  );
  const technicalBulletin = useMemo(
    () => bulletins.find((b) => b.audience_layer === "technical"),
    [bulletins]
  );

  const setLayer = (layer: LayerMode) => setUrlState((s) => ({ ...s, layer }));

  const handleCopyShareUrl = async () => {
    const fullUrl = `${window.location.origin}${serializeUrlState(urlState)}`;
    try {
      await navigator.clipboard.writeText(fullUrl);
      setCopiedLink(true);
      setTimeout(() => setCopiedLink(false), 2000);
    } catch {
      window.prompt("Copie o link do seu perfil:", fullUrl);
    }
  };

  const handleComputedChange = useCallback((snapshot: CitizenComputedState) => {
    setCitizenComputed(snapshot);
  }, []);

  const agentContext: AgentContextSnapshot = useMemo(
    () => ({
      regions,
      region: activeRegion,
      profileLabel: citizenComputed.profileLabel,
      isCustomWeights: Boolean(urlState.customWeights),
      activeWeights: citizenComputed.activeWeights,
      budgetBrl: urlState.budgetBrl,
      horizonMonths: urlState.horizonMonths,
      personalStats: citizenComputed.personalStats,
      latestOfficialWeights: citizenComputed.latestOfficialWeights,
      latestShockItemWeights: citizenComputed.latestShockItemWeights,
      bulletins,
    }),
    [
      regions,
      activeRegion,
      citizenComputed,
      urlState.customWeights,
      urlState.budgetBrl,
      urlState.horizonMonths,
      bulletins,
    ]
  );

  return (
    <div className="min-h-screen bg-[#FAF8F5] text-stone-900">
      {/* Top Navbar */}
      <header className="sticky top-0 z-30 border-b border-stone-200/90 bg-white/95 backdrop-blur-xs">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 px-4 py-2.5 sm:gap-3 sm:px-6 sm:py-3">
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-[#0B3B3A] font-editorial text-sm font-bold text-white">
              TI
            </span>
            <div>
              <h1 className="font-editorial text-base font-semibold tracking-tight text-stone-900 sm:text-lg">
                Termômetro Real da Inflação
              </h1>
              <p className="hidden text-[11px] text-stone-500 sm:block">
                Custo de vida personalizado &amp; nowcasting com dados oficiais IBGE, BCB e ANP
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 sm:gap-2.5">
            <div
              role="tablist"
              aria-label="Modo de visualização"
              className="inline-flex rounded-xl border border-stone-200 bg-[#FAF8F5] p-0.5 text-xs"
            >
              <button
                type="button"
                role="tab"
                aria-selected={urlState.layer === "citizen"}
                onClick={() => setLayer("citizen")}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none sm:px-3 ${
                  urlState.layer === "citizen"
                    ? "bg-white text-[#0F5C58] shadow-xs"
                    : "text-stone-600 hover:text-stone-900"
                }`}
              >
                Para Você · Cidadão
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={urlState.layer === "technical"}
                onClick={() => setLayer("technical")}
                className={`rounded-lg px-2.5 py-1.5 font-semibold transition focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none sm:px-3 ${
                  urlState.layer === "technical"
                    ? "bg-white text-[#0F5C58] shadow-xs"
                    : "text-stone-600 hover:text-stone-900"
                }`}
              >
                Técnico · Portfólio
              </button>
            </div>

            <button
              type="button"
              onClick={openAssistant}
              disabled={!ready}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F5C58] px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition hover:bg-[#0B3B3A] focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:ring-offset-2 focus-visible:outline-none disabled:opacity-50 sm:px-3.5 sm:py-2"
            >
              <Sparkles className="h-3.5 w-3.5 text-amber-300" />
              <span>Pergunte aos Dados</span>
            </button>
          </div>
        </div>
      </header>

      {/* Editorial Hero (Citizen Layer) */}
      {urlState.layer === "citizen" && (
        <section className="border-b border-stone-200/80 bg-[#0B3B3A] text-white">
          <div className="mx-auto max-w-7xl px-4 py-5 sm:px-6 sm:py-7">
            <div className="grid grid-cols-1 items-center gap-6 lg:grid-cols-12">
              <div className="lg:col-span-8">
                <div className="inline-flex items-center gap-2 rounded-full bg-white/10 px-3 py-1 text-[11px] font-semibold tracking-wider text-teal-100 uppercase">
                  <span>Dados Oficiais IBGE · Banco Central · ANP</span>
                  {manifest && (
                    <span className="text-amber-200">
                      · Atualizado até {formatMonthMedium(manifest.latest_ipca_month)}
                    </span>
                  )}
                </div>
                <h2 className="mt-3 font-editorial text-2xl leading-tight font-semibold tracking-tight sm:text-4xl">
                  O IPCA oficial mede a média do país.
                  <br className="hidden sm:inline" /> Qual foi a inflação do{" "}
                  <span className="text-amber-300">seu bolso</span>?
                </h2>
                <p className="mt-3 max-w-2xl text-sm leading-relaxed text-teal-100/85 sm:text-base">
                  Cada família sente os preços de um jeito diferente. Escolha sua cidade, seu
                  perfil de consumo e veja em reais quanto o custo de vida realmente subiu — com
                  análise auditada por agentes.
                </p>
              </div>

              <div className="rounded-2xl border border-white/15 bg-white/10 p-4 backdrop-blur-xs lg:col-span-4">
                <div className="flex items-center gap-2 text-xs font-bold text-amber-200">
                  <Bot className="h-4 w-4" /> O que você encontra aqui
                </div>
                <ul className="mt-2.5 space-y-1.5 text-xs text-teal-50/90">
                  <li>• Sua inflação real traduzida em R$/mês e poder de compra</li>
                  <li>• Simulador rápido de alta na gasolina, luz, mercado e aluguel</li>
                  <li>
                    • Prévia do próximo mês ({formatMonthMedium(manifest?.live_nowcast_month)}) e
                    assistente interativo
                  </li>
                </ul>
                {manifest && (
                  <div className="mt-3 border-t border-white/15 pt-2.5 text-[11px] text-teal-100/75">
                    Prévia calibrada em {formatDatePtBr(manifest.as_of_date)} · Execução local via
                    DuckDB-WASM
                  </div>
                )}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Main Content */}
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6 sm:py-8">
        {bootError ? (
          <div className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-sm text-rose-900">
            <div className="flex items-center gap-2 font-semibold">
              <AlertCircle className="h-4 w-4" />
              Erro ao inicializar motor analítico no navegador
            </div>
            <p className="mt-1 font-mono text-xs">{bootError}</p>
          </div>
        ) : !ready ? (
          <div className="flex flex-col items-center justify-center rounded-2xl border border-stone-200 bg-white p-14 text-stone-600 shadow-xs">
            <Loader2 className="mb-3 h-7 w-7 animate-spin text-[#0F5C58]" />
            <div className="font-editorial text-base font-semibold text-stone-900">
              Preparando os dados oficiais no seu navegador...
            </div>
            <div className="mt-1 text-xs text-stone-500">
              Carregando tabelas Parquet ({manifest?.total_size_mb.toFixed(2) ?? "1.61"} MB) via
              DuckDB-WASM
            </div>
          </div>
        ) : urlState.layer === "citizen" ? (
          <CitizenLayer
            regions={regions}
            region={activeRegion}
            onSelectRegion={(code) => setUrlState((s) => ({ ...s, regionCode: code }))}
            profiles={profilesCatalog}
            groupsMeta={groupsCatalog}
            profileId={urlState.profileId}
            customWeights={urlState.customWeights}
            budgetBrl={urlState.budgetBrl}
            horizonMonths={urlState.horizonMonths}
            bulletin={citizenBulletin}
            onSelectProfile={(id) =>
              setUrlState((s) => ({ ...s, profileId: id, customWeights: null }))
            }
            onChangeCustomWeights={(w) => setUrlState((s) => ({ ...s, customWeights: w }))}
            onChangeBudget={(b) => setUrlState((s) => ({ ...s, budgetBrl: b }))}
            onChangeHorizon={(h) => setUrlState((s) => ({ ...s, horizonMonths: h }))}
            onCopyShareUrl={handleCopyShareUrl}
            copiedLink={copiedLink}
            shareUrl={`${window.location.origin}${serializeUrlState(urlState)}`}
            onOpenAssistant={openAssistant}
            onNavigateTechnical={() => {
              setTechSubTab("nowcast");
              setLayer("technical");
              window.scrollTo({ top: 0, behavior: "smooth" });
            }}
            onComputedChange={handleComputedChange}
          />
        ) : (
          <Suspense
            fallback={
              <div className="flex flex-col items-center justify-center rounded-2xl border border-stone-200 bg-white p-14 text-stone-600 shadow-xs">
                <Loader2 className="mb-3 h-6 w-6 animate-spin text-[#0F5C58]" />
                <div className="text-sm font-medium text-stone-700">
                  Carregando painel técnico...
                </div>
              </div>
            }
          >
            <TechnicalLayer
              regions={regions}
              region={activeRegion}
              onSelectRegion={(code) => setUrlState((s) => ({ ...s, regionCode: code }))}
              bulletin={technicalBulletin}
              manifest={manifest}
              activeSubTab={techSubTab}
              onChangeSubTab={setTechSubTab}
            />
          </Suspense>
        )}
      </main>

      {/* Footer */}
      <footer className="mt-12 border-t border-stone-200 bg-white py-6 text-xs text-stone-500">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-[#0F5C58]" />
            <span>
              Arquitetura Lakehouse Local: Delta Lake · Dagster · Pandera · Nixtla MinTrace ·
              Conformal · LangGraph Fact-Checked · DuckDB-WASM
            </span>
          </div>
          <div className="flex items-center gap-3">
            <span>Fontes: IBGE/SIDRA (7060, 7063), BCB SGS/Focus, ANP.</span>
            <button
              type="button"
              onClick={() => {
                setTechSubTab("architecture");
                setLayer("technical");
                window.scrollTo({ top: 0, behavior: "smooth" });
              }}
              className="font-semibold text-[#0F5C58] hover:underline"
            >
              Arquitetura &amp; MCP →
            </button>
          </div>
        </div>
      </footer>

      {hasOpenedAssistant && (
        <Suspense fallback={null}>
          <AgentAssistantDrawer
            open={assistantOpen}
            onClose={() => setAssistantOpen(false)}
            context={agentContext}
            activeLayer={urlState.layer}
          />
        </Suspense>
      )}
    </div>
  );
}
