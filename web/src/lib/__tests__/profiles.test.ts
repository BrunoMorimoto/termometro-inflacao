import { describe, expect, it } from "vitest";
import { HOUSEHOLD_PROFILES, IPCA_GROUPS, normalizeWeights } from "../profiles";

describe("household profiles & normalization", () => {
  it("defines 9 canonical IPCA groups and valid fixed profile weight sums", () => {
    expect(IPCA_GROUPS).toHaveLength(9);
    for (const profile of HOUSEHOLD_PROFILES) {
      if (profile.weights) {
        const sum = IPCA_GROUPS.reduce((acc, g) => acc + (profile.weights?.[g.code] ?? 0), 0);
        expect(sum).toBeCloseTo(100, 6);
      }
    }
  });

  it("normalizes arbitrary positive weights to 100% and handles all-zero safely", () => {
    const norm = normalizeWeights({ "7170": 10, "7445": 30 });
    expect(norm["7170"]).toBeCloseTo(25, 6);
    expect(norm["7445"]).toBeCloseTo(75, 6);

    const equal = normalizeWeights({});
    const sumEq = IPCA_GROUPS.reduce((acc, g) => acc + equal[g.code], 0);
    expect(sumEq).toBeCloseTo(100, 6);
    expect(equal["7170"]).toBeCloseTo(100 / 9, 6);
  });
});
