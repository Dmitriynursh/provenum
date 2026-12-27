// Проверка настоящего приложения: запускает provenum.exe с пустой папкой данных, проходит учебный проект через его собственное
// окно (WebView2, порт отладки только на 127.0.0.1), закрывает окно и смотрит, что ничего не осталось.
// node check-app.mjs <provenum.exe> <папка для снимков>
import { chromium } from "@playwright/test";
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

const exe = resolve(process.argv[2]), shots = resolve(process.argv[3] ?? "shots");
// CHECK_DATA_DIR: папка данных, которую проверка не удаляет (для проверки обновления); CHECK_REOPEN=1: только открыть и найти прежнюю заметку
const keep = !!process.env.CHECK_DATA_DIR, reopen = !!process.env.CHECK_REOPEN;
const dir = keep ? resolve(process.env.CHECK_DATA_DIR) : mkdtempSync(join(tmpdir(), "provenum-app-"));
mkdirSync(dir, { recursive: true });
mkdirSync(shots, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const port = await new Promise((ok) => { const s = createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => ok(p)); }); });
let bad = 0;
const check = (name, ok, more = "") => { if (!ok) bad++; console.log(`${ok ? "да " : "НЕТ"} ${name}${more ? ` (${more})` : ""}`); };
/** Процессы этого запуска: само приложение, ядро и помощники лежат в папке программы. */
const alive = () => {
  const root = dirname(exe).replaceAll("'", "''"), data = dir.replaceAll("'", "''");
  const out = execFileSync("powershell", ["-NoProfile", "-Command", `Get-CimInstance Win32_Process | ? { ($_.ExecutablePath -like '${root}\\*' -or $_.ExecutablePath -like '${data}\\*' -or ($_.Name -eq 'msedgewebview2.exe' -and $_.CommandLine -like '*${data}*')) } | % { "$($_.ProcessId) $($_.Name)" }`], { encoding: "utf8" });
  return out.split(/\r?\n/).filter(Boolean);
};

