// Путь 15 (0.3.0, пункты 1–4). Дашборды и анализы целиком на настоящей службе: пустой дашборд, выбор дашборда для плитки, переименование
// дашборда и плитки, копии, удаление с предупреждением и возврат кнопкой «Отменить» вместе с числами.
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "./fixtures.ts";
import { addFileAsNewProject, afterAddFile, runNewQuery, editTile } from "./ui.ts";

test("15. пустой дашборд, выбор дашборда, копии, удаление и возврат", async ({ app, dataDir }) => {
  const { page } = app;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const shot = async (name: string) => { if (process.env.E2E_SHOTS) await page.screenshot({ path: join(process.env.E2E_SHOTS, `15-${name}.png`) }); };
  const file = join(dataDir, "rides.csv");
  writeFileSync(file, "station;amount\n" + Array.from({ length: 40 }, (_, i) => `${i % 2 ? "Север" : "Юг"};${100 + i}`).join("\n") + "\n");
  await app.open();
  await addFileAsNewProject(app, "Копии", file);
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await afterAddFile(app, "Копии");
  const nav = page.getByRole("navigation");

  // два пустых дашборда: название предлагается своё у каждого
  await nav.getByRole("button", { name: "Новый дашборд" }).click();
  await expect(page.getByLabel("Название", { exact: true })).toHaveValue("Дашборд");
  await page.getByLabel("Название", { exact: true }).fill("Первый");
  await page.getByRole("button", { name: "Создать", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Первый", exact: true })).toBeVisible();
  await nav.getByRole("button", { name: "Новый дашборд" }).click();
  await page.getByLabel("Название", { exact: true }).fill("Второй");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Второй", exact: true })).toBeVisible();

  // результат шага — на второй дашборд, а не на первый попавшийся
  await nav.getByRole("button", { name: "Начало" }).click();
  await runNewQuery(app, "SELECT station, sum(amount) AS total FROM main.rides GROUP BY station ORDER BY station");
  await page.getByRole("button", { name: "На дашборд" }).click();
  const pin = page.getByRole("dialog", { name: /На какой дашборд/ });
  await expect(pin.getByRole("button")).toHaveCount(4); // два дашборда, «Новый дашборд», «Отмена»
  await shot("pin");
  await pin.getByRole("button", { name: "Второй" }).click();
  await page.locator("#toasts").getByRole("button", { name: "Открыть" }).click();
  await expect(page.getByRole("heading", { name: "Второй", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Обновить", exact: true }).click();
  await expect(page.locator(".tile")).toHaveCount(1);
  await expect(page.locator(".tile")).toContainText("Север");

  // название плитки меняется карандашом на ней, шаг анализа остаётся со своим
  await editTile(page, page.locator(".tile"));
  await page.getByLabel("Название плитки").fill("Сумма по станциям");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Закрыть настройку" }).click();
  await expect(page.locator(".tile h2")).toHaveText("Сумма по станциям");

  // переименование и копия дашборда из списка слева
  await nav.getByRole("button", { name: "Второй", exact: true }).hover();
  await nav.getByRole("button", { name: "Действия: Второй" }).click();
  await shot("menu");
  await page.getByRole("menuitem", { name: "Переименовать" }).click();
  await page.getByLabel("Название", { exact: true }).fill("Станции");
  await page.getByRole("button", { name: "Сохранить" }).click();
  await expect(page.getByRole("heading", { name: "Станции", exact: true })).toBeVisible();
  await nav.getByRole("button", { name: "Станции", exact: true }).hover();
  await nav.getByRole("button", { name: "Действия: Станции" }).click();
  await page.getByRole("menuitem", { name: "Сделать копию" }).click();
  await expect(page.getByRole("heading", { name: "Станции, копия", exact: true })).toBeVisible();
  await expect(page.locator(".tile")).toContainText("Север"); // копия сразу с числами

  // удаление анализа: названы дашборды с его плитками; «Отменить» возвращает анализ с результатом
  const analysis = nav.getByRole("button", { name: "Новый анализ", exact: true });
  await analysis.hover();
  await nav.getByRole("button", { name: "Действия: Новый анализ" }).click();
  await page.getByRole("menuitem", { name: "Удалить" }).click();
  const del = page.getByRole("dialog", { name: /Удалить анализ/ });
  await expect(del).toContainText("«Станции»");
  await expect(del).toContainText("«Станции, копия»");
  await shot("delete");
  await del.getByRole("button", { name: "Удалить" }).click();
  await expect(analysis).toHaveCount(0);
  await page.locator("#toasts").getByRole("button", { name: "Отменить" }).click();
  await expect(analysis).toBeVisible();
  await analysis.click();
  await expect(page.getByRole("heading", { name: "Новый анализ", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "На дашборд" })).toBeVisible();

  // удаление дашборда: анализ остаётся
  await nav.getByRole("button", { name: "Станции, копия", exact: true }).hover();
  await nav.getByRole("button", { name: "Действия: Станции, копия" }).click();
  await page.getByRole("menuitem", { name: "Удалить" }).click();
  await page.getByRole("dialog", { name: /Удалить дашборд/ }).getByRole("button", { name: "Удалить" }).click();
  await expect(nav.getByRole("button", { name: "Станции, копия", exact: true })).toHaveCount(0);
  await expect(analysis).toBeVisible();
  expect(errors).toEqual([]);
});
