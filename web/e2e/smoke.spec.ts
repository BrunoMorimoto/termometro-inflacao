import { expect, test } from "@playwright/test";

test("smoke: DuckDB-WASM boots Citizen, Technical (DM/Winkler) and Agent Assistant cleanly", async ({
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

  // 1. Citizen Layer boots via DuckDB-WASM and renders verdict KPIs + Gemini bulletin
  await expect(page.getByText(/O veredito do seu bolso/i)).toBeVisible();
  await expect(page.getByText(/Boletim Mensal Verificado por Agentes/i)).toBeVisible();

  const canvases = page.locator("canvas");
  await expect(canvases.first()).toBeVisible();
  const canvasCount = await canvases.count();
  expect(canvasCount).toBeGreaterThanOrEqual(2);
  const firstBox = await canvases.first().boundingBox();
  expect(firstBox).not.toBeNull();
  expect(firstBox!.width).toBeGreaterThan(100);
  expect(firstBox!.height).toBeGreaterThan(100);

  // 2. Lazy-load Technical Layer & verify Nowcast Fan Chart + Diebold-Mariano / Winkler table
  await page.getByRole("button", { name: /Técnico · Portfólio/i }).click();
  await expect(page.getByText(/Leaderboard Out-of-Time \(Expansivo\)/i)).toBeVisible();
  await expect(page.getByRole("columnheader", { name: /Winkler 80%/i })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: /DM p-valor/i })).toBeVisible();

  // 3. Lazy-load Agent Assistant Drawer and run a deterministic DuckDB-WASM tool call
  await page.getByRole("button", { name: /Pergunte aos Dados/i }).click();
  await expect(page.getByText(/Pergunte ao Termômetro/i)).toBeVisible();
  await page.getByRole("button", { name: /Por que minha inflação deu diferente/i }).click();
  await expect(page.getByText(/tool\(s\) executada\(s\) no DuckDB-WASM/i)).toBeVisible();

  expect(pageErrors, `Uncaught page errors: ${pageErrors.join("; ")}`).toEqual([]);
  expect(consoleErrors, `Console errors: ${consoleErrors.join("; ")}`).toEqual([]);
});
