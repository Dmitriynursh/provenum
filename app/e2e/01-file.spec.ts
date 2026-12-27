// Путь 1. Файл с вопросами (число с запятой, строка «Итого») → загрузка → запрос → график → паспорт → выгрузка HTML и Excel.
// Числа в окне, паспорте, HTML и Excel сверяются с независимым расчётом по исходному файлу (data.ts).
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { grandTotal, money, normalizeNumber, totalsByRegion, writeSalesCsv } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { ROOT } from "./stack.ts";
import { addFileAsNewProject, cell, openProject, runNewQuery } from "./ui.ts";

const NAME = "Продажи e2e";

test("1. файл → загрузка → запрос → график → паспорт → выгрузка HTML и Excel", async ({ app, dataDir }) => {
  test.info().annotations.push({ type: "bug", description: "после «Добавить файл» окно не открывает проект: project.get уходит с пустым путём (см. список ошибок)" });
  const { page } = app;
  const file = join(dataDir, "sales.csv");
  writeSalesCsv(file);
  const want = totalsByRegion();
  await app.open();

  // загрузка: мастер видит «Итого» и спрашивает, что делать
  await addFileAsNewProject(app, NAME, file);
  await expect(page.getByText(/Найдено строк «Итого\/Всего»: 1/)).toBeVisible();
  await page.getByRole("radio", { name: "Исключить такие строки" }).check();
  await page.getByRole("button", { name: "Добавить файл" }).click();
  // ожидаемое поведение: проект открывается сам. Если нет, это известная ошибка: проверяем остальное через список проектов.
  await expect.soft(page.getByRole("heading", { name: "Что посчитать?" }), "после загрузки окно открывает проект").toBeVisible({ timeout: 30_000 });
  await app.waitFrame((f) => f.dir === "←" && f.json?.result?.kind === "file" && f.json?.result?.status === "ready");
  await app.open();
  await openProject(app, NAME);

  // запрос
  const table = await runNewQuery(app, 'select "Регион", sum("Сумма") as total from sales group by 1 order by 1');
  for (const [region, c] of Object.entries(want)) {
    expect(normalizeNumber(await cell(table, new RegExp(`^${region}`), 1))).toBe(money(c));
  }

  // график
  await page.getByRole("button", { name: "График" }).click();
  await page.getByRole("region").filter({ has: page.getByRole("button", { name: "График", exact: true }) }).getByRole("button", { name: "Ещё" }).click();
  await page.getByRole("menuitem", { name: "Настроить график" }).click();
  await page.getByRole("radiogroup", { name: "Вид" }).getByRole("radio", { name: "Столбцы", exact: true }).click();
  // график из нескольких строк рисуется списком столбцов: у каждого подпись и число (то же, что в таблице)
  const bars = page.getByRole("list", { name: "Регион" });
  await expect(bars).toBeVisible();
  for (const [region, c] of Object.entries(want)) {
    const bar = bars.getByRole("listitem", { name: new RegExp(`^${region}: `) });
    const shown = /: ([\d\s\u00a0\u202f]+,\d\d)\./.exec((await bar.getAttribute("aria-label"))!)?.[1] ?? "";
    expect(normalizeNumber(shown)).toBe(money(c));
  }

  // паспорт числа: из столбца графика
  await bars.getByRole("listitem", { name: /^Север: / }).click();
  const passport = page.getByRole("complementary", { name: "Откуда число" });
  await expect(passport.getByRole("heading", { name: "Откуда число" })).toBeVisible();
  expect(normalizeNumber(await passport.getByText(/^[\d\s\u00a0\u202f]+,\d\d$/).first().innerText())).toBe(money(want["Север"]!));
  await expect(passport.getByText("Файлы на этом компьютере")).toBeVisible();
  await expect(passport.getByText("sales", { exact: true })).toBeVisible();
  await passport.getByRole("button", { name: "Закрыть паспорт" }).click();

  // выгрузка HTML
  const htmlPath = join(dataDir, "report.html");
  app.answers.save = htmlPath;
  await page.getByRole("button", { name: "Выгрузить" }).first().click();
  await page.getByRole("button", { name: "Сохранить файл" }).click();
  await app.nextResult("export.create");
  const html = normalizeNumber(readFileSync(htmlPath, "utf8").replace(/<[^>]+>/g, " ").replace(/&nbsp;|&#160;/g, ""));
  for (const [region, c] of Object.entries(want)) {
    expect(html, `в HTML есть сумма региона ${region}`).toContain(money(c));
    expect(html).toContain(region);
  }

  // выгрузка Excel
  const xlsxPath = join(dataDir, "report.xlsx");
  app.answers.save = xlsxPath;
  await page.getByRole("radio", { name: /Таблицы Excel/ }).click();
  const before = app.frames.length;
  await page.getByRole("button", { name: "Сохранить файл" }).click();
  await app.nextResult("export.create", before);
  const py = join(ROOT, ".venv", "Scripts", "python.exe");
  const out = execFileSync(py, ["-c", "import sys,json,openpyxl\nwb=openpyxl.load_workbook(sys.argv[1],data_only=True)\nprint(json.dumps([[str(c) for c in r] for ws in wb for r in ws.iter_rows(values_only=True)],ensure_ascii=False))", xlsxPath], { encoding: "utf8" });
  const cells = (JSON.parse(out) as string[][]).flat().map((s) => s.replace(/\.0+$/, ""));
  const dot = (c: number) => money(c).replace(",", ".");
  for (const c of Object.values(want)) expect(cells.some((v) => Math.abs(Number(v) - Number(dot(c))) < 1e-9), `в Excel есть ${dot(c)}`).toBe(true);
  expect(Math.abs(Object.values(want).reduce((a, c) => a + c, 0) - grandTotal())).toBe(0); // сверка самого расчёта: сумма по регионам = итог файла
});
