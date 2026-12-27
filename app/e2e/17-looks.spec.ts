// Путь 17 (0.4.0, пункты 6–8, 14, 17, 18). Виды и оформление, которых нет в пути 16: столбцы и линия, воронка, карта, порядок, цель, цвета, формат чисел,
// доля в процентах, раскраска правилом, план ссылкой на шаг. Всё сохраняется в проекте и остаётся после повторного открытия.
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "./fixtures.ts";
import { addFileAsNewProject, afterAddFile, runNewQuery, editTile, pickKind } from "./ui.ts";

test("17. виды графиков и оформление на настоящей службе", async ({ app, dataDir }) => {
  test.setTimeout(420_000);
  app.page.setDefaultTimeout(30_000);
  const { page } = app;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/WebSocket|favicon/.test(m.text())) errors.push(m.text().slice(0, 300)); });
  const shot = async (name: string) => { if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `17-${name}.png`) }); };
  const file = join(dataDir, "sales.csv");
  writeFileSync(file, "region;day;amount\n" + Array.from({ length: 240 }, (_, i) => `${["Север", "Юг", "Запад"][i % 3]};2026-${String((i % 11) + 1).padStart(2, "0")}-${String((i % 27) + 1).padStart(2, "0")};${100 + i}`).join("\n") + "\n");
  await app.open();
  await addFileAsNewProject(app, "Виды", file);
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Виды");
  const nav = page.getByRole("navigation");
  const queries = [
    "SELECT date_trunc('month', day) AS month, sum(amount) AS total, count(*) AS n FROM main.sales GROUP BY 1 ORDER BY 1",
    "SELECT 'Визит' AS stage, 1000 AS people UNION ALL SELECT 'Заявка', 250 UNION ALL SELECT 'Оплата', 100",
    "SELECT 'Казахстан' AS country, 10 AS v UNION ALL SELECT 'Germany', 5 UNION ALL SELECT 'Нарния', 3",
    "SELECT region, sum(amount) AS total FROM main.sales GROUP BY region ORDER BY region",
    "SELECT sum(amount) AS total FROM main.sales",
    "SELECT 50000 AS plan",
    "SELECT 0.125 AS share",
    "SELECT 43.24 AS lat, 76.9 AS lon, 10 AS v UNION ALL SELECT -33.87, 151.2, 5 UNION ALL SELECT 40.7, -74.0, 7",
  ];
  for (let i = 0; i < queries.length; i++) {
    await nav.getByRole("button", { name: "Начало" }).click();
    await runNewQuery(app, queries[i]!);
    await page.getByRole("button", { name: "На дашборд" }).click();
    if (i === 0) {
      await page.getByLabel("Название", { exact: true }).fill("Виды графиков");
      await page.getByRole("button", { name: "Создать", exact: true }).click();
    } else await page.getByRole("dialog", { name: /На какой дашборд/ }).getByRole("button", { name: "Виды графиков" }).click();
    await expect(page.locator("#toasts").getByRole("button", { name: "Открыть" }).last()).toBeVisible();
    if (i === queries.length - 1) await page.locator("#toasts").getByRole("button", { name: "Открыть" }).last().click();
  }
  await expect(page.getByRole("heading", { name: "Виды графиков", exact: true })).toBeVisible();
  const tile = (n: number) => page.locator("section.tile").nth(n);
  const form = page.getByRole("form");
  const NAME: Record<string, string> = {"combo": "Столбцы и линия", "funnel": "Воронка", "map": "Карта", "bar": "Столбцы", "number": "Число"};
  const pick = async (n: number, kind: string) => { await editTile(page, tile(n)); await pickKind(form, NAME[kind]!); };
  const look = () => form.getByRole("tab", { name: "Оформление" }).click();

  // столбцы и линия
  await pick(0, "combo");
  const lines = form.locator(".cf-row").filter({ hasText: "Линией" });
  if (!(await lines.getByRole("checkbox").first().isChecked())) await lines.getByRole("checkbox").first().check();
  await expect(tile(0)).toContainText("Два графика: величины разного масштаба"); // суммы и число строк не на одной оси
  await expect.poll(() => tile(0).locator(".tb").evaluate((e) => e.scrollHeight - e.clientHeight), { message: "причина видна без прокрутки" }).toBeLessThanOrEqual(1);
  // воронка: доля от первого и от предыдущего этапа
  await pick(1, "funnel");
  await expect(tile(1).getByRole("img", { name: /^График: Воронка/ })).toBeVisible();
  // карта: страна по-русски и по-английски, неизвестное место названо
  await pick(2, "map");
  if (!(await form.getByLabel("Страна").inputValue())) await form.getByLabel("Страна").selectOption("country");
  await expect(tile(2)).toContainText("Места не распознаны и не показаны: Нарния", { timeout: 30_000 });
  await expect(tile(2)).not.toContainText("Germany");
  // карта точками: широта и долгота (Алматы, Сидней, Нью-Йорк)
  await pick(7, "map");
  await form.getByLabel("Широта").selectOption("lat");
  await form.getByLabel("Долгота").selectOption("lon");
  await expect(tile(7).getByRole("img", { name: "График: Карта, v" })).toBeVisible(); // величина — v, а не сама широта
  await tile(7).scrollIntoViewIfNeeded();
  await page.waitForTimeout(600);
  await shot("points");
  // столбцы: порядок, цвет, цель, тысячи с одним знаком, правило
  await pick(3, "bar");
  await form.getByLabel("Порядок").selectOption("value_desc");
  await expect(tile(3).getByRole("listitem").first()).toHaveAttribute("aria-label", /^Запад:/);
  await form.getByLabel("Порядок").selectOption("value_asc");
  await expect(tile(3).getByRole("listitem").first()).toHaveAttribute("aria-label", /^Север:/);
  await look();
  await form.getByRole("radio", { name: "Бирюзовый" }).first().click();
  await form.getByLabel("Знаки после запятой").selectOption("1");
  await form.getByLabel("Сокращение").selectOption("thousand");
  await expect(tile(3)).toContainText(/17,6\s*тыс\./);
  await form.getByText("Цель и раскраска", { exact: true }).click();
  await form.getByLabel("Цель", { exact: true }).fill("17600");
  await form.getByLabel("Подпись цели").fill("План");
  await form.getByRole("button", { name: "Правило раскраски" }).click();
  await form.getByRole("group", { name: "Правило 1" }).getByLabel("Значение").fill("17600");
  await expect(tile(3)).toContainText("План");
  await expect(tile(3)).toContainText("▲"); // раскраска не только цветом
  await shot("edit");
  // доля в процентах
  await pick(6, "number");
  await look();
  await form.getByRole("checkbox", { name: "Показывать долю в процентах" }).check();
  await expect(tile(6)).toContainText(/12,5\s*%/);
  // план ссылкой на шаг: 52 680 к 50 000 — плюс 5,4 %
  await pick(4, "number");
  await look();
  await form.getByText("Сравнение", { exact: true }).click();
  await form.getByLabel("Сравнить с").selectOption("plan");
  await form.getByLabel("Откуда план").selectOption("step");
  const step = form.getByLabel("Шаг", { exact: true });
  const planOption = await step.locator("option:not([disabled])").evaluateAll((os) => os.map((o) => ({ v: (o as HTMLOptionElement).value, t: o.textContent ?? "" })));
  expect(planOption.length, "есть шаги с одним числом").toBeGreaterThan(0);
  let found = false; // названия шагов в проекте одинаковые: нужный узнаём по верному проценту
  for (const o of planOption) {
    await step.selectOption(o.v);
    if (await expect(tile(4)).toContainText(/\+5,4\s*%/, { timeout: 15_000 }).then(() => true, () => false)) { found = true; break; }
  }
  expect(found, "сравнение с планом из шага: 52 680 к 50 000").toBe(true);
  // правило и цель у крупного числа
  await form.getByText("Цель и раскраска", { exact: true }).click();
  await form.getByLabel("Цель", { exact: true }).fill("60000");
  await expect(tile(4)).toContainText(/▼ −7\s*320/);
  await page.getByRole("button", { name: "Закрыть настройку" }).click();
  await shot("done");

  // после повторного открытия всё то же
  await nav.getByRole("button", { name: "Начало" }).click();
  await nav.getByRole("button", { name: "Виды графиков", exact: true }).click();
  await expect(page.getByRole("listitem", { name: /^Север:/ })).toBeVisible({ timeout: 60_000 });
  await expect(page.locator("#main")).toContainText("Нарния");
  await expect(page.locator("#main")).toContainText(/17,6\s*тыс\./);
  await expect(page.locator("#main")).toContainText(/12,5\s*%/);
  await expect(page.locator("#main")).toContainText(/\+5,4\s*%/);
  await expect(page.locator("#main")).toContainText(/60\s*000/);
  await expect(tile(1).getByRole("img", { name: /^График: Воронка/ })).toBeVisible();
  await shot("reopened");

  // в файле то же, что на экране: виды нарисованы, причины и нераспознанное место названы, формат и цель на месте
  const out = join(process.env.E2E_SHOTS ?? dataDir, "17-export.html");
  app.answers.save = out;
  await page.getByRole("button", { name: "Выгрузить", exact: true }).click();
  await page.getByRole("button", { name: "Сохранить файл" }).click();
  await app.nextResult("export.create");
  await page.keyboard.press("Escape");
  const html = readFileSync(out, "utf8");
  const plain = html.replace(/<style[\s\S]*?<\/style>/g, "").replace(/<[^>]+>/g, " ").replace(/&nbsp;|&#160;/g, " ").replace(/[\s\u00a0\u202f]+/g, " ");
  for (const s of [/40 % от предыдущего/, /Нарния/, /величины различаются в десять раз/, /План/, /17,6 ?тыс\./, /12,5 ?%/, /\+5,4 ?%/, /60 ?000/]) expect(plain).toMatch(s);
  expect((html.match(/<svg/g) ?? []).length, "столбцы с линией, воронка, карта, столбцы").toBeGreaterThanOrEqual(4);
  expect(html).not.toMatch(/<script/i);

  // узкое окно и тёмная тема: ничего не вылезает вбок
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.getByRole("button", { name: "Сменить тему" }).click();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await expect(tile(1).getByRole("img", { name: /^График: Воронка/ })).toBeVisible();
  await shot("dark1024");
  expect(errors).toEqual([]);
});
