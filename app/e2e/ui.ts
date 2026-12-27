// Действия человека в окне: находим элементы по роли и названию, ждём событий (ответов службы, появления элементов), а не времени.
import { type Locator } from "@playwright/test";
import { type App, expect } from "./fixtures.ts";

/** Новый проект из файла: имя, выбор файла, ответы на вопросы, «Добавить файл». Возвращает ответ службы на загрузку. */
export async function addFileAsNewProject(app: App, name: string, file: string): Promise<void> {
  const { page } = app;
  await page.getByRole("button", { name: /^Файлы/ }).click();
  await page.getByRole("textbox", { name: "Название проекта" }).fill(name);
  app.answers.file = file;
  await page.getByRole("button", { name: "Выбрать файлы" }).click();
  await expect(page.getByRole("heading", { name: "Колонки и их типы" })).toBeVisible({ timeout: 90_000 });
}

/** Открыть проект из списка на первом экране. */
export async function openProject(app: App, name: string): Promise<void> {
  await app.page.getByRole("button", { name: new RegExp(`^${name}`) }).first().click();
  await expect(app.page.getByRole("heading", { name: "Что посчитать?" })).toBeVisible();
}

/** Новый анализ без модели → запрос с текстом → выполнить; ждёт таблицу результата. */
export async function runNewQuery(app: App, sql: string, opts: { source?: string } = {}): Promise<Locator> {
  const { page } = app;
  await page.getByRole("button", { name: "Новый анализ без модели" }).click();
  await page.getByRole("button", { name: "Добавить запрос" }).first().click();
  if (opts.source) await page.getByRole("combobox", { name: "Источник" }).selectOption({ label: opts.source });
  const editor = page.getByRole("textbox", { name: "Текст запроса SQL" });
  await editor.click();
  await page.keyboard.insertText(sql); // не печатаем по буквам: подсказки редактора мешают скобкам и кавычкам
  await page.getByRole("button", { name: "Выполнить", exact: true }).click();
  const table = page.getByRole("table", { name: "Таблица результата" });
  // один столбец и одна строка показываются числом, а не таблицей
  await expect(table.or(page.locator(".bigval"))).toBeVisible({ timeout: 90_000 });
  return table;
}

/** Период и отбор лежат в выпадающем окне шапки: открываем, если закрыто. */
export async function openPeriod(page: import("@playwright/test").Page): Promise<void> {
  const start = page.getByRole("textbox", { name: "Начало периода" });
  if (!(await start.isVisible())) await page.getByRole("button", { name: /^Параметры:/ }).click();
  await start.waitFor();
}

/** «Выполнить» лежит на вкладке SQL шага: после результата сначала открываем её. С клавиатуры: открытый период может закрывать кнопку, а сообщение над ней — сдвинуть её под мышью. */
export async function runAgain(page: import("@playwright/test").Page, run = "Выполнить", sql = "SQL"): Promise<void> {
  const b = page.getByRole("button", { name: run, exact: true });
  if (!(await b.isVisible())) await page.getByRole("button", { name: sql, exact: true }).press("Enter");
  await b.press("Enter");
}

export async function cell(table: Locator, rowName: string | RegExp, col: number): Promise<string> {
  const row = table.getByRole("row", { name: rowName });
  return (await row.getByRole("cell").nth(col).innerText()).trim();
}

/** После «Добавить файл»: ждём, пока проект откроется сам. Если он не открылся (ошибка 1 ещё не исправлена), открываем из списка заново. */
export async function afterAddFile(app: App, name: string): Promise<void> {
  const home = app.page.getByRole("heading", { name: "Что посчитать?" });
  // файл принят службой: источник готов; после этого окно само открывает проект
  await app.waitFrame((f) => f.dir === "←" && f.json?.result?.kind === "file" && f.json?.result?.status === "ready", 90_000);
  await home.waitFor({ timeout: 10_000 }).catch(async () => {
    await app.open();
    await openProject(app, name);
  });
}

/** Вид графика выбирается значком (0.5.0). Панель плитки: вид живёт на вкладке «График». */
export async function pickKind(scope: Locator, name: string): Promise<void> {
  const chart = scope.getByRole("tab", { name: "График", exact: true });
  if (await chart.count()) await chart.click();
  const k = scope.getByRole("radio", { name, exact: true });
  await k.click();
  await expect(k).toHaveAttribute("aria-checked", "true");
}
/** Настройка плитки открывается карандашом на ней самой, отдельного режима правки нет. */
export async function editTile(page: import("@playwright/test").Page, tile: Locator, tab?: "График" | "Оформление" | "Запрос"): Promise<Locator> {
  await tile.hover();
  const pen = tile.getByRole("button", { name: /^Настроить плитку/ });
  if ((await pen.getAttribute("aria-pressed")) !== "true") await pen.click();
  const form = page.getByRole("form");
  if (tab) await form.getByRole("tab", { name: tab, exact: true }).click();
  return form;
}
export async function addToDash(page: import("@playwright/test").Page, item: RegExp | string): Promise<void> {
  await page.getByRole("main").getByRole("button", { name: "Добавить", exact: true }).click();
  await page.getByRole("menuitem", { name: item }).click();
}
