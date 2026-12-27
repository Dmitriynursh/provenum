// Путь 2. База bench_stock на учебном сервере (роль reader): подключение (сразу открывается проект, изучения нет) → сумма по разным валютам → блок → исправленный запрос →
// «проверено» → дашборд с периодом → смена периода и часового пояса → «устарело» → пересчёт.
// Пароль вводится в поле без записи в журнал действий и нигде не печатается; снимки и трассы при падении его не содержат (см. global-teardown).
import type { Locator } from "@playwright/test";
import { normalizeNumber } from "./data.ts";
import { expect, fillSecret, pgExpected, pgReader, test } from "./fixtures.ts";
import { runNewQuery, openPeriod, runAgain } from "./ui.ts";

const BY_CURRENCY = "select currency, sum(amount)::text from movements where mv_date >= $1::text::date and mv_date < $2::text::date group by currency order by currency";
const pgq = (a: string, b: string) => pgExpected("bench_stock", BY_CURRENCY, a, b);
const fmt = (v: string) => v.replace(".", ","); // «1234567.89» → «1234567,89» (после normalizeNumber пробелов в окне нет)

test("2. база: подключение → блок по валютам → дашборд → период и часовой пояс → устарело → пересчёт", async ({ app }) => {
  test.skip(!pgReader(), "учебный сервер не запущен (scripts/pg.ps1 start)");
  const { page } = app;
  const pg = pgReader()!;
  await app.open();

  // подключение
  await page.getByRole("button", { name: /^Файлы/ }).click();
  await page.getByRole("button", { name: "Подключить базу PostgreSQL" }).click();
  await page.getByLabel("Адрес сервера").fill(pg.host);
  await page.getByLabel("Порт").fill(String(pg.port));
  await page.getByLabel("База", { exact: true }).fill("bench_stock");
  await page.getByLabel("Пользователь").fill(pg.user);
  await fillSecret(page, page.getByLabel("Пароль"), pg.password);
  await page.getByRole("button", { name: "Проверить подключение" }).click();
  await expect(page.getByText(/Подключение работает.*Доступ только для чтения/)).toBeVisible();
  await expect(page.getByText("Выбрано 6 из 6")).toBeVisible();
  await page.getByRole("button", { name: "Подключить", exact: true }).click();

  // изучения при подключении нет: проект открывается сразу, таблицу изучит первый запрос
  await expect(page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/изучится, когда понадобится анализу/)).toBeVisible();

  // сумма по разным валютам: результату верить нельзя
  const all = await runNewQuery(app, "select sum(amount) as total from movements", { source: "bench_stock" });
  await expect(page.getByRole("alert").filter({ hasText: "Верить нельзя" }).first()).toBeVisible();
  await expect(page.getByText(/сложены разные значения currency/)).toBeVisible();
  const wrong = pgExpected("bench_stock", "select sum(amount)::text from movements")[0]![0]!;
  expect(normalizeNumber(await page.locator(".bigval").first().innerText())).toBe(fmt(wrong)); // блок не отменяет само число, оно показано «для справки»
  await expect(page.getByText("Числа ниже показаны для справки, не используйте их как итог.")).toBeVisible();

  // исправленный запрос с периодом
  const editor = page.getByRole("textbox", { name: "Текст запроса SQL" });
  if (!(await editor.isVisible())) await page.getByRole("button", { name: "SQL", exact: true }).click(); // редактор на вкладке SQL
  await editor.click();
  await page.keyboard.press("Control+a");
  await page.keyboard.insertText("select currency, sum(amount) as total from movements where mv_date >= {{period.start}} and mv_date < {{period.end}} group by currency order by currency");
  await page.keyboard.press("Escape");
  await runAgain(page); // параметр period появляется после первого запуска
  await openPeriod(page);
  await page.getByRole("textbox", { name: "Начало периода" }).fill("2025-01-01");
  await page.getByRole("textbox", { name: "Последний день периода" }).fill("2025-03-31"); // последний день включительно: граница для запроса 2025-04-01
  await runAgain(page);
  const analysisState = page.getByRole("main").locator(".top");
  await expect(analysisState).toContainText("Проверено");
  const table = page.getByRole("table", { name: "Таблица результата" });
  const check = async (a: string, b: string, scope: Locator = table) => {
    const want = pgq(a, b);
    await expect(scope.getByRole("row")).toHaveCount(want.length + 1);
    for (const [cur, total] of want) {
      const row = scope.getByRole("row", { name: new RegExp(`^${cur} `) });
      await expect.poll(async () => normalizeNumber(await row.getByRole("cell").nth(1).innerText())).toBe(fmt(normalizeNumber(total!)));
    }
  };
  await check("2025-01-01", "2025-04-01");

  // дашборд с периодом
  await page.getByRole("button", { name: "На дашборд" }).click();
  await page.getByRole("button", { name: "Создать", exact: true }).click(); // дашбордов ещё нет: сразу предлагается новый с названием «Дашборд»
  await expect(page.getByText(/Плитка добавлена на дашборд/)).toBeVisible();
  await page.getByRole("navigation").getByRole("button", { name: "Дашборд", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Дашборд", level: 1 })).toBeVisible();
  const tile = page.getByRole("region", { name: "Новый запрос" });
  await page.getByRole("button", { name: "Править" }).click();
  await page.getByRole("button", { name: "Добавить период" }).click();
  await page.getByRole("button", { name: "Готово" }).click();
  await openPeriod(page);
  const dashPeriodStart = page.getByRole("textbox", { name: "Начало периода" });
  const dashPeriodEnd = page.getByRole("textbox", { name: "Последний день периода" });
  await expect(dashPeriodStart).toBeVisible();
  // период по умолчанию: последний полный месяц до даты «данные по» (31.12.2025), человек видит 31.12 как последний день, число за декабрь включает 31-е
  await expect(dashPeriodEnd).toHaveValue("2025-12-31");
  await page.getByRole("button", { name: "Обновить" }).click();
  await check("2025-12-01", "2026-01-01", tile.getByRole("table"));
  await openPeriod(page);
  for (const [field, value] of [[dashPeriodEnd, "2029-12-31"], [dashPeriodStart, "2025-01-01"], [dashPeriodEnd, "2025-06-30"]] as const) {
    if ((await field.inputValue()) === value) continue; // значение уже такое: изменения нет, сохранения не будет. Конец сначала уводим вперёд, чтобы начало не оказалось позже конца
    await field.fill(value); // подряд, без ожиданий: ошибка порядка сохранений на дашборде (красный до исправления окна)
  }
  await page.getByRole("button", { name: "Обновить" }).click();
  await check("2025-01-01", "2025-07-01", tile.getByRole("table"));

  // смена часового пояса в настройках проекта → «устарело»
  await page.getByRole("navigation").getByRole("button", { name: "Настройки" }).click();
  await page.getByRole("button", { name: /^Часовой пояс:/ }).click();
  await page.getByRole("searchbox", { name: "Найти пояс по названию или смещению" }).fill("Pacific/Auckland");
  await page.getByRole("option", { name: /Pacific\/Auckland/ }).first().click();
  await page.getByRole("button", { name: "Сменить часовой пояс" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Сменить", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Позже" }).click();
  await page.getByRole("navigation").getByRole("button", { name: "Дашборд", exact: true }).click();
  await expect(page.getByText("Устарело").first()).toBeVisible();

  // пересчёт: «устарело» уходит, числа те же (колонка с датой без времени, пояс на неё не влияет)
  await page.getByRole("button", { name: "Обновить" }).click();
  await expect(page.getByText("Устарело")).toHaveCount(0, { timeout: 60_000 });
  await check("2025-01-01", "2025-07-01", tile.getByRole("table"));

  // первый запрос изучил свои таблицы: у изучения есть вопросы к человеку, в том числе про валюты
  await page.getByRole("navigation").getByRole("button", { name: "Начало" }).click();
  await expect(page.getByRole("heading", { name: "Ждёт вашего решения" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: /лежат в 3 валютах.*Как считать итог/ })).toBeVisible();
});
