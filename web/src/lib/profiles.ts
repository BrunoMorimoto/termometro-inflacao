export { fmtBrl, fmtPct, fmtPp } from "./format";

export interface GroupMeta {
  code: string;
  label: string;
  shortLabel: string;
}

export const IPCA_GROUPS: GroupMeta[] = [
  { code: "7170", label: "Alimentação e bebidas", shortLabel: "Alimentação" },
  { code: "7445", label: "Habitação", shortLabel: "Habitação" },
  { code: "7486", label: "Artigos de residência", shortLabel: "Art. Residência" },
  { code: "7558", label: "Vestuário", shortLabel: "Vestuário" },
  { code: "7625", label: "Transportes", shortLabel: "Transportes" },
  { code: "7660", label: "Saúde e cuidados pessoais", shortLabel: "Saúde" },
  { code: "7712", label: "Despesas pessoais", shortLabel: "Desp. Pessoais" },
  { code: "7766", label: "Educação", shortLabel: "Educação" },
  { code: "7786", label: "Comunicação", shortLabel: "Comunicação" },
];

export type ProfileIconKey =
  | "scale"
  | "wallet"
  | "briefcase"
  | "building"
  | "users"
  | "sparkles";

export interface HouseholdProfilePreset {
  id: string;
  label: string;
  shortLabel: string;
  tagline: string;
  description: string;
  iconKey: ProfileIconKey;
  topCategories: string[];
  weights: Record<string, number> | null;
}

export const HOUSEHOLD_PROFILES: HouseholdProfilePreset[] = [
  {
    id: "low_income_pof",
    label: "Baixa Renda (POF até ~3 SM)",
    shortLabel: "Baixa Renda",
    tagline: "Foco no essencial",
    description: "Quase metade do orçamento vai para comida em casa, aluguel e luz.",
    iconKey: "wallet",
    topCategories: ["Alimentação 29%", "Habitação 21%"],
    weights: {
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
  },
  {
    id: "middle_income_pof",
    label: "Renda Média Urbana",
    shortLabel: "Renda Média",
    tagline: "Consumo equilibrado",
    description: "Peso balanceado entre transporte, alimentação, moradia e saúde.",
    iconKey: "briefcase",
    topCategories: ["Transportes 21%", "Alimentação 21%"],
    weights: {
      "7170": 21.0,
      "7445": 15.5,
      "7486": 4.0,
      "7558": 4.5,
      "7625": 21.0,
      "7660": 13.5,
      "7712": 10.0,
      "7766": 5.5,
      "7786": 5.0,
    },
  },
  {
    id: "urban_renter_commuter",
    label: "Inquilino Urbano + Transporte",
    shortLabel: "Aluguel + Carro/Bus",
    tagline: "Moradia e deslocamento",
    description: "Metade do gasto concentrado em aluguel, energia e combustível/passagem.",
    iconKey: "building",
    topCategories: ["Habitação 25%", "Transportes 25%"],
    weights: {
      "7170": 18.0,
      "7445": 25.0,
      "7486": 3.5,
      "7558": 4.0,
      "7625": 25.0,
      "7660": 9.5,
      "7712": 7.5,
      "7766": 3.0,
      "7786": 4.5,
    },
  },
  {
    id: "family_with_kids",
    label: "Família com Filhos",
    shortLabel: "Família + Escola",
    tagline: "Mercado, saúde e escola",
    description: "Pesos maiores em supermercado, mensalidade escolar, saúde e vestuário.",
    iconKey: "users",
    topCategories: ["Alimentação 25%", "Saúde 14%", "Educação 9%"],
    weights: {
      "7170": 24.5,
      "7445": 16.0,
      "7486": 4.0,
      "7558": 5.5,
      "7625": 16.5,
      "7660": 14.0,
      "7712": 6.5,
      "7766": 9.0,
      "7786": 4.0,
    },
  },
  {
    id: "high_income_pof",
    label: "Alta Renda",
    shortLabel: "Alta Renda",
    tagline: "Serviços e educação",
    description: "Menor peso em comida básica; maior exposição a serviços, viagens e saúde.",
    iconKey: "sparkles",
    topCategories: ["Transportes 25%", "Saúde 14%", "Educação 9%"],
    weights: {
      "7170": 13.5,
      "7445": 13.0,
      "7486": 3.5,
      "7558": 4.5,
      "7625": 24.5,
      "7660": 14.0,
      "7712": 13.5,
      "7766": 9.0,
      "7786": 4.5,
    },
  },
  {
    id: "official_ipca",
    label: "IPCA Oficial (Média IBGE)",
    shortLabel: "Média Oficial IBGE",
    tagline: "Cesta padrão da cidade",
    description: "Pesos oficiais publicados pelo IBGE para a área selecionada.",
    iconKey: "scale",
    topCategories: ["Pesos mensais oficiais IBGE"],
    weights: null,
  },
];

export type LayerMode = "citizen" | "technical";

export interface UrlAppState {
  layer: LayerMode;
  regionCode: string;
  profileId: string;
  budgetBrl: number;
  horizonMonths: number;
  customWeights: Record<string, number> | null;
}

export function normalizeWeights(raw: Record<string, number>): Record<string, number> {
  let total = 0;
  for (const g of IPCA_GROUPS) {
    total += Math.max(0, Number(raw[g.code] ?? 0));
  }
  const out: Record<string, number> = {};
  if (total <= 0) {
    const equal = 100 / IPCA_GROUPS.length;
    for (const g of IPCA_GROUPS) out[g.code] = equal;
    return out;
  }
  for (const g of IPCA_GROUPS) {
    out[g.code] = (Math.max(0, Number(raw[g.code] ?? 0)) / total) * 100;
  }
  return out;
}

export function parseUrlState(): UrlAppState {
  const params = new URLSearchParams(window.location.search);
  const layer = params.get("layer") === "technical" ? "technical" : "citizen";
  const regionCode = params.get("region") || "1";
  const profileId = params.get("profile") || "low_income_pof";
  const budgetRaw = Number(params.get("budget"));
  const budgetBrl = Number.isFinite(budgetRaw) && budgetRaw > 0 ? budgetRaw : 4500;
  const horizonRaw = Number(params.get("horizon"));
  const horizonMonths = [3, 6, 12, 24].includes(horizonRaw) ? horizonRaw : 12;

  let customWeights: Record<string, number> | null = null;
  const wStr = params.get("weights");
  if (wStr) {
    const parsed: Record<string, number> = {};
    for (const part of wStr.split(",")) {
      const [code, val] = part.split(":");
      if (code && val !== undefined && IPCA_GROUPS.some((g) => g.code === code)) {
        const num = Number(val);
        if (Number.isFinite(num) && num >= 0) parsed[code] = num;
      }
    }
    if (Object.keys(parsed).length > 0) {
      customWeights = normalizeWeights(parsed);
    }
  }

  return { layer, regionCode, profileId, budgetBrl, horizonMonths, customWeights };
}

export function serializeUrlState(state: UrlAppState): string {
  const params = new URLSearchParams();
  params.set("layer", state.layer);
  params.set("region", state.regionCode);
  params.set("profile", state.customWeights ? "custom" : state.profileId);
  params.set("budget", String(Math.round(state.budgetBrl)));
  params.set("horizon", String(state.horizonMonths));
  if (state.customWeights) {
    const encoded = IPCA_GROUPS.map(
      (g) => `${g.code}:${state.customWeights![g.code].toFixed(1)}`
    ).join(",");
    params.set("weights", encoded);
  }
  return `${window.location.pathname}?${params.toString()}`;
}
