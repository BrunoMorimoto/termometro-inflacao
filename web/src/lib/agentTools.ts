import { queryRows, type BulletinItem, type RegionRow } from "./duckdb";
import {
  cleanIbgeName,
  fmtBrl,
  fmtBrlSigned,
  fmtPct,
  fmtPp,
  formatMonthLong,
  formatMonthMedium,
} from "./format";

export interface PersonalSummarySnapshot {
  cumPersonal: number;
  cumRegional: number;
  cumBrazil: number;
  deltaRegionalPp: number;
  deltaBrazilPp: number;
  budgetImpactBrl: number;
  replacementNeededBrl: number;
  latestMonth: string;
  topDrivers: Array<{
    label: string;
    contribPp: number;
    monthlyBrl: number;
    cumPct: number;
    weight: number;
  }>;
  reliefDrivers: Array<{
    label: string;
    contribPp: number;
    monthlyBrl: number;
    cumPct: number;
    weight: number;
  }>;
}

export interface AgentContextSnapshot {
  regions: RegionRow[];
  region: RegionRow;
  profileLabel: string;
  isCustomWeights: boolean;
  activeWeights: Record<string, number>;
  budgetBrl: number;
  horizonMonths: number;
  personalStats: PersonalSummarySnapshot | null;
  latestOfficialWeights: Record<string, number>;
  latestShockItemWeights: Record<string, number>;
  bulletins: BulletinItem[];
}

export interface ExecutedToolCall {
  toolName: string;
  sourceTable: string;
  parameters: Record<string, unknown>;
  summary: string;
  dataPreview: Record<string, unknown>;
}

export interface AgentQueryReply {
  answerMd: string;
  toolCalls: ExecutedToolCall[];
  mode: "duckdb_wasm_tools" | "gemini_byok";
}

interface DecompItemQuery extends Record<string, unknown> {
  ref_month: string;
  item_name: string;
  weight_pct: number;
  monthly_pct: number;
  contribution_pp: number;
  monitorado_flag: boolean;
}

interface NowcastQueryRow extends Record<string, unknown> {
  target_ref_month: string;
  as_of_date: string;
  point_forecast_pct: number;
  lower_80_pct: number | null;
  upper_80_pct: number | null;
  lower_95_pct: number | null;
  upper_95_pct: number | null;
  focus_median_pct: number | null;
}

interface NowcastGroupQueryRow extends Record<string, unknown> {
  group_name: string;
  reconciled_contrib_pp: number;
  implied_monthly_pct: number | null;
}

interface NowcastMetricQueryRow extends Record<string, unknown> {
  model_name: string;
  rmse_pp: number;
  skill_vs_focus_pct: number;
  coverage_80_pct: number | null;
}

interface RegionalNowcastQueryRow extends Record<string, unknown> {
  target_ref_month: string;
  region_code: string;
  region_name: string;
  uf_code: string;
  has_ipca15: boolean;
  methodology_tier: string;
  point_forecast_pct: number;
  lower_80_pct: number | null;
  upper_80_pct: number | null;
  lower_95_pct: number | null;
  upper_95_pct: number | null;
}

interface IncomeGapQueryRow extends Record<string, unknown> {
  ref_month: string;
  low_income_12m_pct: number | null;
  high_income_12m_pct: number | null;
  ipca_12m_pct: number | null;
  gap_12m_pp: number | null;
}

interface DiffusionQueryRow extends Record<string, unknown> {
  ref_month: string;
  total_subitems: number;
  positive_subitems: number;
  diffusion_pct: number;
}

interface RegionalMonthlyRow extends Record<string, unknown> {
  ref_month: string;
  region_code: string;
  item_code: string;
  monthly_pct: number | null;
  weight_pct: number | null;
}

