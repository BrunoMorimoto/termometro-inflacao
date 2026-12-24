import { expect, test } from "@playwright/test";

test("smoke: Citizen layer is jargon-free with InfoTips & 3 tabs, Assistant gives regional forecast, Technical layer intact", async ({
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

  // 1. Citizen Layer boots cleanly with plain Portuguese & ZERO leaked engineering jargon
  await expect(page.getByText(/Resumo do seu bolso/i)).toBeVisible();
  await expect(page.getByText(/O veredito do seu bolso/i)).toBeVisible();
  await expect(page.getByText(/Resumo do Mês/i).first()).toBeVisible();
  await expect(page.getByText(/Números conferidos no IBGE/i)).toBeVisible();
  await expect(page.getByText(/Como verificamos estes dados/i)).toBeVisible();

  // Verify jargon is absent from visible Citizen surface
  await expect(page.getByText(/DuckDB-WASM/i)).toHaveCount(0);
  await expect(page.getByText(/LangGraph/i)).toHaveCount(0);
  await expect(page.getByText(/MinTrace/i)).toHaveCount(0);
  await expect(page.getByText(/U-MIDAS/i)).toHaveCount(0);
  await expect(page.getByText(/POF até ~3 SM/i)).toHaveCount(0);

  // Switching to São Paulo updates dynamic official weights pills & friendly regional preview badge
  await page.getByLabel(/Selecionar cidade ou região IBGE/i).selectOption("3501");
  await expect(page.getByText(/Alimentação 23%/i)).toBeVisible();
  await expect(page.getByText(/Alimentação 29%/i)).toHaveCount(0);
  await expect(page.getByText(/Com prévia local de preços/i)).toBeVisible();

  // 2. InfoTip (?) popover opens on click and closes on Escape
  const firstTip = page.getByRole("button", { name: /Explicar:/i }).first();
  await firstTip.click();
  await expect(page.getByRole("dialog").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);

  // 3. Decluttered 3-tab "Explorar mais" section
  await expect(page.getByRole("heading", { name: /Explorar mais/i })).toBeVisible();
  await expect(page.getByText(/Simulador "E se\.\.\.\?" no seu bolso/i)).toBeVisible();

  await page.getByRole("tab", { name: /Comparar cidades/i }).click();
  await expect(page.getByText(/Compare São Paulo - SP com outra cidade/i)).toBeVisible();

  await page.getByRole("tab", { name: /Evolução no tempo/i }).click();
  const canvases = page.locator("canvas");
  await expect(canvases.first()).toBeVisible();
  expect(await canvases.count()).toBeGreaterThanOrEqual(2);
  const firstBox = await canvases.first().boundingBox();
  expect(firstBox).not.toBeNull();
  expect(firstBox!.width).toBeGreaterThan(100);
  expect(firstBox!.height).toBeGreaterThan(100);

  // 4. Citizen Assistant Drawer matches the live São Paulo regional forecast card in plain language
  const previewCardText = await page.getByText(/nossa prévia estatística aponta/i).innerText();
  const previewPctMatch = previewCardText.match(/aponta (?:alta|queda|variação) de (-?\d+,\d{2}%)/i);
  expect(previewPctMatch, `Expected forecast pct in preview card: ${previewCardText}`).not.toBeNull();
  const liveSpForecastPct = previewPctMatch![1];

  await page.getByRole("button", { name: /Pergunte aos Dados/i }).click();
  await expect(page.getByText(/Pergunte ao Termômetro/i)).toBeVisible();
  await expect(page.getByText(/Respostas diretas com dados oficiais do IBGE/i)).toBeVisible();
  await page.getByRole("button", { name: /Qual a previsão de inflação para o próximo mês\?/i }).click();
  await expect(page.getByText(/Ver fontes consultadas/i)).toBeVisible();
  const drawerText = await page.getByRole("dialog", { name: /Assistente Pergunte aos Dados/i }).innerText();
  expect(drawerText).toContain("São Paulo - SP");
  expect(drawerText).toContain(liveSpForecastPct);
  expect(drawerText).not.toContain("*ragged-edge*");
  expect(drawerText).not.toContain("U-MIDAS");
  expect(drawerText).not.toContain("RMSE");

  await page.getByRole("button", { name: /Limpar conversa/i }).click();
  await expect(page.getByText(/Ver fontes consultadas/i)).toHaveCount(0);
  await page.keyboard.press("Escape");

  // 5. Technical Layer preserves full engineering depth + DM/Winkler + 16-area Regional Nowcast + InfoTips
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

  // 6. Mobile viewport sanity check (Citizen InfoTip clamping + Technical cards)
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(page.getByText(/Nowcasting Regional \(16 Áreas IBGE\)/i)).toBeVisible();
  await expect(page.getByText(/Leaderboard Out-of-Time \(Expansivo\)/i)).toBeVisible();
  const techOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth
  );
  expect(techOverflow, "Horizontal overflow on mobile Technical layer").toBe(true);

  await page.getByRole("tab", { name: /Para Você · Cidadão/i }).click();
  await expect(page.getByText(/Resumo do seu bolso/i)).toBeVisible();
  const mobileTipBtn = page.getByRole("button", { name: /Explicar:/i }).first();
  await mobileTipBtn.scrollIntoViewIfNeeded();
  await mobileTipBtn.click();
  const mobileTipBox = await page.getByRole("dialog").first().boundingBox();
  expect(mobileTipBox).not.toBeNull();
  expect(mobileTipBox!.x).toBeGreaterThanOrEqual(0);
  expect(mobileTipBox!.x + mobileTipBox!.width).toBeLessThanOrEqual(375);
  const citizenOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth
  );
  expect(citizenOverflow, "Horizontal overflow on mobile Citizen layer").toBe(true);
  await page.keyboard.press("Escape");

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join("; ")}`).toEqual([]);
  expect(consoleErrors, `Console errors: ${consoleErrors.join("; ")}`).toEqual([]);
});
