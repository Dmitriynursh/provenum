// Путь 12. Изучение по требованию на настоящей службе с PostgreSQL: подключили базу → проект открыт сразу, ничего не изучено →
// «Источники» открываются, таблицы «ещё не изучена» → запустили шаг → таблица шага «изучена», остальные нет.
// Пароль вводится в поле без записи в журнал действий и нигде не печатается (см. 02-database).
import { expect, fillSecret, pgReader, test } from "./fixtures.ts";
import { runNewQuery } from "./ui.ts";

test("12. изучение по требованию: подключение без изучения → «Источники» → шаг изучает свою таблицу", async ({ app }) => {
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
  await expect(page.getByText(/Подключение работает/)).toBeVisible();
  await page.getByRole("button", { name: "Подключить", exact: true }).click();

  // проект открыт сразу, экрана изучения нет, изучение не запускалось
  await expect(page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Знакомлюсь с данными")).toHaveCount(0);
  await expect(page.getByText(/изучится, когда понадобится анализу/)).toBeVisible();
  expect(app.frames.some((f) => f.dir === "→" && f.json?.method === "knowledge.scan")).toBe(false);

  // «Источники» открываются (не пустой тёмный экран), все таблицы ещё не изучены
  await page.getByRole("navigation").getByRole("button", { name: "Источники" }).click();
  await expect(page.getByRole("heading", { name: "Источники", level: 1 })).toBeVisible();
  await expect(page.getByText("ещё не изучена").first()).toBeVisible();
  const total = await page.getByText("ещё не изучена").count();
  expect(total).toBeGreaterThanOrEqual(2);
  await expect(page.getByText(/^изучена( |$)/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Изучить заново/ })).toHaveCount(0);

  // шаг с одной таблицей: служба сама изучает её, остальные остаются нетронутыми
  await page.getByRole("navigation").getByRole("button", { name: "Начало" }).click();
  await runNewQuery(app, "select count(*) as n from movements", { source: "bench_stock" });
  await page.getByRole("navigation").getByRole("button", { name: "Источники" }).click();
  await expect(page.getByText(/^изучена( |$)/)).toHaveCount(1, { timeout: 30_000 });
  await expect(page.getByText("ещё не изучена")).toHaveCount(total - 1);
  const movements = page.locator("details.st").filter({ has: page.getByText("movements", { exact: false }) }).first();
  await expect(movements.getByText(/^изучена( |$)/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Изучить заново/ })).toBeVisible();
});
