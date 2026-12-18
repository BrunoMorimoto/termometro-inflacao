import { Activity, Award, BarChart3, Cpu, HelpCircle, Layers, Scale } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  queryRows,
  type BulletinItem,
  type PublishedManifest,
  type RegionRow,
} from "../lib/duckdb";
import {
  cleanIbgeName,
  fmtPct,
  fmtPp,
  formatDatePtBr,
  formatMonthMedium,
  formatMonthShort,
} from "../lib/format";
import { ArchitectureShowcase } from "./ArchitectureShowcase";
import { EChartBox, type EditorialChartOption } from "./EChartBox";
import { InfoTip } from "./InfoTip";
import { MultiAgentBulletin } from "./MultiAgentBulletin";

interface NowcastRunRow extends Record<string, unknown> {
  target_ref_month: string;
  as_of_date: string;
  is_live: boolean;
  model_name: string;
  point_forecast_pct: number;
  lower_80_pct: number | null;
  upper_80_pct: number | null;
  lower_95_pct: number | null;
  upper_95_pct: number | null;
  focus_median_pct: number | null;
  realized_pct: number | null;
}

interface NowcastGroupRow extends Record<string, unknown> {
  target_ref_month: string;
  group_code: string;
  group_name: string;
  prior_weight_pct: number;
  base_contrib_pp: number;
  reconciled_contrib_pp: number;
  implied_monthly_pct: number | null;
}

interface NowcastMetricRow extends Record<string, unknown> {
  model_name: string;
  n_eval_months: number;
  rmse_pp: number;
  mae_pp: number;
  directional_accuracy_pct: number;
  coverage_80_pct: number | null;
  coverage_95_pct: number | null;
  winkler_80_pp: number | null;
  winkler_95_pp: number | null;
  dm_stat_vs_focus: number | null;
  dm_pvalue_vs_focus: number | null;
  skill_vs_focus_pct: number;
}

interface RegionalNowcastLiveRow extends Record<string, unknown> {
  region_code: string;
  region_name: string;
  uf_code: string;
  target_ref_month: string;
  has_ipca15: boolean;
  methodology_tier: string;
  point_forecast_pct: number;
  lower_80_pct: number | null;
  upper_80_pct: number | null;
}

interface RegionalNowcastMetricRow extends Record<string, unknown> {
  region_code: string;
  region_name: string;
  uf_code: string;
  has_ipca15: boolean;
  methodology_tier: string;
  n_eval_months: number;
  rmse_pp: number;
  winkler_80_pp: number | null;
  skill_vs_national_pct: number;
}

interface DecompRow extends Record<string, unknown> {
  ref_month: string;
  item_code: string;
  item_name: string;
  hierarchy_level: number;
  analytical_category: string;
  monitorado_flag: boolean;
  weight_pct: number;
  monthly_pct: number;
  contribution_pp: number;
  headline_pct: number;
  level_sum_pp: number;
  residual_pp: number;
}

interface DiffusionRow extends Record<string, unknown> {
  ref_month: string;
  total_subitems: number;
  positive_subitems: number;
  diffusion_pct: number;
  diffusion_3m_ma_pct: number;
}

interface StructuralRow extends Record<string, unknown> {
  ref_month: string;
  headline_pct: number;
  baseline_pp: number;
  inertia_pp: number;
  fx_passthrough_pp: number;
  fuel_shock_pp: number;
  activity_pp: number;
  monetary_pp: number;
  idiosyncratic_pp: number;
  r_squared: number;
  adj_r_squared: number;
}

const MODEL_OPTIONS = [
  { id: "hierarchical_mintrace", label: "U-MIDAS + MinTrace (Hierárquico)" },
  { id: "umidas_ridge", label: "U-MIDAS Ridge (Direto)" },
  { id: "focus_median", label: "BCB Focus (Mediana)" },
  { id: "hierarchical_bottom_up", label: "U-MIDAS Bottom-Up" },
  { id: "umidas_lgbm", label: "U-MIDAS LightGBM" },
  { id: "ar1_seasonal", label: "AR(1) + Sazonalidade" },
] as const;

const MODEL_LABEL_MAP: Record<string, string> = Object.fromEntries(
  MODEL_OPTIONS.map((m) => [m.id, m.label])
);

export type TechnicalSubTab = "nowcast" | "decomposition" | "architecture";

interface TechnicalLayerProps {
  regions: RegionRow[];
  region: RegionRow;
  onSelectRegion: (regionCode: string) => void;
  bulletin: BulletinItem | undefined;
  manifest: PublishedManifest | null;
  activeSubTab?: TechnicalSubTab;
  onChangeSubTab?: (tab: TechnicalSubTab) => void;
}

