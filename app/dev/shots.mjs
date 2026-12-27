// Снимки окна на НАСТОЯЩЕЙ службе с учебным проектом в чистой временной папке (настоящие папки Provenum не трогаются).
// Запуск: node dev/shots.mjs [список.json] [папка-для-снимков]
//   список.json по умолчанию app/dev/shots.json: [{ "name": "analysis", "lang": "ru", "theme": "dark", "actions": [...] }, ...]
//   имя файла: <папка>/<язык>/<name>.png (так их ждёт инструкция: img/<язык>/<name>.png), масштаб 2.
// Действия (всё по видимым названиям, регулярные выражения без учёта регистра):
//   { "clickNum": true }           первое число с точкой источника (откроет паспорт)
//   { "pickFile": true }           подставить тестовый CSV в окно выбора файла (для снимка мастера)
//   { "demo": true }              открыть учебный проект (при первом запуске создаёт его и ждёт загрузки данных)
//   { "nav": "Источники|Sources" } кнопка левой панели       { "click": "..." } кнопка по названию
//   { "css": "селектор" }          первый подходящий элемент
//   { "clickText": "..." }         любой элемент по тексту    { "fill": ["подпись", "значение"] }
//   { "press": "Control+k" }       { "wait": 500 }            { "scroll": "css-селектор" }
//   { "viewport": [1536, 816] }    { "panel": "R" } переключить панель
// SHOT_THEMES=dark,light снимает каждый экран в обеих темах (имя файла <name>-<тема>.png).
// Разговор с агентом без модели не снимается и не подделывается: в списке его нет.
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { WINDOW_ORIGIN, cleanup, startBridge, startVite } from "../e2e/stack.ts";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(here, "..", "package.json"));
const { chromium } = require("@playwright/test");
const spec = JSON.parse(readFileSync(resolve(process.argv[2] ?? join(here, "shots.json")), "utf8"));
const out = resolve(process.argv[3] ?? join(here, "..", "..", ".shots", "guide"));
const SKELETON = ".sk";
const re = (s) => new RegExp(s, "i");

