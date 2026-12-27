// Путь 3. Колонка timestamptz: «янв 2025» считается по часовому поясу проекта, а не браузера.
// Проект в Asia/Almaty (UTC+5), браузер в America/Los_Angeles (UTC-8). Момент 2024-12-31 20:00 UTC в поясе проекта уже январь 2025, в поясе браузера ещё декабрь 2024.
import { expect, fillSecret, pgReader, test } from "./fixtures.ts";
import { runNewQuery } from "./ui.ts";

test.use({ timezoneId: "America/Los_Angeles" });

const SQL = `select date_trunc('month', t) as month, count(*) as n
from (values ('2024-12-31 20:00:00+00'::timestamptz), ('2025-01-15 10:00:00+00'::timestamptz), ('2025-01-31 20:00:00+00'::timestamptz)) v(t)
group by 1 order by 1`;

test("3. timestamptz: «янв 2025» в поясе проекта при другом поясе браузера", async ({ app }) => {
  test.skip(!pgReader(), "учебный сервер не запущен (scripts/pg.ps1 start)");
  test.info().annotations.push({ type: "bug", description: "ошибка 3: график по результату с timestamptz падает с ResourceInUseException (columns.py:50), остаётся красным" });
  const { page } = app;
  const pg = pgReader()!;
  await app.open();
  expect(await page.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone)).toBe("America/Los_Angeles");

  await page.getByRole("button", { name: /^Файлы/ }).click();
  await page.getByRole("button", { name: /^Часовой пояс:/ }).click();
  await page.getByRole("searchbox", { name: "Найти пояс по названию или смещению" }).fill("Asia/Almaty");
  await page.getByRole("option", { name: /Asia\/Almaty/ }).first().click();
  await page.getByRole("button", { name: "Подключить базу PostgreSQL" }).click();
  await page.getByLabel("Адрес сервера").fill(pg.host);
  await page.getByLabel("Порт").fill(String(pg.port));
  await page.getByLabel("База", { exact: true }).fill("bench_stock");
  await page.getByLabel("Пользователь").fill(pg.user);
  await fillSecret(page, page.getByLabel("Пароль"), pg.password);
  await page.getByRole("button", { name: "Проверить подключение" }).click();
  await expect(page.getByText(/Подключение работает/)).toBeVisible();
  await page.getByRole("button", { name: "Подключить", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible({ timeout: 120_000 });

  const table = await runNewQuery(app, SQL, { source: "bench_stock" });
  // график по месяцам: подписи «янв 2025» и «фев 2025» с числами 2 и 1; декабря 2024 нет
  // таблица: месяцы уже в поясе проекта, декабря 2024 нет
  await expect(table.getByRole("row")).toHaveCount(3);
  // шаг в месяц доказан запросом, поэтому окно пишет «янв 2025»; в поясе браузера (Лос-Анджелес) это был бы декабрь 2024
  await expect(table.getByRole("row", { name: /^янв 2025 2/ })).toBeVisible();
  await expect(table.getByRole("row", { name: /^фев 2025 1/ })).toBeVisible();
  await expect(table).not.toContainText("2024");
  await page.getByRole("button", { name: "График" }).click();
  await page.getByRole("region").filter({ has: page.getByRole("button", { name: "График", exact: true }) }).getByRole("button", { name: "Ещё" }).click();
  await page.getByRole("menuitem", { name: "Настроить график" }).click();
  await page.getByRole("radiogroup", { name: "Вид" }).getByRole("radio", { name: "Столбцы", exact: true }).click();
  const bars = page.getByRole("list", { name: "month" });
  const failed = page.getByText(/ResourceInUseException|Что-то пошло не так/);
  // ошибка 3 (список в отчёте): окно просит страницу результата дважды сразу, служба на один из вызовов отвечает внутренней ошибкой
  await bars.or(failed.first()).waitFor();
  expect.soft(await failed.count(), "график открывается без внутренней ошибки службы (дубль result.page)").toBe(0);
  if (await failed.count()) {
    // обход для проверки остального: уйти на «Таблица» и вернуться на «График»
    await page.getByRole("button", { name: "Таблица", exact: true }).click();
    await page.getByRole("button", { name: "График", exact: true }).click();
  }
  await expect(bars).toBeVisible();
  const labels = await bars.getByRole("listitem").evaluateAll((els) => els.map((e) => e.getAttribute("aria-label") ?? ""));
  expect(labels.map((l) => l.split(":")[0])).toEqual(["янв 2025", "фев 2025"]);
  expect(labels.map((l) => /: (\d+)\./.exec(l)?.[1])).toEqual(["2", "1"]);
});
