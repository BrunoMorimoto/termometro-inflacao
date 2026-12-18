import { beforeEach, describe, expect, it, vi } from "vitest";
import type { RegionRow } from "../duckdb";
import type { AgentContextSnapshot } from "../agentTools";

const { mockQueryRows } = vi.hoisted(() => ({
  mockQueryRows: vi.fn(),
}));

vi.mock("../duckdb", () => ({
  queryRows: mockQueryRows,
}));

import { routeAndAnswerQuestion } from "../agentTools";

const REGIONS: RegionRow[] = [
  {
    region_code: "1",
    region_name: "Brasil",
    region_level: "N1",
    ibge_area_type: "brazil_headline",
    uf_code: "BR",
    is_headline_brazil: true,
  },
  {
    region_code: "3501",
    region_name: "São Paulo - SP",
    region_level: "N7",
    ibge_area_type: "metropolitan_area",
    uf_code: "SP",
    is_headline_brazil: false,
  },
  {
    region_code: "3301",
    region_name: "Rio de Janeiro - RJ",
    region_level: "N7",
    ibge_area_type: "metropolitan_area",
    uf_code: "RJ",
    is_headline_brazil: false,
  },
];

function makeContext(): AgentContextSnapshot {
  return {
    regions: REGIONS,
    region: REGIONS[1],
    profileLabel: "Baixa Renda",
    isCustomWeights: false,
    activeWeights: {
      "7170": 29.0,
      "7445": 20.5,
      "7486": 4.5,
      "7558": 5.0,
      "7625": 14.5,
      "7660": 11.5,
      "7712": 7.5,
      "7766": 3.0,
      "7786": 4.5,
    },
    budgetBrl: 4500,
    horizonMonths: 12,
    latestOfficialWeights: {
      "7170": 21.0,
      "7445": 15.0,
      "7625": 20.0,
    },
    latestShockItemWeights: {
      "7656": 6.0,
      "7480": 1.0,
      "7484": 4.0,
      "7171": 14.0,
      "7447": 5.0,
    },
    bulletins: [],
    personalStats: {
      cumPersonal: 5.2,
      cumRegional: 4.8,
      cumBrazil: 4.6,
      deltaRegionalPp: 0.4,
      deltaBrazilPp: 0.6,
      budgetImpactBrl: 234,
      replacementNeededBrl: 4734,
      latestMonth: "2026-11",
      topDrivers: [
        {
          label: "Alimentação",
          contribPp: 2.1,
          monthlyBrl: 94.5,
          cumPct: 7.2,
          weight: 29.0,
        },
        {
          label: "Habitação",
          contribPp: 1.1,
          monthlyBrl: 49.5,
          cumPct: 5.3,
          weight: 20.5,
        },
      ],
      reliefDrivers: [
        {
          label: "Transportes",
          contribPp: -0.2,
          monthlyBrl: -9.0,
          cumPct: -1.3,
          weight: 14.5,
        },
      ],
    },
  };
}