// у каждого языка своя служба и папка: язык хранится в настройках, учебный проект создаётся на языке программы
const vite = await startVite();
const stacks = {};
const stackFor = async (lang0, agent) => { // agent: поле вопроса видно, как при подключённой модели; отвечает записанный сценарий, вопросов снимок не задаёт
  const lang = agent ? `${lang0}-agent` : lang0;
  if (stacks[lang]) return stacks[lang];
  for (const k of Object.keys(stacks)) stacks[k].bridge.stop();
  const data = mkdtempSync(join(tmpdir(), `provenum-shots-${lang}-`));
  if (agent) {
    mkdirSync(join(data, "appdata"), { recursive: true });
    writeFileSync(join(data, "appdata", "model.json"), JSON.stringify({ provider: "openai_compat", model: "script", baseUrl: "http://127.0.0.1:9/v1", turnLimit: "1", monthLimit: "10", price: { input: "0", cached: "0", output: "0" }, tested: true }));
  }
  return (stacks[lang] = { data, bridge: await startBridge(data, agent ? { PROVENUM_DEV_AGENT: "app/dev/agent-script.json" } : {}) });
};
const browser = await chromium.launch({ channel: "msedge", args: ["--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests"] });
let code = 0;
try {
  const themes = (process.env.SHOT_THEMES ?? "").split(",").filter(Boolean);
  const jobs = themes.length ? spec.flatMap((s) => themes.map((th) => ({ ...s, theme: th, file: `${s.name}-${th}` }))) : spec.map((s) => ({ ...s, file: s.name }));
  jobs.sort((a, b) => b.lang.localeCompare(a.lang) || Number(!!a.agent) - Number(!!b.agent)); // языки по очереди: одновременно живёт одна служба
  for (const s of jobs) {
    const st = await stackFor(s.lang, s.agent), { data, bridge } = st;
    const ctx = await browser.newContext({ viewport: { width: 1536, height: 816 }, deviceScaleFactor: 2, locale: s.lang === "ru" ? "ru-RU" : "en-US", colorScheme: s.theme ?? "dark", timezoneId: s.lang === "ru" ? "Europe/Moscow" : "Europe/London" });
    await ctx.route(`${WINDOW_ORIGIN}/**`, (r) => r.continue({ url: r.request().url().replace(WINDOW_ORIGIN, `http://127.0.0.1:${vite.port}`) }));
    const page = await ctx.newPage();
    // окно выбора файла в режиме моста — prompt: отвечаем путём к своему тестовому файлу (как в e2e)
    let answer = "";
    page.on("dialog", (d) => void d.accept(d.type() === "prompt" ? answer : undefined));
    await page.goto(`${WINDOW_ORIGIN}/?bridge=${bridge.port}&key=${bridge.key}`);
    await page.waitForSelector("#win");
    await page.getByRole("heading", { level: 1 }).first().waitFor({ timeout: 60_000 });
    if (s.lang === "en" && !st.english) { // служба берёт язык у Windows: переключаем в настройках, дальше он сохраняется
      const sw = page.getByRole("button", { name: "Настройки" });
      if (await sw.count()) {
        await sw.first().click();
        await page.getByRole("button", { name: "English" }).click();
        await page.getByRole("button", { name: /To the project list/i }).first().click();
        await page.waitForTimeout(500);
      }
      st.english = true;
    }
    for (const a of s.actions ?? []) {
      if (a.demo) {
        const start = page.getByRole("button", { name: re("Учебный проект|Sample project") });
        if (await start.count()) await start.first().click(); else await page.locator(".pr button").first().click();
        await page.locator("#side").waitFor({ timeout: 120_000 });
        await page.waitForFunction(() => document.querySelectorAll("#side button").length > 6, null, { timeout: 180_000 });
        // данные учебного проекта догружаются: ждём, пока крутилки исчезнут и в левой панели появится дашборд
        await page.waitForFunction(() => !document.querySelector("#main .spin") && document.querySelectorAll("#side h2 + button svg, #side h2 + button").length > 0 && [...document.querySelectorAll("#side h2")].some((h) => h.nextElementSibling?.tagName === "BUTTON" && h.nextElementSibling.querySelector("svg")), null, { timeout: 240_000 });
        await page.waitForTimeout(2500);
      } else if (a.pickFile) {
        answer = join(data, "sales.csv");
        writeFileSync(answer, s.lang === "ru"
          ? "\ufeffДата;Регион;Сумма\r\n05.01.2025;Север;1 250,50\r\n17.01.2025;Юг;980,25\r\n03.02.2025;Север;1 410,00\r\nИтого;;3 640,75\r\n"
          : "\ufeffDate,Region,Amount\r\n2025-01-05,North,1250.50\r\n2025-01-17,South,980.25\r\n2025-02-03,North,1410.00\r\nTotal,,3640.75\r\n");
      } else if (a.nav) await page.locator("#side button").filter({ hasText: re(a.nav) }).first().click();
      else if (a.click) await page.getByRole("button", { name: re(a.click) }).first().click();
      else if (a.clickNum) { await page.locator(".lead .n, .kp .n, td .n").first().click(); }
      else if (a.css) await page.locator(a.css).first().click();
      else if (a.clickText) await page.getByText(re(a.clickText)).first().click();
      else if (a.fill) await page.getByLabel(re(a.fill[0])).first().fill(a.fill[1]);
      else if (a.press) await page.keyboard.press(a.press);
      else if (a.scroll) await page.locator(a.scroll).first().scrollIntoViewIfNeeded();
      else if (a.viewport) await page.setViewportSize({ width: a.viewport[0], height: a.viewport[1] });
      else if (a.panel) await page.keyboard.press(a.panel === "L" ? "Control+b" : "Control+Alt+b");
      if (a.wait) await page.waitForTimeout(a.wait);
      await page.waitForTimeout(a.demo ? 0 : 500);
    }
    if (s.actions?.at(-1)?.nav) await page.mouse.move(640, 26); // меню слева могло сдвинуться под мышью: лишняя подсветка на снимке
    // серые заготовки на месте данных: снимаем только когда всё загрузилось
    await page.waitForFunction((q) => !document.querySelector(q), SKELETON, { timeout: 60_000 });
    await page.waitForTimeout(700);
    mkdirSync(join(out, s.lang), { recursive: true });
    await page.screenshot({ path: join(out, s.lang, `${s.file}.png`) });
    console.log(`${s.lang}/${s.file}`);
    await ctx.close();
  }
} catch (e) { console.error(e); code = 1; }
finally { await browser.close(); for (const k of Object.values(stacks)) k.bridge.stop(); vite.stop(); for (const k of Object.values(stacks)) cleanup(k.data); }
process.exit(code);
