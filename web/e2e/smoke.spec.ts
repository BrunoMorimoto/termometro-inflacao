import { expect, test } from "@playwright/test";

test("smoke: DuckDB-WASM boots Citizen (dynamic weights, comparator, regional nowcast), Technical and Agent Assistant cleanly", async ({
  page,
}) => {
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];

  page.on("pageerror", (err) => pageErrors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });

  await page.goto("/");

  // 1. Citizen Layer boots via DuckDB-WASM with live mini-verdict, official weights & comparator
  await expect(page.getByText(/Veredito ao vivo/i)).toBeVisible();
  await expect(page.getByText(/Pesos oficiais IBGE\/POF de Brasil/i)).toBeVisible();
  await expect(page.getByText(/O veredito do seu bolso/i)).toBeVisible();
  await expect(page.getByText(/Compare Brasil com outra cidade IBGE/i)).toBeVisible();
  await expect(page.getByText(/Boletim Mensal Verificado por Agentes/i)).toBeVisible();

  // Switching to São Paulo updates official weights pills (no stale 29% tag) & regional IPCA-15 nowcast
  await page.getByLabel(/Selecionar cidade ou região IBGE/i).selectOption("3501");
  await expect(page.getByText(/Pesos oficiais IBGE\/POF de São Paulo/i)).toBeVisible();
  await expect(page.getByText(/Alimentação 23%/i)).toBeVisible();
  await expect(page.getByText(/Alimentação 29%/i)).toHaveCount(0);
  await expect(page.getByText(/IPCA-15 local \+ ANP SP/i)).toBeVisible();

  const canvases = page.locator("canvas");
  await expect(canvases.first()).toBeVisible();
  const canvasCount = await canvases.count();
  expect(canvasCount).toBeGreaterThanOrEqual(2);
  const firstBox = await canvases.first().boundingBox();
  expect(firstBox).not.toBeNull();
  expect(firstBox!.width).toBeGreaterThan(100);
  expect(firstBox!.height).toBeGreaterThan(100);

  // 2. Lazy-load Technical Layer, inspect national DM/Winkler + 16-area Regional Nowcast table
  await page.getByRole("tab", { name: /Técnico · Portfólio/i }).click();
  await expect(page.getByText(/Leaderboard Out-of-Time \(Expansivo\)/i)).toBeVisible();
  const leaderboardTable = page.getByRole("table").first();
  await expect(leaderboardTable.getByRole("columnheader", { name: /Winkler 80%/i })).toBeVisible();
  await expect(leaderboardTable.getByRole("columnheader", { name: /DM p-valor/i })).toBeVisible();
  await expect(page.getByText(/Nowcasting Regional \(16 Áreas IBGE\)/i)).toBeVisible();
  const regionalTable = page.getByRole("table").nth(1);
  await expect(regionalTable.getByRole("columnheader", { name: /Winkler 80%/i })).toBeVisible();
  await expect(regionalTable.getByRole("columnheader", { name: /Skill vs\. BR/i })).toBeVisible();

  await page.getByRole("button", { name: /Entender métricas/i }).click();
  await expect(page.getByText(/Winkler Score \(80%\)/i)).toBeVisible();

  await page.getByRole("button", { name: /U-MIDAS Ridge \(Direto\)/i }).click();
  await expect(page.locator("select").last()).toHaveValue("umidas_ridge");

  // 3. Lazy-load contextual Agent Assistant Drawer, run SQL tool call & test clear chat
  await page.getByRole("button", { name: /Pergunte aos Dados/i }).click();
  await expect(page.getByText(/Pergunte ao Termômetro/i)).toBeVisible();
  await page.getByRole("button", { name: /Qual a previsão de inflação para o próximo mês\?/i }).click();
  await expect(page.getByText(/tool\(s\) executada\(s\) no DuckDB-WASM/i)).toBeVisible();

  await page.getByRole("button", { name: /Limpar conversa/i }).click();
  await expect(page.getByText(/tool\(s\) executada\(s\) no DuckDB-WASM/i)).toHaveCount(0);
  await page.keyboard.press("Escape");

  // 4. Mobile viewport sanity check on Technical Layer cards
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(page.getByText(/Nowcasting Regional \(16 Áreas IBGE\)/i)).toBeVisible();
  await expect(page.getByText(/Leaderboard Out-of-Time \(Expansivo\)/i)).toBeVisible();

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join("; ")}`).toEqual([]);
  expect(consoleErrors, `Console errors: ${consoleErrors.join("; ")}`).toEqual([]);
});