export function TechnicalLayer({
  regions,
  region,
  onSelectRegion,
  bulletin,
  manifest,
  activeSubTab: controlledSubTab,
  onChangeSubTab,
}: TechnicalLayerProps) {
  const [internalSubTab, setInternalSubTab] = useState<TechnicalSubTab>("nowcast");
  const subTab = controlledSubTab ?? internalSubTab;
  const setSubTab = (tab: TechnicalSubTab) => {
    setInternalSubTab(tab);
    onChangeSubTab?.(tab);
  };

  const [selectedModel, setSelectedModel] = useState<string>("hierarchical_mintrace");
  const [showMetricsGlossary, setShowMetricsGlossary] = useState(false);
  const [decompLevel, setDecompLevel] = useState<1 | 3 | 4>(1);
  const [selectedMonth, setSelectedMonth] = useState<string>("");

  const [nowcastRuns, setNowcastRuns] = useState<NowcastRunRow[]>([]);
  const [nowcastGroups, setNowcastGroups] = useState<NowcastGroupRow[]>([]);
  const [leaderboard, setLeaderboard] = useState<NowcastMetricRow[]>([]);
  const [regionalLiveRows, setRegionalLiveRows] = useState<RegionalNowcastLiveRow[]>([]);
  const [regionalMetrics, setRegionalMetrics] = useState<RegionalNowcastMetricRow[]>([]);

  const [availableMonths, setAvailableMonths] = useState<string[]>([]);
  const [decompRows, setDecompRows] = useState<DecompRow[]>([]);
  const [diffusionRows, setDiffusionRows] = useState<DiffusionRow[]>([]);
  const [structuralRows, setStructuralRows] = useState<StructuralRow[]>([]);

  useEffect(() => {
    let active = true;
    Promise.all([
      queryRows<NowcastMetricRow>(
        `SELECT model_name, n_eval_months, rmse_pp, mae_pp, directional_accuracy_pct,
                coverage_80_pct, coverage_95_pct, winkler_80_pp, winkler_95_pp,
                dm_stat_vs_focus, dm_pvalue_vs_focus, skill_vs_focus_pct
         FROM mart_nowcast_metrics
         ORDER BY rmse_pp ASC`
      ),
      queryRows<NowcastGroupRow>(
        `WITH latest AS (SELECT MAX(target_ref_month) AS m FROM mart_nowcast_group_forecasts)
         SELECT target_ref_month, group_code, group_name, prior_weight_pct,
                base_contrib_pp, reconciled_contrib_pp, implied_monthly_pct
         FROM mart_nowcast_group_forecasts
         WHERE target_ref_month = (SELECT m FROM latest)
         ORDER BY ABS(reconciled_contrib_pp) DESC`
      ),
      queryRows<StructuralRow>(
        `SELECT ref_month, headline_pct, baseline_pp, inertia_pp, fx_passthrough_pp,
                fuel_shock_pp, activity_pp, monetary_pp, idiosyncratic_pp, r_squared, adj_r_squared
         FROM mart_structural_shocks
         ORDER BY ref_month DESC
         LIMIT 24`
      ),
      queryRows<RegionalNowcastLiveRow>(
        `SELECT region_code, region_name, uf_code, target_ref_month, has_ipca15,
                methodology_tier, point_forecast_pct, lower_80_pct, upper_80_pct
         FROM mart_nowcast_regional
         WHERE is_live = true
         ORDER BY point_forecast_pct DESC`
      ),
      queryRows<RegionalNowcastMetricRow>(
        `SELECT region_code, region_name, uf_code, has_ipca15, methodology_tier,
                n_eval_months, rmse_pp, winkler_80_pp, skill_vs_national_pct
         FROM mart_nowcast_regional_metrics
         ORDER BY has_ipca15 DESC, rmse_pp ASC`
      ),
    ]).then(([metrics, groups, struct, regLive, regMet]) => {
      if (!active) return;
      setLeaderboard(metrics);
      setNowcastGroups(groups);
      setStructuralRows([...struct].reverse());
      setRegionalLiveRows(regLive);
      setRegionalMetrics(regMet);
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const validModel = MODEL_OPTIONS.some((m) => m.id === selectedModel)
      ? selectedModel
      : "hierarchical_mintrace";

    queryRows<NowcastRunRow>(
      `SELECT target_ref_month, as_of_date, is_live, model_name, point_forecast_pct,
              lower_80_pct, upper_80_pct, lower_95_pct, upper_95_pct,
              focus_median_pct, realized_pct
       FROM mart_nowcast_runs
       WHERE model_name = ?
       ORDER BY target_ref_month DESC
       LIMIT 36`,
      [validModel]
    ).then((rows) => {
      if (!active) return;
      setNowcastRuns([...rows].reverse());
    });
    return () => {
      active = false;
    };
  }, [selectedModel]);

  useEffect(() => {
    let active = true;
    Promise.all([
      queryRows<{ ref_month: string }>(
        `SELECT DISTINCT ref_month
         FROM mart_shock_decomposition
         WHERE region_code = ?
         ORDER BY ref_month DESC`,
        [region.region_code]
      ),
      queryRows<DiffusionRow>(
        `SELECT ref_month, total_subitems, positive_subitems, diffusion_pct, diffusion_3m_ma_pct
         FROM mart_diffusion_index
         WHERE region_code = ?
         ORDER BY ref_month DESC
         LIMIT 36`,
        [region.region_code]
      ),
    ]).then(([monthsRes, diffRes]) => {
      if (!active) return;
      const mList = monthsRes.map((r) => r.ref_month);
      setAvailableMonths(mList);
      if (mList.length > 0 && (!selectedMonth || !mList.includes(selectedMonth))) {
        setSelectedMonth(mList[0]);
      }
      setDiffusionRows([...diffRes].reverse());
    });
    return () => {
      active = false;
    };
  }, [region.region_code]);

  useEffect(() => {
    if (!selectedMonth) return;
    let active = true;
    queryRows<DecompRow>(
      `SELECT ref_month, item_code, item_name, hierarchy_level, analytical_category,
              monitorado_flag, weight_pct, monthly_pct, contribution_pp,
              headline_pct, level_sum_pp, residual_pp
       FROM mart_shock_decomposition
       WHERE region_code = ? AND ref_month = ? AND hierarchy_level = ?
       ORDER BY contribution_pp DESC`,
      [region.region_code, selectedMonth, decompLevel]
    ).then((rows) => {
      if (!active) return;
      if (rows.length === 0 && decompLevel === 4) {
        setDecompLevel(1);
        return;
      }
      setDecompRows(rows);
    });
    return () => {
      active = false;
    };
  }, [region.region_code, selectedMonth, decompLevel]);

  const fanChartOption: EditorialChartOption = useMemo(() => {
    const labels = nowcastRuns.map((r) =>
      formatMonthShort(r.is_live ? `${r.target_ref_month}*` : r.target_ref_month)
    );
    const base95 = nowcastRuns.map((r) =>
      r.lower_95_pct !== null ? Number(r.lower_95_pct.toFixed(3)) : null
    );
    const span95 = nowcastRuns.map((r) =>
      r.lower_95_pct !== null && r.upper_95_pct !== null
        ? Number((r.upper_95_pct - r.lower_95_pct).toFixed(3))
        : null
    );
    const base80 = nowcastRuns.map((r) =>
      r.lower_80_pct !== null ? Number(r.lower_80_pct.toFixed(3)) : null
    );
    const span80 = nowcastRuns.map((r) =>
      r.lower_80_pct !== null && r.upper_80_pct !== null
        ? Number((r.upper_80_pct - r.lower_80_pct).toFixed(3))
        : null
    );
    const liveIdx = nowcastRuns.findIndex((r) => r.is_live);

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
          const r = nowcastRuns[idx];
          if (!r) return "";
          const tag = r.is_live ? " (Ao Vivo)" : "";
          const lines = [
            `<div style="font-weight:700;margin-bottom:4px">${formatMonthMedium(r.target_ref_month)}${tag}</div>`,
            `<div>Nowcast: <strong>${fmtPct(r.point_forecast_pct)}</strong></div>`,
          ];
          if (r.realized_pct !== null) {
            lines.push(`<div>Realizado IBGE: <strong>${fmtPct(r.realized_pct)}</strong></div>`);
          }
          if (r.focus_median_pct !== null) {
            lines.push(`<div>Mediana Focus: <strong>${fmtPct(r.focus_median_pct)}</strong></div>`);
          }
          if (r.lower_80_pct !== null && r.upper_80_pct !== null) {
            lines.push(
              `<div style="color:#d6d3d1;font-size:11px;margin-top:3px">IC 80%: [${fmtPct(r.lower_80_pct)} ; ${fmtPct(r.upper_80_pct)}]</div>`
            );
          }
          if (r.lower_95_pct !== null && r.upper_95_pct !== null) {
            lines.push(
              `<div style="color:#a8a29e;font-size:11px">IC 95%: [${fmtPct(r.lower_95_pct)} ; ${fmtPct(r.upper_95_pct)}]</div>`
            );
          }
          return lines.join("");
        },
      },
      legend: {
        data: ["IPCA Realizado", "Nowcast Pontual", "Mediana Focus"],
        bottom: 0,
        textStyle: { color: "#57534e", fontSize: 11 },
      },
      grid: { top: 20, left: 48, right: 20, bottom: 42 },
      xAxis: {
        type: "category",
        data: labels,
        axisLabel: { color: "#78716c", fontSize: 11 },
        axisLine: { lineStyle: { color: "#e7e5e4" } },
      },
      yAxis: {
        type: "value",
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          formatter: (val: number) => `${val.toFixed(1).replace(".", ",")}%`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      series: [
        {
          name: "base95",
          type: "line",
          stack: "band95",
          symbol: "none",
          lineStyle: { opacity: 0 },
          data: base95,
        },
        {
          name: "IC 95% Conformal",
          type: "line",
          stack: "band95",
          symbol: "none",
          lineStyle: { opacity: 0 },
          areaStyle: { color: "rgba(15, 92, 88, 0.12)" },
          data: span95,
        },
        {
          name: "base80",
          type: "line",
          stack: "band80",
          symbol: "none",
          lineStyle: { opacity: 0 },
          data: base80,
        },
        {
          name: "IC 80% Conformal",
          type: "line",
          stack: "band80",
          symbol: "none",
          lineStyle: { opacity: 0 },
          areaStyle: { color: "rgba(15, 92, 88, 0.24)" },
          data: span80,
        },
        {
          name: "Nowcast Pontual",
          type: "line",
          smooth: true,
          symbolSize: 6,
          lineStyle: { width: 2.5, color: "#0F5C58" },
          itemStyle: { color: "#0F5C58" },
          markArea:
            liveIdx >= 0
              ? {
                  silent: true,
                  itemStyle: { color: "rgba(217, 119, 6, 0.08)" },
                  data: [[{ xAxis: labels[Math.max(0, liveIdx - 1)] }, { xAxis: labels[liveIdx] }]],
                }
              : undefined,
          data: nowcastRuns.map((r) => Number(r.point_forecast_pct.toFixed(3))),
        },
        {
          name: "Mediana Focus",
          type: "line",
          smooth: true,
          symbol: "none",
          lineStyle: { width: 1.8, type: "dashed", color: "#d97706" },
          itemStyle: { color: "#d97706" },
          data: nowcastRuns.map((r) =>
            r.focus_median_pct !== null ? Number(r.focus_median_pct.toFixed(3)) : null
          ),
        },
        {
          name: "IPCA Realizado",
          type: "line",
          smooth: false,
          symbolSize: 6,
          lineStyle: { width: 2.2, color: "#1c1917" },
          itemStyle: { color: "#1c1917" },
          data: nowcastRuns.map((r) =>
            r.realized_pct !== null ? Number(r.realized_pct.toFixed(3)) : null
          ),
        },
      ],
    };
  }, [nowcastRuns]);

  const mintraceGroupOption: EditorialChartOption = useMemo(() => {
    const ordered = [...nowcastGroups].reverse();
    return {
      tooltip: {
        trigger: "axis",
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [];
          const p = items[0] as { dataIndex: number } | undefined;
          const row = p ? ordered[p.dataIndex] : undefined;
          if (!row) return "";
          return `<div style="font-weight:700;margin-bottom:3px">${cleanIbgeName(row.group_name)}</div>
            <div>Contribuição reconciliada: <strong>${fmtPp(row.reconciled_contrib_pp, 3)}</strong></div>
            <div style="color:#d6d3d1;font-size:11px">Peso: ${row.prior_weight_pct.toFixed(1).replace(".", ",")}% · Variação implícita: ${fmtPct(row.implied_monthly_pct)}</div>`;
        },
      },
      grid: { top: 10, left: 148, right: 24, bottom: 28 },
      xAxis: {
        type: "value",
        splitNumber: 4,
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          hideOverlap: true,
          formatter: (val: number) => `${val.toFixed(2).replace(".", ",")} p.p.`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      yAxis: {
        type: "category",
        data: ordered.map((g) => cleanIbgeName(g.group_name)),
        axisLabel: { color: "#44403c", fontSize: 11 },
      },
      series: [
        {
          name: "MinTrace (p.p.)",
          type: "bar",
          barMaxWidth: 18,
          data: ordered.map((g) => ({
            value: Number(g.reconciled_contrib_pp.toFixed(4)),
            itemStyle: {
              color: g.reconciled_contrib_pp >= 0 ? "#0F5C58" : "#1D4ED8",
              borderRadius: g.reconciled_contrib_pp >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4],
            },
          })),
        },
      ],
    };
  }, [nowcastGroups]);

  const accountingSummary = useMemo(() => {
    if (decompRows.length === 0) return null;
    const first = decompRows[0];
    let freePp = 0;
    let admPp = 0;
    for (const r of decompRows) {
      if (r.monitorado_flag) admPp += r.contribution_pp;
      else freePp += r.contribution_pp;
    }
    return {
      headline: first.headline_pct,
      sum: first.level_sum_pp,
      residual: first.residual_pp,
      freePp,
      admPp,
    };
  }, [decompRows]);

  const decompChartOption: EditorialChartOption = useMemo(() => {
    const positives = decompRows.filter((r) => r.contribution_pp >= 0).slice(0, 8);
    const negatives = [...decompRows]
      .filter((r) => r.contribution_pp < 0)
      .sort((a, b) => a.contribution_pp - b.contribution_pp)
      .slice(0, 6);
    const combined = [...positives, ...negatives].sort(
      (a, b) => a.contribution_pp - b.contribution_pp
    );
    return {
      tooltip: {
        trigger: "axis",
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [];
          const p = items[0] as { dataIndex: number } | undefined;
          const r = p ? combined[p.dataIndex] : undefined;
          if (!r) return "";
          return `<div style="font-weight:700;margin-bottom:3px">${cleanIbgeName(r.item_name)}</div>
            <div>Contribuição: <strong>${fmtPp(r.contribution_pp, 3)}</strong></div>
            <div style="color:#d6d3d1;font-size:11px">Variação: ${fmtPct(r.monthly_pct, 2, true)} · Peso: ${r.weight_pct.toFixed(2).replace(".", ",")}%</div>`;
        },
      },
      grid: { top: 12, left: 185, right: 28, bottom: 28 },
      xAxis: {
        type: "value",
        splitNumber: 4,
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          hideOverlap: true,
          formatter: (val: number) => `${val.toFixed(2).replace(".", ",")} p.p.`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      yAxis: {
        type: "category",
        data: combined.map((r) => cleanIbgeName(r.item_name)),
        axisLabel: { color: "#44403c", fontSize: 11 },
      },
      series: [
        {
          type: "bar",
          barMaxWidth: 18,
          data: combined.map((r) => ({
            value: Number(r.contribution_pp.toFixed(4)),
            itemStyle: {
              color: r.contribution_pp >= 0 ? "#C84B31" : "#1D4ED8",
              borderRadius: r.contribution_pp >= 0 ? [0, 4, 4, 0] : [4, 0, 0, 4],
            },
          })),
        },
      ],
    };
  }, [decompRows]);

  const diffusionOption: EditorialChartOption = useMemo(
    () => ({
      tooltip: {
        trigger: "axis",
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [];
          const p = items[0] as { dataIndex: number } | undefined;
          const d = p ? diffusionRows[p.dataIndex] : undefined;
          if (!d) return "";
          return `<div style="font-weight:700;margin-bottom:3px">${formatMonthMedium(d.ref_month)}</div>
            <div>Difusão mensal: <strong>${fmtPct(d.diffusion_pct, 1)}</strong> (${d.positive_subitems}/${d.total_subitems} subitens)</div>
            <div>Média móvel 3m: <strong>${fmtPct(d.diffusion_3m_ma_pct, 1)}</strong></div>`;
        },
      },
      legend: {
        data: ["Difusão Mensal (%)", "Média Móvel 3m"],
        bottom: 0,
        textStyle: { color: "#57534e", fontSize: 11 },
      },
      grid: { top: 20, left: 45, right: 16, bottom: 42 },
      xAxis: {
        type: "category",
        data: diffusionRows.map((d) => formatMonthShort(d.ref_month)),
        axisLabel: { color: "#78716c", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 100,
        axisLabel: { color: "#78716c", fontSize: 11, formatter: "{value}%" },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      series: [
        {
          name: "Difusão Mensal (%)",
          type: "bar",
          itemStyle: { color: "rgba(15, 92, 88, 0.35)" },
          data: diffusionRows.map((d) => Number(d.diffusion_pct.toFixed(2))),
        },
        {
          name: "Média Móvel 3m",
          type: "line",
          smooth: true,
          symbol: "none",
          lineStyle: { width: 2.5, color: "#0F5C58" },
          itemStyle: { color: "#0F5C58" },
          data: diffusionRows.map((d) => Number(d.diffusion_3m_ma_pct.toFixed(2))),
          markLine: {
            silent: true,
            lineStyle: { type: "dashed", color: "#a8a29e" },
            label: {
              position: "insideEndTop",
              formatter: "50% (meta)",
              color: "#78716c",
              fontSize: 10,
            },
            data: [{ yAxis: 50 }],
          },
        },
      ],
    }),
    [diffusionRows]
  );

  const structuralOption: EditorialChartOption = useMemo(
    () => ({
      tooltip: {
        trigger: "axis",
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
      },
      legend: {
        data: ["Inércia", "Combustíveis", "Câmbio", "Base/Ativ/Juros", "Idiossincrático"],
        bottom: 0,
        textStyle: { color: "#57534e", fontSize: 11 },
      },
      grid: { top: 20, left: 48, right: 16, bottom: 44 },
      xAxis: {
        type: "category",
        data: structuralRows.map((s) => formatMonthShort(s.ref_month)),
        axisLabel: { color: "#78716c", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          formatter: (val: number) => `${val.toFixed(1).replace(".", ",")} p.p.`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      series: [
        {
          name: "Inércia",
          type: "bar",
          stack: "shocks",
          itemStyle: { color: "#44403c" },
          data: structuralRows.map((s) => Number(s.inertia_pp.toFixed(3))),
        },
        {
          name: "Combustíveis",
          type: "bar",
          stack: "shocks",
          itemStyle: { color: "#C84B31" },
          data: structuralRows.map((s) => Number(s.fuel_shock_pp.toFixed(3))),
        },
        {
          name: "Câmbio",
          type: "bar",
          stack: "shocks",
          itemStyle: { color: "#d97706" },
          data: structuralRows.map((s) => Number(s.fx_passthrough_pp.toFixed(3))),
        },
        {
          name: "Base/Ativ/Juros",
          type: "bar",
          stack: "shocks",
          itemStyle: { color: "#0284c7" },
          data: structuralRows.map((s) =>
            Number((s.baseline_pp + s.activity_pp + s.monetary_pp).toFixed(3))
          ),
        },
        {
          name: "Idiossincrático",
          type: "bar",
          stack: "shocks",
          itemStyle: { color: "#d6d3d1" },
          data: structuralRows.map((s) => Number(s.idiosyncratic_pp.toFixed(3))),
        },
      ],
    }),
    [structuralRows]
  );

  const liveRow = nowcastRuns[nowcastRuns.length - 1];
  const latestStruct = structuralRows[structuralRows.length - 1];
  const bestModelName = leaderboard[0]?.model_name ?? "";

  const regionalBarOption: EditorialChartOption = useMemo(() => {
    const ordered = [...regionalLiveRows].sort(
      (a, b) => a.point_forecast_pct - b.point_forecast_pct
    );
    return {
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: "#1c1917",
        borderWidth: 0,
        textStyle: { color: "#fafaf9", fontSize: 12 },
        formatter: (params: unknown) => {
          const item = Array.isArray(params) ? (params[0] as { dataIndex: number }) : null;
          const row = item ? ordered[item.dataIndex] : undefined;
          if (!row) return "";
          const tierLabel =
            row.methodology_tier === "national_mintrace"
              ? "MinTrace Brasil"
              : row.has_ipca15
                ? `IPCA-15 local + ANP ${row.uf_code}`
                : `Âncora Brasil + ANP ${row.uf_code}`;
          return `<div style="font-weight:700;margin-bottom:3px">${row.region_name}</div>
            <div>Prévia: <strong>${fmtPct(row.point_forecast_pct)}</strong></div>
            <div>IC 80%: [${fmtPct(row.lower_80_pct)} ; ${fmtPct(row.upper_80_pct)}]</div>
            <div style="color:#d6d3d1;font-size:11px;margin-top:2px">${tierLabel}</div>`;
        },
      },
      grid: { top: 10, left: 112, right: 20, bottom: 26 },
      xAxis: {
        type: "value",
        axisLabel: {
          color: "#78716c",
          fontSize: 11,
          formatter: (val: number) => `${val.toFixed(1).replace(".", ",")}%`,
        },
        splitLine: { lineStyle: { color: "#f5f5f4" } },
      },
      yAxis: {
        type: "category",
        data: ordered.map((r) => r.region_name.split(" - ")[0]),
        axisLabel: { color: "#44403c", fontSize: 11 },
      },
      series: [
        {
          type: "bar",
          barMaxWidth: 16,
          data: ordered.map((r) => ({
            value: Number(r.point_forecast_pct.toFixed(3)),
            itemStyle: {
              color:
                r.methodology_tier === "national_mintrace"
                  ? "#C84B31"
                  : r.has_ipca15
                    ? "#0F5C58"
                    : "#94A3B8",
              borderRadius: [0, 4, 4, 0],
            },
          })),
        },
      ],
    };
  }, [regionalLiveRows]);

  const regionalCombinedRows = useMemo(() => {
    const liveMap = new Map(regionalLiveRows.map((r) => [r.region_code, r]));
    return regionalMetrics
      .filter((m) => m.region_code !== "1")
      .map((m) => ({
        ...m,
        live: liveMap.get(m.region_code) ?? null,
      }))
      .sort((a, b) => (b.live?.point_forecast_pct ?? 0) - (a.live?.point_forecast_pct ?? 0));
  }, [regionalMetrics, regionalLiveRows]);

  return (
    <div className="space-y-6">
      {/* Technical Header + Sub-tabs */}
      <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="text-[11px] font-bold tracking-wider text-[#0F5C58] uppercase">
              Camada 2 · Econometria, Lakehouse & Multiagentes
            </div>
            <h2 className="mt-0.5 font-editorial text-2xl font-semibold text-stone-900">
              Laboratório Técnico e Vitrine de Engenharia
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {regions.length > 0 && (
              <select
                aria-label="Selecionar área geográfica IBGE"
                value={region.region_code}
                onChange={(e) => onSelectRegion(e.target.value)}
                className="rounded-xl border border-stone-300 bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold text-stone-800 focus:border-[#0F5C58] focus:outline-none"
              >
                {regions.map((r) => (
                  <option key={r.region_code} value={r.region_code}>
                    {r.is_headline_brazil ? `${r.region_name} (Índice Cheio)` : r.region_name}
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>

        <div className="mt-4 flex flex-wrap gap-2 border-t border-stone-100 pt-4">
          {(
            [
              ["nowcast", "Nowcasting & Backtest", BarChart3],
              ["decomposition", "Decomposição & Choques", Scale],
              ["architecture", "Arquitetura, Agentes & MCP", Cpu],
            ] as const
          ).map(([id, label, Icon]) => (
            <button
              key={id}
              type="button"
              onClick={() => setSubTab(id)}
              className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs font-semibold transition ${
                subTab === id
                  ? "bg-[#0F5C58] text-white shadow-xs"
                  : "border border-stone-200 bg-[#FAF8F5] text-stone-700 hover:bg-stone-100"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* SUB-TAB 1: NOWCASTING & BACKTEST */}
      {subTab === "nowcast" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-1.5">
                  <h3 className="font-editorial text-lg font-semibold text-stone-900">
                    Nowcasting Multi-Frequência (U-MIDAS + MinTrace + Conformal Fan Chart)
                  </h3>
                  <InfoTip title="U-MIDAS, MinTrace e Conformal" align="left">
                    <strong>U-MIDAS</strong> combina séries de frequências diferentes (IPCA mensal,
                    IPCA-15 de meio de mês e ANP semanal). <strong>MinTrace</strong> reconcilia as
                    previsões dos 9 grupos para somar exatamente o índice cheio.{" "}
                    <strong>Conformal</strong> gera bandas 80%/95% sem assumir normalidade dos
                    erros.
                  </InfoTip>
                </div>
                <p className="mt-0.5 text-xs text-stone-500">
                  Avaliação estritamente out-of-time expansiva com higiene de vintage, IPCA-15
                  ragged-edge e zero vazamento futuro sobre o IPCA Brasil.
                </p>
              </div>
              <select
                value={selectedModel}
                onChange={(e) => setSelectedModel(e.target.value)}
                className="rounded-xl border border-stone-300 bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold text-stone-800 focus:border-[#0F5C58] focus:outline-none"
              >
                {MODEL_OPTIONS.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
            </div>

            {liveRow && (
              <div className="mb-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl bg-[#0B3B3A] p-4 text-white">
                  <div className="text-[11px] text-teal-100/80">
                    Projeção {formatMonthMedium(liveRow.target_ref_month)} (em{" "}
                    {formatDatePtBr(liveRow.as_of_date)})
                  </div>
                  <div className="mt-1 font-editorial text-2xl font-semibold tabular-nums">
                    {fmtPct(liveRow.point_forecast_pct)}
                  </div>
                </div>
                <div className="rounded-xl bg-[#FAF8F5] p-4 ring-1 ring-stone-200/80">
                  <div className="text-xs text-stone-500">IC 80% Conformal</div>
                  <div className="mt-1 font-mono text-sm font-bold text-stone-900 tabular-nums">
                    [{fmtPct(liveRow.lower_80_pct)} ; {fmtPct(liveRow.upper_80_pct)}]
                  </div>
                </div>
                <div className="rounded-xl bg-[#FAF8F5] p-4 ring-1 ring-stone-200/80">
                  <div className="text-xs text-stone-500">IC 95% Conformal</div>
                  <div className="mt-1 font-mono text-sm font-bold text-stone-900 tabular-nums">
                    [{fmtPct(liveRow.lower_95_pct)} ; {fmtPct(liveRow.upper_95_pct)}]
                  </div>
                </div>
                <div className="rounded-xl bg-amber-50/70 p-4 ring-1 ring-amber-200">
                  <div className="text-xs text-amber-900">Mediana BCB Focus</div>
                  <div className="mt-1 font-editorial text-2xl font-semibold text-amber-950 tabular-nums">
                    {fmtPct(liveRow.focus_median_pct)}
                  </div>
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
              <div className="lg:col-span-7">
                <EChartBox option={fanChartOption} height={320} />
              </div>
              <div className="lg:col-span-5">
                <h4 className="mb-1 text-xs font-bold tracking-wider text-stone-600 uppercase">
                  Contribuições Reconciliadas MinTrace (
                  {formatMonthMedium(nowcastGroups[0]?.target_ref_month)})
                </h4>
                <p className="mb-2 text-[11px] text-stone-500">
                  Os 9 grupos somam exatamente a projeção cheia (coerência hierárquica garantida).
                </p>
                <EChartBox option={mintraceGroupOption} height={290} />
              </div>
            </div>

            {/* Leaderboard table */}
            <div className="mt-6 overflow-x-auto border-t border-stone-100 pt-5">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h4 className="text-xs font-bold tracking-wider text-stone-700 uppercase">
                    Leaderboard Out-of-Time (Expansivo)
                  </h4>
                  <p className="mt-0.5 text-[11px] text-stone-500">
                    Clique em uma linha para alternar o modelo exibido no Fan Chart acima.
                  </p>
                </div>
                <button
                  type="button"
                  aria-expanded={showMetricsGlossary}
                  onClick={() => setShowMetricsGlossary((v) => !v)}
                  className="inline-flex items-center gap-1 rounded-lg border border-stone-200 bg-[#FAF8F5] px-2.5 py-1 text-[11px] font-semibold text-stone-700 transition hover:bg-stone-100"
                >
                  <HelpCircle className="h-3.5 w-3.5 text-[#0F5C58]" />
                  Entender métricas
                </button>
              </div>

              {showMetricsGlossary && (
                <div className="mb-3 grid grid-cols-1 gap-2.5 rounded-xl border border-stone-200 bg-[#FAF8F5] p-3 text-[11px] text-stone-700 sm:grid-cols-3">
                  <div>
                    <div className="font-bold text-stone-900">RMSE &amp; Skill vs. Focus</div>
                    <p className="mt-0.5 leading-relaxed text-stone-600">
                      Erro quadrático médio fora da amostra (em p.p.). Skill positivo indica ganho
                      percentual sobre a mediana de mercado do BCB Focus.
                    </p>
                  </div>
                  <div>
                    <div className="font-bold text-stone-900">Winkler Score (80%)</div>
                    <p className="mt-0.5 leading-relaxed text-stone-600">
                      Pontuação própria para intervalos conformes: combina largura da banda +
                      penalidade quando o realizado cai fora. Quanto menor, mais eficiente.
                    </p>
                  </div>
                  <div>
                    <div className="font-bold text-stone-900">DM p-valor (HLN)</div>
                    <p className="mt-0.5 leading-relaxed text-stone-600">
                      Teste bilateral de Diebold-Mariano (com ajuste Harvey-Leybourne-Newbold) para
                      verificar se a diferença de erro vs. Focus é estatisticamente significativa.
                    </p>
                  </div>
                </div>
              )}
              {/* Mobile cards for Leaderboard */}
              <div className="space-y-2.5 md:hidden">
                {leaderboard.map((row) => {
                  const isBest = row.model_name === bestModelName;
                  const isSelected = row.model_name === selectedModel;
                  return (
                    <button
                      key={row.model_name}
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => setSelectedModel(row.model_name)}
                      className={`w-full rounded-xl border p-3.5 text-left transition ${
                        isSelected
                          ? "border-[#0F5C58] bg-teal-50/70 ring-1 ring-[#0F5C58]"
                          : "border-stone-200 bg-[#FAF8F5]/70"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-stone-900">
                          {MODEL_LABEL_MAP[row.model_name] ?? row.model_name}
                        </span>
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums ${
                            row.skill_vs_focus_pct > 0
                              ? "bg-emerald-50 text-emerald-700"
                              : row.skill_vs_focus_pct < 0
                                ? "bg-rose-50 text-[#C84B31]"
                                : "bg-stone-100 text-stone-600"
                          }`}
                        >
                          {fmtPct(row.skill_vs_focus_pct, 2, true)}
                        </span>
                      </div>
                      <div className="mt-2 grid grid-cols-3 gap-2 text-[11px] tabular-nums">
                        <div>
                          <div className="text-stone-400">RMSE</div>
                          <div className="font-mono font-semibold text-stone-900">
                            {row.rmse_pp.toFixed(4).replace(".", ",")}
                          </div>
                        </div>
                        <div>
                          <div className="text-stone-400">Winkler 80%</div>
                          <div className="font-mono text-stone-700">
                            {row.winkler_80_pp !== null
                              ? row.winkler_80_pp.toFixed(4).replace(".", ",")
                              : "—"}
                          </div>
                        </div>
                        <div>
                          <div className="text-stone-400">DM p-valor</div>
                          <div className="font-mono text-stone-700">
                            {row.model_name === "focus_median"
                              ? "ref."
                              : row.dm_pvalue_vs_focus === null
                                ? "—"
                                : row.dm_pvalue_vs_focus < 0.01
                                  ? "<0,01"
                                  : row.dm_pvalue_vs_focus.toFixed(3).replace(".", ",")}
                          </div>
                        </div>
                      </div>
                      {isBest && (
                        <div className="mt-2 inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                          <Award className="h-3 w-3" /> Menor RMSE
                        </div>
                      )}
                    </button>
                  );
                })}
              </div>

              <div className="hidden overflow-x-auto md:block">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-stone-200 text-[11px] text-stone-500 uppercase">
                      <th className="py-2 pr-4 font-semibold">Modelo</th>
                    <th className="py-2 px-3 font-semibold">Meses</th>
                    <th className="py-2 px-3 font-semibold">RMSE (p.p.)</th>
                    <th className="py-2 px-3 font-semibold">MAE (p.p.)</th>
                    <th className="py-2 px-3 font-semibold">Direção (%)</th>
                    <th className="py-2 px-3 font-semibold">Cob. 80%</th>
                    <th className="py-2 px-3 font-semibold">Cob. 95%</th>
                    <th className="py-2 px-3 font-semibold">Winkler 80%</th>
                    <th className="py-2 px-3 font-semibold">DM p-valor</th>
                    <th className="py-2 pl-3 font-semibold">Skill vs. Focus</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-stone-100 tabular-nums">
                  {leaderboard.map((row) => {
                    const isBest = row.model_name === bestModelName;
                    const isSelected = row.model_name === selectedModel;
                    return (
                      <tr
                        key={row.model_name}
                        role="button"
                        tabIndex={0}
                        aria-pressed={isSelected}
                        onClick={() => setSelectedModel(row.model_name)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setSelectedModel(row.model_name);
                          }
                        }}
                        className={`cursor-pointer transition focus-visible:bg-teal-50 focus-visible:outline-none ${
                          isSelected ? "bg-teal-50/70 font-medium" : "hover:bg-stone-50"
                        }`}
                      >
                        <td className="py-2.5 pr-4 font-semibold text-stone-900">
                          <div className="flex items-center gap-2">
                            <span>{MODEL_LABEL_MAP[row.model_name] ?? row.model_name}</span>
                            {isBest && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                                <Award className="h-3 w-3" /> Menor RMSE
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="py-2.5 px-3 text-stone-600">{row.n_eval_months}</td>
                        <td className="py-2.5 px-3 font-mono font-semibold text-stone-900">
                          {row.rmse_pp.toFixed(4).replace(".", ",")}
                        </td>
                        <td className="py-2.5 px-3 font-mono text-stone-700">
                          {row.mae_pp.toFixed(4).replace(".", ",")}
                        </td>
                        <td className="py-2.5 px-3 text-stone-700">
                          {row.directional_accuracy_pct.toFixed(1).replace(".", ",")}%
                        </td>
                        <td className="py-2.5 px-3 text-stone-700">
                          {row.coverage_80_pct !== null
                            ? `${row.coverage_80_pct.toFixed(1).replace(".", ",")}%`
                            : "—"}
                        </td>
                        <td className="py-2.5 px-3 text-stone-700">
                          {row.coverage_95_pct !== null
                            ? `${row.coverage_95_pct.toFixed(1).replace(".", ",")}%`
                            : "—"}
                        </td>
                        <td className="py-2.5 px-3 font-mono text-stone-700">
                          {row.winkler_80_pp !== null
                            ? row.winkler_80_pp.toFixed(4).replace(".", ",")
                            : "—"}
                        </td>
                        <td
                          className="py-2.5 px-3 font-mono text-stone-700"
                          title={
                            row.dm_stat_vs_focus !== null
                              ? `Estatística DM (HLN): ${row.dm_stat_vs_focus.toFixed(3)}`
                              : undefined
                          }
                        >
                          {row.model_name === "focus_median"
                            ? "— (ref.)"
                            : row.dm_pvalue_vs_focus === null
                              ? "—"
                              : row.dm_pvalue_vs_focus < 0.01
                                ? "<0,01"
                                : row.dm_pvalue_vs_focus.toFixed(3).replace(".", ",")}
                        </td>
                        <td className="py-2.5 pl-3">
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-bold ${
                              row.skill_vs_focus_pct > 0
                                ? "bg-emerald-50 text-emerald-700"
                                : row.skill_vs_focus_pct < 0
                                  ? "bg-rose-50 text-[#C84B31]"
                                  : "bg-stone-100 text-stone-600"
                            }`}
                          >
                            {fmtPct(row.skill_vs_focus_pct, 2, true)}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              </div>
            </div>
          </section>

          {/* Regional Nowcasting Section (16 IBGE areas) */}
          {regionalCombinedRows.length > 0 && (
            <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
              <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-1.5">
                    <h3 className="font-editorial text-lg font-semibold text-stone-900">
                      Nowcasting Regional (16 Áreas IBGE)
                    </h3>
                    <InfoTip title="Spread Regional & IPCA-15 Ragged-Edge" align="left">
                      Em vez de prever cada cidade do zero, modelamos a diferença (spread) frente à
                      âncora MinTrace Brasil usando o IPCA-15 local já divulgado no mês
                      (<em>ragged-edge</em>, 11 áreas) e preços semanais de combustíveis da ANP por
                      UF (16 áreas), com intervalos conformes calibrados por praça.
                    </InfoTip>
                  </div>
                  <p className="mt-0.5 text-xs text-stone-500">
                    Modelo de spread sobre a âncora MinTrace Brasil combinando IPCA-15 local (11
                    áreas, ragged-edge) e combustíveis ANP por UF, com bandas conformes por cidade.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold">
                  <span className="inline-flex items-center gap-1.5 text-stone-600">
                    <span className="h-2.5 w-2.5 rounded-xs bg-[#0F5C58]" /> IPCA-15 local (11)
                  </span>
                  <span className="inline-flex items-center gap-1.5 text-stone-600">
                    <span className="h-2.5 w-2.5 rounded-xs bg-[#94A3B8]" /> Âncora BR + ANP UF (5)
                  </span>
                  <span className="inline-flex items-center gap-1.5 text-stone-600">
                    <span className="h-2.5 w-2.5 rounded-xs bg-[#C84B31]" /> Brasil (MinTrace)
                  </span>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                <div className="lg:col-span-5">
                  <EChartBox option={regionalBarOption} height={410} />
                </div>
                <div className="lg:col-span-7">
                  {/* Mobile cards for Regional Nowcast */}
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 md:hidden">
                    {regionalCombinedRows.map((row) => {
                      const isActiveReg = row.region_code === region.region_code;
                      return (
                        <button
                          key={row.region_code}
                          type="button"
                          onClick={() => onSelectRegion(row.region_code)}
                          className={`rounded-xl border p-3 text-left transition ${
                            isActiveReg
                              ? "border-[#0F5C58] bg-teal-50/70 ring-1 ring-[#0F5C58]"
                              : "border-stone-200 bg-[#FAF8F5]/70"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-bold text-stone-900">
                              {row.region_name}
                            </span>
                            <span className="font-mono text-sm font-bold text-[#0F5C58] tabular-nums">
                              {fmtPct(row.live?.point_forecast_pct)}
                            </span>
                          </div>
                          <div className="mt-1.5 flex flex-wrap items-center justify-between gap-1 text-[10px] tabular-nums">
                            <span
                              className={`rounded-full px-2 py-0.5 font-semibold ${
                                row.has_ipca15
                                  ? "bg-teal-50 text-[#0F5C58]"
                                  : "bg-stone-100 text-stone-600"
                              }`}
                            >
                              {row.has_ipca15 ? "IPCA-15 + ANP" : "BR + ANP UF"}
                            </span>
                            <span className="font-mono text-stone-600">
                              RMSE {row.rmse_pp.toFixed(3).replace(".", ",")} · Skill{" "}
                              {fmtPct(row.skill_vs_national_pct, 1, true)}
                            </span>
                          </div>
                        </button>
                      );
                    })}
                  </div>

                  <div className="hidden overflow-x-auto md:block">
                    <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-stone-200 text-[11px] text-stone-500 uppercase">
                        <th className="py-2 pr-3 font-semibold">Área IBGE</th>
                        <th className="py-2 px-2 font-semibold">Fontes</th>
                        <th className="py-2 px-2 font-semibold">Prévia</th>
                        <th className="py-2 px-2 font-semibold">IC 80%</th>
                        <th className="py-2 px-2 font-semibold">RMSE</th>
                        <th className="py-2 px-2 font-semibold">Winkler 80%</th>
                        <th className="py-2 pl-2 font-semibold">Skill vs. BR</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-stone-100 tabular-nums">
                      {regionalCombinedRows.map((row) => {
                        const isActiveReg = row.region_code === region.region_code;
                        return (
                          <tr
                            key={row.region_code}
                            onClick={() => onSelectRegion(row.region_code)}
                            className={`cursor-pointer transition ${
                              isActiveReg ? "bg-teal-50/70 font-medium" : "hover:bg-stone-50"
                            }`}
                          >
                            <td className="py-2 pr-3 font-semibold text-stone-900">
                              {row.region_name}{" "}
                              <span className="font-normal text-stone-400">({row.uf_code})</span>
                            </td>
                            <td className="py-2 px-2">
                              <span
                                className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                  row.has_ipca15
                                    ? "bg-teal-50 text-[#0F5C58]"
                                    : "bg-stone-100 text-stone-600"
                                }`}
                              >
                                {row.has_ipca15 ? "IPCA-15 + ANP" : "BR + ANP UF"}
                              </span>
                            </td>
                            <td className="py-2 px-2 font-mono font-bold text-stone-900">
                              {fmtPct(row.live?.point_forecast_pct)}
                            </td>
                            <td className="py-2 px-2 font-mono text-[11px] text-stone-600">
                              {row.live
                                ? `[${fmtPct(row.live.lower_80_pct, 2)} ; ${fmtPct(row.live.upper_80_pct, 2)}]`
                                : "—"}
                            </td>
                            <td className="py-2 px-2 font-mono text-stone-700">
                              {row.rmse_pp.toFixed(3).replace(".", ",")}
                            </td>
                            <td className="py-2 px-2 font-mono text-stone-700">
                              {row.winkler_80_pp !== null
                                ? row.winkler_80_pp.toFixed(3).replace(".", ",")
                                : "—"}
                            </td>
                            <td className="py-2 pl-2">
                              <span
                                className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                  row.skill_vs_national_pct > 0
                                    ? "bg-emerald-50 text-emerald-700"
                                    : "bg-rose-50 text-[#C84B31]"
                                }`}
                              >
                                {fmtPct(row.skill_vs_national_pct, 1, true)}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  </div>
                </div>
              </div>
            </section>
          )}

          <MultiAgentBulletin
            variant="technical"
            bulletin={bulletin}
            accentLabel="Nota Técnica Auditada"
            onNavigateToArchitecture={() => setSubTab("architecture")}
          />
        </div>
      )}

      {/* SUB-TAB 2: DECOMPOSIÇÃO & CHOQUES */}
      {subTab === "decomposition" && (
        <div className="space-y-6">
          <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-1.5">
                  <h3 className="font-editorial text-lg font-semibold text-stone-900">
                    Identidade Contábil Exata — {region.region_name}
                  </h3>
                  <InfoTip title="Identidade Contábil & Livres vs. Monitorados" align="left">
                    Cada item contribui exatamente com <em>peso × variação / 100</em> (em p.p.),
                    conciliando com o índice cheio do IBGE. <strong>Livres</strong> seguem oferta e
                    demanda; <strong>Monitorados</strong> dependem de tarifas reguladas ou contratos
                    (energia, combustíveis, plano de saúde).
                  </InfoTip>
                </div>
                <p className="mt-0.5 text-xs text-stone-500">
                  Soma ponderada das contribuições em p.p. conciliada explicitamente com a variação
                  cheia publicada pelo IBGE.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={selectedMonth}
                  onChange={(e) => setSelectedMonth(e.target.value)}
                  className="rounded-xl border border-stone-300 bg-[#FAF8F5] px-3 py-1.5 text-xs font-semibold text-stone-800"
                >
                  {availableMonths.map((m) => (
                    <option key={m} value={m}>
                      {formatMonthMedium(m)}
                    </option>
                  ))}
                </select>
                <div className="inline-flex rounded-xl border border-stone-200 bg-[#FAF8F5] p-0.5 text-xs">
                  {(
                    [
                      [1, "Grupos (N1)"],
                      [3, "Itens (N3)"],
                      [4, "Subitens (N4)*"],
                    ] as const
                  ).map(([lvl, label]) => (
                    <button
                      key={lvl}
                      type="button"
                      onClick={() => setDecompLevel(lvl)}
                      className={`rounded-lg px-2.5 py-1 font-semibold transition ${
                        decompLevel === lvl
                          ? "bg-white text-[#0F5C58] shadow-xs"
                          : "text-stone-600 hover:text-stone-900"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {accountingSummary && (
              <div className="mb-5 grid grid-cols-2 gap-3 sm:grid-cols-5">
                <div className="rounded-xl bg-[#0B3B3A] p-3.5 text-white">
                  <div className="text-[11px] text-teal-100/80">
                    IPCA Cheio ({formatMonthShort(selectedMonth)})
                  </div>
                  <div className="mt-1 font-editorial text-xl font-semibold tabular-nums">
                    {fmtPct(accountingSummary.headline)}
                  </div>
                </div>
                <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200">
                  <div className="text-[11px] text-stone-500">Soma das Contribuições</div>
                  <div className="mt-1 font-mono text-base font-bold text-stone-900 tabular-nums">
                    {fmtPp(accountingSummary.sum, 3)}
                  </div>
                </div>
                <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200">
                  <div className="text-[11px] text-stone-500">Resíduo de Arredondamento</div>
                  <div className="mt-1 font-mono text-base font-bold text-stone-700 tabular-nums">
                    {fmtPp(accountingSummary.residual, 4)}
                  </div>
                </div>
                <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200">
                  <div className="text-[11px] text-stone-500">Preços Livres</div>
                  <div className="mt-1 font-mono text-base font-bold text-[#C84B31] tabular-nums">
                    {fmtPp(accountingSummary.freePp, 3)}
                  </div>
                </div>
                <div className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200">
                  <div className="text-[11px] text-stone-500">Monitorados / Energia</div>
                  <div className="mt-1 font-mono text-base font-bold text-stone-900 tabular-nums">
                    {fmtPp(accountingSummary.admPp, 3)}
                  </div>
                </div>
              </div>
            )}

            <EChartBox option={decompChartOption} height={330} />
            <p className="mt-2 text-[11px] text-stone-400">
              * Subitens (nível 4) estão incluídos no snapshot web para os 3 meses mais recentes para
              manter o carregamento em torno de 1,6 MB.
            </p>
          </section>

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <section className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
              <div className="mb-1 flex items-center gap-2">
                <Activity className="h-4 w-4 text-[#0F5C58]" />
                <h3 className="font-editorial text-base font-semibold text-stone-900">
                  Índice de Difusão de Subitens — {region.region_name}
                </h3>
                <InfoTip title="O que mede a Difusão?">
                  Percentual dos subitens (nível 4 do IBGE) que tiveram alta no mês. Acima de 50%
                  indica inflação mais espalhada; abaixo de 50% indica pressão concentrada em poucos
                  itens.
                </InfoTip>
              </div>
              <p className="mb-3 text-xs text-stone-500">
                Percentual de subitens (nível 4) com variação mensal positiva (referência: 50%).
              </p>
              <EChartBox option={diffusionOption} height={290} />
            </section>

            <section className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
              <div className="mb-1 flex items-center gap-2">
                <Layers className="h-4 w-4 text-[#0F5C58]" />
                <h3 className="font-editorial text-base font-semibold text-stone-900">
                  Decomposição Econométrica em Forma Reduzida (OLS+HAC — Brasil)
                </h3>
                <InfoTip title="OLS+HAC vs. Identidade Contábil" align="right">
                  Regressão linear com erros-padrão Newey-West (<strong>HAC</strong>, robustos a
                  heterocedasticidade e autocorrelação). É uma associação estatística descritiva
                  para fatores macro (câmbio, commodities, energia) — não é identificação causal
                  SVAR.
                </InfoTip>
              </div>
              <p className="mb-3 text-xs text-stone-500">
                Regressão empírica em forma reduzida sobre o IPCA Brasil{" "}
                {latestStruct
                  ? `(R² = ${latestStruct.r_squared.toFixed(3).replace(".", ",")})`
                  : ""}
                ; não representa identificação causal SVAR e é distinta da identidade contábil exata
                acima.
              </p>
              <EChartBox option={structuralOption} height={290} />
            </section>
          </div>
        </div>
      )}

      {/* SUB-TAB 3: ARQUITETURA, AGENTES & MCP */}
      {subTab === "architecture" && (
        <ArchitectureShowcase manifest={manifest} technicalBulletin={bulletin} />
      )}
    </div>
  );
}