describe("routeAndAnswerQuestion (DuckDB-WASM Agent Router)", () => {
  beforeEach(() => {
    mockQueryRows.mockReset();
  });

  it("compares two cities when mentioned in the question", async () => {
    mockQueryRows
      .mockResolvedValueOnce([
        { ref_month: "2026-11", region_code: "3501", item_code: "7169", monthly_pct: 0.4, weight_pct: 100 },
        { ref_month: "2026-11", region_code: "3501", item_code: "7170", monthly_pct: 1.2, weight_pct: 22 },
        { ref_month: "2026-11", region_code: "3301", item_code: "7169", monthly_pct: 0.2, weight_pct: 100 },
        { ref_month: "2026-11", region_code: "3301", item_code: "7170", monthly_pct: 0.6, weight_pct: 22 },
      ])
      .mockResolvedValueOnce([
        { region_code: "3501", ref_month: "2026-11", gap_12m_pp: 0.35 },
        { region_code: "3301", ref_month: "2026-11", gap_12m_pp: 0.15 },
      ]);

    const res = await routeAndAnswerQuestion(
      "Compare São Paulo com Rio de Janeiro",
      makeContext()
    );
    expect(res.toolCalls).toHaveLength(1);
    expect(res.toolCalls[0].toolName).toBe("compare_regions_tool");
    expect(res.answerMd).toContain("São Paulo - SP");
    expect(res.answerMd).toContain("Rio de Janeiro - RJ");
    expect(res.answerMd).toContain("+0,20 p.p.");
  });

  it("computes multi-year seasonality for education in February", async () => {
    mockQueryRows.mockResolvedValueOnce([
      { ref_month: "2024-02", monthly_pct: 5.0 },
      { ref_month: "2025-02", monthly_pct: 4.0 },
      { ref_month: "2025-03", monthly_pct: 0.1 },
      { ref_month: "2025-04", monthly_pct: 0.3 },
    ]);

    const res = await routeAndAnswerQuestion(
      "Por que educação sobe tanto em fevereiro?",
      makeContext()
    );
    expect(res.toolCalls).toHaveLength(1);
    expect(res.toolCalls[0].toolName).toBe("analyze_seasonality_tool");
    expect(res.answerMd).toContain("Educação");
    expect(res.answerMd).toContain("+4,50%");
    expect(res.answerMd).toContain("+0,20%");
  });

  it("computes direct counterfactual BRL shock accurately for citizen and technical audiences", async () => {
    const citizenRes = await routeAndAnswerQuestion(
      "E se a gasolina subir 15% e a luz subir 12%?",
      makeContext(),
      "citizen"
    );
    expect(citizenRes.toolCalls).toHaveLength(1);
    expect(citizenRes.toolCalls[0].toolName).toBe("simulate_pocket_shock_tool");
    expect(citizenRes.answerMd).toContain("impacto direto");
    expect(citizenRes.answerMd).not.toContain("1ª ordem");
    expect(citizenRes.answerMd).toContain("Combustíveis e gás");
    expect(citizenRes.answerMd).toContain("Energia elétrica");

    const techRes = await routeAndAnswerQuestion(
      "E se a gasolina subir 15% e a luz subir 12%?",
      makeContext(),
      "technical"
    );
    expect(techRes.answerMd).toContain("1ª ordem");
    expect(mockQueryRows).not.toHaveBeenCalled();
  });

  it("uses regional forecast for selected city in plain Portuguese for citizen and model metrics for technical", async () => {
    const mockNowcastQueries = () => {
      mockQueryRows
        .mockResolvedValueOnce([
          {
            target_ref_month: "2026-12",
            as_of_date: "2026-12-16",
            point_forecast_pct: 0.78,
            lower_80_pct: 0.67,
            upper_80_pct: 0.89,
            lower_95_pct: 0.6,
            upper_95_pct: 0.96,
            focus_median_pct: 0.7,
          },
        ])
        .mockResolvedValueOnce([
          { group_name: "1.Alimentação e bebidas", reconciled_contrib_pp: 0.35, implied_monthly_pct: 1.6 },
        ])
        .mockResolvedValueOnce([
          { model_name: "hierarchical_mintrace", rmse_pp: 0.118, skill_vs_focus_pct: 3.94, coverage_80_pct: 81.0 },
        ])
        .mockResolvedValueOnce([
          {
            target_ref_month: "2026-12",
            region_code: "3501",
            region_name: "São Paulo - SP",
            uf_code: "SP",
            has_ipca15: true,
            methodology_tier: "regional_ipca15_anp",
            point_forecast_pct: 0.8,
            lower_80_pct: 0.56,
            upper_80_pct: 1.04,
            lower_95_pct: 0.44,
            upper_95_pct: 1.16,
          },
        ]);
    };

    mockNowcastQueries();
    const citizenRes = await routeAndAnswerQuestion(
      "Qual a previsão de inflação para o próximo mês?",
      makeContext(),
      "citizen"
    );
    expect(citizenRes.answerMd).toContain("São Paulo - SP");
    expect(citizenRes.answerMd).toContain("0,80%");
    expect(citizenRes.answerMd).not.toContain("U-MIDAS");
    expect(citizenRes.answerMd).not.toContain("MinTrace");
    expect(citizenRes.answerMd).not.toContain("RMSE");
    expect(citizenRes.answerMd).not.toContain("ragged-edge");

    mockNowcastQueries();
    const techRes = await routeAndAnswerQuestion(
      "Qual a previsão de inflação para o próximo mês?",
      makeContext(),
      "technical"
    );
    expect(techRes.answerMd).toContain("São Paulo - SP");
    expect(techRes.answerMd).toContain("0,80%");
    expect(techRes.answerMd).toContain("MinTrace");
    expect(techRes.answerMd).toContain("RMSE");
  });

  it("explains personal inflation using pocket summary + regional decomposition", async () => {
    mockQueryRows
      .mockResolvedValueOnce([{ ref_month: "2026-11" }])
      .mockResolvedValueOnce([
        { ref_month: "2026-11", item_name: "1101.Cereais", weight_pct: 2.0, monthly_pct: 3.5, contribution_pp: 0.07, monitorado_flag: false },
      ])
      .mockResolvedValueOnce([]);

    const res = await routeAndAnswerQuestion(
      "Por que minha inflação deu diferente do IPCA?",
      makeContext()
    );
    expect(res.toolCalls.map((t) => t.toolName)).toEqual([
      "calculate_personal_inflation_tool",
      "get_shock_decomposition_tool",
    ]);
    expect(res.answerMd).toContain("5,20%");
    expect(res.answerMd).toMatch(/R\$\s4\.734/);
  });

  it("returns explicit honest fallback for out-of-scope open questions", async () => {
    const citizenRes = await routeAndAnswerQuestion("Qual é a capital da França?", makeContext(), "citizen");
    expect(citizenRes.toolCalls).toHaveLength(0);
    expect(citizenRes.answerMd).toContain("modo gratuito");
    expect(citizenRes.answerMd).toContain("chave do Gemini");
    expect(citizenRes.answerMd).not.toContain("LLM BYOK");

    const techRes = await routeAndAnswerQuestion("Qual é a capital da França?", makeContext(), "technical");
    expect(techRes.answerMd).toContain("modo gratuito local");
    expect(techRes.answerMd).toContain("LLM BYOK");
  });
});
