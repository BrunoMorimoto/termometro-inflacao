import { describe, expect, it } from "vitest";
import {
  cleanIbgeName,
  fmtBrl,
  fmtBrlSigned,
  fmtPct,
  fmtPp,
  formatDatePtBr,
  formatMonthLong,
  formatMonthMedium,
  formatMonthShort,
  formatBrlInput,
  parseBrlInput,
  rebalanceWeightsLocked,
} from "../format";
import { buildShareSummaryText } from "../shareCard";

describe("pt-BR formatters & IBGE cleanup", () => {
  it("formats calendar months cleanly with live suffix support", () => {
    expect(formatMonthShort("2026-11")).toBe("Nov/26");
    expect(formatMonthShort("2026-12*")).toBe("Dez/26*");
    expect(formatMonthMedium("2026-11")).toBe("Nov/2026");
    expect(formatMonthLong("2026-11")).toBe("novembro de 2026");
    expect(formatDatePtBr("2026-12-16")).toBe("16/12/2026");
  });

  it("strips leading IBGE numeric prefixes", () => {
    expect(cleanIbgeName("1.Alimentação e bebidas")).toBe("Alimentação e bebidas");
    expect(cleanIbgeName("5104.Combustíveis (veículos)")).toBe("Combustíveis (veículos)");
    expect(cleanIbgeName("Índice geral")).toBe("Índice geral");
  });

  it("formats percentages, p.p., and BRL values consistently", () => {
    expect(fmtPct(4.82)).toBe("4,82%");
    expect(fmtPct(0.36, 2, true)).toBe("+0,36%");
    expect(fmtPp(-0.074, 2)).toBe("-0,07 p.p.");
    expect(fmtBrl(1234.5, 2)).toContain("1.234,50");
    expect(fmtBrlSigned(226, 0)).toContain("+R$");
    expect(fmtBrlSigned(-42, 0)).toContain("-R$");
  });
});

describe("rebalanceWeightsLocked", () => {
  const codes = ["7170", "7445", "7486", "7558", "7625", "7660", "7712", "7766", "7786"];

  it("keeps dragged weight pinned and rescales remaining groups to sum 100%", () => {
    const start: Record<string, number> = {
      "7170": 20,
      "7445": 20,
      "7486": 10,
      "7558": 10,
      "7625": 15,
      "7660": 10,
      "7712": 5,
      "7766": 5,
      "7786": 5,
    };

    const next = rebalanceWeightsLocked(start, "7170", 40, codes);
    expect(next["7170"]).toBe(40);
    const total = Object.values(next).reduce((a, b) => a + b, 0);
    expect(total).toBeCloseTo(100, 6);
    // Remaining weights had sum 80, rescaled to 60 -> factor 0.75
    expect(next["7445"]).toBeCloseTo(15, 6);
  });

  it("handles edge case where all other weights are 0", () => {
    const zeroed: Record<string, number> = Object.fromEntries(codes.map((c) => [c, 0]));
    zeroed["7170"] = 100;
    const next = rebalanceWeightsLocked(zeroed, "7170", 20, codes);
    expect(next["7170"]).toBe(20);
    expect(next["7445"]).toBeCloseTo(10, 6);
    const total = Object.values(next).reduce((a, b) => a + b, 0);
    expect(total).toBeCloseTo(100, 6);
  });

  it("keeps explicitly pinned groups untouched while scaling remaining groups", () => {
    const start: Record<string, number> = {
      "7170": 30,
      "7445": 20,
      "7486": 10,
      "7558": 10,
      "7625": 10,
      "7660": 5,
      "7712": 5,
      "7766": 5,
      "7786": 5,
    };
    const pinned = new Set(["7445"]);
    const next = rebalanceWeightsLocked(start, "7170", 40, codes, pinned);
    expect(next["7445"]).toBe(20);
    expect(next["7170"]).toBe(40);
    const total = Object.values(next).reduce((a, b) => a + b, 0);
    expect(total).toBeCloseTo(100, 6);
    // Remaining sum without 7170 (40) and pinned 7445 (20) is 40 (down from 50 -> factor 0.8)
    expect(next["7625"]).toBeCloseTo(8, 6);
  });
});

describe("BRL input parser & share summary", () => {
  it("parses and formats pt-BR budget inputs while allowing empty clears", () => {
    expect(parseBrlInput("")).toBeNull();
    expect(parseBrlInput("0")).toBeNull();
    expect(parseBrlInput("4.500")).toBe(4500);
    expect(parseBrlInput("12500")).toBe(12500);
    expect(formatBrlInput(4500)).toContain("4.500");
  });

  it("builds a clean WhatsApp/LinkedIn summary with profile and share link", () => {
    const text = buildShareSummaryText({
      regionName: "São Paulo",
      profileLabel: "Baixa Renda",
      horizonMonths: 12,
      cumPersonalPct: 5.4,
      cumOfficialPct: 5.0,
      deltaPp: 0.4,
      budgetBrl: 4500,
      monthlyImpactBrl: 243,
      topDriverLabel: "Alimentação e bebidas",
      topDriverBrl: 110,
      shareUrl: "https://brunomorimoto.github.io/termometro-inflacao/?region=3501",
    });
    expect(text).toContain("São Paulo");
    expect(text).toContain("5,40%");
    expect(text).toContain("+0,40 p.p.");
    expect(text).toContain("https://brunomorimoto.github.io/termometro-inflacao/?region=3501");
  });
});
