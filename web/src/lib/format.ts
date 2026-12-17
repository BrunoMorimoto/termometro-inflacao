const MONTHS_SHORT: Record<string, string> = {
  "01": "Jan",
  "02": "Fev",
  "03": "Mar",
  "04": "Abr",
  "05": "Mai",
  "06": "Jun",
  "07": "Jul",
  "08": "Ago",
  "09": "Set",
  "10": "Out",
  "11": "Nov",
  "12": "Dez",
};

const MONTHS_LONG: Record<string, string> = {
  "01": "janeiro",
  "02": "fevereiro",
  "03": "março",
  "04": "abril",
  "05": "maio",
  "06": "junho",
  "07": "julho",
  "08": "agosto",
  "09": "setembro",
  "10": "outubro",
  "11": "novembro",
  "12": "dezembro",
};

export function formatMonthShort(ym: string | null | undefined): string {
  if (!ym) return "—";
  const hasLiveStar = ym.endsWith("*");
  const clean = hasLiveStar ? ym.slice(0, -1) : ym;
  const parts = clean.split("-");
  if (parts.length !== 2 || !MONTHS_SHORT[parts[1]]) return ym;
  return `${MONTHS_SHORT[parts[1]]}/${parts[0].slice(2)}${hasLiveStar ? "*" : ""}`;
}

export function formatMonthMedium(ym: string | null | undefined): string {
  if (!ym) return "—";
  const hasLiveStar = ym.endsWith("*");
  const clean = hasLiveStar ? ym.slice(0, -1) : ym;
  const parts = clean.split("-");
  if (parts.length !== 2 || !MONTHS_SHORT[parts[1]]) return ym;
  return `${MONTHS_SHORT[parts[1]]}/${parts[0]}${hasLiveStar ? "*" : ""}`;
}

export function formatMonthLong(ym: string | null | undefined): string {
  if (!ym) return "—";
  const clean = ym.endsWith("*") ? ym.slice(0, -1) : ym;
  const parts = clean.split("-");
  if (parts.length !== 2 || !MONTHS_LONG[parts[1]]) return ym;
  return `${MONTHS_LONG[parts[1]]} de ${parts[0]}`;
}

export function formatDatePtBr(isoDate: string | null | undefined): string {
  if (!isoDate) return "—";
  const parts = isoDate.split("-");
  if (parts.length !== 3) return isoDate;
  return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

export function cleanIbgeName(raw: string | null | undefined): string {
  if (!raw) return "—";
  return raw.replace(/^\d+\.\s*/, "").trim();
}

export function fmtPct(val: number | null | undefined, digits = 2, signed = false): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const sign = signed && val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits).replace(".", ",")}%`;
}

export function fmtPp(val: number | null | undefined, digits = 2, signed = true): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const sign = signed && val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits).replace(".", ",")} p.p.`;
}

export function fmtBrl(val: number | null | undefined, fractionDigits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return val.toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  });
}

export function fmtBrlSigned(val: number | null | undefined, fractionDigits = 0): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const formatted = Math.abs(val).toLocaleString("pt-BR", {
    style: "currency",
    currency: "BRL",
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  });
  if (val > 0.004) return `+${formatted}`;
  if (val < -0.004) return `-${formatted}`;
  return formatted;
}

export function parseBrlInput(raw: string): number | null {
  const cleaned = raw.replace(/[^\d.,]/g, "").trim();
  if (!cleaned) return null;
  let normalized = cleaned;
  if (cleaned.includes(",")) {
    normalized = cleaned.replace(/\./g, "").replace(",", ".");
  } else {
    const dotCount = (cleaned.match(/\./g) ?? []).length;
    if (dotCount > 1 || (dotCount === 1 && /\.\d{3}$/.test(cleaned))) {
      normalized = cleaned.replace(/\./g, "");
    }
  }
  const num = Number(normalized);
  if (!Number.isFinite(num) || num <= 0) return null;
  return num;
}

export function formatBrlInput(val: number): string {
  if (!Number.isFinite(val) || val <= 0) return "";
  return Math.round(val).toLocaleString("pt-BR");
}

/**
 * Rebalance unpinned category weights so the dragged group keeps `nextVal` (clamped to
 * remaining room outside `pinnedCodes`) while unpinned groups scale proportionally to fill 100%.
 */
export function rebalanceWeightsLocked(
  current: Record<string, number>,
  changedCode: string,
  nextVal: number,
  allCodes: string[],
  pinnedCodes?: ReadonlySet<string>
): Record<string, number> {
  const fixedCodes = allCodes.filter(
    (code) => code !== changedCode && Boolean(pinnedCodes?.has(code))
  );
  const adjustableOthers = allCodes.filter(
    (code) => code !== changedCode && !pinnedCodes?.has(code)
  );

  const out: Record<string, number> = {};
  let pinnedSum = 0;
  for (const code of fixedCodes) {
    const w = Math.max(0, Number(current[code] ?? 0));
    out[code] = w;
    pinnedSum += w;
  }

  const maxRoom = Math.max(0, 100 - pinnedSum);
  const clamped = Math.max(0, Math.min(maxRoom, Number.isFinite(nextVal) ? nextVal : 0));

  if (adjustableOthers.length === 0) {
    out[changedCode] = maxRoom;
    return out;
  }

  out[changedCode] = clamped;
  const remainingTarget = Math.max(0, maxRoom - clamped);
  const currentOthersSum = adjustableOthers.reduce(
    (acc, code) => acc + Math.max(0, Number(current[code] ?? 0)),
    0
  );

  if (currentOthersSum <= 1e-9) {
    const share = remainingTarget / adjustableOthers.length;
    for (const code of adjustableOthers) out[code] = share;
    return out;
  }

  for (const code of adjustableOthers) {
    const w = Math.max(0, Number(current[code] ?? 0));
    out[code] = (w / currentOthersSum) * remainingTarget;
  }
  return out;
}
