// Картинки инструкции и страницы проекта: снимаются с настоящей службы на учебном проекте, на двух языках.
// Запуск: GUIDE_SHOTS=1 npx playwright test 19-guide, затем npm run guide. В обычном прогоне пропускается.
import { copyFileSync } from "node:fs";
import { join } from "node:path";
import type { Page } from "@playwright/test";
import { en } from "../src/i18n/en.ts";
import { ru } from "../src/i18n/ru.ts";
import { writeSalesCsv } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { ROOT } from "./stack.ts";

test.use({ viewport: { width: 1333, height: 709 }, deviceScaleFactor: 1.5 });
const NAMES = { ru: { why: "Почему просел июнь", dash: "Прокат за период", data: "Данные", weeks: "Выручка по неделям", present: "Показ", rentals: "Прокат" },
  en: { why: "Why June fell", dash: "Rentals for the period", data: "Data", weeks: "Revenue by week", present: "Present", rentals: "Rentals" } };

for (const lang of ["ru", "en"] as const) {
  test(`19. картинки инструкции (${lang})`, async ({ app, dataDir }) => {
    test.skip(!process.env.GUIDE_SHOTS, "только по просьбе: GUIDE_SHOTS=1");
    const { page } = app, n = NAMES[lang], dict = (lang === "ru" ? ru : en) as Record<string, string>;
    const T = (k: string) => { if (!dict[k]) throw new Error(`нет текста ${k}`); return dict[k]!; };
    const out = join(ROOT, "docs", "guide", "img", lang), pub = join(ROOT, "public", "docs", "images"), tail = lang === "ru" ? ".ru.png" : ".png";
    const shot = async (name: string, to?: string) => {
      await expect(page.locator(".sk")).toHaveCount(0); await page.waitForTimeout(700);
      await page.screenshot({ path: join(out, `${name}.png`) });
      if (to) copyFileSync(join(out, `${name}.png`), join(pub, to + tail));
    };
    const nav = page.locator("#side"), go = (name: string) => nav.getByRole("button", { name, exact: true }).first().click();
    const quiet = async (p: Page) => { await p.locator("#toasts button").last().click({ timeout: 1500 }).catch(() => {}); await p.mouse.move(700, 8); };
    await app.open();
    if (lang === "en") { await page.getByRole("button", { name: ru["nav.settings"] }).click(); await page.getByRole("button", { name: "English" }).click(); await page.getByRole("button", { name: T("settings.toProjects") }).click(); }
    await expect(page.getByRole("heading", { name: T("start.title"), level: 1 })).toBeVisible(); await shot("start");
    await page.getByRole("button", { name: new RegExp(`^${T("start.files")}`) }).click(); await shot("new-project");
    await page.getByRole("button", { name: T("new.connectDb") }).click(); await shot("postgres");
    await app.open();
    await page.getByRole("button", { name: new RegExp(`^${T("start.files")}`) }).click();
    app.answers.file = join(dataDir, "sales.csv"); writeSalesCsv(app.answers.file);
    await page.getByRole("button", { name: T("new.pickFiles") }).click();
    await expect(page.getByRole("heading", { name: T("wiz.columns"), level: 2 })).toBeVisible({ timeout: 60_000 }); await shot("file-wizard");

    await app.open();
    await page.getByRole("button", { name: new RegExp(`^${T("start.demo")}`) }).first().click();
    await expect(nav.getByRole("button", { name: n.why, exact: true })).toBeVisible({ timeout: 90_000 });
    await expect(page.locator("#main .spin")).toHaveCount(0, { timeout: 60_000 }); await quiet(page);
    await go(T("nav.home")); await shot("home");
    await nav.getByRole("button", { name: T("build.entry") }).click();
    await page.getByRole("dialog").getByRole("option", { name: /rentals/ }).first().click();
    await expect(page.getByRole("dialog").getByRole("checkbox").first()).toBeVisible({ timeout: 60_000 }); await shot("build");
    await page.keyboard.press("Escape");
    await go(n.why); await quiet(page); await shot("analysis");
    await page.getByRole("button", { name: new RegExp(`^${T("params.title")}:`) }).click(); await shot("period"); await page.keyboard.press("Escape");
    await page.locator("#main").getByRole("button", { name: /57[\s,\u00a0\u202f]857/ }).first().click();
    const pass = page.getByRole("complementary", { name: T("passport.title") });
    await expect(pass).toBeVisible(); await shot("passport", "hero");
    await pass.screenshot({ path: join(pub, "passport" + tail) });
    await page.getByRole("button", { name: T("passport.close") }).click();
    await page.getByRole("button", { name: T("analysis.export"), exact: true }).click(); await shot("export"); await page.keyboard.press("Escape");
    await go(T("nav.sources")); await page.locator("#main").getByRole("button", { name: new RegExp(`^${n.rentals}`) }).first().click(); await shot("sources", "sources");
    await nav.getByRole("button", { name: new RegExp(`^${T("nav.knowledge")}`) }).click(); await shot("knowledge", "knowledge");
    await go(T("nav.journal")); await shot("journal");
    await go(T("nav.settings")); await shot("settings-model");
    await page.locator(".sty").scrollIntoViewIfNeeded(); await page.locator(".sty").evaluate((e) => e.scrollIntoView({ block: "center" })); await shot("styles");

    await go(n.dash); await quiet(page); await shot("dashboard");
    await page.getByRole("button", { name: n.present, exact: true }).click(); await shot("present"); await page.keyboard.press("Escape");
    const weeks = page.locator("section.tile", { hasText: n.weeks }).first();
    await weeks.hover(); await weeks.getByRole("button", { name: T("tb.edit").replace("{title}", n.weeks) }).click();
    await page.getByRole("form").getByRole("tab", { name: T("tb.tab.look"), exact: true }).click(); await shot("editor");
    await page.getByRole("button", { name: T("tb.close") }).click();
    // сборка на второй странице
    await page.getByRole("main").getByRole("button", { name: T("add.title"), exact: true }).click();
    await page.getByRole("menuitem", { name: T("page.add") }).click();
    await page.getByRole("main").getByRole("button", { name: new RegExp(`^${T("add.build")}`) }).click();
    await page.getByRole("dialog").getByRole("option", { name: /rentals/ }).first().click();
    const form = page.getByRole("form"), what = form.getByRole("combobox", { name: T("tb.measures") }).first();
    await expect(what).toBeVisible({ timeout: 60_000 });
    await what.selectOption("amount");
    await expect(page.locator("section.tile .echart, section.tile .bars").first()).toBeVisible({ timeout: 60_000 });
    await form.getByRole("button", { name: /station_code/ }).first().click(); await page.waitForTimeout(2500); await quiet(page);
    await shot("tile", "dashboard");
  });

  // выбор данных виден только при подключённой модели: здесь вместо неё записанный сценарий, без ключа и сети
  test.describe(`с моделью (${lang})`, () => {
    test.use({ agent: `dash-guide.${lang}.json` });
    test(`19. картинка выбора данных (${lang})`, async ({ app }) => {
      test.skip(!process.env.GUIDE_SHOTS, "только по просьбе: GUIDE_SHOTS=1");
      const { page } = app, n = NAMES[lang], dict = (lang === "ru" ? ru : en) as Record<string, string>;
      await app.open();
      if (lang === "en") { await page.getByRole("button", { name: ru["nav.settings"] }).click(); await page.getByRole("button", { name: "English" }).click(); await page.getByRole("button", { name: dict["settings.toProjects"] }).click(); }
      await page.getByRole("button", { name: new RegExp(`^${dict["start.demo"]}`) }).first().click();
      const nav = page.locator("#side");
      await expect(nav.getByRole("button", { name: n.why, exact: true })).toBeVisible({ timeout: 90_000 });
      await expect(page.locator("#main .spin")).toHaveCount(0, { timeout: 60_000 });
      await nav.getByRole("button", { name: dict["nav.home"], exact: true }).first().click();
      await page.getByRole("button", { name: new RegExp(`^${n.data}`) }).first().click();
      await expect(page.getByRole("option", { name: /rentals/ }).first()).toBeVisible({ timeout: 15_000 });
      await page.locator("#toasts button").last().click({ timeout: 1500 }).catch(() => {});
      await page.waitForTimeout(700);
      await page.screenshot({ path: join(ROOT, "docs", "guide", "img", lang, "pick.png") });
      // чат дашборда: список изменений ждёт согласия
      await page.keyboard.press("Escape");
      await nav.getByRole("button", { name: dict["item.newDash"], exact: true }).first().click();
      await page.getByRole("dialog").getByRole("textbox").fill(n.rentals); await page.getByRole("dialog").getByRole("button", { name: dict["common.create"] }).click();
      await expect(page.getByRole("heading", { name: dict["dc.empty"] })).toBeVisible(); // на начале проекта такое же поле
      const field = page.getByRole("textbox", { name: dict["composer.label"] });
      await field.fill(lang === "ru" ? "Сумма по месяцам, первые 10 станций, сравнение с прошлым периодом" : "Amount by month, top 10 stations, comparison with the previous period"); await field.press("Enter");
      await expect(page.getByRole("group", { name: dict["dc.board.ask"] })).toBeVisible({ timeout: 60_000 }); await page.mouse.move(700, 8); await page.waitForTimeout(700);
      await page.screenshot({ path: join(ROOT, "docs", "guide", "img", lang, "chat.png") });
    });
  });

  // разговор: ответ, модель под ним, вкладка
  test.describe(`разговор (${lang})`, () => {
    test.use({ agent: `talk-guide.${lang}.json` });
    test(`19. картинка разговора (${lang})`, async ({ app }) => {
      test.skip(!process.env.GUIDE_SHOTS, "только по просьбе: GUIDE_SHOTS=1");
      const { page } = app, n = NAMES[lang], dict = (lang === "ru" ? ru : en) as Record<string, string>;
      await app.open();
      if (lang === "en") { await page.getByRole("button", { name: ru["nav.settings"] }).click(); await page.getByRole("button", { name: "English" }).click(); await page.getByRole("button", { name: dict["settings.toProjects"] }).click(); }
      await page.getByRole("button", { name: new RegExp(`^${dict["start.demo"]}`) }).first().click();
      const nav = page.locator("#side"), talk = page.locator("#right"), ask = lang === "ru" ? ["Сколько принёс прокат за всё время?", "А какая поездка самая дорогая?"] : ["How much did rentals bring in total?", "Which rental was the most expensive?"];
      await expect(nav.getByRole("button", { name: n.why, exact: true })).toBeVisible({ timeout: 90_000 });
      await expect(page.locator("#main .spin")).toHaveCount(0, { timeout: 60_000 });
      await nav.getByRole("button", { name: n.why, exact: true }).click();
      for (const [i, q] of ask.entries()) {
        await page.locator("#q-chat").fill(q); await page.locator("#q-chat").press("Enter");
        await expect(talk.locator(".ans")).toHaveCount(i + 1, { timeout: 60_000 });
      }
      await page.locator("#toasts button").last().click({ timeout: 1500 }).catch(() => {});
      await page.mouse.move(600, 8); await page.waitForTimeout(700);
      await page.screenshot({ path: join(ROOT, "docs", "guide", "img", lang, "talk.png") });
    });
  });
}
