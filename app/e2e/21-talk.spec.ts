// Путь 21 (0.6.0). Разговор на записанных ответах и настоящей службе: вопрос → файл прямо в разговор → исправленный вопрос,
// вкладки, второе подключение модели, команды, поиск по настройкам. Модель и сеть не нужны.
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { normalizeNumber } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { addFileAsNewProject, afterAddFile } from "./ui.ts";

test.use({ agent: "talk-script.json", permissions: ["clipboard-read", "clipboard-write"] });
test("21. разговор: файл в вопрос, исправить, вкладки, модели", async ({ app, dataDir }) => {
  test.setTimeout(240_000);
  const { page } = app;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  const shot = async (name: string) => { if (process.env.E2E_SHOTS) { await page.waitForTimeout(300); await page.screenshot({ path: join(process.env.E2E_SHOTS, `21-${name}.png`) }); } };
  await page.setViewportSize({ width: 1366, height: 728 });
  const sales = join(dataDir, "sales.csv"), plan = join(dataDir, "plan.csv");
  writeFileSync(sales, "region;amount\n" + Array.from({ length: 40 }, (_, i) => `${["Север", "Юг"][i % 2]};${100 + i}`).join("\n"));
  writeFileSync(plan, "region;goal\nСевер;7000\nЮг;5000\nЗапад;3500");
  await app.open();
  await addFileAsNewProject(app, "Разговор", sales);
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Разговор");

  // первый запуск: осталось задать вопрос; закрытые подсказки не возвращаются
  const first = page.getByRole("region", { name: "С чего начать" });
  await expect(first).toBeVisible();
  await first.getByRole("button", { name: "Больше не показывать" }).click();
  await expect(first).toHaveCount(0);

  const field = page.getByRole("textbox", { name: "Вопрос" });
  await field.fill("Сколько продали всего?");
  await field.press("Enter");
  const talk = page.locator("#right");
  await expect(talk.getByText("Всего продано на")).toBeVisible({ timeout: 60_000 });
  const total = Array.from({ length: 40 }, (_, i) => 100 + i).reduce((a, b) => a + b, 0);
  expect(normalizeNumber(await talk.locator(".ans button.n").first().innerText())).toContain(String(total));
  // ход работы свёрнут, под ответом видно, кто отвечал; пояснение шага без чисел модели
  await expect(talk.locator("details.work")).toHaveCount(1);
  await expect(talk.locator(".tfoot")).toContainText("script");
  await talk.locator("details.work > summary").click();
  await expect(talk.locator(".anote")).toContainText("Сначала посчитаю итог");
  await expect(talk.locator(".anote")).not.toContainText("999");
  await talk.getByRole("button", { name: "Скопировать ответ" }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toMatch(/^Всего продано на [\d\s\u00a0\u202f]+/);

  // кнопки под полем не наезжают друг на друга ни при какой ширине панели
  for (const width of [1100, 1366, 1456, 1700]) {
    await page.setViewportSize({ width, height: 728 });
    const boxes = await talk.locator(".comp .row > *").evaluateAll((els) => els.filter((e) => getComputedStyle(e).position !== "absolute").map((e) => { const r = e.getBoundingClientRect(); return { l: r.left, r: r.right }; }));
    for (let i = 1; i < boxes.length; i++) expect(boxes[i]!.l, `ширина ${width}, кнопка ${i}`).toBeGreaterThanOrEqual(boxes[i - 1]!.r - 0.5);
    const comp = (await talk.locator(".comp").boundingBox())!;
    expect(boxes.at(-1)!.r).toBeLessThanOrEqual(comp.x + comp.width);
  }
  await page.setViewportSize({ width: 1366, height: 728 });

  // файл прямо в разговор: тот же мастер, потом таблица выбрана для вопроса
  app.answers.file = plan;
  await talk.getByRole("button", { name: "Добавить файл" }).click();
  const wiz = page.getByRole("dialog", { name: "Новый файл для вопроса" });
  await expect(wiz.getByRole("heading", { name: "Колонки и их типы" })).toBeVisible({ timeout: 60_000 });
  await shot("file");
  await wiz.getByRole("button", { name: "Добавить файл" }).click();
  await expect(wiz).toHaveCount(0, { timeout: 60_000 });
  await expect(talk.locator(".pk-chip")).toHaveText(["plan"]);
  const q2 = talk.locator("#q-chat");
  await q2.fill("А какой план?");
  await q2.press("Enter");
  await expect(talk.getByText("План на год")).toBeVisible({ timeout: 60_000 });

  // исправить вопрос: прежний сворачивается, ответ новый
  await talk.getByText("А какой план?").hover();
  await talk.getByRole("button", { name: "Исправить вопрос" }).last().click();
  const fix = talk.getByRole("textbox", { name: "Исправленный вопрос" });
  await fix.fill("Какой самый большой план?");
  await fix.press("Enter");
  await expect(talk.getByText("Самый большой план")).toBeVisible({ timeout: 60_000 });
  await expect(talk.locator("details.oldturn")).toHaveCount(1);
  await expect(talk.locator("details.oldturn")).not.toHaveAttribute("open", "");
  await shot("fixed");

  // вкладки: анализ остался вкладкой, закрывается, выход ведёт на начало
  const tabs = page.getByRole("navigation", { name: "Открытые вкладки" });
  await expect(tabs.getByRole("button", { name: /^Сколько продали всего/ })).toHaveAttribute("aria-current", "page");

  // второе подключение: свой сервер, цен нет — программа просит; потом выбор у поля вопроса
  await page.getByRole("button", { name: "Настройки", exact: true }).click();
  await page.getByRole("button", { name: "Добавить подключение" }).click();
  await page.getByRole("button", { name: /^Другой адрес/ }).click();
  await page.getByLabel("Адрес", { exact: true }).fill("http://127.0.0.1:9/v1");
  await page.getByLabel("Или впишите название модели").fill("second");
  await page.getByRole("button", { name: "Сохранить", exact: true }).click();
  await page.getByRole("button", { name: "Сервер свой, платить не за что" }).click();
  await shot("model");
  await page.getByRole("button", { name: "Сохранить", exact: true }).click();
  await expect(page.locator(".mdc")).toHaveCount(2);
  await page.getByRole("searchbox", { name: "Найти настройку" }).fill("масштаб");
  await expect(page.getByRole("heading", { name: "Вид и язык" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Расходы" })).toBeHidden();
  await tabs.getByRole("button", { name: /^Сколько продали всего/ }).click();
  await talk.getByRole("button", { name: /^Модель:/ }).click();
  await page.getByRole("menuitemradio", { name: "second" }).click();
  await expect(talk.getByRole("button", { name: "Модель: second" })).toBeVisible();
  await q2.fill("/");
  await expect(page.getByRole("listbox", { name: "Команды" }).getByRole("option")).toHaveCount(7);
  await q2.press("Escape");
  await q2.fill("");
  await page.keyboard.press("Control+/");
  await expect(page.getByRole("heading", { name: "Горячие клавиши" })).toBeInViewport();

  // перезапуск окна: разговор, порядок и свёрнутый вариант на месте; вкладка закрывается
  await page.reload();
  await page.getByRole("button", { name: /^Разговор/ }).first().click();
  await tabs.getByRole("button", { name: /^Сколько продали всего/ }).click();
  await expect(talk.locator(".turn > .mew .me")).toHaveText(["Сколько продали всего?", "А какой план?", "Какой самый большой план?"]);
  await tabs.getByRole("button", { name: /^Закрыть вкладку/ }).click();
  await expect(tabs).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible();
  expect(errors).toEqual([]);
});