function stripAccents(str: string): string {
  return str.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function compoundPct(rates: number[]): number {
  let f = 1;
  for (const r of rates) f *= 1 + r / 100;
  return (f - 1) * 100;
}

export async function runTopRegionalItemsTool(
  region: RegionRow
): Promise<{ call: ExecutedToolCall; up: DecompItemQuery[]; down: DecompItemQuery[]; refMonth: string }> {
  const latestRows = await queryRows<{ ref_month: string }>(
    `SELECT MAX(ref_month) AS ref_month FROM mart_shock_decomposition WHERE region_code = ?`,
    [region.region_code]
  );
  const refMonth = latestRows[0]?.ref_month ?? "";

  const up = await queryRows<DecompItemQuery>(
    `SELECT ref_month, item_name, weight_pct, monthly_pct, contribution_pp, monitorado_flag
     FROM mart_shock_decomposition
     WHERE region_code = ? AND ref_month = ? AND hierarchy_level = 3
     ORDER BY contribution_pp DESC
     LIMIT 5`,
    [region.region_code, refMonth]
  );

  const down = await queryRows<DecompItemQuery>(
    `SELECT ref_month, item_name, weight_pct, monthly_pct, contribution_pp, monitorado_flag
     FROM mart_shock_decomposition
     WHERE region_code = ? AND ref_month = ? AND hierarchy_level = 3 AND contribution_pp < 0
     ORDER BY contribution_pp ASC
     LIMIT 3`,
    [region.region_code, refMonth]
  );

  return {
    refMonth,
    up,
    down,
    call: {
      toolName: "get_shock_decomposition_tool",
      sourceTable: "mart_shock_decomposition (DuckDB-WASM)",
      parameters: { region_code: region.region_code, ref_month: refMonth, hierarchy_level: 3 },
      summary: `Consultou os 5 itens de maior alta e ${down.length} alívios em ${region.region_name} (${formatMonthMedium(refMonth)}).`,
      dataPreview: {
        ref_month: refMonth,
        top_up: up.slice(0, 3).map((i) => ({
          item: cleanIbgeName(i.item_name),
          monthly_pct: Number(i.monthly_pct.toFixed(2)),
          contrib_pp: Number(i.contribution_pp.toFixed(3)),
        })),
      },
    },
  };
}

export async function runNowcastTool(region?: RegionRow): Promise<{
  call: ExecutedToolCall;
  run: NowcastQueryRow | null;
  regionalRun: RegionalNowcastQueryRow | null;
  groups: NowcastGroupQueryRow[];
  metric: NowcastMetricQueryRow | null;
}> {
  const shouldFetchRegional = Boolean(region && !region.is_headline_brazil);
  const [runs, groups, metrics, regionalRows] = await Promise.all([
    queryRows<NowcastQueryRow>(
      `SELECT target_ref_month, as_of_date, point_forecast_pct,
              lower_80_pct, upper_80_pct, lower_95_pct, upper_95_pct, focus_median_pct
       FROM mart_nowcast_runs
       WHERE model_name = 'hierarchical_mintrace'
       ORDER BY target_ref_month DESC
       LIMIT 1`
    ),
    queryRows<NowcastGroupQueryRow>(
      `WITH latest AS (SELECT MAX(target_ref_month) AS m FROM mart_nowcast_group_forecasts)
       SELECT group_name, reconciled_contrib_pp, implied_monthly_pct
       FROM mart_nowcast_group_forecasts
       WHERE target_ref_month = (SELECT m FROM latest)
       ORDER BY reconciled_contrib_pp DESC
       LIMIT 4`
    ),
    queryRows<NowcastMetricQueryRow>(
      `SELECT model_name, rmse_pp, skill_vs_focus_pct, coverage_80_pct
       FROM mart_nowcast_metrics
       WHERE model_name = 'hierarchical_mintrace'
       LIMIT 1`
    ),
    shouldFetchRegional
      ? queryRows<RegionalNowcastQueryRow>(
          `SELECT target_ref_month, region_code, region_name, uf_code, has_ipca15,
                  methodology_tier, point_forecast_pct, lower_80_pct, upper_80_pct,
                  lower_95_pct, upper_95_pct
           FROM mart_nowcast_regional
           WHERE region_code = ? AND is_live = true
           ORDER BY target_ref_month DESC
           LIMIT 1`,
          [region!.region_code]
        )
      : Promise.resolve([]),
  ]);

  const run = runs[0] ?? null;
  const metric = metrics[0] ?? null;
  const regionalRun = regionalRows[0] ?? null;

  return {
    run,
    regionalRun,
    groups,
    metric,
    call: {
      toolName: "get_nowcast_summary_tool",
      sourceTable: regionalRun
        ? "mart_nowcast_regional + mart_nowcast_runs"
        : "mart_nowcast_runs + mart_nowcast_group_forecasts",
      parameters: regionalRun
        ? { region_code: region!.region_code, model_name: "hierarchical_mintrace" }
        : { model_name: "hierarchical_mintrace" },
      summary: regionalRun
        ? `Consultou a prévia regional de ${regionalRun.region_name} (${formatMonthMedium(regionalRun.target_ref_month)}) e a referência Brasil/Focus.`
        : `Consultou a prévia ${formatMonthMedium(run?.target_ref_month)} com bandas conformes e contribuições por grupo.`,
      dataPreview: {
        region: regionalRun ? regionalRun.region_name : "Brasil",
        target_month: regionalRun?.target_ref_month ?? run?.target_ref_month,
        point_pct: regionalRun
          ? Number(regionalRun.point_forecast_pct.toFixed(2))
          : run
            ? Number(run.point_forecast_pct.toFixed(2))
            : null,
        focus_pct: run?.focus_median_pct ? Number(run.focus_median_pct.toFixed(2)) : null,
        skill_vs_focus_pct: metric ? Number(metric.skill_vs_focus_pct.toFixed(2)) : null,
      },
    },
  };
}

export async function runIncomeInequalityTool(region: RegionRow): Promise<{
  call: ExecutedToolCall;
  gap: IncomeGapQueryRow | null;
  diffusion: DiffusionQueryRow | null;
}> {
  const [gaps, diffs] = await Promise.all([
    queryRows<IncomeGapQueryRow>(
      `SELECT ref_month, low_income_12m_pct, high_income_12m_pct, ipca_12m_pct, gap_12m_pp
       FROM mart_income_gap
       WHERE region_code = ? AND low_income_12m_pct IS NOT NULL
       ORDER BY ref_month DESC
       LIMIT 1`,
      [region.region_code]
    ),
    queryRows<DiffusionQueryRow>(
      `SELECT ref_month, total_subitems, positive_subitems, diffusion_pct
       FROM mart_diffusion_index
       WHERE region_code = ?
       ORDER BY ref_month DESC
       LIMIT 1`,
      [region.region_code]
    ),
  ]);

  const gap = gaps[0] ?? null;
  const diffusion = diffs[0] ?? null;

  return {
    gap,
    diffusion,
    call: {
      toolName: "get_income_gap_and_diffusion_tool",
      sourceTable: "mart_income_gap + mart_diffusion_index",
      parameters: { region_code: region.region_code },
      summary: `Consultou diferencial de inflação em 12m por estrato de renda e difusão de subitens em ${region.region_name}.`,
      dataPreview: {
        low_income_12m_pct: gap?.low_income_12m_pct ? Number(gap.low_income_12m_pct.toFixed(2)) : null,
        high_income_12m_pct: gap?.high_income_12m_pct ? Number(gap.high_income_12m_pct.toFixed(2)) : null,
        diffusion_pct: diffusion ? Number(diffusion.diffusion_pct.toFixed(1)) : null,
      },
    },
  };
}

function findMatchedRegions(question: string, regions: RegionRow[]): RegionRow[] {
  const qNorm = stripAccents(question);
  const found: Array<{ pos: number; region: RegionRow }> = [];

  for (const r of regions) {
    const cityOnly = stripAccents(r.region_name.split(" - ")[0].trim());
    const fullName = stripAccents(r.region_name);
    const aliases = [cityOnly, fullName];
    if (cityOnly === "rio de janeiro") aliases.push("rio");
    if (cityOnly === "sao paulo") aliases.push("sp");
    if (cityOnly === "belo horizonte") aliases.push("bh");
    if (cityOnly === "porto alegre") aliases.push("poa");

    let earliest = -1;
    for (const alias of aliases) {
      if (alias.length < 2) continue;
      const re = new RegExp(`\\b${alias.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i");
      const m = re.exec(qNorm);
      if (m && (earliest === -1 || m.index < earliest)) {
        earliest = m.index;
      }
    }
    if (earliest !== -1) {
      found.push({ pos: earliest, region: r });
    }
  }

  found.sort((a, b) => a.pos - b.pos);
  const dedup: RegionRow[] = [];
  for (const entry of found) {
    if (!dedup.some((d) => d.region_code === entry.region.region_code)) {
      dedup.push(entry.region);
    }
  }
  return dedup;
}

export async function runRegionComparisonTool(
  regionA: RegionRow,
  regionB: RegionRow,
  horizonMonths: number
): Promise<{
  call: ExecutedToolCall;
  statsA: { cumHeadline: number; gap12m: number | null; topGroup: string; topGroupPct: number };
  statsB: { cumHeadline: number; gap12m: number | null; topGroup: string; topGroupPct: number };
}> {
  const [rows, gapRows] = await Promise.all([
    queryRows<RegionalMonthlyRow>(
      `SELECT ref_month, region_code, item_code, monthly_pct, weight_pct
       FROM fact_ipca_groups
       WHERE region_code IN (?, ?) AND monthly_pct IS NOT NULL
       ORDER BY ref_month ASC`,
      [regionA.region_code, regionB.region_code]
    ),
    queryRows<IncomeGapQueryRow & { region_code: string }>(
      `SELECT region_code, ref_month, low_income_12m_pct, high_income_12m_pct, ipca_12m_pct, gap_12m_pp
       FROM mart_income_gap
       WHERE region_code IN (?, ?) AND gap_12m_pp IS NOT NULL
       ORDER BY ref_month DESC`,
      [regionA.region_code, regionB.region_code]
    ),
  ]);

  const groupLabels: Record<string, string> = {
    "7170": "Alimentação e bebidas",
    "7445": "Habitação",
    "7486": "Artigos de residência",
    "7558": "Vestuário",
    "7625": "Transportes",
    "7660": "Saúde e cuidados pessoais",
    "7712": "Despesas pessoais",
    "7766": "Educação",
    "7786": "Comunicação",
  };

  const summarize = (code: string) => {
    const regRows = rows.filter((r) => r.region_code === code);
    const months = Array.from(new Set(regRows.map((r) => r.ref_month))).sort().slice(-horizonMonths);
    const mSet = new Set(months);
    const headlineRates = regRows
      .filter((r) => r.item_code === "7169" && mSet.has(r.ref_month) && r.monthly_pct !== null)
      .map((r) => r.monthly_pct!);
    const cumHeadline = compoundPct(headlineRates);

    let topGroup = "Alimentação e bebidas";
    let topGroupPct = 0;
    for (const [gCode, gLabel] of Object.entries(groupLabels)) {
      const gRates = regRows
        .filter((r) => r.item_code === gCode && mSet.has(r.ref_month) && r.monthly_pct !== null)
        .map((r) => r.monthly_pct!);
      const gCum = compoundPct(gRates);
      if (gCum > topGroupPct) {
        topGroupPct = gCum;
        topGroup = gLabel;
      }
    }
    const latestGap = gapRows.find((g) => g.region_code === code);
    return {
      cumHeadline,
      gap12m: latestGap?.gap_12m_pp ?? null,
      topGroup,
      topGroupPct,
    };
  };

  const statsA = summarize(regionA.region_code);
  const statsB = summarize(regionB.region_code);

  return {
    statsA,
    statsB,
    call: {
      toolName: "compare_regions_tool",
      sourceTable: "fact_ipca_groups + mart_income_gap (DuckDB-WASM)",
      parameters: {
        region_a: regionA.region_name,
        region_b: regionB.region_name,
        horizon_months: horizonMonths,
      },
      summary: `Comparou acumulado em ${horizonMonths}m e desigualdade de renda entre ${regionA.region_name} e ${regionB.region_name}.`,
      dataPreview: {
        [regionA.region_name]: {
          cum_pct: Number(statsA.cumHeadline.toFixed(2)),
          top_group: statsA.topGroup,
        },
        [regionB.region_name]: {
          cum_pct: Number(statsB.cumHeadline.toFixed(2)),
          top_group: statsB.topGroup,
        },
      },
    },
  };
}

export async function runSeasonalityTool(
  question: string,
  region: RegionRow
): Promise<{
  call: ExecutedToolCall;
  groupName: string;
  targetMonthNum: string;
  monthLabel: string;
  yearsCount: number;
  targetAvg: number;
  otherAvg: number;
  latestYearPct: number | null;
}> {
  const qNorm = stripAccents(question);
  let itemCode = "7766";
  let groupName = "Educação";
  let targetMonthNum = "02";
  let monthLabel = "fevereiro";

  if (/aliment|comida|mercado/.test(qNorm)) {
    itemCode = "7170";
    groupName = "Alimentação e bebidas";
  } else if (/transport|gasolina|combust/.test(qNorm)) {
    itemCode = "7625";
    groupName = "Transportes";
  } else if (/habit|energia|luz|aluguel/.test(qNorm)) {
    itemCode = "7445";
    groupName = "Habitação";
  } else if (/saude|plano|remedio/.test(qNorm)) {
    itemCode = "7660";
    groupName = "Saúde e cuidados pessoais";
  } else if (/ipca|geral|cheio/.test(qNorm) && !/educa/.test(qNorm)) {
    itemCode = "7169";
    groupName = "IPCA Geral";
  }

  const monthMap: Array<[RegExp, string, string]> = [
    [/\bjaneiro\b/, "01", "janeiro"],
    [/\bfevereiro\b/, "02", "fevereiro"],
    [/\bmarco\b/, "03", "março"],
    [/\babril\b/, "04", "abril"],
    [/\bmaio\b/, "05", "maio"],
    [/\bjunho\b/, "06", "junho"],
    [/\bjulho\b/, "07", "julho"],
    [/\bagosto\b/, "08", "agosto"],
    [/\bsetembro\b/, "09", "setembro"],
    [/\boutubro\b/, "10", "outubro"],
    [/\bnovembro\b/, "11", "novembro"],
    [/\bdezembro\b/, "12", "dezembro"],
  ];
  for (const [rx, code, label] of monthMap) {
    if (rx.test(qNorm)) {
      targetMonthNum = code;
      monthLabel = label;
      break;
    }
  }

  const rows = await queryRows<{ ref_month: string; monthly_pct: number }>(
    `SELECT ref_month, monthly_pct
     FROM fact_ipca_groups
     WHERE region_code = ? AND item_code = ? AND monthly_pct IS NOT NULL
     ORDER BY ref_month ASC`,
    [region.region_code, itemCode]
  );

  const targetVals = rows.filter((r) => r.ref_month.endsWith(`-${targetMonthNum}`));
  const otherVals = rows.filter((r) => !r.ref_month.endsWith(`-${targetMonthNum}`));
  const targetAvg =
    targetVals.length > 0
      ? targetVals.reduce((acc, r) => acc + r.monthly_pct, 0) / targetVals.length
      : 0;
  const otherAvg =
    otherVals.length > 0
      ? otherVals.reduce((acc, r) => acc + r.monthly_pct, 0) / otherVals.length
      : 0;
  const latestYearPct =
    targetVals.length > 0 ? targetVals[targetVals.length - 1].monthly_pct : null;

  return {
    groupName,
    targetMonthNum,
    monthLabel,
    yearsCount: targetVals.length,
    targetAvg,
    otherAvg,
    latestYearPct,
    call: {
      toolName: "analyze_seasonality_tool",
      sourceTable: "fact_ipca_groups (série histórica 2020–2026)",
      parameters: {
        region_code: region.region_code,
        item_code: itemCode,
        calendar_month: targetMonthNum,
      },
      summary: `Calculou média sazonal de ${groupName} em ${monthLabel} sobre ${targetVals.length} anos observados em ${region.region_name}.`,
      dataPreview: {
        group: groupName,
        month: monthLabel,
        target_month_avg_pct: Number(targetAvg.toFixed(2)),
        other_months_avg_pct: Number(otherAvg.toFixed(2)),
      },
    },
  };
}

function buildPersonalToolCall(ctx: AgentContextSnapshot): ExecutedToolCall {
  const ps = ctx.personalStats;
  return {
    toolName: "calculate_personal_inflation_tool",
    sourceTable: "fact_ipca_groups (DuckDB-WASM)",
    parameters: {
      region_code: ctx.region.region_code,
      profile: ctx.isCustomWeights ? "custom" : ctx.profileLabel,
      horizon_months: ctx.horizonMonths,
      monthly_budget_brl: ctx.budgetBrl,
    },
    summary: `Calculou cesta personalizada (${ctx.profileLabel}) em ${ctx.region.region_name} para ${ctx.horizonMonths} meses.`,
    dataPreview: ps
      ? {
          personal_pct: Number(ps.cumPersonal.toFixed(2)),
          regional_ipca_pct: Number(ps.cumRegional.toFixed(2)),
          monthly_loss_brl: Number(ps.budgetImpactBrl.toFixed(2)),
          top_driver: ps.topDrivers[0]?.label,
        }
      : {},
  };
}

function computeShockForQuery(
  ctx: AgentContextSnapshot,
  shocks: { fuel: number; energy: number; food: number; rent: number }
) {
  const scale = (groupCode: string) => {
    const off = ctx.latestOfficialWeights[groupCode] ?? 0;
    if (off <= 0) return 1;
    return (ctx.activeWeights[groupCode] ?? off) / off;
  };
  const fuelW =
    (ctx.latestShockItemWeights["7656"] ?? 0) * scale("7625") +
    (ctx.latestShockItemWeights["7480"] ?? 0) * scale("7445");
  const energyW = (ctx.latestShockItemWeights["7484"] ?? 0) * scale("7445");
  const foodW = (ctx.latestShockItemWeights["7171"] ?? 0) * scale("7170");
  const rentW = (ctx.latestShockItemWeights["7447"] ?? 0) * scale("7445");

  const channels = [
    { label: "Combustíveis e gás", shock: shocks.fuel, weight: fuelW },
    { label: "Energia elétrica", shock: shocks.energy, weight: energyW },
    { label: "Alimentação em casa", shock: shocks.food, weight: foodW },
    { label: "Aluguel e taxas", shock: shocks.rent, weight: rentW },
  ]
    .filter((c) => c.shock !== 0)
    .map((c) => {
      const pp = (c.weight * c.shock) / 100;
      const monthlyBrl = (ctx.budgetBrl * pp) / 100;
      return { ...c, pp, monthlyBrl, annualBrl: monthlyBrl * 12 };
    });

  const totalPp = channels.reduce((acc, c) => acc + c.pp, 0);
  const totalMonthlyBrl = channels.reduce((acc, c) => acc + c.monthlyBrl, 0);
  return { channels, totalPp, totalMonthlyBrl, totalAnnualBrl: totalMonthlyBrl * 12 };
}

function extractShockFromText(text: string): { fuel: number; energy: number; food: number; rent: number } | null {
  const lower = text.toLowerCase();
  const numMatch = lower.match(/(\d+(?:[.,]\d+)?)\s*%/);
  const pct = numMatch ? Number(numMatch[1].replace(",", ".")) : 15;

  let matched = false;
  const shocks = { fuel: 0, energy: 0, food: 0, rent: 0 };
  if (/gasolina|combust|etanol|diesel|gás/.test(lower)) {
    shocks.fuel = pct;
    matched = true;
  }
  if (/luz|energia|tarifa|bandeira|elétric|eletric/.test(lower)) {
    shocks.energy = pct;
    matched = true;
  }
  if (/comida|aliment|mercado|supermercado|arroz|carne|café/.test(lower)) {
    shocks.food = pct;
    matched = true;
  }
  if (/aluguel|moradia|condomínio|habita/.test(lower)) {
    shocks.rent = pct;
    matched = true;
  }
  return matched ? shocks : null;
}

export async function routeAndAnswerQuestion(
  question: string,
  ctx: AgentContextSnapshot,
  audience: "citizen" | "technical" = "citizen"
): Promise<AgentQueryReply> {
  const q = stripAccents(question);
  const ps = ctx.personalStats;
  const isCitizen = audience === "citizen";

  // 1. Multi-region comparison
  const matchedRegions = findMatchedRegions(question, ctx.regions);
  if (
    matchedRegions.length >= 2 ||
    (matchedRegions.length === 1 &&
      matchedRegions[0].region_code !== ctx.region.region_code &&
      /compar|diferenc|contra|vs\b/.test(q))
  ) {
    const regA = matchedRegions[0];
    const regB =
      matchedRegions.length >= 2 ? matchedRegions[1] : ctx.region;
    const cmp = await runRegionComparisonTool(regA, regB, ctx.horizonMonths);
    const diffPp = cmp.statsA.cumHeadline - cmp.statsB.cumHeadline;
    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [cmp.call],
      answerMd:
        `Comparando a inflação oficial (IPCA) nos últimos **${ctx.horizonMonths} meses**:\n\n` +
        `- **${regA.region_name}:** **${fmtPct(cmp.statsA.cumHeadline)}** (grupo que mais subiu: **${cmp.statsA.topGroup}**, ${fmtPct(cmp.statsA.topGroupPct, 2, true)}` +
        (cmp.statsA.gap12m !== null
          ? `; gap baixa vs. alta renda em 12m de **${fmtPp(cmp.statsA.gap12m)}**`
          : "") +
        `).\n` +
        `- **${regB.region_name}:** **${fmtPct(cmp.statsB.cumHeadline)}** (grupo que mais subiu: **${cmp.statsB.topGroup}**, ${fmtPct(cmp.statsB.topGroupPct, 2, true)}` +
        (cmp.statsB.gap12m !== null
          ? `; gap baixa vs. alta renda em 12m de **${fmtPp(cmp.statsB.gap12m)}**`
          : "") +
        `).\n\n` +
        `**Resumo comparativo:** ${regA.region_name} acumulou **${fmtPp(diffPp)}** em relação a ${regB.region_name} no período selecionado.`,
    };
  }

  // 2. Seasonality query (e.g., "Por que educação sobe em fevereiro?")
  if (/sazonal|todo ano|fevereiro|janeiro|dezembro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|educac/.test(q) && !/proximo|previs|nowcast|esperar/.test(q)) {
    const sea = await runSeasonalityTool(question, ctx.region);
    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [sea.call],
      answerMd:
        `Analisando a sazonalidade de **${sea.groupName}** em **${ctx.region.region_name}** (${sea.yearsCount} anos na série desde 2020):\n\n` +
        `- **Média histórica em ${sea.monthLabel}:** **${fmtPct(sea.targetAvg, 2, true)}**\n` +
        `- **Média dos demais meses do ano:** **${fmtPct(sea.otherAvg, 2, true)}**\n` +
        (sea.latestYearPct !== null
          ? `- **Último mês de ${sea.monthLabel} registrado:** **${fmtPct(sea.latestYearPct, 2, true)}**\n`
          : "") +
        (sea.groupName === "Educação" && sea.targetMonthNum === "02"
          ? `\nEm **fevereiro**, o IBGE captura o reajuste anual das mensalidades escolares e cursos regulares, concentrando a alta de quase todo o ano letivo em um único mês.`
          : ""),
    };
  }

  // 3. Shock simulation question
  const parsedShock = extractShockFromText(question);
  if (parsedShock && /se\b|subir|aument|choque|simul|impacto|acontec/.test(q)) {
    const sim = computeShockForQuery(ctx, parsedShock);
    const call: ExecutedToolCall = {
      toolName: "simulate_pocket_shock_tool",
      sourceTable: "fact_ipca_groups (pesos locais + perfil)",
      parameters: {
        region_code: ctx.region.region_code,
        monthly_budget_brl: ctx.budgetBrl,
        ...parsedShock,
      },
      summary: isCitizen
        ? `Simulou o impacto direto sobre os pesos de ${ctx.region.region_name} no perfil ${ctx.profileLabel}.`
        : `Simulou choque direto (1ª ordem) sobre os pesos de ${ctx.region.region_name} ajustados ao perfil ${ctx.profileLabel}.`,
      dataPreview: {
        total_monthly_brl: Number(sim.totalMonthlyBrl.toFixed(2)),
        total_annual_brl: Number(sim.totalAnnualBrl.toFixed(2)),
        total_pp: Number(sim.totalPp.toFixed(3)),
      },
    };
    const lines = sim.channels
      .map(
        (c) =>
          `- **${c.label}** (${fmtPct(c.shock, 0, true)} sobre peso local de ${c.weight.toFixed(1).replace(".", ",")}%): **${fmtBrlSigned(c.monthlyBrl, 2)}/mês** (${fmtBrlSigned(c.annualBrl, 0)}/ano)`
      )
      .join("\n");
    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [call],
      answerMd:
        (isCitizen
          ? `Simulando o impacto direto no seu orçamento de **${fmtBrl(ctx.budgetBrl, 0)}/mês** em **${ctx.region.region_name}** (${ctx.profileLabel}):\n\n`
          : `Simulando o impacto direto (1ª ordem) para o seu orçamento de **${fmtBrl(ctx.budgetBrl, 0)}/mês** em **${ctx.region.region_name}** (${ctx.profileLabel}):\n\n`) +
        `${lines}\n\n` +
        `**Impacto total estimado:** **${fmtBrlSigned(sim.totalMonthlyBrl, 2)} por mês** (cerca de **${fmtBrlSigned(sim.totalAnnualBrl, 0)} em 12 meses**, ou **${fmtPp(sim.totalPp)}** na sua inflação mensal).`,
    };
  }

  // 4. Top rising items in selected city
  if (/subi|caro|vilao|produt|item|itens|alivio|caiu|barat/.test(q)) {
    const itemsRes = await runTopRegionalItemsTool(ctx.region);
    const personalCall = buildPersonalToolCall(ctx);
    const upLines = itemsRes.up
      .map(
        (i, idx) =>
          `${idx + 1}. **${cleanIbgeName(i.item_name)}**: variou **${fmtPct(i.monthly_pct, 2, true)}** no mês (peso ${i.weight_pct.toFixed(1).replace(".", ",")}% na cidade)`
      )
      .join("\n");
    const downLines =
      itemsRes.down.length > 0
        ? itemsRes.down
            .map(
              (i) =>
                `- **${cleanIbgeName(i.item_name)}**: recuou **${fmtPct(i.monthly_pct, 2, true)}** no mês`
            )
            .join("\n")
        : "- Não houve recuos relevantes entre os principais itens neste mês.";

    const myTop = ps?.topDrivers[0];
    const pocketNote = myTop
      ? `\n\nOlhando especificamente para a **sua cesta (${ctx.profileLabel})** nos últimos ${ctx.horizonMonths} meses, o grupo que mais pesou no seu orçamento foi **${myTop.label}** (${fmtBrlSigned(myTop.monthlyBrl, 0)}/mês).`
      : "";

    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [itemsRes.call, personalCall],
      answerMd:
        `Em **${ctx.region.region_name}** (${formatMonthLong(itemsRes.refMonth)}), os itens que mais pressionaram a conta dos moradores foram:\n\n` +
        `${upLines}\n\n` +
        `**O que ajudou a aliviar:**\n${downLines}${pocketNote}`,
    };
  }

  // 5. Next month forecast / nowcast
  if (/proximo|previs|nowcast|esperar|futuro|focus|tendencia/.test(q)) {
    const nc = await runNowcastTool(ctx.region);
    const activeForecast = nc.regionalRun ?? nc.run;
    if (!activeForecast) {
      return {
        mode: "duckdb_wasm_tools",
        toolCalls: [nc.call],
        answerMd: isCitizen
          ? "Ainda não há uma estimativa disponível para o próximo mês."
          : "Ainda não há projeção de nowcast disponível nesta base.",
      };
    }

    const regionLabel = nc.regionalRun ? nc.regionalRun.region_name : "Brasil";
    const isRegional = Boolean(nc.regionalRun);
    const pointPct = activeForecast.point_forecast_pct;
    const low80 = activeForecast.lower_80_pct;
    const high80 = activeForecast.upper_80_pct;
    const focusPct = nc.run?.focus_median_pct ?? null;

    const lowBrl = low80 !== null ? (ctx.budgetBrl * low80) / 100 : null;
    const highBrl = high80 !== null ? (ctx.budgetBrl * high80) / 100 : null;
    const groupList = nc.groups
      .slice(0, 3)
      .map(
        (g) =>
          `- **${cleanIbgeName(g.group_name)}**: pressão estimada de **${fmtPp(g.reconciled_contrib_pp)}**`
      )
      .join("\n");

    if (isCitizen) {
      const sourceNote = nc.regionalRun
        ? nc.regionalRun.has_ipca15
          ? `com base na prévia local de preços e combustíveis em ${nc.regionalRun.uf_code}`
          : `com base na tendência nacional e nos preços de combustíveis em ${nc.regionalRun.uf_code}`
        : "para a média do Brasil";

      return {
        mode: "duckdb_wasm_tools",
        toolCalls: [nc.call],
        answerMd:
          `Para **${formatMonthLong(activeForecast.target_ref_month)}**, nossa estimativa para **${regionLabel}** (${sourceNote}) aponta alta de **${fmtPct(pointPct)}**` +
          (focusPct !== null
            ? ` — comparada a **${fmtPct(focusPct)}** na expectativa média do mercado para o Brasil (Boletim Focus).`
            : ".") +
          `\n\n- **Faixa mais provável (8 em cada 10 meses):** entre **${fmtPct(low80)}** e **${fmtPct(high80)}**` +
          (lowBrl !== null && highBrl !== null
            ? ` (cerca de **${fmtBrl(lowBrl, 0)} a ${fmtBrl(highBrl, 0)}** a mais no seu orçamento de ${fmtBrl(ctx.budgetBrl, 0)}).`
            : ".") +
          (nc.groups.length > 0
            ? `\n\n**O que deve mais pressionar os preços no país:**\n${groupList}`
            : ""),
      };
    }

    const modelDesc = isRegional
      ? nc.regionalRun!.has_ipca15
        ? `spread regional ancorado no MinTrace Brasil + IPCA-15 *ragged-edge* e ANP ${nc.regionalRun!.uf_code}`
        : `spread regional ancorado no MinTrace Brasil + combustíveis ANP ${nc.regionalRun!.uf_code}`
      : "modelo hierárquico U-MIDAS + MinTrace com IPCA-15 *ragged-edge*";

    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [nc.call],
      answerMd:
        `Para **${formatMonthLong(activeForecast.target_ref_month)}** (${regionLabel}, ${modelDesc}), nossa prévia aponta alta de **${fmtPct(pointPct)}**` +
        (focusPct !== null
          ? ` — frente a **${fmtPct(focusPct)}** da mediana do mercado (Boletim Focus Brasil).`
          : ".") +
        `\n\n- **Faixa provável de 80% (Conformal):** entre **${fmtPct(low80)}** e **${fmtPct(high80)}**` +
        (lowBrl !== null && highBrl !== null
          ? ` (equivalente a **${fmtBrl(lowBrl, 0)} a ${fmtBrl(highBrl, 0)}** de pressão adicional no seu orçamento de ${fmtBrl(ctx.budgetBrl, 0)}).`
          : ".") +
        (nc.metric
          ? `\n- **Desempenho histórico nacional:** erro médio RMSE de **${nc.metric.rmse_pp.toFixed(3).replace(".", ",")} p.p.** (**${fmtPct(nc.metric.skill_vs_focus_pct, 2, true)}** sobre o Focus em backtest out-of-time).`
          : "") +
        `\n\n**Principais vetores esperados (Brasil):**\n${groupList}`,
    };
  }

  // 6. Income inequality & diffusion
  if (/baixa renda|alta renda|desigual|difusao|prateleira|rico|pobre|espalh/.test(q)) {
    const ineq = await runIncomeInequalityTool(ctx.region);
    const gap = ineq.gap;
    const diff = ineq.diffusion;
    const approxTen = diff ? Math.max(1, Math.min(10, Math.round(diff.diffusion_pct / 10))) : null;

    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [ineq.call],
      answerMd:
        `Em **${ctx.region.region_name}**` +
        (gap
          ? ` (acumulado em 12 meses até ${formatMonthMedium(gap.ref_month)}):\n\n` +
            `- **${isCitizen ? "Famílias de baixa renda" : "Famílias de baixa renda (INPC/POF)"}:** **${fmtPct(gap.low_income_12m_pct)}**\n` +
            `- **${isCitizen ? "Famílias de alta renda" : "Famílias de alta renda (>5 SM derivado)"}:** **${fmtPct(gap.high_income_12m_pct)}**\n` +
            `- **IPCA oficial da área:** **${fmtPct(gap.ipca_12m_pct)}**\n` +
            `- **Diferença entre extremos:** **${fmtPp(gap.gap_12m_pp)}** (a cesta de menor renda pesa mais comida em casa, aluguel e energia).`
          : ":") +
        (diff && approxTen !== null
          ? `\n\n**Espalhamento nas prateleiras:** **${fmtPct(diff.diffusion_pct, 1)}** dos ${diff.total_subitems} ${isCitizen ? "itens pesquisados" : "subitens pesquisados"} subiram no mês (${diff.positive_subitems} itens — cerca de **${approxTen} em cada 10** produtos).`
          : ""),
    };
  }

  // 7. Personal inflation / salary / general pocket summary
  if (/minha|cesta|bolso|salari|reajust|poder de compra|inflac|ipca|por que|diferent/.test(q)) {
    if (!ps) {
      return {
        mode: "duckdb_wasm_tools",
        toolCalls: [],
        answerMd: isCitizen
          ? "Aguardando o cálculo da sua cesta personalizada..."
          : "Aguardando cálculo da sua cesta personalizada em DuckDB-WASM...",
      };
    }

    const personalCall = buildPersonalToolCall(ctx);
    const itemsRes = await runTopRegionalItemsTool(ctx.region);
    const diffSign = ps.deltaRegionalPp >= 0 ? "acima" : "abaixo";
    const top1 = ps.topDrivers[0];
    const top2 = ps.topDrivers[1];

    return {
      mode: "duckdb_wasm_tools",
      toolCalls: [personalCall, itemsRes.call],
      answerMd:
        `Para o perfil **${ctx.profileLabel}** em **${ctx.region.region_name}** nos últimos **${ctx.horizonMonths} meses**:\n\n` +
        `- **Sua inflação acumulada:** **${fmtPct(ps.cumPersonal)}** — **${Math.abs(ps.deltaRegionalPp).toFixed(2).replace(".", ",")} p.p. ${diffSign}** do IPCA oficial da sua área (**${fmtPct(ps.cumRegional)}**; Brasil: **${fmtPct(ps.cumBrazil)}**).\n` +
        `- **Poder de compra:** Para manter o mesmo padrão de compras de **${fmtBrl(ctx.budgetBrl, 0)}**, hoje você precisa de **${fmtBrl(ps.replacementNeededBrl, 0)}** (**${fmtBrlSigned(ps.budgetImpactBrl, 0)}/mês**).\n` +
        `- **Reposição salarial mínima:** seu ganho precisaria ter subido **${fmtPct(ps.cumPersonal, 2, true)}** no período apenas para empatar com os preços.\n\n` +
        (top1
          ? `**O que explicou esse resultado na sua cesta:** principalmente **${top1.label}** (**${fmtBrlSigned(top1.monthlyBrl, 0)}/mês**)` +
            (top2 ? ` e **${top2.label}** (**${fmtBrlSigned(top2.monthlyBrl, 0)}/mês**).` : ".")
          : ""),
    };
  }

  // 8. Honest fallback when question is outside the free deterministic tool router
  return {
    mode: "duckdb_wasm_tools",
    toolCalls: [],
    answerMd: isCitizen
      ? `No **modo gratuito**, consigo responder diretamente sobre:\n\n` +
        `- **Sua cesta e salário:** *"Por que minha inflação deu diferente do IPCA?"*\n` +
        `- **Produtos na cidade:** *"Quais produtos mais subiram em ${ctx.region.region_name}?"*\n` +
        `- **Comparação entre cidades:** *"Compare São Paulo com Rio de Janeiro"*\n` +
        `- **Sazonalidade:** *"Por que educação sobe tanto em fevereiro?"*\n` +
        `- **Prévia e renda:** *"Qual a previsão para o próximo mês?"* ou *"Compare baixa renda vs. alta renda"*\n` +
        `- **Simulação:** *"E se a gasolina subir 15% e a luz subir 12%?"*\n\n` +
        `Para perguntas livres fora desses temas, clique na **engrenagem acima** e conecte sua própria chave do Gemini.`
      : `No **modo gratuito local**, eu respondo perguntas estruturadas executando consultas SQL determinísticas no DuckDB-WASM para:\n\n` +
        `- **Sua cesta e salário:** *"Por que minha inflação deu diferente do IPCA?"*\n` +
        `- **Produtos na cidade:** *"Quais produtos mais subiram em ${ctx.region.region_name}?"*\n` +
        `- **Comparação entre cidades:** *"Compare São Paulo com Rio de Janeiro"*\n` +
        `- **Sazonalidade:** *"Por que educação sobe tanto em fevereiro?"*\n` +
        `- **Prévia e desigualdade:** *"Qual a previsão para o próximo mês?"* ou *"Compare baixa renda vs. alta renda"*\n` +
        `- **Simulação:** *"E se a gasolina subir 15% e a luz subir 12%?"*\n\n` +
        `Para perguntas totalmente abertas fora desses domínios, clique na **engrenagem acima** e ative o modo **LLM BYOK** com sua chave Gemini.`,
  };
}

export async function askGeminiByok(
  question: string,
  apiKey: string,
  ctx: AgentContextSnapshot,
  audience: "citizen" | "technical" = "citizen"
): Promise<AgentQueryReply> {
  const [itemsRes, ncRes, ineqRes] = await Promise.all([
    runTopRegionalItemsTool(ctx.region),
    runNowcastTool(ctx.region),
    runIncomeInequalityTool(ctx.region),
  ]);
  const personalCall = buildPersonalToolCall(ctx);
  const toolCalls: ExecutedToolCall[] = [personalCall, itemsRes.call, ncRes.call, ineqRes.call];

  const groundingContext = {
    region: ctx.region.region_name,
    geographic_scope: ctx.region.is_headline_brazil
      ? "Brasil (índice cheio nacional N1)"
      : `${ctx.region.region_name} (1 das 16 áreas IBGE — preços e pesos locais)`,
    profile: ctx.profileLabel,
    budget_brl: ctx.budgetBrl,
    horizon_months: ctx.horizonMonths,
    personal_summary: ctx.personalStats,
    top_regional_items: itemsRes.up.map((i) => ({
      item: cleanIbgeName(i.item_name),
      monthly_pct: Number(i.monthly_pct.toFixed(2)),
      weight_pct: Number(i.weight_pct.toFixed(2)),
    })),
    nowcast_regional: ncRes.regionalRun,
    nowcast_brazil: ncRes.run,
    nowcast_top_groups: ncRes.groups.map((g) => ({
      group: cleanIbgeName(g.group_name),
      reconciled_contrib_pp: Number(g.reconciled_contrib_pp.toFixed(3)),
    })),
    inequality_12m: ineqRes.gap,
    diffusion: ineqRes.diffusion,
  };

  const systemInstruction =
    audience === "citizen"
      ? "Você é o assistente econômico do Termômetro Real da Inflação (pt-BR). " +
        "Responda em português simples e direto para um cidadão comum, sem jargões técnicos " +
        "(evite U-MIDAS, MinTrace, Conformal, RMSE, out-of-time, ragged-edge). " +
        "Use EXCLUSIVAMENTE os números verificados no JSON fornecido, nunca invente percentuais, " +
        "nunca use prefixos numéricos de grupos IBGE (ex: '1.') e priorize sempre a previsão " +
        "regional da cidade (nowcast_regional) quando disponível."
      : "Você é o assistente econômico técnico do Termômetro Real da Inflação (pt-BR). " +
        "Responda de forma clara e precisa usando EXCLUSIVAMENTE os números verificados no JSON fornecido. " +
        "Nunca invente percentuais e explicite sempre se os dados são da cidade/RM escolhida ou da média Brasil.";

  const response = await fetch(
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-goog-api-key": apiKey.trim(),
      },
      body: JSON.stringify({
        systemInstruction: { parts: [{ text: systemInstruction }] },
        contents: [
          {
            role: "user",
            parts: [
              {
                text: `Dados auditados do DuckDB-WASM:\n${JSON.stringify(groundingContext)}\n\nPergunta do usuário: ${question}`,
              },
            ],
          },
        ],
        generationConfig: { temperature: 0.2 },
      }),
    }
  );

  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Gemini API (${response.status}): ${errText.slice(0, 180)}`);
  }

  const data = (await response.json()) as {
    candidates?: Array<{ content?: { parts?: Array<{ text?: string }> } }>;
  };
  const answerMd =
    data.candidates?.[0]?.content?.parts?.[0]?.text?.trim() ||
    "Não foi possível gerar resposta a partir do modelo.";

  return {
    mode: "gemini_byok",
    toolCalls,
    answerMd,
  };
}
