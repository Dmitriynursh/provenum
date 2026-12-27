// Путь 6. Английский язык: на посещённых экранах нет русских слов, кроме данных пользователя.
// Данные тут английские (файл, имя проекта), поэтому любое русское слово на экране — непереведённый текст.
// Тексты службы переводятся (в работе), поэтому ниже список известных исключений: слово из списка не считается падением,
// но слово, которого в списке нет, считается. Когда служба переведена, список должен опустеть.
import { join } from "node:path";
import { writeFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { en } from "../src/i18n/en.ts";
import { runAgain } from "./ui.ts";
import { expect, test } from "./fixtures.ts";

const T = (k: keyof typeof en): string => String(en[k]);

/** Известные исключения. Первый — не ошибка: название языка пишется на нём самом. Остальные — тексты службы, которые ещё не переведены
 *  (перевод в работе); сюда вписаны фразы, найденные первым прогоном. Слова фраз считаются известными, любое другое русское слово падает. */
export const KNOWN_UNTRANSLATED: { phrase: string; why: string }[] = [
  { phrase: "Русский", why: "переключатель языка: название языка на самом языке" },
  { phrase: "Найдено строк «Итого/Всего»: 1; без ответа они были бы выброшены или посчитаны дважды Исключить такие строки Оставить", why: "служба: вопрос мастера файла" },
  { phrase: "Единицы и валюты Нельзя сказать, смешаны ли единицы: sales, колонка amount Знаний о таблицах нет (режим без знаний или таблицы не изучены) Изучите таблицу и отметьте колонку единицы или валюты, либо запишите отбор валюты простым условием Не проверено", why: "служба: находка проверки единиц" },
  { phrase: "Запрос не разобран Исправьте синтаксис", why: "служба: ошибка разбора запроса" },
  { phrase: "Готов Итоговых строк пропущено", why: "служба: состояние источника и предупреждение о загрузке" },
];
const KNOWN_WORDS = new Set(KNOWN_UNTRANSLATED.flatMap((k) => k.phrase.match(/[А-Яа-яЁё][А-Яа-яЁё-]*/g) ?? []).map((w) => w.toLowerCase()));

async function cyrillic(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const out = new Set<string>();
    const scan = (s: string | null | undefined) => (s ?? "").match(/[А-Яа-яЁё][А-Яа-яЁё-]*/g)?.forEach((w) => out.add(w));
    scan(document.body.innerText);
    document.querySelectorAll("*").forEach((e) => { for (const a of ["aria-label", "title", "placeholder", "alt", "aria-description"]) scan(e.getAttribute(a)); });
    return [...out];
  });
}

