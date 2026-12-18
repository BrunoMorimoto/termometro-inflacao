import { Flame } from "lucide-react";
import { fmtBrl, fmtBrlSigned, fmtPp } from "../lib/format";
import { InfoTip } from "./InfoTip";

export interface ShockChannelItem {
  key: string;
  label: string;
  weight: number;
  monthlyBrl: number;
}

interface ShockImpactSummary {
  totalMonthlyBrl: number;
  totalAnnualBrl: number;
  totalPp: number;
  channels: ShockChannelItem[];
}

const SHOCK_PRESETS = [
  { id: "gas", label: "Gasolina +15%", fuel: 15, energy: 0, food: 0, rent: 0 },
  { id: "luz", label: "Bandeira Vermelha +12%", fuel: 0, energy: 12, food: 0, rent: 0 },
  { id: "mercado", label: "Supermercado +10%", fuel: 0, energy: 0, food: 10, rent: 0 },
  { id: "aluguel", label: "Reajuste Aluguel +8%", fuel: 0, energy: 0, food: 0, rent: 8 },
] as const;

interface PocketShockSimulatorProps {
  regionName: string;
  activeProfileLabel: string;
  budgetBrl: number;
  fuelShock: number;
  energyShock: number;
  foodShock: number;
  rentShock: number;
  setFuelShock: (v: number) => void;
  setEnergyShock: (v: number) => void;
  setFoodShock: (v: number) => void;
  setRentShock: (v: number) => void;
  shockImpact: ShockImpactSummary;
  embedded?: boolean;
}

export function PocketShockSimulator({
  regionName,
  activeProfileLabel,
  budgetBrl,
  fuelShock,
  energyShock,
  foodShock,
  rentShock,
  setFuelShock,
  setEnergyShock,
  setFoodShock,
  setRentShock,
  shockImpact,
  embedded = false,
}: PocketShockSimulatorProps) {
  const Container = embedded ? "div" : "section";
  return (
    <Container
      id={embedded ? undefined : "sec-simulador"}
      className={
        embedded
          ? ""
          : "scroll-mt-20 rounded-2xl border border-stone-200 bg-white p-5 shadow-xs sm:p-6"
      }
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Flame className="h-4 w-4 text-[#C84B31]" />
            <h3 className="font-editorial text-lg font-semibold text-stone-900">
              Simulador &quot;E se...?&quot; no seu bolso
            </h3>
            <InfoTip title="O que entra nesta simulação?" align="left">
              Mostra o efeito direto do reajuste no seu orçamento conforme o peso de cada conta na
              sua cidade e perfil. Não inclui efeitos indiretos em cascata, como frete encarecendo
              outros produtos.
            </InfoTip>
          </div>
          <p className="mt-0.5 text-xs text-stone-500">
            Teste cenários prontos ou deslize as barras para ver quanto cada alta pesa diretamente
            no orçamento de {fmtBrl(budgetBrl, 0)} em {regionName} ({activeProfileLabel}).
          </p>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {SHOCK_PRESETS.map((presetBtn) => {
            const isActivePreset =
              fuelShock === presetBtn.fuel &&
              energyShock === presetBtn.energy &&
              foodShock === presetBtn.food &&
              rentShock === presetBtn.rent;
            return (
              <button
                key={presetBtn.id}
                type="button"
                aria-pressed={isActivePreset}
                onClick={() => {
                  setFuelShock(presetBtn.fuel);
                  setEnergyShock(presetBtn.energy);
                  setFoodShock(presetBtn.food);
                  setRentShock(presetBtn.rent);
                }}
                className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition focus-visible:ring-2 focus-visible:ring-[#C84B31] focus-visible:outline-none ${
                  isActivePreset
                    ? "border-[#C84B31] bg-[#C84B31] text-white"
                    : "border-stone-200 bg-[#FAF8F5] text-stone-700 hover:border-[#C84B31] hover:bg-orange-50/50 hover:text-[#C84B31]"
                }`}
              >
                {presetBtn.label}
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => {
              setFuelShock(0);
              setEnergyShock(0);
              setFoodShock(0);
              setRentShock(0);
            }}
            className="rounded-lg border border-stone-200 px-2.5 py-1.5 text-xs font-medium text-stone-500 hover:bg-stone-100"
          >
            Zerar
          </button>
        </div>
      </div>

      <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:col-span-7">
          {[
            { label: "Combustíveis e gás", val: fuelShock, set: setFuelShock },
            { label: "Conta de luz residencial", val: energyShock, set: setEnergyShock },
            { label: "Alimentação em casa", val: foodShock, set: setFoodShock },
            { label: "Aluguel e taxas", val: rentShock, set: setRentShock },
          ].map((item) => (
            <div key={item.label} className="rounded-xl bg-[#FAF8F5] p-3.5 ring-1 ring-stone-200/70">
              <div className="flex justify-between text-xs">
                <span className="font-semibold text-stone-800">{item.label}</span>
                <span className="font-mono font-bold text-[#C84B31] tabular-nums">
                  {item.val > 0 ? `+${item.val}%` : `${item.val}%`}
                </span>
              </div>
              <input
                type="range"
                min={-20}
                max={30}
                step={1}
                value={item.val}
                onChange={(e) => item.set(Number(e.target.value))}
                className="editorial-range editorial-range-terracotta mt-2.5 w-full"
              />
            </div>
          ))}
        </div>

        <div className="flex flex-col justify-between rounded-xl bg-stone-900 p-5 text-white lg:col-span-5">
          <div>
            <div className="text-[11px] font-semibold tracking-wider text-stone-400 uppercase">
              Impacto adicional no orçamento
            </div>
            <div className="mt-1 flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-editorial text-3xl font-semibold tabular-nums">
                {fmtBrlSigned(shockImpact.totalMonthlyBrl, 2)}/mês
              </span>
              <span className="text-xs font-semibold text-amber-300 tabular-nums">
                {fmtPp(shockImpact.totalPp)}
              </span>
            </div>
            <div className="mt-1 text-xs text-stone-300 tabular-nums">
              Equivalente a <strong>{fmtBrlSigned(shockImpact.totalAnnualBrl, 0)} por ano</strong>{" "}
              no orçamento de {fmtBrl(budgetBrl, 0)}
            </div>
          </div>

          <div className="mt-4 space-y-1.5 border-t border-white/10 pt-3 text-xs">
            {shockImpact.channels.map((ch) => (
              <div key={ch.key} className="flex justify-between text-stone-300 tabular-nums">
                <span>
                  {ch.label} ({ch.weight.toFixed(1).replace(".", ",")}% peso)
                </span>
                <span className="font-semibold text-white">
                  {fmtBrlSigned(ch.monthlyBrl, 2)}/mês
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </Container>
  );
}
