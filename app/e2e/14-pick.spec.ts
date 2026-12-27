// Путь 14 (черновик, 0.3.0). Выбор данных на настоящей службе, роль reader, базы bench_stock и bench_clear:
// выбор кнопкой «Данные» и через @, «Посмотреть строки», «Спросить», «Собрать дашборд» с проверкой числа плитки независимым запросом, отчёт о работе.
// Проверен только на поддельной службе: подписи взяты из i18n, названия таблиц ведущий поправит под учебную базу.
// E2E_SHOTS=<папка> — дополнительно сохранить снимки.
import { join } from "node:path";
import { normalizeNumber } from "./data.ts";
import { expect, fillSecret, pgExpected, pgReader, test } from "./fixtures.ts";

test.use({ agent: true });

for (const [database, table] of [["bench_stock", "movements"], ["bench_clear", "orders"]] as const) {
  test(`14. выбор данных и дашборд по таблице: ${database}`, async ({ app }) => {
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
    const shot = async (name: string) => { if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `14-${database}-${name}.png`) }); };
    const question = page.getByRole("textbox", { name: "Вопрос" });
    const chips = page.getByRole("list", { name: "Выбранные таблицы" });

    // выбор кнопкой «Данные»: поиск на службе, отметка, плашка, снятие крестиком
    await page.getByRole("button", { name: /^Данные/ }).click();
    await page.getByRole("combobox", { name: "Найти таблицу, описание или колонку" }).fill(table);
    const opt = page.getByRole("option", { name: new RegExp(`${table}\\b`) }).first();
    await expect(opt).toBeVisible({ timeout: 15_000 });
    await opt.click();
    await shot("pick");
    await page.keyboard.press("Escape");
    await expect(chips).toContainText(table);
    await page.getByRole("button", { name: new RegExp(`^Убрать «.*${table}`) }).click();
    await expect(page.getByText("Весь источник")).toBeVisible();

    // тот же выбор через @; в тексте остаётся имя, почта подсказку не открывает
    await question.fill(`Сколько строк в @${table}`);
    await expect(page.getByRole("listbox", { name: "Таблицы по @" })).toBeVisible({ timeout: 15_000 });
    await page.keyboard.press("Enter");
    await expect(chips).toContainText(table);
    await expect(question).toHaveValue(new RegExp(table));
    await question.fill("пишите на ivan@example.com");
    await expect(page.getByRole("listbox")).toHaveCount(0);
    await question.fill("");

    // «Источники»: действия при наведении, «Посмотреть строки» — первые 100 строк
    await page.getByRole("navigation").getByRole("button", { name: "Источники" }).click();
    const row = page.locator("details.st").filter({ has: page.locator("summary b", { hasText: new RegExp(`${table}$`) }) }).first();
    await row.hover();
    await row.getByRole("button", { name: "Посмотреть строки" }).click();
    const rows = page.getByRole("dialog", { name: /Первые строки/ });
    await expect(rows.locator("tbody tr").first()).toBeVisible({ timeout: 30_000 });
    expect(await rows.locator("tbody tr").count()).toBeLessThanOrEqual(100);
    await shot("rows");
    await page.keyboard.press("Escape");
    await expect(rows).toHaveCount(0);

    // «Спросить»: начало открывается с выбранной таблицей, курсор в поле
    await row.hover();
    await row.getByRole("button", { name: "Спросить" }).click();
    await expect(chips).toContainText(table);
    await expect(question).toBeFocused();

    // «Собрать дашборд»: этап изучения, предложение, сборка без модели; число плитки совпадает с независимым запросом
    await page.getByRole("navigation").getByRole("button", { name: "Источники" }).click();
    await row.hover();
    await row.getByRole("button", { name: /Ещё действия/ }).click();
    await page.getByRole("menuitem", { name: "Собрать дашборд" }).click();
    const build = page.getByRole("dialog", { name: /Дашборд по таблице/ });
    await expect(build.getByRole("button", { name: "Собрать" })).toBeVisible({ timeout: 120_000 });
    await build.getByLabel("Число строк").check();
    const dateCol = await build.getByLabel("Дата", { exact: true }).inputValue().catch(() => "");
    const from = await build.getByLabel("С", { exact: true }).inputValue().catch(() => "");
    const last = await build.getByLabel("По", { exact: true }).inputValue().catch(() => "");
    await shot("build");
    await build.getByRole("button", { name: "Собрать" }).click();
    await expect(page.locator(".tile").first()).toBeVisible({ timeout: 60_000 });
    await expect(page.locator(".sk")).toHaveCount(0, { timeout: 120_000 });
    await shot("dashboard");
    const [[want]] = dateCol
      ? pgExpected(database, `select count(*)::text from ${table} where ${dateCol} >= $1::text::date and ${dateCol} < ($2::text::date + 1)`, from, last)
      : pgExpected(database, `select count(*)::text from ${table}`);
    const kpi = page.locator(".kp > div").filter({ hasText: "Число строк" }).locator("button.n").first();
    await expect.poll(async () => normalizeNumber(await kpi.innerText()), { timeout: 60_000 }).toBe(want);

    // смена учётной записи: окно открывается с нынешним логином, та же запись проходит проверку, источник остаётся
    await page.getByRole("navigation").getByRole("button", { name: "Источники" }).click();
    await page.locator("main").getByRole("button", { name: "Ещё", exact: true }).first().click();
    await page.getByRole("menuitem", { name: "Сменить учётную запись" }).click();
    const acc = page.getByRole("dialog", { name: /Учётная запись для/ });
    await expect(acc.getByLabel("Пользователь")).toHaveValue(pg.user);
    await fillSecret(page, acc.getByLabel("Пароль"), pg.password);
    await shot("account");
    await acc.getByRole("button", { name: "Сохранить" }).click();
    await expect(acc).toHaveCount(0, { timeout: 30_000 });

    // «Настройки» → «Помощь»: отчёт читается, названий таблиц и баз в нём нет
    await page.getByRole("navigation").getByRole("button", { name: "Настройки" }).click();
    await page.getByRole("button", { name: "Показать отчёт" }).click();
    const text = (await page.getByRole("dialog", { name: "Отчёт о работе программы" }).locator("pre").textContent()) ?? "";
    expect(text.length).toBeGreaterThan(20);
    for (const secret of [table, database, pg.user]) expect(text).not.toContain(secret);
    expect(errors).toEqual([]);
  });
}