test("6. английский язык: нет русских слов на посещённых экранах", async ({ app, dataDir }) => {
  test.setTimeout(240_000);
  const { page } = app;
  const csv = join(dataDir, "sales.csv");
  writeFileSync(csv, "\ufeffDate;Region;Amount\r\n05.01.2025;North;1 250,50\r\n17.01.2025;South;980,25\r\n03.02.2025;North;1 410,00\r\nTotal;;3 640,75\r\n", "utf8");
  const seen: Record<string, string[]> = {};
  const visit = async (screen: string) => { seen[screen] = await cyrillic(page); };

  await app.open();
  // язык переключается на экране настроек приложения: единственное место с русскими словами по необходимости
  await page.getByRole("button", { name: "Настройки" }).click();
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.getByRole("heading", { name: T("settings.title") })).toBeVisible();
  await visit("настройки приложения");
  await page.getByRole("button", { name: T("settings.toProjects") }).click();
  await expect(page.getByRole("heading", { name: T("start.title"), level: 1 })).toBeVisible();
  await visit("начальный экран");

  // новый проект и мастер файла
  await page.getByRole("button", { name: new RegExp(`^${T("start.files")}`) }).click();
  await page.getByRole("textbox", { name: T("new.name") }).fill("Sales EN");
  await visit("новый проект");
  app.answers.file = csv;
  await page.getByRole("button", { name: T("new.pickFiles") }).click();
  await expect(page.getByRole("heading", { name: T("wiz.columns"), level: 2 })).toBeVisible({ timeout: 90_000 });
  await page.getByRole("radiogroup").first().getByRole("radio").first().check();
  await visit("мастер файла");
  await page.getByRole("button", { name: T("wiz.add") }).click();
  await app.waitFrame((f) => f.dir === "←" && f.json?.result?.kind === "file" && f.json?.result?.status === "ready");
  await app.open(); // обход ошибки 1: после загрузки проект сам не открывается
  await page.getByRole("main").getByRole("button", { name: /^Sales EN/ }).click();
  await expect(page.getByRole("heading", { name: T("home.title") })).toBeVisible();
  await visit("начало проекта");

  // анализ: запрос, таблица, проверки, паспорт, график, выгрузка
  await page.getByRole("button", { name: T("home.newAnalysis") }).click();
  await page.getByRole("button", { name: T("analysis.addSql") }).first().click();
  await page.getByRole("textbox", { name: T("editor.label") }).click();
  await page.keyboard.insertText('select "Region", sum("Amount") as total from sales group by 1 order by 1');
  await runAgain(page, T("step.run"), T("step.tab.sql"));
  await expect(page.getByRole("table", { name: T("table.label") })).toBeVisible({ timeout: 90_000 });
  await visit("анализ: результат и проверки");
  await page.getByRole("table", { name: T("table.label") }).getByRole("button").first().click();
  await expect(page.getByRole("complementary", { name: T("passport.title") })).toBeVisible();
  await visit("паспорт числа");
  await page.getByRole("button", { name: T("passport.close") }).click();
  await page.getByRole("button", { name: T("step.tab.chart"), exact: true }).click();
  await page.getByRole("region").filter({ has: page.getByRole("button", { name: T("step.tab.chart"), exact: true }) }).getByRole("button", { name: T("common.more") }).click();
  await page.getByRole("menuitem", { name: T("chart.settings") }).click();
  await visit("настройки графика");
  await page.getByRole("button", { name: T("analysis.export") }).first().click();
  await expect(page.getByRole("heading", { name: T("export.title") })).toBeVisible();
  await visit("выгрузка HTML");
  await page.getByRole("radio", { name: new RegExp(T("export.xlsx")) }).click();
  await expect(page.getByRole("button", { name: T("export.save") })).toBeVisible();
  await visit("выгрузка Excel");
  await page.getByRole("button", { name: T("common.back") }).click();

  // ошибка запроса и результат с блоком
  const editor = page.getByRole("textbox", { name: T("editor.label") });
  const sqlTab = async () => { if (!(await editor.isVisible())) await page.getByRole("button", { name: T("step.tab.sql"), exact: true }).click(); };
  await sqlTab();
  await editor.click();
  await page.keyboard.press("Control+a");
  await page.keyboard.insertText("select from nothing");
  await runAgain(page, T("step.run"), T("step.tab.sql"));
  await expect(page.getByRole("alert").first()).toBeVisible({ timeout: 60_000 });
  await visit("ошибка в запросе");

  // дашборд
  await sqlTab();
  await editor.click();
  await page.keyboard.press("Control+a");
  await page.keyboard.insertText('select "Region", sum("Amount") as total from sales group by 1 order by 1');
  await runAgain(page, T("step.run"), T("step.tab.sql"));
  await expect(page.getByRole("table", { name: T("table.label") })).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: T("step.pin") }).click();
  await visit("на какой дашборд");
  await page.getByRole("button", { name: T("common.create"), exact: true }).click();
  await page.getByRole("navigation").getByRole("button", { name: T("dash.defaultTitle"), exact: true }).click();
  await page.getByRole("button", { name: T("add.title"), exact: true }).click();
  await visit("дашборд: меню добавления");
  await page.getByRole("menuitem", { name: T("dash.addPeriod") }).click();
  await page.locator("section.tile").first().hover();
  await page.getByRole("button", { name: /^Set up tile/ }).first().click();
  for (const tab of ["tb.tab.chart", "tb.tab.look", "tb.tab.sql"]) {
    await page.getByRole("form").getByRole("tab", { name: T(tab), exact: true }).click();
    await visit(`настройка плитки: ${tab}`);
  }
  await page.getByRole("button", { name: T("tb.close") }).click();
  // вторая страница: пустая, сборка из таблицы, вид с причиной
  await page.getByRole("button", { name: T("add.title"), exact: true }).click();
  await page.getByRole("menuitem", { name: T("page.add") }).click();
  await visit("дашборд: пустая страница");
  await page.getByRole("main").getByRole("button", { name: new RegExp(`^${T("add.build")}`) }).click();
  await visit("дашборд: выбор таблицы");
  await page.getByRole("dialog").getByRole("option", { name: /sales/ }).first().click();
  await expect(page.getByRole("form").getByRole("combobox", { name: T("tb.measures") }).first()).toBeVisible({ timeout: 60_000 });
  await page.getByRole("form").getByRole("radio", { name: T("chart.map"), exact: true }).hover();
  await visit("сборка плитки");
  await page.getByRole("tab", { name: "Page 1", exact: true }).click();
  await page.getByRole("button", { name: T("dash.refresh") }).click();
  await visit("дашборд");

  // остальные экраны проекта и палитра команд
  for (const [key, label] of [["nav.sources", "источники"], ["nav.knowledge", "знания"], ["nav.journal", "журнал"], ["nav.settings", "настройки проекта"]] as const) {
    await page.getByRole("navigation").getByRole("button", { name: new RegExp(`^${T(key)}`) }).click();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await visit(label);
  }
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog")).toBeVisible();
  await visit("палитра команд");

  // итог: русские слова вне списка исключений
  const isKnown = (w: string) => KNOWN_WORDS.has(w.toLowerCase());
  const bad = Object.entries(seen).map(([screen, words]) => [screen, words.filter((w) => !isKnown(w))] as const).filter(([, w]) => w.length);
  const text = bad.map(([s, w]) => `${s}: ${w.join(", ")}`).join("\n");
  writeFileSync(test.info().outputPath("russian-words.txt"), text);
  expect(text, "русские слова на английских экранах (экран: слова)").toBe("");
});
