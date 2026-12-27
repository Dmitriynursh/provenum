// Снимки окна на ПОДДЕЛЬНОЙ службе (npm run dev на другом порту): быстро, без настоящей службы и папок Provenum.
// Запуск: node dev/shots-fake.mjs <порт> <папка> [сценарий,...]   (сначала: npx vite --mode fake --port <порт>)
// Каждый сценарий снимается в обеих темах на 1440x900 и 1024x680. Имя файла: <сценарий>-<тема>-<ширина>.png
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const here = dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(join(here, "..", "package.json"))("@playwright/test");
const port = process.argv[2] ?? "5199";
const out = resolve(process.argv[3] ?? join(here, "..", "..", ".local", "shots30"));
const only = (process.argv[4] ?? "").split(",").filter(Boolean);
const LANG = process.env.SHOT_LANG === "en" ? "en" : "ru"; // SHOT_LANG=en — английский язык (подписи кнопок ищутся по обоим языкам)
mkdirSync(out, { recursive: true });
const SIZES = [[1440, 900], [1024, 680]];
const THEMES = ["light", "dark"];

/** Сценарии: функции над страницей. Проект «Оптовые продажи» открыт, модель подключена, источник на 3000 таблиц добавлен. */
const open = async (page) => {
  await page.goto(`http://127.0.0.1:${port}/?fakebig&model`);
  await page.waitForSelector("#win");
  await page.locator(".pr button").first().click();
  await page.locator("#side").waitFor();
  await page.waitForTimeout(400);
};
const openEd = async (page) => {
  await page.goto(`http://127.0.0.1:${port}/?model&editor`);
  await page.waitForSelector("#win");
  await page.locator(".pr button").first().click();
  await page.locator("#side").waitFor();
  await page.locator("#side button").filter({ hasText: /Продажи: редактор|Sales: editor/ }).last().click();
  await page.waitForTimeout(1500);
};
const full = async (page, title) => { await openEd(page); await page.locator("section.tile").filter({ hasText: new RegExp(title) }).first().locator("button[aria-label^=\"На весь экран\"], button[aria-label^=\"Full screen\"]").first().click(); await page.waitForTimeout(1300); };
const nav = (page, name) => page.locator("#side button").filter({ hasText: new RegExp(name, "i") }).first().click();
const scenes = {
  async "ed-dash"(page) { await openEd(page); },
  async "ed-large-dash"(page) { await openEd(page); await page.evaluate(() => { document.documentElement.dataset.text = "larger"; }); await page.waitForTimeout(900); },
  async "ed-large-edit"(page) { await openEd(page); await page.evaluate(() => { document.documentElement.dataset.text = "larger"; }); await page.getByRole("button", { name: /^(Править|Edit)/ }).click(); await page.getByRole("button", { name: /Настроить плитку|Configure tile/ }).nth(5).click(); await page.waitForTimeout(900); },
  async "ed-large-present"(page) { await openEd(page); await page.evaluate(() => { document.documentElement.dataset.text = "larger"; }); await page.getByRole("button", { name: /^(Показ|Present)$/ }).click(); await page.waitForTimeout(900); },
  async "ed-k-funnel"(page) { await full(page, "Воронка заявок|Воронка"); },
  async "ed-k-waterfall"(page) { await full(page, "От валовой к чистой"); },
  async "ed-k-hist"(page) { await full(page, "Размер продажи"); },
  async "ed-k-map"(page) { await full(page, "Страны"); },
  async "ed-k-combo"(page) { await full(page, "Выручка и скидки"); },
  async "ed-k-pivot"(page) { await full(page, "Товар и филиал"); },
  async "ed-k-units"(page) { await full(page, "Выручка и продажи по месяцам"); },
  async "ed-lower"(page) { await openEd(page); await page.locator("#main .ap, #main .bd, #main").first().evaluate((e) => { for (const x of document.querySelectorAll("#main *")) if (x.scrollHeight > x.clientHeight + 40 && getComputedStyle(x).overflowY !== "visible") x.scrollTop = 9999; }); await page.waitForTimeout(900); },
  async "ed-step"(page) { await openEd(page); await page.locator("#side button").filter({ hasText: /Продажи: редактор|Sales: editor/ }).first().click(); await page.waitForTimeout(1200); const sec = page.locator("section.blk").filter({ hasText: /Выручка по месяцам|Revenue by month/ }).first(); await sec.scrollIntoViewIfNeeded(); await sec.getByRole("button", { name: /Ещё|More/ }).first().click(); await page.getByRole("menuitem", { name: /Настроить график|Chart settings/ }).click(); await page.waitForTimeout(900); await page.locator(".cfg-side").scrollIntoViewIfNeeded(); await page.waitForTimeout(300); },
  async "ed-edit"(page) { await openEd(page); await page.getByRole("button", { name: /^(Править|Edit)/ }).click(); await page.waitForTimeout(500); await page.locator("section.tile").filter({ hasText: /Выручка по филиалам|Revenue by/ }).locator("h2, input.tt").first().click({ position: { x: 4, y: 4 } }).catch(() => {}); await page.getByRole("button", { name: /Настроить плитку|Configure tile/ }).nth(5).click(); await page.waitForTimeout(800); },
  async "ed-filter"(page) { await openEd(page); await page.getByRole("button", { name: /^(Фильтр|Filter)$/ }).click(); await page.waitForTimeout(400); await page.locator("button.li").first().click(); await page.waitForTimeout(700); await page.locator(".fv-row input").nth(0).check(); await page.locator(".fv-row input").nth(1).check(); await page.waitForTimeout(900); },
  async "ed-pick"(page) { await openEd(page); await page.locator("section.tile").filter({ hasText: /Выручка по филиалам|Revenue by branch/ }).locator("button.bar").nth(1).click(); await page.waitForTimeout(1200); },
  async "ed-full"(page) { await openEd(page); await page.getByRole("button", { name: /На весь экран: Страны|Full screen: Страны/ }).click(); await page.waitForTimeout(1500); },
  async "ed-present"(page) { await openEd(page); await page.getByRole("button", { name: /^(Показ|Present)$/ }).click(); await page.waitForTimeout(1200); },
  async "ed-period"(page) { await openEd(page); await page.locator("button[aria-haspopup=dialog]").filter({ hasText: /2026/ }).first().click(); await page.waitForTimeout(600); },
  async "ed-rows"(page) { await openEd(page); await page.locator("section.tile").filter({ hasText: /Выручка по филиалам|Revenue by branch/ }).locator("button.bar").nth(0).click({ button: "right" }); await page.waitForTimeout(300); await page.getByRole("menuitem", { name: /Показать строки|Show rows/ }).click(); await page.waitForTimeout(900); },
  async home(page) { await open(page); },
  async "pick-open"(page) { await open(page); await page.getByRole("button", { name: /^(Данные|Data)/ }).click(); await page.waitForTimeout(700); },
  async "pick-search"(page) { await open(page); await page.getByRole("button", { name: /^(Данные|Data)/ }).click(); await page.getByRole("combobox").fill("order"); await page.waitForTimeout(900); },
  async "pick-3000"(page) { await open(page); await page.getByRole("button", { name: /^(Данные|Data)/ }).click(); await page.waitForTimeout(900); await page.locator(".pk-list").evaluate((e) => { e.scrollTop = 40000; }); await page.waitForTimeout(300); },
  async "pick-chips"(page) {
    await open(page);
    await page.getByRole("button", { name: /^(Данные|Data)/ }).click(); await page.waitForTimeout(600);
    await page.getByRole("combobox").fill("sales"); await page.waitForTimeout(700);
    await page.locator(".pk-o").nth(0).click(); await page.locator(".pk-o").nth(1).click();
    await page.waitForTimeout(200);
  },
  async mention(page) { await open(page); await page.locator("#q-home").click(); await page.keyboard.type("Сколько в @or"); await page.waitForTimeout(900); },
  async "sources-big"(page) { await open(page); await nav(page, "Источники|Sources"); await page.waitForTimeout(700); },
  async sources(page) { await open(page); await nav(page, "Источники|Sources"); await page.locator(".sl .it").first().click(); await page.waitForTimeout(700); },
  async "sources-actions"(page) { await open(page); await nav(page, "Источники|Sources"); await page.locator(".sl .it").first().click(); await page.waitForTimeout(700); await page.locator("details.st").filter({ hasText: "finance.payments" }).hover(); await page.waitForTimeout(200); },
  async "sources-menu"(page) { await open(page); await nav(page, "Источники|Sources"); await page.locator(".sl .it").first().click(); await page.waitForTimeout(700); const row = page.locator("details.st").filter({ hasText: "finance.payments" }); await row.hover(); await row.getByRole("button", { name: /(Ещё действия|More actions)/ }).click(); await page.waitForTimeout(200); },
  async rows(page) { await open(page); await nav(page, "Источники|Sources"); await page.locator(".sl .it").first().click(); await page.waitForTimeout(500); await page.locator("details.st").first().hover(); await page.getByRole("button", { name: /(Посмотреть строки|View rows)/ }).first().click(); await page.waitForTimeout(900); },
  async build(page) { await open(page); await nav(page, "Источники|Sources"); await page.locator(".sl .it").first().click(); await page.waitForTimeout(500); const row = page.locator("details.st").filter({ hasText: "finance.payments" }); await row.hover(); await row.getByRole("button", { name: /Собрать дашборд|Build a dashboard|Ещё действия|More actions/ }).first().click(); const mi = page.getByRole("menuitem", { name: /(Собрать дашборд|Build a dashboard)/ }); if (await mi.count()) await mi.click(); await page.waitForTimeout(2200); },
  async "build-done"(page) { await scenes.build(page); await page.getByRole("button", { name: /^(Собрать|Build)$/ }).click(); await page.waitForTimeout(1500); },
  async "chat-pick"(page) { await open(page); await nav(page, "Выручка в ноябре|Revenue in November"); await page.waitForTimeout(800); await page.getByRole("button", { name: /^(Данные|Data)/ }).last().click(); await page.waitForTimeout(800); },
  async "head-analysis"(page) { await open(page); await nav(page, "Выручка в ноябре|Revenue in November"); await page.evaluate(() => { document.documentElement.dataset.text = "larger"; }); await page.waitForTimeout(800); },
  async "head-dashboard"(page) { await open(page); await nav(page, "Оптовые продажи: за|Wholesale"); await page.evaluate(() => { document.documentElement.dataset.text = "larger"; }); await page.waitForTimeout(800); },
  async "head-sources"(page) { await open(page); await nav(page, "Источники|Sources"); await page.evaluate(() => { document.documentElement.dataset.text = "larger"; }); await page.waitForTimeout(800); },
  async help(page) { await open(page); await nav(page, "Настройки|Settings"); await page.getByRole("button", { name: /(Показать отчёт|Show the report)/ }).click(); await page.waitForTimeout(500); },
};

const browser = await chromium.launch({ channel: "msedge" });
for (const [name, fn] of Object.entries(scenes)) {
  if (only.length && !only.includes(name)) continue;
  for (const theme of THEMES) for (const [w, h] of SIZES) {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1, locale: LANG === "en" ? "en-US" : "ru-RU", colorScheme: theme, timezoneId: "Asia/Almaty" });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => console.log(`[${name}] pageerror: ${e.message}`));
    try { await fn(page); await page.screenshot({ path: join(out, `${name}-${theme}-${w}${LANG === "en" ? "-en" : ""}.png`) }); }
    catch (e) { console.log(`[${name}/${theme}/${w}] ${String(e.message).split("\n")[0]}`); await page.screenshot({ path: join(out, `${name}-${theme}-${w}${LANG === "en" ? "-en" : ""}-FAIL.png`) }).catch(() => {}); }
    await ctx.close();
  }
}
await browser.close();
