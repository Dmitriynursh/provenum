// Путь 20 (0.5.0). Чат дашборда на записанных ответах и настоящей службе: описание → список изменений → согласие → плитки с проверенными числами,
// правка выделенной плитки словами, правка человека, отмена ответа. Модель и сеть не нужны.
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { normalizeNumber } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { addFileAsNewProject, afterAddFile, editTile, openProject } from "./ui.ts";

test.use({ agent: "dash-script.json" });
test("20. чат дашборда: собрать, поправить, отменить", async ({ app, dataDir }) => {
  test.setTimeout(240_000);
  const { page } = app;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  const shot = async (name: string) => { if (process.env.E2E_SHOTS) { await page.waitForTimeout(500); await page.screenshot({ path: join(process.env.E2E_SHOTS, `20-${name}.png`) }); } };
  await page.setViewportSize({ width: 1366, height: 728 });
  const file = join(dataDir, "sales.csv");
  const rows = Array.from({ length: 330 }, (_, i) => ({ region: ["Север", "Юг", "Запад"][i % 3]!, day: `2026-${String((i % 11) + 1).padStart(2, "0")}-${String((i % 27) + 1).padStart(2, "0")}`, amount: 100 + (i % 17) * 10 }));
  writeFileSync(file, "region;day;amount\n" + rows.map((r) => `${r.region};${r.day};${r.amount}`).join("\n"));
  await app.open();
  await addFileAsNewProject(app, "Чат", file);
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Чат");
  const nav = page.getByRole("navigation");
  await nav.getByRole("button", { name: "Новый дашборд" }).click();
  await page.getByLabel("Название", { exact: true }).fill("Продажи");
  await page.getByRole("button", { name: "Создать", exact: true }).click();

  // пустой дашборд: поле посередине, ручная сборка рядом
  await expect(page.getByRole("heading", { name: "Опишите, что хотите видеть" })).toBeVisible();
  await expect(page.getByRole("main").getByRole("button", { name: /^Собрать график/ })).toBeVisible();
  await shot("empty");
  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill("Сделай дашборд по продажам: сумма по месяцам, регионы, сравнение с прошлым годом");
  await field.press("Enter");

  // список: до согласия плиток нет, лишнее снимается
  const card = page.getByRole("group", { name: "Предлагаю изменения" }), tiles = page.locator("section.tile");
  await expect(card).toBeVisible({ timeout: 60_000 });
  await expect(tiles).toHaveCount(0);
  await expect(card.getByRole("checkbox")).toHaveCount(4);
  await shot("plan");
  await card.getByRole("checkbox", { name: /Число строк/ }).uncheck();
  await card.getByRole("button", { name: "Применить" }).click();
  await expect(tiles).toHaveCount(2, { timeout: 60_000 });
  await expect(page.getByText(/Собрал сумму со сравнением/)).toBeVisible({ timeout: 60_000 });
  // период по умолчанию — 12 полных месяцев: неполный ноябрь в него не входит
  const total = rows.filter((r) => r.day < "2026-11-01").reduce((s, r) => s + r.amount, 0);
  await expect.poll(async () => normalizeNumber(await tiles.first().locator("button.n").first().innerText())).toContain(String(total));
  await expect(page.getByRole("tab", { name: "Регионы" })).toBeVisible();
  await shot("built");

  // выделенная плитка: просьба уходит про неё, одно изменение применяется сразу
  const line = tiles.nth(1), form = page.getByRole("form");
  await editTile(page, line);
  await form.getByRole("tab", { name: "Чат" }).click();
  await expect(form.getByText("Про плитку «Сумма по месяцам»")).toBeVisible();
  await form.getByRole("textbox", { name: "Вопрос" }).fill("сделай столбцами");
  await form.getByRole("textbox", { name: "Вопрос" }).press("Enter");
  await expect(form.getByText("Сделал столбцами.")).toBeVisible({ timeout: 60_000 });
  await expect(line.getByRole("listitem", { name: /^янв 2026: 5 460/ })).toBeVisible();
  await shot("tile");

  // человек переименовал плитку; отмена второго ответа возвращает вид, имя остаётся
  await form.getByRole("textbox", { name: "Название плитки" }).fill("Моё имя");
  await form.getByRole("textbox", { name: "Название плитки" }).press("Enter");
  await form.getByRole("button", { name: "Отменить изменения этого ответа" }).last().click();
  await expect(line.getByRole("img", { name: /^График: Линия/ })).toBeVisible({ timeout: 30_000 });
  await expect(line.locator("h2")).toHaveText("Моё имя");

  // три стиля
  for (const [name, style] of [["night", "Ночь"], ["polosa", "Полоса"], ["signal", "Сигнал"]] as const) {
    if (!process.env.E2E_SHOTS) break;
    await nav.getByRole("button", { name: "Настройки" }).click();
    await page.getByRole("radio", { name: new RegExp(`^${style}`) }).click();
    await nav.getByRole("button", { name: "Продажи", exact: true }).first().click();
    if (!(await page.getByRole("textbox", { name: "Вопрос" }).isVisible())) await page.getByRole("button", { name: "Чат", exact: true }).click();
    await shot(`style-${name}`);
    await editTile(page, tiles.nth(1)); await form.getByRole("tab", { name: "График" }).click(); await shot(`kinds-${name}`); await form.getByRole("button", { name: "Закрыть настройку" }).click().catch(() => {});
  }

  // разговор и дашборд переживают перезагрузку окна
  await page.reload();
  await openProject(app, "Чат");
  await nav.getByRole("button", { name: "Продажи", exact: true }).first().click();
  await expect(tiles).toHaveCount(2);
  if (!(await page.getByText("Сделал столбцами.").isVisible())) await page.getByRole("button", { name: "Чат", exact: true }).click();
  await expect(page.getByText("Сделал столбцами.")).toBeVisible();
  expect(errors).toEqual([]);
});
