import { fmtBrl, fmtBrlSigned, fmtPct, fmtPp } from "./format";

export interface ShareCardPayload {
  regionName: string;
  profileLabel: string;
  horizonMonths: number;
  cumPersonalPct: number;
  cumOfficialPct: number;
  deltaPp: number;
  budgetBrl: number;
  monthlyImpactBrl: number;
  topDriverLabel: string;
  topDriverBrl: number;
  shareUrl: string;
}

export function buildShareSummaryText(payload: ShareCardPayload): string {
  const deltaPhrase =
    Math.abs(payload.deltaPp) < 0.05
      ? `em linha com o IPCA de ${payload.regionName}`
      : `${fmtPp(payload.deltaPp)} vs. IPCA de ${payload.regionName} (${fmtPct(payload.cumOfficialPct)})`;

  return [
    `Termômetro Real da Inflação · ${payload.regionName} (${payload.horizonMonths}m)`,
    `Perfil: ${payload.profileLabel} | Orçamento: ${fmtBrl(payload.budgetBrl, 0)}/mês`,
    `• Inflação da minha cesta: ${fmtPct(payload.cumPersonalPct)} (${deltaPhrase})`,
    `• Impacto no bolso: ${fmtBrlSigned(payload.monthlyImpactBrl, 0)}/mês (maior vilão: ${payload.topDriverLabel}, ${fmtBrlSigned(payload.topDriverBrl, 0)}/mês)`,
    `Simule a sua: ${payload.shareUrl}`,
  ].join("\n");
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
  ctx.closePath();
}

export function downloadShareCardPng(payload: ShareCardPayload): void {
  const canvas = document.createElement("canvas");
  canvas.width = 1200;
  canvas.height = 630;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  // Ivory editorial background
  ctx.fillStyle = "#FAF8F5";
  ctx.fillRect(0, 0, 1200, 630);

  // Top accent bar
  ctx.fillStyle = "#0B3B3A";
  ctx.fillRect(0, 0, 1200, 14);

  // Brand mark + Header
  ctx.fillStyle = "#0B3B3A";
  drawRoundedRect(ctx, 64, 52, 54, 54, 14);
  ctx.fill();
  ctx.fillStyle = "#FFFFFF";
  ctx.font = "700 22px Georgia, serif";
  ctx.fillText("TI", 79, 87);

  ctx.fillStyle = "#0F5C58";
  ctx.font = "700 14px system-ui, sans-serif";
  ctx.fillText(
    `TERMÔMETRO REAL DA INFLAÇÃO · ${payload.regionName.toUpperCase()} · ${payload.horizonMonths} MESES`,
    136,
    74
  );
  ctx.fillStyle = "#57534E";
  ctx.font = "500 16px system-ui, sans-serif";
  ctx.fillText(
    `Perfil: ${payload.profileLabel} · Orçamento base ${fmtBrl(payload.budgetBrl, 0)}/mês`,
    136,
    100
  );

  // Left main verdict dark teal card
  ctx.fillStyle = "#0B3B3A";
  drawRoundedRect(ctx, 64, 136, 480, 390, 24);
  ctx.fill();

  ctx.fillStyle = "rgba(204, 251, 241, 0.8)";
  ctx.font = "600 15px system-ui, sans-serif";
  ctx.fillText(`INFLAÇÃO DA MINHA CESTA (${payload.horizonMonths}M)`, 98, 186);

  ctx.fillStyle = "#FFFFFF";
  ctx.font = "700 84px Georgia, serif";
  ctx.fillText(fmtPct(payload.cumPersonalPct), 98, 286);

  // Delta pill
  const above = payload.deltaPp >= 0;
  ctx.fillStyle = above ? "rgba(252, 211, 77, 0.18)" : "rgba(110, 231, 183, 0.18)";
  drawRoundedRect(ctx, 98, 314, 380, 40, 20);
  ctx.fill();
  ctx.fillStyle = above ? "#FEF3C7" : "#D1FAE5";
  ctx.font = "600 16px system-ui, sans-serif";
  ctx.fillText(
    `${fmtPp(payload.deltaPp)} vs. IPCA (${fmtPct(payload.cumOfficialPct)})`,
    118,
    340
  );

  ctx.fillStyle = "rgba(255, 255, 255, 0.16)";
  ctx.fillRect(98, 392, 410, 1);

  ctx.fillStyle = "rgba(204, 251, 241, 0.72)";
  ctx.font = "500 15px system-ui, sans-serif";
  ctx.fillText(`IPCA Oficial (${payload.regionName})`, 98, 434);
  ctx.fillText("Impacto mensal no bolso", 320, 434);

  ctx.fillStyle = "#FFFFFF";
  ctx.font = "700 28px Georgia, serif";
  ctx.fillText(fmtPct(payload.cumOfficialPct), 98, 474);
  ctx.fillStyle = "#FCD34D";
  ctx.fillText(`${fmtBrlSigned(payload.monthlyImpactBrl, 0)}/mês`, 320, 474);

  // Right white summary cards
  ctx.fillStyle = "#FFFFFF";
  ctx.strokeStyle = "#E7E5E4";
  ctx.lineWidth = 2;
  drawRoundedRect(ctx, 572, 136, 564, 182, 22);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#0F5C58";
  ctx.font = "700 14px system-ui, sans-serif";
  ctx.fillText("PODER DE COMPRA TRADUZIDO PARA O SEU BOLSO", 606, 180);

  ctx.fillStyle = "#57534E";
  ctx.font = "500 16px system-ui, sans-serif";
  ctx.fillText("Para manter o padrão hoje você precisa de", 606, 222);

  ctx.fillStyle = "#1C1917";
  ctx.font = "700 44px Georgia, serif";
  ctx.fillText(fmtBrl(payload.budgetBrl + payload.monthlyImpactBrl, 0), 606, 276);

  ctx.fillStyle = "#C84B31";
  ctx.font = "700 24px Georgia, serif";
  ctx.fillText(`${fmtBrlSigned(payload.monthlyImpactBrl, 0)} extra/mês`, 860, 272);

  // Bottom right driver card
  ctx.fillStyle = "#FFFFFF";
  drawRoundedRect(ctx, 572, 344, 564, 182, 22);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#C84B31";
  ctx.font = "700 14px system-ui, sans-serif";
  ctx.fillText("MAIOR PRESSÃO NA SUA CESTA", 606, 388);

  ctx.fillStyle = "#1C1917";
  ctx.font = "700 32px Georgia, serif";
  ctx.fillText(payload.topDriverLabel.slice(0, 32), 606, 442);

  ctx.fillStyle = "#57534E";
  ctx.font = "600 20px system-ui, sans-serif";
  ctx.fillText(`Impacto estimado: ${fmtBrlSigned(payload.topDriverBrl, 0)}/mês`, 606, 484);

  // Footer
  ctx.fillStyle = "#0F5C58";
  ctx.font = "700 16px system-ui, sans-serif";
  ctx.fillText("https://brunomorimoto.github.io/termometro-inflacao/", 64, 580);
  ctx.fillStyle = "#78716C";
  ctx.font = "500 15px system-ui, sans-serif";
  ctx.textAlign = "right";
  ctx.fillText("Dados oficiais IBGE / BCB / ANP · Analytics DuckDB-WASM", 1136, 580);

  const link = document.createElement("a");
  link.href = canvas.toDataURL("image/png");
  link.download = `termometro-inflacao-${payload.regionName.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.png`;
  link.click();
}