const env = { ...process.env, PROVENUM_APPDATA: join(dir, "данные"), PROVENUM_DOCUMENTS: join(dir, "Мои проекты"),
  WEBVIEW2_USER_DATA_FOLDER: join(dir, "webview"), WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${port}` };
let t0 = Date.now(), app, code, browser;
const since = () => `${((Date.now() - t0) / 1000).toFixed(1)} с`;
const start = async () => {
  t0 = Date.now(); code = undefined; browser = undefined;
  const me = app = spawn(exe, [], { env, stdio: "ignore" });
  me.on("exit", (c) => { if (me === app) code = c ?? -1; });
  for (let i = 0; i < 120 && !browser; i++) { try { browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`); } catch { await sleep(250); } }
};
const closed = async () => { for (let i = 0; i < 160 && code === undefined; i++) await sleep(250); return code === 0; };
/** Страница появляется не сразу после подключения: ждём до 30 с. */
const firstPage = async () => {
  for (let i = 0; i < 120; i++) { const p = browser?.contexts()[0]?.pages()[0]; if (p) return p; await sleep(250); }
  throw new Error("окно подключилось, но страница не появилась за 30 с");
};
/** Процессы WebView2 завершаются не мгновенно после закрытия окна: ждём до 20 с и говорим, сколько ждали. */
const settle = async () => {
  const t = Date.now();
  while (Date.now() - t < 20_000 && alive().length) await sleep(500);
  return `ждали ${((Date.now() - t) / 1000).toFixed(1)} с`;
};
const cross = (page) => page.getByRole("button", { name: /^(Закрыть окно|Close window)$/ }).click();
/** Кнопка правки заметки: в 0.1.0 стояла рядом с текстом, с 0.2.0 лежит в меню «…» шага. Проверка обновления запускает обе версии. */
const editNote = async (page) => {
  const plain = page.getByRole("button", { name: "Править текст" }).first();
  if (await plain.isVisible().catch(() => false)) return plain.click();
  await page.locator("section.blk.text").filter({ hasText: "Это учебный анализ" }).locator("button[aria-haspopup=menu]").click({ timeout: 15_000 });
  await page.getByRole("menuitem", { name: "Править текст" }).click({ timeout: 5_000 });
};
/** При сбое: снимок и текст экрана, иначе причину не понять. */
const tell = async (what) => {
  const p = browser?.contexts()[0]?.pages()[0];
  if (!p) return;
  await p.screenshot({ path: join(shots, `app-fail-${what}.png`) }).catch(() => {});
  console.log("на экране:", (await p.locator("body").innerText().catch(() => "")).slice(0, 700).replace(/\n+/g, " | "));
};
try {
  await start();
  check("окно открылось", !!browser, since());
  if (reopen) {
    const note0 = readFileSync(join(dir, "note.txt"), "utf8"), pg = await firstPage();
    await pg.getByRole("button", { name: /Учебный проект|Sample project/ }).first().click({ timeout: 60_000 });
    await pg.getByRole("navigation").getByRole("button", { name: "Прокат: первый анализ", exact: true }).click({ timeout: 60_000 });
    check("проект и заметка на месте", await pg.getByText(note0).first().waitFor({ timeout: 30_000 }).then(() => true, () => false), since());
    await cross(pg);
    check("программа закрылась сама", await closed(), `код ${code}`);
    const w1 = await settle();
    check("процессов не осталось", alive().length === 0, `${w1}; ${alive().join(", ")}`);
  } else {
  const page = await firstPage();
  await sleep(300); const errors = []; page.on("pageerror", (e) => errors.push(String(e))); page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  const demo = page.getByRole("button", { name: /Учебный проект|Sample project/ });
  await demo.waitFor({ timeout: 60_000 }).catch(async () => {
    check("первый экран готов", false, page.url());
    console.log("на экране:", (await page.locator("body").innerText().catch(() => "")).slice(0, 600));
    console.log("ошибки:", errors.slice(0, 8).join("\n"), "| процессы:", alive().join(", "));
    await page.screenshot({ path: join(shots, "app-fail.png") }).catch(() => {});
    throw new Error("первый экран не появился");
  });
  check("первый экран готов", true, since());
  check("адрес окна свой, не сервер разработки", /tauri\.localhost/.test(page.url()), page.url());
  await page.screenshot({ path: join(shots, "app-1-start.png") });
  if (process.env.CHECK_SIZE) { // только новая версия: прежние открывались больше экрана
    const box = () => page.evaluate(() => ({ x: screenX, y: screenY, w: innerWidth, h: innerHeight, l: screen.availLeft ?? 0, t: screen.availTop ?? 0, aw: screen.availWidth, ah: screen.availHeight }));
    const inside = (b) => b.x >= b.l - 1 && b.y >= b.t - 1 && b.x + b.w <= b.l + b.aw + 1 && b.y + b.h <= b.t + b.ah + 1;
    const b1 = await box();
    check("окно целиком на экране", inside(b1), JSON.stringify(b1));
    await page.getByRole("button", { name: /^(Развернуть|Maximize)$/ }).click();
    await sleep(700);
    const b2 = await box();
    check("развёрнутое окно не заходит за край и под панель задач", inside(b2) && b2.h >= b2.ah - 2, JSON.stringify(b2));
    await page.screenshot({ path: join(shots, "app-1-max.png") });
    await page.getByRole("button", { name: /^(Вернуть размер|Restore)$/ }).click();
    await sleep(400);
  }
  await demo.click();
  const nav = page.getByRole("navigation").getByRole("button", { name: "Прокат: первый анализ", exact: true });
  await nav.waitFor({ timeout: 180_000 });
  check("учебный проект загружен", true, since());
  await nav.click();
  const cells = page.getByRole("region", { name: "Всего за период" }).getByRole("row").nth(1).getByRole("cell");
  const clean = async (i) => (await cells.nth(i).innerText()).replace(/[\s\u00a0\u202f]/g, "");
  await cells.first().waitFor({ timeout: 60_000 });
  const t2 = Date.now();
  while (Date.now() - t2 < 30_000 && !(await clean(0))) await sleep(200); // ячейки появляются раньше чисел
  check("числа учебного проекта верные", (await clean(0)) === "2490" && (await clean(1)).startsWith("240184"), `${await clean(0)}; ${await clean(1)}; ждали ${Date.now() - t2} мс`);
  await sleep(1200);
  await page.screenshot({ path: join(shots, "app-2-analysis.png") });
  await page.getByRole("navigation").getByRole("button", { name: "Прокат за период", exact: true }).click();
  await sleep(2500);
  await page.screenshot({ path: join(shots, "app-3-dashboard.png") });
  check("ошибок в окне нет", errors.length === 0, errors.slice(0, 3).join(" | "));
  const during = alive();
  check("ядро работает отдельным процессом", during.some((x) => /python\.exe/i.test(x)), during.join(", "));
  // несохранённая заметка: закрытие спрашивает и ничего не теряет
  const note = `Проверка закрытия ${Date.now()}`;
  await nav.click();
  await editNote(page);
  const field = page.getByRole("textbox").filter({ hasText: "Это учебный анализ" }).first();
  await field.fill(`Это учебный анализ. ${note}`);
  await cross(page);
  const ask = page.getByRole("dialog", { name: "Не всё сохранено" });
  check("закрытие с несохранённой заметкой спрашивает", await ask.waitFor({ timeout: 15_000 }).then(() => true, () => false) && code === undefined);
  await page.screenshot({ path: join(shots, "app-4-close.png") });
  await ask.getByRole("button").filter({ hasNotText: /закрыть/i }).first().click();
  check("набранный текст на месте", (await field.inputValue()).includes(note));
  await page.getByRole("button", { name: "Сохранить", exact: true }).first().click();
  await page.getByText(note).first().waitFor({ timeout: 15_000 });
  writeFileSync(join(dir, "note.txt"), note);
  const t1 = Date.now();
  await cross(page);
  check("программа закрылась сама", await closed(), `${((Date.now() - t1) / 1000).toFixed(1)} с, код ${code}`);
  const w2 = await settle();
  check("после первого закрытия процессов не осталось", alive().length === 0, `${w2}; ${alive().join(", ")}`);
  // повторный запуск с теми же данными
  await start();
  const again = await firstPage();
  await again.getByRole("button", { name: /Учебный проект/ }).first().click({ timeout: 60_000 });
  await again.getByRole("navigation").getByRole("button", { name: "Прокат: первый анализ", exact: true }).click({ timeout: 60_000 });
  check("заметка сохранилась после повторного запуска", await again.getByText(note).first().waitFor({ timeout: 30_000 }).then(() => true, () => false), since());
  await cross(again);
  check("второе закрытие", await closed(), `код ${code}`);
  const w3 = await settle();
  const left = alive();
  check("процессов не осталось", left.length === 0, `${w3}; ${left.join(", ")}`);
  const prof = join(dir, "данные", "profiles");
  check("профилей изоляции не осталось", !existsSync(prof) || readdirSync(prof).filter((x) => x.endsWith(".json")).length === 0);
  }
} catch (e) { bad++; console.log("НЕТ", String(e).split("\n").slice(0, 4).join(" ")); await tell(reopen ? "reopen" : "run");
} finally {
  if (code === undefined) app?.kill();
  await browser?.close().catch(() => {});
  await sleep(500);
  if (!keep) try { rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 }); } catch (e) { console.log("папка проверки не удалена:", dir, String(e).slice(0, 100)); }
}
console.log(bad ? `не прошло: ${bad}` : "всё прошло");
process.exit(bad ? 1 : 0);
