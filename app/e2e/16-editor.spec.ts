// Путь 16 (0.4.0, пункты 5–18). Редактор дашборда на настоящей службе: файл с продажами, плитки из запросов, свой вид плитки,
// фильтр, отбор щелчком, провал по датам, строки за числом, быстрый период, сравнение, сводная, гистограмма, водопад, текстовая плитка, показ.
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "./fixtures.ts";
import { ROOT } from "./stack.ts";
import { addFileAsNewProject, afterAddFile, runNewQuery } from "./ui.ts";

test("16. редактор дашборда на настоящей службе", async ({ app, dataDir }) => {
  test.setTimeout(420_000);
  const { page } = app;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/WebSocket|favicon/.test(m.text())) errors.push(m.text().slice(0, 300)); });
  const shot = async (name: string) => { if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `16-${name}.png`) }); };
  const file = join(dataDir, "sales.csv");
  const rows = Array.from({ length: 240 }, (_, i) => `${["Север", "Юг", "Запад"][i % 3]};${["Хлеб", "Сыр"][i % 2]};2026-${String((i % 11) + 1).padStart(2, "0")}-${String((i % 27) + 1).padStart(2, "0")};${100 + i}`);
  writeFileSync(file, "region;product;day;amount\n" + rows.join("\n") + "\n");
  await app.open();
  await addFileAsNewProject(app, "Редактор", file);
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Редактор");
  const nav = page.getByRole("navigation");
  const tile = (n: number) => page.locator("section.tile").nth(n);

  // запросы: по регионам, по месяцам (с периодом), регион и товар, все суммы, слагаемые для водопада
  const queries = [
    "SELECT region, sum(amount) AS total FROM main.sales GROUP BY region ORDER BY region",
    "SELECT date_trunc('month', day) AS month, sum(amount) AS total FROM main.sales WHERE day >= {{period.start}} AND day < {{period.end}} GROUP BY 1 ORDER BY 1",
    "SELECT region, product, sum(amount) AS total FROM main.sales GROUP BY 1, 2 ORDER BY 1, 2",
    "SELECT amount FROM main.sales",
    "SELECT 'Продажи' AS item, 100 AS v UNION ALL SELECT 'Скидки', -20 UNION ALL SELECT 'Итого', 80",
    "SELECT sum(amount) AS total FROM main.sales WHERE day >= {{period.start}} AND day < {{period.end}}",
  ];
  for (let i = 0; i < queries.length; i++) {
    await nav.getByRole("button", { name: "Начало" }).click();
    await runNewQuery(app, queries[i]!);
    await page.getByRole("button", { name: "На дашборд" }).click();
    if (i === 0) {
      // дашбордов ещё нет: «На дашборд» сразу предлагает назвать новый
      await page.getByLabel("Название", { exact: true }).fill("Продажи");
      await page.getByRole("button", { name: "Создать", exact: true }).click();
    } else {
      await page.getByRole("dialog", { name: /На какой дашборд/ }).getByRole("button", { name: "Продажи" }).click();
    }
    await expect(page.locator("#toasts").getByRole("button", { name: "Открыть" }).last()).toBeVisible();
    // одинаковые уведомления заменяют друг друга, одновременно не больше двух: плитки не закрыты
    await expect(page.locator("#toasts").getByText(/добавлена на дашборд/)).toHaveCount(1);
    expect(await page.locator("#toasts").getByRole("button", { name: "Открыть" }).count()).toBeLessThanOrEqual(2);
    if (i === queries.length - 1) await page.locator("#toasts").getByRole("button", { name: "Открыть" }).last().click();
  }
  await expect(page.getByRole("heading", { name: "Продажи", exact: true })).toBeVisible();

  // новые плитки встают на первое свободное место: правая половина не пустует
  await expect.poll(async () => (await page.locator("section.tile").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().left)))).some((x) => x > 700)).toBe(true);

  // период у дашборда и расчёт плиток
  await page.getByRole("button", { name: "Править" }).click();
  await page.getByRole("button", { name: "Добавить период" }).click();
  await page.getByRole("button", { name: "Готово", exact: true }).click();
  await page.getByRole("button", { name: "Обновить", exact: true }).click();
  await expect(page.locator("section.tile")).toHaveCount(5); // пять в сетке, одно число — в полосе сверху
  await expect(page.locator(".kp .v")).toHaveCount(1);
  await expect(tile(0)).toContainText("Север", { timeout: 90_000 });

  // свой вид плитки: столбцы с подписями, панель справа, «Как в анализе»
  await page.getByRole("button", { name: "Править" }).click();
  await tile(0).getByRole("button", { name: /^Настроить плитку/ }).click();
  const panel = page.getByRole("form");
  await panel.getByLabel("Вид", { exact: true }).selectOption("bar");
  await panel.getByLabel("Подписи значений").selectOption("all");
  await expect(page.getByRole("listitem", { name: /^Север:/ })).toBeVisible();
  await shot("panel");
  await panel.getByRole("button", { name: "Как в анализе" }).click();
  await expect(page.getByRole("listitem", { name: /^Север:/ })).toHaveCount(0); // общий вид шага — таблица
  await panel.getByLabel("Вид", { exact: true }).selectOption("bar");
  // плитка 2: сводная, 3: гистограмма, 4: водопад
  await tile(2).getByRole("button", { name: /^Настроить плитку/ }).click();
  await page.getByRole("form").getByLabel("Вид", { exact: true }).selectOption("pivot");
  await page.getByRole("form").getByRole("checkbox", { name: "region" }).first().check();
  await page.getByRole("form").getByRole("checkbox", { name: "product" }).last().check();
  await tile(3).getByRole("button", { name: /^Настроить плитку/ }).click();
  await page.getByRole("form").getByLabel("Вид", { exact: true }).selectOption("histogram");
  await tile(4).getByRole("button", { name: /^Настроить плитку/ }).click();
  await page.getByRole("form").getByLabel("Вид", { exact: true }).selectOption("waterfall");
  await page.getByRole("form").getByLabel("Строка с итогом").selectOption("Итого");
  await page.getByRole("button", { name: "Готово", exact: true }).click();
  await expect(tile(4)).toContainText("сошлось", { timeout: 60_000 });
  await expect(tile(3).locator(".echart")).toBeVisible();
  await expect(tile(2).getByRole("table")).toContainText("Итого");
  await shot("kinds");

  // сравнение у числа и у линии; десятичные строки разницы читаются, процент не выдуман
  await page.getByRole("button", { name: "Править" }).click();
  await tile(5).getByRole("button", { name: /^Настроить плитку/ }).click();
  await page.getByRole("form").getByLabel("Вид", { exact: true }).selectOption("number");
  await page.getByRole("form").getByText("Сравнение", { exact: true }).click(); // группа свёрнута, пока сравнения нет
  await page.getByRole("form").getByLabel("Сравнить с").selectOption("previous");
  await tile(1).getByRole("button", { name: /^Настроить плитку/ }).click();
  await page.getByRole("form").getByLabel("Вид", { exact: true }).selectOption("line");
  await page.getByRole("form").getByText("Сравнение", { exact: true }).click();
  await page.getByRole("form").getByLabel("Сравнить с").selectOption("year");
  await page.getByRole("button", { name: "Готово", exact: true }).click();
  await page.getByRole("button", { name: "Обновить", exact: true }).click();
  const cmp = page.locator(".kp .cmp").first();
  await expect(cmp).toContainText(/[▲▼=]/, { timeout: 90_000 });
  const cmpText = await cmp.innerText();
  expect(cmpText, cmpText).not.toMatch(/NaN|undefined|null/);
  expect(cmpText, cmpText).toMatch(/[▲▼=]/);
  expect(cmpText, cmpText).not.toMatch(/\d[,.]\d{2,}\s*%/); // процент округлён, длинные дроби службы не показываем
  expect(cmpText, cmpText).not.toMatch(/-\d/); // знак минус настоящий, не дефис
  await shot("compare");

  // провал по дате и отбор по дате (меню «Значения плитки…» делает то же, что щелчок и правая кнопка у точки)
  const valuesMenu = async (n: number) => { await tile(n).getByRole("button", { name: "Новый запрос", exact: true }).click(); await page.getByRole("menuitem", { name: "Значения плитки…" }).click(); await page.getByRole("dialog", { name: /^Значения/ }).getByRole("button", { name: "Действия" }).first().click(); };
  await valuesMenu(1);
  await page.getByRole("menuitem", { name: /^Провалиться/ }).click();
  const crumbs = page.getByRole("navigation", { name: "Провал по датам" });
  await expect(crumbs).toBeVisible({ timeout: 90_000 });
  await shot("drill");
  await crumbs.getByRole("button", { name: "Назад" }).click();
  await expect(crumbs).toHaveCount(0);
  await valuesMenu(1);
  await page.getByRole("menuitem", { name: "Отобрать остальные плитки" }).click();
  await expect(page.getByText("Отбор щелчком")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/Отбор щелчком: month/)).toBeVisible();
  await page.getByRole("button", { name: "Сбросить" }).click();
  await expect(page.getByText("Отбор щелчком")).toHaveCount(0);

  // строки за числом: сумма строк совпала с числом
  await page.locator(".kp").getByRole("button", { name: "Новый запрос", exact: true }).click();
  await page.getByRole("menuitem", { name: "Показать строки" }).click();
  await expect(page.getByText(/совпала с числом/)).toBeVisible({ timeout: 60_000 });
  await shot("rows");
  await page.keyboard.press("Escape");

  // фильтр по колонке: число меняется, значения с количеством строк
  const before = await page.getByRole("listitem", { name: /^Север:/ }).getAttribute("aria-label");
  await page.getByRole("button", { name: "Фильтр", exact: true }).click();
  await page.getByRole("button", { name: /region/ }).click();
  await page.getByRole("checkbox", { name: /Юг/ }).check();
  await expect(page.getByRole("listitem", { name: /^Север:/ })).toHaveCount(0, { timeout: 60_000 });
  await shot("filter");
  await page.getByRole("button", { name: /Убрать фильтр/ }).click();
  await expect(page.getByRole("listitem", { name: /^Север:/ })).toHaveAttribute("aria-label", before!, { timeout: 60_000 });

  // отбор щелчком, строки за числом: сумма строк совпала
  await page.getByRole("listitem", { name: /^Юг:/ }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Показать строки" }).click();
  await expect(page.getByText(/совпала с числом/)).toBeVisible({ timeout: 60_000 });
  await page.keyboard.press("Escape");
  await page.getByRole("listitem", { name: /^Юг:/ }).click();
  await expect(page.getByText("Отбор щелчком")).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Сбросить" }).click();
  await expect(page.getByText("Отбор щелчком")).toHaveCount(0);

  // быстрый период: даты видны, плитки считаются сами, число за новый период сверено с ручной суммой, старое не стоит под новым периодом
  const expected = rows.reduce((a, _r, i) => a + ((i % 11) + 1 === 11 ? 100 + i : 0), 0); // «сегодня» в тестах 27.12.2026, прошлый месяц — ноябрь
  const kpiNum = async () => Number(((await page.locator(".kp .v button").first().innerText().catch(() => "")).replace(/[^\d]/g, "")) || "0");
  const oldNum = await kpiNum();
  await page.getByRole("button", { name: /^Параметры:/ }).click();
  await page.getByRole("button", { name: "Прошлый месяц" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: /^Параметры:.*Прошлый месяц/ })).toBeVisible();
  if (oldNum !== expected) {
    // пока число прежнее, отметка не зелёная
    const dots = await page.locator(".kp [role=img]").first().getAttribute("aria-label");
    if ((await kpiNum()) === oldNum) expect(dots).not.toBe("Проверено");
  }
  await expect.poll(kpiNum, { timeout: 90_000 }).toBe(expected);
  await expect(page.locator(".kp [role=img]").first()).toHaveAttribute("aria-label", "Проверено");
  await shot("period");

  // текстовая плитка
  await page.getByRole("button", { name: "Править" }).click();
  await page.getByRole("button", { name: /Добавить плитку/ }).click();
  await page.getByRole("button", { name: /Заголовок раздела/ }).click();
  await expect(page.getByText("Это текст человека")).toBeVisible();
  await page.getByRole("button", { name: "Готово", exact: true }).click();

  // выгрузка: всё, что видно на дашборде, есть в файлах теми же числами
  const text = (s: string) => s.replace(/[\s\u00a0\u202f]/g, "");
  const htmlPath = join(process.env.E2E_SHOTS ?? dataDir, "16-export.html"), xlsxPath = join(dataDir, "16.xlsx");
  app.answers.save = htmlPath;
  await page.getByRole("button", { name: "Выгрузить", exact: true }).click();
  await page.getByRole("button", { name: "Сохранить файл" }).click();
  await app.nextResult("export.create");
  const html = readFileSync(htmlPath, "utf8"), plain = text(html.replace(/<style[\s\S]*?<\/style>/g, "").replace(/<[^>]+>/g, " ").replace(/&nbsp;|&#160;/g, ""));
  const sum = (f: (i: number) => boolean) => rows.reduce((a, _r, i) => a + (f(i) ? 100 + i : 0), 0);
  for (const n of [expected, sum((i) => i % 3 === 0), sum((i) => i % 3 === 1), sum((i) => i % 3 === 2)]) expect(plain, `в HTML есть ${n}`).toContain(String(n));
  expect(plain).toContain("01.11.2026");
  expect(plain).toMatch(/[▲▼]/); // сравнение
  expect((html.match(/<svg/g) ?? []).length, "гистограмма, водопад и линия нарисованы").toBeGreaterThanOrEqual(3);
  expect(html).not.toMatch(/<script/i);
  app.answers.save = xlsxPath;
  await page.getByRole("radio", { name: /Таблицы Excel/ }).click();
  const seen = app.frames.length;
  await page.getByRole("button", { name: "Сохранить файл" }).click();
  await app.nextResult("export.create", seen);
  const cells = (JSON.parse(execFileSync(join(ROOT, ".venv", "Scripts", "python.exe"), ["-c", "import sys,json,openpyxl\nwb=openpyxl.load_workbook(sys.argv[1],data_only=True)\nprint(json.dumps([str(c) for ws in wb for r in ws.iter_rows(values_only=True) for c in r],ensure_ascii=False))", xlsxPath], { encoding: "utf8", env: { ...process.env, PYTHONUTF8: "1" } })) as string[]).map(Number);
  for (const n of [expected, sum((i) => i % 3 === 0)]) expect(cells, `в Excel есть ${n}`).toContain(n);
  await page.keyboard.press("Escape");

  // показ и Esc: фокус возвращается на кнопку
  await page.getByRole("button", { name: "Показ", exact: true }).click();
  await shot("present");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Показ", exact: true })).toBeFocused();
  expect(errors).toEqual([]);
});
