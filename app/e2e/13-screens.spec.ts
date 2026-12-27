// Путь 13. Каждый экран открывается на настоящей службе с базой PostgreSQL: ни один не заменён сообщением о падении и не пуст.
// Экран «Источники» однажды гас из-за типа колонки, которого окно не знало; раньше его с настоящей базой не открывали.
// E2E_SHOTS=<папка> — дополнительно сохранить снимки, чтобы посмотреть глазами.
import { join } from "node:path";
import { expect, fillSecret, pgReader, test } from "./fixtures.ts";
import { runNewQuery } from "./ui.ts";

for (const [database, sql] of [["bench_stock", "select count(*) as n from movements"], ["bench_clear", "select count(*) as n from orders"]] as const) {
  test(`13. все экраны с базой ${database}`, async ({ app }) => {
    test.skip(!pgReader(), "учебный сервер не запущен (scripts/pg.ps1 start)");
    const { page } = app;
    const pg = pgReader()!;
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await app.open();
    await page.getByRole("button", { name: /^Файлы/ }).click();
    await page.getByRole("button", { name: "Подключить базу PostgreSQL" }).click();
    await page.getByLabel("Адрес сервера").fill(pg.host);
    await page.getByLabel("Порт").fill(String(pg.port));
    await page.getByLabel("База", { exact: true }).fill(database);
    await page.getByLabel("Пользователь").fill(pg.user);
    await fillSecret(page, page.getByLabel("Пароль"), pg.password);
    await page.getByRole("button", { name: "Проверить подключение" }).click();
    await page.getByRole("button", { name: "Подключить", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible({ timeout: 30_000 });

    const nav = page.getByRole("navigation");
    const visit = async (when: string) => {
      for (const name of ["Начало", "Источники", "Знания", "Журнал", "Настройки"]) {
        await nav.getByRole("button", { name }).first().click();
        await expect(page.getByRole("heading").first()).toBeVisible();
        await expect(page.locator(".sk")).toHaveCount(0);
        await expect(page.locator("[data-crash]")).toHaveCount(0);
        if (name === "Источники") {
          // раскрываем каждую таблицу: колонки всех типов рисуются
          const tables = page.locator("details.st");
          for (let i = 0; i < await tables.count(); i++) if (!(await tables.nth(i).evaluate((d) => (d as HTMLDetailsElement).open))) await tables.nth(i).locator("summary").first().click();
          await expect(page.locator("details.st[open] table").first()).toBeVisible();
          expect(await page.locator("details.st td").filter({ hasText: /^type\./ }).count()).toBe(0);
          await expect(page.locator("[data-crash]")).toHaveCount(0);
        }
        if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `${database}-${when}-${name}.png`) });
      }
    };
    await visit("до");
    await nav.getByRole("button", { name: "Начало" }).first().click();
    await runNewQuery(app, sql, { source: database });
    await expect(page.locator("[data-crash]")).toHaveCount(0);
    if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `${database}-анализ.png`) });
    await visit("после");
    expect(errors).toEqual([]);
  });
}
