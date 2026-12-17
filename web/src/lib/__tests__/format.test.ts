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
  rebalanceWeightsLocked,
} from "../format";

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
});
