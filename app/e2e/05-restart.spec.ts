// Путь 5. Служба останавливается посреди работы: окно сообщает об этом понятными словами; после восстановления данные на месте.
// Мост разработки не перезапускает службу сам (это делает оболочка программы), поэтому «восстановление» здесь — новый мост на той же папке данных.
import { join } from "node:path";
import { grandTotal, money, normalizeNumber, totalsByRegion, writeSalesCsv } from "./data.ts";
import { expect, test } from "./fixtures.ts";
import { startBridge } from "./stack.ts";
import { addFileAsNewProject, cell, openProject, runNewQuery, runAgain } from "./ui.ts";

test("5. остановка службы: окно сообщает, после восстановления проект и результат на месте", async ({ app, dataDir }) => {
  const { page } = app;
  const file = join(dataDir, "sales.csv");
  writeSalesCsv(file);
  const want = totalsByRegion();
  await app.open();
  await addFileAsNewProject(app, "Продажи рестарт", file);
  await page.getByRole("radio", { name: "Исключить такие строки" }).check();
  await page.getByRole("button", { name: "Добавить файл" }).click();
  await app.waitFrame((f) => f.dir === "←" && f.json?.result?.kind === "file" && f.json?.result?.status === "ready");
  await app.open(); // обход ошибки 1 (проект после загрузки не открывается сам): открываем заново
  await openProject(app, "Продажи рестарт");
  const table = await runNewQuery(app, 'select "Регион", sum("Сумма") as total from sales group by 1 order by 1');
  expect(normalizeNumber(await cell(table, /^Север/, 1))).toBe(money(want["Север"]!));

  // служба останавливается
  await app.bridge.killService();
  const dialog = page.getByRole("dialog", { name: "Расчётная часть остановилась" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText(/Ничего не потеряно/)).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Запустить снова" })).toBeEnabled();

  // восстановление: новая служба на той же папке данных
  app.bridge.stop();
  await app.reconnect(await startBridge(app.bridge.dataDir));
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await openProject(app, "Продажи рестарт");
  await page.getByRole("navigation").getByRole("button", { name: "Новый анализ", exact: true }).click();
  const again = page.getByRole("table", { name: "Таблица результата" });
  await expect(again).toBeVisible({ timeout: 60_000 });
  expect(normalizeNumber(await cell(again, /^Север/, 1))).toBe(money(want["Север"]!));
  expect(Object.values(want).reduce((a, c) => a + c, 0)).toBe(grandTotal());
  // и считать можно снова
  await runAgain(page);
  await expect(page.getByRole("status").filter({ hasText: /Ошибка|не так/ })).toHaveCount(0);
  expect(normalizeNumber(await cell(again, /^Юг/, 1))).toBe(money(want["Юг"]!));
});
