// Проверка ОШ-11: нижний пункт левой панели виден целиком при разных размерах окна и текста. Запуск: node dev/probe-side.mjs <порт> [папка снимков]
import { mkdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
const here = dirname(fileURLToPath(import.meta.url));
const { chromium } = createRequire(join(here, "..", "package.json"))("@playwright/test");
const port = process.argv[2] ?? "5199";
const out = process.argv[3] ? resolve(process.argv[3]) : null;
if (out) mkdirSync(out, { recursive: true });
const browser = await chromium.launch({ channel: "msedge" });
let bad = 0;
for (const [w, h] of [[1916, 986], [1366, 728], [1024, 680]]) for (const text of ["normal", "large", "larger"]) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h }, locale: "ru-RU", colorScheme: "light" });
  const page = await ctx.newPage();
  await page.goto(`http://127.0.0.1:${port}/?model`);
  await page.waitForSelector("#win");
  await page.locator(".pr button").first().click();
  await page.locator("#side").waitFor();
  // длинный список анализов: у владельца их было много
  if (process.env.MANY) await page.evaluate(async (n) => { const c = globalThis.__fakeCore; const p = [...c.projects.keys()][0]; for (let i = 0; i < n; i++) await c.handle("analysis.create", { project: p, title: `Анализ номер ${i + 1}, длинное название` }); c.emit({ type: "project.changed", project: p }); }, Number(process.env.MANY));
  await page.evaluate((t) => { if (t !== "normal") document.documentElement.dataset.text = t; }, text);
  await page.waitForTimeout(900);
  const m = await page.evaluate(() => {
    const side = document.getElementById("side").getBoundingClientRect();
    const btns = [...document.querySelectorAll("#side button")];
    const last = btns.at(-1).getBoundingClientRect(); // последняя кнопка — «Настройки»
    const win = document.getElementById("win").getBoundingClientRect();
    const sc = document.getElementById("side"); const inView = last.bottom <= sc.getBoundingClientRect().bottom + 0.5 && last.top >= sc.getBoundingClientRect().top;
    return { inView, sideBottom: Math.round(side.bottom), lastTop: Math.round(last.top), lastBottom: Math.round(last.bottom), winBottom: Math.round(win.bottom), vh: innerHeight, label: btns.at(-1).textContent.trim().slice(0, 14) };
  });
  const clipped = m.lastBottom > m.sideBottom + 0.5 || m.lastBottom > m.vh + 0.5 || m.lastTop < 0 || !m.inView;
  if (clipped) bad++;
  console.log(`${w}x${h} ${text.padEnd(6)} ${clipped ? "ОБРЕЗАН" : "виден  "} последняя «${m.label}» ${m.lastTop}..${m.lastBottom}, панель до ${m.sideBottom}, окно до ${m.winBottom}`);
  if (out) await page.screenshot({ path: join(out, `side-${w}-${text}.png`) });
  await ctx.close();
}
await browser.close();
console.log(bad ? `обрезано в ${bad} случаях` : "везде виден");
