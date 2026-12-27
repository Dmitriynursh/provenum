// Путь 7. Порядок сохранений: быстро сменить начало и конец периода без ожидания, «Выполнить»: число посчитано за период, который на экране.
import { join } from "node:path";
import { cents, money, normalizeNumber, SALES, writeSalesCsv } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { addFileAsNewProject, afterAddFile, openPeriod, runAgain } from "./ui.ts";

const SQL = 'select sum("Сумма") as total from sales where "Дата" >= {{period.start}} and "Дата" < {{period.end}}';
// человек вводит последний день включительно, в запрос идёт первый день после периода
const lastOf = (boundary: string): string => new Date(Date.parse(`${boundary}T00:00:00Z`) - 86_400_000).toISOString().slice(0,10);
const iso = (d: string) => d.split(".").reverse().join("-");
const expectFor = (a: string, b: string) => money(SALES.filter((r) => iso(r.date) >= a && iso(r.date) < b).reduce((x, r) => x + cents(r.amount), 0));

// одно число показывается крупно, а не таблицей
const shown = (page: import("@playwright/test").Page): Promise<string> => page.locator(".bigval").first().innerText({ timeout: 1000 }).catch(() => "");

test("7. период: быстрая смена начала и конца, число за период на экране", async ({ app, dataDir }) => {
  const { page } = app;
  const file = join(dataDir, "sales.csv");
  writeSalesCsv(file);
  await app.open();
  await addFileAsNewProject(app, "Период", file);
  await page.getByRole("radio", { name: "Исключить такие строки" }).check();
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Период");
  // данные по 30.04.2025 известны точно: по умолчанию стоит последний полный месяц данных, а не прошлый месяц от сегодня
  await page.getByRole("button", { name: "Новый анализ без модели" }).click();
  await page.getByRole("button", { name: "Добавить запрос" }).first().click();
  const editor = page.getByRole("textbox", { name: "Текст запроса SQL" });
  await editor.click();
  await page.keyboard.insertText(SQL);
  await runAgain(page);
  await openPeriod(page);
  const start = page.getByRole("textbox", { name: "Начало периода" });
  const end = page.getByRole("textbox", { name: "Последний день периода" });
  await expect(start).toHaveValue("2025-04-01");
  await expect(end).toHaveValue("2025-04-30");
  await expect.poll(async () => normalizeNumber(await shown(page)), { message: "число за период по умолчанию" })
    .toBe(expectFor("2025-04-01", "2025-05-01"));
  // без периода запрос не запускается
  await end.fill("");
  await runAgain(page);
  await openPeriod(page);
  await expect(page.getByText("Укажите период").first()).toBeVisible();
  await expect(page.locator("#toasts")).toContainText("Укажите период"); // дождаться самого отказа: иначе запуск увидит уже новый период и посчитает
  await expect(page.getByRole("button", { name: "Выполнить", exact: true })).toBeHidden(); // после отказа видна вкладка результата
  const cases: [string, string][] = [["2025-01-01", "2025-03-01"], ["2025-02-01", "2025-04-01"], ["2025-03-01", "2025-05-01"], ["2025-01-01", "2025-05-01"], ["2025-04-01", "2025-05-01"], ["2025-04-30", "2025-05-01"]]; // последние два: апрель с 30-м числом и период в один день
  for (const [a, b] of cases) {
    await openPeriod(page);
    await start.fill(a); // без ожидания между полями и перед запуском
    await end.fill(lastOf(b));
    await runAgain(page);
    await openPeriod(page); // на экране тот период, который ввели
    await expect(start).toHaveValue(a);
    await expect(end).toHaveValue(lastOf(b));
    await expect.poll(async () => normalizeNumber(await shown(page)), { message: `число за период ${a} — ${b}` }).toBe(expectFor(a, b));
    await expect(start).toHaveValue(a); // и после ответа службы
    await expect(end).toHaveValue(lastOf(b));
  }
});
