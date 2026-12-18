import {
  ArrowDown,
  ArrowRight,
  Bot,
  Briefcase,
  Building2,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Flame,
  ImageDown,
  LineChart,
  Link2,
  Lock,
  MapPin,
  RotateCcw,
  Scale,
  Share2,
  SlidersHorizontal,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Unlock,
  Users,
  Wallet,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { PersonalSummarySnapshot } from "../lib/agentTools";
import { queryRows, type BulletinItem, type RegionRow } from "../lib/duckdb";
import {
  fmtBrl,
  fmtBrlSigned,
  fmtPct,
  fmtPp,
  formatBrlInput,
  formatMonthMedium,
  formatMonthShort,
  parseBrlInput,
  rebalanceWeightsLocked,
} from "../lib/format";
import { buildShareSummaryText, downloadShareCardPng } from "../lib/shareCard";
import {
  HOUSEHOLD_PROFILES,
  IPCA_GROUPS,
  type GroupMeta,
  type HouseholdProfilePreset,
  type ProfileIconKey,
} from "../lib/profiles";
import { CityComparatorCard } from "./CityComparatorCard";
import { EChartBox, type EditorialChartOption } from "./EChartBox";
import { InfoTip } from "./InfoTip";
import { MultiAgentBulletin } from "./MultiAgentBulletin";
import { PocketShockSimulator } from "./PocketShockSimulator";

interface FactRow extends Record<string, unknown> {
  ref_month: string;
  region_code: string;
  item_code: string;
  monthly_pct: number | null;
  weight_pct: number | null;
}

interface IncomeGapRow extends Record<string, unknown> {
  ref_month: string;
  low_income_12m_pct: number | null;
  high_income_12m_pct: number | null;
  ipca_12m_pct: number | null;
  gap_12m_pp: number | null;
}

interface DiffusionLatestRow extends Record<string, unknown> {
  ref_month: string;
  total_subitems: number;
  positive_subitems: number;
  diffusion_pct: number;
}

interface LiveNowcastHeader extends Record<string, unknown> {
  target_ref_month: string;
  point_forecast_pct: number;
  lower_80_pct: number | null;
  upper_80_pct: number | null;
  focus_median_pct: number | null;
}

interface RegionalLiveNowcastRow extends Record<string, unknown> {
  target_ref_month: string;
  region_code: string;
  region_name: string;
  uf_code: string;
  has_ipca15: boolean;
  methodology_tier: string;
  national_anchor_pct: number;
  predicted_spread_pp: number;
  point_forecast_pct: number;
  lower_80_pct: number | null;
  upper_80_pct: number | null;
}

interface StratumWeightRow extends Record<string, unknown> {
  ref_month: string;
  region_code: string;
  item_code: string;
  inpc_low_weight_pct: number;
  ipca_official_weight_pct: number;
  high_income_weight_pct: number;
  weight_source: string;
}

export interface CitizenComputedState {
  profileLabel: string;
  activeWeights: Record<string, number>;
  personalStats: PersonalSummarySnapshot | null;
  latestOfficialWeights: Record<string, number>;
  latestShockItemWeights: Record<string, number>;
}

interface CitizenLayerProps {
  regions: RegionRow[];
  region: RegionRow;
  onSelectRegion: (regionCode: string) => void;
  profiles?: HouseholdProfilePreset[];
  groupsMeta?: GroupMeta[];
  profileId: string;
  customWeights: Record<string, number> | null;
  budgetBrl: number;
  horizonMonths: number;
  bulletin: BulletinItem | undefined;
  onSelectProfile: (profileId: string) => void;
  onChangeCustomWeights: (weights: Record<string, number>) => void;
  onChangeBudget: (budget: number) => void;
  onChangeHorizon: (months: number) => void;
  onCopyShareUrl: () => void;
  copiedLink: boolean;
  shareUrl?: string;
  onOpenAssistant: () => void;
  onNavigateTechnical: () => void;
  onComputedChange?: (snapshot: CitizenComputedState) => void;
}

function compoundPct(rates: number[]): number {
  let factor = 1;
  for (const r of rates) {
    factor *= 1 + r / 100;
  }
  return (factor - 1) * 100;
}

function profileIcon(key: ProfileIconKey) {
  switch (key) {
    case "wallet":
      return Wallet;
    case "briefcase":
      return Briefcase;
    case "building":
      return Building2;
    case "users":
      return Users;
    case "sparkles":
      return Sparkles;
    case "scale":
    default:
      return Scale;
  }
}

const BUDGET_PRESETS = [2500, 4500, 8000, 15000] as const;

export function CitizenLayer({
  regions,
  region,
  onSelectRegion,
  profiles: profilesProp,
  groupsMeta: groupsMetaProp,
  profileId,
  customWeights,
  budgetBrl,
  horizonMonths,
  bulletin,
  onSelectProfile,
  onChangeCustomWeights,
  onChangeBudget,
  onChangeHorizon,
  onCopyShareUrl,
  copiedLink,
  shareUrl,
  onOpenAssistant,
  onNavigateTechnical,
  onComputedChange,
}: CitizenLayerProps) {
  const [factRows, setFactRows] = useState<FactRow[]>([]);
  const [brazilHeadlineRows, setBrazilHeadlineRows] = useState<FactRow[]>([]);
  const [incomeGapRows, setIncomeGapRows] = useState<IncomeGapRow[]>([]);
  const [latestDiffusion, setLatestDiffusion] = useState<DiffusionLatestRow | null>(null);
  const [liveNowcast, setLiveNowcast] = useState<LiveNowcastHeader | null>(null);
  const [regionalLiveNowcast, setRegionalLiveNowcast] = useState<RegionalLiveNowcastRow | null>(null);
  const [stratumWeightRows, setStratumWeightRows] = useState<StratumWeightRow[]>([]);
  const [loading, setLoading] = useState(true);

  const [showCustomSliders, setShowCustomSliders] = useState<boolean>(Boolean(customWeights));
  const [evolutionMode, setEvolutionMode] = useState<"base1000" | "monthly">("base1000");
  const [exploreTab, setExploreTab] = useState<"simulator" | "comparator" | "charts">("simulator");
  const [budgetText, setBudgetText] = useState<string>(() => formatBrlInput(budgetBrl));
  const [pinnedGroups, setPinnedGroups] = useState<Set<string>>(() => new Set());
  const [shareMenuOpen, setShareMenuOpen] = useState(false);
  const [shareFeedback, setShareFeedback] = useState<string | null>(null);
  const shareMenuRef = useRef<HTMLDivElement | null>(null);

  // Pocket shock simulator sliders (%)
  const [fuelShock, setFuelShock] = useState(15);
  const [energyShock, setEnergyShock] = useState(0);
  const [foodShock, setFoodShock] = useState(0);
  const [rentShock, setRentShock] = useState(0);

  useEffect(() => {
    if (customWeights) setShowCustomSliders(true);
  }, [customWeights]);

  useEffect(() => {
    const currentParsed = parseBrlInput(budgetText);
    if (currentParsed === null || Math.round(currentParsed) !== Math.round(budgetBrl)) {
      setBudgetText(formatBrlInput(budgetBrl));
    }
  }, [budgetBrl]);

  useEffect(() => {
    if (!shareMenuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (shareMenuRef.current && !shareMenuRef.current.contains(e.target as Node)) {
        setShareMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [shareMenuOpen]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all([
      queryRows<FactRow>(
        `SELECT ref_month, region_code, item_code, monthly_pct, weight_pct
         FROM fact_ipca_groups
         WHERE region_code = ? AND monthly_pct IS NOT NULL
         ORDER BY ref_month ASC`,
        [region.region_code]
      ),
      queryRows<FactRow>(
        `SELECT ref_month, region_code, item_code, monthly_pct, weight_pct
         FROM fact_ipca_groups
         WHERE region_code = '1' AND item_code = '7169' AND monthly_pct IS NOT NULL
         ORDER BY ref_month ASC`
      ),
      queryRows<IncomeGapRow>(
        `SELECT ref_month, low_income_12m_pct, high_income_12m_pct, ipca_12m_pct, gap_12m_pp
         FROM mart_income_gap
         WHERE region_code = ? AND low_income_12m_pct IS NOT NULL
         ORDER BY ref_month ASC`,
        [region.region_code]
      ),
      queryRows<DiffusionLatestRow>(
        `SELECT ref_month, total_subitems, positive_subitems, diffusion_pct
         FROM mart_diffusion_index
         WHERE region_code = ?
         ORDER BY ref_month DESC
         LIMIT 1`,
        [region.region_code]
      ),
      queryRows<LiveNowcastHeader>(
        `SELECT target_ref_month, point_forecast_pct, lower_80_pct, upper_80_pct, focus_median_pct
         FROM mart_nowcast_runs
         WHERE model_name = 'hierarchical_mintrace'
         ORDER BY target_ref_month DESC
         LIMIT 1`
      ),
      queryRows<RegionalLiveNowcastRow>(
        `SELECT target_ref_month, region_code, region_name, uf_code, has_ipca15,
                methodology_tier, national_anchor_pct, predicted_spread_pp,
                point_forecast_pct, lower_80_pct, upper_80_pct
         FROM mart_nowcast_regional
         WHERE region_code = ? AND is_live = true
         ORDER BY target_ref_month DESC
         LIMIT 1`,
        [region.region_code]
      ),
      queryRows<StratumWeightRow>(
        `SELECT ref_month, region_code, item_code, inpc_low_weight_pct,
                ipca_official_weight_pct, high_income_weight_pct, weight_source
         FROM dim_regional_stratum_weights
         WHERE region_code = ?`,
        [region.region_code]
      ),
    ])
      .then(([regRows, brRows, gapRows, diffRows, ncRows, regNcRows, wRows]) => {
        if (!active) return;
        setFactRows(regRows);
        setBrazilHeadlineRows(brRows);
        setIncomeGapRows(gapRows);
        setLatestDiffusion(diffRows[0] ?? null);
        setLiveNowcast(ncRows[0] ?? null);
        setRegionalLiveNowcast(regNcRows[0] ?? null);
        setStratumWeightRows(wRows);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [region.region_code]);

  const activeProfiles =
    profilesProp && profilesProp.length > 0 ? profilesProp : HOUSEHOLD_PROFILES;
  const activeGroups =
    groupsMetaProp && groupsMetaProp.length > 0 ? groupsMetaProp : IPCA_GROUPS;

  const preset = useMemo(
    () => activeProfiles.find((p) => p.id === profileId) ?? activeProfiles[0],
    [activeProfiles, profileId]
  );

  const { latestOfficialWeights, latestShockItemWeights, latestMonth } = useMemo(() => {
    const months = Array.from(new Set(factRows.map((r) => r.ref_month))).sort();
    const latest = months[months.length - 1] ?? "";
    const offWeights: Record<string, number> = {};
    const itemWeights: Record<string, number> = {};
    for (const row of factRows) {
      if (row.ref_month !== latest || row.weight_pct === null) continue;
      itemWeights[row.item_code] = row.weight_pct;
      if (activeGroups.some((g) => g.code === row.item_code)) {
        offWeights[row.item_code] = row.weight_pct;
      }
    }
    return {
      latestOfficialWeights: offWeights,
      latestShockItemWeights: itemWeights,
      latestMonth: latest,
    };
  }, [factRows, activeGroups]);

  const cityStratumWeights = useMemo(() => {
    if (stratumWeightRows.length < 9) return null;
    const low: Record<string, number> = {};
    const high: Record<string, number> = {};
    const official: Record<string, number> = {};
    for (const row of stratumWeightRows) {
      low[row.item_code] = row.inpc_low_weight_pct;
      high[row.item_code] = row.high_income_weight_pct;
      official[row.item_code] = row.ipca_official_weight_pct;
    }
    return {
      low,
      high,
      official,
      source: stratumWeightRows[0]?.weight_source ?? "ibge_inpc_ipca_official",
      refMonth: stratumWeightRows[0]?.ref_month ?? "",
    };
  }, [stratumWeightRows]);

  const activeWeights: Record<string, number> = useMemo(() => {
    if (customWeights) return customWeights;
    if (cityStratumWeights && cityStratumWeights.source === "ibge_inpc_ipca_official") {
      if (profileId === "low_income_pof") return cityStratumWeights.low;
      if (profileId === "high_income_pof") return cityStratumWeights.high;
      if (profileId === "official_ipca") return cityStratumWeights.official;
    }
    if (preset.weights) return preset.weights;
    if (Object.keys(latestOfficialWeights).length === 9) return latestOfficialWeights;
    return activeProfiles[0].weights!;
  }, [customWeights, cityStratumWeights, profileId, preset, latestOfficialWeights, activeProfiles]);

  const usingOfficialCityStratum =
    !customWeights &&
    cityStratumWeights?.source === "ibge_inpc_ipca_official" &&
    (profileId === "low_income_pof" ||
      profileId === "high_income_pof" ||
      profileId === "official_ipca");

  const isOfficialDynamic = !customWeights && preset.weights === null;
  const activeProfileLabel = customWeights ? "Cesta Personalizada" : preset.shortLabel;

  // Core personal inflation math + R$/month driver breakdown
  const personalStats = useMemo(() => {
    const brByMonth = new Map<string, number>();
    for (const r of brazilHeadlineRows) {
      if (r.monthly_pct !== null) brByMonth.set(r.ref_month, r.monthly_pct);
    }

    const byMonth = new Map<string, Map<string, { m: number; w: number }>>();
    for (const r of factRows) {
      if (r.monthly_pct === null) continue;
      if (!byMonth.has(r.ref_month)) byMonth.set(r.ref_month, new Map());
      byMonth.get(r.ref_month)!.set(r.item_code, {
        m: r.monthly_pct,
        w: r.weight_pct ?? 0,
      });
    }

    const allMonths = Array.from(byMonth.keys()).sort();
    const series = allMonths
      .map((m) => {
        const items = byMonth.get(m)!;
        const regOff = items.get("7169")?.m;
        const brOff = brByMonth.get(m);
        if (regOff === undefined || brOff === undefined) return null;

        let personal = regOff;
        if (!isOfficialDynamic) {
          let num = 0;
          let den = 0;
          for (const g of IPCA_GROUPS) {
            const entry = items.get(g.code);
            if (entry) {
              num += entry.m * (activeWeights[g.code] ?? 0);
              den += activeWeights[g.code] ?? 0;
            }
          }
          if (den > 0) personal = num / den;
        }
        return { refMonth: m, personal, regOff, brOff, items };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);

    const windowSlice = series.slice(-horizonMonths);
    const cumPersonal = compoundPct(windowSlice.map((s) => s.personal));
    const cumRegional = compoundPct(windowSlice.map((s) => s.regOff));
    const cumBrazil = compoundPct(windowSlice.map((s) => s.brOff));

    // Cumulative index base R$ 1.000 series
    let fPers = 1000;
    let fReg = 1000;
    let fBr = 1000;
    const base1000Series = windowSlice.map((s) => {
      fPers *= 1 + s.personal / 100;
      fReg *= 1 + s.regOff / 100;
      fBr *= 1 + s.brOff / 100;
      return {
        refMonth: s.refMonth,
        personalVal: Number(fPers.toFixed(2)),
        regionalVal: Number(fReg.toFixed(2)),
        brazilVal: Number(fBr.toFixed(2)),
      };
    });

    const rawGroupContribs = IPCA_GROUPS.map((g) => {
      const groupRates: number[] = [];
      let sumWeightPct = 0;
      let nObs = 0;
      for (const s of windowSlice) {
        const entry = s.items.get(g.code);
        if (!entry) continue;
        groupRates.push(entry.m);
        sumWeightPct += isOfficialDynamic ? entry.w : (activeWeights[g.code] ?? 0);
        nObs += 1;
      }
      const cumPct = compoundPct(groupRates);
      const weight = nObs > 0 ? sumWeightPct / nObs : (activeWeights[g.code] ?? 0);
      const contribPp = (weight * cumPct) / 100;
      const monthlyBrl = (budgetBrl * contribPp) / 100;
      return {
        code: g.code,
        label: g.shortLabel,
        fullLabel: g.label,
        weight,
        cumPct,
        contribPp,
        monthlyBrl,
      };
    });

    // Reconcile group monthlyBrl roughly to budgetImpactBrl for readable pocket cards
    const budgetImpactBrl = (budgetBrl * cumPersonal) / 100;
    const replacementNeededBrl = budgetBrl * (1 + cumPersonal / 100);
    const topDrivers = [...rawGroupContribs].sort((a, b) => b.monthlyBrl - a.monthlyBrl);
    const reliefDrivers = [...rawGroupContribs].sort((a, b) => a.monthlyBrl - b.monthlyBrl);

    return {
      windowSlice,
      base1000Series,
      cumPersonal,
      cumRegional,
      cumBrazil,
      deltaRegionalPp: cumPersonal - cumRegional,
      deltaBrazilPp: cumPersonal - cumBrazil,
      budgetImpactBrl,
      replacementNeededBrl,
      periodTotalLossBrl: budgetImpactBrl * horizonMonths,
      topDrivers,
      reliefDrivers,
    };
  }, [factRows, brazilHeadlineRows, horizonMonths, isOfficialDynamic, activeWeights, budgetBrl]);

  // Publish live summary snapshot to parent for the Assistant Drawer
  useEffect(() => {
    if (!onComputedChange) return;
    onComputedChange({
      profileLabel: activeProfileLabel,
      activeWeights,
      latestOfficialWeights,
      latestShockItemWeights,
      personalStats:
        personalStats.windowSlice.length > 0
          ? {
              cumPersonal: personalStats.cumPersonal,
              cumRegional: personalStats.cumRegional,
              cumBrazil: personalStats.cumBrazil,
              deltaRegionalPp: personalStats.deltaRegionalPp,
              deltaBrazilPp: personalStats.deltaBrazilPp,
              budgetImpactBrl: personalStats.budgetImpactBrl,
              replacementNeededBrl: personalStats.replacementNeededBrl,
              latestMonth,
              topDrivers: personalStats.topDrivers.slice(0, 3),
              reliefDrivers: personalStats.reliefDrivers.slice(0, 3),
            }
          : null,
    });
  }, [
    onComputedChange,
    activeProfileLabel,
    activeWeights,
    latestOfficialWeights,
    latestShockItemWeights,
    personalStats,
    latestMonth,
  ]);

  // Dynamic plain-Portuguese narrative reacting to every change
  const dynamicNarrative = useMemo(() => {
    const top1 = personalStats.topDrivers[0];
    const top2 = personalStats.topDrivers[1];
    const relief = personalStats.reliefDrivers[0];
    if (!top1) return null;

    const absGap = Math.abs(personalStats.deltaRegionalPp);
    let relationPhrase = `praticamente empatada com a média de ${region.region_name}`;
    if (personalStats.deltaRegionalPp >= 0.1) {
      relationPhrase = `${absGap.toFixed(2).replace(".", ",")} ponto percentual acima do IPCA oficial de ${region.region_name}`;
    } else if (personalStats.deltaRegionalPp <= -0.1) {
      relationPhrase = `${absGap.toFixed(2).replace(".", ",")} ponto percentual abaixo do IPCA oficial de ${region.region_name}`;
    }

    const reliefNote =
      relief && relief.monthlyBrl < 0
        ? ` Já **${relief.fullLabel}** ajudou a frear o gasto, gerando alívio de **${fmtBrl(Math.abs(relief.monthlyBrl), 0)}/mês**.`
        : relief
          ? ` Por outro lado, **${relief.fullLabel}** foi a categoria que menos subiu (${fmtPct(relief.cumPct, 2, true)}).`
          : "";

    return {
      relationPhrase,
      top1,
      top2,
      reliefNote,
    };
  }, [personalStats, region.region_name]);

  // Pocket shock simulation
  const shockImpact = useMemo(() => {
    const scale = (groupCode: string) => {
      if (isOfficialDynamic) return 1;
      const off = latestOfficialWeights[groupCode] ?? 0;
      if (off <= 0) return 0;
      return (activeWeights[groupCode] ?? 0) / off;
    };

    const fuelW =
      (latestShockItemWeights["7656"] ?? 0) * scale("7625") +
      (latestShockItemWeights["7480"] ?? 0) * scale("7445");
    const energyW = (latestShockItemWeights["7484"] ?? 0) * scale("7445");
    const foodW = (latestShockItemWeights["7171"] ?? 0) * scale("7170");
    const rentW = (latestShockItemWeights["7447"] ?? 0) * scale("7445");

    const channels = [
      { key: "fuels", label: "Combustíveis e gás de cozinha", shock: fuelShock, weight: fuelW },
      { key: "energy", label: "Conta de luz residencial", shock: energyShock, weight: energyW },
      { key: "food", label: "Alimentação em casa", shock: foodShock, weight: foodW },
      { key: "rent", label: "Aluguel e taxas", shock: rentShock, weight: rentW },
    ].map((ch) => {
      const impactPp = (ch.weight * ch.shock) / 100;
      const monthlyBrl = (budgetBrl * impactPp) / 100;
      return { ...ch, impactPp, monthlyBrl, annualBrl: monthlyBrl * 12 };
    });

    const totalPp = channels.reduce((acc, c) => acc + c.impactPp, 0);
    const totalMonthlyBrl = channels.reduce((acc, c) => acc + c.monthlyBrl, 0);
    return { channels, totalPp, totalMonthlyBrl, totalAnnualBrl: totalMonthlyBrl * 12 };
  }, [
    isOfficialDynamic,
    latestOfficialWeights,
    latestShockItemWeights,
    activeWeights,
    fuelShock,
    energyShock,
    foodShock,
    rentShock,
    budgetBrl,
  ]);

  const comparisonChartOption: EditorialChartOption = useMemo(() => {
    const isBase1000 = evolutionMode === "base1000";
    const labels = personalStats.windowSlice.map((s) => formatMonthShort(s.refMonth));

    return {
      tooltip: {
        trigger: "axis",
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [];
          if (items.length === 0) return "";
          const idx = (items[0] as { dataIndex: number }).dataIndex;
          const rawMonth = personalStats.windowSlice[idx]?.refMonth ?? "";
          const header = `<div style="font-weight:700;margin-bottom:4px">${formatMonthMedium(rawMonth)}</div>`;
          const lines = items.map((it) => {
            const p = it as { seriesName: string; value: number; color: string };
            const formatted = isBase1000
              ? fmtBrl(p.value, 2)
              : `${p.value.toFixed(2).replace(".", ",")}% no mês`;
            return `<div style="display:flex;justify-content:space-between;gap:14px">
              <span><span style="display:inline-block;width:8px;height:8px;border-radius:99px;background:${p.color};margin-right:6px"></span>${p.seriesName}</span>
              <strong>${formatted}</strong>
            </div>`;
          });
          return header + lines.join("");
        },
      },
      legend: {
        data: ["Sua Cesta", `Oficial (${region.region_name})`, "IPCA Brasil"],
        bottom: 0,
        textStyle: { color: "#57534e", fontSize: 11 },
      },
      grid: { top: 20, left: isBase1000 ? 64 : 48, right: 16, bottom: 42 },
      xAxis: {
        type: "category",
        data: labels,
        axisLabel: { color: "#78716c", fontSize: 11 },
        axisLine: { lineStyle: { color: "#e7e5e4" } },
      },
      yAxis: {
        type: "value",
        scale: isBase1000,
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          formatter: (val: number) =>
            isBase1000 ? `R$ ${Math.round(val)}` : `${val.toFixed(1).replace(".", ",")}%`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      series: [
        {
          name: "Sua Cesta",
          type: "line",
          smooth: true,
          symbolSize: 6,
          lineStyle: { width: 3, color: "#0F5C58" },
          itemStyle: { color: "#0F5C58" },
          areaStyle: isBase1000
            ? { color: "rgba(15, 92, 88, 0.08)" }
            : undefined,
          data: isBase1000
            ? personalStats.base1000Series.map((s) => s.personalVal)
            : personalStats.windowSlice.map((s) => Number(s.personal.toFixed(2))),
        },
        {
          name: `Oficial (${region.region_name})`,
          type: "line",
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2, type: "dashed", color: "#C84B31" },
          itemStyle: { color: "#C84B31" },
          data: isBase1000
            ? personalStats.base1000Series.map((s) => s.regionalVal)
            : personalStats.windowSlice.map((s) => Number(s.regOff.toFixed(2))),
        },
        {
          name: "IPCA Brasil",
          type: "line",
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.8, color: "#a8a29e" },
          itemStyle: { color: "#a8a29e" },
          data: isBase1000
            ? personalStats.base1000Series.map((s) => s.brazilVal)
            : personalStats.windowSlice.map((s) => Number(s.brOff.toFixed(2))),
        },
      ],
    };
  }, [personalStats, region.region_name, evolutionMode]);

  const latestIncomeGap = incomeGapRows[incomeGapRows.length - 1] ?? null;

  const incomeGapOption: EditorialChartOption = useMemo(
    () => ({
      tooltip: {
        trigger: "axis",
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [];
          if (items.length === 0) return "";
          const idx = (items[0] as { dataIndex: number }).dataIndex;
          const rawMonth = incomeGapRows[idx]?.ref_month ?? "";
          const header = `<div style="font-weight:700;margin-bottom:4px">Acumulado 12m até ${formatMonthMedium(rawMonth)}</div>`;
          const lines = items.map((it) => {
            const p = it as { seriesName: string; value: number; color: string };
            return `<div style="display:flex;justify-content:space-between;gap:14px">
              <span><span style="display:inline-block;width:8px;height:8px;border-radius:99px;background:${p.color};margin-right:6px"></span>${p.seriesName}</span>
              <strong>${p.value.toFixed(2).replace(".", ",")}%</strong>
            </div>`;
          });
          return header + lines.join("");
        },
      },
      legend: {
        data: ["Baixa Renda (POF)", "IPCA Oficial", "Alta Renda (POF)"],
        bottom: 0,
        textStyle: { color: "#57534e", fontSize: 11 },
      },
      grid: { top: 20, left: 48, right: 16, bottom: 42 },
      xAxis: {
        type: "category",
        data: incomeGapRows.map((r) => formatMonthShort(r.ref_month)),
        axisLabel: { color: "#78716c", fontSize: 11 },
        axisLine: { lineStyle: { color: "#e7e5e4" } },
      },
      yAxis: {
        type: "value",
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          formatter: (val: number) => `${val.toFixed(0)}%`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      series: [
        {
          name: "Baixa Renda (POF)",
          type: "line",
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2.5, color: "#C84B31" },
          itemStyle: { color: "#C84B31" },
          data: incomeGapRows.map((r) => Number((r.low_income_12m_pct ?? 0).toFixed(2))),
        },
        {
          name: "IPCA Oficial",
          type: "line",
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.8, type: "dashed", color: "#78716c" },
          itemStyle: { color: "#78716c" },
          data: incomeGapRows.map((r) => Number((r.ipca_12m_pct ?? 0).toFixed(2))),
        },
        {
          name: "Alta Renda (POF)",
          type: "line",
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2.5, color: "#1D4ED8" },
          itemStyle: { color: "#1D4ED8" },
          data: incomeGapRows.map((r) => Number((r.high_income_12m_pct ?? 0).toFixed(2))),
        },
      ],
    }),
    [incomeGapRows]
  );

  const handleSliderChange = (groupCode: string, nextVal: number) => {
    const allCodes = IPCA_GROUPS.map((g) => g.code);
    const rebalanced = rebalanceWeightsLocked(
      activeWeights,
      groupCode,
      nextVal,
      allCodes,
      pinnedGroups
    );
    onChangeCustomWeights(rebalanced);
  };

  const toggleGroupPin = (groupCode: string) => {
    setPinnedGroups((prev) => {
      const next = new Set(prev);
      if (next.has(groupCode)) {
        next.delete(groupCode);
      } else if (next.size < IPCA_GROUPS.length - 2) {
        next.add(groupCode);
      }
      return next;
    });
  };

  const totalWeightsPct = useMemo(
    () => activeGroups.reduce((acc, g) => acc + (activeWeights[g.code] ?? 0), 0),
    [activeGroups, activeWeights]
  );

  if (loading && factRows.length === 0) {
    return (
      <div className="rounded-2xl border border-stone-200 bg-white p-10 text-center text-sm text-stone-500">
        Calculando o custo de vida em {region.region_name}...
      </div>
    );
  }

  const shelfBlocksFilled = latestDiffusion
    ? Math.max(1, Math.min(10, Math.round(latestDiffusion.diffusion_pct / 10)))
    : 0;
  const maxDriverAbs = Math.max(
    1,
    ...personalStats.topDrivers.slice(0, 3).map((d) => Math.abs(d.monthlyBrl))
  );
  const maxReliefAbs = Math.max(
    1,
    ...personalStats.reliefDrivers.slice(0, 3).map((d) => Math.abs(d.monthlyBrl))
  );
  const aboveLocal = personalStats.deltaRegionalPp >= 0;

  const currentSharePayload = {
    regionName: region.region_name,
    profileLabel: activeProfileLabel,
    horizonMonths,
    cumPersonalPct: personalStats.cumPersonal,
    cumOfficialPct: personalStats.cumRegional,
    deltaPp: personalStats.deltaRegionalPp,
    budgetBrl,
    monthlyImpactBrl: personalStats.budgetImpactBrl,
    topDriverLabel: personalStats.topDrivers[0]?.fullLabel ?? "Alimentação e bebidas",
    topDriverBrl: personalStats.topDrivers[0]?.monthlyBrl ?? 0,
    shareUrl: shareUrl || window.location.href,
  };

  const handleCopyRichSummary = async () => {
    const text = buildShareSummaryText(currentSharePayload);
    try {
      await navigator.clipboard.writeText(text);
      setShareFeedback("Resumo + link copiado!");
      setTimeout(() => setShareFeedback(null), 2200);
    } catch {
      window.prompt("Copie o resumo do seu cálculo:", text);
    }
    setShareMenuOpen(false);
  };

  const handleDownloadCard = () => {
    downloadShareCardPng(currentSharePayload);
    setShareFeedback("Card PNG baixado!");
    setTimeout(() => setShareFeedback(null), 2200);
    setShareMenuOpen(false);
  };

  return (
    <div className="space-y-8">
      {/* STEP 1 & 2: Setup Studio */}
      <section className="rounded-2xl border border-stone-200/90 bg-white p-5 shadow-xs sm:p-6">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* Step 1: Location */}
          <div className="lg:col-span-4">
            <div className="mb-2 flex items-center gap-2">
              <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[#0F5C58] text-xs font-bold text-white">
                1
              </span>
              <h2 className="font-editorial text-base font-semibold text-stone-900">
                Onde você mora?
              </h2>
            </div>

            <div className="relative">
              <MapPin className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-[#0F5C58]" />
              <select
                aria-label="Selecionar cidade ou região IBGE"
                value={region.region_code}
                onChange={(e) => onSelectRegion(e.target.value)}
                className="w-full rounded-xl border border-stone-300 bg-[#FAF8F5] py-2.5 pr-3 pl-9 text-sm font-semibold text-stone-900 transition focus:border-[#0F5C58] focus:bg-white focus:outline-none"
              >
                {regions.map((r) => (
                  <option key={r.region_code} value={r.region_code}>
                    {r.is_headline_brazil ? `${r.region_name} (Média Nacional)` : r.region_name}
                  </option>
                ))}
              </select>
            </div>

            <p className="mt-2 rounded-lg bg-[#FAF8F5] px-3 py-2 text-[11px] leading-relaxed text-stone-600">
              {region.is_headline_brazil ? (
                <>
                  Índice nacional agregado pelo IBGE a partir das <strong>16 regiões</strong>{" "}
                  pesquisadas.
                </>
              ) : (
                <>
                  Usando preços e pesos reais de <strong>{region.region_name}</strong> (1 das 16
                  áreas IBGE, distinto da média nacional).
                </>
              )}
            </p>

            {/* Budget & Horizon */}
            <div className="mt-4 space-y-3 border-t border-stone-100 pt-4">
              <div>
                <div className="mb-1.5 flex items-center justify-between">
                  <label className="text-xs font-semibold text-stone-700">
                    Seu gasto mensal total
                  </label>
                  <span className="text-[11px] text-stone-500">Para calcular em R$</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {BUDGET_PRESETS.map((val) => {
                    const isPreset = Math.round(budgetBrl) === val;
                    return (
                      <button
                        key={val}
                        type="button"
                        aria-pressed={isPreset}
                        onClick={() => {
                          setBudgetText(formatBrlInput(val));
                          onChangeBudget(val);
                        }}
                        className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none ${
                          isPreset
                            ? "bg-[#0F5C58] text-white"
                            : "border border-stone-200 bg-[#FAF8F5] text-stone-700 hover:bg-stone-100"
                        }`}
                      >
                        {fmtBrl(val, 0)}
                      </button>
                    );
                  })}
                </div>
                <div className="mt-2 flex items-center rounded-xl border border-stone-300 bg-[#FAF8F5] px-3 py-1.5 focus-within:border-[#0F5C58] focus-within:bg-white">
                  <span className="mr-1.5 text-xs font-semibold text-stone-500">R$</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    placeholder="4.500"
                    aria-label="Orçamento mensal personalizado em reais"
                    value={budgetText}
                    onChange={(e) => {
                      const raw = e.target.value;
                      setBudgetText(raw);
                      const parsed = parseBrlInput(raw);
                      if (parsed !== null && parsed >= 100) {
                        onChangeBudget(parsed);
                      }
                    }}
                    onBlur={() => {
                      const parsed = parseBrlInput(budgetText);
                      if (parsed !== null && parsed >= 100) {
                        setBudgetText(formatBrlInput(parsed));
                        onChangeBudget(parsed);
                      } else {
                        setBudgetText(formatBrlInput(budgetBrl));
                      }
                    }}
                    className="w-full bg-transparent text-sm font-semibold text-stone-900 tabular-nums focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold text-stone-700">
                  Período analisado
                </label>
                <div className="grid grid-cols-4 gap-1.5">
                  {[
                    [3, "3 meses"],
                    [6, "6 meses"],
                    [12, "1 ano"],
                    [24, "2 anos"],
                  ].map(([h, label]) => (
                    <button
                      key={h}
                      type="button"
                      aria-pressed={horizonMonths === h}
                      onClick={() => onChangeHorizon(h as number)}
                      className={`rounded-lg py-1.5 text-xs font-semibold transition focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none ${
                        horizonMonths === h
                          ? "bg-stone-900 text-white"
                          : "border border-stone-200 bg-[#FAF8F5] text-stone-700 hover:bg-stone-100"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>

          {/* Step 2: Profile Cards */}
          <div className="lg:col-span-8">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[#0F5C58] text-xs font-bold text-white">
                  2
                </span>
                <h2 className="font-editorial text-base font-semibold text-stone-900">
                  Como sua casa gasta o orçamento?
                </h2>
              </div>

              <div className="relative" ref={shareMenuRef}>
                <button
                  type="button"
                  aria-expanded={shareMenuOpen}
                  onClick={() => setShareMenuOpen((o) => !o)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-semibold text-stone-700 transition hover:bg-stone-50 focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none"
                >
                  <Share2 className="h-3.5 w-3.5 text-[#0F5C58]" />
                  {shareFeedback ?? (copiedLink ? "Link copiado!" : "Compartilhar cálculo")}
                  <ChevronDown className="h-3 w-3 text-stone-400" />
                </button>

                {shareMenuOpen && (
                  <div className="absolute right-0 z-20 mt-1.5 w-64 rounded-xl border border-stone-200 bg-white p-1.5 shadow-lg">
                    <button
                      type="button"
                      onClick={handleCopyRichSummary}
                      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs font-semibold text-stone-800 hover:bg-[#FAF8F5]"
                    >
                      <Copy className="h-3.5 w-3.5 text-[#0F5C58]" />
                      Copiar resumo + link (WhatsApp)
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        onCopyShareUrl();
                        setShareMenuOpen(false);
                      }}
                      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs font-semibold text-stone-800 hover:bg-[#FAF8F5]"
                    >
                      <Link2 className="h-3.5 w-3.5 text-stone-500" />
                      Copiar apenas link do perfil
                    </button>
                    <button
                      type="button"
                      onClick={handleDownloadCard}
                      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs font-semibold text-stone-800 hover:bg-[#FAF8F5]"
                    >
                      <ImageDown className="h-3.5 w-3.5 text-[#C84B31]" />
                      Baixar card imagem (PNG)
                    </button>
                  </div>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
              {activeProfiles.map((p) => {
                const Icon = profileIcon(p.iconKey);
                const selected = !customWeights && profileId === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => {
                      setPinnedGroups(new Set());
                      onSelectProfile(p.id);
                    }}
                    className={`group flex flex-col justify-between rounded-xl border p-3.5 text-left transition focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none ${
                      selected
                        ? "border-[#0F5C58] bg-teal-50/50 ring-1 ring-[#0F5C58]"
                        : "border-stone-200 bg-[#FAF8F5]/60 hover:border-stone-300 hover:bg-white"
                    }`}
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`inline-flex h-7 w-7 items-center justify-center rounded-lg ${
                            selected
                              ? "bg-[#0F5C58] text-white"
                              : "bg-white text-stone-600 ring-1 ring-stone-200"
                          }`}
                        >
                          <Icon className="h-3.5 w-3.5" />
                        </span>
                        {selected && (
                          <span className="inline-flex items-center gap-0.5 rounded-full bg-[#0F5C58] px-2 py-0.5 text-[10px] font-semibold text-white">
                            <Check className="h-3 w-3" /> Ativo
                          </span>
                        )}
                      </div>
                      <div className="mt-2.5 text-sm font-bold text-stone-900">
                        {p.shortLabel}
                      </div>
                      <div className="mt-0.5 text-[11px] leading-snug text-stone-600">
                        {p.description}
                      </div>
                    </div>

                    <div className="mt-2.5 flex flex-wrap gap-1">
                      {(() => {
                        const officialWeightsForCard =
                          cityStratumWeights?.source === "ibge_inpc_ipca_official"
                            ? p.id === "low_income_pof"
                              ? cityStratumWeights.low
                              : p.id === "high_income_pof"
                                ? cityStratumWeights.high
                                : p.id === "official_ipca"
                                  ? cityStratumWeights.official
                                  : null
                            : null;
                        const pills = officialWeightsForCard
                          ? activeGroups
                              .map((g) => ({
                                label: g.shortLabel,
                                w: officialWeightsForCard[g.code] ?? 0,
                              }))
                              .sort((a, b) => b.w - a.w)
                              .slice(0, 2)
                              .map((x) => `${x.label} ${Math.round(x.w)}%`)
                          : p.topCategories;
                        return pills.map((cat) => (
                          <span
                            key={cat}
                            className="rounded-md bg-white/90 px-1.5 py-0.5 text-[10px] font-medium text-stone-600 ring-1 ring-stone-200/80"
                          >
                            {cat}
                          </span>
                        ));
                      })()}
                    </div>
                  </button>
                );
              })}
            </div>

            {/* Collapsible Fine-Tuning Sliders */}
            <div className="mt-3 rounded-xl border border-stone-200 bg-[#FAF8F5]/70 px-4 py-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={() => setShowCustomSliders((prev) => !prev)}
                  className="inline-flex items-center gap-2 text-xs font-semibold text-stone-800 hover:text-[#0F5C58]"
                >
                  <SlidersHorizontal className="h-3.5 w-3.5 text-[#0F5C58]" />
                  Ajustar manualmente quanto você gasta em cada categoria (9 grupos)
                  {showCustomSliders ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                </button>

                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800 ring-1 ring-emerald-200 tabular-nums">
                    Soma: {totalWeightsPct.toFixed(1).replace(".", ",")}%
                  </span>
                  {customWeights && (
                    <button
                      type="button"
                      onClick={() => {
                        setPinnedGroups(new Set());
                        onSelectProfile(profileId === "custom" ? "low_income_pof" : profileId);
                      }}
                      className="inline-flex items-center gap-1 rounded-md border border-stone-300 bg-white px-2 py-1 text-[11px] font-semibold text-stone-700 hover:bg-stone-100"
                    >
                      <RotateCcw className="h-3 w-3" /> Voltar para perfil padrão
                    </button>
                  )}
                </div>
              </div>

              {showCustomSliders && (
                <div className="mt-3 grid grid-cols-1 gap-3 border-t border-stone-200/80 pt-3 sm:grid-cols-2 lg:grid-cols-3">
                  {activeGroups.map((g) => {
                    const pct = activeWeights[g.code] ?? 0;
                    const brl = (budgetBrl * pct) / 100;
                    const isPinned = pinnedGroups.has(g.code);
                    return (
                      <div
                        key={g.code}
                        className={`rounded-lg bg-white p-2.5 ring-1 ${
                          isPinned ? "ring-amber-300" : "ring-stone-200/70"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-1 text-xs">
                          <span className="font-semibold text-stone-800" title={g.label}>
                            {g.shortLabel}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono text-[11px] font-bold text-[#0F5C58] tabular-nums">
                              {pct.toFixed(1).replace(".", ",")}% · {fmtBrl(brl, 0)}
                            </span>
                            <button
                              type="button"
                              onClick={() => toggleGroupPin(g.code)}
                              disabled={!isPinned && pinnedGroups.size >= IPCA_GROUPS.length - 2}
                              title={
                                isPinned
                                  ? "Destravar peso deste grupo"
                                  : "Travar peso enquanto ajusta os demais"
                              }
                              aria-label={isPinned ? `Destravar ${g.shortLabel}` : `Travar ${g.shortLabel}`}
                              className={`rounded p-1 transition ${
                                isPinned
                                  ? "bg-amber-100 text-amber-900"
                                  : "text-stone-400 hover:bg-stone-100 hover:text-stone-700 disabled:opacity-30"
                              }`}
                            >
                              {isPinned ? (
                                <Lock className="h-3 w-3" />
                              ) : (
                                <Unlock className="h-3 w-3" />
                              )}
                            </button>
                          </div>
                        </div>
                        <input
                          type="range"
                          min={0}
                          max={60}
                          step={0.5}
                          disabled={isPinned}
                          value={Number(pct.toFixed(1))}
                          onChange={(e) => handleSliderChange(g.code, Number(e.target.value))}
                          className="editorial-range mt-2 w-full disabled:opacity-50"
                        />
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
            <p className="mt-2 flex flex-wrap items-center gap-1 text-[11px] text-stone-500">
              {usingOfficialCityStratum ? (
                <span>
                  Usando os pesos oficiais de consumo do IBGE para{" "}
                  <strong className="text-stone-700">{region.region_name}</strong> (ref.{" "}
                  {formatMonthMedium(cityStratumWeights?.refMonth)}).
                </span>
              ) : (
                <span>
                  Perfis <em>Baixa Renda</em>, <em>Alta Renda</em> e <em>Média Oficial</em> usam os
                  pesos oficiais do IBGE de {region.region_name}; os demais são ajustáveis acima.
                </span>
              )}
              <InfoTip title="Como são definidos esses pesos?" align="left">
                O IBGE mede como cada faixa de renda divide o orçamento (pesquisa POF):{" "}
                <strong>Baixa Renda</strong> usa a cesta do INPC (famílias de 1 a 5 salários
                mínimos), <strong>Média Oficial</strong> usa o IPCA (1 a 40 salários mínimos) e{" "}
                <strong>Alta Renda</strong> reflete famílias acima de 5 salários mínimos.
              </InfoTip>
            </p>
          </div>
        </div>

        {/* Above-the-fold Live Mini-Verdict + Quick Anchors */}
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl bg-[#0B3B3A] px-4 py-3 text-white">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs">
            <span className="font-semibold text-teal-100/90">
              Resumo do seu bolso ({horizonMonths}m · {region.region_name}):
            </span>
            <span className="font-editorial text-lg font-semibold text-white tabular-nums">
              {fmtPct(personalStats.cumPersonal)}
            </span>
            <span className="inline-flex items-center gap-1 rounded-full bg-white/10 px-2.5 py-0.5 font-semibold text-amber-200 tabular-nums">
              <span>{fmtPp(personalStats.deltaRegionalPp)} vs. média da cidade</span>
              <InfoTip tone="dark" title="O que é ponto percentual (p.p.)?">
                Ponto percentual (p.p.) é a diferença direta entre duas taxas. Exemplo: se sua
                inflação foi 5% e a média da cidade foi 4%, a diferença é +1,00 p.p.
              </InfoTip>
            </span>
            <span className="font-semibold text-amber-300 tabular-nums">
              {fmtBrlSigned(personalStats.budgetImpactBrl, 0)}/mês no orçamento
            </span>
          </div>

          <nav aria-label="Navegação rápida" className="flex flex-wrap items-center gap-1.5 text-[11px]">
            {[
              ["#sec-veredito", "Resultado"],
              ["#sec-boletim", "Resumo do mês"],
              ["#sec-explorar", "Simular e comparar"],
            ].map(([href, label]) => (
              <a
                key={href}
                href={href}
                className="inline-flex items-center gap-1 rounded-lg bg-white/10 px-2.5 py-1 font-semibold text-teal-50 transition hover:bg-white/20"
              >
                {label}
                {href === "#sec-veredito" && <ArrowDown className="h-3 w-3" />}
              </a>
            ))}
          </nav>
        </div>
      </section>

      {/* STEP 3: THE POCKET VERDICT */}
      <section
        id="sec-veredito"
        className={`scroll-mt-20 space-y-5 transition-opacity duration-200 ${
          loading ? "opacity-60" : "opacity-100"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[#0F5C58] text-xs font-bold text-white">
              3
            </span>
            <h2 className="font-editorial text-xl font-semibold text-stone-900">
              O veredito do seu bolso em {horizonMonths} meses
            </h2>
          </div>
          <span className="text-xs text-stone-500">
            Dados oficiais até {formatMonthMedium(latestMonth)} · {region.region_name}
          </span>
        </div>

        {/* Verdict Hero Card */}
        <div className="rounded-2xl border border-stone-200 bg-white shadow-xs">
          <div className="grid grid-cols-1 lg:grid-cols-12">
            {/* Left: Main Inflation Score */}
            <div className="flex flex-col justify-between rounded-t-2xl border-b border-stone-200 bg-gradient-to-br from-[#0B3B3A] to-[#0F5C58] p-6 text-white lg:col-span-5 lg:rounded-l-2xl lg:rounded-tr-none lg:border-r lg:border-b-0">
              <div>
                <div className="text-xs font-semibold tracking-wider text-teal-100/80 uppercase">
                  Inflação da sua cesta · {activeProfileLabel}
                </div>
                <div className="mt-2 font-editorial text-5xl font-semibold tracking-tight tabular-nums sm:text-6xl">
                  {fmtPct(personalStats.cumPersonal)}
                </div>
                <div className="mt-3">
                  <span
                    className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${
                      aboveLocal
                        ? "bg-amber-300/20 text-amber-100 ring-1 ring-amber-300/40"
                        : "bg-emerald-300/20 text-emerald-100 ring-1 ring-emerald-300/40"
                    }`}
                  >
                    {aboveLocal ? (
                      <TrendingUp className="h-3.5 w-3.5" />
                    ) : (
                      <TrendingDown className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {Math.abs(personalStats.deltaRegionalPp) < 0.05
                        ? `Na média de ${region.region_name}`
                        : `${fmtPp(personalStats.deltaRegionalPp)} vs. IPCA de ${region.region_name}`}
                    </span>
                    <InfoTip tone="dark" title="O que é ponto percentual (p.p.)?" align="left">
                      Ponto percentual (p.p.) é a diferença direta entre duas taxas de inflação. Se
                      a sua deu 5,0% e a média oficial deu 4,0%, a diferença é +1,00 p.p.
                    </InfoTip>
                  </span>
                </div>
              </div>

              <div className="mt-6 grid grid-cols-2 gap-3 border-t border-white/15 pt-4 text-xs">
                {region.is_headline_brazil ? (
                  <>
                    <div>
                      <div className="inline-flex items-center gap-1 text-teal-100/70">
                        <span>IPCA Oficial Brasil</span>
                        <InfoTip tone="dark" title="O que é o IPCA?" align="left">
                          IPCA é o índice oficial de inflação do Brasil, calculado todo mês pelo
                          IBGE com base nos preços de 9 grupos de consumo nas principais regiões do
                          país.
                        </InfoTip>
                      </div>
                      <div className="mt-0.5 text-lg font-bold tabular-nums">
                        {fmtPct(personalStats.cumBrazil)}
                      </div>
                    </div>
                    <div>
                      <div className="text-teal-100/70">Diferença no seu perfil</div>
                      <div className="mt-0.5 text-lg font-bold tabular-nums">
                        {fmtPp(personalStats.deltaBrazilPp)}
                      </div>
                    </div>
                  </>
                ) : (
                  <>
                    <div>
                      <div className="inline-flex items-center gap-1 text-teal-100/70">
                        <span>IPCA {region.region_name}</span>
                        <InfoTip tone="dark" title="O que é o IPCA?" align="left">
                          IPCA é o índice oficial de inflação do Brasil, calculado todo mês pelo
                          IBGE com base nos preços de 9 grupos de consumo.
                        </InfoTip>
                      </div>
                      <div className="mt-0.5 text-lg font-bold tabular-nums">
                        {fmtPct(personalStats.cumRegional)}
                      </div>
                    </div>
                    <div>
                      <div className="text-teal-100/70">IPCA Brasil</div>
                      <div className="mt-0.5 text-lg font-bold tabular-nums">
                        {fmtPct(personalStats.cumBrazil)}
                      </div>
                    </div>
                  </>
                )}
              </div>
            </div>

            {/* Right: Plain-Portuguese Pocket Meaning */}
            <div className="flex flex-col justify-between p-6 lg:col-span-7">
              <div>
                <div className="text-xs font-bold tracking-wider text-[#0F5C58] uppercase">
                  Traduzido para o seu dinheiro
                </div>
                <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div className="rounded-xl bg-[#FAF8F5] p-4 ring-1 ring-stone-200/80">
                    <div className="text-xs text-stone-500">Para comprar o mesmo</div>
                    <div className="mt-1 font-editorial text-2xl font-semibold text-stone-900 tabular-nums">
                      {fmtBrl(personalStats.replacementNeededBrl, 0)}
                    </div>
                    <div className="mt-1 text-[11px] leading-snug text-stone-600 tabular-nums">
                      {fmtBrl(budgetBrl, 0)} + {fmtPct(personalStats.cumPersonal)} acumulado
                    </div>
                  </div>

                  <div className="rounded-xl bg-[#FAF8F5] p-4 ring-1 ring-stone-200/80">
                    <div className="text-xs text-stone-500">Custo extra no mês</div>
                    <div className="mt-1 font-editorial text-2xl font-semibold text-[#C84B31] tabular-nums">
                      {fmtBrlSigned(personalStats.budgetImpactBrl, 0)}
                    </div>
                    <div className="mt-1 text-[11px] leading-snug text-stone-600 tabular-nums">
                      {fmtBrl(budgetBrl, 0)} × {fmtPct(personalStats.cumPersonal)} ({horizonMonths}m)
                    </div>
                  </div>

                  <div className="rounded-xl bg-[#FAF8F5] p-4 ring-1 ring-stone-200/80">
                    <div className="text-xs text-stone-500">Reposição salarial</div>
                    <div className="mt-1 font-editorial text-2xl font-semibold text-stone-900 tabular-nums">
                      {fmtPct(personalStats.cumPersonal, 2, true)}
                    </div>
                    <div className="mt-1 text-[11px] leading-snug text-stone-600">
                      Reajuste mínimo na renda para não perder poder de compra
                    </div>
                  </div>
                </div>

                {/* Dynamic Narrative Box */}
                {dynamicNarrative && (
                  <div className="mt-4 rounded-xl border border-teal-200/70 bg-teal-50/40 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-xs font-bold text-[#0F5C58]">
                        <Sparkles className="h-3.5 w-3.5" /> Leitura personalizada da sua cesta
                      </span>
                      <button
                        type="button"
                        onClick={onOpenAssistant}
                        className="inline-flex items-center gap-1 text-xs font-semibold text-[#0F5C58] hover:underline"
                      >
                        <Bot className="h-3.5 w-3.5" /> Tirar dúvida com o Assistente{" "}
                        <ArrowRight className="h-3 w-3" />
                      </button>
                    </div>
                    <p className="mt-1.5 text-sm leading-relaxed text-stone-700">
                      Sua inflação acumulada em {horizonMonths} meses ficou{" "}
                      <strong className="text-stone-900">{dynamicNarrative.relationPhrase}</strong>.
                      O maior vilão do seu bolso foi{" "}
                      <strong className="text-stone-900">
                        {dynamicNarrative.top1.fullLabel}
                      </strong>{" "}
                      (cerca de{" "}
                      <strong className="text-[#C84B31]">
                        {fmtBrlSigned(dynamicNarrative.top1.monthlyBrl, 0)}/mês
                      </strong>
                      {dynamicNarrative.top2
                        ? `, seguido por ${dynamicNarrative.top2.fullLabel}`
                        : ""}
                      ).
                      {dynamicNarrative.reliefNote.split("**").map((part, i) =>
                        i % 2 === 1 ? (
                          <strong key={i} className="text-stone-900">
                            {part}
                          </strong>
                        ) : (
                          <span key={i}>{part}</span>
                        )
                      )}
                    </p>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* Villains vs Reliefs in R$/month */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
            <div className="mb-3 flex items-center justify-between">
              <div>
                <h3 className="font-editorial text-base font-semibold text-stone-900">
                  O que mais pesou no seu orçamento
                </h3>
                <p className="text-xs text-stone-500">
                  Impacto estimado em reais/mês considerando seu perfil de gastos
                </p>
              </div>
              <span className="rounded-full bg-rose-50 px-2.5 py-0.5 text-[11px] font-semibold text-[#C84B31]">
                Vilões ({horizonMonths}m)
              </span>
            </div>

            <div className="space-y-3">
              {personalStats.topDrivers.slice(0, 3).map((d) => {
                const widthPct = Math.min(100, (Math.abs(d.monthlyBrl) / maxDriverAbs) * 100);
                return (
                  <div key={d.code} className="rounded-xl bg-[#FAF8F5] p-3">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-sm font-semibold text-stone-900">{d.fullLabel}</span>
                      <span className="font-mono text-sm font-bold text-[#C84B31] tabular-nums">
                        {fmtBrlSigned(d.monthlyBrl, 0)}/mês
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[11px] text-stone-500 tabular-nums">
                      <span>Peso no orçamento: {d.weight.toFixed(1).replace(".", ",")}%</span>
                      <span>Alta no período: {fmtPct(d.cumPct, 2, true)}</span>
                    </div>
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-stone-200">
                      <div
                        className="h-full rounded-full bg-[#C84B31]"
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
            <div className="mb-3 flex items-center justify-between">
              <div>
                <h3 className="font-editorial text-base font-semibold text-stone-900">
                  O que segurou ou aliviou a conta
                </h3>
                <p className="text-xs text-stone-500">
                  Categorias com menor pressão ou recuo de preços no período
                </p>
              </div>
              <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-blue-700">
                Menores pressões
              </span>
            </div>

            <div className="space-y-3">
              {personalStats.reliefDrivers.slice(0, 3).map((d) => {
                const isDrop = d.monthlyBrl < 0;
                const widthPct = Math.max(
                  4,
                  Math.min(100, (Math.abs(d.monthlyBrl) / maxReliefAbs) * 100)
                );
                return (
                  <div key={d.code} className="rounded-xl bg-[#FAF8F5] p-3">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="text-sm font-semibold text-stone-900">{d.fullLabel}</span>
                      <span
                        className={`font-mono text-sm font-bold tabular-nums ${
                          isDrop ? "text-blue-700" : "text-stone-700"
                        }`}
                      >
                        {fmtBrlSigned(d.monthlyBrl, 0)}/mês
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[11px] text-stone-500 tabular-nums">
                      <span>Peso no orçamento: {d.weight.toFixed(1).replace(".", ",")}%</span>
                      <span>Variação no período: {fmtPct(d.cumPct, 2, true)}</span>
                    </div>
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-stone-200">
                      <div
                        className={`h-full rounded-full ${isDrop ? "bg-blue-600" : "bg-stone-400"}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* Context Row: Shelf Thermometer + Next Month Preview */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* Shelf Diffusion Thermometer */}
          <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <h3 className="font-editorial text-base font-semibold text-stone-900">
                  Termômetro das Prateleiras ({region.region_name})
                </h3>
                <InfoTip title="Como ler este termômetro?">
                  Mostra quantos produtos, entre todos os pesquisados pelo IBGE na sua região,
                  ficaram mais caros no último mês. Quanto mais blocos acesos, mais espalhada está a
                  alta de preços.
                </InfoTip>
              </div>
              <span className="text-xs font-medium text-stone-500">
                {formatMonthMedium(latestDiffusion?.ref_month)}
              </span>
            </div>

            {latestDiffusion ? (
              <>
                <div className="mt-3 flex items-center gap-1.5" aria-hidden="true">
                  {Array.from({ length: 10 }).map((_, idx) => (
                    <span
                      key={idx}
                      className={`h-3 flex-1 rounded-sm transition ${
                        idx < shelfBlocksFilled ? "bg-[#C84B31]" : "bg-stone-200"
                      }`}
                    />
                  ))}
                </div>
                <p className="mt-3 text-sm leading-relaxed text-stone-700">
                  Cerca de <strong className="text-stone-900">{shelfBlocksFilled} em cada 10</strong>{" "}
                  itens pesquisados pelo IBGE em {region.region_name} subiram de preço no último mês
                  ({latestDiffusion.positive_subitems} de {latestDiffusion.total_subitems} itens
                  pesquisados, ou{" "}
                  <strong className="tabular-nums">
                    {latestDiffusion.diffusion_pct.toFixed(1).replace(".", ",")}%
                  </strong>
                  ).
                </p>
              </>
            ) : (
              <p className="mt-2 text-xs text-stone-500">Sem dados de difusão carregados.</p>
            )}
          </div>

          {/* Next Month Live Nowcast Plain-Portuguese Preview */}
          <div className="rounded-2xl border border-amber-200/80 bg-amber-50/50 p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <TrendingUp className="h-4 w-4 text-amber-800" />
                <h3 className="font-editorial text-base font-semibold text-amber-950">
                  Prévia de {region.region_name} (
                  {formatMonthMedium(
                    regionalLiveNowcast?.target_ref_month ?? liveNowcast?.target_ref_month
                  )}
                  )
                </h3>
                <InfoTip title="Como estimamos o próximo mês?">
                  Combinamos a prévia oficial de preços do meio do mês (IPCA-15), os preços semanais
                  de combustíveis nos postos (ANP) e as projeções de mercado do Banco Central
                  (Boletim Focus). A faixa de 80% indica o intervalo onde o número oficial costuma
                  ficar em 8 de cada 10 meses.
                </InfoTip>
              </div>
              <div className="flex items-center gap-2">
                {regionalLiveNowcast && (
                  <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[10px] font-bold text-amber-900 ring-1 ring-amber-200">
                    {regionalLiveNowcast.methodology_tier === "national_mintrace"
                      ? "Estimativa nacional"
                      : regionalLiveNowcast.has_ipca15
                        ? "Com prévia local de preços"
                        : "Estimativa + combustíveis locais"}
                  </span>
                )}
                <button
                  type="button"
                  onClick={onNavigateTechnical}
                  className="text-xs font-semibold text-amber-900 hover:underline"
                >
                  Ver metodologia →
                </button>
              </div>
            </div>

            {regionalLiveNowcast || liveNowcast ? (
              (() => {
                const targetForecast = regionalLiveNowcast ?? liveNowcast!;
                return (
                  <p className="mt-2.5 text-sm leading-relaxed text-amber-950/90">
                    Para <strong>{region.region_name}</strong>, nossa prévia estatística aponta
                    alta de{" "}
                    <strong className="tabular-nums">
                      {fmtPct(targetForecast.point_forecast_pct)}
                    </strong>{" "}
                    (faixa provável de 80% entre{" "}
                    <strong className="tabular-nums">
                      {fmtPct(targetForecast.lower_80_pct)}
                    </strong>{" "}
                    e{" "}
                    <strong className="tabular-nums">
                      {fmtPct(targetForecast.upper_80_pct)}
                    </strong>
                    ). No seu orçamento de {fmtBrl(budgetBrl, 0)}, isso representa pressão estimada
                    de{" "}
                    <strong>
                      {fmtBrl(
                        (budgetBrl *
                          (targetForecast.lower_80_pct ?? targetForecast.point_forecast_pct)) /
                          100,
                        0
                      )}{" "}
                      a{" "}
                      {fmtBrl(
                        (budgetBrl *
                          (targetForecast.upper_80_pct ?? targetForecast.point_forecast_pct)) /
                          100,
                        0
                      )}
                    </strong>{" "}
                    no mês
                    {liveNowcast?.focus_median_pct !== null &&
                    liveNowcast?.focus_median_pct !== undefined
                      ? ` (Focus Brasil: ${fmtPct(liveNowcast.focus_median_pct)})`
                      : ""}
                    .
                  </p>
                );
              })()
            ) : (
              <p className="mt-2 text-xs text-amber-900">Prévia não disponível.</p>
            )}
          </div>
        </div>
      </section>

      {/* PLAIN-PORTUGUESE MONTHLY SUMMARY */}
      <div id="sec-boletim" className="scroll-mt-20">
        <MultiAgentBulletin
          variant="citizen"
          bulletin={bulletin}
          accentLabel="Resumo do Mês"
          onNavigateToArchitecture={onNavigateTechnical}
        />
      </div>

      {/* DECLUTTERED 3-TAB EXPLORER */}
      <section
        id="sec-explorar"
        className="scroll-mt-20 rounded-2xl border border-stone-200 bg-white p-5 shadow-xs sm:p-6"
      >
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3 border-b border-stone-100 pb-4">
          <div>
            <h2 className="font-editorial text-xl font-semibold text-stone-900">Explorar mais</h2>
            <p className="mt-0.5 text-xs text-stone-500">
              Simule reajustes, compare cidades ou veja a evolução dos preços ao longo do tempo.
            </p>
          </div>

          <div
            role="tablist"
            aria-label="Ferramentas extras"
            className="inline-flex flex-wrap gap-1 rounded-xl border border-stone-200 bg-[#FAF8F5] p-1 text-xs"
          >
            {(
              [
                ["simulator", 'Simulador "E se...?"', Flame],
                ["comparator", "Comparar cidades", MapPin],
                ["charts", "Evolução no tempo", LineChart],
              ] as const
            ).map(([id, label, Icon]) => {
              const active = exploreTab === id;
              return (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setExploreTab(id)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition focus-visible:ring-2 focus-visible:ring-[#0F5C58] focus-visible:outline-none ${
                    active
                      ? "bg-white text-[#0F5C58] shadow-xs"
                      : "text-stone-600 hover:text-stone-900"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        {exploreTab === "simulator" && (
          <PocketShockSimulator
            embedded
            regionName={region.region_name}
            activeProfileLabel={activeProfileLabel}
            budgetBrl={budgetBrl}
            fuelShock={fuelShock}
            energyShock={energyShock}
            foodShock={foodShock}
            rentShock={rentShock}
            setFuelShock={setFuelShock}
            setEnergyShock={setEnergyShock}
            setFoodShock={setFoodShock}
            setRentShock={setRentShock}
            shockImpact={shockImpact}
          />
        )}

        {exploreTab === "comparator" && (
          <CityComparatorCard
            embedded
            regions={regions}
            region={region}
            profileLabel={activeProfileLabel}
            activeWeights={activeWeights}
            isOfficialDynamic={isOfficialDynamic}
            budgetBrl={budgetBrl}
            horizonMonths={horizonMonths}
            primaryCumPersonalPct={personalStats.cumPersonal}
            primaryBudgetImpactBrl={personalStats.budgetImpactBrl}
            primaryNowcastPct={
              regionalLiveNowcast?.point_forecast_pct ?? liveNowcast?.point_forecast_pct ?? null
            }
            onSelectRegion={onSelectRegion}
          />
        )}

        {exploreTab === "charts" && (
          <div
            className={`grid grid-cols-1 gap-6 transition-opacity duration-200 lg:grid-cols-12 ${
              loading ? "opacity-60" : "opacity-100"
            }`}
          >
            <div className="rounded-xl border border-stone-200/80 bg-[#FAF8F5]/40 p-4 lg:col-span-7">
              <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="font-editorial text-base font-semibold text-stone-900">
                    {evolutionMode === "base1000"
                      ? `Quanto virou R$ 1.000 de compras há ${horizonMonths} meses`
                      : `Variação mês a mês: Sua Cesta vs. IPCA Oficial`}
                  </h3>
                  <p className="text-xs text-stone-500">
                    {evolutionMode === "base1000"
                      ? `Para manter o que custava R$ 1.000, hoje sua cesta exige ${fmtBrl(personalStats.base1000Series[personalStats.base1000Series.length - 1]?.personalVal, 0)}`
                      : `Comparação mensal em ${region.region_name} vs. média nacional`}
                  </p>
                </div>
                <div className="inline-flex rounded-lg bg-stone-200/70 p-0.5 text-xs">
                  <button
                    type="button"
                    onClick={() => setEvolutionMode("base1000")}
                    className={`rounded-md px-2.5 py-1 font-semibold transition ${
                      evolutionMode === "base1000"
                        ? "bg-white text-[#0F5C58] shadow-xs"
                        : "text-stone-600 hover:text-stone-900"
                    }`}
                  >
                    Em R$ 1.000
                  </button>
                  <button
                    type="button"
                    onClick={() => setEvolutionMode("monthly")}
                    className={`rounded-md px-2.5 py-1 font-semibold transition ${
                      evolutionMode === "monthly"
                        ? "bg-white text-[#0F5C58] shadow-xs"
                        : "text-stone-600 hover:text-stone-900"
                    }`}
                  >
                    Mês a mês (%)
                  </button>
                </div>
              </div>
              <EChartBox option={comparisonChartOption} height={300} />
            </div>

            <div className="rounded-xl border border-stone-200/80 bg-[#FAF8F5]/40 p-4 lg:col-span-5">
              <div className="flex items-center gap-1.5">
                <h3 className="font-editorial text-base font-semibold text-stone-900">
                  Baixa Renda vs. Alta Renda em {region.region_name}
                </h3>
                <InfoTip title="Por que a inflação varia por renda?" align="right">
                  Famílias de baixa renda comprometem uma fatia maior do orçamento com comida em
                  casa, energia e aluguel; famílias de alta renda gastam proporcionalmente mais em
                  serviços, educação e viagens. Quando um grupo sobe mais que o outro, cada família
                  sente uma inflação diferente.
                </InfoTip>
              </div>
              <p className="mb-3 text-xs text-stone-500">
                {latestIncomeGap && latestIncomeGap.gap_12m_pp !== null
                  ? `Em 12m até ${formatMonthMedium(latestIncomeGap.ref_month)}, a baixa renda acumulou ${fmtPct(latestIncomeGap.low_income_12m_pct)} contra ${fmtPct(latestIncomeGap.high_income_12m_pct)} na alta renda (${fmtPp(latestIncomeGap.gap_12m_pp)}).`
                  : "Acumulado móvel em 12 meses usando os pesos de consumo do IBGE."}
              </p>
              <EChartBox option={incomeGapOption} height={300} />
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
