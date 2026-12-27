// Путь 18 (0.5.0). Дашборд собирается без анализа и модели: таблица → что считаем → как разбить → как показать. Страницы, старые числа, файл.
// Суммы сверяются с независимым расчётом по исходным строкам (data.ts).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { grandTotal, money, normalizeNumber, totalsByRegion, writeSalesCsv } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { addFileAsNewProject, addToDash, afterAddFile, editTile, openProject, pickKind } from "./ui.ts";

test("18. плитка собирается на дашборде, страницы, запись и выгрузка", async ({ app, dataDir }) => {
  const { page } = app;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  const shot = async (name: string) => { if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `18-${name}.png`) }); };
  await page.setViewportSize({ width: 1366, height: 728 });
  const file = join(dataDir, "sales.csv");
  writeSalesCsv(file);
  await app.open();
  await addFileAsNewProject(app, "Сборка", file);
  await page.getByRole("radio", { name: "Исключить такие строки" }).check();
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Сборка");
  const nav = page.getByRole("navigation");
  await nav.getByRole("button", { name: "Новый дашборд" }).click();
  await page.getByLabel("Название", { exact: true }).fill("Продажи");
  await page.getByRole("button", { name: "Создать", exact: true }).click();

  // пустая страница предлагает четыре действия, первое — собрать график
  await expect(page.getByRole("heading", { name: "Что показать на странице?" })).toBeVisible();
  await expect(page.getByText(/Чтобы собирать дашборд словами, подключите модель/)).toBeVisible();
  await shot("empty");
  await page.getByRole("main").getByRole("button", { name: /^Собрать график/ }).click();
  await page.getByRole("dialog").getByRole("option", { name: /sales/ }).first().click();
  const form = page.getByRole("form"), tile = page.locator("section.tile");
  await expect(tile).toHaveCount(1, { timeout: 60_000 });
  await expect(form.getByLabel("Что считаем")).toBeVisible({ timeout: 60_000 });
  const what = form.getByLabel("Что считаем").first();
  const sumCol = await what.locator("option", { hasText: "Сумма" }).first().getAttribute("value");
  await what.selectOption(sumCol!);
  // не по времени и без разбивки — одно число; паспорт хранит его полностью
  await form.getByLabel("По времени", { exact: true }).selectOption("");
  await expect(form.getByRole("radio", { name: "Число", exact: true })).toHaveAttribute("aria-checked", "true", { timeout: 30_000 });
  await expect(tile.locator("h2")).toHaveText("Сумма");
  await expect(tile.getByRole("img", { name: "Проверено" }).first()).toBeVisible({ timeout: 30_000 });
  await expect.poll(async () => normalizeNumber(await tile.locator("button.n").first().innerText())).toBe(money(grandTotal()));
  await tile.locator("button.n").first().click();
  await expect.poll(async () => normalizeNumber(await page.getByRole("complementary").innerText())).toContain(money(grandTotal()));
  await editTile(page, tile);
  await shot("number");

  // разбивка по региону: вид подобран сам, причина названа, суммы сходятся
  await form.getByRole("button", { name: "Регион", exact: true }).click();
  await expect(page.getByText(/Вид сменился: Число → Столбцы/)).toBeVisible({ timeout: 30_000 });
  for (const [region, c] of Object.entries(totalsByRegion())) {
    const it = tile.getByRole("listitem", { name: new RegExp(`^${region}:`) });
    await expect(it).toBeVisible({ timeout: 30_000 });
    expect(normalizeNumber((await it.getAttribute("aria-label"))!)).toContain(money(c).replace(/,?0+$/, ""));
  }
  await expect(form.getByRole("radio", { name: "Число", exact: true })).toHaveAttribute("aria-disabled", "true");
  await pickKind(form, "Круг");
  await expect(tile.getByRole("img", { name: /^График: Круг/ })).toBeVisible();
  await pickKind(form, "Столбцы");
  await form.getByRole("tab", { name: "Запрос" }).click();
  await expect(form.getByRole("textbox", { name: "Запрос" })).toHaveValue(/sum\(/i);
  await shot("bars");

  // вторая страница: свой запрос
  await addToDash(page, "Добавить страницу");
  await expect(page.getByRole("tab", { name: "Страница 2" })).toHaveAttribute("aria-selected", "true");
  await page.getByRole("main").getByRole("button", { name: /^Написать запрос/ }).click();
  const dlg = page.getByRole("dialog");
  await dlg.getByLabel("Название плитки").fill("Строк в файле");
  await dlg.getByRole("textbox", { name: "Запрос" }).fill("SELECT count(*) AS n FROM main.sales");
  await dlg.locator("button.pri").click();
  await expect(tile.locator("button.n").first()).toContainText("8", { timeout: 60_000 });
  await expect(form.getByRole("radio", { name: "Число", exact: true })).toHaveAttribute("aria-checked", "true"); // одно число из своего запроса — число, а не таблица
  await shot("page2");

  // всё записано: после нового открытия те же страницы и плитки, в списке анализов нет служебного
  await expect(page.getByText("Сохраняю")).toHaveCount(0);
  await app.open();
  await openProject(app, "Сборка");
  await nav.getByRole("button", { name: "Продажи", exact: true }).click();
  await expect(page.getByRole("tab", { name: "Страница 1" })).toBeVisible();
  await expect(tile.getByRole("listitem", { name: /^Север:/ })).toBeVisible({ timeout: 30_000 });
  await expect(nav.getByText(/Плитки дашборда/)).toHaveCount(0);

  // файл содержит обе страницы
  const out = join(dataDir, "18.html");
  app.answers.save = out;
  await page.getByRole("button", { name: "Выгрузить", exact: true }).click();
  const seen = app.frames.length;
  await page.getByRole("button", { name: "Сохранить файл" }).click();
  await app.nextResult("export.create", seen);
  const html = readFileSync(out, "utf8");
  for (const s of ["Страница 1", "Страница 2", "Строк в файле", 'data-style="signal"']) expect(html).toContain(s);
  expect(errors).toEqual([]);
});
