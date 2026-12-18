import { ArrowRight, MapPin } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { queryRows, type RegionRow } from "../lib/duckdb";
import { fmtBrlSigned, fmtPct, fmtPp } from "../lib/format";
import { IPCA_GROUPS } from "../lib/profiles";

interface FactRow extends Record<string, unknown> {
  ref_month: string;
  item_code: string;
  monthly_pct: number | null;
}

interface RegionalLiveRow extends Record<string, unknown> {
  region_code: string;
  point_forecast_pct: number;
  has_ipca15: boolean;
}

interface CityComparatorCardProps {
  regions: RegionRow[];
  region: RegionRow;
  profileLabel: string;
  activeWeights: Record<string, number>;
  isOfficialDynamic: boolean;
  budgetBrl: number;
  horizonMonths: number;
  primaryCumPersonalPct: number;
  primaryBudgetImpactBrl: number;
  primaryNowcastPct: number | null;
  onSelectRegion: (regionCode: string) => void;
  embedded?: boolean;
}

function compoundPct(rates: number[]): number {
  let factor = 1;
  for (const r of rates) factor *= 1 + r / 100;
  return (factor - 1) * 100;
}

export function CityComparatorCard({
  regions,
  region,
  profileLabel,
  activeWeights,
  isOfficialDynamic,
  budgetBrl,
  horizonMonths,
  primaryCumPersonalPct,
  primaryBudgetImpactBrl,
  primaryNowcastPct,
  onSelectRegion,
  embedded = false,
}: CityComparatorCardProps) {
  const defaultCompare =
    region.region_code === "1" ? "3501" : region.region_code === "3501" ? "3301" : "3501";
  const [compareCode, setCompareCode] = useState<string>(defaultCompare);
  const [compareFacts, setCompareFacts] = useState<FactRow[]>([]);
  const [compareLiveNc, setCompareLiveNc] = useState<RegionalLiveRow | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (compareCode === region.region_code) {
      const next =
        regions.find((r) => r.region_code !== region.region_code && r.region_code === "3501")
          ?.region_code ??
        regions.find((r) => r.region_code !== region.region_code && r.region_code !== "1")
          ?.region_code ??
        "1";
      setCompareCode(next);
    }
  }, [region.region_code, compareCode, regions]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all([
      queryRows<FactRow>(
        `SELECT ref_month, item_code, monthly_pct
         FROM fact_ipca_groups
         WHERE region_code = ? AND monthly_pct IS NOT NULL
         ORDER BY ref_month ASC`,
        [compareCode]
      ),
      queryRows<RegionalLiveRow>(
        `SELECT region_code, point_forecast_pct, has_ipca15
         FROM mart_nowcast_regional
         WHERE region_code = ? AND is_live = true
         ORDER BY target_ref_month DESC
         LIMIT 1`,
        [compareCode]
      ),
    ])
      .then(([facts, ncRows]) => {
        if (!active) return;
        setCompareFacts(facts);
        setCompareLiveNc(ncRows[0] ?? null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [compareCode]);

  const compareRegion = useMemo(
    () => regions.find((r) => r.region_code === compareCode) ?? null,
    [regions, compareCode]
  );

  const compareStats = useMemo(() => {
    const byMonth = new Map<string, Map<string, number>>();
    for (const r of compareFacts) {
      if (r.monthly_pct === null) continue;
      if (!byMonth.has(r.ref_month)) byMonth.set(r.ref_month, new Map());
      byMonth.get(r.ref_month)!.set(r.item_code, r.monthly_pct);
    }
    const months = Array.from(byMonth.keys()).sort().slice(-horizonMonths);
    const rates = months
      .map((m) => {
        const items = byMonth.get(m)!;
        const head = items.get("7169");
        if (head === undefined) return null;
        if (isOfficialDynamic) return head;
        let num = 0;
        let den = 0;
        for (const g of IPCA_GROUPS) {
          const val = items.get(g.code);
          if (val !== undefined) {
            const w = activeWeights[g.code] ?? 0;
            num += val * w;
            den += w;
          }
        }
        return den > 0 ? num / den : head;
      })
      .filter((x): x is number => x !== null);
    const cumPct = compoundPct(rates);
    return {
      cumPct,
      budgetImpactBrl: (budgetBrl * cumPct) / 100,
    };
  }, [compareFacts, horizonMonths, isOfficialDynamic, activeWeights, budgetBrl]);

  const deltaPp = primaryCumPersonalPct - compareStats.cumPct;
  const deltaBrl = primaryBudgetImpactBrl - compareStats.budgetImpactBrl;
  const primaryCheaper = deltaPp <= 0;

  const compareOptions = regions.filter((r) => r.region_code !== region.region_code);

  const Container = embedded ? "div" : "section";

  return (
    <Container
      id={embedded ? undefined : "sec-comparador"}
      className={
        embedded
          ? ""
          : "scroll-mt-20 rounded-2xl border border-stone-200 bg-white p-5 shadow-xs sm:p-6"
      }
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-editorial text-lg font-semibold text-stone-900">
            Compare {region.region_name} com outra cidade
          </h3>
          <p className="mt-0.5 text-xs text-stone-500">
            Mesma cesta ({profileLabel}), orçamento de {horizonMonths} meses lado a lado.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <MapPin className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[#0F5C58]" />
            <select
              aria-label="Selecionar segunda cidade para comparação"
              value={compareCode}
              onChange={(e) => setCompareCode(e.target.value)}
              className="rounded-xl border border-stone-300 bg-[#FAF8F5] py-1.5 pr-3 pl-8 text-xs font-semibold text-stone-900 focus:border-[#0F5C58] focus:bg-white focus:outline-none"
            >
              {compareOptions.map((r) => (
                <option key={r.region_code} value={r.region_code}>
                  {r.is_headline_brazil ? `${r.region_name} (Média Nacional)` : r.region_name}
                </option>
              ))}
            </select>
          </div>
          {compareRegion && (
            <button
              type="button"
              onClick={() => onSelectRegion(compareRegion.region_code)}
              className="inline-flex items-center gap-1 rounded-xl border border-stone-200 bg-white px-3 py-1.5 text-xs font-semibold text-[#0F5C58] transition hover:bg-teal-50"
            >
              Trocar para {compareRegion.region_name.split(" - ")[0]}
              <ArrowRight className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>

      <div
        className={`mt-4 grid grid-cols-1 gap-4 transition-opacity duration-200 md:grid-cols-3 ${
          loading ? "opacity-60" : "opacity-100"
        }`}
      >
        {/* City A */}
        <div className="rounded-xl border border-[#0F5C58]/25 bg-teal-50/40 p-4">
          <div className="text-[11px] font-bold tracking-wider text-[#0F5C58] uppercase">
            {region.region_name} (selecionada)
          </div>
          <div className="mt-1 font-editorial text-3xl font-semibold text-stone-900 tabular-nums">
            {fmtPct(primaryCumPersonalPct)}
          </div>
          <div className="mt-1 text-xs font-semibold text-stone-700 tabular-nums">
            {fmtBrlSigned(primaryBudgetImpactBrl, 0)}/mês no orçamento
          </div>
          {primaryNowcastPct !== null && (
            <div className="mt-2 border-t border-teal-200/70 pt-2 text-[11px] text-stone-600 tabular-nums">
              Prévia próximo mês: <strong>{fmtPct(primaryNowcastPct)}</strong>
            </div>
          )}
        </div>

        {/* City B */}
        <div className="rounded-xl border border-stone-200 bg-[#FAF8F5] p-4">
          <div className="text-[11px] font-bold tracking-wider text-stone-600 uppercase">
            {compareRegion?.region_name ?? "Cidade B"}
          </div>
          <div className="mt-1 font-editorial text-3xl font-semibold text-stone-900 tabular-nums">
            {fmtPct(compareStats.cumPct)}
          </div>
          <div className="mt-1 text-xs font-semibold text-stone-700 tabular-nums">
            {fmtBrlSigned(compareStats.budgetImpactBrl, 0)}/mês no orçamento
          </div>
          {compareLiveNc && (
            <div className="mt-2 border-t border-stone-200 pt-2 text-[11px] text-stone-600 tabular-nums">
              Prévia próximo mês: <strong>{fmtPct(compareLiveNc.point_forecast_pct)}</strong>
            </div>
          )}
        </div>

        {/* Verdict */}
        <div className="flex flex-col justify-center rounded-xl bg-stone-900 p-4 text-white">
          <div className="text-[11px] font-semibold tracking-wider text-stone-400 uppercase">
            Diferença no seu bolso
          </div>
          <div className="mt-1 font-editorial text-2xl font-semibold tabular-nums">
            {Math.abs(deltaPp) < 0.05
              ? "Empate técnico"
              : primaryCheaper
                ? `${fmtBrlSigned(Math.abs(deltaBrl), 0).replace("+", "")} menos`
                : `${fmtBrlSigned(deltaBrl, 0)} mais cara`}
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-stone-300 tabular-nums">
            {Math.abs(deltaPp) < 0.05
              ? `As duas regiões tiveram praticamente a mesma alta em ${horizonMonths} meses.`
              : primaryCheaper
                ? `${region.region_name} subiu ${fmtPp(deltaPp)} em relação a ${compareRegion?.region_name ?? "a cidade comparada"}.`
                : `${region.region_name} subiu ${fmtPp(deltaPp)} acima de ${compareRegion?.region_name ?? "a cidade comparada"}.`}
          </p>
        </div>
      </div>
    </Container>
  );
}
